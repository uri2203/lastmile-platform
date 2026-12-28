# -*- coding: utf-8 -*-
"""Lanzamiento mundial (27-dic-2026): Last-Mile opera por pais.

Cubre: alta en varios paises, precio y cobro del plan en otra moneda con Stripe
simulado (metodos locales y Stripe Tax), Mercado Pago por pais, factura generica
con IVA/VAT, fecha de negocio con la zona horaria de cada empresa, avisos
legales por region, CFDI/OXXO/SPEI solo en Mexico y que Mexico sigue igual.
"""
import json
import uuid
from datetime import datetime, timezone

import pytest

from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers, superadmin_headers
from tests.test_cobro_saas import FakeStripe, stripe_cfg, _post_stripe, _evento, mp_api  # noqa: F401


def _tenant(pais, plan='STARTER', **kw):
    t = crear_tenant(plan, **kw)
    if pais:
        import paises
        d = paises.PAISES[pais]
        execute("UPDATE EMPRESAS SET EMP_PAIS=?, EMP_MONEDA=?, EMP_ZONA_HORARIA=?, EMP_UNIDADES=? WHERE EMP_ID=?",
                [pais, d['moneda'], d['zonas'][0], d['unidades'], t['emp_id']])
        paises.invalidar(t['emp_id'])
    return t


def _h(t):
    # Las respuestas salen en el idioma de la empresa (el de su pais si no eligio);
    # las pruebas comparan contra el texto base en espanol.
    return dict(headers(token(t)), **{'X-Lang': 'es'})


# ---------------------------------------------------------------- paises
def test_lista_de_paises_cubre_los_12_idiomas(client):
    r = client.get('/api/paises')
    assert r.status_code == 200
    d = r.get_json()
    codigos = {p['codigo'] for p in d['data']}
    for cc in ('MX', 'ES', 'CO', 'AR', 'CL', 'PE', 'US', 'CA', 'GB', 'IE', 'AU', 'IN', 'BR', 'PT', 'FR', 'BE',
               'CH', 'DE', 'AT', 'IT', 'NL', 'JP', 'KR', 'TW', 'SG', 'HK', 'SA', 'AE', 'EG'):
        assert cc in codigos, cc
    assert set(d['por_idioma']) == {'es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl'}
    de = next(p for p in d['data'] if p['codigo'] == 'DE')
    assert de['moneda'] == 'EUR' and de['moneda_cobro'] == 'EUR' and de['consentimiento_cookies'] is True
    gt = next(p for p in d['data'] if p['codigo'] == 'GT')
    assert gt['moneda'] == 'GTQ' and gt['moneda_cobro'] == 'USD'   # sin precio en GTQ: se cobra en dolares
    us = next(p for p in d['data'] if p['codigo'] == 'US')
    assert us['unidades'] == 'mi' and us['fiscal_obligatorio'] is False


def test_telefono_e164_por_pais():
    import paises
    assert paises.telefono_e164('07700 900123', 'GB') == '+447700900123'
    assert paises.telefono_e164('030 1234567', 'DE') == '+49301234567'
    assert paises.telefono_e164('(212) 555-0100', 'US') == '+12125550100'
    assert paises.telefono_e164('090-1234-5678', 'JP') == '+819012345678'
    # Mexico como siempre
    assert paises.telefono_e164('55 1234 5678', 'MX') == '+525512345678'
    assert paises.telefono_e164('5215512345678', 'MX') == '+525512345678'


def test_formato_de_direccion_y_validaciones():
    import paises
    assert paises.formato_direccion('US', '1 Main St', 'Austin', 'TX', '78701') == '1 Main St\nAustin, TX 78701'
    assert paises.formato_direccion('DE', 'Hauptstr. 1', 'Berlin', '', '10115') == 'Hauptstr. 1\n10115 Berlin'
    assert paises.validar_cp('GB', 'SW1A 1AA') and not paises.validar_cp('DE', '1234')
    assert paises.validar_fiscal('DE', 'DE123456789') and not paises.validar_fiscal('DE', 'X1')
    assert paises.validar_fiscal('IN', '27AAPFU0939F1ZV')
    assert paises.validar_fiscal('MX', 'cualquier cosa')   # el RFC se valida como antes (solo obligatorio)


# ---------------------------------------------------------------- alta
def _alta(client, pais=None, rfc='', cp='', tel='', zona=None, unidades=None):
    suf = uuid.uuid4().hex[:6].lower()
    emp = {'nombre': 'Mundial %s' % suf, 'rfc': rfc, 'cp': cp, 'ciudad': 'Ciudad'}
    if pais:
        emp['pais'] = pais
    if zona:
        emp['zona_horaria'] = zona
    if unidades:
        emp['unidades'] = unidades
    datos = {'empresa': emp,
             'usuario': {'nombre': 'Ana Mundial', 'email': 'mundial.%s@ejemplo.test' % suf,
                         'password': 'Abcd1234!xy', 'telefono': tel, 'usuario': 'mundial%s' % suf},
             'plan': 'STARTER'}
    r = client.post('/api/onboarding/register', json=datos)
    return r, datos


def _empresa(emp_id):
    return query("SELECT * FROM EMPRESAS WHERE EMP_ID=?", [emp_id])[0]


