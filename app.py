"""REXORA Web: tienda en línea de refacciones conectada en solo lectura con REXORA."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Reutiliza las dependencias que ya trae REXORA (Flask, waitress, Pillow) sin instalar nada.
for candidate in (ROOT / '.packages', Path('C:/REXORA/.packages')):
    if candidate.exists() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import argparse
import hashlib
import io
import json
import math
import re
import secrets
import smtplib
import sqlite3
import threading
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from functools import wraps
from urllib.parse import quote, unquote, urlencode

from flask import Flask, abort, g, jsonify, make_response, redirect, render_template, request, send_file, url_for

import catalogos
import config
import rexora_api
import rexora_link
import search
import store

app = Flask(__name__, static_folder='static', template_folder='templates')
app.config['MAX_CONTENT_LENGTH'] = 6 * 1024 * 1024
app.config['TEMPLATES_AUTO_RELOAD'] = True  # los cambios de texto en plantillas se ven sin reiniciar
SECRET_PATH = ROOT / 'data' / 'secret.key'
IMG_CACHE = ROOT / 'data' / 'cache' / 'img'
_img_lock = threading.Lock()


# ---------- Utilidades -----------------------------------------------------------

def money(cents):
    return store.money(cents)


def digits(text):
    return re.sub(r'\D', '', str(text or ''))


def biz():
    n = dict(config.get('negocio') or {})
    n['nombre'] = n.get('nombre') or rexora_link.business_name() or 'REXORA'
    wa = digits(n.get('whatsapp'))
    n['whatsapp_url'] = f'https://wa.me/52{wa[-10:]}' if len(wa) >= 10 else ''
    return n


def wa_link(text):
    base = biz()['whatsapp_url']
    return f'{base}?text={quote(text)}' if base else ''


def vehicle_from_cookie():
    raw = unquote(request.cookies.get('rx_vehiculo', ''))
    try:
        v = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(v, dict) or not v.get('marca'):
        return None
    out = {'marca': str(v.get('marca'))[:40].upper(), 'modelo': str(v.get('modelo') or '')[:40].upper() or None,
           'anio': None, 'motor': str(v.get('motor') or '')[:12] or None}
    try:
        year = int(v.get('anio') or 0)
        out['anio'] = year if 1950 <= year <= 2035 else None
    except (TypeError, ValueError):
        pass
    return out


def vehicle_label(v):
    if not v:
        return ''
    parts = [v.get('marca', '').title(), (v.get('modelo') or '').title(), str(v.get('anio') or ''), v.get('motor') or '']
    return ' '.join(p for p in parts if p)


def db():
    if 'db' not in g:
        g.db = store.connect()
    return g.db


@app.teardown_appcontext
def _close(_exc):
    c = g.pop('db', None)
    if c is not None:
        c.close()


def with_content(products):
    extra = store.content(db())
    out = []
    for p in products:
        e = extra.get(p['sku'])
        if e and e['nombre_publico']:
            p = {**p, 'nombre': e['nombre_publico']}
        if e and e['descripcion']:
            p = {**p, 'descripcion': e['descripcion']}
        p['destacado'] = bool(e and e['destacado'])
        p['categoria'] = search.category_of(p['tipo'])
        out.append(p)
    return out


def catalog():
    if 'catalog' not in g:
        g.catalog = with_content(rexora_link.all_products())
    return g.catalog


# ---------- Seguridad --------------------------------------------------------------

def csrf_token():
    if 'csrf' not in g:
        g.csrf = request.cookies.get('rx_csrf') or secrets.token_urlsafe(24)
    return g.csrf


def check_csrf():
    sent = request.form.get('csrf') or request.headers.get('X-CSRF') or ''
    cookie = request.cookies.get('rx_csrf') or ''
    if not cookie or not secrets.compare_digest(sent, cookie):
        abort(400, 'La página caducó. Vuelve a intentarlo.')


def limited(key, limit=30, minutes=10):
    ip = request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[0].strip()
    with db():
        hit = store.too_many(db(), f'{key}:{ip}', limit, minutes)
    if hit:
        abort(429, 'Demasiados intentos. Espera unos minutos.')


def current_customer():
    if 'customer' not in g:
        g.customer = None
        s = store.session(db(), request.cookies.get('rx_sesion'), 'cliente')
        if s:
            row = db().execute('SELECT id,nombre,correo,telefono,correo_confirmado,avisos_whatsapp,avisos_correo,rexora_vinculo '
                               'FROM clientes WHERE id=?', (s['usuario_id'],)).fetchone()
            g.customer = {k: ('' if v is None else v) for k, v in dict(row).items()} if row else None
    return g.customer


def current_staff():
    if 'staff' not in g:
        g.staff = None
        s = store.session(db(), request.cookies.get('rx_interno'), 'interno')
        if s:
            row = db().execute('SELECT id,usuario FROM internos WHERE id=?', (s['usuario_id'],)).fetchone()
            g.staff = dict(row) if row else None
    return g.staff


def staff_only(fn):
    @wraps(fn)
    def inner(*a, **k):
        if not current_staff():
            return redirect(url_for('staff_login', siguiente=request.path))
        return fn(*a, **k)
    return inner


@app.before_request
def _before():
    if request.method == 'POST' and not request.path.startswith('/api/carrito'):
        check_csrf()


@app.after_request
def _headers(resp):
    secure = bool(config.get('cookie_segura'))
    if not request.cookies.get('rx_csrf'):
        resp.set_cookie('rx_csrf', csrf_token(), samesite='Lax', secure=secure, httponly=False, max_age=60 * 60 * 24 * 30)
    fonts = config.get('fuentes_google')
    resp.headers['Content-Security-Policy'] = (
        "default-src 'self'; img-src 'self' data:; script-src 'self'; "
        f"style-src 'self' 'unsafe-inline' {'https://fonts.googleapis.com' if fonts else ''}; "
        f"font-src 'self' {'https://fonts.gstatic.com' if fonts else ''}; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'same-origin'
    resp.headers['X-Frame-Options'] = 'DENY'
    if request.path.startswith(('/interno', '/cuenta', '/pedido', '/cotizacion')):
        resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.template_filter('urlencode_multi')
def _urlencode_multi(args):
    return urlencode([(k, v) for k, vals in args.items() for v in (vals if isinstance(vals, list) else [vals]) if v != ''])


@app.context_processor
def _globals():
    return {
        'biz': biz(), 'money': money, 'csrf': csrf_token(), 'categories': list(search.CATEGORY_BY_SLUG.values()),
        'vehiculo': vehicle_from_cookie(), 'vehiculo_texto': vehicle_label(vehicle_from_cookie()),
        'cliente': current_customer(), 'fuentes_google': config.get('fuentes_google'),
        'anticipo_pct': int(config.get('pedidos.anticipo_pct') or 50),
        'tiempo_pedido': config.get('pedidos.tiempo_sobre_pedido') or '',
        'hora_corte': config.get('pedidos.hora_corte') or '', 'wa_link': wa_link,
        'estados': store.ESTADOS, 'estados_cot': store.ESTADOS_COTIZACION, 'anio_actual': datetime.now().year,
    }


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(429)
@app.errorhandler(503)
def _error(e):
    code = getattr(e, 'code', 500)
    titles = {404: 'No encontramos esta página', 429: 'Vas muy rápido', 400: 'No pudimos procesar la solicitud', 503: 'Catálogo no disponible por ahora'}
    if request.path.startswith('/api/'):
        return jsonify(error=getattr(e, 'description', 'Error')), code
    return render_template('error.html', codigo=code, titulo=titles.get(code, 'Algo salió mal'), detalle=getattr(e, 'description', '')), code


@app.errorhandler(ConnectionError)
@app.errorhandler(sqlite3.OperationalError)
def _rexora_down(e):
    app.logger.warning('Sin conexión con REXORA: %s', e)
    return _error(type('E', (), {'code': 503, 'description': 'En este momento no podemos consultar el catálogo. Intenta en unos minutos o escríbenos.'})())


# ---------- Páginas públicas ------------------------------------------------------

@app.get('/')
def inicio():
    products = catalog()
    vehicle = vehicle_from_cookie()
    featured = [p for p in products if p['destacado']] or [p for p in products if p['precio_cents'] is not None and p['disponibilidad']['estado'] != 'pedido']
    featured = (featured + [p for p in products if p not in featured])[:8]
    for_vehicle = []
    if vehicle and vehicle.get('modelo'):
        verified = store.verified_skus(db(), vehicle)
        for_vehicle = [dict(p, compat=c) for p in products if (c := search.fit(p, vehicle, verified)) in ('verificada', 'fabricante')][:8]
    brands = sorted({p['marca'] for p in products if p['marca']})
    counts = {}
    for p in products:
        counts[p['categoria']] = counts.get(p['categoria'], 0) + 1
    return render_template('inicio.html', destacados=featured, para_vehiculo=for_vehicle, marcas=brands, conteos=counts,
                           total=len(products))


ORDERS = {'relevancia': 'Relevancia', 'precio_menor': 'Precio menor', 'precio_mayor': 'Precio mayor',
          'disponibles': 'Disponibles primero', 'marca': 'Marca A–Z'}
PAGE = 24


@app.get('/refacciones')
@app.get('/refacciones/<cat>')
@app.get('/buscar')
def catalogo(cat=None):
    args = request.args
    q = args.get('q', '').strip()[:120]
    cat = cat or args.get('cat') or ''
    if cat and cat not in search.CATEGORY_BY_SLUG and cat != 'otras':
        abort(404)
    vehicle = vehicle_from_cookie()
    verified = store.verified_skus(db(), vehicle) if vehicle else {}
    products = catalog()
    if q:
        results, interp = search.search(products, q, vehicle, verified, rexora_link.codes())
        if interp.get('vehiculo') and interp['vehiculo'].get('modelo'):
            verified = store.verified_skus(db(), interp['vehiculo'])
            results, interp = search.search(products, q, vehicle, verified, rexora_link.codes())
    else:
        interp = {'vehiculo': vehicle, 'correcciones': [], 'categoria': None}
        results = [dict(p, puntaje=0, motivo='', compat=search.fit(p, vehicle, verified) if vehicle else None) for p in products]
        if vehicle and vehicle.get('modelo') and args.get('compat') != 'todas':
            results = [r for r in results if r['compat'] in ('verificada', 'fabricante')] or results
    active_vehicle = interp.get('vehiculo')
    if q and not results:
        with db():
            db().execute('INSERT INTO busquedas_sin_resultado(texto,vehiculo,creado) VALUES (?,?,?)', (q, vehicle_label(active_vehicle), store.now()))
    if cat:
        results = [r for r in results if r['categoria'] == cat]
    # Conteos para filtros, antes de aplicarlos.
    facet_base = results
    brands_sel = [b for b in args.getlist('marca') if b]
    disp = args.get('disp', '')
    compat_only = args.get('compat') == 'verificadas'
    if brands_sel:
        results = [r for r in results if r['marca'] in brands_sel]
    if disp == 'tienda':
        results = [r for r in results if r['disponibilidad']['estado'] != 'pedido']
    elif disp == 'pedido':
        results = [r for r in results if r['disponibilidad']['estado'] == 'pedido']
    if compat_only:
        results = [r for r in results if r.get('compat') == 'verificada']
    def cents(name):
        try:
            return int(float(args.get(name, '')) * 100)
        except ValueError:
            return None
    pmin, pmax = cents('min'), cents('max')
    if pmin is not None:
        results = [r for r in results if r['precio_cents'] is not None and r['precio_cents'] >= pmin]
    if pmax is not None:
        results = [r for r in results if r['precio_cents'] is not None and r['precio_cents'] <= pmax]
    order = args.get('orden', 'relevancia')
    if order == 'precio_menor':
        results.sort(key=lambda r: (r['precio_cents'] is None, r['precio_cents'] or 0))
    elif order == 'precio_mayor':
        results.sort(key=lambda r: (r['precio_cents'] is None, -(r['precio_cents'] or 0)))
    elif order == 'disponibles':
        results.sort(key=lambda r: r['disponibilidad']['estado'] == 'pedido')
    elif order == 'marca':
        results.sort(key=lambda r: r['marca'])
    facets = {
        'marcas': sorted({(r['marca'], sum(1 for x in facet_base if x['marca'] == r['marca'])) for r in facet_base if r['marca']}),
        'tienda': sum(1 for r in facet_base if r['disponibilidad']['estado'] != 'pedido'),
        'pedido': sum(1 for r in facet_base if r['disponibilidad']['estado'] == 'pedido'),
        'verificadas': sum(1 for r in facet_base if r.get('compat') == 'verificada'),
        'categorias': {},
    }
    for r in (facet_base if not cat else results):
        facets['categorias'][r['categoria']] = facets['categorias'].get(r['categoria'], 0) + 1
    try:
        page = max(1, int(args.get('pag', 1)))
    except ValueError:
        page = 1
    shown = results[:page * PAGE]
    more_args = args.to_dict(flat=False)
    more_args['pag'] = [str(page + 1)]
    ctx = dict(q=q, cat=cat, categoria=search.CATEGORY_BY_SLUG.get(cat), resultados=shown, total=len(results), interp=interp,
               vehiculo_busqueda=active_vehicle, vehiculo_busqueda_texto=vehicle_label(active_vehicle), facetas=facets,
               marcas_sel=brands_sel, disp=disp, compat=args.get('compat', ''), orden=order, ordenes=ORDERS,
               pmin=args.get('min', ''), pmax=args.get('max', ''), hay_mas=len(results) > len(shown),
               mas_url=request.path + '?' + urlencode(more_args, doseq=True), pagina=page)
    if request.headers.get('X-Parcial'):
        return render_template('_resultados.html', **ctx)
    return render_template('catalogo.html', **ctx)


@app.get('/marcas')
def marcas():
    products = catalog()
    brands = {}
    for p in products:
        brands.setdefault(p['marca'], 0)
        brands[p['marca']] += 1
    return render_template('marcas.html', marcas=sorted(brands.items()))


@app.get('/marcas/<marca>')
def marca(marca):
    return redirect(url_for('catalogo', marca=marca.upper()))


@app.get('/refaccion/<sku>')
@app.get('/refaccion/<sku>/<slug>')
def producto(sku, slug=None):
    p = rexora_link.product(sku)
    if not p:
        abort(404)
    p = with_content([p])[0]
    vehicle = vehicle_from_cookie()
    verified = store.verified_skus(db(), vehicle) if vehicle else {}
    compat = search.fit(p, vehicle, verified) if vehicle else None
    compat_row = store.compat_for_vehicle(db(), sku, vehicle) if vehicle else None
    compat_table = store.compat_rows(db(), sku)
    equivalents = with_content(rexora_link.equivalents(p['id']))
    related = [r for r in catalog() if r['categoria'] == p['categoria'] and r['sku'] != sku][:4]
    return render_template('producto.html', p=p, compat=compat, compat_row=compat_row, compat_tabla=compat_table,
                           equivalentes=equivalents, relacionados=related)


@app.get('/carrito')
def carrito():
    return render_template('carrito.html')


# ---------- Imágenes (proxy: el cliente nunca ve el origen) -------------------------

def _normalize_image(raw):
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(raw)) as im:
        if im.width * im.height > 40_000_000:
            raise ValueError('imagen demasiado grande')
        im = ImageOps.exif_transpose(im)
        im.load()
        if im.mode in ('RGBA', 'LA', 'P'):
            rgba = im.convert('RGBA')
            im = Image.new('RGB', rgba.size, (255, 255, 255))
            im.paste(rgba, mask=rgba.getchannel('A'))
        else:
            im = im.convert('RGB')
        im.thumbnail((900, 900))
        side = 1000
        canvas = Image.new('RGB', (side, side), (255, 255, 255))
        canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
        out = io.BytesIO()
        canvas.save(out, 'WEBP', quality=86)
        return out.getvalue()


@app.get('/img/<sku>/<int:n>.webp')
def imagen(sku, n):
    if not re.fullmatch(r'[A-Za-z0-9-]{1,40}', sku):
        abort(404)
    src = rexora_link.image_source(sku, n)
    if not src:
        abort(404)
    key = hashlib.sha256(src[1].encode() if src[0] == 'url' else src[1]).hexdigest()
    path = IMG_CACHE / f'{key}.webp'
    if not path.exists():
        with _img_lock:
            if not path.exists():
                if src[0] == 'bytes':
                    raw = src[1]
                else:
                    url = src[1]
                    if not url.startswith(('https://', 'http://')):
                        abort(404)
                    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (tienda en linea)'})
                    try:
                        with urllib.request.urlopen(req, timeout=10) as r:
                            if not (r.headers.get('Content-Type') or '').startswith('image/'):
                                abort(404)
                            raw = r.read(8 * 1024 * 1024 + 1)
                    except OSError:
                        abort(404)
                    if len(raw) > 8 * 1024 * 1024:
                        abort(404)
                try:
                    data = _normalize_image(raw)
                except Exception:
                    abort(404)
                IMG_CACHE.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
    resp = send_file(path, mimetype='image/webp', max_age=60 * 60 * 24)
    return resp


@app.get('/cimg/<key>.webp')
def imagen_catalogo(key):
    """Fotos de catálogos de fabricantes, por el mismo proxy: el navegador nunca ve su origen."""
    if not re.fullmatch(r'[0-9a-f]{40}', key):
        abort(404)
    path = IMG_CACHE / f'c{key}.webp'
    if not path.exists():
        url = catalogos.image_url(key)
        if not url or not url.startswith(('https://', 'http://')):
            abort(404)
        with _img_lock:
            if not path.exists():
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (tienda en linea)'})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        if not (r.headers.get('Content-Type') or '').startswith('image/'):
                            abort(404)
                        raw = r.read(8 * 1024 * 1024 + 1)
                except OSError:
                    abort(404)
                if len(raw) > 8 * 1024 * 1024:
                    abort(404)
                try:
                    data = _normalize_image(raw)
                except Exception:
                    abort(404)
                IMG_CACHE.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
    return send_file(path, mimetype='image/webp', max_age=60 * 60 * 24)


# ---------- API pública ------------------------------------------------------------

@app.get('/api/catalogos')
def api_catalogos():
    """Piezas de catálogos de fabricantes con cotización instantánea (precio redondeado y llegada)."""
    q = (request.args.get('q') or '').strip()[:120]
    if len(q) < 3:
        return jsonify(rows=[])
    limited('catalogos', 40, 10)
    local = {}
    for p in catalog():
        for code in (p['numero_parte'], p['sku']):
            k = catalogos.clean_code(code)
            if k:
                local.setdefault(k, p['sku'])
    vehicle = (request.args.get('vehiculo') or '').strip()[:80]
    code_like = bool(re.fullmatch(r'[A-Za-z0-9 .\-/]{4,30}', q)) and sum(ch.isdigit() for ch in q) >= 3
    # El vehículo elegido se agrega solo si la búsqueda no lo menciona ya (y nunca a un número de parte).
    words = [w for w in re.findall(r'[a-záéíóúñ]{3,}', vehicle.lower())]
    mentioned = any(w in q.lower() for w in words)
    text = q if code_like or not vehicle or mentioned else f'{q} {vehicle}'
    rows = catalogos.search_catalogs(text, local)
    for r in rows:
        r['precio'] = money(r.pop('precio_cents'))
        r['url_tienda'] = url_for('producto', sku=r['sku']) if r['sku'] else None
        r['url_pedir'] = url_for('cotizar', pieza=r['nombre'][:80], numero=r['codigo'], marca=r['marca'] or None,
                                 vehiculo=request.args.get('vehiculo') or None)
    return jsonify(rows=rows)


def _ip():
    return request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[0].strip()


def _live_status(code):
    """Estado de la cotización al momento de un número: listo · consultando · sin_precio · sin_consultar."""
    catalogos.refresh_soon()
    q = catalogos.quote(code)
    if q:
        return {'estado': 'listo', 'precio': money(q['precio_cents']), 'llegada': q['llegada']}
    key = catalogos.clean_code(code)
    row = db().execute('SELECT MAX(creado) FROM consultas_proveedor WHERE aceptada=1 AND codigo=? AND creado>=?',
                       (key, int(time.time()) - 900)).fetchone()
    asked = row[0] if row else None
    if not asked:
        return {'estado': 'sin_consultar'}
    elapsed = time.time() - asked
    since = datetime.fromtimestamp(asked - 60).strftime('%Y-%m-%d %H:%M:%S')
    try:
        pending, _done = rexora_link.supplier_status(code, since)
    except (sqlite3.Error, ConnectionError):
        pending = 0
    if (pending or elapsed < 10) and elapsed < 240:
        return {'estado': 'consultando'}
    return {'estado': 'sin_precio'}


@app.route('/api/precio-al-momento', methods=['GET', 'POST'])
def api_precio_al_momento():
    """GET: cómo va la consulta. POST: pedir a los robots de REXORA el precio de un número de parte.
    El cliente solo recibe el precio final redondeado y la llegada; nunca proveedor, precio de compra ni existencia."""
    code = rexora_api.valid_code(request.values.get('codigo') or (request.get_json(silent=True) or {}).get('codigo'))
    if not code:
        return jsonify(estado='invalido'), 400
    status = _live_status(code)
    if request.method == 'GET' or status['estado'] in ('listo', 'consultando'):
        return jsonify(status)
    if not rexora_api.enabled():
        return jsonify(estado='apagado')
    limited('precio', 10, 10)
    s, now_s, ip = rexora_api.settings(), int(time.time()), _ip()
    c = db()
    mine = c.execute('SELECT COUNT(*) FROM consultas_proveedor WHERE ip=? AND creado>=?', (ip, now_s - 3600)).fetchone()[0]
    total = c.execute('SELECT COUNT(*) FROM consultas_proveedor WHERE aceptada=1 AND creado>=?', (now_s - 3600,)).fetchone()[0]
    if mine >= int(s.get('por_cliente_hora') or 3) or total >= int(s.get('por_hora') or 20):
        return jsonify(estado='limite')
    ok = rexora_api.request_search(code)
    with c:
        c.execute('INSERT INTO consultas_proveedor(codigo,ip,aceptada,creado) VALUES (?,?,?,?)', (catalogos.clean_code(code), ip, int(ok), now_s))
    return jsonify(estado='consultando' if ok else 'no_disponible')


@app.get('/api/sugerencias')
def api_sugerencias():
    q = request.args.get('q', '')[:80]
    return jsonify(search.suggest(catalog(), q))


@app.get('/api/vehiculos')
def api_marcas():
    makes = search.vocab()['makes']
    return jsonify(sorted(m for m, models in makes.items() if models))


@app.get('/api/vehiculos/<marca>')
def api_modelos(marca):
    makes = search.vocab()['makes']
    return jsonify(makes.get(marca.upper(), []))


@app.get('/api/motores')
def api_motores():
    return jsonify(search.motors(request.args.get('modelo', '')))


def priced_lines(items):
    """Valida y pone precio y disponibilidad en vivo a las piezas del carrito."""
    clean = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        sku = str(it.get('sku', ''))[:40]
        try:
            qty = max(1, min(99, int(it.get('cantidad', 1))))
        except (TypeError, ValueError):
            continue
        clean[sku] = clean.get(sku, 0) + qty
    found = with_content(list(rexora_link.products_by_sku(list(clean)).values()))
    by_sku = {p['sku']: p for p in found}
    stock = rexora_link_stock(list(by_sku))
    lines = []
    for sku, qty in clean.items():
        p = by_sku.get(sku)
        if not p:
            continue
        qty = min(qty, 99)
        origin = 'tienda' if stock.get(sku, 0) >= qty else 'pedido'
        lines.append({'sku': sku, 'nombre': p['nombre'], 'marca': p['marca'], 'numero_parte': p['numero_parte'],
                      'imagen': p['imagenes'][0] if p['imagenes'] else '', 'categoria': p['categoria'],
                      'icono': search.CATEGORY_BY_SLUG.get(p['categoria'], {}).get('icono', 'p-oilfilter'),
                      'cantidad': qty, 'precio_cents': p['precio_cents'],
                      'total_cents': p['precio_cents'] * qty if p['precio_cents'] is not None else None,
                      'origen': origin, 'disponibilidad': p['disponibilidad'],
                      'url': url_for('producto', sku=sku)})
    return lines


def rexora_link_stock(skus):
    # Existencia exacta solo para decidir en el servidor si va «en tienda» o «sobre pedido». No se envía al navegador.
    if not skus:
        return {}
    with rexora_link.connect() as c:
        marks = ','.join('?' * len(skus))
        return {r[0]: int(r[1]) for r in c.execute(
            'SELECT a.sku, COALESCE((SELECT SUM(b.quantity) FROM balances b JOIN receipts r ON r.id=b.receipt_id WHERE r.article_id=a.id),0) '
            f'FROM articles a WHERE a.active=1 AND a.is_demo=0 AND a.sku IN ({marks})', skus)}


def totals(lines, delivery='tienda'):
    priced = [l for l in lines if l['precio_cents'] is not None]
    subtotal = sum(l['total_cents'] for l in priced)
    shipping = store.pesos(int(config.get('entrega.local.costo_cents') or 0)) if delivery == 'local' else 0
    pct = int(config.get('pedidos.anticipo_pct') or 50)
    on_order = sum(l['total_cents'] for l in priced if l['origen'] == 'pedido')
    deposit = int(math.ceil(on_order * pct / 100 / 100) * 100) if on_order else 0
    return {'subtotal_cents': subtotal, 'envio_cents': shipping, 'total_cents': subtotal + shipping,
            'anticipo_cents': deposit, 'sin_precio': [l for l in lines if l['precio_cents'] is None]}


@app.post('/api/carrito')
def api_carrito():
    data = request.get_json(silent=True) or {}
    lines = priced_lines(data.get('items', []))
    t = totals(lines, data.get('entrega', 'tienda'))
    t['sin_precio'] = [l['sku'] for l in t['sin_precio']]
    for l in lines:
        l['precio'] = money(l['precio_cents'])
        l['total'] = money(l['total_cents'])
    return jsonify(lineas=lines, **t, subtotal=money(t['subtotal_cents']), envio=money(t['envio_cents']),
                   total=money(t['total_cents']), anticipo=money(t['anticipo_cents']))


# ---------- Compra --------------------------------------------------------------------

def _field(name, limit=120):
    return (request.form.get(name) or '').strip()[:limit]


RFC_RE = re.compile(r'^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$')


@app.get('/compra')
def compra():
    return render_template('compra.html', entrega=config.get('entrega'), pago=config.get('pago'),
                           clave=secrets.token_urlsafe(16), errores={}, datos=current_customer() or {})


@app.post('/compra')
def compra_enviar():
    limited('compra', 12, 10)
    errors = {}
    try:
        items = json.loads(request.form.get('items') or '[]')
    except ValueError:
        items = []
    lines = [l for l in priced_lines(items) if l['precio_cents'] is not None]
    if not lines:
        errors['items'] = 'Tu carrito está vacío o sus piezas no tienen precio confirmado.'
    name, phone, email = _field('nombre', 80), digits(_field('telefono', 20)), _field('correo', 120)
    if len(name) < 3:
        errors['nombre'] = 'Escribe tu nombre.'
    if len(phone) != 10:
        errors['telefono'] = 'Escribe 10 dígitos.'
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        errors['correo'] = 'Revisa el correo.'
    delivery = _field('entrega', 10)
    allowed_delivery = ['tienda'] if config.get('entrega.recoger_en_tienda') else []
    if config.get('entrega.local.habilitada'):
        allowed_delivery.append('local')
    if delivery not in allowed_delivery:
        errors['entrega'] = 'Elige cómo recibir tu pedido.'
    address, cp = _field('direccion', 200), digits(_field('cp', 10))
    if delivery == 'local':
        zones = [str(z) for z in config.get('entrega.local.codigos_postales') or []]
        if len(address) < 8:
            errors['direccion'] = 'Escribe la dirección de entrega.'
        if len(cp) != 5 or (zones and cp not in zones):
            errors['cp'] = 'No entregamos en ese código postal.' if len(cp) == 5 else 'Escribe 5 dígitos.'
    payment = _field('pago', 20)
    allowed_pay = [k for k, ok in (('tienda', config.get('pago.en_tienda')), ('transferencia', config.get('pago.transferencia.habilitada'))) if ok]
    if payment not in allowed_pay:
        errors['pago'] = 'Elige una forma de pago.'
    invoice = request.form.get('factura') == '1'
    rfc = _field('rfc', 13).upper()
    fiscal = {k: _field(k, 120) for k in ('razon_social', 'regimen', 'cp_fiscal', 'uso_cfdi')}
    if invoice:
        if not RFC_RE.match(rfc):
            errors['rfc'] = 'Revisa el RFC (12 o 13 caracteres).'
        if len(fiscal['razon_social']) < 3:
            errors['razon_social'] = 'Escribe la razón social.'
        if len(digits(fiscal['cp_fiscal'])) != 5:
            errors['cp_fiscal'] = 'Escribe 5 dígitos.'
    if request.form.get('terminos') != '1':
        errors['terminos'] = 'Acepta los términos para continuar.'
    key = _field('clave', 40)
    if not key:
        errors['items'] = 'La página caducó. Vuelve a intentarlo.'
    if errors:
        return render_template('compra.html', entrega=config.get('entrega'), pago=config.get('pago'), clave=key or secrets.token_urlsafe(16),
                               errores=errors, datos=request.form), 422
    c = db()
    existing = c.execute('SELECT folio FROM pedidos WHERE clave_envio=?', (key,)).fetchone()
    if existing:
        return redirect(url_for('pedido', folio=existing['folio']))
    t = totals(lines, delivery)
    customer = current_customer()
    access = secrets.token_urlsafe(18)
    with c:
        c.execute('BEGIN IMMEDIATE')
        folio = store.next_folio(c, 'pedido', 'W')
        stamp = store.now()
        cur = c.execute('''INSERT INTO pedidos(folio,cliente_id,nombre,telefono,correo,entrega,direccion,cp,pago,factura,rfc,razon_social,regimen,
            cp_fiscal,uso_cfdi,avisos_whatsapp,avisos_correo,notas,estado,subtotal_cents,envio_cents,total_cents,anticipo_cents,clave_envio,creado,actualizado)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (folio, customer['id'] if customer else None, name, phone, email, delivery, address, cp, payment, int(invoice), rfc,
             fiscal['razon_social'], fiscal['regimen'], digits(fiscal['cp_fiscal']), fiscal['uso_cfdi'],
             int(request.form.get('avisos_whatsapp') == '1'), int(request.form.get('avisos_correo') == '1' and bool(email)),
             _field('notas', 500), 'recibido', t['subtotal_cents'], t['envio_cents'], t['total_cents'], t['anticipo_cents'], key, stamp, stamp))
        oid = cur.lastrowid
        for i, l in enumerate(lines, 1):
            c.execute('INSERT INTO pedido_lineas VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                      (oid, i, l['sku'], l['numero_parte'], l['marca'], l['nombre'], l['cantidad'], l['precio_cents'], l['total_cents'],
                       l['origen'], vehicle_label(vehicle_from_cookie())))
        c.execute('INSERT INTO pedido_eventos(pedido_id,estado,texto,creado) VALUES (?,?,?,?)', (oid, 'recibido', store.ESTADOS['recibido'][1], stamp))
        c.execute('INSERT INTO pedido_acceso VALUES (?,?)', (oid, hashlib.sha256(access.encode()).hexdigest()))
    notify_order(oid, 'recibido')
    resp = make_response(redirect(url_for('pedido', folio=folio, nuevo=1)))
    _grant(resp, folio, access)
    return resp


def _grant(resp, folio, access):
    grants = _grants()
    grants[folio] = access
    resp.set_cookie('rx_pedidos', json.dumps(dict(list(grants.items())[-20:])), samesite='Lax', httponly=True,
                    secure=bool(config.get('cookie_segura')), max_age=60 * 60 * 24 * 365)


def _grants():
    try:
        data = json.loads(request.cookies.get('rx_pedidos') or '{}')
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _can_see(order):
    customer = current_customer()
    if customer and order['cliente_id'] == customer['id']:
        return True
    token = _grants().get(order['folio'])
    if not token:
        return False
    row = db().execute('SELECT acceso FROM pedido_acceso WHERE pedido_id=?', (order['id'],)).fetchone()
    return bool(row) and secrets.compare_digest(row['acceso'], hashlib.sha256(token.encode()).hexdigest())


def order_view(order):
    lines = [dict(r) for r in db().execute('SELECT * FROM pedido_lineas WHERE pedido_id=? ORDER BY pos', (order['id'],))]
    events = [dict(r) for r in db().execute('SELECT * FROM pedido_eventos WHERE pedido_id=? ORDER BY id', (order['id'],))]
    late = order['estado'] == 'consiguiendo' and order['fecha_estimada'] and order['fecha_estimada'] < datetime.now().strftime('%Y-%m-%d')
    return dict(order), lines, events, late


@app.get('/pedido/<folio>')
def pedido(folio):
    order = db().execute('SELECT * FROM pedidos WHERE folio=?', (folio,)).fetchone()
    if not order or not _can_see(order):
        return redirect(url_for('seguimiento', folio=folio))
    o, lines, events, late = order_view(order)
    return render_template('pedido.html', o=o, lineas=lines, eventos=events, retraso=late, nuevo=request.args.get('nuevo'),
                           transferencia=config.get('pago.transferencia'))


@app.route('/seguimiento', methods=['GET', 'POST'])
def seguimiento():
    error = ''
    folio = (request.values.get('folio') or '').strip().upper()
    if request.method == 'POST':
        limited('seguimiento', 15, 10)
        last4 = digits(request.form.get('telefono'))[-4:]
        order = db().execute('SELECT * FROM pedidos WHERE folio=?', (folio,)).fetchone()
        if order and len(last4) == 4 and order['telefono'].endswith(last4):
            access = secrets.token_urlsafe(18)
            with db():
                db().execute('INSERT OR REPLACE INTO pedido_acceso VALUES (?,?)', (order['id'], hashlib.sha256(access.encode()).hexdigest()))
            resp = make_response(redirect(url_for('pedido', folio=folio)))
            _grant(resp, folio, access)
            return resp
        error = 'No encontramos un pedido con ese folio y teléfono.'
    mine = []
    for f in _grants():
        row = db().execute('SELECT folio, estado, total_cents, creado FROM pedidos WHERE folio=?', (f,)).fetchone()
        if row:
            mine.append(dict(row))
    return render_template('seguimiento.html', folio=folio, error=error, mios=list(reversed(mine)))


# ---------- Cotizaciones, asesoría y contacto ----------------------------------------

@app.get('/cotizar')
def cotizar():
    pre = {'pieza': request.args.get('pieza', '')[:120], 'numero_parte': request.args.get('numero', '')[:40],
           'vehiculo': request.args.get('vehiculo', '') or vehicle_label(vehicle_from_cookie()), 'sku': request.args.get('sku', '')[:40]}
    c = current_customer()
    if c:
        pre.update(nombre=c['nombre'], telefono=c['telefono'], correo=c['correo'])
    return render_template('cotizar.html', datos=pre, errores={}, clave=secrets.token_urlsafe(16), modo=request.args.get('modo', 'cotizar'),
                           al_momento=_instant(pre['numero_parte']))


def _instant(code):
    """Cotización instantánea para un número de parte (precio redondeado y llegada), recalculada aquí:
    nunca se toma un precio que venga del navegador."""
    if not code or len(catalogos.clean_code(code)) < 3:
        return None
    try:
        return catalogos.quote(code)
    except Exception:
        return None


@app.post('/cotizar')
def cotizar_enviar():
    limited('cotizar', 10, 10)
    errors = {}
    data = {k: _field(k, 300 if k == 'mensaje' else 120) for k in ('nombre', 'telefono', 'correo', 'pieza', 'vehiculo', 'numero_parte', 'vin', 'sku', 'responder_por', 'mensaje', 'clave')}
    data['telefono'] = digits(data['telefono'])
    if len(data['nombre']) < 3:
        errors['nombre'] = 'Escribe tu nombre.'
    if len(data['telefono']) != 10:
        errors['telefono'] = 'Escribe 10 dígitos.'
    if len(data['pieza']) < 3:
        errors['pieza'] = '¿Qué pieza necesitas?'
    if data['vin'] and not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', data['vin'].upper()):
        errors['vin'] = 'El VIN tiene 17 caracteres (sin I, O ni Q).'
    if data['correo'] and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', data['correo']):
        errors['correo'] = 'Revisa el correo.'
    if data['responder_por'] not in ('whatsapp', 'llamada', 'correo'):
        data['responder_por'] = 'whatsapp'
    if data['responder_por'] == 'correo' and not data['correo']:
        errors['correo'] = 'Escribe tu correo para responderte por ese medio.'
    try:
        qty = max(1, min(99, int(request.form.get('cantidad', 1))))
    except ValueError:
        qty = 1
    photo, photo_type = None, ''
    f = request.files.get('foto')
    if f and f.filename:
        raw = f.read(5 * 1024 * 1024 + 1)
        if len(raw) > 5 * 1024 * 1024:
            errors['foto'] = 'La foto debe pesar menos de 5 MB.'
        else:
            try:
                photo, photo_type = _normalize_image(raw), 'image/webp'
            except Exception:
                errors['foto'] = 'Sube una foto JPG, PNG o WebP.'
    if errors or not data['clave']:
        return render_template('cotizar.html', datos=data, errores=errors, clave=data['clave'] or secrets.token_urlsafe(16), modo=request.form.get('modo', 'cotizar'),
                               al_momento=_instant(data['numero_parte'])), 422
    c = db()
    existing = c.execute('SELECT folio FROM cotizaciones WHERE clave_envio=?', (data['clave'],)).fetchone()
    if existing:
        return render_template('gracias.html', tipo='cotizacion', folio=existing['folio'])
    customer = current_customer()
    with c:
        c.execute('BEGIN IMMEDIATE')
        folio = store.next_folio(c, 'cotizacion', 'CW')
        stamp = store.now()
        shown = _instant(data['numero_parte'])
        c.execute('''INSERT INTO cotizaciones(folio,cliente_id,nombre,telefono,correo,pieza,vehiculo,numero_parte,vin,cantidad,sku,responder_por,mensaje,
                     foto,foto_tipo,estado,clave_envio,creado,actualizado,precio_mostrado_cents) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (folio, customer['id'] if customer else None, data['nombre'], data['telefono'], data['correo'], data['pieza'], data['vehiculo'],
                   data['numero_parte'], data['vin'].upper(), qty, data['sku'], data['responder_por'], data['mensaje'], photo, photo_type,
                   'nueva', data['clave'], stamp, stamp, shown['precio_cents'] if shown else None))
    return render_template('gracias.html', tipo='cotizacion', folio=folio, responder_por=data['responder_por'])


@app.get('/cotizacion/<folio>')
def cotizacion(folio):
    row = db().execute('SELECT * FROM cotizaciones WHERE folio=?', (folio,)).fetchone()
    customer = current_customer()
    if not row or not customer or row['cliente_id'] != customer['id']:
        abort(404)
    return render_template('cotizacion.html', q=dict(row))


@app.route('/contacto', methods=['GET', 'POST'])
def contacto():
    errors, data, sent = {}, {}, False
    if request.method == 'POST':
        limited('contacto', 8, 10)
        data = {k: _field(k, 1000 if k == 'mensaje' else 120) for k in ('nombre', 'telefono', 'correo', 'asunto', 'mensaje', 'clave')}
        if len(data['nombre']) < 3:
            errors['nombre'] = 'Escribe tu nombre.'
        if not data['correo'] and len(digits(data['telefono'])) != 10:
            errors['telefono'] = 'Déjanos un teléfono de 10 dígitos o un correo.'
        if data['correo'] and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', data['correo']):
            errors['correo'] = 'Revisa el correo.'
        if len(data['mensaje']) < 5:
            errors['mensaje'] = 'Escribe tu mensaje.'
        if not errors and data['clave']:
            with db():
                db().execute('INSERT OR IGNORE INTO mensajes(nombre,telefono,correo,asunto,mensaje,clave_envio,creado) VALUES (?,?,?,?,?,?,?)',
                             (data['nombre'], digits(data['telefono']), data['correo'], data['asunto'], data['mensaje'], data['clave'], store.now()))
            sent, data = True, {}
    return render_template('contacto.html', errores=errors, datos=data, enviado=sent, clave=secrets.token_urlsafe(16))


AYUDA = {
    'envios': 'Entregas y recolección', 'garantias': 'Garantías y devoluciones', 'pagos': 'Formas de pago',
    'preguntas': 'Preguntas frecuentes', 'privacidad': 'Aviso de privacidad', 'terminos': 'Términos y condiciones',
    'como-comprar': 'Cómo comprar',
}


@app.get('/ayuda/<tema>')
def ayuda(tema):
    if tema not in AYUDA:
        abort(404)
    return render_template('ayuda.html', tema=tema, titulo=AYUDA[tema], temas=AYUDA, entrega=config.get('entrega'), pago=config.get('pago'))


# ---------- Cuenta del cliente -------------------------------------------------------

def _login_response(customer_id, target):
    with db():
        token = store.create_session(db(), 'cliente', customer_id, 24 * 30)
    resp = make_response(redirect(target if target.startswith('/') and not target.startswith('//') else '/cuenta'))
    resp.set_cookie('rx_sesion', token, httponly=True, samesite='Lax', secure=bool(config.get('cookie_segura')), max_age=60 * 60 * 24 * 30)
    return resp


@app.get('/cuenta')
def cuenta():
    c = current_customer()
    if not c:
        return render_template('cuenta_acceso.html', errores={}, datos={}, siguiente=request.args.get('siguiente', '/cuenta'),
                               modo=request.args.get('modo', 'entrar'), aviso=None)
    orders = [dict(r) for r in db().execute('SELECT folio,estado,total_cents,creado FROM pedidos WHERE cliente_id=? ORDER BY id DESC', (c['id'],))]
    quotes = [dict(r) for r in db().execute('SELECT folio,pieza,vehiculo,estado,precio_cents,creado FROM cotizaciones WHERE cliente_id=? ORDER BY id DESC', (c['id'],))]
    return render_template('cuenta.html', pedidos=orders, cotizaciones=quotes, guardado=request.args.get('guardado'),
                           error=request.args.get('error'), enviado=request.args.get('enviado'),
                           correo_activo=bool((config.get('correo_smtp') or {}).get('host')))


def _account_page(errors=None, data=None, mode='entrar', notice=None, status=200):
    return render_template('cuenta_acceso.html', errores=errors or {}, datos=data or {}, siguiente=_field('siguiente', 200) or '/cuenta',
                           modo=mode, aviso=notice), status


def _who(text):
    """Lo que escribió para entrar: ('correo', valor) o ('telefono', 10 dígitos)."""
    text = (text or '').strip()
    if '@' in text:
        return 'correo', text.lower()
    return 'telefono', digits(text)[-10:]


def _rexora_match(phone='', email='', name=''):
    try:
        return rexora_link.find_customer(phone, email, name)
    except (sqlite3.Error, ConnectionError):
        return None


@app.post('/cuenta/entrar')
def cuenta_entrar():
    limited('login', 10, 15)
    raw, password = _field('usuario', 120), request.form.get('contrasena', '')
    kind, value = _who(raw)
    if not value or (kind == 'telefono' and len(value) != 10):
        return _account_page({'usuario': 'Escribe tu teléfono de 10 dígitos o tu correo.'}, {'usuario': raw}, status=422)
    row = db().execute(f'SELECT id,password FROM clientes WHERE {kind}=?', (value,)).fetchone()
    if row:
        if store.check_password(row['password'], password):
            return _login_response(row['id'], _field('siguiente', 200) or '/cuenta')
        return _account_page({'general': 'La contraseña no coincide. Revísala o pídenos ayuda por WhatsApp.'}, {'usuario': raw}, status=401)
    data = {kind: value}
    if _rexora_match(**{'phone' if kind == 'telefono' else 'email': value}):
        # Ya es cliente de la tienda pero aún no tiene cuenta web: solo falta su contraseña.
        return _account_page(data=data, mode='registro', notice='ya_cliente')
    return _account_page(data=data, mode='registro', notice='sin_cuenta')


@app.post('/cuenta/registro')
def cuenta_registro():
    limited('registro', 6, 30)
    data = {'nombre': _field('nombre', 80), 'telefono': digits(_field('telefono', 20))[-10:], 'correo': _field('correo', 120).lower()}
    password = request.form.get('contrasena', '')
    notice = request.form.get('aviso') if request.form.get('aviso') in ('ya_cliente', 'sin_cuenta') else None
    errors = {}
    if len(data['telefono']) != 10:
        errors['telefono'] = 'Escribe tu teléfono de 10 dígitos.'
    if data['correo'] and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', data['correo']):
        errors['correo'] = 'Revisa el correo o déjalo vacío.'
    if len(password) < 8:
        errors['contrasena'] = 'Usa al menos 8 letras o números.'
    if not errors:
        if db().execute('SELECT 1 FROM clientes WHERE telefono=?', (data['telefono'],)).fetchone():
            return _account_page({'general': 'Ya tienes cuenta con ese teléfono. Entra con tu contraseña.'}, {'usuario': data['telefono']}, status=409)
        if data['correo'] and db().execute('SELECT 1 FROM clientes WHERE correo=?', (data['correo'],)).fetchone():
            errors['correo'] = 'Ese correo ya tiene cuenta. Entra con él o déjalo vacío.'
    if errors:
        return _account_page(errors, data, 'registro', notice, 422)
    match = _rexora_match(data['telefono'], data['correo'], data['nombre'])
    with db():
        cur = db().execute("""INSERT INTO clientes(nombre,telefono,correo,password,avisos_whatsapp,avisos_correo,
                              rexora_cliente_id,rexora_vinculo,rexora_coincidencia,creado) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                           (data['nombre'], data['telefono'], data['correo'] or None, store.hash_password(password),
                            int(request.form.get('avisos_whatsapp') == '1'), int(request.form.get('avisos_correo') == '1'),
                            match[0] if match else None, 'pendiente' if match else 'ninguno', match[1] if match else '', store.now()))
    if data['correo']:
        _send_email_check(cur.lastrowid, data['correo'])
    return _login_response(cur.lastrowid, _field('siguiente', 200) or '/cuenta')


