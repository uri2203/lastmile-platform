"""Cobro SaaS: suscripciones, webhooks (Stripe/Mercado Pago), cancelacion,
reactivacion de cuentas vencidas y barrido de morosas.

Stripe y Mercado Pago van mockeados (sin red). La firma de Stripe es REAL
(stripe.WebhookSignature + construct_event con un secreto de prueba) y la de
Mercado Pago se calcula en la prueba con el formato oficial.
"""
import hashlib
import hmac
import json
import time
from datetime import date, timedelta

import pytest

from db import query
from tests.billing_fixtures import (crear_tenant, token, headers, superadmin_headers, sus, n_suscripciones,
                                    cobros, empresa, fijar)

STRIPE_WHSEC = 'whsec_prueba_w4'
MP_SECRET = 'mp-secreto-prueba-w4'


def _hoy():
    """El dia del negocio (Mexico), el mismo que usa saas_billing.hoy(): con
    date.today() (UTC del servidor) la prueba fallaba de 18:00 a 24:00 hora de Mexico."""
    from fechas import hoy
    return hoy()


def _sumar_mes(d):
    from saas_billing import sumar_meses
    return sumar_meses(d, 1)


# ========================================
# Helpers de pasarelas
# ========================================
@pytest.fixture
def stripe_cfg(monkeypatch):
    import payment_service
    monkeypatch.setattr(payment_service.stripe_service, 'webhook_secret', STRIPE_WHSEC)
    monkeypatch.setattr(payment_service.stripe_service, 'secret_key', 'sk_test_w4')
    monkeypatch.setattr(payment_service.stripe_service, 'enabled', True)
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_test_w4')
    for plan in ('STARTER', 'PRO', 'ENTERPRISE'):
        monkeypatch.delenv(f'STRIPE_PRICE_{plan}', raising=False)
    import saas_billing
    saas_billing._precio_cache.clear()
    yield


def _firmar_stripe(payload, secret=STRIPE_WHSEC):
    import stripe
    ts = int(time.time())
    sig = stripe.WebhookSignature._compute_signature(f'{ts}.{payload}', secret)
    return f't={ts},v1={sig}'


def _post_stripe(client, evento, secret=STRIPE_WHSEC):
    payload = json.dumps(evento)
    return client.post('/api/billing/webhook/stripe', data=payload,
                       headers={'Stripe-Signature': _firmar_stripe(payload, secret),
                                'Content-Type': 'application/json'})


def _evento(tipo, obj, evt_id=None):
    return {'id': evt_id or f'evt_{time.time_ns()}', 'object': 'event', 'type': tipo, 'data': {'object': obj}}


def _firma_mp(data_id, request_id, secret=MP_SECRET, ts=None):
    ts = ts or str(int(time.time() * 1000))
    manifest = f'id:{str(data_id).lower()};request-id:{request_id};ts:{ts};'
    v1 = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return f'ts={ts},v1={v1}'


def _post_mp(client, tipo, data_id, url='/api/billing/webhook/mercadopago', firma=True, secret=MP_SECRET):
    rid = f'req-{time.time_ns()}'
    h = {'x-request-id': rid, 'Content-Type': 'application/json'}
    if firma:
        h['x-signature'] = _firma_mp(data_id, rid, secret)
    return client.post(f'{url}?data.id={data_id}&type={tipo}', headers=h,
                       data=json.dumps({'type': tipo, 'action': f'{tipo}.created', 'data': {'id': str(data_id)}}))


@pytest.fixture
def mp_api(monkeypatch):
    """Mock de la API de MP: dict ruta -> respuesta; registra llamadas."""
    import saas_billing
    monkeypatch.setenv('MP_WEBHOOK_SECRET', MP_SECRET)
    monkeypatch.setenv('MP_ACCESS_TOKEN', 'TEST-w4')
    respuestas, llamadas = {}, []

    def fake(metodo, ruta, payload=None):
        llamadas.append((metodo, ruta, payload))
        if ruta in respuestas:
            return respuestas[ruta]
        return {'id': 'pref-123', 'init_point': 'https://mp.test/checkout'}
    monkeypatch.setattr(saas_billing, '_mp_request', fake)
    return respuestas, llamadas


# ========================================
# 1-2. Activacion y pagos manuales: solo superadmin
# ========================================
def test_admin_no_se_sube_de_plan_gratis(client):
    t = crear_tenant('STARTER')
    antes = sus(t['emp_id'])
    r = client.post('/api/billing/suscripcion', headers=headers(token(t)),
                    json={'plan': 'ENTERPRISE', 'provider': 'manual'})
    assert r.status_code == 403
    assert r.get_json()['code'] == 'USA_CHECKOUT'
    despues = sus(t['emp_id'])
    assert despues['PLAN_ID'] == antes['PLAN_ID'] and despues['SUS_FECHA_FIN'] == antes['SUS_FECHA_FIN']
    assert empresa(t['emp_id'])['EMP_PLAN'] == 'STARTER'


