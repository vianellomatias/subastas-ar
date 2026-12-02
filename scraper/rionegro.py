"""Remates judiciales de Río Negro: edictos de la sección REMATES del Boletín Oficial provincial (PDF).

La provincia no tiene portal de subastas: los remates son presenciales y salen por edicto, en texto libre y
sin fotos. Cada edición se descarga una sola vez y se guarda el texto de la sección; en cada corrida se vuelve
a interpretar, así una mejora del lector se aplica también a lo ya leído.

Del edicto solo se publica lo que hace al remate (el bien, fecha, lugar, base y condiciones): la carátula,
los documentos y las oraciones sobre las personas (partes, titulares, ocupantes) se descartan.
"""
import hashlib
import io
import logging
import re
from datetime import date, datetime, timedelta

from . import red
from .common import cat_from_text, clean, currency, iso, money, norm

URL = 'https://rionegro.gov.ar/download/boletin/{}.pdf'
INICIO = 6534      # edición de fines de octubre de 2026: desde acá se busca la primera vez
VERSION = 3        # formato de la caché; si cambia, se vuelven a leer las ediciones
GUARDAR_DIAS = 75  # días que se guarda el texto de cada edición
MUCHOS_LOTES = 12  # más que esto (quiebras con cientos de lotes): un solo aviso con la lista adentro
log = logging.getLogger('rionegro')

MESES = {m: i + 1 for i, m in enumerate(['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto',
                                          'septiembre', 'octubre', 'noviembre', 'diciembre'])}
CIRC = {'primera': 'Viedma', 'segunda': 'General Roca', 'tercera': 'Bariloche', 'cuarta': 'Cipolletti',
        'i': 'Viedma', 'ii': 'General Roca', 'iii': 'Bariloche', 'iv': 'Cipolletti'}
ORDINAL = {'i': 'Primera', 'ii': 'Segunda', 'iii': 'Tercera', 'iv': 'Cuarta'}
LOCALIDADES = [(re.sub(r'[^a-z0-9]+', ' ', norm(k)).strip(), v) for k, v in [   # de más específica a más general
    ('San Carlos de Bariloche', 'Bariloche'), ('S.C. de Bariloche', 'Bariloche'), ('Bariloche', 'Bariloche'),
    ('Dina Huapi', 'Dina Huapi'), ('El Bolsón', 'El Bolsón'), ('Ingeniero Jacobacci', 'Ingeniero Jacobacci'),
    ('Jacobacci', 'Ingeniero Jacobacci'), ('Pilcaniyeu', 'Pilcaniyeu'), ('Comallo', 'Comallo'), ('Ñorquinco', 'Ñorquinco'),
    ('Maquinchao', 'Maquinchao'), ('Los Menucos', 'Los Menucos'), ('Sierra Colorada', 'Sierra Colorada'),
    ('Valcheta', 'Valcheta'), ('General Roca', 'General Roca'), ('Gral. Roca', 'General Roca'),
    ('Villa Regina', 'Villa Regina'), ('Ingeniero Huergo', 'Ingeniero Huergo'), ('Cervantes', 'Cervantes'),
    ('Mainqué', 'Mainqué'), ('Chichinales', 'Chichinales'), ('Allen', 'Allen'), ('Fernández Oro', 'Fernández Oro'),
    ('Cipolletti', 'Cipolletti'), ('Cinco Saltos', 'Cinco Saltos'), ('Campo Grande', 'Campo Grande'),
    ('Contralmirante Cordero', 'Contralmirante Cordero'), ('Barda del Medio', 'Barda del Medio'), ('Catriel', 'Catriel'),
    ('Choele Choel', 'Choele Choel'), ('Luis Beltrán', 'Luis Beltrán'), ('Lamarque', 'Lamarque'), ('Chimpay', 'Chimpay'),
    ('Coronel Belisle', 'Coronel Belisle'), ('Darwin', 'Darwin'), ('Pomona', 'Pomona'), ('Río Colorado', 'Río Colorado'),
    ('General Conesa', 'General Conesa'), ('Guardia Mitre', 'Guardia Mitre'), ('San Antonio Oeste', 'San Antonio Oeste'),
    ('Las Grutas', 'Las Grutas'), ('Sierra Grande', 'Sierra Grande'), ('Viedma', 'Viedma'),
    ('SAO', 'San Antonio Oeste')]]   # así figura el juzgado de San Antonio Oeste

