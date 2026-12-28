# -*- coding: utf-8 -*-
"""Portada honesta y encontrable (28-dic-2026).

- /robots.txt y /sitemap.xml existen y solo listan paginas publicas.
- La portada declara sus 12 idiomas (hreflang + x-default), canonica y Open Graph.
- Ninguna cifra de resultados sin respaldo vuelve a la portada: los numeros
  reales salen del programa piloto y se publican con permiso de cada empresa.
"""
import io
import json
import os
import re
import sys

import pytest

API = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, API)
WEB = os.path.join(API, 'web')

import seo  # noqa: E402

BASE = 'https://ejemplo.test'


def _leer(rel):
    with io.open(os.path.join(WEB, rel), encoding='utf-8') as fh:
        return fh.read()


# --- robots.txt / sitemap.xml (sin servidor) ---------------------------------

def test_robots_apunta_al_sitemap_y_cierra_paneles_y_api():
    txt = seo.robots_txt(BASE)
    assert 'Sitemap: %s/sitemap.xml' % BASE in txt
    for ruta in ('/api/', '/panel-', '/saas', '/login'):
        assert 'Disallow: %s' % ruta in txt


def test_sitemap_es_xml_valido_con_los_12_idiomas_de_la_portada():
    from xml.etree import ElementTree as ET
    xml = seo.sitemap_xml(BASE)
    raiz = ET.fromstring(xml.encode('utf-8'))
    ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9', 'x': 'http://www.w3.org/1999/xhtml'}
    locs = [u.find('s:loc', ns).text for u in raiz.findall('s:url', ns)]
    assert BASE + '/' in locs
    for lang in seo.IDIOMAS:
        assert '%s/?lang=%s' % (BASE, lang) in locs
    portada = [u for u in raiz.findall('s:url', ns) if u.find('s:loc', ns).text == BASE + '/'][0]
    hreflangs = sorted(l.get('hreflang') for l in portada.findall('x:link', ns))
    assert hreflangs == sorted(seo.IDIOMAS + ['x-default'])
    assert not [l for l in locs if '/panel-' in l or '/api/' in l or l.endswith('index.html')]


def test_las_paginas_del_sitemap_existen():
    rutas_flask = {'/tracking': 'tracking-cliente.html'}
    for ruta in seo.PAGINAS_PUBLICAS:
        archivo = rutas_flask.get(ruta, ruta.lstrip('/'))
        assert os.path.exists(os.path.join(WEB, archivo)), ruta


def test_base_url_prefiere_la_configurada(monkeypatch):
    monkeypatch.delenv('BASE_URL', raising=False)
    monkeypatch.delenv('APP_URL', raising=False)
    assert seo.base_url('https://host.test/') == 'https://host.test'
    monkeypatch.setenv('BASE_URL', 'https://mi-dominio.test/')
    assert seo.base_url('https://host.test/') == 'https://mi-dominio.test'


# --- rutas reales (necesitan Flask) -------------------------------------------

@pytest.fixture(scope='module')
def cliente_web():
    pytest.importorskip('flask')
    from server import app
    app.config['TESTING'] = True
    return app.test_client()


def test_robots_y_sitemap_se_sirven_en_la_raiz(cliente_web):
    r = cliente_web.get('/robots.txt')
    assert r.status_code == 200 and r.mimetype == 'text/plain'
    assert 'Sitemap:' in r.get_data(as_text=True)
    r = cliente_web.get('/sitemap.xml')
    assert r.status_code == 200 and r.mimetype == 'application/xml'
    assert '<urlset' in r.get_data(as_text=True)


# --- la portada ---------------------------------------------------------------

def test_portada_con_titulo_descripcion_canonica_og_y_hreflang():
    src = _leer('landing.html')
    assert re.search(r'<title[^>]*>[^<]+</title>', src)
    assert re.search(r'<meta name="description" content="[^"]{50,}"', src)
    assert '<link rel="canonical"' in src
    for prop in ('og:title', 'og:description', 'og:url', 'og:image', 'twitter:card'):
        assert prop in src, prop
    for lang in seo.IDIOMAS + ['x-default']:
        assert 'hreflang="%s"' % lang in src, lang


def test_i18n_lee_lang_de_la_url_antes_que_lo_guardado():
    src = _leer('js/i18n.js')
    assert src.index("get('lang')") < src.index("localStorage.getItem('lastmile_lang')")


CIFRAS_SIN_RESPALDO = [
    '99.2%', '45%', '20-30%', 'Resultados comprobados', 'hablan por s', 'Operaciones reales',
    'SAT al 100%', 'data-counter=', 'class="counter"',
]


def test_portada_sin_cifras_de_resultados_inventadas():
    src = _leer('landing.html')
    encontradas = [c for c in CIFRAS_SIN_RESPALDO if c in src]
    assert not encontradas, encontradas


def test_textos_de_la_portada_sin_cifras_inventadas_en_ningun_idioma():
    for lang in seo.IDIOMAS:
        d = json.load(io.open(os.path.join(WEB, 'i18n', lang + '.json'), encoding='utf-8'))
        assert 'metrics' not in d, '%s.json conserva el bloque de "resultados"' % lang
        for clave in ('ai_desc', 'cfdi_desc'):
            texto = d['features'][clave]
            assert not re.search(r'\d+\s*[-–]\s*\d+\s*%|100\s*%', texto), (lang, clave, texto)


def test_portada_tiene_programa_piloto_que_lleva_al_alta():
    src = _leer('landing.html')
    assert 'id="piloto"' in src
    piloto = src[src.index('id="piloto"'):src.index('<!-- FEATURES -->')]
    assert 'href="register.html"' in piloto


def test_captura_del_panel_marcada_como_ejemplo():
    src = _leer('landing.html')
    assert 'data-i18n="preview.ejemplo"' in src


def test_precios_de_la_portada_dicen_la_moneda():
    src = _leer('landing.html')
    for plan in ('STARTER', 'PRO', 'ENTERPRISE'):
        assert re.search(r'data-plan-precio="%s" data-con-codigo' % plan, src), plan
    assert 'formatPrecioConCodigo' in _leer('js/pais.js')
