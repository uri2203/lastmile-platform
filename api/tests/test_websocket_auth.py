"""WebSocket: un anonimo no entra a salas de flota ni de pedidos ajenos."""
import secrets

import pytest

from db import execute, query


def _login(client, user, pwd):
    return client.post('/api/auth/login', json={'user': user, 'pass': pwd}).get_json()['token']


@pytest.fixture(scope='module')
def sio(app):
    from server import socketio
    return socketio


def _events(tc, name):
    return [e['args'][0] for e in tc.get_received() if e['name'] == name]


def test_anonimo_no_entra_a_sala_de_flota(app, client, _seed, sio):
    anon = sio.test_client(app, query_string='client=1')
    assert anon.is_connected()
    anon.emit('subscribe', {'emp_id': 2})
    anon.get_received()
    ch3 = _login(client, 'chofer3', 'chof123')
    # Desde #46 un chofer sin perfil ligado recibe 409 y no emite nada; para que
    # la prueba si genere un driver_location en emp_2, se liga chofer3 a un
    # perfil de su tenant con el endpoint real (admin2).
    usu3 = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='chofer3'")[0]['USU_ID']
    ligado = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=2 AND CHO_USU_ID=?", [usu3])
    if ligado:
        cho = ligado[0]['CHO_ID']
    else:
        cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=2 AND CHO_USU_ID IS NULL ORDER BY CHO_ID LIMIT 1")[0]['CHO_ID']
        adm2 = _login(client, 'admin2', 'admin123')
        lk = client.put(f'/api/choferes/{cho}/link-usuario', headers={'Authorization': f'Bearer {adm2}'},
                        json={'usu_id': usu3})
        assert lk.status_code == 200, lk.get_data(as_text=True)
    r = client.post('/api/tracking', headers={'Authorization': f'Bearer {ch3}'},
                    json={'choId': cho, 'latitud': 19.4, 'longitud': -99.1})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert _events(anon, 'driver_location') == []
    anon.disconnect()


def test_sin_token_ni_client_rechaza(app, sio):
    tc = sio.test_client(app)
    assert not tc.is_connected()


def test_admin_otro_tenant_no_entra(app, client, _seed, sio):
    tok = _login(client, 'admin2', 'admin123')
    tc = sio.test_client(app, auth={'token': tok})
    assert tc.is_connected()
    tc.emit('subscribe', {'emp_id': 1})
    got = tc.get_received()
    assert any(e['name'] == 'subscribe_error' for e in got)
    assert not any(e['name'] == 'subscribed' for e in got)
    tc.emit('subscribe', {'emp_id': 2})
    assert any(e['name'] == 'subscribed' for e in tc.get_received())
    tc.disconnect()


def test_admin_recibe_gps_de_su_flota(app, client, _seed, sio):
    tok = _login(client, 'admin', 'admin123')
    tc = sio.test_client(app, auth={'token': tok})
    tc.emit('subscribe', {'emp_id': 1})
    tc.get_received()
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 LIMIT 1")[0]['CHO_ID']
    r = client.post('/api/tracking', headers={'Authorization': f'Bearer {tok}'},
                    json={'choId': cho, 'latitud': 19.41, 'longitud': -99.11})
    assert r.status_code == 200
    assert _events(tc, 'driver_location')
    tc.disconnect()


def test_cliente_final_solo_con_token_de_tracking(app, client, _seed, sio):
    ped_id = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 ORDER BY PED_ID LIMIT 1")[0]['PED_ID']
    cho_id = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")[0]['CHO_ID']
    execute("UPDATE PEDIDOS SET PED_ESTADO='EN_RUTA', CHO_ID=? WHERE PED_ID=?", [cho_id, ped_id])
    token = secrets.token_hex(16)
    execute("INSERT INTO CLIENTE_FINAL (EMP_ID, PED_ID, CLIF_NOMBRE, CLIF_TOKEN_TRACKING) VALUES (1, ?, 'x', ?)",
            [ped_id, token])

    # pedido_id suelto (IDs secuenciales): ya no basta
    adivina = sio.test_client(app, query_string='client=1')
    adivina.emit('client_subscribe_order', {'pedido_id': ped_id})
    assert any(e['name'] == 'subscribe_error' for e in adivina.get_received())

    # token de tracking: entra y recibe la posicion en vivo
    bueno = sio.test_client(app, query_string='client=1')
    bueno.emit('client_subscribe_order', {'token': token})
    assert any(e['name'] == 'subscribed' for e in bueno.get_received())

    admin = _login(client, 'admin', 'admin123')
    r = client.post('/api/tracking', headers={'Authorization': f'Bearer {admin}'},
                    json={'choId': cho_id, 'latitud': 19.42, 'longitud': -99.12})
    assert r.status_code == 200
    assert _events(bueno, 'driver_location')
    assert _events(adivina, 'driver_location') == []

    # token de otro tenant registrado contra un pedido ajeno: no vale
    malo = secrets.token_hex(16)
    execute("INSERT INTO CLIENTE_FINAL (EMP_ID, PED_ID, CLIF_NOMBRE, CLIF_TOKEN_TRACKING) VALUES (2, ?, 'x', ?)",
            [ped_id, malo])
    otro = sio.test_client(app, query_string='client=1')
    otro.emit('client_subscribe_order', {'token': malo})
    assert any(e['name'] == 'subscribe_error' for e in otro.get_received())
    for tc in (adivina, bueno, otro):
        tc.disconnect()
