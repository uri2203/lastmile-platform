"""Contra entrega (COD), liquidaciones y estado de pago."""
from unittest import mock

import pytest

from .movil_util import limpiar, app_client, crear_usuario, chofer_ligado, crear_pedido, h, registrar_pedido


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


@pytest.fixture(scope='module')
def admin(c):
    u = crear_usuario('admin')
    return h(c, u)


def _holdings(ped_id):
    from db import query
    return query("SELECT * FROM DRIVER_CASH_HOLDINGS WHERE PED_ID=? AND CASH_ESTADO<>'DUPLICADO'", [ped_id])


def test_chofer_no_cobra_pedido_ajeno(c):
    a, b = chofer_ligado(), chofer_ligado()
    pid = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', costo=850)
    r = c.post(f'/api/pedidos/{pid}/collect-cash', headers=h(c, b), json={'monto': 1})
    assert r.status_code == 403
    assert _holdings(pid) == []


def test_un_solo_cobro_y_diferencia_como_incidencia(c):
    from db import query
    a = chofer_ligado()
    ha = h(c, a)
    pid = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', costo=850)
    r = c.post(f'/api/pedidos/{pid}/collect-cash', headers=ha, json={'monto': 800})
    assert r.status_code == 200, r.get_data(as_text=True)
    d = r.get_json()['data']
    assert d['esperado'] == 850 and d['diferencia'] == -50 and d['incidencia'] is True
    r2 = c.post(f'/api/pedidos/{pid}/collect-cash', headers=ha, json={'monto': 850})
    assert r2.status_code == 409
    hs = _holdings(pid)
    assert len(hs) == 1 and hs[0]['CASH_MONTO'] == 800 and hs[0]['CASH_MONTO_ESPERADO'] == 850
    inc = query("SELECT INC_TIPO FROM INCIDENCIAS WHERE PED_ID=? AND INC_TIPO='DIFERENCIA_COBRO'", [pid])
    assert len(inc) == 1
    ped = query("SELECT PED_PAGO_ESTATUS, PED_CANTIDAD_COBRADA FROM PEDIDOS WHERE PED_ID=?", [pid])[0]
    assert ped['PED_PAGO_ESTATUS'] == 'COBRADO' and ped['PED_CANTIDAD_COBRADA'] == 800


def test_unique_ped_id_en_bd(c):
    from db import execute
    a = chofer_ligado()
    pid = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA')
    execute("INSERT INTO DRIVER_CASH_HOLDINGS (EMP_ID, CHO_ID, PED_ID, CASH_MONTO) VALUES (1, ?, ?, 10)", [a['cho_id'], pid])
    with pytest.raises(Exception):
        execute("INSERT INTO DRIVER_CASH_HOLDINGS (EMP_ID, CHO_ID, PED_ID, CASH_MONTO) VALUES (1, ?, ?, 10)",
                [a['cho_id'], pid])


def test_pedido_no_efectivo_no_se_cobra(c):
    a = chofer_ligado()
    pid = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', forma_pago='TARJETA')
    r = c.post(f'/api/pedidos/{pid}/collect-cash', headers=h(c, a), json={'monto': 100})
    assert r.status_code == 400


def test_app_chofer_cod_crea_holding_por_via_validada(c):
    """La app manda 'COD' o 'EFECTIVO' y cod_amount: se crea el cobro real."""
    from db import query
    a = chofer_ligado()
    ha = h(c, a)
    for forma in ('EFECTIVO', 'COD'):
        pid = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', forma_pago=forma, costo=300)
        det = c.get(f'/api/deliveries/{pid}', headers=ha).get_json()
        assert det['cod_required'] is True
        r = c.put(f'/api/deliveries/{pid}/status', headers=ha, json={'status': 'ENTREGADO'})
        assert r.status_code == 400 and r.get_json()['code'] == 'COBRO_REQUERIDO'
        r = c.put(f'/api/deliveries/{pid}/status', headers=ha, json={'status': 'ENTREGADO', 'cod_amount': 300})
        assert r.status_code == 200, r.get_data(as_text=True)
        hs = _holdings(pid)
        assert len(hs) == 1 and hs[0]['CHO_ID'] == a['cho_id'] and hs[0]['CASH_MONTO'] == 300
        assert query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_ESTADO'] == 'ENTREGADO'


