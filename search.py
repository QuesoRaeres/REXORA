"""Buscador universal de REXORA Web.

Entiende en un solo campo: número de parte, SKU, nombre de la pieza, marca del fabricante
y vehículo (marca, modelo, año y motor), con alias y corrección de mostrador.
El vocabulario sale de los archivos de REXORA (`vehiculos.json` y `data/diccionario.json`),
que no contienen precios, costos ni proveedores.
"""
import json
import re
from pathlib import Path

import config
import rexora_link
from rexora_link import strip_accents

# ---------- Categorías de la tienda -------------------------------------------
# slug, nombre, ícono, palabras del tipo de pieza que caen en la categoría
CATEGORIES = [
    ('frenos', 'Frenos', 'p-pads', ['BALATA', 'DISCO FRENO', 'DISCO DE FRENO', 'TAMBOR', 'ZAPATA', 'CALIPER', 'MORDAZA', 'CILINDRO RUEDA', 'BOMBA FRENO', 'MANGUERA FRENO', 'SENSOR ABS', 'FRENO']),
    ('suspension', 'Suspensión', 'p-shock', ['AMORTIGUADOR', 'BUJE', 'ROTULA', 'HORQUILLA', 'BIELETA', 'RESORTE', 'MUELLE', 'BASE AMORTIGUADOR', 'SOPORTE AMORTIGUADOR', 'BARRA ESTABILIZADORA', 'TORNILLO ESTABILIZADOR', 'MAZA', 'BALERO']),
    ('direccion', 'Dirección', 'p-tierod', ['TERMINAL', 'CREMALLERA', 'BOMBA DIRECCION', 'CAJA DIRECCION', 'BARRA AXIAL', 'AXIAL', 'BRAZO PITMAN', 'BRAZO LOCO']),
    ('motor', 'Motor', 'p-belt', ['BANDA', 'DISTRIBUCION', 'JUNTA', 'EMPAQUE', 'SOPORTE MOTOR', 'BOMBA ACEITE', 'PISTON', 'VALVULA', 'RETEN', 'TENSOR', 'POLEA', 'CADENA', 'METAL', 'ANILLO', 'CARTER', 'BOMBA GASOLINA', 'INYECTOR']),
    ('filtros', 'Filtros', 'p-oilfilter', ['FILTRO']),
    ('encendido', 'Encendido', 'p-plug', ['BUJIA', 'BOBINA', 'CABLE BUJIA', 'CABLES BUJIA', 'DISTRIBUIDOR', 'TAPA DISTRIBUIDOR', 'ROTOR']),
    ('electrico', 'Eléctrico', 'p-battery', ['BATERIA', 'ALTERNADOR', 'MARCHA', 'SENSOR', 'FOCO', 'CHICOTE', 'RELEVADOR', 'FUSIBLE', 'INTERRUPTOR', 'SWITCH', 'REGULADOR']),
    ('enfriamiento', 'Enfriamiento', 'p-waterpump', ['BOMBA AGUA', 'RADIADOR', 'TERMOSTATO', 'MANGUERA', 'VENTILADOR', 'DEPOSITO', 'TAPON RADIADOR', 'MOTOVENTILADOR']),
    ('embrague', 'Embrague', 'p-clutch', ['KIT CLUTCH', 'CLUTCH', 'COLLARIN', 'CILINDRO CLUTCH', 'PLATO', 'DISCO CLUTCH', 'VOLANTE', 'HORQUILLA CLUTCH']),
]
CATEGORY_BY_SLUG = {c[0]: {'slug': c[0], 'nombre': c[1], 'icono': c[2]} for c in CATEGORIES}


def category_of(tipo):
    t = ' ' + strip_accents(tipo or '').upper() + ' '
    best = None
    for slug, _name, _icon, words in CATEGORIES:
        for w in words:
            if (' ' + w + ' ') in t or t.strip().startswith(w):
                if best is None or len(w) > best[1]:
                    best = (slug, len(w))
    return best[0] if best else 'otras'


