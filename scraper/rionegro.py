"""Remates judiciales de Río Negro: edictos de la sección REMATES del Boletín Oficial provincial (PDF).

La provincia no tiene portal de subastas: los remates son presenciales y salen por edicto, en texto libre y
sin fotos. Cada edición se descarga una sola vez; se guarda el texto de la sección y en cada corrida se vuelve
a interpretar (así una mejora del parser se aplica también a lo ya leído).
"""
import hashlib
import io
import logging
import re
from datetime import date, datetime, timedelta

from . import red
from .common import cat_from_text, clean, currency, iso, money, norm

URL = 'https://rionegro.gov.ar/download/boletin/{}.pdf'
INICIO = 6534  # edición de fines de octubre de 2026: desde acá se busca la primera vez
GUARDAR_DIAS = 75  # texto de ediciones guardado en caché
log = logging.getLogger('rionegro')

MESES = {m: i + 1 for i, m in enumerate(['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto',
                                          'septiembre', 'octubre', 'noviembre', 'diciembre'])}
CIRC = {'primera': 'Viedma', 'segunda': 'General Roca', 'tercera': 'Bariloche', 'cuarta': 'Cipolletti',
        'i': 'Viedma', 'ii': 'General Roca', 'iii': 'Bariloche', 'iv': 'Cipolletti'}
ORDINAL = {'i': 'Primera', 'ii': 'Segunda', 'iii': 'Tercera', 'iv': 'Cuarta'}
# localidades de Río Negro (forma normalizada -> nombre a mostrar), de más específica a más general
LOCALIDADES = [(norm(k), v) for k, v in [
    ('San Carlos de Bariloche', 'Bariloche'), ('Bariloche', 'Bariloche'), ('Dina Huapi', 'Dina Huapi'),
    ('El Bolsón', 'El Bolsón'), ('Ingeniero Jacobacci', 'Ingeniero Jacobacci'), ('Jacobacci', 'Ingeniero Jacobacci'),
    ('Pilcaniyeu', 'Pilcaniyeu'), ('Comallo', 'Comallo'), ('Ñorquinco', 'Ñorquinco'), ('Maquinchao', 'Maquinchao'),
    ('Los Menucos', 'Los Menucos'), ('Sierra Colorada', 'Sierra Colorada'), ('Valcheta', 'Valcheta'),
    ('General Roca', 'General Roca'), ('Gral. Roca', 'General Roca'), ('Villa Regina', 'Villa Regina'),
    ('Ingeniero Huergo', 'Ingeniero Huergo'), ('Cervantes', 'Cervantes'), ('Mainqué', 'Mainqué'),
    ('Chichinales', 'Chichinales'), ('Allen', 'Allen'), ('Fernández Oro', 'Fernández Oro'), ('Cipolletti', 'Cipolletti'),
    ('Cinco Saltos', 'Cinco Saltos'), ('Campo Grande', 'Campo Grande'), ('Contralmirante Cordero', 'Contralmirante Cordero'),
    ('Barda del Medio', 'Barda del Medio'), ('Catriel', 'Catriel'), ('Choele Choel', 'Choele Choel'),
    ('Luis Beltrán', 'Luis Beltrán'), ('Lamarque', 'Lamarque'), ('Chimpay', 'Chimpay'), ('Coronel Belisle', 'Coronel Belisle'),
    ('Darwin', 'Darwin'), ('Pomona', 'Pomona'), ('Río Colorado', 'Río Colorado'), ('General Conesa', 'General Conesa'),
    ('Guardia Mitre', 'Guardia Mitre'), ('San Antonio Oeste', 'San Antonio Oeste'), ('Las Grutas', 'Las Grutas'),
    ('Sierra Grande', 'Sierra Grande'), ('Viedma', 'Viedma'), ('Roca', 'General Roca')]]