def test_superadmin_activa_manual_con_auditoria(client):
    t = crear_tenant('STARTER')
    sa = superadmin_headers(t['emp_id'])
    r = client.post('/api/billing/suscripcion', headers=sa, json={'emp_id': t['emp_id'], 'plan': 'PRO'})
    assert r.status_code == 400  # sin motivo no hay activacion
    r = client.post('/api/billing/suscripcion', headers=sa,
                    json={'emp_id': t['emp_id'], 'plan': 'PRO', 'meses': 2, 'motivo': 'convenio anual'})
    assert r.status_code == 200, r.get_json()
    s = sus(t['emp_id'])
    assert s['SUS_ESTADO'] == 'ACTIVA' and s['SUS_METODO_PAGO'] == 'MANUAL'
    assert n_suscripciones(t['emp_id']) == 1  # reutiliza la existente
    assert empresa(t['emp_id'])['EMP_PLAN'] == 'PRO'
    audit = query("SELECT AUD_DETALLE FROM AUDIT_LOG WHERE AUD_ACCION='subscription_manual_activation' "
                  "AND AUD_DETALLE LIKE ?", [f"emp_id={t['emp_id']} %"])
    assert audit and 'convenio anual' in audit[0]['AUD_DETALLE']


def test_admin_no_registra_sus_propios_pagos(client):
    t = crear_tenant('STARTER')
    r = client.post('/api/billing/pago', headers=headers(token(t)),
                    json={'monto': 5999, 'metodo': 'TRANSFERENCIA', 'referencia': 'fake'})
    assert r.status_code == 403
    assert cobros(t['emp_id']) == []


def test_superadmin_registra_pago_y_extiende(client):
    t = crear_tenant('STARTER', dias=5)
    fin0 = date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN'])
    sa = superadmin_headers(t['emp_id'])
    r = client.post('/api/billing/pago', headers=sa,
                    json={'emp_id': t['emp_id'], 'monto': 999, 'metodo': 'TRANSFERENCIA',
                          'referencia': 'SPEI-001', 'extender': True})
    assert r.status_code == 200, r.get_json()
    assert date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN']) == _sumar_mes(fin0)
    c = cobros(t['emp_id'])
    assert len(c) == 1 and c[0]['COB_ESTATUS'] == 'PAGADO' and c[0]['COB_REFERENCIA_PAGO'] == 'SPEI-001'
    audit = query("SELECT 1 FROM AUDIT_LOG WHERE AUD_ACCION='billing_manual_payment' AND AUD_DETALLE LIKE ?",
                  [f"emp_id={t['emp_id']} %"])
    assert audit


# ========================================
# 3. Webhooks de Mercado Pago: firma + idempotencia + extension
# ========================================
def test_mp_webhook_rechaza_sin_firma_o_firma_mala(client, mp_api):
    t = crear_tenant('STARTER')
    respuestas, _ = mp_api
    respuestas['/v1/payments/555'] = {'id': 555, 'status': 'approved', 'transaction_amount': 999,
                                      'currency_id': 'MXN', 'external_reference': f"emp_{t['emp_id']}_STARTER"}
    fin0 = sus(t['emp_id'])['SUS_FECHA_FIN']
    assert _post_mp(client, 'payment', 555, firma=False).status_code == 401
    assert _post_mp(client, 'payment', 555, secret='otro-secreto').status_code == 401
    assert sus(t['emp_id'])['SUS_FECHA_FIN'] == fin0


def test_mp_webhook_sin_secreto_configurado_se_rechaza(client, mp_api, monkeypatch):
    monkeypatch.delenv('MP_WEBHOOK_SECRET')
    assert _post_mp(client, 'payment', 1).status_code == 503


def test_mp_pago_reenviado_extiende_una_sola_vez(client, mp_api):
    t = crear_tenant('PRO', dias=10)
    respuestas, _ = mp_api
    pid = 700000 + t['emp_id']
    respuestas[f'/v1/payments/{pid}'] = {'id': pid, 'status': 'approved', 'transaction_amount': 2499,
                                         'currency_id': 'MXN', 'external_reference': f"emp_{t['emp_id']}_PRO"}
    fin0 = date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN'])
    for _ in range(3):
        r = _post_mp(client, 'payment', pid)
        assert r.status_code == 200, r.get_json()
    # La URL heredada llega a la misma logica (y tambien es idempotente).
    assert _post_mp(client, 'payment', pid, url='/api/pagos/mercado-pago/webhook').status_code == 200
    assert date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN']) == _sumar_mes(fin0)
    assert n_suscripciones(t['emp_id']) == 1
    assert len([c for c in cobros(t['emp_id']) if c['COB_ESTATUS'] == 'PAGADO']) == 1