def _send_email_check(customer_id, email):
    """Enlace para confirmar el correo. Si el correo de la tienda no está configurado, queda sin confirmar."""
    token = secrets.token_urlsafe(24)
    with db():
        db().execute('DELETE FROM correo_confirmaciones WHERE cliente_id=?', (customer_id,))
        db().execute('INSERT INTO correo_confirmaciones VALUES (?,?,?,?)',
                     (hashlib.sha256(token.encode()).hexdigest(), customer_id, email, int(datetime.now().timestamp()) + 3 * 86400))
    link = request.host_url.rstrip('/') + '/cuenta/confirmar/' + token
    return send_mail(email, 'Confirma tu correo', f'Para confirmar tu correo abre este enlace:\n{link}\n\nSi no creaste una cuenta, ignora este mensaje.')


@app.get('/cuenta/confirmar/<token>')
def cuenta_confirmar(token):
    key = hashlib.sha256(token.encode()).hexdigest()
    row = db().execute('SELECT cliente_id, correo, expira FROM correo_confirmaciones WHERE token=?', (key,)).fetchone()
    ok = bool(row and row['expira'] > datetime.now().timestamp())
    if ok:
        with db():
            db().execute('UPDATE clientes SET correo_confirmado=1 WHERE id=? AND correo=?', (row['cliente_id'], row['correo']))
            db().execute('DELETE FROM correo_confirmaciones WHERE cliente_id=?', (row['cliente_id'],))
    return render_template('confirmado.html', ok=ok), 200 if ok else 410


