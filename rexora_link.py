"""Conexión de solo lectura con REXORA.

Este es el único lugar de REXORA Web que abre la base de REXORA. La abre en modo
solo lectura (`mode=ro` + `query_only`), consulta columnas nombradas una por una
(nunca `SELECT *`) y devuelve solo la proyección pública de cada artículo.

Nunca salen de aquí: precio de proveedor, costos, proveedores, recepciones,
facturas, lotes, ubicaciones, unidades QR, movimientos, usuarios ni ajustes.
La existencia se calcula en vivo en cada consulta.
"""
import base64
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

import config

# Columnas de `articles` que este módulo puede leer. Cualquier columna nueva de
# REXORA queda fuera hasta que alguien la agregue aquí a propósito.
_PUBLIC_COLUMNS = ('id', 'sku', 'key', 'brand', 'vehicle_make', 'part_type',
                   'applications', 'characteristics', 'images_json', 'sale_price_cents')

_STOCK_SQL = ('COALESCE((SELECT SUM(b.quantity) FROM balances b JOIN receipts r ON r.id=b.receipt_id '
              'WHERE r.article_id=a.id),0)')


def connect():
    path = Path(config.get('rexora_db')).resolve()
    if not path.exists():
        raise ConnectionError('No se encontró la base de REXORA.')
    c = sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True, timeout=5)
    c.execute('PRAGMA query_only=1')
    c.row_factory = sqlite3.Row
    return c


# ---------- Limpieza de textos -------------------------------------------------

def strip_accents(text):
    return ''.join(ch for ch in unicodedata.normalize('NFD', text) if unicodedata.category(ch) != 'Mn')


_BROKEN = '�'
_KNOWN_FIXES = {}  # palabra dañada -> palabra corregida (se llena con el vocabulario)


def learn_words(words):
    """Recibe el vocabulario del buscador para reparar palabras con caracteres dañados."""
    _KNOWN_FIXES['__vocab__'] = {w.upper() for w in words if w}


def _repair_word(word):
    if _BROKEN not in word:
        return word
    vocab = _KNOWN_FIXES.get('__vocab__', set())
    pattern = re.compile('^' + re.escape(word).replace(re.escape(_BROKEN), '.') + '$')
    for candidate in vocab:
        if len(candidate) == len(word) and pattern.match(candidate):
            return candidate
    stripped = word.replace(_BROKEN, '')
    return stripped


def clean_text(text):
    text = str(text or '')
    words = []
    for word in re.split(r'(\s+)', text):
        words.append(_repair_word(word))
    text = ''.join(words)
    text = text.replace(_BROKEN, ' ')
    # Separadores de catálogo repetidos («/ · 2003 · ·») se vuelven uno solo.
    text = re.sub(r'(?:\s*(?:·|\s/\s|>)\s*)+', ' · ', text)
    text = re.sub(r'\b(\w+)( \1\b)+', r'\1', text)
    text = re.sub(r'\s{2,}', ' ', text)
    return text.strip(' ,;/-·')


# Nombres públicos de los tipos de pieza más comunes. Lo demás se escribe en
# formato de oración a partir del texto de REXORA.
PART_NAMES = {
    'FILTRO ACEITE': 'Filtro de aceite', 'FILTRO AIRE': 'Filtro de aire', 'FILTRO GASOLINA': 'Filtro de gasolina',
    'FILTRO CABINA': 'Filtro de cabina', 'FILTRO COMBUSTIBLE': 'Filtro de combustible',
    'KIT CLUTCH': 'Kit de clutch', 'BUJIA': 'Bujía', 'BALATA': 'Balatas', 'BALATAS': 'Balatas',
    'DISCO FRENO': 'Disco de freno', 'AMORTIGUADOR': 'Amortiguador', 'BOMBA AGUA': 'Bomba de agua',
    'BOMBA GASOLINA': 'Bomba de gasolina', 'BANDA': 'Banda', 'BOBINA': 'Bobina', 'TERMINAL': 'Terminal de dirección',
    'TERMINAL DIRECCION': 'Terminal de dirección', 'ROTULA': 'Rótula', 'HORQUILLA': 'Horquilla', 'BUJE': 'Buje',
    'BALERO': 'Balero', 'MAZA': 'Maza', 'RADIADOR': 'Radiador', 'TERMOSTATO': 'Termostato', 'COLLARIN': 'Collarín',
    'CILINDRO CLUTCH': 'Cilindro de clutch', 'JUNTA': 'Junta', 'SOPORTE MOTOR': 'Soporte de motor',
    'BIELETA': 'Bieleta', 'SENSOR': 'Sensor', 'BATERIA': 'Batería', 'MANGUERA': 'Manguera',
}