def test_mp_monto_que_no_cubre_el_plan_no_extiende(client, mp_api):
    t = crear_tenant('ENTERPRISE', dias=3)
    respuestas, _ = mp_api
    pid = 800000 + t['emp_id']
    respuestas[f'/v1/payments/{pid}'] = {'id': pid, 'status': 'approved', 'transaction_amount': 1,
                                         'currency_id': 'MXN',
                                         'external_reference': f"emp_{t['emp_id']}_ENTERPRISE"}
    fin0 = sus(t['emp_id'])['SUS_FECHA_FIN']
    r = _post_mp(client, 'payment', pid)
    assert r.get_json()['accion'] == 'monto_insuficiente'
    assert sus(t['emp_id'])['SUS_FECHA_FIN'] == fin0


def test_mp_preapproval_cobro_recurrente_y_rechazo(client, mp_api):
    t = crear_tenant('STARTER', dias=1, metodo='MERCADOPAGO', mp_sub='pre-w4-1')
    fijar(t['emp_id'], SUS_MP_SUBSCRIPTION_ID=f"pre-w4-{t['emp_id']}")
    respuestas, _ = mp_api
    ap_ok, ap_ko = 9100 + t['emp_id'], 9200 + t['emp_id']
    respuestas[f'/authorized_payments/{ap_ok}'] = {
        'id': ap_ok, 'preapproval_id': f"pre-w4-{t['emp_id']}", 'transaction_amount': 999, 'currency_id': 'MXN',
        'payment': {'id': 66000 + t['emp_id'], 'status': 'approved'}}
    fin0 = date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN'])
    assert _post_mp(client, 'subscription_authorized_payment', ap_ok).status_code == 200
    assert _post_mp(client, 'subscription_authorized_payment', ap_ok).status_code == 200
    assert date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN']) == _sumar_mes(fin0)
    respuestas[f'/authorized_payments/{ap_ko}'] = {
        'id': ap_ko, 'preapproval_id': f"pre-w4-{t['emp_id']}", 'transaction_amount': 999,
        'payment': {'id': 67000 + t['emp_id'], 'status': 'rejected'}}
    r = _post_mp(client, 'subscription_authorized_payment', ap_ko)
    assert r.get_json()['accion'] == 'en_mora'
    assert sus(t['emp_id'])['SUS_ESTADO'] == 'EN_MORA'


def test_firma_mp_formato_oficial():
    from saas_billing import verificar_firma_mp
    # Ejemplo con data.id alfanumerico: se compara en minusculas.
    firma = _firma_mp('abc123', 'rid-1')
    assert verificar_firma_mp(firma, 'rid-1', 'ABC123', MP_SECRET)
    assert not verificar_firma_mp(firma, 'rid-2', 'ABC123', MP_SECRET)
    assert not verificar_firma_mp('ts=1', 'rid-1', 'abc123', MP_SECRET)


# ========================================
# 4-5. Stripe: checkout, webhooks firmados, idempotencia, renovacion
# ========================================
class FakeStripe:
    """Captura llamadas al SDK de Stripe."""

    def __init__(self, monkeypatch):
        import stripe
        self.sesiones, self.precios, self.modificaciones, self.portales = [], [], [], []
        self.lista_precios = []
        test = self

        def session_create(**kw):
            test.sesiones.append(kw)
            return {'id': 'cs_test_1', 'url': 'https://checkout.stripe.test/cs_test_1'}

        def price_list(**kw):
            return {'data': list(test.lista_precios)}

        def price_create(**kw):
            test.precios.append(kw)
            return {'id': f"price_{kw['lookup_key']}", **kw}

        def sub_retrieve(sub_id, **kw):
            return {'id': sub_id, 'items': {'data': [{'id': 'si_1'}]}, 'metadata': {}}

        def sub_modify(sub_id, **kw):
            test.modificaciones.append((sub_id, kw))
            return {'id': sub_id, **kw}

        def portal_create(**kw):
            test.portales.append(kw)
            return {'url': 'https://billing.stripe.test/portal'}

        monkeypatch.setattr(stripe.checkout.Session, 'create', staticmethod(session_create))
        monkeypatch.setattr(stripe.Price, 'list', staticmethod(price_list))
        monkeypatch.setattr(stripe.Price, 'create', staticmethod(price_create))
        monkeypatch.setattr(stripe.Product, 'retrieve', staticmethod(lambda pid, **kw: {'id': pid}))
        monkeypatch.setattr(stripe.Subscription, 'retrieve', staticmethod(sub_retrieve))
        monkeypatch.setattr(stripe.Subscription, 'modify', staticmethod(sub_modify))
        monkeypatch.setattr(stripe.billing_portal.Session, 'create', staticmethod(portal_create))