@pytest.mark.parametrize('pais,fiscal,cp,tel,moneda,zona,tel_e164', [
    ('ES', 'B12345678', '28001', '612 345 678', 'EUR', 'Europe/Madrid', '+34612345678'),
    ('US', '', '78701', '(512) 555-0100', 'USD', 'America/New_York', '+15125550100'),
    ('JP', 'T1234567890123', '100-0001', '090-1234-5678', 'JPY', 'Asia/Tokyo', '+819012345678'),
    ('BR', '12.345.678/0001-95', '01310-100', '(11) 91234-5678', 'BRL', 'America/Sao_Paulo', '+5511912345678'),
    ('GB', 'GB123456789', 'SW1A 1AA', '07700 900123', 'GBP', 'Europe/London', '+447700900123'),
    ('SA', '310123456700003', '11564', '050 123 4567', 'SAR', 'Asia/Riyadh', '+966501234567'),
])
def test_alta_en_varios_paises(client, pais, fiscal, cp, tel, moneda, zona, tel_e164):
    # lastmile.db (SQLite) persiste entre corridas: libera el numero fiscal de una corrida anterior.
    if fiscal:
        import paises
        execute("UPDATE EMPRESAS SET EMP_RFC=? WHERE EMP_RFC=?",
                ['OLD' + uuid.uuid4().hex[:10], paises.normalizar_fiscal(fiscal).upper()])
    r, datos = _alta(client, pais, fiscal, cp, tel)
    assert r.status_code == 200, r.get_json()
    j = r.get_json()
    assert j['pais'] == pais and j['moneda'] == moneda
    e = _empresa(j['emp_id'])
    assert e['EMP_PAIS'] == pais and e['EMP_MONEDA'] == moneda and e['EMP_ZONA_HORARIA'] == zona
    import paises
    assert e['EMP_UNIDADES'] == paises.PAISES[pais]['unidades']
    u = query("SELECT USU_TELEFONO FROM USUARIOS WHERE USU_EMP_ID=?", [j['emp_id']])[0]
    assert u['USU_TELEFONO'] == tel_e164
    # El idioma por defecto (sin pantalla ni navegador) es el del pais.
    if pais in ('JP', 'BR', 'SA'):
        assert e['EMP_IDIOMA'] == paises.PAISES[pais]['idioma']


def test_alta_con_zona_y_unidades_elegidas(client):
    r, _ = _alta(client, 'US', '', '90001', '', zona='America/Los_Angeles', unidades='km')
    e = _empresa(r.get_json()['emp_id'])
    assert e['EMP_ZONA_HORARIA'] == 'America/Los_Angeles' and e['EMP_UNIDADES'] == 'km'
    # Una zona de otro pais no se acepta: se queda la principal del pais.
    r, _ = _alta(client, 'DE', '', '10115', '', zona='America/Mexico_City')
    assert _empresa(r.get_json()['emp_id'])['EMP_ZONA_HORARIA'] == 'Europe/Berlin'


def test_alta_rechaza_datos_de_otro_formato(client):
    r, _ = _alta(client, 'DE', 'X1', '10115')
    assert r.status_code == 400 and r.get_json()['error'] == 'Numero fiscal invalido para tu pais'
    r, _ = _alta(client, 'DE', '', '1234')
    assert r.status_code == 400 and r.get_json()['error'] == 'Codigo postal invalido para tu pais'
    r, _ = _alta(client, 'ZZ')
    assert r.status_code == 400 and r.get_json()['error'] == 'Pais no disponible'


def test_mismo_numero_fiscal_en_el_mismo_pais_se_rechaza(client):
    vat = 'DE%09d' % (uuid.uuid4().int % 10 ** 9)
    r, _ = _alta(client, 'DE', vat, '10115')
    assert r.status_code == 200
    r, _ = _alta(client, 'DE', vat, '10115')
    assert r.status_code == 400 and r.get_json()['error'] == 'Ya existe una empresa con ese numero fiscal'


def test_alta_en_mexico_sigue_igual(client):
    r, _ = _alta(client, None, '', '06600')
    assert r.status_code == 400 and r.get_json()['error'] == 'RFC requerido'
    rfc = 'MUN%s0A1' % uuid.uuid4().hex[:6].upper()
    r, _ = _alta(client, None, rfc, '06600', '5512345678')
    assert r.status_code == 200, r.get_json()
    e = _empresa(r.get_json()['emp_id'])
    assert e['EMP_PAIS'] == 'MX' and e['EMP_MONEDA'] == 'MXN'
    assert e['EMP_ZONA_HORARIA'] is None   # Mexico sin zona elegida: la global de siempre
    u = query("SELECT USU_TELEFONO FROM USUARIOS WHERE USU_EMP_ID=?", [e['EMP_ID']])[0]
    assert u['USU_TELEFONO'] == '5512345678'   # se guarda tal cual, como antes
    r, _ = _alta(client, None, rfc, '06600')
    assert r.status_code == 400 and r.get_json()['error'] == 'Ya existe una empresa con ese RFC'