# separadores entre edictos: el adorno "-–—•—–-" y el número "Edicto Nº 23146"
SEPARADOR = re.compile(r'[-–—]+\s*•\s*[-–—]+-?|Edicto\s+N[°ºo]\s*\d+')
CODIGO = re.compile(r'^\s*(\d-20\d\d-\d{5,7})\b')     # código del edicto en el Poder Judicial: '5-2026-002965'
JUDICIAL = re.compile(r'juzgado|unidad\s+(?:jurisdiccional|procesal)|c[aá]mara|circunscripci', re.I)
FECHA = re.compile(r'\(?(\d{1,2})\)?\s+de\s+(' + '|'.join(MESES) +
                   r')(?:\s+(?:de|del)\s+(?:ano\s+)?(\d\.?\d{3}|(?:corriente|presente)\s+ano))?')  # sobre texto sin acentos
FECHA_NUM = re.compile(r'\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})\b')
HORA = re.compile(r'a\s+las\s+(\d{1,2})(?:[:.,](\d{2}))?\s*(?:hs\b|hs\.|horas|hrs|h\b)')
NO_ES_EL_REMATE = re.compile(r'(?:exhibi|visita|consulta|informe|constataci|mandamiento|certificado|desde|hasta'
                             r'|fecha(?!\s+de(?:l)?\s+(?:remate|subasta)))[^.]{0,60}$')
VERBO = re.compile(r'\b(?:rematar|subastar)\w*|\b(?:remate|subasta)\b', re.I)
BIEN = re.compile(r'\b(?:el|la|los|las|del|un|una|dos|tres|cuatro|cinco|\d+)\s+(?:siguientes?\s+(?:bien(?:es)?|inmuebles?)'
                  r'|bien(?:es)?(?:\s+(?:muebles?|inmuebles?))?|inmuebles?|automotor(?:es)?|autom[oó]vil|veh[ií]culos?(?:\s+automotor)?'
                  r'|camioneta|cami[oó]n|motocicleta|moto|tractor|acoplado|rodados?|terreno|lote\s+de\s+terreno|departamento'
                  r'|casa|vivienda|local|chacra|campo|fracci[oó]n|derechos|parte\s+indivisa)\b|\b(?:el|un)\s+\d+(?:[.,]\d+)?\s*%', re.I)
_CLAVES = (r'(?:Base|BASE|con\s+la\s+base|Condiciones|CONDICIONES|Se[ñn]a|SE[ÑN]A|Comisi[oó]n|COMISI[OÓ]N|Honorarios?|El\s+comprador'
           r'|La\s+compradora|El\s+adquirente|Quien\s+resulte|Exhibici[oó]n|EXHIBICI[OÓ]N|Visitas?|Deudas|DEUDAS'
           r'|Grav[aá]menes|GRAV[AÁ]MENES|Inhibiciones|Embargos?|Restricciones|Lugar\s+y\s+fecha|Publ[ií]quese'
           r'|Para\s+consultas|Informes|Edicto\s+N|La\s+modalidad|Modalidad|MODALIDAD|La\s+subasta|El\s+remate|La\s+venta'
           r'|Los\s+(?:oferentes|interesados)|Ser[áa]n?\s+a\s+cargo|El\s+saldo|Saldo\s+de\s+precio|Forma\s+de\s+pago'
           r'|Al\s+contado|Dinero\s+de\s+contado|El\s+martillero|La\s+martillera|Se\s+hace\s+saber|Se\s+deja\s+constancia)\b')
# fin de la descripción del bien: una de esas palabras al empezar una oración o seguida de ':' (en listas de lotes en
# mayúsculas, 'BASE DE HORMIGÓN' no corta)
FIN_BIEN = re.compile(r'(?:[.;]\s*[-–]?\s*|\s[-–]\s)(?=' + _CLAVES + r')|\s(?=' + _CLAVES + r'\s*:)')
# con varios lotes, cada uno trae sus deudas y su base: la lista termina recién en las condiciones generales
_GLOBALES = _CLAVES.replace('Base|BASE|con\\s+la\\s+base|', '').replace('|Deudas|DEUDAS', '')
FIN_LISTA = re.compile(r'(?:[.;]\s*[-–]?\s*|\s[-–]\s)(?=' + _GLOBALES + r')|\s(?=' + _GLOBALES + r'\s*:)')
LOTE = re.compile(r'\bLote\s*(?:N[°ºo]\.?\s*)?(\d+)\s*[:.\-–)]'
                  r'|(?<![(\d])\b(\d{1,2})\s*(?:ro|do|er|to|mo|vo|no|°|º)?\)(?=\s*[A-Za-zÁÉÍÓÚ])'
                  r'|(?<![\w(])([A-H])\)\s+(?=[A-ZÁÉÍÓÚ])', re.I)