def test_checkout_stripe_suscripcion_con_tarjeta(client, stripe_cfg, monkeypatch):
    fake = FakeStripe(monkeypatch)
    t = crear_tenant('STARTER')
    r = client.post('/api/billing/checkout', headers=headers(token(t)),
                    json={'plan': 'PRO', 'provider': 'stripe'})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['checkout_url'].startswith('https://checkout.stripe.test')
    kw = fake.sesiones[-1]
    assert kw['mode'] == 'subscription'
    assert kw['payment_method_types'] == ['card']  # Stripe no admite OXXO en suscripcion
    assert kw['client_reference_id'] == str(t['emp_id'])
    assert kw['subscription_data']['metadata']['emp_id'] == str(t['emp_id'])
    assert kw['line_items'][0]['price'] == 'price_lastmile_pro_mensual_mxn'
    # Sin STRIPE_PRICE_PRO: el precio se crea por lookup_key en centavos ($2,499 -> 249900).
    assert fake.precios[-1]['unit_amount'] == 249900
    assert fake.precios[-1]['currency'] == 'mxn'
    assert fake.precios[-1]['recurring'] == {'interval': 'month'}
    assert kw['customer_email'] == t['email']
    # Iniciar el checkout NO activa nada: eso solo lo hace el webhook del pago.
    assert empresa(t['emp_id'])['EMP_PLAN'] == 'STARTER'


def test_checkout_stripe_oxxo_es_pago_unico(client, stripe_cfg, monkeypatch):
    fake = FakeStripe(monkeypatch)
    t = crear_tenant('STARTER')
    r = client.post('/api/billing/checkout', headers=headers(token(t)),
                    json={'plan': 'STARTER', 'provider': 'stripe', 'metodo': 'oxxo'})
    assert r.status_code == 200, r.get_json()
    kw = fake.sesiones[-1]
    assert kw['mode'] == 'payment' and kw['payment_method_types'] == ['oxxo']
    assert kw['line_items'][0]['price_data']['unit_amount'] == 99900
    assert kw['payment_intent_data']['metadata']['emp_id'] == str(t['emp_id'])


def test_checkout_con_suscripcion_activa_cambia_plan(client, stripe_cfg, monkeypatch):
    fake = FakeStripe(monkeypatch)
    t = crear_tenant('STARTER', metodo='STRIPE', stripe_sub='sub_up', stripe_customer='cus_up')
    r = client.post('/api/billing/checkout', headers=headers(token(t)),
                    json={'plan': 'ENTERPRISE', 'provider': 'stripe'})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['modo'] == 'upgrade'
    sub_id, kw = fake.modificaciones[-1]
    assert sub_id == 'sub_up' and kw['proration_behavior'] == 'always_invoice'
    assert kw['metadata']['plan'] == 'ENTERPRISE'
    assert fake.sesiones == []  # no se abre una segunda suscripcion


def test_webhook_stripe_firma_invalida(client, stripe_cfg):
    payload = json.dumps(_evento('invoice.paid', {}))
    r = client.post('/api/billing/webhook/stripe', data=payload,
                    headers={'Stripe-Signature': _firmar_stripe(payload, 'whsec_otro')})
    assert r.status_code == 400