# ---------------------------------------------------------------- precios
def test_precio_publico_en_la_moneda_de_cobro(client):
    mx = client.get('/api/billing/precios?pais=MX').get_json()
    assert mx['moneda'] == 'MXN' and mx['impuestos_incluidos'] is True
    assert {p['id']: p['precio'] for p in mx['planes']}['STARTER'] == 999
    assert [m.get('metodo') for m in mx['metodos']] == ['card', 'oxxo', None, None]
    de = client.get('/api/billing/precios?pais=DE').get_json()
    assert de['moneda'] == 'EUR' and {p['id']: p['precio'] for p in de['planes']} == {
        'STARTER': 49, 'PRO': 125, 'ENTERPRISE': 299}
    assert {m['metodo'] for m in de['metodos']} == {'card', 'sepa_debit'}
    jp = client.get('/api/billing/precios?pais=JP').get_json()
    assert jp['moneda'] == 'JPY' and any(m['metodo'] == 'konbini' and not m['recurrente'] for m in jp['metodos'])
    gt = client.get('/api/billing/precios?pais=GT').get_json()
    assert gt['moneda'] == 'USD'


def test_superadmin_confirma_y_cambia_precios(client):
    h = superadmin_headers()
    r = client.get('/api/saas/precios-moneda', headers=h)
    assert r.status_code == 200
    eur = next(f for f in r.get_json()['data'] if f['moneda'] == 'EUR')
    assert eur['planes']['PRO']['confirmado'] in (False, True)
    r = client.put('/api/saas/precios-moneda', headers=h,
                   json={'precios': [{'moneda': 'CHF', 'plan': 'PRO', 'precio': 119}]})
    assert r.status_code == 200, r.get_json()
    chf = next(f for f in r.get_json()['data'] if f['moneda'] == 'CHF')
    assert chf['planes']['PRO'] == {'precio': 119.0, 'confirmado': True, 'inicial': 115}
    assert {p['id']: p['precio'] for p in client.get('/api/billing/precios?pais=CH').get_json()['planes']}['PRO'] == 119
    r = client.put('/api/saas/precios-moneda', headers=h, json={'moneda': 'MXN', 'plan': 'PRO', 'precio': 1})
    assert r.status_code == 400
    t = _tenant('DE')
    assert client.get('/api/saas/precios-moneda', headers=_h(t)).status_code == 403


def test_planes_y_estado_del_panel_en_la_moneda_de_la_empresa(client):
    t = _tenant('GB')
    planes = client.get('/api/billing/planes', headers=_h(t)).get_json()['data']
    starter = next(p for p in planes if p['id'] == 'STARTER')
    assert starter['moneda'] == 'GBP' and starter['precio'] == 42 and starter['price_mxn'] == 999
    assert {m['metodo'] for m in starter['metodos'] if m['provider'] == 'stripe'} == {'card', 'bacs_debit'}
    est = client.get('/api/billing/estado', headers=_h(t)).get_json()['data']
    assert est['moneda'] == 'GBP' and est['precio_mensual'] == 42


# ---------------------------------------------------------------- cobro con Stripe
def test_cobro_del_plan_en_euros_con_sepa(client, stripe_cfg, monkeypatch):  # noqa: F811
    fake = FakeStripe(monkeypatch)
    monkeypatch.delenv('STRIPE_TAX_ENABLED', raising=False)
    t = _tenant('NL')
    r = client.post('/api/billing/checkout', headers=_h(t), json={'plan': 'PRO', 'provider': 'stripe'})
    assert r.status_code == 200, r.get_json()
    kw = fake.sesiones[-1]
    assert kw['mode'] == 'subscription'
    assert kw['payment_method_types'] == ['card', 'ideal', 'sepa_debit']
    assert kw['line_items'][0]['price'] == 'price_lastmile_pro_mensual_eur'
    assert fake.precios[-1]['currency'] == 'eur' and fake.precios[-1]['unit_amount'] == 12500
    assert 'automatic_tax' not in kw and 'tax_behavior' not in fake.precios[-1]
    # Solo SEPA
    r = client.post('/api/billing/checkout', headers=_h(t),
                    json={'plan': 'PRO', 'provider': 'stripe', 'metodo': 'sepa_debit'})
    assert r.status_code == 200 and fake.sesiones[-1]['payment_method_types'] == ['sepa_debit']
    # OXXO es de Mexico
    r = client.post('/api/billing/checkout', headers=_h(t),
                    json={'plan': 'PRO', 'provider': 'stripe', 'metodo': 'oxxo'})
    assert r.status_code == 400 and r.get_json()['error'] == 'Metodo de pago no disponible en tu pais'
    # Sin X-Lang, a la empresa de Paises Bajos se le contesta en neerlandes.
    r = client.post('/api/billing/checkout', headers=headers(token(t)),
                    json={'plan': 'PRO', 'provider': 'stripe', 'metodo': 'oxxo'})
    assert r.get_json()['error'] == 'Betaalmethode niet beschikbaar in jouw land'


