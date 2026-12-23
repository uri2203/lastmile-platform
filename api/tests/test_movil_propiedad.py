"""Propiedad y reglas de la API movil: un cliente solo ve/cancela lo suyo, un
chofer solo mueve sus pedidos con estados validos, nadie se queda con el
perfil de otro chofer, y la app nativa avisa igual que el panel web."""
from unittest import mock

import pytest

from .movil_util import limpiar, app_client, crear_usuario, crear_chofer, chofer_ligado, crear_pedido, h, registrar_pedido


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


# ---------------------------------------------------------------- cliente

def test_cliente_no_ve_ni_cancela_envio_ajeno(c):
    from db import query
    duena = crear_usuario('cliente')
    intruso = crear_usuario('cliente')
    pid = crear_pedido(email=duena['email'])
    hi = h(c, intruso)
    assert c.get(f'/api/shipments/{pid}', headers=hi).status_code == 404
    assert c.get(f'/api/deliveries/{pid}', headers=hi).status_code == 404
    assert c.delete(f'/api/shipments/{pid}', headers=hi).status_code == 404
    assert query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_ESTADO'] == 'PENDIENTE'

    hd = h(c, duena)
    assert c.get(f'/api/shipments/{pid}', headers=hd).status_code == 200
    assert c.get(f'/api/deliveries/{pid}', headers=hd).status_code == 200
    r = c.delete(f'/api/shipments/{pid}', headers=hd)
    assert r.status_code == 200
    assert query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_ESTADO'] == 'CANCELADO'


def test_cliente_no_cancela_envio_en_ruta(c):
    duena = crear_usuario('cliente')
    pid = crear_pedido(email=duena['email'], estado='EN_RUTA')
    assert c.delete(f'/api/shipments/{pid}', headers=h(c, duena)).status_code == 409


# ---------------------------------------------------------------- chofer

def test_chofer_no_mueve_pedido_de_otro(c):
    from db import query
    a, b = chofer_ligado(), chofer_ligado()
    pid = crear_pedido(cho_id=a['cho_id'], estado='ASIGNADO', forma_pago='TARJETA')
    hb = h(c, b)
    assert c.put(f'/api/deliveries/{pid}/status', headers=hb, json={'status': 'ENTREGADO'}).status_code == 403
    assert c.post(f'/api/deliveries/{pid}/report', headers=hb,
                  json={'notes': 'x', 'status': 'FALLIDO'}).status_code == 403
    assert c.get(f'/api/deliveries/{pid}', headers=hb).status_code == 404
    assert query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_ESTADO'] == 'ASIGNADO'


def test_estado_libre_y_transicion_invalida(c):
    from db import query
    a = chofer_ligado()
    ha = h(c, a)
    pid = crear_pedido(cho_id=a['cho_id'], estado='ASIGNADO', forma_pago='TARJETA')
    r = c.put(f'/api/deliveries/{pid}/status', headers=ha, json={'status': 'LO_QUE_SEA'})
    assert r.status_code == 400
    r = c.post(f'/api/deliveries/{pid}/report', headers=ha, json={'notes': 'x', 'status': 'CANCELADO'})
    assert r.status_code == 400
    r = c.put(f'/api/deliveries/{pid}/status', headers=ha, json={'status': 'CANCELADO'})
    assert r.status_code == 409  # el chofer no cancela
    entregado = crear_pedido(cho_id=a['cho_id'], estado='ENTREGADO', forma_pago='TARJETA')
    r = c.put(f'/api/deliveries/{entregado}/status', headers=ha, json={'status': 'EN_RUTA'})
    assert r.status_code == 409
    assert query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_ESTADO'] == 'ASIGNADO'
    r = c.put(f'/api/deliveries/{pid}/status', headers=ha, json={'status': 'EN_RUTA'})
    assert r.status_code == 200


