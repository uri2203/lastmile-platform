# -*- coding: utf-8 -*-
"""Prioridad URGENTE cotiza como promete la web ("Urgente (+$50)", "Recargo
Urgente ($)" configurable) y se configura en Zonas y tarifas.

Antes la prioridad se guardaba pero el envio se cobraba como normal.
"""
from db import query
from tests.billing_fixtures import crear_tenant, token, headers

TARIFA = {'servicio': 'ESTANDAR', 'monto_base': 40, 'monto_por_kg': 5, 'monto_por_km': 0,
          'monto_minimo': 10, 'seguro_pct': 0}


def _tenant_con_zona(client, recargo=None):
    t = crear_tenant('PRO')
    h = headers(token(t))
    tarifa = dict(TARIFA)
    if recargo is not None:
        tarifa['recargo_urgente'] = recargo
    r = client.post('/api/zonas', headers=h, json={
        'nombre': 'Centro', 'radio_km': 50, 'centro_lat': 19.43, 'centro_lng': -99.13, 'tarifas': [tarifa]})
    assert r.status_code == 200, r.get_json()
    return t, h, r.get_json()['zon_id']


def _cotizar(client, h, zon_id, **extra):
    cuerpo = {'zona_id': zon_id, 'servicio': 'ESTANDAR', 'peso_kg': 2}
    cuerpo.update(extra)
    r = client.post('/api/zonas/cotizar', headers=h, json=cuerpo)
    assert r.status_code == 200
    d = r.get_json()
    assert d['success'], d
    return d['data']


def test_urgente_suma_el_recargo_configurado(client):
    t, h, zon = _tenant_con_zona(client, recargo=80)
    normal = _cotizar(client, h, zon)
    urgente = _cotizar(client, h, zon, prioridad='URGENTE')
    assert normal['total'] == 50.0 and normal['recargo_urgente'] == 0
    assert urgente['total'] == 130.0 and urgente['recargo_urgente'] == 80.0 and urgente['urgente'] is True


def test_sin_capturar_recargo_se_cobra_el_prometido_50(client):
    t, h, zon = _tenant_con_zona(client)
    assert _cotizar(client, h, zon, prioridad='urgente')['recargo_urgente'] == 50.0
    assert _cotizar(client, h, zon, prioridad='ALTA')['recargo_urgente'] == 0


def test_editar_la_zona_actualiza_la_tarifa_en_vez_de_duplicarla(client):
    """El panel manda las tarifas sin id: antes cada edicion insertaba otra fila
    y la cotizacion seguia usando la vieja."""
    t, h, zon = _tenant_con_zona(client, recargo=80)
    nueva = dict(TARIFA, monto_base=60, recargo_urgente=25)
    r = client.put(f'/api/zonas/{zon}', headers=h, json={
        'nombre': 'Centro', 'radio_km': 50, 'centro_lat': 19.43, 'centro_lng': -99.13, 'tarifas': [nueva]})
    assert r.status_code == 200
    filas = query("SELECT * FROM ZONA_TARIFAS WHERE ZTA_ZON_ID=? AND ZTA_SERVICIO='ESTANDAR'", [zon])
    assert len(filas) == 1 and float(filas[0]['ZTA_RECARGO_URGENTE']) == 25.0
    urgente = _cotizar(client, h, zon, prioridad='URGENTE')
    assert urgente['total'] == 60 + 10 + 25


def test_el_portal_y_las_apps_cobran_el_urgente(client):
    """POST /api/shipments (portal del cliente y apps) con prioridad URGENTE."""
    t, h, zon = _tenant_con_zona(client, recargo=70)
    base = {'destination_address': 'Centro, CDMX', 'dest_lat': 19.43, 'dest_lng': -99.13,
            'weight_kg': 2, 'service_type': 'estandar', 'payment_method': 'EFECTIVO'}
    r1 = client.post('/api/shipments', headers=h, json=dict(base, priority='NORMAL'))
    r2 = client.post('/api/shipments', headers=h, json=dict(base, priority='URGENTE'))
    assert r1.status_code == 200 and r2.status_code == 200, (r1.get_json(), r2.get_json())
    b1, b2 = r1.get_json()['cost_breakdown'], r2.get_json()['cost_breakdown']
    assert b2['recargo_urgente'] == 70.0
    assert round(b2['total'] - b1['total'], 2) == 70.0
    guardado = query("SELECT PED_COSTO_TOTAL, PED_PRIORIDAD FROM PEDIDOS WHERE EMP_ID=? AND PED_PRIORIDAD='URGENTE'",
                     [t['emp_id']])
    assert guardado and float(guardado[0]['PED_COSTO_TOTAL']) == b2['total']


def test_sin_zonas_la_regla_general_tambien_cobra_el_urgente(client):
    t = crear_tenant('PRO')
    h = headers(token(t))
    base = {'destination_address': 'Lejos', 'dest_lat': 25.6, 'dest_lng': -100.3, 'weight_kg': 1,
            'payment_method': 'EFECTIVO'}
    b1 = client.post('/api/shipments', headers=h, json=base).get_json()['cost_breakdown']
    b2 = client.post('/api/shipments', headers=h, json=dict(base, priority='URGENTE')).get_json()['cost_breakdown']
    assert b1['metodo'] == b2['metodo'] == 'regla_general'
    assert round(b2['total'] - b1['total'], 2) == 50.0


def test_recargo_invalido_o_negativo():
    from tarifas import recargo_urgente_de_entrada
    assert recargo_urgente_de_entrada('') == 50.0
    assert recargo_urgente_de_entrada('abc') == 50.0
    assert recargo_urgente_de_entrada(-5) == 0.0
    assert recargo_urgente_de_entrada('12.5') == 12.5
