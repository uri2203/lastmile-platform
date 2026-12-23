"""Cobro de pedidos con OXXO y SPEI via Stripe PaymentIntents (stripe mockeado).

Antes: /api/pagos/oxxo inventaba 'OXXO' + 12 digitos sin proveedor y nada lo
confirmaba. Ahora la referencia/CLABE la da Stripe, se guarda el intent con
EMP_ID/PED_ID y el pago se confirma (y concilia) solo por webhook firmado.
"""
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from db import query, execute  # noqa: E402


def _login(client, user, pw):
    r = client.post('/api/auth/login', json={'user': user, 'pass': pw})
    return {'Authorization': 'Bearer ' + r.get_json()['token'], 'Content-Type': 'application/json'}


def _nuevo_pedido(total=350.0, email='comprador@demo.mx', emp=1):
    num = 'T-PAGO-' + uuid.uuid4().hex[:8]
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_EMAIL, PED_COSTO_TOTAL, PED_ESTADO, "
            "PED_FORMA_PAGO) VALUES (?, ?, 'Comprador Demo', ?, ?, 'PENDIENTE', 'OXXO')", [emp, num, email, total])
    return query("SELECT PED_ID FROM PEDIDOS WHERE PED_NUMERO=?", [num])[0]['PED_ID']


class FakeStripe:
    def __init__(self):
        self.pi_calls = []
        self.cus_calls = []
        self.n = 0

    def pi_create(self, **kw):
        self.pi_calls.append(kw)
        self.n += 1
        pid = f'pi_test_{uuid.uuid4().hex[:10]}'
        if kw['payment_method_types'] == ['oxxo']:
            na = {'type': 'oxxo_display_details', 'oxxo_display_details': {
                'number': f'9300{self.n:014d}', 'hosted_voucher_url': f'https://payments.stripe.com/oxxo/voucher/{pid}',
                'expires_after': 4102444800}}
        else:
            na = {'type': 'display_bank_transfer_instructions', 'display_bank_transfer_instructions': {
                'amount_remaining': kw['amount'], 'currency': 'mxn', 'reference': f'REF{self.n:05d}',
                'hosted_instructions_url': f'https://payments.stripe.com/bank/{pid}',
                'financial_addresses': [{'type': 'spei', 'spei': {'clabe': '002010077777777771', 'bank_name': 'STP',
                                                                  'bank_code': '646'}}]}}
        return {'id': pid, 'status': 'requires_action', 'amount': kw['amount'], 'currency': 'mxn',
                'metadata': kw.get('metadata'), 'next_action': na}

    def cus_create(self, **kw):
        self.cus_calls.append(kw)
        return {'id': 'cus_test_1'}


@pytest.fixture
def stripe_fake(monkeypatch):
    import stripe
    import payment_service
    fake = FakeStripe()
    monkeypatch.setattr(payment_service.stripe_service, 'secret_key', 'sk_test_NO_REAL')
    monkeypatch.setattr(stripe.PaymentIntent, 'create', fake.pi_create)
    monkeypatch.setattr(stripe.Customer, 'create', fake.cus_create)
    return fake


def _evento(client, monkeypatch, event):
    import payment_service
    monkeypatch.setattr(payment_service.stripe_service, 'verify_webhook', lambda p, s: event)
    # Desde #47 el webhook exige STRIPE_WEBHOOK_SECRET configurado (sin el responde 503).
    monkeypatch.setattr(payment_service.stripe_service, 'webhook_secret', 'whsec_test_NO_REAL')
    return client.post('/api/billing/webhook/stripe', data='{}', headers={'Stripe-Signature': 't=1,v1=x'})