def part_display(part_type):
    raw = strip_accents(clean_text(part_type)).upper()
    if raw in PART_NAMES:
        return PART_NAMES[raw]
    text = clean_text(part_type).lower()
    return text[:1].upper() + text[1:] if text else 'Refacción'


def _clean_applications(text, brand):
    text = clean_text(text)
    if brand:
        text = re.sub(r'(?i)\b' + re.escape(brand) + r'\b', ' ', text)
    text = re.sub(r'(?i)\bpara\b', ' ', text)
    text = re.sub(r'\s{2,}', ' ', text).strip(' ,;/-')
    return text


# ---------- Imágenes ----------------------------------------------------------

def _image_refs(images_json):
    try:
        items = json.loads(images_json or '[]')
    except ValueError:
        return []
    refs = []
    for item in items:
        if isinstance(item, dict):
            item = item.get('url') or item.get('src') or ''
        if isinstance(item, str) and (item.startswith(('https://', 'http://', 'data:image/', '/api/article-images/'))):
            refs.append(item)
    return refs


def image_source(sku, index):
    """Devuelve ('bytes', datos) o ('url', dirección) de la imagen N del artículo.
    Solo lo usa el servidor; la dirección original nunca llega al navegador."""
    with connect() as c:
        row = c.execute('SELECT id, images_json FROM articles WHERE sku=? AND active=1 AND is_demo=0', (sku,)).fetchone()
        if not row:
            return None
        refs = _image_refs(row['images_json'])
        if not 0 <= index < len(refs):
            return None
        ref = refs[index]
        if ref.startswith('data:image/'):
            try:
                return 'bytes', base64.b64decode(ref.split(',', 1)[1])
            except (ValueError, IndexError):
                return None
        if ref.startswith('/api/article-images/'):
            key = ref.rsplit('/', 1)[-1]
            blob = c.execute('SELECT content FROM article_images WHERE id=? AND article_id=?', (key, row['id'])).fetchone()
            return ('bytes', bytes(blob[0])) if blob else None
        return 'url', ref


# ---------- Precio y existencia -----------------------------------------------

def _public_price(c, row):
    """Precio al público con IVA, en centavos, o None si no hay precio publicable.
    Por defecto solo se publica el precio de venta fijo que el negocio capturó en REXORA."""
    if row['sale_price_cents'] is not None:
        return _whole(int(row['sale_price_cents']))
    if not config.get('precios.publicar_formula'):
        return None
    return _whole(_formula_price(c, row['id']))


def _whole(cents):
    # Pesos enteros, redondeando hacia arriba: el cliente nunca ve centavos.
    return None if cents is None else -(-int(cents) // 100) * 100


def _formula_price(c, article_id):
    # Solo si el negocio lo habilita en config.json. El cálculo ocurre aquí y
    # únicamente sale el resultado final, igual que en el mostrador de REXORA.
    import sys
    from datetime import datetime, timezone
    root = str(Path(config.get('rexora_root')).resolve())
    if root not in sys.path:
        sys.path.append(root)
    try:
        from supplier_pricing import FORMULAS, priced
    except ImportError:
        return None
    r = c.execute('SELECT a.price_cents, a.brand, a.price_checked, s.name FROM articles a '
                  'LEFT JOIN suppliers s ON s.id=a.preferred_supplier_id WHERE a.id=?', (article_id,)).fetchone()
    if not r or r['price_cents'] is None or not r['name']:
        return None
    days = int(config.get('precios.vigencia_dias') or 7)
    try:
        checked = datetime.fromisoformat(r['price_checked'].replace('Z', '+00:00'))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - checked).days > days:
            return None
    except (AttributeError, ValueError):
        return None
    target = re.sub(r'[^A-Z]', '', r['name'].upper())
    formula = next((f['id'] for f in FORMULAS if f['marca'] == 'General' and re.sub(r'[^A-Z]', '', f['proveedor'].upper()) == target), None)
    if not formula:
        return None
    from decimal import Decimal
    result = priced({'precio': str(Decimal(r['price_cents']) / 100), 'marca': r['brand'] or ''}, formula)
    if result.get('precio_final') is None:
        return None
    return int((Decimal(result['precio_final']) * 100).to_integral_value())


