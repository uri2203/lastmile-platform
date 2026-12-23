"""
Rate limit detras del proxy de Render.

Antes: sin ProxyFix todo se contaba por la IP del proxy (un solo cupo para toda
la plataforma) y la llave por tenant nunca aplicaba porque el limiter corre
antes del gate de auth.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)


@pytest.fixture
def proxied():
    """La app tal como queda en Render (TRUSTED_PROXIES=1), con limiter activo."""
    import server
    from server import app, limiter
    app.config['TESTING'] = True
    original = app.wsgi_app
    app.wsgi_app = server._wrap_proxy_fix(original, 1)
    limiter.enabled = True
    try:
        limiter.reset()
    except Exception:
        pass
    try:
        yield app.test_client()
    finally:
        app.wsgi_app = original
        limiter.enabled = False
        try:
            limiter.reset()
        except Exception:
            pass
        from db import execute
        execute("DELETE FROM LOGIN_ATTEMPTS")


def test_trusted_proxies_por_entorno(monkeypatch):
    import server
    for var in ('TRUSTED_PROXIES', 'RENDER', 'FLY_APP_NAME'):
        monkeypatch.delenv(var, raising=False)
    assert server._trusted_proxies() == 0
    monkeypatch.setenv('RENDER', 'true')
    assert server._trusted_proxies() == 1
    monkeypatch.setenv('TRUSTED_PROXIES', '2')
    assert server._trusted_proxies() == 2
    monkeypatch.setenv('TRUSTED_PROXIES', '0')
    assert server._trusted_proxies() == 0


def test_ips_reales_distintas_no_comparten_cupo(proxied):
    codes = []
    for i in range(12):
        r = proxied.post('/api/auth/login', json={'user': f'nadie{i}', 'pass': 'x'},
                         environ_base={'REMOTE_ADDR': '10.0.0.9'},
                         headers={'X-Forwarded-For': f'3.3.3.{i}'})
        codes.append(r.status_code)
    assert 429 not in codes, codes


def test_misma_ip_real_si_se_frena(proxied):
    codes = []
    for i in range(12):
        r = proxied.post('/api/auth/login', json={'user': f'otro{i}', 'pass': 'x'},
                         environ_base={'REMOTE_ADDR': '10.0.0.9'},
                         headers={'X-Forwarded-For': '4.4.4.4'})
        codes.append(r.status_code)
    assert 429 in codes, codes


def test_remote_addr_es_la_ip_real():
    import server
    from werkzeug.test import Client
    seen = {}

    def inner(environ, start_response):
        seen['ip'] = environ['REMOTE_ADDR']
        seen['scheme'] = environ['wsgi.url_scheme']
        start_response('200 OK', [])
        return [b'']
    Client(server._wrap_proxy_fix(inner, 1)).get(
        '/', environ_base={'REMOTE_ADDR': '10.0.0.9'},
        headers={'X-Forwarded-For': '1.2.3.4, 5.6.7.8', 'X-Forwarded-Proto': 'https'})
    # Solo se confia en el ultimo salto (el proxy de Render): no en lo que el
    # cliente escribio a la izquierda.
    assert seen == {'ip': '5.6.7.8', 'scheme': 'https'}


def test_llave_por_tenant_con_token(proxied):
    import server
    from server import app
    tok = proxied.post('/api/auth/login', json={'user': 'admin', 'pass': 'admin123'},
                       headers={'X-Forwarded-For': '6.6.6.6'}).get_json()['token']
    with app.test_request_context('/api/pedidos', headers={'Authorization': f'Bearer {tok}'}):
        assert server._rate_limit_key().startswith('tenant:')
        assert server._default_rate_limit() == os.environ.get('RATELIMIT_TENANT_DEFAULT', '1200 per minute')
    with app.test_request_context('/api/pedidos', environ_base={'REMOTE_ADDR': '7.7.7.7'}):
        assert server._rate_limit_key() == '7.7.7.7'


def test_onboarding_publico_tiene_freno(proxied):
    codes = []
    for _ in range(7):
        r = proxied.post('/api/onboarding/register', json={},
                         headers={'X-Forwarded-For': '8.8.8.8'})
        codes.append(r.status_code)
    assert codes[:5] == [400] * 5, codes
    assert codes[-1] == 429, codes
    # Otra IP real no hereda el freno
    r = proxied.post('/api/onboarding/register', json={}, headers={'X-Forwarded-For': '9.9.9.9'})
    assert r.status_code == 400
