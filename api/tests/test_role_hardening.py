"""Tests del hardening de roles: endpoints criticos exigen rol adecuado."""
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


def _token(client, user, pw):
    r = client.post('/api/auth/login', json={'user': user, 'pass': pw})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()['token']


def _h(tok):
    return {'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}


# ----------------- ROLES DEBAJO: 403 -----------------

@pytest.mark.parametrize('endpoint,method', [
    ('/api/usuarios', 'GET'),
    ('/api/audit', 'GET'),
    ('/api/export/pedidos', 'GET'),
    ('/api/billing/suscripcion', 'POST'),
    ('/api/billing/estado', 'GET'),
    ('/api/notifications/send', 'POST'),
    ('/api/email/enviar', 'POST'),
    ('/api/sms/enviar', 'POST'),
    ('/api/whatsapp/send', 'POST'),
    ('/api/fiscal/emit', 'POST'),
    ('/api/system/migrate', 'POST'),
    ('/api/settlements/generate', 'POST'),
])
def test_cliente_no_accede_criticos(client, endpoint, method):
    tok = _token(client, 'cliente1', 'clie123')
    r = client.open(endpoint, method=method, headers=_h(tok), json={})
    assert r.status_code == 403, f'{method} {endpoint} -> {r.status_code}'


@pytest.mark.parametrize('endpoint,method', [
    ('/api/usuarios', 'GET'),
    ('/api/audit', 'GET'),
    ('/api/export/pedidos', 'GET'),
    ('/api/billing/suscripcion', 'POST'),
    ('/api/notifications/send', 'POST'),
    ('/api/system/migrate', 'POST'),
])
def test_chofer_no_accede_criticos(client, endpoint, method):
    tok = _token(client, 'chofer1', 'chof123')
    r = client.open(endpoint, method=method, headers=_h(tok), json={})
    assert r.status_code == 403, f'{method} {endpoint} -> {r.status_code}'


def test_admin_no_accede_migrate(client):
    tok = _token(client, 'admin', 'admin123')
    r = client.post('/api/system/migrate', headers=_h(tok))
    assert r.status_code == 403


# ----------------- ROLES PERMITIDOS: no 403 -----------------

def test_chofer_puede_reportar_gps(client):
    from db import query
    tok = _token(client, 'chofer1', 'chof123')
    cho_id = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")[0]['CHO_ID']
    r = client.post('/api/tracking', headers=_h(tok), json={
        'choId': cho_id, 'latitud': 19.4326, 'longitud': -99.1332
    })
    assert r.status_code != 403
    assert r.status_code == 200


def test_admin_puede_leer_usuarios(client):
    tok = _token(client, 'admin', 'admin123')
    r = client.get('/api/usuarios', headers=_h(tok))
    assert r.status_code == 200


def test_admin_puede_leer_audit(client):
    tok = _token(client, 'admin', 'admin123')
    r = client.get('/api/audit', headers=_h(tok))
    assert r.status_code == 200


def test_export_sin_filtro_de_tenant_falla_seguro(client):
    # El export jamas debe volcar datos de otros tenants
    tok = _token(client, 'admin', 'admin123')
    r = client.get('/api/export/usuarios?format=csv', headers=_h(tok))
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert 'admin2' not in body  # usuario del tenant 2


def test_link_chofer_usuario_persiste(client):
    # Regresion: el UPDATE del vinculo se habia borrado (no persistia nada)
    from db import query
    tok = _token(client, 'admin', 'admin123')
    users = client.get('/api/usuarios', headers=_h(tok)).get_json()['data']
    chofer_user = next(u for u in users if u.get('USU_USUARIO') == 'chofer1')
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")[0]
    r = client.put(f"/api/choferes/{cho['CHO_ID']}/link-usuario",
                   headers=_h(tok), json={'usu_id': chofer_user['USU_ID']})
    assert r.status_code == 200, r.get_data(as_text=True)
    row = query("SELECT CHO_USU_ID FROM CHOFERES WHERE CHO_ID=?", [cho['CHO_ID']])[0]
    assert row['CHO_USU_ID'] == chofer_user['USU_ID']