# Términos de mostrador → tipo de pieza (tomado de los sinónimos de REXORA).
SYNONYMS = {
    'PASTILLA': 'BALATA', 'PASTILLAS': 'BALATA', 'BALATAS': 'BALATA', 'EMBRAGUE': 'CLUTCH', 'CLOCH': 'CLUTCH', 'CLUCH': 'CLUTCH',
    'CORREA': 'BANDA', 'RODAMIENTO': 'BALERO', 'EMPAQUE': 'JUNTA', 'BUJIAS': 'BUJIA', 'AMORTIGUADORES': 'AMORTIGUADOR',
    'FILTROS': 'FILTRO', 'TERMINALES': 'TERMINAL', 'ROTULAS': 'ROTULA', 'BUJES': 'BUJE', 'DISCOS': 'DISCO',
    'BALEROS': 'BALERO', 'BOBINAS': 'BOBINA', 'BANDAS': 'BANDA',
    'AFINACION': 'BUJIA', 'BRAKE': 'BALATA', 'PAD': 'BALATA', 'PLUG': 'BUJIA', 'SPARK': 'BUJIA', 'SHOCK': 'AMORTIGUADOR',
}
STOP = set('DE DEL LA EL LOS LAS PARA CON Y EN UN UNA MI POR A AL'.split())

_vocab = {'mtime': None}


def _norm(text):
    return re.sub(r'\s+', ' ', strip_accents(str(text or '')).upper().replace('-', ' ')).strip()


def compact(text):
    return re.sub(r'[^A-Z0-9]', '', strip_accents(str(text or '')).upper())


def phon(word):
    """Clave fonética de mostrador: S/C/Z, B/V, Y/I, LL, H muda y letras dobles."""
    w = strip_accents(word).upper()
    w = re.sub(r'(?<=[AEIOU])H|^H', '', w)
    w = w.replace('LL', 'Y').replace('QU', 'K').replace('CE', 'SE').replace('CI', 'SI').replace('Z', 'S')
    w = re.sub(r'C(?=[AOU]|$)', 'K', w)
    w = w.replace('V', 'B').replace('Y', 'I').replace('W', 'U')
    return re.sub(r'(.)\1+', r'\1', w)


def _paths():
    root = Path(config.get('rexora_root'))
    return root / 'vehiculos.json', root / 'data' / 'diccionario.json'


def vocab():
    vpath, dpath = _paths()
    try:
        mtime = (vpath.stat().st_mtime, dpath.stat().st_mtime if dpath.exists() else 0)
    except FileNotFoundError:
        mtime = None
    if _vocab.get('mtime') == mtime and 'makes' in _vocab:
        return _vocab
    vehicles = json.loads(vpath.read_text(encoding='utf-8')) if vpath.exists() else {}
    dic = json.loads(dpath.read_text(encoding='utf-8')) if dpath.exists() else {}
    makes, aliases = {}, {}
    for make, data in vehicles.items():
        models = sorted((data.get('modelos') or {}).keys())
        makes[make] = models
        for a in [make] + list(data.get('alias') or []):
            aliases.setdefault(_norm(a), ('marca', make, None))
        for model, mdata in (data.get('modelos') or {}).items():
            for a in [model] + list((mdata or {}).get('alias') or []):
                key = _norm(a)
                # Un modelo de solo números o de 1–2 letras cuenta solo si también se escribe la marca.
                weak = key.isdigit() or len(key) <= 2
                current = aliases.get(key)
                if current and current[0] == 'marca':
                    continue
                aliases.setdefault(key, ('modelo_debil' if weak else 'modelo', make, model))
    pieces = set(_norm(p) for p in (dic.get('piezas') or {}))
    pieces |= {_norm(p) for p in rexora_link.PART_NAMES}
    brands = {_norm(b) for b in (dic.get('marcas_producto') or {})}
    words = {_norm(w) for w in (dic.get('palabras') or {})}
    words |= {w for p in pieces for w in p.split()} | {w for a in aliases for w in a.split()} | brands
    equiv = {}
    for pair in dic.get('equivalencias') or []:
        if isinstance(pair, list) and len(pair) == 2:
            a, b = compact(pair[0]), compact(pair[1])
            equiv.setdefault(a, set()).add(b)
            equiv.setdefault(b, set()).add(a)
    phon_index = {}
    for w in words:
        if len(w) >= 4 and not any(ch.isdigit() for ch in w):
            phon_index.setdefault(phon(w), w)
    rexora_link.learn_words(words)
    _vocab.update(mtime=mtime, makes=makes, aliases=aliases, pieces=pieces, brands=brands, words=words,
                  phon=phon_index, motores=dic.get('motores') or {}, equiv=equiv)
    return _vocab