class TestOxxo:
    def test_sin_stripe_no_inventa_referencia(self, client, auth_headers, monkeypatch):
        import payment_service
        monkeypatch.setattr(payment_service.stripe_service, 'secret_key', '')
        ped = _nuevo_pedido()
        r = client.post('/api/pagos/oxxo', headers=auth_headers, json={'pedId': ped, 'monto': 100})
        assert r.status_code == 503
        assert not query("SELECT TRP_ID FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])

    def test_referencia_oxxo_de_stripe(self, client, auth_headers, stripe_fake):
        ped = _nuevo_pedido(350.0)
        r = client.post(f'/api/pedidos/{ped}/pago/oxxo', headers=auth_headers, json={})
        assert r.status_code == 200, r.get_json()
        d = r.get_json()
        kw = stripe_fake.pi_calls[0]
        assert kw['payment_method_types'] == ['oxxo']
        assert kw['amount'] == 35000 and kw['currency'] == 'mxn' and kw['confirm'] is True
        assert kw['payment_method_data']['billing_details'] == {'name': 'Comprador Demo', 'email': 'comprador@demo.mx'}
        assert kw['metadata'] == {'lastmile_tipo': 'PEDIDO', 'emp_id': '1', 'ped_id': str(ped), 'metodo': 'OXXO'}
        assert d['referencia'].startswith('9300') and d['voucher_url'].startswith('https://payments.stripe.com/')
        assert d['expira'] == 4102444800
        t = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])[0]
        assert (t['EMP_ID'], t['TRP_METODO'], t['TRP_ESTATUS'], t['TRP_PROVEEDOR']) == (1, 'OXXO', 'PENDIENTE', 'STRIPE')
        assert t['TRP_PROVEEDOR_ID'] == d['payment_intent'] and t['TRP_NUM_REFERENCIA'] == d['referencia']
        assert t['TRP_MONTO'] == 350.0
        assert query("SELECT PED_PAGO_ESTATUS FROM PEDIDOS WHERE PED_ID=?", [ped])[0]['PED_PAGO_ESTATUS'] == 'PENDIENTE'
        # vigente: se reutiliza, no se crea otro intent
        r2 = client.post(f'/api/pedidos/{ped}/pago/oxxo', headers=auth_headers, json={})
        assert r2.get_json()['reutilizada'] is True and len(stripe_fake.pi_calls) == 1

    def test_endpoint_compatible_toma_monto_del_pedido(self, client, auth_headers, stripe_fake):
        ped = _nuevo_pedido(420.0)
        r = client.post('/api/pagos/oxxo', headers=auth_headers, json={'pedId': ped, 'monto': 1})
        assert r.status_code == 200
        assert stripe_fake.pi_calls[0]['amount'] == 42000
        assert not r.get_json()['referencia'].startswith('OXXO')

    def test_limite_oxxo(self, client, auth_headers, stripe_fake):
        ped = _nuevo_pedido(15000.0)
        r = client.post(f'/api/pedidos/{ped}/pago/oxxo', headers=auth_headers, json={})
        assert r.status_code == 400 and not stripe_fake.pi_calls


class TestSpei:
    def test_clabe_y_referencia(self, client, auth_headers, stripe_fake):
        ped = _nuevo_pedido(1234.5)
        r = client.post(f'/api/pedidos/{ped}/pago/spei', headers=auth_headers, json={})
        assert r.status_code == 200, r.get_json()
        d = r.get_json()
        kw = stripe_fake.pi_calls[0]
        assert kw['payment_method_types'] == ['customer_balance']
        assert kw['customer'] == 'cus_test_1'
        assert kw['payment_method_options'] == {'customer_balance': {
            'funding_type': 'bank_transfer', 'bank_transfer': {'type': 'mx_bank_transfer'}}}
        assert kw['amount'] == 123450
        assert d['clabe'] == '002010077777777771' and d['referencia'].startswith('REF') and d['banco'] == 'STP'
        t = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])[0]
        assert t['TRP_METODO'] == 'SPEI' and t['TRP_NUM_REFERENCIA'] == d['referencia']


