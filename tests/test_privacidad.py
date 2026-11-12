"""Revisa que ninguna página ni API pública muestre datos internos de REXORA.

Uso:  python tests\\test_privacidad.py
Lee la base de REXORA en solo lectura para saber qué NO debe aparecer (proveedores, costos,
ubicaciones, URLs de origen de imágenes) y recorre el sitio con el cliente de pruebas de Flask."""
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, 'C:/REXORA/.packages')

import config  # noqa: E402
import app as web  # noqa: E402


def forbidden_values():
    """Valores internos que jamás deben llegar al navegador."""
    uri = Path(config.get('rexora_db')).resolve().as_uri() + '?mode=ro'
    c = sqlite3.connect(uri, uri=True)
    c.row_factory = sqlite3.Row
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cols = lambda t: {r[1] for r in c.execute(f'PRAGMA table_info({t})')}
    bad = set()
    for t in tables:
        tc = cols(t)
        if 'supplier' in t or 'proveedor' in t:
            for col in ('name', 'nombre', 'business_name', 'rfc', 'tax_id', 'email', 'phone', 'contact', 'notes'):
                if col in tc:
                    bad |= {str(r[0]).strip() for r in c.execute(f'SELECT {col} FROM {t}') if r[0] and len(str(r[0]).strip()) >= 5}
    if 'articles' in tables:
        ac = cols('articles')
        for col in ('location', 'ubicacion', 'supplier', 'supplier_name', 'notes'):
            if col in ac:
                bad |= {str(r[0]).strip() for r in c.execute(f'SELECT {col} FROM articles') if r[0] and len(str(r[0]).strip()) >= 6}
        if 'images_json' in ac:
            for (raw,) in c.execute('SELECT images_json FROM articles'):
                for host in re.findall(r'https?://([^/"\s]+)', raw or ''):
                    bad.add(host)
    if 'locations' in tables:
        bad |= {str(r[0]) for r in c.execute('SELECT token FROM locations') if r[0] and len(str(r[0])) >= 6}
    costs = set()
    if 'articles' in tables and 'price_cents' in cols('articles'):
        # Precio de proveedor (costo real): nunca debe mostrarse.
        costs |= {int(r[0]) for r in c.execute('SELECT price_cents FROM articles WHERE price_cents > 0')}
    if 'receipts' in tables:
        rc = cols('receipts')
        for col in ('unit_cost_cents', 'cost_cents', 'purchase_price_cents'):
            if col in rc:
                costs |= {int(r[0]) for r in c.execute(f'SELECT {col} FROM receipts') if r[0]}
    if 'proveedor_trabajos' in tables:
        # Precios y existencias que leyeron los robots de proveedores: tampoco deben verse.
        for (raw,) in c.execute("SELECT resultado FROM proveedor_trabajos WHERE tipo='buscar' AND resultado IS NOT NULL"):
            try:
                items = json.loads(raw)
            except ValueError:
                continue
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict):
                    continue
                for k in ('precio', 'precio_original'):
                    try:
                        costs.add(int(round(float(it.get(k)) * 100)))
                    except (TypeError, ValueError):
                        pass
                for k in ('imagen', 'url'):
                    for host in re.findall(r'https?://([^/"\s]+)', str(it.get(k) or '')):
                        bad.add(host)
                if it.get('almacen') and len(str(it['almacen'])) >= 5:
                    bad.add(str(it['almacen']))
    c.close()
    # Proveedores con fórmula de precio en REXORA y direcciones de los catálogos.
    sys.path.append(str(Path(config.get('rexora_root')).resolve()))
    try:
        from supplier_pricing import FORMULAS
        bad |= {f['proveedor'] for f in FORMULAS if f['proveedor'].upper() not in ('CENTRO',) and len(f['proveedor']) >= 5}
    except ImportError:
        pass
    try:
        from catalog_sources import SOURCES
        bad |= {re.sub(r'^www\.', '', h) for v in SOURCES.values() for h in re.findall(r'https?://([^/:]+)', v.get('url', ''))}
    except ImportError:
        pass
    return bad, costs


def money(cents):
    return '{:,.2f}'.format(cents / 100)