def test_stripe_tax_opcional_fuera_de_mexico(client, stripe_cfg, monkeypatch):  # noqa: F811
    fake = FakeStripe(monkeypatch)
    monkeypatch.setenv('STRIPE_TAX_ENABLED', '1')
    import saas_billing
    saas_billing._precio_cache.clear()
    t = _tenant('FR')
    r = client.post('/api/billing/checkout', headers=_h(t), json={'plan': 'STARTER', 'provider': 'stripe'})
    assert r.status_code == 200, r.get_json()
    kw = fake.sesiones[-1]
    assert kw['automatic_tax'] == {'enabled': True}
    assert kw['tax_id_collection'] == {'enabled': True} and kw['billing_address_collection'] == 'required'
    assert fake.precios[-1]['tax_behavior'] == 'exclusive'
    # Mexico no cambia aunque Stripe Tax este encendido.
    mx = crear_tenant('STARTER')
    client.post('/api/billing/checkout', headers=_h(mx), json={'plan': 'STARTER', 'provider': 'stripe'})
    kw = fake.sesiones[-1]
    assert 'automatic_tax' not in kw and kw['payment_method_types'] == ['card']
    assert kw['line_items'][0]['price'] == 'price_lastmile_starter_mensual_mxn'


def test_konbini_en_japon_es_pago_unico_en_yenes_y_el_webhook_extiende(client, stripe_cfg, monkeypatch):  # noqa: F811
    fake = FakeStripe(monkeypatch)
    monkeypatch.delenv('STRIPE_TAX_ENABLED', raising=False)
    t = _tenant('JP')
    r = client.post('/api/billing/checkout', headers=_h(t),
                    json={'plan': 'STARTER', 'provider': 'stripe', 'metodo': 'konbini'})
    assert r.status_code == 200, r.get_json()
    kw = fake.sesiones[-1]
    assert kw['mode'] == 'payment' and kw['payment_method_types'] == ['konbini']
    assert kw['line_items'][0]['price_data']['currency'] == 'jpy'
    assert kw['line_items'][0]['price_data']['unit_amount'] == 8300   # yen sin decimales
    assert kw['payment_method_options'] == {'konbini': {'expires_after_days': 3}}
    meta = kw['metadata']
    from tests.billing_fixtures import sus as _sus
    fin_antes = str(_sus(t['emp_id'])['SUS_FECHA_FIN'])[:10]
    obj = {'id': 'cs_jp_1', 'mode': 'payment', 'payment_status': 'paid', 'payment_intent': 'pi_jp_%s' % t['emp_id'],
           'amount_total': 8300, 'currency': 'jpy', 'metadata': meta, 'client_reference_id': str(t['emp_id'])}
    r = _post_stripe(client, _evento('checkout.session.completed', obj))
    assert r.status_code == 200 and r.get_json()['accion'] == 'mes_extendido', r.get_json()
    assert str(_sus(t['emp_id'])['SUS_FECHA_FIN'])[:10] > fin_antes
    cob = query("SELECT * FROM SAAS_COBROS WHERE EMP_ID=? ORDER BY COB_ID DESC LIMIT 1", [t['emp_id']])[0]
    assert cob['COB_METODO_PAGO'] == 'KONBINI' and cob['COB_MONEDA'] == 'JPY' and float(cob['COB_MONTO']) == 8300


def test_mexico_cobra_como_siempre(client, stripe_cfg, monkeypatch):  # noqa: F811
    fake = FakeStripe(monkeypatch)
    t = crear_tenant('STARTER')
    r = client.post('/api/billing/checkout', headers=_h(t),
                    json={'plan': 'STARTER', 'provider': 'stripe', 'metodo': 'sepa_debit'})
    assert r.status_code == 400 and r.get_json()['error'] == 'Metodo no soportado (card u oxxo)'
    r = client.post('/api/billing/checkout', headers=_h(t),
                    json={'plan': 'STARTER', 'provider': 'stripe', 'metodo': 'oxxo'})
    assert r.status_code == 200
    kw = fake.sesiones[-1]
    assert kw['payment_method_types'] == ['oxxo'] and kw['line_items'][0]['price_data']['currency'] == 'mxn'
    assert kw['line_items'][0]['price_data']['unit_amount'] == 99900
    assert kw['metadata']['tipo'] == 'mensualidad_oxxo' and 'metodo' not in kw['metadata']


# ---------------------------------------------------------------- Mercado Pago por pais
def test_mercado_pago_con_la_cuenta_de_argentina(client, mp_api, monkeypatch):  # noqa: F811
    respuestas, llamadas = mp_api
    import saas_billing
    vistos = []
    original = saas_billing._mp_request

    def con_pais(metodo, ruta, payload=None, pais='MX'):
        vistos.append(pais)
        return original(metodo, ruta, payload)
    monkeypatch.setattr(saas_billing, '_mp_request', con_pais)
    t = _tenant('AR')
    r = client.post('/api/billing/checkout', headers=_h(t), json={'plan': 'STARTER', 'provider': 'mercadopago'})
    assert r.status_code == 400   # sin la cuenta de Argentina no se finge
    monkeypatch.setenv('MP_ACCESS_TOKEN_AR', 'TEST-ar')
    r = client.post('/api/billing/checkout', headers=_h(t), json={'plan': 'STARTER', 'provider': 'mercadopago'})
    assert r.status_code == 200, r.get_json()
    metodo, ruta, payload = llamadas[-1]
    assert ruta == '/checkout/preferences' and vistos[-1] == 'AR'
    assert payload['items'][0]['currency_id'] == 'ARS' and payload['items'][0]['unit_price'] == 65000
    assert 'pais=AR' in payload['notification_url']
    # Un pago en ARS que cubre el plan extiende el mes; en MXN no.
    plan = saas_billing.get_plan('STARTER')
    assert saas_billing._monto_suficiente(65000, plan, 'ARS', t['emp_id'])
    assert not saas_billing._monto_suficiente(999, plan, 'MXN', t['emp_id'])
    # Mercado Pago no opera en Alemania
    de = _tenant('DE')
    r = client.post('/api/billing/checkout', headers=_h(de), json={'plan': 'STARTER', 'provider': 'mercadopago'})
    assert r.status_code == 400


