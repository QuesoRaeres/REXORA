"""Configuración de REXORA Web (config.json). Solo datos del negocio y políticas públicas."""
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PATH = ROOT / 'config.json'

DEFAULTS = {
    # Dónde está REXORA. Se abre en modo solo lectura.
    'rexora_db': 'C:/REXORA/data/rexora.sqlite3',
    'rexora_root': 'C:/REXORA',
    'web_db': str(ROOT / 'data' / 'rexora_web.sqlite3'),
    'negocio': {
        'nombre': '',            # vacío = el nombre comercial que usa REXORA en sus tickets
        'telefono': '',
        'whatsapp': '',          # 10 dígitos; se usa para los enlaces de WhatsApp
        'correo': '',
        'direccion': '',
        'mapa_url': '',          # enlace a Google Maps u otro
        'horario': [],           # p. ej. [["Lunes a viernes", "9:00 a 19:00"], ["Sábado", "9:00 a 14:00"]]
    },
    'precios': {
        'publicar_formula': False,  # False: solo se publica el precio de venta fijo de REXORA
        'vigencia_dias': 7,
    },
    # Consultar precios nuevos con los robots de proveedores de REXORA (por su API, como un usuario más).
    # Requiere un usuario de REXORA solo con permiso «Catálogos y tiendas». Apagado hasta configurarlo.
    'consulta_proveedores': {
        'habilitada': False,
        'url': 'http://127.0.0.1:8088',
        'usuario': '',
        'contrasena': '',
        'por_hora': 20,            # máximo de consultas nuevas por hora para toda la web
        'por_cliente_hora': 3,     # máximo por visitante (dirección IP) por hora
    },
    'existencias': {
        'mostrar_exactas': False,   # False: «Disponible / Últimas piezas / Sobre pedido»
        'ultimas_piezas': 2,
    },
    'pedidos': {
        'anticipo_pct': 50,
        'tiempo_sobre_pedido': '',  # p. ej. «2 a 4 días hábiles». Vacío: «Te confirmamos la fecha»
        'hora_corte': '',           # p. ej. «18:00» para «Recoge hoy»
    },
    'entrega': {
        'recoger_en_tienda': True,
        'local': {'habilitada': False, 'costo_cents': 0, 'codigos_postales': [], 'texto': ''},
    },
    'pago': {
        'en_tienda': True,
        'transferencia': {'habilitada': True, 'banco': '', 'titular': '', 'clabe': ''},
    },
    'correo_smtp': {'host': '', 'puerto': 587, 'usuario': '', 'contrasena': '', 'remitente': ''},
    'fuentes_google': True,
    'cookie_segura': False,  # True cuando el sitio se sirva con HTTPS
}

_cache = {'mtime': None, 'data': DEFAULTS}


def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load():
    try:
        mtime = PATH.stat().st_mtime
    except FileNotFoundError:
        return DEFAULTS
    if _cache['mtime'] != mtime:
        with PATH.open(encoding='utf-8') as f:
            _cache['data'] = _merge(DEFAULTS, json.load(f))
        _cache['mtime'] = mtime
    return _cache['data']


def get(dotted, default=None):
    value = load()
    for part in dotted.split('.'):
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    return value
