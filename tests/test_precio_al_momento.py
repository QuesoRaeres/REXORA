"""Prueba la consulta de precios al momento contra un REXORA simulado (no toca proveedores reales).

Revisa: apagada por defecto, inicio de sesión con la cabecera de REXORA, CSRF, prioridad baja,
límites por visitante y por hora, y que al cliente solo le lleguen estado/precio/llegada."""
import json
import sys
import threading
from pathlib import Path
from wsgiref.simple_server import make_server, WSGIRequestHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402
sys.path.insert(0, str(Path(config.get('rexora_root')) / '.packages'))
import app as web  # noqa: E402
import rexora_api  # noqa: E402

calls = []


def fake_rexora(environ, start):
    path, method = environ['PATH_INFO'], environ['REQUEST_METHOD']
    size = int(environ.get('CONTENT_LENGTH') or 0)
    body = json.loads(environ['wsgi.input'].read(size) or b'{}') if size else {}
    calls.append((method, path, body, environ.get('HTTP_X_REXORA_CLIENT'), environ.get('HTTP_X_CSRF_TOKEN'), environ.get('HTTP_COOKIE')))
    if path == '/api/login':
        ok = environ.get('HTTP_X_REXORA_CLIENT') == 'web' and body.get('username') == 'tiendaweb' and body.get('password') == 'clave-prueba'
        start('200 OK' if ok else '401 Unauthorized', [('Content-Type', 'application/json')] + ([('Set-Cookie', 'rexora_session=abc; Path=/')] if ok else []))
        return [json.dumps({'csrf': 'tok'} if ok else {'error': 'no'}).encode()]
    if path == '/api/supplier-search-all':
        ok = environ.get('HTTP_X_CSRF_TOKEN') == 'tok' and 'rexora_session=abc' in (environ.get('HTTP_COOKIE') or '')
        start('200 OK' if ok else '403 Forbidden', [('Content-Type', 'application/json')])
        return [json.dumps({'jobs': []}).encode()]
    start('404 Not Found', [])
    return [b'']


class Quiet(WSGIRequestHandler):
    def log_message(self, *a):
        pass


def main():
    server = make_server('127.0.0.1', 0, fake_rexora, handler_class=Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}'
    problems = []
    client = web.app.test_client()
    client.get('/')
    csrf = client.get_cookie('rx_csrf').value
    post = lambda code: client.post('/api/precio-al-momento', json={'codigo': code}, headers={'X-CSRF': csrf}).get_json()
    original_load = config.load
    data = json.loads(json.dumps(config.load()))
    config.load = lambda: data
    with web.app.app_context():
        web.db().execute('DELETE FROM consultas_proveedor')
        web.db().execute("DELETE FROM intentos WHERE clave LIKE 'precio:%'")
        web.db().commit()
    try:
        # 1) Apagada por defecto.
        if rexora_api.enabled():
            problems.append('Viene encendida sin configurarla')
        r = post('ZZ99001')
        if r.get('estado') != 'apagado':
            problems.append(f'Apagada debería responder «apagado»: {r}')
        # 2) Sin CSRF no se acepta.
        if client.post('/api/precio-al-momento', json={'codigo': 'ZZ99001'}).status_code != 400:
            problems.append('Acepta la consulta sin CSRF')
        # 3) Encendida contra el REXORA simulado.
        data['consulta_proveedores'] = {
            'habilitada': True, 'url': url, 'usuario': 'tiendaweb', 'contrasena': 'clave-prueba', 'por_hora': 4, 'por_cliente_hora': 3}
        rexora_api._state.update(opener=None, csrf=None, until=0)
        r = post('ZZ99001')
        if r != {'estado': 'consultando'}:
            problems.append(f'Primera consulta: {r}')
        search = [c for c in calls if c[1] == '/api/supplier-search-all']
        if not search or search[0][2].get('prioridad') != 'baja' or search[0][2].get('reutilizar') is not True or search[0][2].get('codigo') != 'ZZ99001':
            problems.append(f'La consulta a REXORA no va en prioridad baja con reutilizar: {search[:1]}')
        if not any(c[1] == '/api/login' and c[3] == 'web' for c in calls):
            problems.append('No inició sesión con la cabecera X-REXORA-Client: web')
        # Repetir el mismo número no vuelve a pedirlo mientras está en curso.
        before = len(search)
        post('ZZ99001')
        if len([c for c in calls if c[1] == '/api/supplier-search-all']) != before:
            problems.append('Repitió la consulta del mismo número')
        # 4) Límite por visitante (3 por hora).
        post('ZZ99002'), post('ZZ99003')
        r = post('ZZ99004')
        if r.get('estado') != 'limite':
            problems.append(f'No aplicó el límite por visitante: {r}')
        # 5) Lo que recibe el cliente: solo el estado (y precio/llegada cuando hay).
        r = client.get('/api/precio-al-momento?codigo=ZZ99001').get_json()
        if set(r) - {'estado', 'precio', 'llegada'}:
            problems.append(f'Responde campos de más: {r}')
        # 6) Usuario equivocado: no entra y no truena.
        data['consulta_proveedores']['contrasena'] = 'mala'
        rexora_api._state.update(opener=None, csrf=None, until=0)
        if rexora_api.check() != 'no_entra':
            problems.append('Con contraseña mala debería decir «no_entra»')
    finally:
        config.load = original_load
        rexora_api._state.update(opener=None, csrf=None, until=0)
        with web.app.app_context():
            web.db().execute('DELETE FROM consultas_proveedor')
            web.db().execute('DELETE FROM intentos')
            web.db().commit()
        server.shutdown()
    if problems:
        print('\n'.join(problems))
        print(f'\nFALLÓ: {len(problems)} problemas')
        sys.exit(1)
    print(f'OK: precio al momento probado contra REXORA simulado ({len(calls)} llamadas).')


if __name__ == '__main__':
    main()
