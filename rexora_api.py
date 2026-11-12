"""Pedir a REXORA que sus robots consulten el precio de un número de parte con los proveedores.

La web NO escribe en la base de REXORA: entra a la API de REXORA como un usuario más (uno creado
para la tienda en línea, con permiso solo de «Catálogos y tiendas») y pide la consulta igual que lo
haría un vendedor desde el Buscador de Ventas. Así aplican las reglas de REXORA: reutiliza consultas
recientes, limita la cola y respeta la prioridad de los vendedores (la web pide en prioridad baja).

Apagado por defecto. Se activa en config.json → "consulta_proveedores"."""
import hashlib
import http.cookiejar
import json
import re
import threading
import time
import urllib.error
import urllib.request

import config

_lock = threading.Lock()
_state = {'opener': None, 'csrf': None, 'until': 0}
CODE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 .+/-]{2,39}')


def settings():
    return config.get('consulta_proveedores') or {}


def enabled():
    s = settings()
    return bool(s.get('habilitada') and s.get('url') and s.get('usuario') and s.get('contrasena'))


def valid_code(text):
    """Solo números de parte (no descripciones): 4 a 40 caracteres y al menos 3 dígitos."""
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    return text if CODE.fullmatch(text) and len(text) >= 4 and sum(ch.isdigit() for ch in text) >= 3 else None


def _call(opener, method, path, data=None, csrf=None):
    url = settings()['url'].rstrip('/') + path
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers={
        'Content-Type': 'application/json', 'X-REXORA-Client': 'web', **({'X-CSRF-Token': csrf} if csrf else {})})
    try:
        with opener.open(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read() or b'{}')
        except ValueError:
            payload = {}
        return e.code, payload
    except (OSError, ValueError):
        return 0, {}


def _login(force=False):
    with _lock:
        if not force and _state['opener'] and time.time() < _state['until']:
            return _state['opener'], _state['csrf']
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        s = settings()
        status, payload = _call(opener, 'POST', '/api/login', {'username': s['usuario'], 'password': s['contrasena']})
        if status != 200 or not payload.get('csrf'):
            _state.update(opener=None, csrf=None, until=0)
            return None, None
        # La sesión de REXORA dura 8 horas; se renueva antes.
        _state.update(opener=opener, csrf=payload['csrf'], until=time.time() + 7 * 3600)
        return opener, payload['csrf']


def request_search(code):
    """Pide la consulta a todas las tiendas conectadas. Devuelve True si REXORA la aceptó (o reutilizó una reciente)."""
    if not enabled():
        return False
    # Misma clave durante 30 minutos: si se repite, REXORA devuelve la misma consulta en vez de formar otra.
    key = hashlib.sha256(f'web\0{code.upper()}\0{int(time.time() // 1800)}'.encode()).hexdigest()
    data = {'codigo': code, 'request_key': key, 'reutilizar': True, 'prioridad': 'baja'}
    for attempt in (0, 1):
        opener, csrf = _login(force=bool(attempt))
        if not opener:
            return False
        status, _payload = _call(opener, 'POST', '/api/supplier-search-all', data, csrf)
        if status == 200:
            return True
        if status not in (401, 403):
            return False   # cola llena (429), proveedor sin configurar (503), etc.
    return False


def check():
    """Para el panel interno: ¿la web puede entrar a REXORA con el usuario configurado?"""
    if not enabled():
        return 'apagada'
    opener, _ = _login(force=True)
    return 'lista' if opener else 'no_entra'