def test_webhook_mp_de_otro_pais_usa_su_secreto(client, mp_api, monkeypatch):  # noqa: F811
    import hashlib
    import hmac
    import saas_billing
    cuentas = []

    def fake(metodo, ruta, payload=None, pais='MX'):
        cuentas.append(pais)
        return {'id': '123', 'status': 'pending', 'external_reference': ''}
    monkeypatch.setattr(saas_billing, '_mp_request', fake)
    monkeypatch.setenv('MP_WEBHOOK_SECRET_AR', 'secreto-ar')
    ts = '1700000000'
    manifest = 'id:123;request-id:rq1;ts:%s;' % ts
    firma = 'ts=%s,v1=%s' % (ts, hmac.new(b'secreto-ar', manifest.encode(), hashlib.sha256).hexdigest())
    r = client.post('/api/billing/webhook/mercadopago?pais=AR&data.id=123', json={'type': 'payment', 'data': {'id': '123'}},
                    headers={'x-signature': firma, 'x-request-id': 'rq1'})
    assert r.status_code == 200, r.get_json()
    assert cuentas[-1] == 'AR'   # el pago se re-consulta con la cuenta de Argentina
    # La misma firma no vale para la cuenta de Mexico.
    r = client.post('/api/billing/webhook/mercadopago?data.id=123', json={'type': 'payment', 'data': {'id': '123'}},
                    headers={'x-signature': firma, 'x-request-id': 'rq1'})
    assert r.status_code == 401


# ---------------------------------------------------------------- factura generica
def test_factura_generica_con_iva_y_numeracion_consecutiva(client):
    t = _tenant('DE')
    execute("UPDATE EMPRESAS SET EMP_RFC=? WHERE EMP_ID=?", ['DE123456789', t['emp_id']])
    body = {'receptor': {'nombre': 'Kunde GmbH', 'numero_fiscal': 'DE987654321', 'direccion': 'Hauptstr. 1\n10115 Berlin'},
            'conceptos': [{'descripcion': 'Zustellung', 'cantidad': 2, 'precio_unitario': 100}]}
    r = client.post('/api/facturas-genericas', headers=_h(t), json=body)
    assert r.status_code == 201, r.get_json()
    f = r.get_json()['data']
    assert f['folio'] == 'F-000001' and f['moneda'] == 'EUR' and f['valida_fiscal'] is True
    assert (f['subtotal'], f['tasa'], f['impuesto'], f['total']) == (200.0, 19.0, 38.0, 238.0)
    assert f['emisor']['numero_fiscal'] == 'DE123456789' and f['emisor']['etiqueta_fiscal'] == 'USt-IdNr.'
    f2 = client.post('/api/facturas-genericas', headers=_h(t), json=dict(body, precios_con_impuesto=True)).get_json()['data']
    assert f2['folio'] == 'F-000002' and f2['total'] == 200.0 and f2['subtotal'] == 168.07 and f2['impuesto'] == 31.93
    # Anular conserva el numero; la siguiente sigue la serie.
    r = client.post('/api/facturas-genericas/%d/anular' % f2['id'], headers=_h(t), json={'motivo': 'Error de captura'})
    assert r.status_code == 200 and r.get_json()['data']['estatus'] == 'ANULADA'
    assert client.post('/api/facturas-genericas/%d/anular' % f2['id'], headers=_h(t),
                       json={'motivo': 'otra vez'}).status_code == 409
    f3 = client.post('/api/facturas-genericas', headers=_h(t), json=body).get_json()['data']
    assert f3['folio'] == 'F-000003'
    lista = client.get('/api/facturas-genericas', headers=_h(t)).get_json()
    assert [x['folio'] for x in lista['data']] == ['F-000003', 'F-000002', 'F-000001'] and lista['tasa'] == 19.0
    # Numero fiscal del cliente con formato de otro pais: se rechaza.
    malo = dict(body, receptor={'nombre': 'X', 'numero_fiscal': 'ZZZ'})
    assert client.post('/api/facturas-genericas', headers=_h(t), json=malo).status_code == 400
    # Otra empresa no ve estas facturas.
    otra = _tenant('DE')
    assert client.get('/api/facturas-genericas/%d' % f['id'], headers=_h(otra)).status_code == 404