# carátula ("X c/ Y s/ ejecución"), documentos y oraciones sobre personas: no se publican
CARATULA = re.compile(r'(autos?\s*(?:caratulados?)?\s*:?\s*)(?:[«"“”][^«»"“”]{3,250}[»"“”]'
                      r'|[^()]{3,200}?\s[Cc]/\s*.{3,200}?\s[Ss]/\s*[^,;.(]{3,150})', re.I)
PARTES = re.compile(r'[A-ZÁÉÍÓÚÑ][^;:()«»"“”]{2,120}?\s+[Cc]/\s*[^;()«»"“”]{3,160}?\s+[Ss]/\s*[^,;.()«»"“”]{3,120}')
DOC = re.compile(r'\b(?:D\.?\s?N\.?\s?I|L\.?\s?[CE]|CUI[TL]|C\.U\.I\.[TL])\.?\s*:?\s*(?:N[°ºo]\.?\s*|nro\.?\s*)?\d[\d.\-]{4,12}\d', re.I)
TITULAR = re.compile(r'\s*,?\s*(?:de\s+)?(?:propiedad|titularidad)\s+de\s+[^.;]*?(?=[.;]|$)', re.I)
# personas con tratamiento (ocupantes, linderos) y ocupantes nombrados: queda el dato ('ocupado por el Sr. …'), no el nombre
_NOM = r'[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+(?:(?:de|del|de\s+la|de\s+los)\s+)?[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){%s,4}'
PERSONA = re.compile(r'\b(?:(?:Sr|Sra|Srta)\.\s*|(?:[Ss]e[ñn]or(?:a|ita)?|[Dd]o[nñ]a?|[Ff]amilia(?:\s+de)?)\s+)(?P<nom>' + _NOM % 0 + ')'
                     r'|\b(?:ocupad[oa]s?|habitad[oa]s?|posesi[oó]n|poseedor(?:a|es)?|inquilin[oa]s?|locatari[oa]s?)\s+(?:de|por)\s+'
                     r'(?:(?:el|la|los|las)\s+)?(?P<ocup>' + _NOM % 1 + ')')
INSTITUCION = re.compile(r'Hospital|Municipalidad|Escuela|Colegio|Club|Iglesia|Parroquia|Asociaci|Cooperativa|Banco|Comisar|Polic'
                         r'|Gendarmer|Ej[eé]rcito|Estado|Provincia|Naci[oó]n|Ministerio|Empresa|Sociedad|Consorcio|Fundaci|Juzgado')
CALLE = re.compile(r'(?:calle|avenida|avda?\.|pasaje|pje\.|ruta|barrio|b[°º]|escuela|colegio|plaza|club|hospital)\s*$', re.I)


def _sin_nombre(m):
    g = 'nom' if m.group('nom') else 'ocup'
    if CALLE.search(m.string[max(0, m.start() - 12):m.start()]) or (g == 'ocup' and INSTITUCION.search(m.group(g))):
        return m.group(0)
    return m.string[m.start():m.start(g)] + '(nombre omitido)'


CUENTA = re.compile(r'\b(cuenta(?:\s+(?:judicial|corriente|de\s+ahorros?|bancaria))?)\s*(?:N[°ºo]\.?|nro\.?|n[uú]mero)?\s*:?\s*'
                    r'\d[\d/.-]{4,}\d(?:\s*,?\s*(?:y\s+)?CBU\s*:?\s*(?:N[°ºo]\.?\s*)?\d[\d\s-]{18,26}\d)?'
                    r'|\bCBU\s*:?\s*(?:N[°ºo]\.?\s*)?\d[\d\s-]{18,26}\d', re.I)
PRIVADO = re.compile(r'\b(?:actor|actora|actores|demandad[oa]s?|ejecutad[oa]s?|inhibici[oó]n(?:es)?|inhibid[oa]s?|apoderad[oa]s?'
                     r'|vive|viven|reside|residen|titular(?:es)?|titularidad)\b|\bc/\s', re.I)   # palabras enteras