@app.post('/cuenta/datos')
def cuenta_datos():
    c = current_customer()
    if not c:
        return redirect('/cuenta')
    phone = digits(_field('telefono', 20))[-10:]
    email = _field('correo', 120).lower()
    if len(phone) != 10 or (email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email)):
        return redirect(url_for('cuenta', error='datos'))
    taken = db().execute("SELECT 1 FROM clientes WHERE id<>? AND (telefono=? OR (correo=? AND ?<>''))", (c['id'], phone, email, email)).fetchone()
    if taken:
        return redirect(url_for('cuenta', error='ocupado'))
    changed_email = email != (c['correo'] or '')
    with db():
        db().execute('UPDATE clientes SET nombre=?, telefono=?, correo=?, correo_confirmado=CASE WHEN ? THEN 0 ELSE correo_confirmado END, '
                     'avisos_whatsapp=?, avisos_correo=? WHERE id=?',
                     (_field('nombre', 80), phone, email or None, int(changed_email), int(request.form.get('avisos_whatsapp') == '1'),
                      int(request.form.get('avisos_correo') == '1'), c['id']))
    if changed_email and email:
        _send_email_check(c['id'], email)
    return redirect(url_for('cuenta', guardado=1))


@app.post('/cuenta/confirmar-correo')
def cuenta_reenviar():
    c = current_customer()
    if not c or not c['correo']:
        return redirect('/cuenta')
    limited('correo', 3, 30)
    sent = _send_email_check(c['id'], c['correo'])
    return redirect(url_for('cuenta', enviado=1 if sent else 0))


