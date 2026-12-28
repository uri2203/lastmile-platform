# -*- coding: utf-8 -*-
"""Lanzamiento mundial: lo que salio al correr el ciclo completo como usuario por pais.

- El "hoy" del tablero y del cobro contra entrega es el de la zona de la empresa.
- Fuera de Mexico los telefonos que se capturan se guardan en E.164 con la lada
  del pais (Mexico se guarda igual que siempre).
- La factura generica se puede emitir desde un envio entregado (una sola vez).
- El cierre de cuenta y los datos de muestra no hablan de CFDI ni de Mexico
  fuera de Mexico.
- Los importes impresos se leen con los separadores del idioma.
"""
import uuid
from datetime import datetime, timedelta, timezone

from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers
from tests.test_lanzamiento_mundial import _tenant, _h


def _pedido(t, estado='ENTREGADO', costo=250, forma='EFECTIVO', cho_id=None, moneda=None):
    num = 'MC-%s' % uuid.uuid4().hex[:8]
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_EMAIL, PED_DESTINO_DIR, "
            "PED_COSTO_TOTAL, PED_ESTADO, PED_FORMA_PAGO, CHO_ID, PED_MONEDA) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [t['emp_id'], num, 'Kunde GmbH', 'kunde@example.test', 'Hauptstr. 1, 10115 Berlin', costo, estado,
             forma, cho_id, moneda])
    return query("SELECT PED_ID FROM PEDIDOS WHERE PED_NUMERO=?", [num])[0]['PED_ID']


# ---------------------------------------------------------------- zona horaria
def test_tablero_cuenta_el_dia_con_la_zona_de_la_empresa():
    import paneles
    t = _tenant('JP')
    inicio, _fin, _ant = paneles.periodo_rango('hoy', t['emp_id'])
    from zoneinfo import ZoneInfo
    local = inicio.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Asia/Tokyo'))
    assert (local.hour, local.minute) == (0, 0)
    # Mexico sin zona elegida: la medianoche del centro de Mexico, como antes.
    mx = crear_tenant('STARTER')
    inicio_mx, _f, _a = paneles.periodo_rango('hoy', mx['emp_id'])
    local_mx = inicio_mx.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('America/Mexico_City'))
    assert (local_mx.hour, local_mx.minute) == (0, 0)
    assert paneles.periodo_rango('hoy')[0] == paneles._local_midnight_utc(0)


def test_cobro_contra_entrega_de_hoy_en_la_zona_y_moneda_de_la_empresa(client):
    t = _tenant('JP')
    ped = _pedido(t, costo=3000, moneda='JPY')
    # Cobrado hace 2 minutos (UTC): es "hoy" en Tokio.
    hace = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime('%Y-%m-%d %H:%M:%S')
    execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='COBRADO', PED_CANTIDAD_COBRADA=3000, PED_PAGO_FECHA=? "
            "WHERE PED_ID=?", [hace, ped])
    # Cobrado antes de la medianoche de Tokio: ya no es de hoy.
    import paneles
    ayer = (paneles._local_midnight_utc(0, t['emp_id']) - timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S')
    ped2 = _pedido(t, costo=1000, moneda='JPY')
    execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='COBRADO', PED_CANTIDAD_COBRADA=1000, PED_PAGO_FECHA=? "
            "WHERE PED_ID=?", [ayer, ped2])
    j = client.get('/api/cod/dashboard', headers=_h(t)).get_json()
    assert j['moneda'] == 'JPY' and j['data']['moneda'] == 'JPY'
    hoy = {k.lower(): v for k, v in j['data']['cod_hoy'].items()}
    assert int(hoy['count']) == 1 and float(hoy['total']) == 3000


def test_incidencia_de_cobro_con_la_moneda_de_la_empresa():
    import pedido_eventos as ev
    t = _tenant('DE')
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_ESTATUS) VALUES (?, 'Fahrer', 'ACTIVO')", [t['emp_id']])
    cho = query("SELECT MAX(CHO_ID) AS ID FROM CHOFERES WHERE EMP_ID=?", [t['emp_id']])[0]
    cho = cho.get('ID') or cho.get('id')
    ped = _pedido(t, estado='EN_RUTA', costo=100, cho_id=cho, moneda='EUR')
    r = ev.registrar_cobro_contraentrega(t['emp_id'], ped, 90, 'admin', 'admin')
    assert r['incidencia'] is True
    inc = query("SELECT INC_DESCRIPCION FROM INCIDENCIAS WHERE PED_ID=?", [ped])[0]['INC_DESCRIPCION']
    assert 'EUR 100.00' in inc and '$' not in inc