def availability(stock):
    """Convierte la existencia real en lo que ve el cliente."""
    last = int(config.get('existencias.ultimas_piezas') or 2)
    exact = bool(config.get('existencias.mostrar_exactas'))
    if stock <= 0:
        state, label = 'pedido', 'Sobre pedido'
    elif stock <= last:
        state, label = 'ultimas', f'Últimas {stock} piezas' if exact or stock > 1 else 'Última pieza'
    else:
        state, label = 'disponible', f'{stock} disponibles' if exact else 'Disponible en tienda'
    return {'estado': state, 'texto': label, 'cantidad': stock if exact else None}


# ---------- Proyección pública -------------------------------------------------

def _years(text):
    """Rangos de años que menciona un texto de aplicación (p. ej. 00-09, 1985-1993, 04/08)."""
    out = []
    for a, b in re.findall(r'(?<!\d)((?:19|20)?\d{2})\s*[-/]\s*((?:19|20)?\d{2})(?!\d)', text):
        y1, y2 = _year(a), _year(b)
        if y1 and y2 and y1 <= y2 and y2 - y1 < 45:
            out.append((y1, y2))
    for y in re.findall(r'(?<![\d.])((?:19|20)\d{2})(?![\d.])', text):
        out.append((int(y), int(y)))
    return out


def _year(token):
    n = int(token)
    if len(token) == 4:
        return n if 1950 <= n <= 2035 else None
    return 2000 + n if n <= 35 else 1900 + n


def _project(c, row, stock):
    brand = clean_text(row['brand']).upper()
    part = part_display(row['part_type'])
    refs = _image_refs(row['images_json'])
    apps = _clean_applications(row['applications'], brand)
    return {
        'id': row['id'],
        'sku': row['sku'],
        'numero_parte': clean_text(row['key']),
        'marca': brand,
        'tipo': strip_accents(clean_text(row['part_type'])).upper(),
        'tipo_nombre': part,
        'nombre': ' '.join(x for x in (part, brand) if x),
        'marca_vehiculo': clean_text(row['vehicle_make']).upper(),
        'aplicacion': apps,
        'aplicacion_anios': _years(apps),
        'caracteristicas': _characteristics(row['characteristics']),
        'imagenes': [f'/img/{row["sku"]}/{i}.webp' for i in range(len(refs))],
        'precio_cents': _public_price(c, row),
        'disponibilidad': availability(int(stock)),
    }


def _characteristics(text):
    text = clean_text(text)
    if not text:
        return []
    rows = []
    for part in re.split(r'[;\n|]+', text):
        if ':' in part:
            k, v = part.split(':', 1)
            if k.strip() and v.strip():
                rows.append((k.strip().capitalize(), v.strip()))
        elif part.strip():
            rows.append(('Dato', part.strip()))
    return rows[:30]


_SELECT = 'SELECT ' + ','.join('a.' + col for col in _PUBLIC_COLUMNS) + f', {_STOCK_SQL} AS stock FROM articles a WHERE a.active=1 AND a.is_demo=0'


def all_products():
    with connect() as c:
        return [_project(c, r, r['stock']) for r in c.execute(_SELECT + ' ORDER BY a.sku')]


def product(sku):
    with connect() as c:
        r = c.execute(_SELECT + ' AND a.sku=?', (sku,)).fetchone()
        return _project(c, r, r['stock']) if r else None


def products_by_sku(skus):
    skus = [s for s in dict.fromkeys(skus) if isinstance(s, str)][:100]
    if not skus:
        return {}
    with connect() as c:
        marks = ','.join('?' * len(skus))
        return {r['sku']: _project(c, r, r['stock']) for r in c.execute(_SELECT + f' AND a.sku IN ({marks})', skus)}


def codes():
    """Códigos de búsqueda de cada artículo (clave, SKU y códigos alternos registrados)."""
    with connect() as c:
        out = {}
        for code, sku in c.execute('SELECT k.code, a.sku FROM article_codes k JOIN articles a ON a.id=k.article_id '
                                   'WHERE a.active=1 AND a.is_demo=0'):
            out.setdefault(sku, set()).add(code)
        return out


def equivalents(article_id):
    """Equivalencias registradas por el negocio en REXORA (confirmadas)."""
    with connect() as c:
        ids = [r[0] for r in c.execute('SELECT equivalent_id FROM article_equivalents WHERE article_id=? '
                                       'UNION SELECT article_id FROM article_equivalents WHERE equivalent_id=?',
                                       (article_id, article_id))]
        if not ids:
            return []
        marks = ','.join('?' * len(ids))
        return [_project(c, r, r['stock']) for r in c.execute(_SELECT + f' AND a.id IN ({marks})', ids)]


