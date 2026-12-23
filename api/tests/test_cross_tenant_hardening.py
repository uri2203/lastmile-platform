"""Hallazgos cross-tenant de la revision del 22-dic-2026.

Cada test corresponde a una fuga real encontrada leyendo el codigo:
  - GET /api/empresas devolvia TODAS las empresas (RFC, contacto, token de
    verificacion) a cualquier usuario autenticado.
  - marketplace/assign aceptaba un cho_id de otra empresa.
  - legal/verify/<usr_id> leia la aceptacion y la IP de usuarios ajenos.
  - /api/mobile/client/register creaba tenants sin freno alguno.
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


def _token(client, user, pw):
    r = client.post('/api/auth/login', json={'user': user, 'pass': pw})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()['token']


def _h(tok):
    return {'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}


# ---------------- /api/empresas ----------------

@pytest.mark.parametrize('user,pw', [
    ('admin', 'admin123'),
    ('operador', 'oper123'),
    ('chofer1', 'chof123'),
    ('cliente1', 'clie123'),
])
def test_empresas_solo_la_propia(client, user, pw):
    r = client.get('/api/empresas', headers=_h(_token(client, user, pw)))
    assert r.status_code == 200, r.get_data(as_text=True)
    data = r.get_json()['data']
    assert len(data) == 1, f'{user} vio {len(data)} empresas'
    assert int(data[0]['EMP_ID']) == 1


def test_empresas_no_filtra_el_token_de_verificacion(client):
    r = client.get('/api/empresas', headers=_h(_token(client, 'admin', 'admin123')))
    for fila in r.get_json()['data']:
        assert 'EMP_VERIFICATION_TOKEN' not in fila
        assert 'EMP_VERIFICATION_EXPIRES' not in fila


def test_empresa_por_id_tampoco_filtra_el_token(client):
    r = client.get('/api/empresas/1', headers=_h(_token(client, 'admin', 'admin123')))
    assert r.status_code == 200
    assert 'EMP_VERIFICATION_TOKEN' not in (r.get_json()['data'] or {})


def test_admin_no_lee_la_empresa_de_otro_tenant(client):
    r = client.get('/api/empresas/2', headers=_h(_token(client, 'admin', 'admin123')))
    assert r.status_code == 403


# ---------------- marketplace/assign ----------------

def test_no_se_asigna_un_chofer_de_otro_tenant(client):
    from db import query
    tok = _token(client, 'admin', 'admin123')
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 ORDER BY PED_ID LIMIT 1")
    ajeno = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=2 ORDER BY CHO_ID LIMIT 1")
    if not ped or not ajeno:
        pytest.skip('la semilla no tiene pedido de la empresa 1 o chofer de la 2')
    ped_id, cho_ajeno = ped[0]['PED_ID'], ajeno[0]['CHO_ID']
    r = client.post('/api/marketplace/assign', headers=_h(tok),
                    json={'ped_id': ped_id, 'cho_id': cho_ajeno})
    assert r.status_code == 404, r.get_data(as_text=True)
    # y el pedido no quedo tocado
    fila = query("SELECT CHO_ID FROM PEDIDOS WHERE PED_ID=?", [ped_id])[0]
    assert fila['CHO_ID'] != cho_ajeno


def test_si_se_asigna_un_chofer_propio(client):
    from db import query
    tok = _token(client, 'admin', 'admin123')
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 ORDER BY PED_ID LIMIT 1")
    propio = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")
    if not ped or not propio:
        pytest.skip('la semilla no tiene pedido ni chofer de la empresa 1')
    r = client.post('/api/marketplace/assign', headers=_h(tok),
                    json={'ped_id': ped[0]['PED_ID'], 'cho_id': propio[0]['CHO_ID']})
    assert r.status_code == 200, r.get_data(as_text=True)


# ---------------- legal/verify ----------------

def test_legal_verify_no_cruza_tenants(client):
    from db import query
    tok = _token(client, 'admin', 'admin123')
    ajeno = query("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=2 ORDER BY USU_ID LIMIT 1")
    if not ajeno:
        pytest.skip('la semilla no tiene usuarios de la empresa 2')
    r = client.get(f"/api/legal/verify/{ajeno[0]['USU_ID']}", headers=_h(tok))
    assert r.status_code == 404, r.get_data(as_text=True)


def test_legal_verify_no_bloquea_a_un_usuario_propio(client):
    """Lo que se comprueba es que el filtro de tenant no lo corte con 404.

    En SQLite (desarrollo) la tabla LEGAL_ACCEPTANCE no la crea la semilla y el
    endpoint responde 500; eso es previo a este cambio y ajeno al filtro.
    """
    from db import query
    tok = _token(client, 'admin', 'admin123')
    propio = query("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=1 ORDER BY USU_ID LIMIT 1")[0]
    r = client.get(f"/api/legal/verify/{propio['USU_ID']}", headers=_h(tok))
    assert r.status_code != 404, r.get_data(as_text=True)


# ---------------- alta publica de tenants ----------------

def test_el_alta_publica_tiene_freno(client):
    import mobile_api
    mobile_api._ALTAS_POR_IP.clear()
    creadas = []
    try:
        for i in range(mobile_api._ALTAS_MAX_POR_IP + 2):
            r = client.post('/api/mobile/client/register', json={
                'nombre': f'Alta Prueba {i}',
                'email': f'alta.prueba.{i}@ejemplo.test',
                'password': 'Contrasena-Larga-123',
                'rfc': f'APR{i:06d}XX1',
            })
            if r.status_code == 200:
                creadas.append(r.get_json().get('emp_id'))
            codigos = r.status_code
        assert codigos == 429, f'la ultima alta devolvio {codigos}, no 429'
        assert len(creadas) == mobile_api._ALTAS_MAX_POR_IP
    finally:
        from db import execute
        for emp in creadas:
            if emp:
                execute("DELETE FROM USUARIOS WHERE USU_EMP_ID=?", [emp])
                execute("DELETE FROM EMPRESAS WHERE EMP_ID=?", [emp])
        mobile_api._ALTAS_POR_IP.clear()
