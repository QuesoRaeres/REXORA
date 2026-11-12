"""Catálogos públicos de fabricantes (los mismos que consulta REXORA) y cotización instantánea.

Al cliente solo llegan: marca de la pieza, número de parte, descripción, aplicaciones, foto (por el
proxy /cimg) y, si hay cotización, el precio redondeado a pesos con «Disponible al siguiente día».
Nunca el catálogo de origen, el proveedor, su precio, su existencia ni la dirección de las fotos.

Los módulos de catálogo viven en REXORA; aquí solo se importan para buscar (no se llaman sus
funciones de actualización, que escriben archivos)."""
import hashlib
import hmac
import json
import re
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, wait
from decimal import Decimal
from pathlib import Path

import config
import rexora_link
import search

LLEGADA = 'Disponible al siguiente día'   # Mensaje fijo mientras se definen las fechas reales.
MAX_CATALOGOS = 8
ESPERA_SEG = 14
POR_DEFECTO = ['syd', 'dacomsa', 'gonher', 'ciosa', 'oep', 'bisa', 'nikko', 'spq']
# Palabras comunes que también son nombre de un proveedor: no se borran de las descripciones.
_COMUNES = {'CENTRO'}

_pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix='catalogo')
_lock = threading.Lock()
_offers = {'t': 0, 'data': {}}
_images = {}          # clave pública → dirección real (solo en el servidor)
_SECRET = None


def _rexora():
    root = Path(config.get('rexora_root')).resolve()
    for p in (str(root), str(root / '.packages')):
        if p not in sys.path:
            sys.path.append(p)   # al final: los módulos propios de la web tienen prioridad
    import vw_generations
    if not vw_generations.PATH.exists():
        # Sin su archivo, load() lo crearía dentro de REXORA. La web no escribe ahí.
        vw_generations.load = lambda: vw_generations.DEFAULT


def _strip(text):
    return ''.join(ch for ch in unicodedata.normalize('NFD', str(text or '')) if unicodedata.category(ch) != 'Mn')


def clean_code(value):
    return re.sub(r'[^A-Z0-9.]', '', unicodedata.normalize('NFKC', str(value or '')).upper())


# ---------- Nombres que nunca deben verse ------------------------------------------

def _hidden_names():
    names = set()
    try:
        names |= {n for n in rexora_link.supplier_names() if not n.startswith('(')}
    except Exception:
        pass
    try:
        _rexora()
        from supplier_pricing import FORMULAS
        names |= {f['proveedor'] for f in FORMULAS}
    except Exception:
        pass
    names |= {'JIGAFRA', 'AUTOTODO', 'AUTO TODO', 'AJUSTE INTERNO'}
    return {_strip(n).upper().strip() for n in names if n and n.strip()}


def _scrub(text, hidden):
    out = str(text or '')
    for name in hidden:
        if name in _COMUNES:
            continue
        pattern = r'(?<![A-Za-z0-9])' + r'[\s-]*'.join(re.escape(ch) for ch in name.replace(' ', '')) + r'(?![A-Za-z0-9])'
        out = re.sub(pattern, '', out, flags=re.I)
    return re.sub(r'\s{2,}', ' ', re.sub(r'\(\s*\)|·\s*(?=·|$)', '', out)).strip(' ·-,')


def _is_hidden(brand, hidden):
    b = re.sub(r'[^A-Z0-9]', '', _strip(brand).upper())
    return bool(b) and any(b == re.sub(r'[^A-Z0-9]', '', h) for h in hidden)


# ---------- Cotización instantánea ---------------------------------------------------

def _stock(value):
    try:
        return float(str(value).replace(',', '')) > 0
    except (TypeError, ValueError):
        return False


