# -*- coding: utf-8 -*-
"""Historial de rutas y reproduccion (landing-v2): el recorrido de un chofer en
un dia del negocio, en orden y con su distancia."""
from datetime import datetime, timedelta

from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers


def _chofer(emp):
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_ESTATUS) VALUES (?, 'Ruta', 'ACTIVO')", [emp])
    return query("SELECT MAX(CHO_ID) AS M FROM CHOFERES WHERE EMP_ID=?", [emp])[0]['M']


def test_recorrido_del_dia_en_orden_con_km(client):
    t = crear_tenant('PRO')
    emp, h = t['emp_id'], headers(token(t))
    cho = _chofer(emp)
    # 12:00 UTC = 06:00 en CDMX del mismo dia; se insertan desordenados
    base = datetime(2026, 12, 20, 12, 0, 0)
    for i, (lat, lng) in enumerate([(19.43, -99.13), (19.44, -99.13), (19.45, -99.13)]):
        execute("INSERT INTO TRACKING (EMP_ID, CHO_ID, TRK_LATITUD, TRK_LONGITUD, TRK_FECHA) VALUES (?, ?, ?, ?, ?)",
                [emp, cho, lat, lng, (base + timedelta(minutes=10 * (2 - i))).strftime('%Y-%m-%d %H:%M:%S')])
    # 05:00 UTC del 20 = 23:00 del 19 en CDMX: no es del dia 20
    execute("INSERT INTO TRACKING (EMP_ID, CHO_ID, TRK_LATITUD, TRK_LONGITUD, TRK_FECHA) VALUES (?, ?, 1, 1, ?)",
            [emp, cho, '2026-12-20 05:00:00'])
    r = client.get(f'/api/tracking/{cho}/recorrido?fecha=2026-12-20', headers=h)
    assert r.status_code == 200, r.get_json()
    d = r.get_json()['data']
    assert [p['lat'] for p in d['puntos']] == [19.45, 19.44, 19.43]
    assert 2.0 < d['km'] < 2.5


def test_recorrido_solo_de_mi_empresa_y_fecha_valida(client):
    t = crear_tenant('PRO')
    otro = crear_tenant('PRO')
    cho = _chofer(t['emp_id'])
    assert client.get(f'/api/tracking/{cho}/recorrido', headers=headers(token(otro))).status_code == 404
    assert client.get(f'/api/tracking/{cho}/recorrido?fecha=ayer', headers=headers(token(t))).status_code == 400
    r = client.get(f'/api/tracking/{cho}/recorrido', headers=headers(token(t)))
    assert r.status_code == 200 and r.get_json()['data']['puntos'] == []