FECHA = re.compile(r'\(?(\d{1,2})\)?\s+de\s+(' + '|'.join(MESES) + r')(?:\s+(?:de|del)\s+(\d\.?\d{3}|(?:corriente|presente)\s+año))?')
FECHA_NUM = re.compile(r'\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})\b')
HORA = re.compile(r'a\s+las\s+(\d{1,2})(?:[:.,](\d{2}))?\s*(?:hs\b|hs\.|horas|hrs|h\b)')
VERBO = re.compile(r'(?:rematar[aá]|subastar[aá]|sacar[aá]\s+a\s+(?:remate|subasta)|se\s+rematar[aá]|se\s+subastar[aá]'
                   r'|remate|subasta)', re.I)
BIEN = re.compile(r'\b(?:el|la|los|las|del|un|una|dos|tres|cuatro|cinco|\d+)\s+(?:siguientes?\s+(?:bien(?:es)?|inmuebles?)'
                  r'|bien(?:es)?(?:\s+(?:muebles?|inmuebles?))?|inmuebles?|automotor(?:es)?|autom[oó]vil|veh[ií]culos?(?:\s+automotor)?'
                  r'|camioneta|cami[oó]n|motocicleta|moto|tractor|acoplado|rodados?|terreno|lote\s+de\s+terreno|departamento'
                  r'|casa|vivienda|local|chacra|campo|fracci[oó]n|derechos|parte\s+indivisa|\d+\s*%)\b', re.I)
FIN_BIEN = re.compile(r'\.?\s*(?=\b(?:Base|BASE|Condiciones|CONDICIONES|Se[ñn]a|SE[ÑN]A|Comisi[oó]n|COMISI[OÓ]N'
                      r'|El\s+comprador|La\s+compradora|El\s+adquirente|Quien\s+resulte|Exhibici[oó]n|EXHIBICI[OÓ]N'
                      r'|Visitas?|Deudas|Publ[ií]quese|Para\s+consultas|Informes|Edicto\s+N)\b)')
NOTA = re.compile(r'se[ñn]a|comisi[oó]n|sellado|impuesto|\biva\b|domicilio|ocupad|deuda|expensa|tasas|compra en comisi'
                  r'|cesi[oó]n|exhibi|visit|saldo|plazo|contado|mejor postor|base|gravamen|honorario|aporte', re.I)
LOTE = re.compile(r'\bLote\s*(?:N[°ºo]\.?\s*)?(\d+)\s*[:.\-–)]|(?<![(\d])\b(\d{1,2})\s*(?:ro|do|er|to|mo|vo|no|°|º)?\)', re.I)
# carátula ("X c/ Y s/ ejecución"): nombra a las partes, no se guarda
CARATULA = re.compile(r'(autos?\s*(?:caratulados?)?\s*:?\s*)(?:[«"“”][^«»"“”]{3,250}[»"“”]'
                      r'|[^()]{3,200}?\s[Cc]/\s*.{3,200}?\s[Ss]/\s*[^,;(]{3,150})', re.I)
PARTES = re.compile(r'[A-ZÁÉÍÓÚÑ][^;:()«»"“”]{2,120}?\s+[Cc]/\s*[^;()«»"“”]{3,160}?\s+[Ss]/\s*[^,;()«»"“”]{3,120}')
FIRMA = re.compile(r'(?:Publ[ií]quese|Firmado|Fdo\.|Dra?\.\s+[A-ZÁÉÍÓÚ][\w]+\s+[A-ZÁÉÍÓÚ]|Secretari[oa]\b)')
# la oración del anuncio (juzgado, martillero, día y lugar) ya va en los datos de la ficha
ANUNCIO = re.compile(r'comunica|hace\s+saber|(?:rematar[aá]|subastar[aá]).{0,200}?\d{1,2}\s+de\s+[a-z]+|'
                     r'(?:rematar[aá]|subastar[aá]).{0,200}?\d{1,2}/\d{1,2}', re.I)
ABREV = re.compile(r'\b(Dra?|Sra?|Nro|N[°º]|Expte|Art|Pcia|Prov|Bs|As|Mat|Gral|Ing|Av|Tel|Lic|Cdor|Esc|S\.A|S\.R\.L|Mz|Sec|Dpto|Mod)\.\s')
BASE_EN_TITULO = re.compile(r',?\s*(?:con\s+)?base\s*(?:de\s*)?(?:U\$S|US\$|u\$s|\$)\s*[\d.,]+|,?\s*sin\s+base', re.I)


