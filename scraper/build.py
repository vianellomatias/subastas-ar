"""Arma el sitio en _site/ juntando todas las fuentes.

    python -m scraper.build            # corrida completa (la usa GitHub Actions)
    python -m scraper.build --sin-red  # solo con lo guardado en cache/ (para probar la página)

Si una fuente falla, se publica su última versión buena y la página lo avisa."""
import argparse
import glob
import json
import logging
import os
import shutil
import time
from datetime import datetime, timezone

from . import bancociudad, esubasta, fotos, judicial, precios, rionegro

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE, SITE, OUT = (os.path.join(RAIZ, d) for d in ('cache', 'site', '_site'))
log = logging.getLogger('build')


def leer(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def escribir(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))


def fuente(nombre, fn, estado, puede_estar_vacia=False):
    """Corre una fuente; si falla (o viene vacía sin poder estarlo), devuelve la última versión buena."""
    path, t0 = os.path.join(CACHE, 'fuentes', nombre + '.json'), time.time()
    try:
        lots = fn()
        if not lots and not puede_estar_vacia:
            raise RuntimeError('no devolvió lotes')
        escribir(path, {'t': time.time(), 'lots': lots})
        estado[nombre] = {'ok': True, 'n': len(lots), 't': time.time()}
        log.info('%s: %d lotes en %.0f s', nombre, len(lots), time.time() - t0)
        return lots
    except Exception as e:
        log.exception('falló la fuente %s', nombre)
        prev = leer(path, {})
        estado[nombre] = {'ok': False, 'error': str(e)[:200], 'n': len(prev.get('lots', [])), 't': prev.get('t')}
        return prev.get('lots', [])


def marcar_vistos(lots, path, dias=30):
    """Guarda cuándo apareció cada lote por primera vez (campo 'visto') para marcar los nuevos.
    En la primera corrida no hay historia: nada se marca como nuevo."""
    ahora, vistos = time.time(), leer(path, None)
    primera, vistos = vistos is None, vistos or {}
    for l in lots:
        primero = vistos.get(l['id'], [0 if primera else ahora])[0]
        vistos[l['id']] = [primero, ahora]
        if primero:
            l['visto'] = datetime.fromtimestamp(primero, timezone.utc).isoformat(timespec='minutes')
    # se recuerdan 30 días: si una fuente falla un rato, sus lotes no reaparecen como nuevos
    escribir(path, {k: v for k, v in vistos.items() if ahora - v[1] < dias * 86400})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sin-red', action='store_true', help='usar solo lo guardado en cache/')
    sin_red = ap.parse_args().sin_red
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')

    estado, lots = {}, []
    if sin_red:
        for path in sorted(glob.glob(os.path.join(CACHE, 'fuentes', '*.json'))):
            prev = leer(path, {})
            nombre = os.path.basename(path)[:-5]
            lots += prev.get('lots', [])
            estado[nombre] = {'ok': True, 'n': len(prev.get('lots', [])), 't': prev.get('t')}
        judicial.detalles(None, lots, leer(os.path.join(CACHE, 'detalles.json'), {}))
        bancociudad.descripciones(None, lots, leer(os.path.join(CACHE, 'bancociudad_lotes.json'), {}))
    else:
        from .red import Navegador
        with Navegador() as nav:
            for src in judicial.PORTALES:  # Mendoza recién arranca: puede no tener subastas publicadas
                lots += fuente(src, lambda: judicial.listado(nav, src), estado, puede_estar_vacia=src == 'mendoza')
            cache_fichas = leer(os.path.join(CACHE, 'detalles.json'), {})
            judicial.detalles(nav, lots, cache_fichas)
            escribir(os.path.join(CACHE, 'detalles.json'), cache_fichas)
            lots += fuente('bancociudad', lambda: bancociudad.lotes(nav), estado)
            cache_bc = leer(os.path.join(CACHE, 'bancociudad_lotes.json'), {})
            bancociudad.descripciones(nav, lots, cache_bc)
            escribir(os.path.join(CACHE, 'bancociudad_lotes.json'), cache_bc)
        lots += fuente('esubasta', esubasta.lotes, estado)
        cache_rn = leer(os.path.join(CACHE, 'rionegro.json'), {})  # texto de los edictos ya leídos
        lots += fuente('rionegro', lambda: rionegro.lotes(cache_rn), estado, puede_estar_vacia=True)
        escribir(os.path.join(CACHE, 'rionegro.json'), cache_rn)

    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(SITE, OUT)
    t0 = time.time()
    n_fotos = fotos.miniaturas(lots, os.path.join(CACHE, 'fotos'), os.path.join(OUT, 'img'), red=not sin_red)
    n_precios = precios.estimar(lots, os.path.join(CACHE, 'precios.json'),
                                os.path.join(RAIZ, 'data', 'precios_manual.json'), red=not sin_red)
    log.info('fotos y precios en %.0f s', time.time() - t0)
    marcar_vistos(lots, os.path.join(CACHE, 'vistos.json'))
    lots = [{k: v for k, v in l.items() if v not in (None, '') and k != 'img'} for l in lots]
    ahora = datetime.now(timezone.utc)
    meta = {'generado': ahora.isoformat(timespec='seconds'), 'lotes': len(lots), 'fotos': n_fotos,
            'precios': n_precios, 'fuentes': estado}
    escribir(os.path.join(OUT, 'data', 'lots.json'), lots)
    escribir(os.path.join(OUT, 'data', 'meta.json'), meta)
    with open(os.path.join(RAIZ, 'ultima_actualizacion.txt'), 'w') as f:  # un commit por día mantiene vivo el cron
        f.write(ahora.date().isoformat() + '\n')
    log.info('listo: %d lotes, %d con foto, %d con precio de referencia, fuentes: %s', len(lots), n_fotos,
             n_precios, {k: (v['ok'], v['n']) for k, v in estado.items()})
    caidas = [k for k, v in estado.items() if not v['ok'] and not v['n']]
    if len(caidas) == len(estado):
        raise SystemExit('ninguna fuente respondió y no hay datos guardados')


if __name__ == '__main__':
    main()