@app.post('/cuenta/salir')
def cuenta_salir():
    with db():
        store.end_session(db(), request.cookies.get('rx_sesion'))
    resp = make_response(redirect('/'))
    resp.delete_cookie('rx_sesion')
    return resp


# ---------- Avisos -----------------------------------------------------------------------

def send_mail(to, subject, body):
    smtp = config.get('correo_smtp') or {}
    if not smtp.get('host') or not to:
        return False
    msg = EmailMessage()
    msg['From'] = smtp.get('remitente') or smtp.get('usuario')
    msg['To'] = to
    msg['Subject'] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(smtp['host'], int(smtp.get('puerto') or 587), timeout=15) as s:
            s.starttls()
            if smtp.get('usuario'):
                s.login(smtp['usuario'], smtp.get('contrasena', ''))
            s.send_message(msg)
        return True
    except (OSError, smtplib.SMTPException) as e:
        app.logger.warning('No se pudo enviar el correo: %s', e)
        return False


def notify_order(order_id, state, note=''):
    o = db().execute('SELECT * FROM pedidos WHERE id=?', (order_id,)).fetchone()
    if not o or not o['avisos_correo'] or not o['correo']:
        return
    title, text = store.ESTADOS.get(state, (state, ''))
    body = f"Hola {o['nombre']}:\n\nTu pedido {o['folio']} está: {title}.\n{text}\n{note}\n\nConsulta el detalle en la sección Seguimiento con tu folio.\n\n{biz()['nombre']}"
    threading.Thread(target=send_mail, args=(o['correo'], f"Pedido {o['folio']}: {title}", body), daemon=True).start()