def boletin(n):
    """PDF de la edición n, o None si todavía no salió."""
    r = red.session.get(URL.format(n), timeout=120)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.content if r.content[:4] == b'%PDF' else None


def fecha_boletin(texto):
    m = re.search(r'(\d{1,2})\s+de\s+(' + '|'.join(MESES) + r')\s+de\s+(\d{4})', norm(texto))
    return date(int(m.group(3)), MESES[m.group(2)], int(m.group(1))) if m else None


def seccion(pdf):
    """Fecha de la edición y texto de la sección REMATES como [(página, texto)]. El sumario da la página."""
    from pypdf import PdfReader
    pags = PdfReader(io.BytesIO(pdf)).pages
    sumario = '\n'.join(pags[i].extract_text() or '' for i in range(min(3, len(pags))))
    fecha = fecha_boletin(sumario)
    m = re.search(r'REMATES[\s.·…_]{2,}(\d{1,3})\b', sumario)
    if not m:
        log.info('  sin remates en el sumario%s', ' (aunque la palabra aparece)' if 'REMATES' in sumario else '')
        return fecha, []
    desde, out = int(m.group(1)), []
    for i in range(desde - 1, min(desde + 10, len(pags))):
        t = limpiar_pagina(pags[i].extract_text() or '', fecha)
        if i == desde - 1:
            k = re.search(r'^\s*REMATES\s*$', t, re.M)
            t = t[k.end():] if k else t
        fin = re.search(r'^\s*(?:SECCI[ÓO]N\s+COMERCIO|ESTATUTOS\s+SOCIALES|CONTRATOS\b|DESIGNACI[ÓO]N\s+DE|ACTAS\b'
                        r'|INSCRIPCI[ÓO]N\s+DE\s+MARTILLERO|CESI[ÓO]N\s+DE\s+CUOTAS|CONVOCATORIAS|AVISOS\s+BOLET'
                        r'|PARTIDOS\s+POL[ÍI]TICOS)', t, re.M)
        out.append((i + 1, t[:fin.start()] if fin else t))
        if fin:
            break
    return fecha, out


def limpiar_pagina(t, fecha=None):
    """Saca encabezado ('BOLETIN OFICIAL Nº 6540 122 5 de noviembre de 2026') y pie de firma digital."""
    t = re.sub(r'^.*BOLET[IÍ]N OFICIAL N[º°o]\s*\d+.*$', '', t, flags=re.M)
    t = re.sub(r'^.*(?:Firmado Digitalmente por|Su validaci[oó]n se efect[uú]a).*$', '', t, flags=re.M)
    return sin_encabezado(t, fecha)


def sin_encabezado(t, fecha):
    """A veces el número de página y la fecha de la edición quedan sueltos en medio del texto: '... en 47 19 de octubre
    de 2026 calle Urquiza ...'."""
    if fecha:
        mes = [k for k, v in MESES.items() if v == fecha.month][0]
        t = re.sub(r'\b\d{1,3}\s+0?%d\s+de\s+%s\s+de\s+%d\b' % (fecha.day, mes, fecha.year), ' ', t, flags=re.I)
    return t


def edictos(paginas):
    """Separa la sección en edictos: [(número de edicto o None, página, texto)]."""
    marcas = []
    texto = ''
    for pag, t in paginas:
        marcas.append((len(texto), pag))
        texto += t + '\n'
    pagina = lambda pos: max(p for x, p in marcas if x <= pos) if marcas else None
    partes = re.split(r'(Edicto\s+N[°ºo]\s*\d+)', texto)
    if len(partes) > 1:
        num = lambda s: re.search(r'\d+', s).group()
        if len(partes[0].strip()) > 150:  # el número va al pie de cada edicto
            pares, pos, out = [(partes[i + 1], partes[i]) for i in range(0, len(partes) - 1, 2)], 0, []
        else:                             # el número encabeza cada edicto
            pares, pos, out = [(partes[i], partes[i + 1]) for i in range(1, len(partes) - 1, 2)], len(partes[0]), []
        for marca, cuerpo in pares:
            k = texto.find(cuerpo, pos)
            out.append((num(marca), pagina(max(k, 0)), cuerpo))
            pos = max(k, pos) + len(cuerpo)
        return [e for e in out if len(e[2].strip()) > 120 and es_remate(e[2])]
    t = texto.strip()
    return [(None, paginas[0][0], t)] if len(t) > 120 and es_remate(t) else []