def test_factura_generica_imprime_en_el_idioma_y_pdf(client):
    t = _tenant('DE')
    f = client.post('/api/facturas-genericas', headers=_h(t), json={
        'receptor': {'nombre': 'Kunde'}, 'conceptos': [{'descripcion': 'X', 'cantidad': 1, 'precio_unitario': 10}]
    }).get_json()['data']
    html = client.get('/api/facturas-genericas/%d/html?lang=de' % f['id'], headers=_h(t)).get_data(as_text=True)
    assert 'Rechnung' in html and 'Zwischensumme' in html and 'MwSt. 19 %' in html
    ar = client.get('/api/facturas-genericas/%d/html?lang=ar' % f['id'], headers=_h(t)).get_data(as_text=True)
    assert 'dir="rtl"' in ar and 'فاتورة' in ar
    for lang in ('de', 'ja', 'zh', 'ko', 'en'):
        r = client.get('/api/facturas-genericas/%d/pdf?lang=%s' % (f['id'], lang), headers=_h(t))
        assert r.status_code == 200 and r.mimetype == 'application/pdf' and r.data[:4] == b'%PDF', lang
    r = client.get('/api/facturas-genericas/%d/pdf?lang=hi' % f['id'], headers=_h(t))
    assert r.mimetype == 'text/html' and 'चालान' in r.get_data(as_text=True)


def test_factura_electronica_obligatoria_se_dice_claro(client):
    t = _tenant('IT')
    r = client.post('/api/facturas-genericas', headers=_h(t), json={
        'receptor': {'nombre': 'Cliente SRL'}, 'conceptos': [{'descripcion': 'Consegna', 'cantidad': 1, 'precio_unitario': 50}]})
    assert r.status_code == 201
    j = r.get_json()
    assert j['data']['valida_fiscal'] is False and 'SdI' in j['data']['sistema_local']
    assert j['data']['total'] == 61.0 and j['message']
    html = client.get('/api/facturas-genericas/%d/html?lang=it' % j['data']['id'], headers=_h(t)).get_data(as_text=True)
    assert 'Ricevuta interna' in html and 'SdI' in html
    from fiscal_providers import FiscalProviderRegistry
    for cc in ('IT', 'IN', 'SA', 'KR', 'ES', 'FR', 'BE', 'PT'):
        res = FiscalProviderRegistry.get_provider(cc, {}).emit_invoice({})
        assert res['no_disponible'] is True and res['sistema_local'] and 'sistema local' in res['error']


def test_factura_en_yenes_sin_decimales(client):
    t = _tenant('JP')
    f = client.post('/api/facturas-genericas', headers=_h(t), json={
        'receptor': {'nombre': '株式会社テスト'}, 'conceptos': [{'descripcion': '配送', 'cantidad': 3, 'precio_unitario': 333}]
    }).get_json()['data']
    assert f['moneda'] == 'JPY' and f['subtotal'] == 999 and f['impuesto'] == 100 and f['total'] == 1099


def test_en_mexico_la_factura_sigue_siendo_cfdi(client):
    t = crear_tenant('STARTER')
    r = client.post('/api/facturas-genericas', headers=_h(t), json={
        'receptor': {'nombre': 'X'}, 'conceptos': [{'descripcion': 'X', 'cantidad': 1, 'precio_unitario': 1}]})
    assert r.status_code == 409 and r.get_json()['code'] == 'USA_CFDI'
    assert client.get('/api/cfdi/facturas', headers=_h(t)).status_code == 200


def test_cfdi_oxxo_y_spei_solo_en_mexico(client):
    t = _tenant('ES')
    for metodo, ruta in (('GET', '/api/cfdi/facturas'), ('GET', '/api/cfdi/carta-porte/catalogos'),
                         ('POST', '/api/pagos/oxxo'), ('POST', '/api/pagos/spei')):
        r = client.open(ruta, method=metodo, headers=_h(t), json={})
        assert r.status_code == 409 and r.get_json()['code'] == 'SOLO_MEXICO', ruta
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_COSTO_TOTAL, PED_ESTADO, PED_MONEDA) "
            "VALUES (?, ?, 120, 'PENDIENTE', 'EUR')", [t['emp_id'], 'MUN-%s' % uuid.uuid4().hex[:6]])
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? ORDER BY PED_ID DESC LIMIT 1", [t['emp_id']])[0]['PED_ID']
    d = client.get('/api/pedidos/%d/metodos-pago' % ped, headers=_h(t)).get_json()['data']
    assert d['moneda'] == 'EUR' and not {m['metodo'] for m in d['metodos']} & {'OXXO', 'SPEI', 'MERCADOPAGO'}
    assert client.post('/api/pedidos/%d/pago/oxxo' % ped, headers=_h(t), json={}).status_code == 409


def test_pedido_nuevo_en_la_moneda_de_la_empresa_y_geocodificacion_sin_mexico(client, monkeypatch):
    import requests
    vistos = []

    class Resp:
        def json(self):
            return [{'lat': '40.4', 'lon': '-3.7'}]

    def fake_get(url, params=None, **kw):
        vistos.append(dict(params or {}))
        return Resp()
    monkeypatch.setattr(requests, 'get', fake_get)
    t = _tenant('ES')
    r = client.post('/api/pedidos', headers=_h(t), json={'clienteNombre': 'Cliente', 'destinoDir': 'Gran Via 1',
                                                         'destinoCiudad': 'Madrid', 'costoTotal': 15})
    assert r.status_code in (200, 201), r.get_json()
    p = query("SELECT PED_MONEDA FROM PEDIDOS WHERE EMP_ID=? ORDER BY PED_ID DESC LIMIT 1", [t['emp_id']])[0]
    assert p['PED_MONEDA'] == 'EUR'
    assert vistos[-1]['countrycodes'] == 'es' and 'Mexico' not in vistos[-1]['q']
    mx = crear_tenant('STARTER')
    client.post('/api/pedidos', headers=_h(mx), json={'clienteNombre': 'Cliente', 'destinoDir': 'Reforma 1',
                                                      'destinoCiudad': 'CDMX', 'costoTotal': 15})
    assert vistos[-1] == {'q': 'Reforma 1, CDMX, Mexico', 'format': 'json', 'limit': 1}   # igual que antes
    p = query("SELECT PED_MONEDA FROM PEDIDOS WHERE EMP_ID=? ORDER BY PED_ID DESC LIMIT 1", [mx['emp_id']])[0]
    assert p['PED_MONEDA'] == 'MXN'