# ---------- Panel interno ----------------------------------------------------------------

@app.route('/interno/entrar', methods=['GET', 'POST'])
def staff_login():
    error = ''
    if request.method == 'POST':
        limited('interno', 8, 15)
        row = db().execute('SELECT id,password FROM internos WHERE usuario=?', (_field('usuario'),)).fetchone()
        if row and store.check_password(row['password'], request.form.get('contrasena', '')):
            with db():
                token = store.create_session(db(), 'interno', row['id'], 10)
            target = _field('siguiente', 200)
            resp = make_response(redirect(target if target.startswith('/interno') else '/interno'))
            resp.set_cookie('rx_interno', token, httponly=True, samesite='Strict', secure=bool(config.get('cookie_segura')), path='/interno')
            return resp
        error = 'Usuario o contraseña incorrectos.'
    return render_template('interno/entrar.html', error=error, siguiente=request.args.get('siguiente', '/interno'))


@app.post('/interno/salir')
@staff_only
def staff_logout():
    with db():
        store.end_session(db(), request.cookies.get('rx_interno'))
    resp = make_response(redirect('/'))
    resp.delete_cookie('rx_interno', path='/interno')
    return resp


@app.get('/interno')
@staff_only
def staff_home():
    c = db()
    state = request.args.get('estado', 'abiertos')
    if state == 'abiertos':
        orders = c.execute("SELECT * FROM pedidos WHERE estado NOT IN ('entregado','cancelado') ORDER BY id DESC").fetchall()
    elif state in store.ESTADOS:
        orders = c.execute('SELECT * FROM pedidos WHERE estado=? ORDER BY id DESC', (state,)).fetchall()
    else:
        orders = c.execute('SELECT * FROM pedidos ORDER BY id DESC LIMIT 200').fetchall()
    counts = {r[0]: r[1] for r in c.execute('SELECT estado,count(*) FROM pedidos GROUP BY estado')}
    pending = {
        'cotizaciones': c.execute("SELECT count(*) FROM cotizaciones WHERE estado='nueva'").fetchone()[0],
        'mensajes': c.execute('SELECT count(*) FROM mensajes WHERE atendido=0').fetchone()[0],
    }
    return render_template('interno/pedidos.html', pedidos=[dict(o) for o in orders], estado=state, conteos=counts, pendientes=pending, staff=current_staff())


