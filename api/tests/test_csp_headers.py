"""La CSP tiene que dejar pasar lo que los paneles si cargan.

Regresion del 22-dic-2026: la cabecera bloqueaba leaflet.css (unpkg, 6 paginas
con mapa) y el cliente de websockets (cdn.socket.io, 4 paneles). El mapa salia
sin estilos y el tracking en vivo ni siquiera cargaba su script.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)


@pytest.fixture(scope='module')
def client():
    from server import app, limiter
    app.config['TESTING'] = True
    limiter.enabled = False
    return app.test_client()


def _csp(client, path='/panel-tenant'):
    r = client.get(path)
    assert r.status_code == 200, path
    csp = r.headers.get('Content-Security-Policy', '')
    assert csp, 'la pagina salio sin CSP'
    return {d.split()[0]: d for d in csp.split('; ') if d.strip()}


def test_leaflet_css_permitido(client):
    assert 'https://unpkg.com' in _csp(client)['style-src']


def test_socketio_permitido(client):
    assert 'https://cdn.socket.io' in _csp(client)['script-src']


def test_la_api_sigue_bloqueada_a_cal_y_canto(client):
    r = client.get('/api/health')
    assert r.headers.get('Content-Security-Policy') == "default-src 'none'"


def test_sigue_sin_permitir_cualquier_origen(client):
    d = _csp(client)
    assert '*' not in d['script-src'] and '*' not in d['style-src']
    assert "frame-ancestors 'none'" in '; '.join(d.values())