# ---------------------------------------------------------------- fecha de negocio
def test_fecha_de_negocio_con_la_zona_de_cada_empresa(monkeypatch):
    import fechas
    monkeypatch.delenv('TZ_NEGOCIO', raising=False)
    monkeypatch.setattr(fechas, '_ahora_utc', lambda: datetime(2026, 12, 27, 23, 30, tzinfo=timezone.utc))
    mx = crear_tenant('STARTER')
    jp = _tenant('JP')
    us = _tenant('US')
    es = _tenant('ES')
    assert fechas.hoy().isoformat() == '2026-12-27'                 # global: Mexico (17:30)
    assert fechas.hoy(mx['emp_id']).isoformat() == '2026-12-27'
    assert fechas.hoy(jp['emp_id']).isoformat() == '2026-12-28'     # Tokio ya es manana (08:30)
    assert fechas.hoy(es['emp_id']).isoformat() == '2026-12-28'     # Madrid 00:30
    assert fechas.hoy(us['emp_id']).isoformat() == '2026-12-27'     # Nueva York 18:30
    assert fechas.inicio_de_mes(jp['emp_id']).isoformat() == '2026-12-01'
    # Mexico sin zona guardada respeta TZ_NEGOCIO, como siempre.
    monkeypatch.setenv('TZ_NEGOCIO', 'Asia/Tokyo')
    assert fechas.hoy(mx['emp_id']).isoformat() == '2026-12-28'
    # La empresa cambia su zona (dentro de su pais).
    monkeypatch.delenv('TZ_NEGOCIO', raising=False)
    import paises
    execute("UPDATE EMPRESAS SET EMP_ZONA_HORARIA='Pacific/Honolulu' WHERE EMP_ID=?", [us['emp_id']])
    paises.invalidar(us['emp_id'])
    assert fechas.zona(us['emp_id']) == 'Pacific/Honolulu' and fechas.hoy(us['emp_id']).isoformat() == '2026-12-27'


def test_el_vencimiento_usa_el_dia_de_la_empresa(monkeypatch):
    import fechas
    import billing_service
    monkeypatch.delenv('TZ_NEGOCIO', raising=False)
    monkeypatch.setattr(fechas, '_ahora_utc', lambda: datetime(2026, 12, 27, 23, 30, tzinfo=timezone.utc))
    jp = _tenant('JP', dias=0)       # su plan termina el "hoy" del servidor (27)
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_FECHA_FIN='2026-12-27', SUS_FECHA_PROXIMO_COBRO='2026-12-27' "
            "WHERE EMP_ID=?", [jp['emp_id']])
    mx = crear_tenant('STARTER', dias=0)
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_FECHA_FIN='2026-12-27', SUS_FECHA_PROXIMO_COBRO='2026-12-27' "
            "WHERE EMP_ID=?", [mx['emp_id']])
    billing_service.invalidar_cache_licencia(jp['emp_id'])
    billing_service.invalidar_cache_licencia(mx['emp_id'])
    assert billing_service.evaluar_licencia(jp['emp_id'])['dias_restantes'] == -1   # en Tokio ya es 28
    assert billing_service.evaluar_licencia(mx['emp_id'])['dias_restantes'] == 0
    due = {r['EMP_ID'] for r in billing_service.get_due_subscriptions()}
    assert jp['emp_id'] in due and mx['emp_id'] in due
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_FECHA_PROXIMO_COBRO='2026-12-28' WHERE EMP_ID IN (?, ?)",
            [jp['emp_id'], mx['emp_id']])
    due = {r['EMP_ID'] for r in billing_service.get_due_subscriptions()}
    assert jp['emp_id'] in due and mx['emp_id'] not in due        # el 28 solo ya llego en Tokio


# ---------------------------------------------------------------- empresa y legal
def test_empresa_ve_y_ajusta_su_region(client):
    t = _tenant('US')
    d = client.get('/api/empresa/pais', headers=_h(t)).get_json()['data']
    assert d['pais'] == 'US' and d['moneda'] == 'USD' and d['unidades'] == 'mi' and d['mexico'] is False
    assert d['legal']['paginas']['privacidad'] == '/privacidad-eeuu.html'
    cambios = {'zona_horaria': 'America/Chicago', 'unidades': 'km', 'tasa_impuesto': 8.25}
    r = client.put('/api/empresa/pais', headers=_h(t), json=cambios)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['data']['zona_horaria'] == 'America/Chicago' and r.get_json()['data']['tasa_impuesto'] == 8.25
    assert client.put('/api/empresa/pais', headers=_h(t), json={'zona_horaria': 'Europe/Paris'}).status_code == 400
    r = client.put('/api/empresa/pais', headers=_h(t), json={'pais': 'MX'})
    assert r.status_code == 403
    # El impuesto ajustado entra en la factura.
    f = client.post('/api/facturas-genericas', headers=_h(t), json={
        'receptor': {'nombre': 'ACME'}, 'conceptos': [{'descripcion': 'Delivery', 'cantidad': 1, 'precio_unitario': 100}]
    }).get_json()['data']
    assert f['tasa'] == 8.25 and f['total'] == 108.25