def test_stripe_flujo_completo_suscripcion(client, stripe_cfg, monkeypatch):
    FakeStripe(monkeypatch)
    t = crear_tenant('STARTER', estado='TRIAL', dias=-1)  # trial vencido
    sub_id = f"sub_w4_{t['emp_id']}"
    # checkout.session.completed: vincula la suscripcion y da acceso inmediato
    ev = _evento('checkout.session.completed', {
        'id': 'cs_1', 'object': 'checkout.session', 'mode': 'subscription', 'payment_status': 'paid',
        'client_reference_id': str(t['emp_id']), 'metadata': {'emp_id': str(t['emp_id']), 'plan': 'PRO'},
        'subscription': sub_id, 'customer': 'cus_w4'})
    assert _post_stripe(client, ev).status_code == 200
    s = sus(t['emp_id'])
    assert s['SUS_STRIPE_SUBSCRIPTION_ID'] == sub_id and s['SUS_ESTADO'] == 'ACTIVA'
    assert empresa(t['emp_id'])['EMP_PLAN'] == 'PRO'
    from billing_service import licencia_bloqueo
    assert licencia_bloqueo(t['emp_id']) is None

    # invoice.paid realista: SIN metadata.emp_id en la factura; se resuelve por subscription.
    period_end = int(time.time()) + 31 * 86400
    linea = {'amount': 249900, 'period': {'start': int(time.time()), 'end': period_end},
             'price': {'lookup_key': 'lastmile_pro_mensual_mxn', 'metadata': {'plan': 'PRO'}}}
    factura = {'id': 'in_1', 'object': 'invoice', 'subscription': sub_id, 'customer': 'cus_w4', 'metadata': {},
               'amount_paid': 249900, 'currency': 'mxn', 'payment_intent': 'pi_1', 'lines': {'data': [linea]}}
    inv = _evento('invoice.paid', factura, evt_id='evt_inv_paid_w4_%d' % t['emp_id'])
    assert _post_stripe(client, inv).status_code == 200
    r = _post_stripe(client, inv)  # mismo evt_: no se procesa dos veces
    assert r.get_json().get('duplicado') is True
    from saas_billing import fecha_de_timestamp
    s = sus(t['emp_id'])
    assert s['SUS_FECHA_FIN'] == fecha_de_timestamp(period_end).isoformat()
    assert s['SUS_FECHA_PROXIMO_COBRO'] == s['SUS_FECHA_FIN']
    pagados = [c for c in cobros(t['emp_id']) if c['COB_ESTATUS'] == 'PAGADO']
    assert len(pagados) == 1 and abs(pagados[0]['COB_MONTO'] - 2499.00) < 0.001
    assert n_suscripciones(t['emp_id']) == 1

    # invoice.payment_failed: EN_MORA, sigue operando (Smart Retries reintenta)
    fail = _evento('invoice.payment_failed', {
        'id': 'in_2', 'object': 'invoice', 'subscription': sub_id, 'metadata': {}, 'amount_due': 249900,
        'currency': 'mxn', 'attempt_count': 1})
    assert _post_stripe(client, fail).status_code == 200
    s = sus(t['emp_id'])
    assert s['SUS_ESTADO'] == 'EN_MORA' and s['SUS_MORA_DESDE'] == _hoy().isoformat()
    assert licencia_bloqueo(t['emp_id']) is None

    # un pago posterior saca de mora
    inv2 = _evento('invoice.paid', {**inv['data']['object'], 'id': 'in_3', 'payment_intent': 'pi_3'})
    assert _post_stripe(client, inv2).status_code == 200
    s = sus(t['emp_id'])
    assert s['SUS_ESTADO'] == 'ACTIVA' and s['SUS_MORA_DESDE'] is None


def test_stripe_subscription_deleted_usa_columnas_reales(client, stripe_cfg):
    t = crear_tenant('PRO', dias=12, metodo='STRIPE', stripe_sub='sub_del_x')
    sub_id = f"sub_del_{t['emp_id']}"
    fijar(t['emp_id'], SUS_STRIPE_SUBSCRIPTION_ID=sub_id)
    fin = sus(t['emp_id'])['SUS_FECHA_FIN']
    ev = _evento('customer.subscription.deleted', {'id': sub_id, 'object': 'subscription', 'status': 'canceled',
                                                   'cancellation_details': {'reason': 'cancellation_requested'}})
    r = _post_stripe(client, ev)
    assert r.status_code == 200, r.get_data(as_text=True)
    s = sus(t['emp_id'])
    assert s['SUS_ESTADO'] == 'CANCELADA' and s['SUS_FECHA_FIN'] == fin
    from billing_service import licencia_bloqueo
    assert licencia_bloqueo(t['emp_id']) is None  # acceso hasta el fin del periodo pagado


def test_stripe_subscription_deleted_por_impago_pausa(client, stripe_cfg):
    t = crear_tenant('PRO', dias=-2, metodo='STRIPE')
    sub_id = f"sub_imp_{t['emp_id']}"
    fijar(t['emp_id'], SUS_STRIPE_SUBSCRIPTION_ID=sub_id, SUS_ESTADO='EN_MORA',
          SUS_MORA_DESDE=(_hoy() - timedelta(days=6)).isoformat())
    ev = _evento('customer.subscription.deleted', {'id': sub_id, 'status': 'canceled',
                                                   'cancellation_details': {'reason': 'payment_failed'}})
    assert _post_stripe(client, ev).status_code == 200
    from billing_service import licencia_bloqueo
    b = licencia_bloqueo(t['emp_id'])
    assert b and b['pagable'] is True
    assert empresa(t['emp_id'])['EMP_SUSPENSION_MOTIVO'] == 'stripe_impago'