@app.route('/interno/pedido/<folio>', methods=['GET', 'POST'])
@staff_only
def staff_order(folio):
    c = db()
    order = c.execute('SELECT * FROM pedidos WHERE folio=?', (folio,)).fetchone()
    if not order:
        abort(404)
    if request.method == 'POST':
        new_state = _field('estado', 30)
        note = _field('nota', 400)
        eta = _field('fecha_estimada', 10)
        try:
            paid = int(round(float(request.form.get('pagado') or 0) * 100))
        except ValueError:
            paid = order['pagado_cents']
        if new_state not in store.ESTADOS:
            new_state = order['estado']
        with c:
            c.execute('UPDATE pedidos SET estado=?, fecha_estimada=?, pagado_cents=?, actualizado=? WHERE id=?',
                      (new_state, eta if re.fullmatch(r'\d{4}-\d{2}-\d{2}', eta or '') else order['fecha_estimada'], max(0, paid), store.now(), order['id']))
            if new_state != order['estado'] or note:
                c.execute('INSERT INTO pedido_eventos(pedido_id,estado,texto,creado) VALUES (?,?,?,?)',
                          (order['id'], new_state, note or store.ESTADOS[new_state][1], store.now()))
        if new_state != order['estado']:
            notify_order(order['id'], new_state, note)
        return redirect(url_for('staff_order', folio=folio, guardado=1))
    o, lines, events, late = order_view(order)
    title = store.ESTADOS[o['estado']][0]
    message = f"Hola {o['nombre']}, tu pedido {o['folio']} en {biz()['nombre']}: {title}. {store.ESTADOS[o['estado']][1]}"
    wa = f"https://wa.me/52{o['telefono'][-10:]}?text={quote(message)}" if len(o['telefono']) >= 10 else ''
    return render_template('interno/pedido.html', o=o, lineas=lines, eventos=events, retraso=late, wa=wa, staff=current_staff(),
                           guardado=request.args.get('guardado'))