NOMBRE = re.compile(r'[A-ZÁÉÍÓÚ][a-záéíóúñ]+,?\s+[A-ZÁÉÍÓÚ][a-záéíóúñ]+')
# oraciones para "Para tener en cuenta"
NOTA = re.compile(r'se[ñn]a|comisi[oó]n|sellado|impuesto|\biva\b|domicilio|ocupad|deuda|expensa|tasas|compra en comisi'
                  r'|cesi[oó]n|exhibi|visit|saldo|plazo|contado|mejor postor|base|honorario|aporte|postor|sobres?\s+cerrados?', re.I)
ANUNCIO = re.compile(r'\bcomunican?\b|(?<![Ss]e\s)hace\s+saber|autos\s+caratulados|\bJuez(?:a)?\b|proc[eé]dase|(?:rematar|subastar)\w*.{0,200}?\d{1,2}\s+de\s+[a-záéíóú]+'
                     r'|(?:rematar|subastar)\w*.{0,200}?\d{1,2}/\d{1,2}', re.I)
FIRMA = re.compile(r'Publ[ií]quese|Firmado|Fdo\.|Secretari[oa]\b|Coordinador')
LISTA = re.compile(r'\bLote\s*\d+\s*[):]|\b\d+\s*(?:ro|do|er|to)\)|^\s*\d+\)', re.I)
# abreviaturas que no cortan oraciones: el punto se cambia por '․' (U+2024) mientras se separa
ABREV = re.compile(r'\b(Dra?|Sra?|Nro|N[°º]|Expte|Art|Pcia|Prov|Bs|As|Mat|Gral|Ing|Av|Tel|Lic|Cdor|Esc|S\.A|S\.R\.L'
                   r'|Mz|Mza|Sec|Dpto|Mod|Km|Pte|Lte|Inc|Cel)\.(?=\s)')
BASE_EN_TITULO = re.compile(r',?\s*(?:con\s+)?base\s*(?:de\s*)?:?\s*(?:U\$S|US\$|u\$s|\$)\s*[\d.,]+|,?\s*sin\s+base', re.I)
INTRO = re.compile(r'^(?:del?|de\s+l[oa]s?)\s+(?:siguientes?\s+)?(?=bien|inmueble)|^(?:el|los)\s+(?:inmuebles?|bien(?:es)?)\s+que\s+'
                   r'se\s+detalla[n]?\s+a\s+continuaci[oó]n[^.]*\.\s*', re.I)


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
    """Fecha de la edición y páginas de la sección REMATES [(página, texto)]. El sumario dice dónde empieza y termina."""
    from pypdf import PdfReader
    pags = PdfReader(io.BytesIO(pdf)).pages
    sumario = '\n'.join(pags[i].extract_text() or '' for i in range(min(3, len(pags))))
    fecha = fecha_boletin(sumario)
    m = re.search(r'REMATES[\s.·…_]{2,}(\d{1,3})\b', sumario)
    if not m:
        return fecha, []
    desde, out = int(m.group(1)), []
    # la sección termina en el título de la siguiente (el sumario también lista cada edicto: no sirve para acotarla)
    for i in range(desde - 1, min(desde + 25, len(pags))):
        t = limpiar_pagina(pags[i].extract_text() or '', fecha)
        if i == desde - 1:
            k = re.search(r'^\s*REMATES\s*$', t, re.M)
            t = t[k.end():] if k else t
        fin = re.search(r'^\s*(?:SECCI[ÓO]N\b|ESTATUTOS\s+SOCIALES|CONTRATOS\b|DESIGNACI[ÓO]N\s+DE|ACTAS\b|ANEXO\b'
                        r'|INSCRIPCI[ÓO]N\s+DE\s+MARTILLERO|CESI[ÓO]N\s+DE\s+CUOTAS|CONVOCATORIAS|AVISOS\b|ACORDADAS?\b'
                        r'|PARTIDOS\s+POL[ÍI]TICOS|LICITACIONES|CONCURSOS|SUPLEMENTO)', t, re.M)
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
    """El número de página y la fecha de la edición a veces quedan sueltos en el texto: 'en 47 19 de octubre de 2026 calle'."""
    if fecha:
        mes = [k for k, v in MESES.items() if v == fecha.month][0]
        t = re.sub(r'\b\d{1,3}\s+0?%d\s+de\s+%s\s+de\s+%d\b' % (fecha.day, mes, fecha.year), ' ', t, flags=re.I)
    return t