def test_stripe_oxxo_pendiente_luego_pagado(client, stripe_cfg):
    t = crear_tenant('STARTER', dias=4)
    fin0 = date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN'])
    obj = {'id': 'cs_oxxo', 'object': 'checkout.session', 'mode': 'payment', 'payment_status': 'unpaid',
           'client_reference_id': str(t['emp_id']), 'amount_total': 99900, 'currency': 'mxn',
           'payment_intent': f"pi_oxxo_{t['emp_id']}",
           'metadata': {'emp_id': str(t['emp_id']), 'plan': 'STARTER', 'tipo': 'mensualidad_oxxo'}}
    assert _post_stripe(client, _evento('checkout.session.completed', obj)).status_code == 200
    c = cobros(t['emp_id'])
    assert len(c) == 1 and c[0]['COB_ESTATUS'] == 'PENDIENTE'
    assert sus(t['emp_id'])['SUS_FECHA_FIN'] == fin0.isoformat()
    pagado = {**obj, 'payment_status': 'paid'}
    for _ in range(2):  # dos eventos distintos del mismo pago: un solo mes
        assert _post_stripe(client, _evento('checkout.session.async_payment_succeeded', pagado)).status_code == 200
    assert date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN']) == _sumar_mes(fin0)
    c = cobros(t['emp_id'])
    assert len(c) == 1 and c[0]['COB_ESTATUS'] == 'PAGADO'


def test_checkout_mercadopago_preferencia_y_preapproval(client, mp_api, monkeypatch):
    import payment_service
    monkeypatch.setattr(payment_service.mp_service, 'enabled', True)
    _, llamadas = mp_api
    t = crear_tenant('STARTER')
    r = client.post('/api/billing/checkout', headers=headers(token(t)),
                    json={'plan': 'PRO', 'provider': 'mercadopago'})
    assert r.status_code == 200, r.get_json()
    metodo, ruta, payload = llamadas[-1]
    assert (metodo, ruta) == ('POST', '/checkout/preferences')
    assert payload['payer']['email'] == t['email']
    assert payload['external_reference'] == f"emp_{t['emp_id']}_PRO"
    assert payload['items'][0]['unit_price'] == 2499
    r = client.post('/api/billing/checkout', headers=headers(token(t)),
                    json={'plan': 'PRO', 'provider': 'mercadopago', 'recurrente': True})
    assert r.status_code == 200
    metodo, ruta, payload = llamadas[-1]
    assert ruta == '/preapproval' and payload['payer_email'] == t['email']
    assert payload['auto_recurring']['frequency_type'] == 'months'
    assert payload['auto_recurring']['transaction_amount'] == 2499


# ========================================
# 6. Trial vencido / cuenta pausada por falta de pago: puede pagar
# ========================================
def test_trial_vencido_puede_pagar_pero_no_operar(client, stripe_cfg, monkeypatch):
    FakeStripe(monkeypatch)
    t = crear_tenant('STARTER', estado='TRIAL', dias=-3)
    h = headers(token(t))
    assert client.get('/api/billing/estado', headers=h).status_code == 200
    assert client.get('/api/billing/planes', headers=h).status_code == 200
    r = client.post('/api/billing/checkout', headers=h, json={'plan': 'STARTER', 'provider': 'stripe'})
    assert r.status_code == 200, r.get_json()
    r = client.get('/api/pedidos', headers=h)
    assert r.status_code == 403 and r.get_json()['code'] == 'LICENCIA_VENCIDA'
    # El login entrega un token que solo abre billing
    res = client.post('/api/auth/login', json={'user': t['usuario'], 'pass': 'Clave-123'})
    body = res.get_json()
    assert res.status_code == 403 and body.get('billing_token')
    hb = headers(body['billing_token'])
    assert client.get('/api/billing/estado', headers=hb).status_code == 200
    assert client.get('/api/choferes', headers=hb).status_code == 403


def test_suspension_manual_no_se_salta_pagando(client):
    from billing_service import suspender_licencia
    t = crear_tenant('STARTER')
    suspender_licencia(t['emp_id'], 'manual_superadmin')
    h = headers(token(t))
    r = client.post('/api/billing/checkout', headers=h, json={'plan': 'STARTER'})
    assert r.status_code == 403
    res = client.post('/api/auth/login', json={'user': t['usuario'], 'pass': 'Clave-123'})
    assert res.status_code == 403 and 'billing_token' not in res.get_json()