# ---------------------------------------------------------------- telefonos
def test_fuera_de_mexico_los_telefonos_se_guardan_en_e164(client):
    t = _tenant('US')
    r = client.post('/api/choferes', headers=_h(t), json={'nombre': 'Driver', 'telefono': '(512) 555-0100'})
    assert r.get_json()['success']
    assert query("SELECT CHO_TELEFONO FROM CHOFERES WHERE EMP_ID=? AND CHO_NOMBRE='Driver'",
                 [t['emp_id']])[0]['CHO_TELEFONO'] == '+15125550100'
    r = client.post('/api/pedidos', headers=_h(t), json={'clienteNombre': 'Cliente', 'clienteTelefono': '512 555 0199',
                                                         'destinoDir': '1 Main St', 'costoTotal': 10})
    assert r.status_code in (200, 201), r.get_json()
    assert query("SELECT PED_CLIENTE_TELEFONO FROM PEDIDOS WHERE EMP_ID=? ORDER BY PED_ID DESC LIMIT 1",
                 [t['emp_id']])[0]['PED_CLIENTE_TELEFONO'] == '+15125550199'
    # Mexico: tal cual, como siempre.
    mx = crear_tenant('STARTER')
    client.post('/api/choferes', headers=_h(mx), json={'nombre': 'Chofer MX', 'telefono': '55 1234 5678'})
    assert query("SELECT CHO_TELEFONO FROM CHOFERES WHERE EMP_ID=? AND CHO_NOMBRE='Chofer MX'",
                 [mx['emp_id']])[0]['CHO_TELEFONO'] == '55 1234 5678'


def test_datos_de_muestra_sin_rfc_ni_telefonos_de_mexico_fuera_de_mexico():
    import datos_muestra
    t = _tenant('DE')
    execute("UPDATE EMPRESAS SET EMP_DIRECCION='Berlin' WHERE EMP_ID=?", [t['emp_id']])
    datos_muestra.sembrar(t['emp_id'])
    cli = query("SELECT CLI_RFC, CLI_TELEFONO, CLI_CIUDAD FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_MUESTRA='S'",
                [t['emp_id']])
    assert cli and all(not c['CLI_RFC'] and not c['CLI_TELEFONO'] and c['CLI_CIUDAD'] == 'Berlin' for c in cli)
    cho = query("SELECT CHO_TELEFONO FROM CHOFERES WHERE EMP_ID=? AND CHO_MUESTRA='S'", [t['emp_id']])
    assert cho and all(not c['CHO_TELEFONO'] for c in cho)
    mx = crear_tenant('STARTER')
    datos_muestra.sembrar(mx['emp_id'])
    assert query("SELECT CLI_RFC FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_MUESTRA='S' ORDER BY CLI_ID LIMIT 1",
                 [mx['emp_id']])[0]['CLI_RFC'] == 'DNO230303AB1'


# ---------------------------------------------------------------- factura desde un envio
def test_factura_generica_desde_un_envio_entregado_una_sola_vez(client):
    t = _tenant('DE')
    ped = _pedido(t, costo=250, moneda='EUR')
    pendiente = _pedido(t, estado='EN_RUTA', costo=99, moneda='EUR')
    lista = client.get('/api/facturas-genericas/pedidos', headers=_h(t)).get_json()['data']
    ids = [p['id'] for p in lista]
    assert ped in ids and pendiente not in ids
    body = {'ped_id': ped, 'receptor': {'nombre': '', 'numero_fiscal': '', 'direccion': '', 'email': ''},
            'conceptos': []}
    r = client.post('/api/facturas-genericas', headers=_h(t), json=body)
    assert r.status_code == 201, r.get_json()
    f = r.get_json()['data']
    assert f['ped_id'] == ped and f['receptor']['nombre'] == 'Kunde GmbH'
    assert f['receptor']['email'] == 'kunde@example.test' and 'Hauptstr' in f['receptor']['direccion']
    assert (f['subtotal'], f['total']) == (250.0, 297.5)
    assert ped not in [p['id'] for p in client.get('/api/facturas-genericas/pedidos', headers=_h(t)).get_json()['data']]
    r = client.post('/api/facturas-genericas', headers=_h(t), json=body)
    assert r.status_code == 409 and r.get_json()['error'] == 'Este envio ya tiene una factura: %s' % f['folio']
    # En el idioma de la persona.
    r = client.post('/api/facturas-genericas', headers=dict(_h(t), **{'X-Lang': 'de'}), json=body)
    assert r.get_json()['error'] == 'Für diese Sendung gibt es bereits eine Rechnung: %s' % f['folio']
    # Anulada, el envio se puede volver a facturar.
    client.post('/api/facturas-genericas/%d/anular' % f['id'], headers=_h(t), json={'motivo': 'Fehler'})
    assert client.post('/api/facturas-genericas', headers=_h(t), json=body).status_code == 201


def test_seccion_facturas_avisa_la_regla_fiscal_del_pais(client):
    j = client.get('/api/facturas-genericas', headers=_h(_tenant('DE'))).get_json()
    assert j['aviso_fiscal'] is True and j['factura_electronica'] is None
    j = client.get('/api/facturas-genericas', headers=_h(_tenant('NL'))).get_json()
    assert j['aviso_fiscal'] is False