def _final_cents(offer):
    from supplier_pricing import priced
    p = {'precio': offer['precio'], 'marca': offer['marca']}
    if offer['proveedor'] == 'autotodo' and not p['marca']:
        try:
            from providers.autotodo.brands import brand_from_text
            p['marca'] = brand_from_text(description=offer['descripcion']) or ''
        except Exception:
            pass
    try:
        value = priced(p, offer['proveedor']).get('precio_final')
    except (StopIteration, ValueError, ArithmeticError):
        return None
    if value is None:
        return None
    cents = int((Decimal(value) * 100).to_integral_value())
    return -(-cents // 100) * 100 if cents > 0 else None


def _offer_index():
    """clave limpia → {'precio_cents', 'descripcion'} con la mejor oferta con existencia. Se renueva cada minuto."""
    with _lock:
        if time.time() - _offers['t'] < 60:
            return _offers['data']
    _rexora()
    days = int(config.get('precios.vigencia_dias') or 7)
    index = {}
    try:
        offers = rexora_link.supplier_offers(days)
    except Exception:
        offers = []
    for o in offers:
        key = clean_code(o['codigo'])
        if len(key) < 3 or not _stock(o['existencia']) or o['precio'] in (None, ''):
            continue
        cents = _final_cents(o)
        if not cents:
            continue
        if key not in index or cents < index[key]['precio_cents']:
            index[key] = {'precio_cents': cents, 'descripcion': o['descripcion']}
    with _lock:
        _offers.update(t=time.time(), data=index)
    return index


def refresh_soon():
    """Mientras un cliente espera una consulta, las ofertas se releen cada 5 segundos (no cada minuto)."""
    with _lock:
        if time.time() - _offers['t'] > 5:
            _offers['t'] = 0


def quote(code):
    """Precio al cliente (centavos, pesos enteros) y llegada estimada, o None si no hay cotización vigente."""
    hit = _offer_index().get(clean_code(code))
    return {'precio_cents': hit['precio_cents'], 'llegada': LLEGADA} if hit else None


# ---------- Fotos ---------------------------------------------------------------------

def _secret():
    global _SECRET
    if _SECRET is None:
        path = Path(config.get('web_db')).resolve().parent / 'catalogo.key'
        try:
            _SECRET = path.read_bytes()
        except OSError:
            import secrets
            path.parent.mkdir(parents=True, exist_ok=True)
            _SECRET = secrets.token_bytes(32)
            path.write_bytes(_SECRET)
    return _SECRET


def image_key(url):
    key = hmac.new(_secret(), url.encode(), hashlib.sha256).hexdigest()[:40]
    with _lock:
        if len(_images) > 20000:
            _images.clear()
        _images[key] = url
    return key


def image_url(key):
    with _lock:
        return _images.get(key)


# ---------- Búsqueda en catálogos ----------------------------------------------------

def _sources(text):
    from catalog_search import interpret
    from catalog_sources import SOURCES
    try:
        parsed = interpret(text)
    except Exception:
        parsed = {}
    chosen = [s for s in (parsed.get('catalogos') or []) if s in SOURCES]
    if not chosen:
        chosen = [s for s in POR_DEFECTO if s in SOURCES]
    return chosen[:MAX_CATALOGOS], parsed


def _run(source, text):
    from catalog_search import universal
    try:
        return universal(source, text).get('rows') or []
    except Exception:
        return []


def _lines(text, limit=4):
    out = []
    for line in str(text or '').splitlines():
        line = re.sub(r'\s+', ' ', line).strip()
        if line and line not in out:
            out.append(line)
    return out[:limit]


# ---------- Caché propio de la web ---------------------------------------------------
# Lo público de cada búsqueda se guarda en la base de la web. Una búsqueda repetida responde al
# instante; si ya es vieja, se muestra lo guardado y se actualiza en segundo plano. Así la web sigue
# respondiendo aunque un catálogo esté lento o caído. Los precios NO se guardan aquí: se calculan al mostrar.
FRESCO_SEG = 6 * 3600
VIEJO_SEG = 7 * 86400
VACIO_SEG = 1800
_refreshing = set()


def _cache_key(text):
    return ' '.join(_strip(text).lower().split())


def _cache_get(key):
    import store
    with store.connect() as c:
        row = c.execute('SELECT datos, creado FROM cache_catalogos WHERE clave=?', (key,)).fetchone()
    if not row:
        return None, None
    try:
        return json.loads(row['datos']), time.time() - row['creado']
    except ValueError:
        return None, None


def _cache_put(key, data):
    import store
    with store.connect() as c:
        c.execute('INSERT OR REPLACE INTO cache_catalogos(clave, datos, creado) VALUES (?,?,?)',
                  (key, json.dumps(data, ensure_ascii=False), int(time.time())))
        c.execute('DELETE FROM cache_catalogos WHERE creado<?', (int(time.time()) - VIEJO_SEG,))


def _fetch_public(text, wait_seconds=ESPERA_SEG):
    """Consulta los catálogos y deja solo lo público. La dirección de la foto se guarda aparte (`_img`)
    y al navegador solo llega como /cimg/<clave>."""
    _rexora()
    hidden = _hidden_names()
    sources, parsed = _sources(text)
    futures = [_pool.submit(_run, s, text) for s in sources]
    done, _ = wait(futures, timeout=wait_seconds)
    rows, seen = [], set()
    for f in futures:
        if f not in done:
            continue
        for r in f.result():
            code = str(r.get('codigo') or '').strip()
            key = clean_code(code)
            if len(key) < 3 or key in seen:
                continue
            seen.add(key)
            brand = r.get('marca_pieza') or r.get('marca') or ''
            if _is_hidden(brand, hidden):
                brand = ''
            name = _scrub(r.get('descripcion'), hidden) or 'Refacción'
            imgs = [u for u in (r.get('imagenes') or ([r['imagen']] if r.get('imagen') else [])) if str(u).startswith(('https://', 'http://'))]
            rows.append({'codigo': code, 'marca': _scrub(brand, hidden), 'nombre': name[:160],
                         'aplicaciones': [_scrub(l, hidden) for l in _lines(r.get('aplicaciones'))],
                         '_img': imgs[0] if imgs else None,
                         'categoria': search.category_of(parsed.get('pieza') or name),
                         'relevancia': float(r.get('relevancia') or 0)})
    complete = len(done) == len(futures)
    return {'rows': rows, 'codigo': bool(parsed.get('codigo')), 'completo': complete}


def _refresh(key, text):
    try:
        data = _fetch_public(text, wait_seconds=60)
        if data['rows'] or data['completo']:
            _cache_put(key, data)
    except Exception:
        pass
    finally:
        with _lock:
            _refreshing.discard(key)


def _public_rows(text):
    key = _cache_key(text)
    data, age = _cache_get(key)
    if data is not None:
        limit = FRESCO_SEG if data['rows'] else VACIO_SEG
        if age > limit:
            with _lock:
                go = key not in _refreshing
                _refreshing.add(key)
            if go:
                _pool.submit(_refresh, key, text)
        return data
    data = _fetch_public(text)
    if data['rows'] or data['completo']:
        _cache_put(key, data)
    elif not data['completo']:
        # Algún catálogo no alcanzó a responder: se termina en segundo plano para la próxima vez.
        with _lock:
            go = key not in _refreshing
            _refreshing.add(key)
        if go:
            _pool.submit(_refresh, key, text)
    return data


def search_catalogs(text, local_codes=None, limit=24):
    """Piezas de los catálogos de fabricantes para lo que escribió el cliente.
    `local_codes`: clave limpia → SKU de lo que ya publicamos (esas se enlazan a nuestra ficha)."""
    text = re.sub(r'\s+', ' ', str(text or '')).strip()[:120]
    if len(text) < 3:
        return []
    _rexora()
    hidden = _hidden_names()
    data = _public_rows(text)
    rows, seen = [], set()
    for r in data['rows']:
        key = clean_code(r['codigo'])
        seen.add(key)
        q = quote(r['codigo'])
        rows.append({**{k: v for k, v in r.items() if k != '_img'},
                     'imagen': f'/cimg/{image_key(r["_img"])}.webp' if r.get('_img') else None,
                     'sku': (local_codes or {}).get(key),
                     'precio_cents': q['precio_cents'] if q else None,
                     'llegada': q['llegada'] if q else None})
    # Si escribió un número de parte que no sale en catálogos pero sí tenemos cotización, también se muestra.
    if data.get('codigo') or re.fullmatch(r'[A-Za-z0-9 .\-/]{4,30}', text) and any(ch.isdigit() for ch in text):
        key = clean_code(text)
        hit = _offer_index().get(key)
        if hit and key not in seen:
            rows.insert(0, {'codigo': text.upper(), 'marca': '', 'nombre': _scrub(hit['descripcion'], hidden)[:160] or 'Refacción',
                            'aplicaciones': [], 'imagen': None, 'categoria': search.category_of(hit['descripcion']),
                            'sku': (local_codes or {}).get(key), 'precio_cents': hit['precio_cents'], 'llegada': LLEGADA,
                            'relevancia': 2.0})
    import rexora_api
    live = rexora_api.enabled()
    code_text = rexora_api.valid_code(text)
    if live and code_text and clean_code(code_text) not in seen and not any(r['codigo'].upper() == code_text.upper() for r in rows):
        # Escribió un número de parte que no aparece en catálogos: aun así se puede consultar el precio.
        rows.append({'codigo': code_text.upper(), 'marca': '', 'nombre': f'Número de parte {code_text.upper()}', 'aplicaciones': [],
                     'imagen': None, 'categoria': 'otras', 'sku': (local_codes or {}).get(clean_code(code_text)),
                     'precio_cents': None, 'llegada': None, 'relevancia': 1.5})
    for r in rows:
        r['consultable'] = bool(live and r['precio_cents'] is None and not r['sku'] and rexora_api.valid_code(r['codigo']))
    rows.sort(key=lambda r: (r['precio_cents'] is None, -r['relevancia']))
    for r in rows:
        r.pop('relevancia', None)
    return rows[:limit]