def make_aliases(make):
    v = vocab()
    return {a for a, (kind, m, _) in v['aliases'].items() if kind == 'marca' and m == make} | {_norm(make)}


def model_aliases(make, model):
    v = vocab()
    return {a for a, (kind, m, mo) in v['aliases'].items() if kind.startswith('modelo') and m == make and mo == model} | {_norm(model)}


def motors(model):
    data = vocab()['motores'].get(_norm(model)) or {}
    out = []
    for disp, cyl in sorted(data.items(), key=lambda kv: -sum(kv[1].values())):
        common = max((k for k in cyl if k != '?'), key=lambda k: cyl[k], default='')
        out.append({'motor': f'{disp} L', 'cilindros': common})
    return out[:8]


# ---------- Interpretación de la consulta -------------------------------------

def _correct(word, known):
    v = vocab()
    if word in known or len(word) < 4 or any(ch.isdigit() for ch in word):
        return word
    candidate = v['phon'].get(phon(word))
    if candidate and candidate != word:
        return candidate
    if len(word) >= 6:
        for w in v['words']:
            if abs(len(w) - len(word)) <= 1 and w[:2] == word[:2] and _distance1(w, word):
                return w
    return word


def _distance1(a, b):
    if a == b:
        return True
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


def parse(query):
    v = vocab()
    text = _norm(query)
    out = {'texto': query.strip(), 'codigos': [], 'marca': None, 'modelo': None, 'anio': None, 'motor': None,
           'pieza': None, 'fabricante': None, 'categoria': None, 'palabras': [], 'correcciones': [], 'codigo_completo': ''}
    if not text:
        return out
    # Toda la consulta como un solo código («gp 28m», «RX-0000005», «W 712/95»).
    whole = compact(query)
    if re.search(r'\d', whole) and 3 <= len(whole) <= 24 and len(text.split()) <= 4:
        out['codigo_completo'] = whole
    m = re.search(r'(?<![\d.])(\d\.\d)\s*L?\b', text)
    if m:
        out['motor'] = m.group(1) + ' L'
        text = (text[:m.start()] + ' ' + text[m.end():]).strip()
    m = re.search(r'(?<!\d)(19[5-9]\d|20[0-3]\d)(?!\d)', text)
    if m:
        out['anio'] = int(m.group(1))
        text = (text[:m.start()] + ' ' + text[m.end():]).strip()
    tokens = [t for t in text.split() if t]
    known = v['words'] | set(v['aliases']) | v['pieces'] | v['brands']
    i, used = 0, []
    while i < len(tokens):
        matched = False
        for size in (3, 2, 1):
            chunk = ' '.join(tokens[i:i + size])
            if len(tokens[i:i + size]) < size:
                continue
            hit = v['aliases'].get(chunk)
            if hit and (hit[0] != 'modelo_debil' or out['marca'] == hit[1] or any(v['aliases'].get(t, ('',))[0] == 'marca' and v['aliases'][t][1] == hit[1] for t in tokens)):
                kind, make, model = hit
                out['marca'] = out['marca'] or make
                if model:
                    out['modelo'] = model
                i += size
                matched = True
                break
        if matched:
            continue
        tok = tokens[i]
        if re.search(r'\d', tok) and re.search(r'[A-Z]|\d{4,}|\d/\d', tok) and len(compact(tok)) >= 3:
            # Número de parte; se juntan piezas separadas por espacio («W 712/95», «P 06 036»).
            code = tok
            j = i + 1
            while j < len(tokens) and re.fullmatch(r'[A-Z]{0,2}\d[\dA-Z/.]*', tokens[j]):
                code += tokens[j]
                j += 1
            if i > 0 and re.fullmatch(r'[A-Z]{1,3}', tokens[i - 1]) and tokens[i - 1] not in STOP and tokens[i - 1] in used:
                pass
            out['codigos'].append(compact(code))
            if j - i > 1:
                out['codigos'].append(compact(tok))
            i = j
            continue
        if tok in STOP:
            i += 1
            continue
        fixed = _correct(tok, known)
        if fixed != tok:
            out['correcciones'].append((tok, fixed))
            hit = v['aliases'].get(fixed)
            if hit and hit[0] != 'modelo_debil':
                out['marca'] = out['marca'] or hit[1]
                if hit[2]:
                    out['modelo'] = hit[2]
                i += 1
                continue
        used.append(fixed)
        i += 1
    words = [SYNONYMS.get(w, w) for w in used]
    # Pieza: la combinación más larga de palabras que forma un tipo conocido.
    for size in (3, 2, 1):
        for k in range(len(words) - size + 1):
            chunk = ' '.join(words[k:k + size])
            if len(chunk) >= 4 and (chunk in v['pieces'] or any((' ' + chunk + ' ') in (' ' + kw + ' ') for c in CATEGORIES for kw in c[3])):
                out['pieza'] = chunk
                words = words[:k] + words[k + size:]
                break
        if out['pieza']:
            break
    for w in list(words):
        if w in v['brands']:
            out['fabricante'] = w
            words.remove(w)
            break
    if not out['pieza']:
        # Nombre de categoría, también con faltas de ortografía («suspencion», «enfriamieto»).
        for w in list(words):
            for slug, name, _icon, _kw in CATEGORIES:
                cname = _norm(name)
                if w == cname or phon(w) == phon(cname) or (len(w) >= 6 and _distance1(w, cname)):
                    out['categoria'] = slug
                    if w != cname:
                        out['correcciones'].append((w, cname))
                    words.remove(w)
                    break
            if out['categoria']:
                break
    if len(words) == 1 and not out['pieza'] and not out['fabricante'] and len(words[0]) >= 3 and words[0] not in known:
        # Una sola palabra desconocida con letras puede ser un número de parte sin dígitos («ABC»): se prueba también como código.
        out['codigos'].append(compact(words[0]))
    out['palabras'] = words
    return out