def test_avisos_legales_por_region(client):
    de = client.get('/api/legal/region?pais=DE').get_json()
    assert de['region'] == 'eu' and de['consentimiento_cookies'] and de['pendiente_revision_legal']
    assert 'GDPR (RGPD)' in de['leyes'] and de['paginas']['privacidad'].startswith('/legal-region.html?r=eu')
    mx = client.get('/api/legal/region?pais=MX').get_json()
    assert mx['region'] == 'mx' and not mx['pendiente_revision_legal'] and not mx['consentimiento_cookies']
    assert client.get('/api/legal/region?region=uk').get_json()['leyes'][0] == 'UK GDPR'
    assert client.get('/legal-region.html').status_code == 200


def test_mexico_sigue_exactamente_igual(client):
    t = crear_tenant('STARTER')
    import paises
    cfg = paises.config_empresa(t['emp_id'])
    assert cfg['pais'] == 'MX' and cfg['moneda'] == 'MXN' and cfg['unidades'] == 'km' and cfg['mexico']
    planes = client.get('/api/billing/planes', headers=_h(t)).get_json()['data']
    for p in planes:
        assert p['moneda'] == 'MXN' and p['precio'] == p['price_mxn']
    assert [m.get('metodo') for m in planes[0]['metodos']] == ['card', 'oxxo', None, None]
    from saas_billing import lookup_key_plan
    assert lookup_key_plan('PRO') == 'lastmile_pro_mensual_mxn'


# ---------------------------------------------------------------- CFDI de la plataforma a clientes extranjeros
def test_cfdi_de_la_mensualidad_a_un_cliente_extranjero(monkeypatch):
    import cfdi_service
    pagos = []

    class Cliente:
        mode = 'test'

        def create_invoice(self, payload):
            pagos.append(payload)
            return {'id': 'inv_x', 'uuid': 'UUID-X', 'total': payload['items'][0]['product']['price']}

        def download_xml(self, inv_id):
            return '<xml/>'
    monkeypatch.setattr(cfdi_service, 'platform_client', lambda: Cliente())
    t = _tenant('DE')
    execute("UPDATE EMPRESAS SET EMP_RFC='DE123456789' WHERE EMP_ID=?", [t['emp_id']])
    from saas_billing import registrar_cobro
    registrar_cobro(t['emp_id'], 49, 'STRIPE', 'pi_cfdi_%s' % t['emp_id'], 'PAGADO', 'Plan', 'EUR')
    cob = query("SELECT COB_ID FROM SAAS_COBROS WHERE EMP_ID=? ORDER BY COB_ID DESC LIMIT 1", [t['emp_id']])[0]['COB_ID']
    out = cfdi_service.emitir_cfdi_mensualidad(cob)
    assert out['success'] is False and 'tipo de cambio' in out['error']
    out = cfdi_service.emitir_cfdi_mensualidad(cob, tipo_cambio=20.5)
    assert out['success'] is True and out['extranjero'] is True
    p = pagos[-1]
    assert p['customer']['address'] == {'country': 'DEU'} and p['customer']['tax_id'] == 'DE123456789'
    assert p['use'] == 'S01' and p['customer']['tax_system'] == '616'
    assert p['currency'] == 'EUR' and p['exchange'] == 20.5
    assert p['items'][0]['product']['taxes'] == [{'type': 'IVA', 'rate': 0.0}]


def test_unidades_y_moneda_del_cobro_contra_entrega(client):
    t = _tenant('GB')
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_COSTO_TOTAL, PED_ESTADO, PED_MONEDA) VALUES (?, ?, 20, 'EN_RUTA', 'GBP')",
            [t['emp_id'], 'COD-%s' % uuid.uuid4().hex[:6]])
    import paises
    assert paises.config_empresa(t['emp_id'])['unidades'] == 'mi'
    assert paises.moneda_empresa(t['emp_id']) == 'GBP'
    assert json.dumps(paises.resumen_publico('GB'))   # serializable para el alta


def test_login_manda_pais_moneda_y_unidades(client):
    t = _tenant('GB')
    execute("UPDATE EMPRESAS SET EMP_EMAIL_VERIFIED='S' WHERE EMP_ID=?", [t['emp_id']])
    r = client.post('/api/auth/login', json={'user': t['usuario'], 'pass': 'Clave-123'})
    d = r.get_json()
    assert d['success'], d
    assert (d['data']['pais'], d['data']['moneda'], d['data']['unidades']) == ('GB', 'GBP', 'mi')
    mx = crear_tenant('STARTER')
    d = client.post('/api/auth/login', json={'user': mx['usuario'], 'pass': 'Clave-123'}).get_json()
    assert (d['data']['pais'], d['data']['moneda'], d['data']['unidades']) == ('MX', 'MXN', 'km')