def test_importes_impresos_con_los_separadores_del_idioma(client):
    from factura_generica import _monto
    assert _monto(1234.5, 'EUR', 'de', 'DE') == '1.234,50 EUR'
    assert _monto(1234.5, 'EUR', 'fr', 'FR') == '1 234,50 EUR'
    assert _monto(1234.5, 'USD', 'en', 'US') == '1,234.50 USD'
    assert _monto(1234.5, 'EUR', 'es', 'ES') == '1.234,50 EUR'
    assert _monto(1234.5, 'USD', 'es', 'PR') == '1,234.50 USD'
    assert _monto(1234.5, 'CHF', 'de', 'CH') == "1'234.50 CHF"
    assert _monto(1234567, 'JPY', 'ja', 'JP') == '1,234,567 JPY'
    t = _tenant('DE')
    f = client.post('/api/facturas-genericas', headers=_h(t), json={
        'receptor': {'nombre': 'Kunde'}, 'conceptos': [{'descripcion': 'X', 'cantidad': 1, 'precio_unitario': 1000}]
    }).get_json()['data']
    html = client.get('/api/facturas-genericas/%d/html?lang=de' % f['id'], headers=_h(t)).get_data(as_text=True)
    assert '1.190,00 EUR' in html


# ---------------------------------------------------------------- cierre
def test_cierre_de_cuenta_fuera_de_mexico_no_habla_de_cfdi(client):
    from security import hash_password
    for pais, esperado in (('FR', 'Las facturas y los importes se conservan el tiempo que exige la ley fiscal'),
                           (None, 'Las facturas (CFDI) y los importes se conservan 5 anos')):
        t = _tenant(pais) if pais else crear_tenant('STARTER')
        execute("UPDATE USUARIOS SET USU_PASS=? WHERE USU_ID=?", [hash_password('Clave-123x!'), t['usu_id']])
        nombre = query("SELECT EMP_NOMBRE FROM EMPRESAS WHERE EMP_ID=?", [t['emp_id']])[0]['EMP_NOMBRE']
        r = client.post('/api/empresa/baja', headers=dict(headers(token(t)), **{'X-Lang': 'es'}),
                        json={'confirmacion': nombre, 'password': 'Clave-123x!'})
        assert r.status_code == 200, r.get_json()
        assert r.get_json()['conservado'].startswith(esperado)


# ---------------------------------------------------------------- montos en mensajes
def test_mensajes_con_monto_en_la_moneda_de_la_empresa(client):
    from notification_service import _costo_texto
    de = _tenant('DE')
    assert _costo_texto(de['emp_id'], {'PED_COSTO_TOTAL': 1234.5, 'PED_MONEDA': 'EUR'}) == '1.234,50 EUR'
    mx = crear_tenant('STARTER')
    assert _costo_texto(mx['emp_id'], {'PED_COSTO_TOTAL': 1234.5}) == '$1,234.50'
    # Liquidacion parcial de un chofer en euros.
    execute("INSERT INTO DRIVER_SETTLEMENTS (EMP_ID, CHO_ID, SETTLE_FECHA_INICIO, SETTLE_FECHA_FIN, "
            "SETTLE_TOTAL_PEDIDOS, SETTLE_TOTAL_COD, SETTLE_TOTAL_COMISION, SETTLE_TOTAL_A_DEPOSITAR, SETTLE_ESTATUS, "
            "SETTLE_DIFERENCIA, SETTLE_MONEDA) VALUES (?, 1, '2026-12-28', '2026-12-28', 1, 100, 0, 100, "
            "'PENDIENTE', 0, 'EUR')", [de['emp_id']])
    sid = query("SELECT MAX(SETTLE_ID) AS ID FROM DRIVER_SETTLEMENTS WHERE EMP_ID=?", [de['emp_id']])[0]
    sid = sid.get('ID') or sid.get('id')
    r = client.post('/api/settlements/%d/deposit' % sid, headers=_h(de), json={'monto': 40, 'referencia': 'x'})
    j = r.get_json()
    assert j['success'] and j['message'] == 'Deposito registrado; faltan 60.00 EUR' and j['moneda'] == 'EUR'
    r = client.post('/api/settlements/%d/deposit' % sid, headers=dict(_h(de), **{'X-Lang': 'de'}),
                    json={'monto': 10, 'referencia': 'y'})
    assert r.get_json()['message'] == 'Einzahlung erfasst; es fehlen noch 50.00 EUR'


def test_limite_del_plan_sugiere_el_precio_en_la_moneda_de_cobro():
    from saas_billing import verificar_limite
    t = _tenant('JP')
    for i in range(12):
        execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_ESTATUS) VALUES (?, ?, 'ACTIVO')", [t['emp_id'], 'C%d' % i])
    r = verificar_limite(t['emp_id'], 'choferes')
    assert r and r['plan_sugerido']['moneda'] == 'JPY' and r['plan_sugerido']['precio'] == 20500
    assert '20,500 JPY/mes' in r['error'] and 'MXN' not in r['error']