# ---------- Compatibilidad -----------------------------------------------------

def _make_matches(product, make):
    raw = _norm(product.get('marca_vehiculo'))
    if not raw:
        return True
    parts = {p.strip() for p in raw.replace(',', '/').split('/') if p.strip()}
    names = make_aliases(make)
    return bool(parts & names) or any(n in raw for n in names if len(n) > 3)


def fit(product, vehicle, verified):
    """Estado de compatibilidad del producto para el vehículo elegido.
    verificada / no_compatible: registradas por el negocio.
    fabricante: el texto de aplicación del fabricante menciona el vehículo (no verificado).
    sin_info: no tenemos información."""
    if not vehicle or not vehicle.get('modelo'):
        return None
    status = verified.get(product['sku'])
    if status == 'verificada':
        return 'verificada'
    if status == 'no_compatible':
        return 'no_compatible'
    if not _make_matches(product, vehicle['marca']):
        return 'sin_info'
    app = ' ' + _norm(product.get('aplicacion')) + ' '
    names = model_aliases(vehicle['marca'], vehicle['modelo'])
    if not any(re.search(r'(?<![A-Z0-9])' + re.escape(n) + r'(?![A-Z0-9])', app) for n in names):
        return 'sin_info'
    year = vehicle.get('anio')
    ranges = product.get('aplicacion_anios') or []
    if year and ranges and not any(a <= int(year) <= b for a, b in ranges):
        return 'sin_info'
    return 'fabricante'


# ---------- Búsqueda ------------------------------------------------------------

def _product_codes(p, codes_map):
    return {compact(p['numero_parte']), compact(p['sku'])} | {compact(c) for c in codes_map.get(p['sku'], ())}


