"""Pruebas de los parsers con páginas reales recortadas (tests/fixtures)."""
import json
import os

from scraper import bancociudad, common, esubasta, judicial, precios, rionegro

FIX = os.path.join(os.path.dirname(__file__), 'fixtures')


def leer(nombre):
    with open(os.path.join(FIX, nombre), encoding='utf-8') as f:
        return f.read()


def test_listado_csjn():
    lots = judicial.parse_listado(leer('csjn_listado.html'), 'csjn')
    assert len(lots) == 7
    assert {l['status'] for l in lots} == {'proxima', 'en_curso', 'finalizada', 'cancelada'}
    for l in lots:
        assert l['id'].startswith('csjn-') and l['url'].endswith(l['id'][5:])
        assert l['title'] and l['cat'] in common.CATS
        assert l['img'] is None or l['img'].startswith(judicial.PORTALES['csjn'] + '/AuctionImages/')
    en_curso = [l for l in lots if l['status'] == 'en_curso']
    assert all(l['end'] and l['end'].endswith('-03:00') for l in en_curso)
    usd = next(l for l in lots if l['id'] == 'csjn-440')
    assert usd['cur'] == 'USD' and not usd['title'].upper().startswith('EN D') and usd['cat'] == 'Inmuebles'


def test_listado_scba():
    lots = judicial.parse_listado(leer('scba_listado.html'), 'scba')
    assert len(lots) == 5
    assert all(l['prov'] == 'Buenos Aires' and l['org'].startswith('Poder Judicial de Buenos Aires') for l in lots)
    assert any(l['cur'] == 'USD' for l in lots)
    assert any(l['bid'] for l in lots if l['status'] == 'en_curso') or all(
        l['bid_text'] for l in lots if l['status'] == 'en_curso')


def test_ficha_judicial():
    d = judicial.parse_detalle(leer('judicial_detalle.html'))
    assert d['start'] == '2026-11-20T11:00:00-03:00'
    assert d['end'] == '2026-12-04T14:30:00-03:00'  # 02:30 PM
    assert d['price'] == 130000 and d['price_label'] == 'Precio de reserva' and d['cur'] == 'USD'
    assert d['court'].startswith('JUZGADO NACIONAL') and d['court'].endswith('N° 7')
    assert d['auctioneer'] == 'MARIANO MANUEL ESPINA RAWSON'
    assert 'Rafaela Santa Fe' in d['place'] and 'Requiere' not in d['place']
    assert common.prov_from_text(d['place'], 'CABA') == 'Santa Fe'


def test_esubasta():
    data = json.loads(leer('esubasta_pagina.json'))
    auto, bici = (esubasta.lote(r) for r in data['results'])
    assert auto['id'] == 'es-fiat-cronos-estile-13-gse-bz-cgns-2023--l8x'
    assert auto['prov'] == 'La Pampa' and auto['org'] == 'Poder Judicial de La Pampa'
    assert auto['url'] == 'https://subastas.justicialapampa.gob.ar/lote/fiat-cronos-estile-13-gse-bz-cgns-2023--l8x/'
    assert auto['end'] == '2026-11-24T10:00:00-03:00' and auto['price'] == 11000000 and auto['cur'] == 'ARS'
    assert auto['cat'] == 'Autos y camionetas' and auto['img'].endswith('.webp')
    assert bici['cat'] == 'Bicicletas' and bici['prov'] == 'Privadas (esubasta)' and bici['img'] is None
    assert bici['url'].startswith('https://www.esubasta.ar/lote/')


def test_banco_ciudad():
    subs = bancociudad.parse_home(leer('bc_home.html'))
    assert len(subs) == 3 and [s['finalizada'] for s in subs] == [False, False, True]
    s = subs[0]
    assert s['nro'] == '4008' and s['nlots'] == 36 and s['cur'] == 'ARS'
    assert s['start'] == '2026-11-20T11:00:00-03:00' and s['end'] == '2026-11-20T17:00:00-03:00'
    lotes = bancociudad.parse_lotes(leer('bc_subasta.html'))
    assert lotes[0] == ('145037', 'CUATRO COMPUTADORAS DE ESCRITORIO MARCA LENOVO, MODELOS V520S-08IKL, V...',
                        291214.0, 58242.8, False)
    assert len(lotes) == 3