def edictos(paginas):
    """Separa la sección en edictos: [(código del edicto o None, página, texto)]."""
    texto, marcas = '', []
    for pag, t in paginas:
        marcas.append((len(texto), pag))
        texto += t + '\n'
    out, pos = [], 0
    for m in list(SEPARADOR.finditer(texto)) + [None]:
        fin = m.start() if m else len(texto)
        cuerpo = texto[pos:fin].strip()
        if len(cuerpo) > 120 and re.search(r'rematar|subastar|subasta|remate', norm(cuerpo)):
            codigo = CODIGO.match(cuerpo)
            inicio = texto.find(cuerpo[:40], pos)
            out.append((codigo.group(1) if codigo else None, max(p for x, p in marcas if x <= max(inicio, 0)), cuerpo))
        pos = m.end() if m else fin
    return out


def sin_datos_personales(t):
    """Saca documentos, titulares y oraciones que nombran personas (partes, ocupantes): el aviso es sobre el bien.
    Los números de cuenta y CBU también: un dígito mal leído del PDF manda la plata a otro lado."""
    t = CUENTA.sub(lambda m: (m.group(1) or 'CBU') + ' (datos en el edicto)', TITULAR.sub('', DOC.sub('', t)))
    t = PERSONA.sub(_sin_nombre, t)
    return ' '.join(o for o in oraciones(t) if not (PRIVADO.search(o) and NOMBRE.search(o)))


def oraciones(t):
    """Oraciones del texto, sin cortar en 'Dra.', 'Nro.', 'Km.' y otras abreviaturas."""
    t = ABREV.sub('\\1\u2024', t)
    return [o.replace('\u2024', '.') for o in re.split(r'(?<=[.;])(?:-+\s*|\s+)(?=[A-ZÁÉÍÓÚÑ(-])', t)]   # también '.-'


def _fecha(t, ref):
    """Fecha del remate: la primera fecha seguida de una hora que no sea de exhibición, informes o constataciones."""
    n, cands = norm(t), []
    for m in FECHA.finditer(n):
        y = (m.group(3) or '').replace('.', '')
        cands.append((m.start(), m.end(), int(y) if y.isdigit() else ref.year, MESES[m.group(2)], int(m.group(1))))
    for m in FECHA_NUM.finditer(n):
        y = int(m.group(3))
        cands.append((m.start(), m.end(), y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1))))
    for ini, fin, y, mo, d in sorted(cands):
        h = HORA.search(n[fin:fin + 80])
        if not h or NO_ES_EL_REMATE.search(n[max(0, ini - 80):ini]):
            continue
        try:
            f = datetime(y, mo, d, int(h.group(1)), int(h.group(2) or 0))
        except ValueError:
            continue
        if f.date() < ref - timedelta(days=60):  # sin año explícito y ya pasó: es el año siguiente
            f = f.replace(year=f.year + 1)
        return f, fin + h.end()
    return None, None


def _lugar(t, desde):
    """'... a las 11 hs, en calle Palacios 156, local 7 de San Carlos de Bariloche, al contado ...' -> la dirección."""
    m = re.match(r'[\s.,]*en\s+(?:el\s+|la\s+)?(.{5,160}?)(?=\.[-–\s]|;|$|,\s*(?:de\s+manera|(?:de\s+)?l[oa]s?\s+siguientes?'
                 r'|el\s|la\s|los\s|las\s|un\s|una\s)|,?\s+(?:al\s+contado|de\s+contado|sin\s+base|con\s+(?:la\s+|una\s+)?base'
                 r'|y\s+al\s+mejor|rematar|subastar))', ABREV.sub('\\1\u2024', t[desde:]), re.I)
    if not m:
        return None
    lugar = clean(m.group(1).replace('\u2024', '.'))
    return 'En el mismo inmueble que se remata' if re.fullmatch(r'mismo\s+inmueble', lugar, re.I) else lugar


