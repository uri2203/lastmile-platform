"""Baja de cuenta (Google Play): DELETE /api/mobile/account + pagina publica."""
from unittest import mock

import pytest

from .movil_util import limpiar, app_client, crear_usuario, chofer_ligado, crear_pedido, h, login


@pytest.fixture(scope='module')
def c():
    yield app_client()
    limpiar()


@pytest.fixture(autouse=True)
def sin_red():
    """Ningun push real a Expo ni geocodificacion real durante las pruebas."""
    with mock.patch('notification_service._send_expo_messages'), \
            mock.patch('server._geocode_address', return_value=(None, None)):
        yield


def test_contrasena_obligatoria(c):
    u = crear_usuario('cliente')
    hu = h(c, u)
    assert c.delete('/api/mobile/account', headers=hu, json={}).status_code == 403
    assert c.delete('/api/mobile/account', headers=hu, json={'password': 'mala'}).status_code == 403
    assert c.post('/api/mobile/account', headers=hu, json={'password': u['password']}).status_code == 400


def test_cliente_borra_su_cuenta_y_se_conserva_lo_fiscal(c):
    from db import execute, query
    u = crear_usuario('cliente')
    hu, sesion = login(c, u['usuario'], u['password'])
    entregado = crear_pedido(email=u['email'], estado='ENTREGADO', costo=321)
    pendiente = crear_pedido(email=u['email'], estado='PENDIENTE')
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_RECEPTOR_EMAIL, FAC_TOTAL, FAC_ESTATUS, "
            "FAC_FECHA_EMISION) VALUES (1, 'B', ?, ?, 321, 'TIMBRADA', '2099-01-01')", [u['usuario'], u['email']])
    execute("INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role) VALUES (1, ?, ?, 'ios', 'cliente')",
            [u['usu_id'], f'ExponentPushToken[b-{u["usu_id"]}]'])

    r = c.delete('/api/mobile/account', headers=hu,
                 json={'password': u['password'], 'refresh_token': sesion.get('refresh_token')})
    assert r.status_code == 200, r.get_data(as_text=True)

    usr = query("SELECT USU_ACTIVO, USU_EMAIL, USU_NOMBRE, USU_TELEFONO, USU_FECHA_BAJA FROM USUARIOS WHERE USU_ID=?",
                [u['usu_id']])[0]
    assert usr['USU_ACTIVO'] == 'N' and u['email'] not in usr['USU_EMAIL']
    assert usr['USU_TELEFONO'] is None and usr['USU_FECHA_BAJA']
    peds = query("SELECT PED_ID, PED_CLIENTE_EMAIL, PED_ESTADO, PED_COSTO_TOTAL FROM PEDIDOS WHERE PED_ID IN (?, ?)",
                 [entregado, pendiente])
    assert all(p['PED_CLIENTE_EMAIL'] != u['email'] for p in peds)
    estados = {p['PED_ID']: p for p in peds}
    assert estados[pendiente]['PED_ESTADO'] == 'CANCELADO'
    assert estados[entregado]['PED_COSTO_TOTAL'] == 321
    # La factura se conserva (CFF art. 30)
    assert query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE FAC_FOLIO=?", [u['usuario']])
    assert not query("SELECT id FROM MOBILE_PUSH_TOKENS WHERE usu_id=?", [u['usu_id']])
    # La sesion y el login ya no sirven
    assert c.get('/api/shipments', headers=hu).status_code == 401
    assert c.post('/api/auth/login', json={'user': u['usuario'], 'pass': u['password']}).get_json()['success'] is False
    aud = query("SELECT AUD_ACCION FROM AUDIT_LOG WHERE AUD_ACCION='cuenta_eliminada' AND AUD_REGISTRO_ID=?",
                [u['usu_id']])
    assert aud


def test_no_se_borra_con_envio_en_ruta(c):
    u = crear_usuario('cliente')
    crear_pedido(email=u['email'], estado='EN_RUTA')
    r = c.delete('/api/mobile/account', headers=h(c, u), json={'password': u['password']})
    assert r.status_code == 409 and r.get_json()['code'] == 'ENVIOS_EN_CURSO'


def test_chofer_borra_su_acceso_y_se_desliga(c):
    from db import query
    a = chofer_ligado()
    r = c.post('/api/mobile/account', headers=h(c, a), json={'password': a['password'], 'confirm': True})
    assert r.status_code == 200
    cho = query("SELECT CHO_USU_ID, CHO_ID FROM CHOFERES WHERE CHO_ID=?", [a['cho_id']])[0]
    assert cho['CHO_USU_ID'] is None  # el perfil operativo se conserva sin usuario


def test_admin_no_usa_este_endpoint(c):
    u = crear_usuario('admin')
    assert c.delete('/api/mobile/account', headers=h(c, u), json={'password': u['password']}).status_code == 403


def test_pagina_publica_de_baja(c):
    r = c.get('/eliminar-cuenta.html')
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert '/api/mobile/account' in html and 'Eliminar mi cuenta' in html
