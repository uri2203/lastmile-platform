# -*- coding: utf-8 -*-
"""Mi cuenta (lo que panel-tenant simulaba): perfil, cambio de contrasena real
y llaves de API reales."""
from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers, fijar, plan_id


def _login(client, t, clave='Clave-123'):
    r = client.post('/api/auth/login', json={'user': t['usuario'], 'pass': clave})
    return r


def test_perfil_se_lee_y_se_guarda(client):
    t = crear_tenant('PRO')
    h = headers(token(t))
    r = client.get('/api/auth/perfil', headers=h)
    assert r.status_code == 200 and r.get_json()['data']['USU_USUARIO'] == t['usuario']
    r = client.put('/api/auth/perfil', headers=h, json={'nombre': 'Ana Ruiz', 'email': t['email'],
                                                        'telefono': '55 1234-5678', 'cargo': 'Gerente'})
    assert r.status_code == 200, r.get_json()
    d = client.get('/api/auth/perfil', headers=h).get_json()['data']
    assert (d['USU_NOMBRE'], d['USU_TELEFONO'], d['USU_CARGO']) == ('Ana Ruiz', '5512345678', 'Gerente')
    assert client.put('/api/auth/perfil', headers=h, json={'nombre': ''}).status_code == 400
    assert client.put('/api/auth/perfil', headers=h, json={'nombre': 'X', 'email': 'malo'}).status_code == 400
    otro = crear_tenant('PRO')
    assert client.put('/api/auth/perfil', headers=h, json={'nombre': 'X', 'email': otro['email']}).status_code == 400


def test_cambio_de_contrasena_real(client):
    """Antes el panel decia 'Contrasena actualizada' sin hacer nada."""
    t = crear_tenant('PRO')
    tok = _login(client, t).get_json()['token']
    h = headers(tok)
    r = client.post('/api/auth/change-password', headers=h,
                    json={'current_password': 'mala', 'new_password': 'Nueva-Clave-2026'})
    assert r.status_code == 400
    r = client.post('/api/auth/change-password', headers=h,
                    json={'current_password': 'Clave-123', 'new_password': 'Nueva-Clave-2026'})
    assert r.status_code == 200, r.get_json()
    assert not (_login(client, t).get_json() or {}).get('token')
    assert _login(client, t, 'Nueva-Clave-2026').get_json().get('token')


def test_llave_de_api_real_de_punta_a_punta(client):
    t = crear_tenant('PRO')
    h = headers(token(t))
    r = client.post('/api/empresa/api-keys', headers=h, json={'nombre': 'Tienda'})
    assert r.status_code == 200, r.get_json()
    llave = r.get_json()['data']['llave']
    assert llave.startswith('lmk_')
    # en la base solo queda el hash
    assert not query("SELECT KEY_ID FROM API_KEYS WHERE KEY_HASH=?", [llave])
    listado = client.get('/api/empresa/api-keys', headers=h).get_json()
    assert listado['permitida'] and listado['data'][0]['KEY_PREFIJO'] == llave[:12]
    assert 'llave' not in listado['data'][0] and 'KEY_HASH' not in listado['data'][0]
    # la llave abre la API de SU empresa (Bearer y X-API-Key)
    for hk in ({'Authorization': 'Bearer ' + llave}, {'X-API-Key': llave}):
        r = client.get('/api/pedidos', headers=hk)
        assert r.status_code == 200, r.get_json()
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO) VALUES (1, 'Ajeno', 'x', 'PENDIENTE')")
    datos = client.get('/api/pedidos?limite=500', headers={'X-API-Key': llave}).get_json()['data']
    assert all(int(p['EMP_ID']) == t['emp_id'] for p in datos)
    # con la llave no se gestionan llaves ni se cambia la contrasena
    assert client.post('/api/empresa/api-keys', headers={'X-API-Key': llave}).status_code == 403
    assert client.post('/api/auth/change-password', headers={'X-API-Key': llave},
                       json={'current_password': 'Clave-123', 'new_password': 'Otra-Clave-2026'}).status_code == 403
    # revocada deja de abrir
    kid = listado['data'][0]['KEY_ID']
    assert client.delete(f'/api/empresa/api-keys/{kid}', headers=h).status_code == 200
    assert client.get('/api/pedidos', headers={'X-API-Key': llave}).status_code == 401
    assert client.delete(f'/api/empresa/api-keys/{kid}', headers=h).status_code == 404


def test_llaves_falsas_o_de_otra_empresa(client):
    t = crear_tenant('PRO')
    otro = crear_tenant('PRO')
    llave = client.post('/api/empresa/api-keys', headers=headers(token(t))).get_json()['data']['llave']
    assert client.get('/api/pedidos', headers={'X-API-Key': 'lmk_inventada'}).status_code == 401
    kid = query("SELECT KEY_ID FROM API_KEYS WHERE EMP_ID=?", [t['emp_id']])[0]['KEY_ID']
    assert client.delete(f'/api/empresa/api-keys/{kid}', headers=headers(token(otro))).status_code == 404
    # si quien la creo se desactiva, la llave deja de abrir
    execute("UPDATE USUARIOS SET USU_ACTIVO='N' WHERE USU_ID=?", [t['usu_id']])
    assert client.get('/api/pedidos', headers={'X-API-Key': llave}).status_code == 401


def test_starter_no_genera_llaves_y_las_existentes_dejan_de_abrir(client, auth_headers_operador):
    t = crear_tenant('PRO')
    h = headers(token(t))
    llave = client.post('/api/empresa/api-keys', headers=h).get_json()['data']['llave']
    fijar(t['emp_id'], PLAN_ID=plan_id('STARTER'))
    r = client.post('/api/empresa/api-keys', headers=h)
    assert r.status_code == 402 and r.get_json()['code'] == 'PLAN_SIN_API'
    assert client.get('/api/pedidos', headers={'X-API-Key': llave}).status_code == 401
    # solo el admin gestiona llaves
    assert client.get('/api/empresa/api-keys', headers=auth_headers_operador).status_code == 403