def search(products, query, vehicle=None, verified=None, codes_map=None):
    """Devuelve (resultados con puntaje y motivo, interpretación)."""
    v = vocab()
    q = parse(query or '')
    verified = verified or {}
    codes_map = codes_map or {}
    veh = dict(vehicle or {})
    if q['marca'] and q['modelo']:
        veh = {'marca': q['marca'], 'modelo': q['modelo'], 'anio': q['anio'] or veh.get('anio') if veh.get('modelo') == q['modelo'] else q['anio'], 'motor': q['motor']}
    elif q['marca'] and not veh.get('marca'):
        veh = {'marca': q['marca'], 'modelo': None, 'anio': q['anio'], 'motor': q['motor']}
    results = []
    for p in products:
        score, reason = 0, ''
        pcodes = _product_codes(p, codes_map)
        candidates = q['codigos'] + ([q['codigo_completo']] if q['codigo_completo'] else [])
        if candidates:
            for code in candidates:
                if code in pcodes:
                    score, reason = max(score, 1000), 'Número de parte exacto'
                elif any(code in v['equiv'].get(pc, ()) for pc in pcodes):
                    score, reason = max(score, 600), 'Equivalente por número de parte'
                elif len(code) >= 4 and any(pc.startswith(code) for pc in pcodes):
                    score, reason = max(score, 400), 'Número de parte parecido'
            if not score and q['codigos'] and not (q['pieza'] or q['categoria'] or q['fabricante']):
                continue
        text = _norm(' '.join([p['nombre'], p['tipo'], p['marca'], p['aplicacion'], p['marca_vehiculo']]))
        if q['pieza']:
            piece = SYNONYMS.get(q['pieza'], q['pieza'])
            if piece in _norm(p['tipo']) or piece in text:
                score += 120
                reason = reason or 'Coincide la pieza'
            elif not score:
                continue
        if q['categoria']:
            if category_of(p['tipo']) == q['categoria']:
                score += 110
                reason = reason or 'Categoría'
            elif not score:
                continue
        if q['fabricante']:
            if _norm(p['marca']) == q['fabricante']:
                score += 90
                reason = reason or 'Marca del fabricante'
            elif not score:
                continue
        for w in q['palabras']:
            if len(w) < 3:
                continue
            if re.search(r'(?<![A-Z0-9])' + re.escape(w), text):
                score += 25
            elif phon(w) and any(phon(t) == phon(w) for t in text.split()):
                score += 15
        if not score and (q['pieza'] or q['fabricante'] or q['palabras'] or q['codigos'] or q['categoria']):
            continue
        status = fit(p, veh, verified) if veh.get('modelo') else None
        if veh.get('modelo') and not (q['pieza'] or q['codigos'] or q['palabras'] or q['fabricante'] or q['categoria']):
            if status in ('sin_info', 'no_compatible'):
                continue
            score += 50
        if status == 'verificada':
            score += 300
        elif status == 'fabricante':
            score += 150
        elif status == 'no_compatible':
            score -= 500
        if not score and not veh.get('modelo') and q['texto']:
            continue
        results.append({**p, 'puntaje': score, 'motivo': reason, 'compat': status})
    results.sort(key=lambda r: (-r['puntaje'], r['disponibilidad']['estado'] == 'pedido', r['nombre']))
    q['vehiculo'] = veh if veh.get('marca') else None
    return results, q


def suggest(products, query, limit=5):
    """Sugerencias agrupadas para el campo de búsqueda (vehículos, categorías, productos)."""
    v = vocab()
    text = _norm(query)
    if len(text) < 2:
        return {'vehiculos': [], 'categorias': [], 'productos': []}
    last = text.split()[-1]
    vehicles = []
    seen = set()
    for alias, (kind, make, model) in v['aliases'].items():
        if kind == 'modelo_debil' or not (alias.startswith(text) or alias.startswith(last)):
            continue
        label = f'{make} {model}' if model else make
        if label in seen:
            continue
        seen.add(label)
        vehicles.append({'marca': make, 'modelo': model, 'texto': label.title() if len(label) > 3 else label})
        if len(vehicles) >= 4:
            break
    cats = [CATEGORY_BY_SLUG[c[0]] for c in CATEGORIES if _norm(c[1]).startswith(last) or any(k.startswith(last) for k in c[3])][:3]
    results, _ = search(products, query)
    return {'vehiculos': vehicles, 'categorias': cats,
            'productos': [{k: r[k] for k in ('sku', 'nombre', 'marca', 'numero_parte', 'precio_cents', 'imagenes')} for r in results[:limit]]}
