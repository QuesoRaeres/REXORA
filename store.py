"""Base propia de REXORA Web: cuentas, pedidos, cotizaciones, mensajes y compatibilidad verificada.
Nunca escribe en la base de REXORA."""
import hashlib
import hmac
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import config

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS clientes(id INTEGER PRIMARY KEY, nombre TEXT NOT NULL DEFAULT '',
  telefono TEXT UNIQUE, correo TEXT UNIQUE COLLATE NOCASE, correo_confirmado INTEGER NOT NULL DEFAULT 0,
  password TEXT NOT NULL, avisos_whatsapp INTEGER NOT NULL DEFAULT 0, avisos_correo INTEGER NOT NULL DEFAULT 0,
  rexora_cliente_id INTEGER, rexora_vinculo TEXT NOT NULL DEFAULT 'ninguno'
    CHECK(rexora_vinculo IN ('ninguno','pendiente','confirmado','rechazado')),
  rexora_coincidencia TEXT NOT NULL DEFAULT '', creado TEXT NOT NULL,
  CHECK(telefono IS NOT NULL OR correo IS NOT NULL));
CREATE TABLE IF NOT EXISTS correo_confirmaciones(token TEXT PRIMARY KEY, cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  correo TEXT NOT NULL, expira INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS internos(id INTEGER PRIMARY KEY, usuario TEXT NOT NULL UNIQUE COLLATE NOCASE, password TEXT NOT NULL, creado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sesiones(token TEXT PRIMARY KEY, tipo TEXT NOT NULL CHECK(tipo IN ('cliente','interno')),
  usuario_id INTEGER NOT NULL, csrf TEXT NOT NULL, expira INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS intentos(clave TEXT PRIMARY KEY, cuenta INTEGER NOT NULL, expira INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS folios(nombre TEXT PRIMARY KEY, valor INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pedidos(id INTEGER PRIMARY KEY, folio TEXT NOT NULL UNIQUE, cliente_id INTEGER REFERENCES clientes(id),
  nombre TEXT NOT NULL, telefono TEXT NOT NULL, correo TEXT NOT NULL DEFAULT '',
  entrega TEXT NOT NULL CHECK(entrega IN ('tienda','local')), direccion TEXT NOT NULL DEFAULT '', cp TEXT NOT NULL DEFAULT '',
  pago TEXT NOT NULL CHECK(pago IN ('tienda','transferencia')),
  factura INTEGER NOT NULL DEFAULT 0, rfc TEXT NOT NULL DEFAULT '', razon_social TEXT NOT NULL DEFAULT '',
  regimen TEXT NOT NULL DEFAULT '', cp_fiscal TEXT NOT NULL DEFAULT '', uso_cfdi TEXT NOT NULL DEFAULT '',
  avisos_whatsapp INTEGER NOT NULL DEFAULT 0, avisos_correo INTEGER NOT NULL DEFAULT 0, notas TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL DEFAULT 'recibido', fecha_estimada TEXT NOT NULL DEFAULT '',
  subtotal_cents INTEGER NOT NULL, envio_cents INTEGER NOT NULL DEFAULT 0, total_cents INTEGER NOT NULL,
  anticipo_cents INTEGER NOT NULL DEFAULT 0, pagado_cents INTEGER NOT NULL DEFAULT 0,
  clave_envio TEXT NOT NULL UNIQUE, cotizacion_id INTEGER, creado TEXT NOT NULL, actualizado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pedido_lineas(pedido_id INTEGER NOT NULL REFERENCES pedidos(id), pos INTEGER NOT NULL,
  sku TEXT NOT NULL DEFAULT '', numero_parte TEXT NOT NULL DEFAULT '', marca TEXT NOT NULL DEFAULT '', nombre TEXT NOT NULL,
  cantidad INTEGER NOT NULL CHECK(cantidad>0), precio_cents INTEGER NOT NULL CHECK(precio_cents>=0),
  total_cents INTEGER NOT NULL, origen TEXT NOT NULL CHECK(origen IN ('tienda','pedido')), vehiculo TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(pedido_id,pos));
CREATE TABLE IF NOT EXISTS pedido_acceso(pedido_id INTEGER PRIMARY KEY REFERENCES pedidos(id), acceso TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pedido_eventos(id INTEGER PRIMARY KEY, pedido_id INTEGER NOT NULL REFERENCES pedidos(id),
  estado TEXT NOT NULL, texto TEXT NOT NULL DEFAULT '', creado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cotizaciones(id INTEGER PRIMARY KEY, folio TEXT NOT NULL UNIQUE, cliente_id INTEGER REFERENCES clientes(id),
  nombre TEXT NOT NULL, telefono TEXT NOT NULL, correo TEXT NOT NULL DEFAULT '', pieza TEXT NOT NULL,
  vehiculo TEXT NOT NULL DEFAULT '', numero_parte TEXT NOT NULL DEFAULT '', vin TEXT NOT NULL DEFAULT '',
  cantidad INTEGER NOT NULL DEFAULT 1, sku TEXT NOT NULL DEFAULT '', responder_por TEXT NOT NULL DEFAULT 'whatsapp',
  mensaje TEXT NOT NULL DEFAULT '', foto BLOB, foto_tipo TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL DEFAULT 'nueva', respuesta TEXT NOT NULL DEFAULT '', precio_cents INTEGER, vigencia TEXT NOT NULL DEFAULT '',
  clave_envio TEXT NOT NULL UNIQUE, creado TEXT NOT NULL, actualizado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mensajes(id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, telefono TEXT NOT NULL DEFAULT '',
  correo TEXT NOT NULL DEFAULT '', asunto TEXT NOT NULL DEFAULT '', mensaje TEXT NOT NULL, atendido INTEGER NOT NULL DEFAULT 0,
  clave_envio TEXT NOT NULL UNIQUE, creado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS compatibilidad(id INTEGER PRIMARY KEY, sku TEXT NOT NULL, marca TEXT NOT NULL, modelo TEXT NOT NULL,
  anio_desde INTEGER NOT NULL, anio_hasta INTEGER NOT NULL, motor TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL CHECK(estado IN ('verificada','no_compatible')), nota TEXT NOT NULL DEFAULT '',
  verificado_por TEXT NOT NULL, creado TEXT NOT NULL, CHECK(anio_desde<=anio_hasta));
CREATE INDEX IF NOT EXISTS compat_sku ON compatibilidad(sku);
CREATE TABLE IF NOT EXISTS contenido(sku TEXT PRIMARY KEY, nombre_publico TEXT NOT NULL DEFAULT '', descripcion TEXT NOT NULL DEFAULT '',
  destacado INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS cache_catalogos(clave TEXT PRIMARY KEY, datos TEXT NOT NULL, creado INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS consultas_proveedor(id INTEGER PRIMARY KEY, codigo TEXT NOT NULL, ip TEXT NOT NULL,
  aceptada INTEGER NOT NULL, creado INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS consultas_proveedor_creado ON consultas_proveedor(creado);
CREATE TABLE IF NOT EXISTS busquedas_sin_resultado(id INTEGER PRIMARY KEY, texto TEXT NOT NULL, vehiculo TEXT NOT NULL DEFAULT '', creado TEXT NOT NULL);
'''

ESTADOS = {
    'recibido': ('Recibido', 'Revisamos tu pedido y te confirmamos precios y compatibilidad.'),
    'confirmado': ('Confirmado', 'Revisamos precios y compatibilidad.'),
    'esperando_anticipo': ('Esperando anticipo', 'Para pedir las piezas al proveedor necesitamos el anticipo.'),
    'consiguiendo': ('Lo estamos consiguiendo', 'Tus piezas sobre pedido están en camino a la tienda.'),
    'listo': ('Listo para recoger', 'Tu pedido te espera en la tienda.'),
    'en_camino': ('En camino', 'Tu pedido va hacia la dirección que indicaste.'),
    'entregado': ('Entregado', 'Gracias por tu compra.'),
    'cancelado': ('Cancelado', 'Este pedido se canceló.'),
}
# Cuentas web y clientes que ya existen en REXORA:
#  - telefono (10 dígitos) o correo; al menos uno. El correo se confirma después.
#  - rexora_cliente_id: cliente de REXORA con el que coincidió el teléfono, el correo o el nombre.
#  - rexora_vinculo: 'pendiente' hasta que un asesor lo confirma en el panel ('confirmado' / 'rechazado').
#    Mientras no se confirme, la cuenta web no ve nada del historial de REXORA.
ESTADOS_COTIZACION = {'nueva': 'En revisión', 'respondida': 'Respondida', 'aceptada': 'Convertida en pedido', 'cerrada': 'Cerrada'}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def connect():
    path = Path(config.get('web_db'))
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA journal_mode=WAL')
    return c


def init():
    with connect() as c:
        _migrate(c)
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute('PRAGMA table_info(cotizaciones)')}
        if 'precio_mostrado_cents' not in cols:
            # Cotización instantánea que vio el cliente al pedir la pieza (el asesor la confirma).
            c.execute('ALTER TABLE cotizaciones ADD COLUMN precio_mostrado_cents INTEGER')


def _migrate(c):
    """Versión anterior de `clientes` (correo obligatorio) → teléfono o correo. Conserva las cuentas."""
    cols = {r[1]: r for r in c.execute('PRAGMA table_info(clientes)')}
    if not cols or 'rexora_vinculo' in cols:
        return
    c.commit()
    c.execute('PRAGMA foreign_keys=OFF')
    try:
        c.execute('BEGIN')
        # Procedimiento recomendado por SQLite: tabla nueva, copiar, borrar la vieja y renombrar la nueva,
        # para que las referencias de pedidos y cotizaciones sigan apuntando a `clientes`.
        start = SCHEMA.index('CREATE TABLE IF NOT EXISTS clientes(')
        c.execute(SCHEMA[start:SCHEMA.index(';', start)].replace('IF NOT EXISTS clientes(', 'clientes_nueva('))
        c.execute("""INSERT INTO clientes_nueva(id,nombre,telefono,correo,password,avisos_whatsapp,avisos_correo,creado)
                     SELECT id,nombre,NULLIF(telefono,''),NULLIF(correo,''),password,avisos_whatsapp,avisos_correo,creado
                     FROM clientes""")
        c.execute('DROP TABLE clientes')
        c.execute('ALTER TABLE clientes_nueva RENAME TO clientes')
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.execute('PRAGMA foreign_keys=ON')


def next_folio(c, name, prefix):
    c.execute('INSERT INTO folios VALUES (?,0) ON CONFLICT(nombre) DO NOTHING', (name,))
    c.execute('UPDATE folios SET valor=valor+1 WHERE nombre=?', (name,))
    value = c.execute('SELECT valor FROM folios WHERE nombre=?', (name,)).fetchone()[0]
    return f'{prefix}-{value:06d}'


# ---------- Contraseñas y sesiones --------------------------------------------

def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return 'scrypt$' + salt.hex() + '$' + digest.hex()


def check_password(stored, password):
    try:
        _, salt, digest = stored.split('$')
        test = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(test.hex(), digest)
    except (ValueError, TypeError):
        return False


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(c, kind, user_id, hours):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    c.execute('DELETE FROM sesiones WHERE expira<?', (int(time.time()),))
    c.execute('INSERT INTO sesiones VALUES (?,?,?,?,?)', (_token_hash(token), kind, user_id, csrf, int(time.time() + hours * 3600)))
    return token


def session(c, token, kind):
    if not token:
        return None
    row = c.execute('SELECT * FROM sesiones WHERE token=? AND tipo=? AND expira>?', (_token_hash(token), kind, int(time.time()))).fetchone()
    return dict(row) if row else None


def end_session(c, token):
    if token:
        c.execute('DELETE FROM sesiones WHERE token=?', (_token_hash(token),))


def too_many(c, key, limit, minutes):
    """Cuenta un intento y avisa si se pasó del límite en la ventana de tiempo."""
    t = int(time.time())
    row = c.execute('SELECT cuenta, expira FROM intentos WHERE clave=?', (key,)).fetchone()
    if not row or row['expira'] < t:
        c.execute('INSERT OR REPLACE INTO intentos VALUES (?,1,?)', (key, t + minutes * 60))
        return False
    c.execute('UPDATE intentos SET cuenta=cuenta+1 WHERE clave=?', (key,))
    return row['cuenta'] + 1 > limit


# ---------- Compatibilidad y contenido ----------------------------------------

def compat_rows(c, sku):
    return [dict(r) for r in c.execute('SELECT * FROM compatibilidad WHERE sku=? ORDER BY marca, modelo, anio_desde', (sku,))]


def compat_for_vehicle(c, sku, vehicle):
    """Busca una verificación registrada que coincida con el vehículo elegido."""
    if not vehicle or not vehicle.get('marca') or not vehicle.get('modelo'):
        return None
    year = vehicle.get('anio')
    for r in compat_rows(c, sku):
        if r['marca'].upper() != vehicle['marca'].upper() or r['modelo'].upper() != vehicle['modelo'].upper():
            continue
        if year and not (r['anio_desde'] <= int(year) <= r['anio_hasta']):
            continue
        if r['motor'] and vehicle.get('motor') and r['motor'].replace(' ', '').upper() != vehicle['motor'].replace(' ', '').upper():
            continue
        return r
    return None


def verified_skus(c, vehicle):
    if not vehicle or not vehicle.get('marca') or not vehicle.get('modelo'):
        return {}
    out = {}
    for r in c.execute('SELECT * FROM compatibilidad WHERE marca=? COLLATE NOCASE AND modelo=? COLLATE NOCASE',
                       (vehicle['marca'], vehicle['modelo'])):
        year = vehicle.get('anio')
        if year and not (r['anio_desde'] <= int(year) <= r['anio_hasta']):
            continue
        if r['motor'] and vehicle.get('motor') and r['motor'].replace(' ', '').upper() != vehicle['motor'].replace(' ', '').upper():
            continue
        out[r['sku']] = r['estado']
    return out


def content(c):
    return {r['sku']: dict(r) for r in c.execute('SELECT * FROM contenido')}


# ---------- Precios al cliente ----------------------------------------------------

def pesos(cents):
    """Redondea hacia arriba a pesos enteros (en centavos). Al cliente nunca se le muestran centavos."""
    if cents is None:
        return None
    return -(-int(cents) // 100) * 100


def money(cents):
    if cents is None:
        return ''
    return '${:,}'.format(pesos(cents) // 100)