@app.get('/interno/cotizaciones')
@staff_only
def staff_quotes():
    rows = db().execute('SELECT id,folio,nombre,telefono,pieza,vehiculo,numero_parte,estado,creado,foto IS NOT NULL AS con_foto FROM cotizaciones ORDER BY id DESC LIMIT 300').fetchall()
    return render_template('interno/cotizaciones.html', cotizaciones=[dict(r) for r in rows], staff=current_staff())


@app.route('/interno/cotizacion/<folio>', methods=['GET', 'POST'])
@staff_only
def staff_quote(folio):
    c = db()
    row = c.execute('SELECT * FROM cotizaciones WHERE folio=?', (folio,)).fetchone()
    if not row:
        abort(404)
    if request.method == 'POST':
        try:
            price = store.pesos(int(round(float(request.form.get('precio') or 0) * 100))) or None
        except ValueError:
            price = None
        state = _field('estado', 20)
        with c:
            c.execute('UPDATE cotizaciones SET respuesta=?, precio_cents=?, vigencia=?, estado=?, actualizado=? WHERE id=?',
                      (_field('respuesta', 1000), price, _field('vigencia', 10), state if state in store.ESTADOS_COTIZACION else 'respondida', store.now(), row['id']))
        return redirect(url_for('staff_quote', folio=folio, guardado=1))
    q = dict(row)
    q['con_foto'] = row['foto'] is not None
    q.pop('foto')
    message = f"Hola {q['nombre']}, sobre tu solicitud {q['folio']} ({q['pieza']}): "
    wa = f"https://wa.me/52{q['telefono'][-10:]}?text={quote(message)}" if len(q['telefono']) >= 10 else ''
    return render_template('interno/cotizacion.html', q=q, wa=wa, staff=current_staff(), guardado=request.args.get('guardado'))