def test_operacion_no_entra_a_billing_con_cuenta_vencida(client):
    t = crear_tenant('STARTER', dias=-2)
    r = client.get('/api/billing/estado', headers=headers(token(t, rol='operacion')))
    assert r.status_code == 403


def test_pago_reactiva_cuenta_pausada_por_impago(client, mp_api):
    from billing_service import suspender_licencia, licencia_bloqueo
    t = crear_tenant('STARTER', dias=-10)
    suspender_licencia(t['emp_id'], 'vencida_auto')
    assert licencia_bloqueo(t['emp_id'])['pagable'] is True
    respuestas, _ = mp_api
    pid = 400000 + t['emp_id']
    respuestas[f'/v1/payments/{pid}'] = {'id': pid, 'status': 'approved', 'transaction_amount': 999,
                                         'currency_id': 'MXN', 'external_reference': f"emp_{t['emp_id']}_STARTER"}
    assert _post_mp(client, 'payment', pid).status_code == 200
    assert licencia_bloqueo(t['emp_id']) is None
    assert date.fromisoformat(sus(t['emp_id'])['SUS_FECHA_FIN']) == _sumar_mes(_hoy())
    assert empresa(t['emp_id'])['EMP_ESTATUS'] == 'ACTIVA'


# ========================================
# 7. Cancelar al final del periodo + portal
# ========================================
def test_cancelar_stripe_al_final_del_periodo(client, stripe_cfg, monkeypatch):
    fake = FakeStripe(monkeypatch)
    t = crear_tenant('PRO', dias=15, metodo='STRIPE', stripe_sub='sub_c', stripe_customer='cus_c')
    sub_id = f"sub_c_{t['emp_id']}"
    fijar(t['emp_id'], SUS_STRIPE_SUBSCRIPTION_ID=sub_id)
    fin = sus(t['emp_id'])['SUS_FECHA_FIN']
    h = headers(token(t))
    r = client.post('/api/billing/cancelar', headers=h)
    assert r.status_code == 200, r.get_json()
    assert fake.modificaciones[-1] == (sub_id, {'cancel_at_period_end': True})
    s = sus(t['emp_id'])
    assert s['SUS_ESTADO'] == 'ACTIVA' and s['SUS_FECHA_FIN'] == fin and s['SUS_CANCELAR_AL_FIN'] == 'S'
    assert empresa(t['emp_id'])['EMP_PLAN'] == 'PRO'
    assert client.get('/api/choferes', headers=h).status_code == 200  # sigue operando
    r = client.post('/api/billing/reanudar', headers=h)
    assert r.status_code == 200 and fake.modificaciones[-1] == (sub_id, {'cancel_at_period_end': False})
    r = client.post('/api/billing/portal', headers=h)
    assert r.status_code == 200 and r.get_json()['portal_url'].startswith('https://billing.stripe.test')
    assert fake.portales[-1]['customer'] == 'cus_c'


# ========================================
# 8. Barrido de morosas, cron, correos
# ========================================
def test_barrido_suspende_vencidas_y_mora_agotada(client, monkeypatch):
    from billing_service import suspender_licencias_vencidas, licencia_bloqueo
    import notification_service
    monkeypatch.setattr(notification_service.notification_service.email, 'enabled', False)
    vencida = crear_tenant('STARTER', dias=-10)
    mora = crear_tenant('STARTER', dias=-1, metodo='STRIPE', stripe_sub='sub_m')
    fijar(mora['emp_id'], SUS_ESTADO='EN_MORA', SUS_MORA_DESDE=(_hoy() - timedelta(days=8)).isoformat())
    gracia = crear_tenant('STARTER', dias=-1, metodo='STRIPE', stripe_sub='sub_g')
    fijar(gracia['emp_id'], SUS_ESTADO='EN_MORA', SUS_MORA_DESDE=(_hoy() - timedelta(days=2)).isoformat())
    res = {r['emp_id']: r for r in suspender_licencias_vencidas()}
    assert res[vencida['emp_id']]['motivo'] == 'vencida'
    assert res[mora['emp_id']]['motivo'] == 'mora'
    assert res[vencida['emp_id']]['correo'] == 'no_configurado'  # estado real, no "enviado"
    assert gracia['emp_id'] not in res
    assert licencia_bloqueo(vencida['emp_id'])['pagable'] is True
    assert licencia_bloqueo(gracia['emp_id']) is None