def _pct(t, palabra):
    """'8% del precio en concepto de seña' o 'seña del 8%' -> '8 %'. Primero el número junto a la palabra."""
    m = (re.search(r'(\d{1,2}(?:[.,]\d+)?)\s*%\s*(?:del\s+(?:precio|valor)\s+)?(?:m[aá]s\s+iva\s+)?(?:en\s+concepto\s+de\s+'
                   r'|de\s+|como\s+|por\s+)?(?:la\s+|el\s+)?' + palabra, t, re.I)
         or re.search(palabra + r'[^.;%\d]{0,40}?(\d{1,2}(?:[.,]\d+)?)\s*%', t, re.I))
    return m.group(1).replace(',', '.') + ' %' if m else None


def _base(t):
    m = re.search(r'\bbase\b[^$\d]{0,80}?((?:U\$S|US\$|USD|u\$s|\$)\s*[\d.]+(?:,\d{1,2})?)', t, re.I)
    if m:
        return money(m.group(1)), currency(m.group(1)), 'Base'
    if re.search(r'\bsin\s+base\b', t, re.I):
        return None, None, 'Sin base'
    return None, None, 'Base a confirmar en el edicto'


def _base_lote(t, marca):
    """Base de un lote cuando las condiciones las listan juntas: 'Base: A) ...: $ 366.265.726,80.- B) ...'."""
    for b in re.finditer(r'\bbase\b', t, re.I):
        m = re.search(r'(?<![\w(])' + re.escape(marca) + r'\)[^$]{0,160}?((?:U\$S|US\$|u\$s|\$)\s*[\d.]+(?:,\d{1,2})?)',
                      t[b.end():b.end() + 1500])
        if m:
            return money(m.group(1)), currency(m.group(1)), 'Base'
    return None


def _zona(*textos, defecto=None):
    """Primera localidad de Río Negro nombrada como tal: 'calle Viedma 27' o 'Fernández Oro 120' son calles."""
    for t in textos:
        n = ' ' + re.sub(r'[^a-z0-9]+', ' ', norm(t or '')) + ' '
        for k, v in LOCALIDADES:
            for m in re.finditer(r' ' + k + r' (?!\d|n \d|nro|numero|s n)', n):
                if not re.search(r'(?:calle|avenida|av|ruta|pasaje|boulevard|bv|diagonal|esquina|y) $', n[:m.start() + 1]):
                    return v
    return defecto


def _notas(t, desc):
    """Condiciones del remate (seña, comisión, domicilio, ocupación, exhibición...) para 'Para tener en cuenta'."""
    out = []
    for s in oraciones(t):
        s = s.strip(' -–')
        if (15 < len(s) and NOTA.search(s) and not FIRMA.search(s) and not ANUNCIO.search(s) and not PRIVADO.search(s)
                and not LISTA.search(s) and s.rstrip('.') not in desc and s not in out):
            out.append(s if len(s) <= 260 else s[:257].rsplit(' ', 1)[0] + '…')
    return out[:10]


def _marcas(t):
    """Comienzos de lote en una numeración seguida (1, 2, 3... o A, B, C...): 'Lote 12' catastral suelto no cuenta."""
    marcas, esperado = [], 1
    for m in LOTE.finditer(t):
        if m.group(3) and m.group(3).islower():
            continue
        n = int(m.group(1) or m.group(2)) if not m.group(3) else ord(m.group(3)) - 64
        # en las listas largas ('Lote 1)'... 'Lote 700)') un número ilegible en el PDF no corta la lista: se saltea
        if n == esperado or (m.group(1) and len(marcas) > MUCHOS_LOTES and esperado < n <= esperado + 2):
            marcas.append(m)
            esperado = n + 1
    return marcas


def _oracion(d):
    """Primera letra en mayúscula; si casi todo está en mayúsculas ('Un ESCRITORIO RECTANGULAR BLANCO'), en minúsculas."""
    letras = [ch for ch in d if ch.isalpha()]
    if letras and sum(ch.isupper() for ch in letras) > 0.4 * len(letras):
        d = d.lower()
    return d[:1].upper() + d[1:]


