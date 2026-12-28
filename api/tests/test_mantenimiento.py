# -*- coding: utf-8 -*-
"""Mantenimiento preventivo real (antes /api/mantenimiento/* devolvia [] fijo)."""
from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers


def _vehiculo(emp):
    execute("INSERT INTO VEHICULOS (EMP_ID, VEH_UNIDAD, VEH_PLACAS) VALUES (?, 'U-1', 'ABC123')", [emp])
    return query("SELECT MAX(VEH_ID) AS M FROM VEHICULOS WHERE EMP_ID=?", [emp])[0]['M']


def _unidad(client, h, vid):
    d = client.get('/api/mantenimiento/unidades', headers=h).get_json()
    return [u for u in d['data'] if u['VEH_ID'] == vid][0], d


def test_estado_segun_intervalo_y_alerta_de_la_empresa(client):
    t = crear_tenant('PRO')
    h = headers(token(t))
    vid = _vehiculo(t['emp_id'])
    cfg = {'service_interval_km': 5000, 'pre_service_alert_km': 500, 'maintenance_notifications': True}
    r = client.post('/api/tenant/config', headers=h, json=cfg)
    assert r.status_code == 200
    assert client.post(f'/api/mantenimiento/unidades/{vid}/km', headers=h, json={'km': 4000}).status_code == 200
    u, _ = _unidad(client, h, vid)
    assert (u['estado'], u['faltan_km'], u['proximo_servicio_km']) == ('AL_CORRIENTE', 1000, 5000)
    client.post(f'/api/mantenimiento/unidades/{vid}/km', headers=h, json={'km': 4600})
    u, d = _unidad(client, h, vid)
    assert u['estado'] == 'PROXIMO' and any(a['VEH_ID'] == vid for a in d['alertas'])
    client.post(f'/api/mantenimiento/unidades/{vid}/km', headers=h, json={'km': 5200})
    assert _unidad(client, h, vid)[0]['estado'] == 'VENCIDO'
    # el odometro no baja
    assert client.post(f'/api/mantenimiento/unidades/{vid}/km', headers=h, json={'km': 100}).status_code == 400
    # registrar servicio lo deja al corriente y deja su orden
    r = client.post(f'/api/mantenimiento/unidades/{vid}/servicio', headers=h, json={'km': 5200, 'notas': 'aceite'})
    assert r.status_code == 200
    u, _ = _unidad(client, h, vid)
    assert u['estado'] == 'AL_CORRIENTE' and u['proximo_servicio_km'] == 10200
    ots = client.get('/api/mantenimiento/ots', headers=h).get_json()['data']
    assert ots[0]['OT_TIPO'] == 'SERVICIO' and ots[0]['OT_ESTADO'] == 'CERRADA'


def test_auto_asignar_revision_abre_la_orden_del_vencido(client):
    t = crear_tenant('PRO')
    h = headers(token(t))
    vid = _vehiculo(t['emp_id'])
    client.post('/api/tenant/config', headers=h, json={'service_interval_km': 1000, 'auto_assign_inspection': True})
    client.post(f'/api/mantenimiento/unidades/{vid}/km', headers=h, json={'km': 1500})
    client.get('/api/mantenimiento/unidades', headers=h)
    abiertas = query("SELECT * FROM MANTENIMIENTO_OTS WHERE VEH_ID=? AND OT_ESTADO='ABIERTA'", [vid])
    assert len(abiertas) == 1 and abiertas[0]['OT_TIPO'] == 'REVISION'
    client.post(f'/api/mantenimiento/unidades/{vid}/servicio', headers=h, json={})
    assert not query("SELECT * FROM MANTENIMIENTO_OTS WHERE VEH_ID=? AND OT_ESTADO='ABIERTA'", [vid])


def test_solo_vehiculos_de_mi_empresa(client):
    t = crear_tenant('PRO')
    otro = crear_tenant('PRO')
    vid = _vehiculo(otro['emp_id'])
    h = headers(token(t))
    assert client.post(f'/api/mantenimiento/unidades/{vid}/km', headers=h, json={'km': 10}).status_code == 404
    assert all(u['VEH_ID'] != vid for u in client.get('/api/mantenimiento/unidades', headers=h).get_json()['data'])