def test_chofer_toma_pendiente_sin_asignar(c):
    from db import query
    a = chofer_ligado()
    pid = crear_pedido(forma_pago='TARJETA')
    r = c.put(f'/api/deliveries/{pid}/status', headers=h(c, a), json={'status': 'EN_RUTA'})
    assert r.status_code == 200
    assert query("SELECT CHO_ID FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['CHO_ID'] == a['cho_id']


def test_no_se_roba_perfil_de_chofer(c):
    from db import query
    libre = crear_chofer(email='')  # perfil libre en el tenant
    admin = crear_usuario('admin')
    oper = crear_usuario('operacion')
    c.get('/api/deliveries', headers=h(c, admin))
    r = c.post('/api/gps/update', headers=h(c, oper), json={'latitude': 19.4, 'longitude': -99.1})
    assert r.status_code == 403
    nuevo = crear_usuario('chofer')
    r = c.get('/api/deliveries', headers=h(c, nuevo))
    assert r.status_code == 409
    assert 'admin' in r.get_json()['error']
    usu = query("SELECT CHO_USU_ID FROM CHOFERES WHERE CHO_ID=?", [libre])[0]['CHO_USU_ID']
    assert usu in (None, 0)
    ligados = query("SELECT COUNT(*) AS N FROM CHOFERES WHERE CHO_USU_ID IN (?, ?, ?)",
                    [admin['usu_id'], oper['usu_id'], nuevo['usu_id']])[0]['N']
    assert ligados == 0


def test_liga_por_email_exacto_y_por_admin(c):
    from db import query
    u = crear_usuario('chofer')
    cho = crear_chofer(email=u['email'].upper())
    assert c.get('/api/deliveries', headers=h(c, u)).status_code == 200
    assert query("SELECT CHO_USU_ID FROM CHOFERES WHERE CHO_ID=?", [cho])[0]['CHO_USU_ID'] == u['usu_id']
    # Vinculo manual del admin
    u2 = crear_usuario('chofer')
    cho2 = crear_chofer(email='')
    admin = crear_usuario('admin')
    r = c.put(f'/api/choferes/{cho2}/link-usuario', headers=h(c, admin), json={'usu_id': u2['usu_id']})
    assert r.status_code == 200
    assert c.get('/api/deliveries', headers=h(c, u2)).status_code == 200


def test_tracking_no_acepta_choid_ajeno(c):
    from db import query
    a, b = chofer_ligado(), chofer_ligado()
    r = c.post('/api/tracking', headers=h(c, b), json={'choId': a['cho_id'], 'latitud': 1, 'longitud': 1})
    assert r.status_code == 403
    r = c.post('/api/tracking', headers=h(c, b), json={'latitud': 19.1, 'longitud': -99.2})
    assert r.status_code == 200
    fila = query("SELECT TRK_BATERIA, TRK_VELOCIDAD FROM TRACKING WHERE CHO_ID=? ORDER BY TRK_ID DESC LIMIT 1",
                 [b['cho_id']])[0]
    assert fila['TRK_BATERIA'] is None and fila['TRK_VELOCIDAD'] is None
    admin = crear_usuario('admin', emp_id=2)
    r = c.post('/api/tracking', headers=h(c, admin), json={'choId': a['cho_id'], 'latitud': 1, 'longitud': 1})
    assert r.status_code == 404  # chofer de otro tenant


def test_gps_lote_velocidad_real_y_bateria_null(c):
    from db import query
    a = chofer_ligado()
    lote = [
        {'latitude': 19.40, 'longitude': -99.10, 'speed_mps': 10, 'timestamp': '2026-12-20T10:00:00Z'},
        {'latitude': 19.41, 'longitude': -99.11, 'speed_mps': 5, 'timestamp': '2026-12-20T10:00:30Z'},
        {'latitude': 19.42, 'longitude': -99.12, 'timestamp': '2026-12-20T10:01:00Z'},
    ]
    r = c.post('/api/gps/update', headers=h(c, a), json={'locations': lote})
    assert r.status_code == 200 and r.get_json()['guardados'] == 3
    filas = query("SELECT TRK_VELOCIDAD, TRK_BATERIA FROM TRACKING WHERE CHO_ID=? ORDER BY TRK_ID", [a['cho_id']])
    assert [f['TRK_VELOCIDAD'] for f in filas] == [36.0, 18.0, None]
    assert all(f['TRK_BATERIA'] is None for f in filas)
    pos = query("SELECT CHO_LAT_ACTUAL FROM CHOFERES WHERE CHO_ID=?", [a['cho_id']])[0]
    assert abs(pos['CHO_LAT_ACTUAL'] - 19.42) < 1e-6


def test_rating_real_o_null(c):
    from db import execute
    a = chofer_ligado()
    ha = h(c, a)
    assert c.get('/api/chofer/stats', headers=ha).get_json()['rating'] is None
    p1 = crear_pedido(cho_id=a['cho_id'], estado='ENTREGADO')
    p2 = crear_pedido(cho_id=a['cho_id'], estado='ENTREGADO')
    execute("UPDATE PEDIDOS SET PED_CALIFICACION=5 WHERE PED_ID=?", [p1])
    execute("UPDATE PEDIDOS SET PED_CALIFICACION=4 WHERE PED_ID=?", [p2])
    d = c.get('/api/chofer/stats', headers=ha).get_json()
    assert d['rating'] == 4.5 and d['ratings_count'] == 2


def test_push_register_ignora_role_del_body(c):
    from db import query
    a = chofer_ligado()
    tok = f'ExponentPushToken[t-{a["usu_id"]}]'
    r = c.post('/api/push/register', headers=h(c, a), json={'push_token': tok, 'role': 'cliente'})
    assert r.status_code == 200
    filas = query("SELECT role FROM MOBILE_PUSH_TOKENS WHERE push_token=?", [tok])
    assert len(filas) == 1
    assert (filas[0].get('role') or filas[0].get('ROLE')) == 'chofer'


def test_push_en_ruta_solo_al_cliente_del_pedido(c):
    from db import execute
    duena = crear_usuario('cliente')
    otra = crear_usuario('cliente')
    a = chofer_ligado()
    execute("INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role) VALUES (1, ?, ?, 'ios', 'cliente')",
            [duena['usu_id'], f'ExponentPushToken[d-{duena["usu_id"]}]'])
    execute("INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role) VALUES (1, ?, ?, 'ios', 'cliente')",
            [otra['usu_id'], f'ExponentPushToken[o-{otra["usu_id"]}]'])
    pid = crear_pedido(email=duena['email'], cho_id=a['cho_id'], estado='ASIGNADO', forma_pago='TARJETA')
    enviados = []
    with mock.patch('notification_service._send_expo_messages',
                    side_effect=lambda t, title, body, data=None: enviados.append((list(t), title))):
        r = c.put(f'/api/deliveries/{pid}/status', headers=h(c, a), json={'status': 'EN_RUTA'})
    assert r.status_code == 200
    tokens = [t for lista, title in enviados if title == 'Tu pedido va en camino' for t in lista]
    assert tokens == [f'ExponentPushToken[d-{duena["usu_id"]}]']


def test_app_nativa_avisa_y_sincroniza_entregas(c):
    """El cambio de estado desde la app usa el mismo flujo que el panel:
    correo/SMS/WhatsApp + ENTREGAS."""
    from db import execute, query
    a = chofer_ligado()
    pid = crear_pedido(email='destino@pruebas.mx', cho_id=a['cho_id'], estado='EN_RUTA', forma_pago='TARJETA',
                       telefono='5512345678')
    execute("INSERT INTO ENTREGAS (EMP_ID, PED_ID, CHO_ID, ENT_ESTADO) VALUES (1, ?, ?, 'PENDIENTE')",
            [pid, a['cho_id']])
    import notification_service as ns
    correos = []
    with mock.patch.object(ns.notification_service.email, 'send',
                           side_effect=lambda to, s, html, text_body=None: correos.append(to) or {'success': True, 'status': 'ENVIADO'}):
        r = c.put(f'/api/deliveries/{pid}/status', headers=h(c, a), json={'status': 'ENTREGADO'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert 'destino@pruebas.mx' in correos
    ent = query("SELECT ENT_ESTADO FROM ENTREGAS WHERE PED_ID=?", [pid])[0]
    assert ent['ENT_ESTADO'] == 'ENTREGADO'


def test_costo_por_distancia_real_con_desglose(c):
    from mobile_api import _cotizar_envio, _haversine_km
    cliente = crear_usuario('cliente')
    hc = h(c, cliente)
    body = {'destination_address': 'Destino X', 'dest_lat': 19.4326, 'dest_lng': -99.1332,
            'origin_address': 'Origen Y', 'origin_lat': 19.3000, 'origin_lng': -99.2000,
            'weight_kg': 3, 'service_type': 'estandar', 'payment_method': 'EFECTIVO'}
    r = c.post('/api/shipments', headers=hc, json=body)
    assert r.status_code == 200, r.get_data(as_text=True)
    b = r.get_json()['cost_breakdown']
    km = round(_haversine_km(19.3, -99.2, 19.4326, -99.1332), 2)
    assert b['distancia_km'] == km and b['distancia_fuente'] == 'coordenadas'
    assert b['total'] == _cotizar_envio(1, 'ESTANDAR', 3.0, 0.0, 19.4326, -99.1332, 'Destino X', 19.3, -99.2)['total']
    assert r.get_json()['shipment']['amount'] == b['total']
    registrar_pedido(r.get_json()['shipment']['id'])
    # Sin origen geocodificable: no se inventan 5 km
    with mock.patch('mobile_api._geocode_cached', return_value=(None, None)):
        r2 = c.post('/api/shipments', headers=hc,
                    json={'destination_address': 'Otro', 'origin_address': 'Nada', 'weight_kg': 1})
    b2 = r2.get_json()['cost_breakdown']
    registrar_pedido(r2.get_json()['shipment']['id'])
    assert b2['distancia_km'] is None and b2['cargo_distancia'] == 0 and 'nota' in b2


def test_forma_pago_invalida_rechazada(c):
    cliente = crear_usuario('cliente')
    r = c.post('/api/shipments', headers=h(c, cliente),
               json={'destination_address': 'X', 'dest_lat': 19.4, 'dest_lng': -99.1, 'payment_method': 'BITCOIN'})
    assert r.status_code == 400
    r = c.post('/api/shipments', headers=h(c, cliente),
               json={'destination_address': 'X', 'dest_lat': 19.4, 'dest_lng': -99.1, 'payment_method': 'COD'})
    assert r.status_code == 200
    assert r.get_json()['shipment']['payment_method'] == 'EFECTIVO'
    registrar_pedido(r.get_json()['shipment']['id'])