def es_remate(t):
    return bool(re.search(r'rematar|subastar|subasta|remate', norm(t)))


def _fecha(t, ref):
    """Primera fecha con hora después de 'rematará/subastará': datetime o None."""
    v = VERBO.search(t)
    desde = v.start() if v else 0
    cands = []
    for m in FECHA.finditer(norm(t), desde):
        y = (m.group(3) or '').replace('.', '')
        y = int(y) if y.isdigit() else ref.year
        cands.append((m.start(), m.end(), y, MESES[m.group(2)], int(m.group(1))))
    for m in FECHA_NUM.finditer(t, desde):
        y = int(m.group(3))
        cands.append((m.start(), m.end(), y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1))))
    for ini, fin, y, mo, d in sorted(cands):
        h = HORA.search(norm(t)[fin:fin + 80])
        if not h:
            continue
        try:
            f = datetime(y, mo, d, int(h.group(1)), int(h.group(2) or 0))
        except ValueError:
            continue
        if f.date() < ref - timedelta(days=60):  # sin año explícito y ya pasó: es el año siguiente
            f = f.replace(year=f.year + 1)
        return f, fin + h.end()
    return None, None


def _pct(t, palabra):
    """'8% de seña' o 'seña del 8%' -> '8 %'. Primero el número pegado a la palabra, después la palabra y el número."""
    m = (re.search(r'(\d{1,2}(?:[.,]\d+)?)\s*%\s*(?:en\s+concepto\s+de\s+|de\s+|como\s+|por\s+)?(?:la\s+|el\s+)?' + palabra, t, re.I)
         or re.search(palabra + r'[^.;%\d]{0,40}?(\d{1,2}(?:[.,]\d+)?)\s*%', t, re.I))
    return m.group(1).replace(',', '.') + ' %' if m else None


def _base(t):
    m = re.search(r'\bbase\b[^$\d]{0,80}?((?:U\$S|US\$|USD|u\$s|\$)\s*[\d.]+(?:,\d{1,2})?)', t, re.I)
    if m:
        return money(m.group(1)), currency(m.group(1)), 'Base'
    if re.search(r'\bsin\s+base\b', t, re.I):
        return None, None, 'Sin base'
    return None, None, 'Base a confirmar en el edicto'


def _zona(*textos, defecto=None):
    """Primera localidad de Río Negro nombrada (no cuenta si la sigue un número: 'Fernández Oro 120' es una calle)."""
    for t in textos:
        n = ' ' + re.sub(r'[^a-z0-9]+', ' ', norm(t or '')) + ' '
        for k, v in LOCALIDADES:
            k = re.sub(r'[^a-z0-9]+', ' ', k).strip()
            for m in re.finditer(r' ' + k + r' (?!\d|n \d|nro|numero)', n):
                if not re.search(r'(?:calle|avenida|av|ruta|pasaje|boulevard|bv|diagonal|esquina|y) $', n[:m.start() + 1]):
                    return v
    return defecto


def _notas(t, desc):
    """Oraciones con condiciones (seña, comisión, domicilio, ocupación, exhibición...) para 'Para tener en cuenta'."""
    out = []
    for s in re.split(r'(?<=[.;])\s+(?=[A-ZÁÉÍÓÚÑ(-])', ABREV.sub('\\1.\u00a0', t)):  # 'Dra. X' no corta la oración
        s = s.replace('\u00a0', ' ').strip(' -')
        if 15 < len(s) and NOTA.search(s) and not FIRMA.search(s) and not ANUNCIO.search(s) \
                and s.rstrip('.') not in desc and s not in out:   # lo que describe los lotes ya está en cada lote
            out.append(s if len(s) <= 260 else s[:257].rsplit(' ', 1)[0] + '…')
    return out[:8]