def test_clave_de_vehiculo():
    c = precios.clave
    assert c('Automotor- toyota hilux 4x2 cabina simple dx 2.5td cabina- pick-up- año 2009')[:3] == ('toyota', 'hilux', 2009)
    assert 'dx' in c('Automotor- toyota hilux 4x2 cabina simple dx 2.5td cabina- pick-up- año 2009')[3]
    assert c('Automotor- toyota hilux sw4 4x4 srv 3.0 tdia/t c/cuero- todo terreno- año 2007')[:3] == ('toyota', 'sw4', 2007)
    assert c('Automotor peugeot modelo 2008 allure 1.6 115, sedan 5 ptas. modelo 2019')[:3] == ('peugeot', '2008', 2019)
    assert c('PEUGEOT 208 AÑO 2024')[:3] == ('peugeot', '208', 2024)
    assert c('Automotor volkswagen tipo pick up cabina simple, modelo saveiro 1.6, año 2017')[:3] == ('volkswagen', 'saveiro', 2017)
    assert c('VW GOL Trendline 1.6 gas 101 CV MQ Sedan 5 P año: 2021')[:3] == ('volkswagen', 'gol', 2021)
    assert c('AUTOMOTOR- CHEVROLET S10 2.8TDI STD 4x2 ELECTRONIC- PICK UP- CABINA DOBLE- AÑO 2010')[:3] == ('chevrolet', 's-10', 2010)
    assert c('Automotor marca VOLKSWAGEN, modelo CROSSFOX M2014')[:3] == ('volkswagen', 'crossfox', 2014)
    assert c('Camión c/ cabina -mercedes benz-l 1218 r- año 1998') is None
    assert c('Volvo S60 D5 año 2007') is None


def test_avisos_autocosmos():
    av = precios.parse_avisos(leer('autocosmos.html'), 'corolla', 2018)
    assert len(av) == 5  # sin duplicados, sin el 2017, sin el Audi ni los precios sueltos
    r = precios.resumen(av)
    assert r == {'lo': 25000000, 'med': 26250000.0, 'hi': 28000000, 'cur': 'ARS', 'n': 4}


def test_utilidades():
    assert common.money('$ 1.234.567,89') == 1234567.89
    assert common.money('U$S 130.000,00') == 130000
    assert common.sentence('FORD KA FLY') == 'Ford ka fly'
    assert common.cat_from_text('Lote baldío - Sierra de los Padres') == 'Inmuebles'


def test_rubros_con_titulos_reales():
    casos = {
        'Cinco celulares marca motorola, modelo moto g22. se vende en el estado': 'Tecnología',
        'Cuatro lotes marca samsung, modelo galaxy a03. se vende en el estado': 'Tecnología',
        'Cuatro computadoras de escritorio marca lenovo, modelos V520S': 'Tecnología',
        '3 sopladoras a explosión marca daewo portatil modelo dabl2600 con moto': 'Herramientas',
        'Un lote integrado por 4 motosierras a explosion marca stihl de diferentes': 'Herramientas',
        'Un lote integrado por: 2 maquinas de soldar portatil marca hamilton': 'Herramientas',
        'Un generador electrico portatil, marca honda modelo ez6500 cxs motor': 'Maquinaria industrial',
        'Un motocompresor, marca cetec, modelo dtr175, serie nro 5746, presión': 'Maquinaria industrial',
        'Extrusora de film de polietileno, tambien llamada sopladora': 'Maquinaria industrial',
        'Automotor- toyota hilux sw4 4x4 srv 3.0 tdia/t c/cuero- todo terreno- año 2007': 'Autos y camionetas',
        'Una camioneta usada sin funcionar, marca citroen, modelo jumper': 'Camiones y utilitarios',
        'Motocicleta- motomel cx150- año 2014': 'Motos',
        'Velero 20 pies s/motor, con mástil recostado- modelo h20': 'Náutica',
        'Motoniveladora CMZ Zanello R.U. 13.200': 'Maquinaria agrícola y vial',
        'Ubicado en Bme. Mitre 5754, UF. 2, Caseros, Bs. As. Se trata de un departamento': 'Inmuebles',
        'Mobiliario de oficina- equipamiento informático- mesa de reuniones': 'Muebles y oficina',
        "Marca ''valle de golf''": 'Marcas y acciones',
        'Lote baldío - Sierra de los Padres': 'Inmuebles',
    }
    for titulo, rubro in casos.items():
        assert common.cat_from_text(titulo) == rubro, titulo
    assert common.cat_from_text('Flores- piso c/ 4 amb.', 'Inmueble') == 'Inmuebles'


def test_banco_ciudad_finalizada_y_ficha_de_lote():
    lotes = bancociudad.parse_lotes(leer('bc_finalizada.html'))
    assert len(lotes) == 2 and all(final for *_, final in lotes)
    lid, titulo, precio, garantia, final = lotes[0]
    assert precio == 1150000 and garantia == 210000 and titulo.startswith('UNA BICICLETA')
    assert not bancociudad.parse_lotes(leer('bc_subasta.html'))[0][4]  # subasta abierta: precio base
    d = bancociudad.parse_lote(leer('bc_lote.html'))
    assert d['desc'].startswith('UN LOTE INTEGRADO POR 4 MOTOSIERRAS') and d['desc'].endswith('INCOMPLETAS.')
    assert d['place'].startswith('Ruta 8 KM 95')
    lot = {'src': 'bancociudad', 'url': bancociudad.BASE + '/lote/145159', 'title': 'Un lote integrado por 4 motosierras...',
           'cat': 'Inmuebles'}
    bancociudad.descripciones(None, [lot], {'145159': d})
    assert lot['title'].startswith('Un lote integrado por 4 motosierras a explosion marca stihl de diferentes cilindradas')
    assert lot['cat'] == 'Herramientas' and lot['place'].startswith('Ruta 8')