class TestWebhook:
    def test_succeeded_marca_pagado_y_conciliado(self, client, auth_headers, stripe_fake, monkeypatch):
        ped = _nuevo_pedido(350.0)
        pi = client.post(f'/api/pedidos/{ped}/pago/oxxo', headers=auth_headers, json={}).get_json()['payment_intent']
        ev = {'type': 'payment_intent.succeeded', 'data': {'object': {
            'id': pi, 'amount': 35000, 'amount_received': 35000, 'currency': 'mxn',
            'metadata': {'lastmile_tipo': 'PEDIDO', 'emp_id': '1', 'ped_id': str(ped)}}}}
        assert _evento(client, monkeypatch, ev).status_code == 200
        t = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])[0]
        assert t['TRP_ESTATUS'] == 'PAGADO' and t['TRP_CONCILIADO'] == 'S'
        assert t['TRP_CONCILIADO_POR'] == f'STRIPE:{pi}' and t['TRP_FECHA_CONCILIACION']
        p = query("SELECT PED_PAGO_ESTATUS, PED_PAGO_FECHA FROM PEDIDOS WHERE PED_ID=?", [ped])[0]
        assert p['PED_PAGO_ESTATUS'] == 'PAGADO' and p['PED_PAGO_FECHA']
        # reenvio idempotente
        assert _evento(client, monkeypatch, ev).status_code == 200
        assert len(query("SELECT TRP_ID FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])) == 1
        # ya pagado: no se genera otra referencia
        assert client.post(f'/api/pedidos/{ped}/pago/spei', headers=auth_headers, json={}).status_code == 409

    def test_monto_menor_no_paga(self, client, auth_headers, stripe_fake, monkeypatch):
        ped = _nuevo_pedido(350.0)
        pi = client.post(f'/api/pedidos/{ped}/pago/spei', headers=auth_headers, json={}).get_json()['payment_intent']
        ev = {'type': 'payment_intent.succeeded', 'data': {'object': {
            'id': pi, 'amount': 35000, 'amount_received': 10000, 'currency': 'mxn', 'metadata': {}}}}
        _evento(client, monkeypatch, ev)
        assert query("SELECT TRP_ESTATUS FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])[0]['TRP_ESTATUS'] == 'PARCIAL'
        assert query("SELECT PED_PAGO_ESTATUS FROM PEDIDOS WHERE PED_ID=?", [ped])[0]['PED_PAGO_ESTATUS'] != 'PAGADO'

    def test_voucher_vencido_falla(self, client, auth_headers, stripe_fake, monkeypatch):
        ped = _nuevo_pedido(350.0)
        pi = client.post(f'/api/pedidos/{ped}/pago/oxxo', headers=auth_headers, json={}).get_json()['payment_intent']
        _evento(client, monkeypatch, {'type': 'payment_intent.payment_failed', 'data': {'object': {'id': pi, 'metadata': {}}}})
        assert query("SELECT TRP_ESTATUS FROM PAGOS_TRANSACCIONES WHERE PED_ID=?", [ped])[0]['TRP_ESTATUS'] == 'FALLIDO'

    def test_intent_ajeno_a_pedidos_se_ignora(self, client, monkeypatch):
        n0 = query("SELECT COUNT(*) AS N FROM PAGOS_TRANSACCIONES")[0]['N']
        # Un evento real de Stripe siempre trae id: el que no es de pedidos sigue al
        # cobro SaaS de #47, que deduplica por event.id.
        import uuid
        ev = {'id': 'evt_' + uuid.uuid4().hex, 'type': 'payment_intent.succeeded', 'data': {'object': {
            'id': 'pi_de_suscripcion', 'amount': 99900, 'amount_received': 99900, 'currency': 'mxn', 'metadata': {}}}}
        assert _evento(client, monkeypatch, ev).status_code == 200
        assert query("SELECT COUNT(*) AS N FROM PAGOS_TRANSACCIONES")[0]['N'] == n0


class TestMetodosYPermisos:
    def test_metodos_pago_del_pedido(self, client, auth_headers, stripe_fake):
        ped = _nuevo_pedido(350.0)
        d = client.get(f'/api/pedidos/{ped}/metodos-pago', headers=auth_headers).get_json()['data']
        m = {x['metodo']: x for x in d['metodos']}
        assert m['OXXO']['disponible'] and m['SPEI']['disponible']
        assert m['OXXO']['endpoint'] == f'/api/pedidos/{ped}/pago/oxxo'
        assert {'EFECTIVO', 'TARJETA', 'MERCADOPAGO'} <= set(m)

    def test_cliente_solo_su_pedido_y_chofer_no(self, client, stripe_fake):
        propio = _nuevo_pedido(200.0, email='juan@perez.mx')
        ajeno = _nuevo_pedido(200.0, email='otro@demo.mx')
        cli = _login(client, 'cliente1', 'clie123')
        assert client.post(f'/api/pedidos/{ajeno}/pago/oxxo', headers=cli, json={}).status_code == 404
        assert client.post(f'/api/pedidos/{propio}/pago/oxxo', headers=cli, json={}).status_code == 200
        chofer = _login(client, 'chofer1', 'chof123')
        assert client.post(f'/api/pedidos/{propio}/pago/spei', headers=chofer, json={}).status_code == 403

    def test_pedido_de_otro_tenant(self, client, auth_headers, stripe_fake):
        ped = _nuevo_pedido(200.0, emp=2)
        assert client.post(f'/api/pedidos/{ped}/pago/oxxo', headers=auth_headers, json={}).status_code == 404