def parse(codigo, pag, texto, n, ref):
    """Lotes de un edicto judicial con el resumen del remate; [] si no es un remate judicial."""
    t = re.sub(r'^\s*\d-20\d\d-\d{5,7}\s+', '', clean(sin_encabezado(texto, ref)))
    # solo remates judiciales: las ventas privadas por prenda ('por cuenta y orden de', ley 12.962) se descartan
    if not (codigo or JUDICIAL.search(t[:400])) or re.search(r'por\s+cuenta\s+y\s+orden|12\.?962|ejecuci[oó]n\s+de\s+prendas',
                                                            t[:2000], re.I):
        return []
    expte = (re.search(r'\b([A-Z]{2,3}-\s?\d{3,}-\s?[A-Z]-\s?\d{2,})\b', t[:1500])
             or re.search(r'(?:Expte\.?|Expediente)\s*(?:N[°ºo]\.?\s*)?:?\s*([A-Z]{0,3}-?\d[\w/.-]{2,})', t[:1500]))
    t = CARATULA.sub(r'\1(carátula omitida)', t)
    t = PARTES.sub(' (carátula omitida)', t[:1200]) + t[1200:]   # 'X c/ Y s/ Z' suelto: solo en el encabezado ('c/ chaveta')
    circ = re.search(r'\b(primera|segunda|tercera|cuarta|i|ii|iii|iv)\s+circunscripci', norm(t))
    juzgado = re.search(r'((?:Juzgado|JUZGADO|Unidad\s+Jurisdiccional|UNIDAD\s+JURISDICCIONAL|C[áa]mara|Unidad\s+Procesal)'
                        r'[^,.;()]{0,90})', t)
    martillero = re.search(r'[Mm]artiller[oa](?:\s+[Pp][úu]blic[oa])?(?:\s+[Nn]acional)?\s+(?:designad[oa]\s+en\s+autos\s+)?'
                           r'((?:[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+|[A-ZÁÉÍÓÚÑ]{2,})(?:\s+(?:[A-ZÁÉÍÓÚÑ]\.|[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+'
                           r'|[A-ZÁÉÍÓÚÑ]{2,})){1,3})', t)
    cuando, fin_hora = _fecha(t, ref)
    lugar = _lugar(t, fin_hora) if fin_hora else None
    v = VERBO.search(t)
    b = BIEN.search(t, v.end() if v else 0)
    zona_juzgado = _zona(juzgado.group(1) if juzgado else '', lugar, t, defecto=CIRC.get(circ.group(1)) if circ else None)
    region = t[b.start():] if b else t[:500]
    marcas = _marcas(region)   # con lotes numerados, la descripción llega hasta las condiciones después del último
    f = FIN_LISTA.search(region, marcas[-1].end()) if len(marcas) > 1 else FIN_BIEN.search(region)
    if len(marcas) > MUCHOS_LOTES:   # quiebras con cientos de lotes: un solo aviso con la lista
        fin = f.start() if f else len(region)
        items = [_oracion(re.sub(r'\s+y$', '', clean(DOC.sub('', region[m.end():(marcas[i + 1].start() if i + 1 < len(marcas)
                                                                                else fin)])).strip(' .;:-,')))
                 for i, m in enumerate(marcas)]
    desc = clean(INTRO.sub('', clean(sin_datos_personales(region[:f.start() if f else 1500]))))
    precio, moneda, rotulo = _base(t)
    acto = re.search(r'(\d{1,2}(?:[.,]\d+)?)\s*%\s*del\s+precio\s+(?:al\s+momento|en\s+el\s+acto)\s+de(?:l|\s+la)\s+(?:subasta|remate)',
                     t, re.I)   # edictos que no dicen 'seña'
    sena = _pct(t, r'se[ñn]a') or (acto and acto.group(1).replace(',', '.') + ' %')
    comision = _pct(t, r'(?:comisi[oó]n|honorarios?)')
    zona = _zona(desc, defecto=zona_juzgado)
    # con una lista larga, las condiciones que aparecen entre los lotes también van arriba: nadie las busca en el lote 790
    notas = _notas(sin_datos_personales(t), '' if len(marcas) > MUCHOS_LOTES else desc)
    clave = codigo or hashlib.sha1((expte.group(1) if expte else desc[:80]).encode()).hexdigest()[:8]
    comun = {
        'src': 'rionegro', 'prov': 'Río Negro', 'zona': zona,
        'modalidad': 'electrónica' if re.search(r'subasta\s+electr[oó]nica', t, re.I) else 'presencial',
        'org': 'Poder Judicial de Río Negro' + (f' – {ORDINAL.get(circ.group(1), circ.group(1).capitalize())} Circunscripción'
                                                if circ else ''),
        'court': clean(juzgado.group(1)) if juzgado else None,
        'code': 'Expte. ' + re.sub(r'\s+', '', expte.group(1)) if expte else None,
        'auctioneer': clean(martillero.group(1)) if martillero else None,
        'start': iso(cuando.year, cuando.month, cuando.day, cuando.hour, cuando.minute) if cuando else None,
        'end': iso(*(cuando + timedelta(hours=3)).timetuple()[:5]) if cuando else None,
        'lugar': lugar, 'sena': sena, 'comision': comision, 'notes': notas,
        'url': URL.format(n) + (f'#page={pag}' if pag else ''), 'boletin': n,
    }
    marcas_region, marcas = marcas, _marcas(desc)
    trozos = ([(m.group(1) or m.group(2) or m.group(3), desc[m.end():(marcas[i + 1].start() if i + 1 < len(marcas) else len(desc))])
               for i, m in enumerate(marcas)] if len(marcas) > 1 else [(None, desc)])
    if len(marcas_region) > MUCHOS_LOTES:
        resumen = f'Remate de {len(items)} lotes: ' + '; '.join(i.lower() for i in items[:6]) + '…'
        return [dict(comun, id=f'rn-{clave}-1', title=resumen, desc=resumen, cat=cat_from_text(' '.join(items)),
                     price=precio, cur=moneda, price_label=rotulo, nlots=len(items), items=items)]
    out = []
    for k, (nro, d) in enumerate(trozos, 1):
        d = _oracion(clean(d).strip(' .;:-'))
        p, c, r = (_base(d) if nro else (precio, moneda, rotulo))
        if nro and p is None and r != 'Sin base':
            p, c, r = _base_lote(t, nro) or (precio, moneda, rotulo)
        kind = 'Inmueble' if re.search(r'inmueble|terreno|nomenclatura|catastr|parcela|departamento|vivienda|casa\b|chacra',
                                       d, re.I) else None
        titulo = d
        if nro:   # el título de cada lote llega hasta sus deudas o su base, que ya van aparte
            f = FIN_BIEN.search(d)
            titulo = clean(BASE_EN_TITULO.sub('', d[:f.start()] if f else d)).strip(' ,.;-')
        out.append(dict(comun, id=f'rn-{clave}-{k}', title=titulo[:300] + ('…' if len(titulo) > 300 else ''),
                        desc=d, cat=cat_from_text(d, kind), price=p, cur=c, price_label=r,
                        zona=_zona(d, defecto=zona) if nro else zona, lot=f'Lote {nro}' if nro else None))
    return out