def parse(edicto, pag, texto, n, ref):
    """Lotes de un edicto, con el resumen del remate. La carátula (nombres de las partes) no se guarda."""
    t = PARTES.sub(' (carátula omitida)', CARATULA.sub(r'\1(carátula omitida)', clean(sin_encabezado(texto, ref))))
    t = re.sub(r'^\d-\d{4}-\d{5,7}\s+', '', t)   # código interno del edicto ('5-2026-002581')
    circ = re.search(r'(primera|segunda|tercera|cuarta|i|ii|iii|iv)\s+circunscripci', norm(t))
    juzgado = re.search(r'((?:Juzgado|JUZGADO|Unidad\s+Jurisdiccional|UNIDAD\s+JURISDICCIONAL|C[áa]mara|Unidad\s+Procesal)'
                        r'[^,.;()]{0,90})', t)
    if not juzgado and not circ:   # ventas privadas por prenda u otros avisos: no son remates judiciales de la provincia
        return []
    expte = (re.search(r'\(([A-Z]{2,3}-\d{3,}-[A-Z]-\d{2,})\)', t)
             or re.search(r'(?:Expte\.?|Expediente)\s*(?:N[°ºo]\.?\s*)?([A-Z]{0,3}-?\d[\w/.-]{2,})', t))
    martillero = re.search(r'[Mm]artiller[oa](?:\s+[Pp][úu]blic[oa])?(?:\s+[Nn]acional)?\s+'
                           r'((?:[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+|[A-ZÁÉÍÓÚÑ]{2,})(?:\s+(?:[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+|[A-ZÁÉÍÓÚÑ]{2,})){1,3})', t)
    cuando, fin_hora = _fecha(t, ref)
    lugar = None
    if fin_hora:  # "... a las 11 hs, en calle Palacios 156, local 7 de San Carlos de Bariloche, al contado ..."
        m = re.match(r'[\s.,]*en\s+(?:el\s+|la\s+)?(.{5,140}?)(?=\.\s|;|$|,\s*(?:al\s+contado|el\s|la\s|los\s|las\s|un\s'
                     r'|una\s|sin\s+base|con\s+base|y\s+al\s+mejor))', t[fin_hora:], re.I)
        lugar = clean(m.group(1)) if m else None
    v = VERBO.search(t)
    b = BIEN.search(t, v.end() if v else 0)
    if b:
        f = FIN_BIEN.search(t, b.end())
        desc = t[b.start():f.start() if f else b.start() + 900]
    else:
        desc = t[:500]
    desc = clean(desc)[:1200]
    precio, moneda, rotulo = _base(t)
    sena, comision = _pct(t, r'se[ñn]a'), _pct(t, r'comisi[oó]n')
    zona = _zona(desc, lugar, defecto=CIRC.get(circ.group(1)) if circ else None)
    notas = _notas(t, desc)
    clave = edicto or hashlib.sha1((expte.group(1) if expte else desc[:80]).encode()).hexdigest()[:8]
    base = {
        'src': 'rionegro', 'prov': 'Río Negro', 'zona': zona,
        'modalidad': 'electrónica' if re.search(r'subasta\s+electr[oó]nica', t, re.I) else 'presencial',
        'org': 'Poder Judicial de Río Negro' + (f' – {ORDINAL.get(circ.group(1), circ.group(1).capitalize())} Circunscripción'
                                                if circ else ''),
        'court': clean(juzgado.group(1)) if juzgado else None, 'code': f'Expte. {expte.group(1)}' if expte else None,
        'auctioneer': clean(martillero.group(1)) if martillero else None,
        'start': iso(cuando.year, cuando.month, cuando.day, cuando.hour, cuando.minute) if cuando else None,
        'end': iso(*(cuando + timedelta(hours=3)).timetuple()[:5]) if cuando else None,
        'lugar': lugar, 'sena': sena, 'comision': comision, 'notes': notas,
        'url': URL.format(n) + (f'#page={pag}' if pag else ''), 'boletin': n,
    }
    marcas, esperado = [], 1
    for m in LOTE.finditer(desc):   # solo una numeración seguida (1, 2, 3...): "Lote 12" catastral no corta
        if int(m.group(1) or m.group(2)) == esperado:
            marcas.append(m)
            esperado += 1
    trozos = ([(m.group(1) or m.group(2), desc[m.end():(marcas[i + 1].start() if i + 1 < len(marcas) else len(desc))])
               for i, m in enumerate(marcas)] if len(marcas) > 1 else [(None, desc)])
    out = []
    for k, (nro, d) in enumerate(trozos, 1):
        d = clean(d).strip(' .;:-')
        p, c, r = _base(d) if nro else (precio, moneda, rotulo)
        if nro and p is None and r != 'Sin base':
            p, c, r = precio, moneda, rotulo
        kind = 'Inmueble' if re.search(r'inmueble|terreno|nomenclatura|catastr|parcela|departamento|vivienda|casa\b|chacra',
                                       d, re.I) else None
        letras = [ch for ch in d if ch.isalpha()]
        if letras and sum(ch.isupper() for ch in letras) > 0.4 * len(letras):   # 'Un ESCRITORIO RECTANGULAR BLANCO'
            d = d.lower()
        d = d[:1].upper() + d[1:]
        titulo = clean(BASE_EN_TITULO.sub('', d)).strip(' ,.;') if nro else d   # la base ya va aparte
        out.append(dict(base, id=f'rn-{clave}-{k}', title=titulo[:300] + ('…' if len(titulo) > 300 else ''),
                        desc=d, cat=cat_from_text(d, kind), price=p, cur=c, price_label=r,
                        lot=f'Lote {nro}' if nro else None))
    return out


