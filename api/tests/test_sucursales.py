# -*- coding: utf-8 -*-
"""Multi-sucursal (Enterprise en la web): alta, asignacion y filtros."""
from db import query
from tests.billing_fixtures import crear_tenant, token, headers


def test_enterprise_da_de_alta_sucursales_y_filtra(client):
    t = crear_tenant('ENTERPRISE')
    h = headers(token(t))
    r = client.post('/api/sucursales', headers=h, json={'nombre': 'Norte', 'direccion': 'Av. 1'})
    assert r.status_code == 200, r.get_json()
    norte = r.get_json()['suc_id']
    sur = client.post('/api/sucursales', headers=h, json={'nombre': 'Sur'}).get_json()['suc_id']
    assert client.post('/api/sucursales', headers=h, json={'nombre': 'norte'}).status_code == 400
    # pedido y chofer con sucursal
    r = client.post('/api/pedidos', headers=h, json={'clienteNombre': 'A', 'destinoDir': 'x', 'destinoLat': 19.4,
                                                     'destinoLon': -99.1, 'sucId': norte})
    assert r.status_code == 200
    client.post('/api/pedidos', headers=h, json={'clienteNombre': 'B', 'destinoDir': 'y', 'destinoLat': 19.4,
                                                 'destinoLon': -99.1, 'sucId': sur})
    c = client.post('/api/choferes', headers=h, json={'nombre': 'Chofer Norte', 'sucId': norte}).get_json()
    assert c['cho_id']
    peds = client.get(f'/api/pedidos?sucursal={norte}', headers=h).get_json()['data']
    assert [p['PED_CLIENTE_NOMBRE'] for p in peds] == ['A']
    chos = client.get(f'/api/choferes?sucursal={norte}', headers=h).get_json()['data']
    assert [x['CHO_NOMBRE'] for x in chos] == ['Chofer Norte']
    lista = client.get('/api/sucursales', headers=h).get_json()
    assert lista['permitida'] and {x['SUC_NOMBRE']: x['PEDIDOS'] for x in lista['data']} == {'Norte': 1, 'Sur': 1}
    # reasignar y dar de baja
    r = client.post('/api/sucursales/asignar', headers=h, json={'cho_id': c['cho_id'], 'suc_id': sur})
    assert r.status_code == 200
    assert client.delete(f'/api/sucursales/{sur}', headers=h).status_code == 200
    assert query("SELECT CHO_SUC_ID FROM CHOFERES WHERE CHO_ID=?", [c['cho_id']])[0]['CHO_SUC_ID'] is None


def test_sucursal_de_otra_empresa_no_se_asigna(client):
    t = crear_tenant('ENTERPRISE')
    otro = crear_tenant('ENTERPRISE')
    suc = client.post('/api/sucursales', headers=headers(token(otro)), json={'nombre': 'Ajena'}).get_json()['suc_id']
    h = headers(token(t))
    client.post('/api/pedidos', headers=h, json={'clienteNombre': 'Z', 'destinoDir': 'x', 'destinoLat': 19.4,
                                                 'destinoLon': -99.1, 'sucId': suc})
    fila = query("SELECT PED_SUC_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_CLIENTE_NOMBRE='Z'", [t['emp_id']])[0]
    assert fila['PED_SUC_ID'] is None
    assert client.post('/api/sucursales/asignar', headers=h, json={'ped_id': 1, 'suc_id': suc}).status_code == 404
    assert client.delete(f'/api/sucursales/{suc}', headers=h).status_code == 404


def test_starter_no_da_de_alta_sucursales(client):
    t = crear_tenant('STARTER')
    r = client.post('/api/sucursales', headers=headers(token(t)), json={'nombre': 'X'})
    assert r.status_code == 402 and r.get_json()['code'] == 'PLAN_SIN_SUCURSALES'