def test_liquidacion_no_cuenta_doble_y_deposito_parcial(c, admin):
    from db import query
    a = chofer_ligado()
    ha = h(c, a)
    p1 = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', costo=100)
    p2 = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', costo=200)
    for pid, m in ((p1, 100), (p2, 200)):
        assert c.post(f'/api/pedidos/{pid}/collect-cash', headers=ha, json={'monto': m}).status_code == 200
    g1 = c.post('/api/settlements/generate', headers=admin, json={'cho_id': a['cho_id']}).get_json()
    assert g1['success'] and g1['total_cod'] == 300 and g1['pedidos'] == 2
    g2 = c.post('/api/settlements/generate', headers=admin, json={'cho_id': a['cho_id']})
    assert g2.status_code == 400  # los mismos cobros ya estan en la liquidacion 1

    # Cobro posterior a la liquidacion
    p3 = crear_pedido(cho_id=a['cho_id'], estado='EN_RUTA', costo=777)
    assert c.post(f'/api/pedidos/{p3}/collect-cash', headers=ha, json={'monto': 777}).status_code == 200

    sid = g1['settlement_id']
    d = c.post(f'/api/settlements/{sid}/deposit', headers=admin, json={'monto': 0.01, 'referencia': 'r1'}).get_json()
    assert d['estatus'] == 'PARCIAL' and d['diferencia'] == pytest.approx(299.99)
    s = query("SELECT SETTLE_ESTATUS FROM DRIVER_SETTLEMENTS WHERE SETTLE_ID=?", [sid])[0]
    assert s['SETTLE_ESTATUS'] == 'PARCIAL'
    assert all(h_['CASH_ESTADO'] == 'HOLDING' for h_ in _holdings(p1) + _holdings(p2) + _holdings(p3))

    d = c.post(f'/api/settlements/{sid}/deposit', headers=admin, json={'monto': 299.99, 'referencia': 'r2'}).get_json()
    assert d['estatus'] == 'COMPLETADO'
    assert _holdings(p1)[0]['CASH_ESTADO'] == 'DEPOSITED' and _holdings(p2)[0]['CASH_ESTADO'] == 'DEPOSITED'
    assert _holdings(p3)[0]['CASH_ESTADO'] == 'HOLDING'  # el posterior no se toca
    assert c.post(f'/api/settlements/{sid}/deposit', headers=admin,
                  json={'monto': 1, 'referencia': 'r3'}).status_code == 409


def test_pedido_nace_pendiente_de_pago(c, admin):
    from db import query
    for nombre, extra in (('sinpago', {}), ('oxxo', {'formaPago': 'OXXO'}), ('tarjeta', {'formaPago': 'TARJETA'})):
        tag = f'{nombre}-{query("SELECT COUNT(*) AS N FROM PEDIDOS")[0]["N"]}'
        body = {'clienteNombre': tag, 'destinoDir': 'x', 'destinoLat': 19.4, 'destinoLon': -99.1, 'costoTotal': 500}
        body.update(extra)
        assert c.post('/api/pedidos', headers=admin, json=body).status_code == 200
        p = query("SELECT PED_ID, PED_PAGO_ESTATUS FROM PEDIDOS WHERE PED_CLIENTE_NOMBRE=? ORDER BY PED_ID DESC LIMIT 1",
                  [tag])[0]
        registrar_pedido(p['PED_ID'])
        assert p['PED_PAGO_ESTATUS'] == 'PENDIENTE', nombre


def test_pago_manual_con_auditoria(c, admin):
    from db import query
    pid = crear_pedido(forma_pago='TRANSFERENCIA', costo=400)
    assert c.post(f'/api/pedidos/{pid}/pago-manual', headers=admin, json={}).status_code == 400
    r = c.post(f'/api/pedidos/{pid}/pago-manual', headers=admin, json={'referencia': 'SPEI-123'})
    assert r.status_code == 200
    assert query("SELECT PED_PAGO_ESTATUS FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_PAGO_ESTATUS'] == 'PAGADO'
    aud = query("SELECT AUD_ACCION FROM AUDIT_LOG WHERE AUD_ACCION='pago_manual' AND AUD_REGISTRO_ID=?", [pid])
    assert aud
    assert c.post(f'/api/pedidos/{pid}/pago-manual', headers=admin, json={'referencia': 'x'}).status_code == 409
    efectivo = crear_pedido(forma_pago='EFECTIVO')
    assert c.post(f'/api/pedidos/{efectivo}/pago-manual', headers=admin, json={'referencia': 'x'}).status_code == 400