def rounded(cents):
    # Pesos enteros en que un costo podría aparecer si alguien lo publicara redondeado.
    return {-(-cents // 100), round(cents / 100)}


def amounts(body):
    """Montos enteros mostrados («$1,234» sin centavos) en una respuesta."""
    return {int(m.replace(',', '')) for m in re.findall(r'\$(\d{1,3}(?:,\d{3})*|\d+)(?![\d.,]\d)', body)}


def main():
    bad, costs = forbidden_values()
    published_prices = {p['precio_cents'] for p in web.rexora_link.all_products() if p['precio_cents'] is not None}
    costs -= published_prices
    client = web.app.test_client()
    products = web.rexora_link.all_products()
    pages = ['/', '/refacciones', '/buscar?q=filtro', '/buscar?q=kit+clutch+chevy', '/marcas', '/carrito', '/compra',
             '/cotizar', '/contacto', '/seguimiento', '/ayuda/preguntas', '/cuenta', '/api/sugerencias?q=fil',
             '/api/vehiculos', '/robots.txt']
    pages += [f'/refaccion/{p["sku"]}' for p in products]
    pages += [f'/api/sugerencias?q={p["numero_parte"]}' for p in products[:5]]
    # Catálogos de fabricantes y cotización al momento (incluye un número con precio de proveedor).
    offers = [o['codigo'] for o in web.rexora_link.supplier_offers(30) if o['codigo']][:3]
    pages += ['/api/catalogos?q=balatas+tsuru+2010', '/buscar?q=balatas+tsuru+2010']
    pages += [f'/api/catalogos?q={code}' for code in offers] + [f'/cotizar?numero={code}' for code in offers]
    bodies = {}
    for url in pages:
        r = client.get(url)
        assert r.status_code in (200, 302), f'{url} respondió {r.status_code}'
        bodies[url] = r.get_data(as_text=True)
    r = client.post('/api/carrito', json={'items': [{'sku': p['sku'], 'cantidad': 3} for p in products]})
    bodies['POST /api/carrito'] = r.get_data(as_text=True)
    cart = json.loads(bodies['POST /api/carrito'])
    for line in cart['lineas']:
        assert set(line) <= {'sku', 'nombre', 'marca', 'numero_parte', 'imagen', 'categoria', 'icono', 'cantidad', 'precio_cents',
                             'total_cents', 'origen', 'disponibilidad', 'url', 'precio', 'total'}, line.keys()
        assert line['disponibilidad'].get('cantidad') is None or config.get('existencias.mostrar_exactas')

    # Montos públicos legítimos: precios publicados por cantidad y totales del carrito (pesos enteros).
    legit = {web.store.pesos(c) * q // 100 for c in published_prices for q in range(1, 4)}
    legit |= {web.store.pesos(cart[k]) // 100 for k in ('subtotal_cents', 'total_cents', 'anticipo_cents', 'envio_cents')}
    legit |= {web.store.pesos(l['total_cents']) // 100 for l in cart['lineas'] if l['total_cents'] is not None}
    # Cotizaciones al momento: el precio al cliente ya lleva la fórmula de REXORA (no es el precio del proveedor).
    legit |= {v['precio_cents'] // 100 for v in web.catalogos._offer_index().values()}
    problems = []
    internal_fields = ['price_cents', 'supplier', 'proveedor', 'cost_cents', 'unit_cost', 'location', 'ubicacion', 'receipt', 'images_json',
                       'is_demo', '"id":']
    for url, body in bodies.items():
        low = body.lower()
        for value in bad:
            if value.lower() in low:
                problems.append(f'{url}: aparece dato interno «{value}»')
        for f in internal_fields:
            if f in low and not (f == 'location' and 'location.href' in low):
                problems.append(f'{url}: aparece el campo interno «{f}»')
        shown_amounts = amounts(body) - legit
        for cost in costs:
            if f'${money(cost)}' in body or rounded(cost) & shown_amounts:
                problems.append(f'{url}: aparece un monto igual a un costo de compra o de proveedor ({money(cost)})')
    # El panel interno exige sesión.
    for url in ('/interno', '/interno/catalogo', '/interno/cotizaciones', '/interno/cuentas'):
        r = client.get(url)
        if r.status_code != 302 or '/interno/entrar' not in r.headers.get('Location', ''):
            problems.append(f'{url} no pide inicio de sesión')
    if problems:
        print('\n'.join(sorted(set(problems))))
        print(f'\nFALLÓ: {len(set(problems))} problemas')
        sys.exit(1)
    print(f'OK: {len(bodies)} respuestas revisadas, {len(bad)} valores internos y {len(costs)} costos sin fugas.')


if __name__ == '__main__':
    main()
