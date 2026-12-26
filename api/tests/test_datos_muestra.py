# -*- coding: utf-8 -*-
"""Los datos de muestra del alta no cuentan contra el plan y se borran de un clic."""
from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers


def _con_muestra():
    t = crear_tenant('STARTER')
    from datos_muestra import sembrar
    sembrar(t['emp_id'])
    return t


def _n(sql, params):
    r = query(sql, params)[0]
    return int(r.get('N', r.get('n')))


def test_el_alta_crea_los_datos_marcados_y_no_cuentan_contra_el_plan(client):
    t = _con_muestra()
    emp = t['emp_id']
    assert _n("SELECT COUNT(*) AS N FROM CHOFERES WHERE EMP_ID=? AND CHO_MUESTRA='S'", [emp]) == 3
    assert _n("SELECT COUNT(*) AS N FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_MUESTRA='S'", [emp]) == 3
    assert _n("SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID=? AND PED_MUESTRA='S'", [emp]) == 5
    # razon social y RFC ya no salen cruzados
    assert query("SELECT CLI_RAZON_SOCIAL FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_EMAIL='pedidos@distnorte.mx'",
                 [emp])[0]['CLI_RAZON_SOCIAL'] == 'Distribuidora Norte'
    from saas_billing import uso_actual
    assert uso_actual(emp, 'choferes') == 0 and uso_actual(emp, 'pedidos_mes') == 0
    r = client.get('/api/billing/limits', headers=headers(token(t)))
    if r.status_code == 200:
        lim = (r.get_json().get('data') or {}).get('limits') or {}
        if 'choferes' in lim:
            assert lim['choferes']['used'] == 0
    # Starter: los 10 choferes del plan siguen libres para choferes reales
    h = headers(token(t))
    for i in range(10):
        r = client.post('/api/choferes', headers=h, json={'nombre': f'Real {i}', 'telefono': f'55500000{i:02d}'})
        assert r.status_code in (200, 201), (i, r.get_json())
    assert client.post('/api/choferes', headers=h, json={'nombre': 'Once'}).status_code == 402


def test_resumen_y_borrado_de_un_clic(client):
    t = _con_muestra()
    h = headers(token(t))
    r = client.get('/api/empresa/datos-muestra', headers=h)
    assert r.get_json()['data'] == {'clientes': 3, 'choferes': 3, 'pedidos': 5, 'total': 11}
    r = client.delete('/api/empresa/datos-muestra', headers=h)
    assert r.status_code == 200, r.get_json()
    d = r.get_json()['data']
    assert d['borrados'] == {'clientes': 3, 'choferes': 3, 'pedidos': 5}
    assert d['restantes']['total'] == 0
    emp = t['emp_id']
    assert _n("SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID=?", [emp]) == 0
    assert _n("SELECT COUNT(*) AS N FROM CHOFERES WHERE EMP_ID=?", [emp]) == 0


def test_lo_que_ya_se_uso_se_conserva(client):
    t = _con_muestra()
    emp = t['emp_id']
    h = headers(token(t))
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=? AND CHO_MUESTRA='S' ORDER BY CHO_ID", [emp])[0]['CHO_ID']
    cli = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_MUESTRA='S' ORDER BY CLI_ID", [emp])[0]['CLI_ID']
    # un pedido REAL asignado al chofer de muestra y para el cliente de muestra
    execute("INSERT INTO PEDIDOS (EMP_ID, CHO_ID, CLI_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO) "
            "VALUES (?, ?, ?, 'Real', 'Calle real 1', 'PENDIENTE')", [emp, cho, cli])
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_MUESTRA='S' ORDER BY PED_ID", [emp])[0]['PED_ID']
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_PED_ID, FAC_TOTAL, FAC_ESTATUS) VALUES (?, ?, 100, 'TIMBRADA')",
            [emp, ped])
    d = client.delete('/api/empresa/datos-muestra', headers=h).get_json()['data']
    assert d['conservados'] == {'clientes': 1, 'choferes': 1, 'pedidos': 1}
    assert d['borrados'] == {'clientes': 2, 'choferes': 2, 'pedidos': 4}
    assert query("SELECT CHO_MUESTRA FROM CHOFERES WHERE CHO_ID=?", [cho])[0]['CHO_MUESTRA'] == 'N'
    assert query("SELECT PED_ID FROM PEDIDOS WHERE PED_ID=?", [ped])
    assert client.get('/api/empresa/datos-muestra', headers=h).get_json()['data']['total'] == 0


def test_solo_el_admin_borra_y_solo_lo_de_su_empresa(client, auth_headers_operador):
    t = _con_muestra()
    otro = _con_muestra()
    assert client.delete('/api/empresa/datos-muestra', headers=auth_headers_operador).status_code == 403
    client.delete('/api/empresa/datos-muestra', headers=headers(token(t)))
    r = client.get('/api/empresa/datos-muestra', headers=headers(token(otro)))
    assert r.get_json()['data']['total'] == 11


def test_marca_de_datos_previos_a_la_columna(client):
    """Empresas dadas de alta antes: se reconocen por la firma exacta del alta."""
    t = crear_tenant('STARTER')
    emp = t['emp_id']
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_TELEFONO, CHO_EMAIL, CHO_LICENCIA, CHO_ESTATUS) "
            "VALUES (?, 'Carlos', '5551001001', 'carlos@delivery.mx', 'LIC-001', 'ACTIVO')", [emp])
    execute("INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_RFC, CLI_EMAIL, CLI_TELEFONO) "
            "VALUES (?, 'DNO230303', 'Distribuidora Norte', 'pedidos@distnorte.mx', '5551111113')", [emp])
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO) "
            "VALUES (?, 'Cliente Demo 1', 'Direccion 1, Col. Centro', 'PENDIENTE')", [emp])
    from datos_muestra import ensure_columnas, contar
    ensure_columnas()
    assert contar(emp) == {'clientes': 1, 'choferes': 1, 'pedidos': 1, 'total': 3}
    assert query("SELECT CLI_RAZON_SOCIAL FROM CLIENTES_LM WHERE EMP_ID=?", [emp])[0]['CLI_RAZON_SOCIAL'] \
        == 'Distribuidora Norte'