def lotes(cache, red_ok=True):
    """Lee las ediciones nuevas (si hay red), actualiza la caché y devuelve los lotes de los edictos guardados."""
    ed = cache.setdefault('ediciones', {})
    if red_ok:
        n, faltas = int(cache.get('ultimo', INICIO)), 0
        while faltas < 3:
            n += 1
            pdf = boletin(n)
            if pdf is None:
                faltas += 1
                continue
            faltas = 0
            fecha, pags = seccion(pdf)
            secc = edictos(pags)
            ed[str(n)] = {'fecha': fecha.isoformat() if fecha else None, 'edictos': secc}
            cache['ultimo'] = n
            log.info('boletín %d (%s): %d edictos de remate%s', n, fecha, len(secc),
                     f' desde la pág. {pags[0][0]}' if pags else '')

    hoy = date.today()
    for k in [k for k, v in ed.items() if v.get('fecha') and date.fromisoformat(v['fecha']) < hoy - timedelta(GUARDAR_DIAS)]:
        del ed[k]
    out, vistos = [], set()
    for n in sorted(ed, key=int, reverse=True):   # DIAGNÓSTICO TEMPORAL: texto completo para ajustar el parser
        for num, pag, texto in ed[n]['edictos']:
            log.info('TEXTO %s/%s/%s: %s', n, num, pag, clean(texto))
    for n in sorted(ed, key=int, reverse=True):       # la edición más nueva manda si un edicto se repite
        ref = date.fromisoformat(ed[n]['fecha']) if ed[n].get('fecha') else hoy
        for num, pag, texto in ed[n]['edictos']:
            try:
                for l in parse(num, pag, texto, int(n), ref):
                    k = (l['code'], l['start'], l.get('lot')) if l['code'] else l['id']
                    if k not in vistos and l['id'] not in vistos:
                        vistos.update([k, l['id']])
                        out.append(l)
            except Exception:
                log.exception('no se pudo leer un edicto del boletín %s', n)
    limite = (datetime.now() - timedelta(days=30)).isoformat()
    out = [l for l in out if not l['start'] or l['start'] >= limite]
    for l in out:
        log.info('  %s | %s | %s %s | %s', l['id'], (l['start'] or 'sin fecha')[:16], l['price_label'],
                 l['price'] or '', l['title'][:70])
    return out