def business_name():
    """Nombre comercial que REXORA imprime en sus tickets (dato público)."""
    try:
        with connect() as c:
            row = c.execute("SELECT value FROM pos_settings WHERE key='business'").fetchone()
            return (row[0] or '').strip() if row else ''
    except (sqlite3.Error, ConnectionError):
        return ''


# ---------- Precios de proveedores (para cotización instantánea) -------------------

def supplier_offers(days):
    """Ofertas que los robots de REXORA consultaron en los últimos `days` días.
    Solo lectura. Devuelve únicamente lo necesario para calcular el precio al cliente;
    el proveedor se usa para elegir su fórmula y nunca sale de este servidor."""
    from datetime import datetime, timedelta
    since = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    out = []
    with connect() as c:
        rows = c.execute("SELECT proveedor, resultado FROM proveedor_trabajos WHERE tipo='buscar' AND estado='listo' "
                         "AND terminado_en>=? AND resultado IS NOT NULL", (since,)).fetchall()
    for r in rows:
        try:
            items = json.loads(r['resultado'])
        except ValueError:
            continue
        if not isinstance(items, list):
            continue
        for p in items:
            if not isinstance(p, dict) or p.get('es_equivalencia'):
                continue
            out.append({'proveedor': r['proveedor'] or 'jigafra', 'codigo': str(p.get('codigo') or ''),
                        'precio': p.get('precio'), 'existencia': p.get('existencia'),
                        'marca': p.get('marca') or '', 'descripcion': str(p.get('descripcion') or '')})
    return out


def supplier_names():
    """Nombres de proveedores, solo para quitarlos de cualquier texto que llegue al cliente."""
    with connect() as c:
        return [r[0] for r in c.execute('SELECT name FROM suppliers') if r[0]]


# ---------- Clientes ya registrados en REXORA -------------------------------------

def find_customer(phone='', email='', name=''):
    """¿Ya es cliente de REXORA? Devuelve (id, 'telefono'|'correo'|'nombre') o None.
    Solo lee id, teléfono, correo y nombre para comparar; ningún dato del cliente sale de aquí."""
    phone = re.sub(r'\D', '', phone or '')[-10:]
    email = (email or '').strip().lower()
    name_key = ' '.join(strip_accents(name or '').upper().split())
    with connect() as c:
        rows = c.execute('SELECT id, phone, email, name FROM customers WHERE active=1').fetchall()
    by_name = []
    for r in rows:
        if len(phone) == 10 and re.sub(r'\D', '', r['phone'] or '')[-10:] == phone:
            return r['id'], 'telefono'
        if email and (r['email'] or '').strip().lower() == email:
            return r['id'], 'correo'
        if len(name_key) >= 8 and ' ' in name_key and ' '.join(strip_accents(r['name'] or '').upper().split()) == name_key:
            by_name.append(r['id'])
    # Por nombre solo cuenta si hay exactamente uno (dos «Juan Pérez» no se adivinan).
    return (by_name[0], 'nombre') if len(by_name) == 1 else None


def customer_brief(ids):
    """Solo para el panel interno: nombre, teléfono y correo del cliente de REXORA con el que coincidió una cuenta web."""
    ids = [int(i) for i in ids if i]
    if not ids:
        return {}
    with connect() as c:
        marks = ','.join('?' * len(ids))
        return {r['id']: dict(r) for r in c.execute(f'SELECT id, name, phone, email FROM customers WHERE id IN ({marks})', ids)}


def supplier_status(code, since):
    """Estado de las consultas a proveedores de ese número desde `since` (texto 'AAAA-MM-DD HH:MM:SS').
    Devuelve (pendientes, terminadas). Solo lectura; no sale nada más."""
    key = re.sub(r'[^A-Z0-9]', '', (code or '').upper())
    pending = done = 0
    with connect() as c:
        for consulta, estado in c.execute("SELECT consulta, estado FROM proveedor_trabajos WHERE tipo='buscar' AND creado_en>=?", (since,)):
            if re.sub(r'[^A-Z0-9]', '', (consulta or '').upper()) != key:
                continue
            if estado in ('cola', 'ejecutando'):
                pending += 1
            else:
                done += 1
    return pending, done