def lotes(cache, red_ok=True):
    """Lee las ediciones nuevas (si hay red), actualiza la caché y devuelve los lotes de los edictos guardados."""
    if cache.get('version') != VERSION:
        cache.clear()
        cache['version'] = VERSION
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
            ed[str(n)] = {'fecha': fecha.isoformat() if fecha else None, 'paginas': pags}
            cache['ultimo'] = n
            log.info('boletín %d (%s): %d edictos de remate', n, fecha, len(edictos(pags)))
    hoy = date.today()
    for k in [k for k, v in ed.items() if v.get('fecha') and date.fromisoformat(v['fecha']) < hoy - timedelta(GUARDAR_DIAS)]:
        del ed[k]
    out, vistos = [], set()
    for n in sorted(ed, key=int, reverse=True):       # la edición más nueva manda si un edicto se repite
        ref = date.fromisoformat(ed[n]['fecha']) if ed[n].get('fecha') else hoy
        for codigo, pag, texto in edictos(ed[n]['paginas']):
            try:
                for l in parse(codigo, pag, texto, int(n), ref):
                    k = (l['code'], l['start'], l.get('lot')) if l['code'] else l['id']
                    if k not in vistos and l['id'] not in vistos:
                        vistos.update([k, l['id']])
                        out.append(l)
            except Exception:
                log.exception('no se pudo leer un edicto del boletín %s', n)
    limite = (datetime.now() - timedelta(days=30)).isoformat()
    out = [l for l in out if not l['start'] or l['start'] >= limite]
    for l in out:
        log.info('  %s | %s | %s | %s %s | %s', l['id'], (l['start'] or 'sin fecha')[:16], l['zona'], l['price_label'],
                 l['price'] or '', l['title'][:70])
        if l.get('items'):   # una lista cortada se nota en un lote larguísimo o en un último lote con las condiciones
            largo = max(l['items'], key=len)
            log.info('    %d lotes; el más largo (%d car.): %s | último: %s', len(l['items']), len(largo), largo[:80],
                     l['items'][-1][:120])
    return out