@app.get('/interno/cotizacion/<folio>/foto')
@staff_only
def staff_quote_photo(folio):
    row = db().execute('SELECT foto FROM cotizaciones WHERE folio=?', (folio,)).fetchone()
    if not row or row['foto'] is None:
        abort(404)
    return send_file(io.BytesIO(row['foto']), mimetype='image/webp')


@app.route('/interno/mensajes', methods=['GET', 'POST'])
@staff_only
def staff_messages():
    if request.method == 'POST':
        with db():
            db().execute('UPDATE mensajes SET atendido=1 WHERE id=?', (request.form.get('id'),))
        return redirect(url_for('staff_messages'))
    rows = db().execute('SELECT * FROM mensajes ORDER BY atendido, id DESC LIMIT 300').fetchall()
    return render_template('interno/mensajes.html', mensajes=[dict(r) for r in rows], staff=current_staff())


@app.route('/interno/cuentas', methods=['GET', 'POST'])
@staff_only
def staff_accounts():
    """Cuentas web. Las que coinciden con un cliente de REXORA quedan pendientes hasta que un asesor las confirma."""
    temp = None
    if request.method == 'POST':
        cid, action = request.form.get('id', type=int), request.form.get('accion')
        with db():
            if action in ('confirmar', 'rechazar'):
                db().execute("UPDATE clientes SET rexora_vinculo=? WHERE id=? AND rexora_cliente_id IS NOT NULL",
                             ('confirmado' if action == 'confirmar' else 'rechazado', cid))
            elif action == 'contrasena':
                # Contraseña temporal para quien la olvidó; se muestra una sola vez al asesor.
                temp = '-'.join(secrets.token_hex(2) for _ in range(3))
                db().execute('UPDATE clientes SET password=? WHERE id=?', (store.hash_password(temp), cid))
                db().execute("DELETE FROM sesiones WHERE tipo='cliente' AND usuario_id=?", (cid,))
        if not temp:
            return redirect(url_for('staff_accounts', guardado=1))
    rows = [dict(r) for r in db().execute("SELECT id,nombre,telefono,correo,correo_confirmado,rexora_cliente_id,rexora_vinculo,"
                                          "rexora_coincidencia,creado FROM clientes ORDER BY rexora_vinculo<>'pendiente', id DESC LIMIT 500")]
    try:
        rexora = rexora_link.customer_brief({r['rexora_cliente_id'] for r in rows if r['rexora_cliente_id']})
    except (sqlite3.Error, ConnectionError):
        rexora = {}
    return render_template('interno/cuentas.html', cuentas=rows, rexora=rexora, temporal=temp,
                           temporal_id=request.form.get('id', type=int) if temp else None,
                           guardado=request.args.get('guardado'), staff=current_staff())


@app.get('/interno/precios')
@staff_only
def staff_prices():
    """Estado de la consulta de precios al momento y lo que pidieron los clientes."""
    rows = [dict(r) for r in db().execute('SELECT codigo, COUNT(*) n, SUM(aceptada) ok, MAX(creado) ultimo FROM consultas_proveedor '
                                          'GROUP BY codigo ORDER BY ultimo DESC LIMIT 200')]
    for r in rows:
        r['ultimo'] = datetime.fromtimestamp(r['ultimo']).strftime('%Y-%m-%d %H:%M')
    hour = db().execute('SELECT COUNT(*) FROM consultas_proveedor WHERE aceptada=1 AND creado>=?', (int(time.time()) - 3600,)).fetchone()[0]
    s = rexora_api.settings()
    return render_template('interno/precios.html', estado=rexora_api.check(), consultas=rows, hora=hour,
                           por_hora=s.get('por_hora'), por_cliente=s.get('por_cliente_hora'), usuario=s.get('usuario'), url=s.get('url'),
                           staff=current_staff())


@app.route('/interno/catalogo', methods=['GET', 'POST'])
@staff_only
def staff_catalog():
    c = db()
    if request.method == 'POST':
        sku = _field('sku', 40)
        action = _field('accion', 20)
        if not rexora_link.product(sku):
            abort(404)
        with c:
            if action == 'contenido':
                c.execute('INSERT INTO contenido(sku,nombre_publico,descripcion,destacado) VALUES (?,?,?,?) ON CONFLICT(sku) DO UPDATE SET '
                          'nombre_publico=excluded.nombre_publico, descripcion=excluded.descripcion, destacado=excluded.destacado',
                          (sku, _field('nombre_publico', 120), _field('descripcion', 1000), int(request.form.get('destacado') == '1')))
            elif action == 'compat':
                try:
                    y1, y2 = int(request.form.get('anio_desde')), int(request.form.get('anio_hasta'))
                except (TypeError, ValueError):
                    y1 = y2 = 0
                make, model = _field('marca', 40).upper(), _field('modelo', 40).upper()
                state = _field('estado', 20)
                if make and model and 1950 <= y1 <= y2 <= 2035 and state in ('verificada', 'no_compatible'):
                    c.execute('INSERT INTO compatibilidad(sku,marca,modelo,anio_desde,anio_hasta,motor,version,estado,nota,verificado_por,creado) '
                              'VALUES (?,?,?,?,?,?,?,?,?,?,?)', (sku, make, model, y1, y2, _field('motor', 12), _field('version', 40), state,
                                                                _field('nota', 200), current_staff()['usuario'], store.now()))
            elif action == 'quitar_compat':
                c.execute('DELETE FROM compatibilidad WHERE id=? AND sku=?', (request.form.get('id'), sku))
        return redirect(url_for('staff_catalog', sku=sku, guardado=1))
    sku = request.args.get('sku', '')
    products = catalog()
    selected = next((p for p in products if p['sku'] == sku), None)
    extra = store.content(c).get(sku, {}) if selected else {}
    return render_template('interno/catalogo.html', productos=products, p=selected, extra=extra,
                           compat=store.compat_rows(c, sku) if selected else [], marcas_vehiculo=sorted(search.vocab()['makes']),
                           staff=current_staff(), guardado=request.args.get('guardado'))


@app.get('/interno/busquedas')
@staff_only
def staff_searches():
    rows = db().execute('SELECT texto, vehiculo, count(*) veces, max(creado) ultima FROM busquedas_sin_resultado '
                        'GROUP BY lower(texto), vehiculo ORDER BY veces DESC, ultima DESC LIMIT 300').fetchall()
    return render_template('interno/busquedas.html', busquedas=[dict(r) for r in rows], staff=current_staff())


@app.get('/robots.txt')
def robots():
    return app.response_class('User-agent: *\nDisallow: /interno\nDisallow: /cuenta\nDisallow: /pedido\nDisallow: /api\n', mimetype='text/plain')


# ---------- Inicio --------------------------------------------------------------------------

def _secret():
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not SECRET_PATH.exists():
        SECRET_PATH.write_text(secrets.token_hex(32))
    return SECRET_PATH.read_text().strip()


def create_staff():
    import getpass
    store.init()
    user = input('Usuario del panel interno: ').strip()
    pw = getpass.getpass('Contraseña (mínimo 12 caracteres): ')
    if len(user) < 3 or len(pw) < 12:
        print('Usuario de 3+ caracteres y contraseña de 12+ caracteres.')
        return
    with store.connect() as c:
        c.execute('INSERT INTO internos(usuario,password,creado) VALUES (?,?,?) ON CONFLICT(usuario) DO UPDATE SET password=excluded.password',
                  (user, store.hash_password(pw), store.now()))
    print('Listo. Entra en /interno')


app.secret_key = _secret()
store.init()

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8090)
    parser.add_argument('--crear-interno', action='store_true')
    args = parser.parse_args()
    if args.crear_interno:
        create_staff()
    else:
        from waitress import serve
        print(f'REXORA Web en http://{args.host}:{args.port}')
        serve(app, host=args.host, port=args.port, threads=16)