def test_cron_auto_charge_protegido_y_verifica_webhooks(client, monkeypatch):
    monkeypatch.setenv('CRON_API_KEY', 'cron-w4')
    assert client.post('/api/billing/auto-charge', headers={'X-Cron-Key': 'mala'}).status_code == 403
    from billing_service import process_subscription_charge
    t = crear_tenant('PRO', dias=-1, metodo='STRIPE', stripe_sub='sub_x')
    s = {**sus(t['emp_id']), 'EMP_NOMBRE': 'x'}
    assert process_subscription_charge(s)['status'] == 'sin_confirmar'
    fijar(t['emp_id'], SUS_FECHA_FIN=(_hoy() + timedelta(days=30)).isoformat())
    assert process_subscription_charge({**sus(t['emp_id'])})['status'] == 'confirmado_por_webhook'
    r = client.post('/api/billing/auto-charge', headers={'X-Cron-Key': 'cron-w4'})
    assert r.status_code == 200 and 'avisos_vencimiento' in r.get_json()['data']


def test_aviso_de_vencimiento_se_envia_una_vez(monkeypatch):
    import notification_service
    from billing_service import enviar_avisos_vencimiento
    enviados = []
    monkeypatch.setattr(notification_service.notification_service.email, 'enabled', True)

    def _send(to, subject, html_body, text_body=None):
        enviados.append((to, subject))
        return {'success': True, 'id': 'em_1'}
    monkeypatch.setattr(notification_service.notification_service.email, 'send', _send)
    t = crear_tenant('STARTER', dias=2)
    r1 = [a for a in enviar_avisos_vencimiento() if a['emp_id'] == t['emp_id']]
    r2 = [a for a in enviar_avisos_vencimiento() if a['emp_id'] == t['emp_id']]
    assert r1 and r1[0]['correo'] == 'enviado'
    assert r2 == []
    assert [e for e in enviados if e[0] == t['email']]


def test_correo_de_cobro_fallido_stripe(client, stripe_cfg, monkeypatch):
    import notification_service
    enviados = []
    monkeypatch.setattr(notification_service.notification_service.email, 'enabled', True)
    monkeypatch.setattr(notification_service.notification_service.email, 'send',
                        lambda to, subject, html_body, text_body=None: enviados.append(subject) or {'success': True})
    t = crear_tenant('STARTER', metodo='STRIPE')
    sub_id = f"sub_mail_{t['emp_id']}"
    fijar(t['emp_id'], SUS_STRIPE_SUBSCRIPTION_ID=sub_id)
    r = _post_stripe(client, _evento('invoice.payment_failed', {'id': 'in_f', 'subscription': sub_id,
                                                                'amount_due': 99900, 'currency': 'mxn'}))
    assert r.get_json()['correo'] == 'enviado'
    assert any('No pudimos cobrar' in s for s in enviados)


# ========================================
# 4. stripe_setup / precios idempotentes
# ========================================
def test_precio_stripe_en_centavos_e_idempotente():
    from saas_billing import asegurar_precio_stripe

    class P:
        creados = []
        existentes = []

        @staticmethod
        def list(**kw):
            return {'data': P.existentes}

        @staticmethod
        def create(**kw):
            P.creados.append(kw)
            return {'id': 'price_new', **kw}

    class Prod:
        @staticmethod
        def retrieve(pid):
            raise Exception('no existe')

        @staticmethod
        def create(**kw):
            return kw

    class S:
        Price = P
        Product = Prod

    assert asegurar_precio_stripe(S, 'STARTER', 'Starter', 999) == 'price_new'
    assert P.creados[-1]['unit_amount'] == 99900 and P.creados[-1]['lookup_key'] == 'lastmile_starter_mensual_mxn'
    P.existentes = [{'id': 'price_ok', 'unit_amount': 99900, 'currency': 'mxn'}]
    assert asegurar_precio_stripe(S, 'STARTER', 'Starter', 999) == 'price_ok'
    assert len(P.creados) == 1  # segunda corrida no duplica


# ========================================
# 11. Redondeo y moneda
# ========================================
def test_montos_a_centavos():
    from money import to_minor_units, from_minor_units
    assert to_minor_units(19.99, 'mxn') == 1999          # int(19.99*100) daba 1998
    assert to_minor_units(0.1 + 0.2, 'mxn') == 30
    assert to_minor_units(2499, 'MXN') == 249900
    assert to_minor_units(1500, 'jpy') == 1500           # sin decimales: no 150000
    assert to_minor_units(999.5, 'clp') == 1000
    assert to_minor_units(1.005, 'usd') == 101           # ROUND_HALF_UP
    assert to_minor_units(1.2345, 'kwd') == 1230         # 3 decimales, ultimo digito 0
    assert str(from_minor_units(249900, 'mxn')) == '2499.00'
    assert str(from_minor_units(1500, 'jpy')) == '1500'