def test_portal_vacio():
    assert judicial.parse_listado('<div>Sin subastas publicadas</div><div>Sin subastas en curso</div>', 'mendoza') == []


def test_rionegro_edictos():
    from datetime import date
    pie = rionegro.edictos([(122, leer('rn_remates_pie.txt'))])
    assert [(c, p) for c, p, _ in pie] == [('5-2026-002748', 122), ('5-2026-002645', 122), (None, 122)]
    casa, = rionegro.parse(*pie[0], 6540, date(2026, 11, 5))
    assert casa['id'] == 'rn-5-2026-002748-1' and casa['start'] == '2026-11-16T11:00:00-03:00'
    assert (casa['zona'], casa['cat'], casa['code']) == ('Bariloche', 'Inmuebles', 'Expte. BA-16902-C-0000')
    assert (casa['price'], casa['cur'], casa['sena'], casa['comision']) == (207761.23, 'USD', '8 %', '3 %')
    assert casa['lugar'] == 'Palacios 156, local 7, San Carlos de Bariloche' and casa['auctioneer'] == 'Natalia Braunstein'
    assert casa['title'].startswith('El inmueble está ubicado en calle Rolando N° 1153') and casa['url'].endswith('6540.pdf#page=122')
    assert any('domicilio' in n for n in casa['notes']) and any('sin limitación' in n for n in casa['notes'])
    pomona = rionegro.parse(*pie[1], 6536, date(2026, 10, 22))
    assert [(l['lot'], l['price'], l['zona']) for l in pomona] == [('Lote 1', 141097767.75, 'Pomona'), ('Lote 2', 99000000.0, 'Pomona')]
    assert pomona[0]['title'] == 'Inmueble Parcela 04 Manzana 983 con terreno de 15,89mts de frente. Ocupado por el Hospital de Pomona'
    assert (pomona[0]['sena'], pomona[0]['comision'], pomona[0]['start']) == ('10 %', '3 %', '2026-11-04T11:30:00-03:00')
    assert rionegro.parse(*pie[2], 6542, date(2026, 11, 12)) == []          # venta privada por prenda: no es judicial
    cabeza = rionegro.edictos([(62, leer('rn_remates_cabeza.txt'))])
    regina = rionegro.parse(*cabeza[0], 6536, date(2026, 10, 22))
    assert [(l['lot'], l['price'], l['zona'], l['cat']) for l in regina] == [
        ('Lote A', 366265726.8, 'Chichinales', 'Campos y rurales'), ('Lote B', 791468073.29, 'Villa Regina', 'Campos y rurales')]
    assert regina[0]['start'] == '2026-11-03T10:30:00-03:00' and regina[0]['code'] == 'Expte. VR-00549-C-2024'
    assert regina[0]['lugar'] == 'local sito en calle Rivadavia nº 207 de la ciudad de Villa Regina'
    todo = ' '.join(' '.join([l['title'], l['desc'], *l['notes']]) for l in [casa, *pomona, *regina])
    for dato in ['Lecoultre', 'Paola', 'Laborda', 'Pérez', '12.345.678', 'Cicive', 'Cecive', 'Mauro', 'Zapata', 'DNI']:
        assert dato not in todo, dato                                       # sin nombres de las partes ni documentos


def test_rionegro_sin_nombres_ni_cuentas():
    t = rionegro.sin_datos_personales(
        'El inmueble se encuentra ocupado por el Sr. Luis María Terán Frías y lindero con la Familia de Ana Gómez.- '
        'Estado de ocupación: con posesión de la señora Andrea Fierro. Ocupado por el Hospital de Pomona. '
        'Depositar en la cuenta judicial N° 122913793 CBU 03402551 08122913793009 la seña. Ubicado en calle Don Bosco 120.')
    for dato in ['Terán', 'Gómez', 'Fierro', '122913793', '03402551']:
        assert dato not in t, dato
    for queda in ['ocupado por el Sr. (nombre omitido)', 'Familia de (nombre omitido)', 'posesión de la señora (nombre omitido)',
                  'Hospital de Pomona', 'cuenta judicial (datos en el edicto)', 'calle Don Bosco 120']:
        assert queda in t, queda


def test_rionegro_lista_larga_con_numero_ilegible():
    t = ' '.join(f'Lote {i}) un caño de {i} mts' for i in range(1, 40) if i != 22) + '. Condiciones de venta: al contado.'
    assert [int(m.group(1)) for m in rionegro._marcas(t)] == [i for i in range(1, 40) if i != 22]
