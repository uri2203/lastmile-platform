"""Hardening de /api/payments/*: mueven dinero real, exigen rol y dueno del pago.

Regresion de la revision del 22-dic-2026: /api/payments/refund ejecutaba un
reembolso real para cualquier usuario autenticado (chofer o cliente incluidos) y
sin comprobar que el pago fuera del tenant.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)


@pytest.fixture(scope='module')
def client():
    from server import app, limiter
    app.config['TESTING'] = True
    limiter.enabled = False
    return app.test_client()


def _token(client, user, pw):
    r = client.post('/api/auth/login', json={'user': user, 'pass': pw})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()['token']


def _h(tok):
    return {'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}


REFUND_BODY = {'provider': 'stripe', 'payment_id': 'pi_ajeno_123', 'amount': 10}


# ---------------- sin token: 401 ----------------

@pytest.mark.parametrize('path,method', [
    ('/api/payments/refund', 'POST'),
    ('/api/payments/create', 'POST'),
    ('/api/payments/status/stripe/pi_x', 'GET'),
])
def test_pagos_exigen_token(client, path, method):
    r = client.open(path, method=method, json={})
    assert r.status_code == 401, f'{method} {path} -> {r.status_code}'


# ---------------- roles que no deben reembolsar ----------------

@pytest.mark.parametrize('user,pw', [
    ('chofer1', 'chof123'),
    ('cliente1', 'clie123'),
    ('operador', 'oper123'),
])
def test_refund_prohibido_para_roles_no_admin(client, user, pw):
    r = client.post('/api/payments/refund', headers=_h(_token(client, user, pw)), json=REFUND_BODY)
    assert r.status_code == 403, r.get_data(as_text=True)


@pytest.mark.parametrize('user,pw', [
    ('chofer1', 'chof123'),
    ('cliente1', 'clie123'),
])
def test_consulta_y_alta_de_pago_prohibidas_para_chofer_y_cliente(client, user, pw):
    tok = _token(client, user, pw)
    r = client.get('/api/payments/status/stripe/pi_x', headers=_h(tok))
    assert r.status_code == 403
    r = client.post('/api/payments/create', headers=_h(tok),
                    json={'amount': 100, 'country_code': 'MX'})
    assert r.status_code == 403


# ---------------- el admin solo toca pagos de su empresa ----------------

def test_admin_no_reembolsa_pago_ajeno(client):
    """Sin registro local ni metadata del proveedor, falla cerrado con 403."""
    r = client.post('/api/payments/refund', headers=_h(_token(client, 'admin', 'admin123')),
                    json=REFUND_BODY)
    assert r.status_code == 403
    assert 'no pertenece' in r.get_json().get('error', '').lower()


def test_admin_no_reembolsa_pago_de_otro_tenant(client):
    """El pago existe, pero es de la empresa 2: el admin de la 1 no pasa."""
    from db import execute
    ref = 'pi_tenant2_test'
    execute(
        "INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_MONEDA, "
        "TRP_METODO, TRP_ESTATUS) VALUES (?, ?, ?, ?, ?, ?)",
        [2, ref, 500, 'MXN', 'TARJETA', 'PAGADO'],
    )
    r = client.post('/api/payments/refund', headers=_h(_token(client, 'admin', 'admin123')),
                    json={'provider': 'stripe', 'payment_id': ref})
    assert r.status_code == 403


def test_admin_pasa_la_propiedad_de_su_pago(client):
    """Con el pago registrado a su EMP_ID ya no es 403: se queda en el proveedor."""
    from db import execute
    ref = 'pi_tenant1_test'
    execute(
        "INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_MONEDA, "
        "TRP_METODO, TRP_ESTATUS) VALUES (?, ?, ?, ?, ?, ?)",
        [1, ref, 500, 'MXN', 'TARJETA', 'PAGADO'],
    )
    r = client.post('/api/payments/refund', headers=_h(_token(client, 'admin', 'admin123')),
                    json={'provider': 'stripe', 'payment_id': ref})
    assert r.status_code != 403, r.get_data(as_text=True)


def test_admin_no_consulta_pago_ajeno(client):
    r = client.get('/api/payments/status/stripe/pi_ajeno_123',
                   headers=_h(_token(client, 'admin', 'admin123')))
    assert r.status_code == 403


# ---------------- validacion de entrada ----------------

@pytest.mark.parametrize('body,esperado', [
    ({'provider': 'paypal', 'payment_id': 'x'}, 400),
    ({'provider': 'stripe'}, 400),
    ({'provider': 'stripe', 'payment_id': 'pi_x', 'amount': -5}, 400),
    ({'provider': 'stripe', 'payment_id': 'pi_x', 'amount': 'mucho'}, 400),
])
def test_refund_valida_entrada(client, body, esperado):
    r = client.post('/api/payments/refund', headers=_h(_token(client, 'admin', 'admin123')), json=body)
    assert r.status_code == esperado, r.get_data(as_text=True)


def test_create_valida_monto(client):
    tok = _token(client, 'admin', 'admin123')
    r = client.post('/api/payments/create', headers=_h(tok), json={'amount': 0})
    assert r.status_code == 400
    r = client.post('/api/payments/create', headers=_h(tok), json={'amount': 'gratis'})
    assert r.status_code == 400


def test_create_ignora_emp_id_del_body(client):
    """El emp_id del body no debe viajar a la metadata del proveedor."""
    import webhooks
    capturado = {}

    def _fake(amount, currency, description, metadata, country, method):
        capturado.update(metadata)
        from flask import jsonify
        return jsonify({'success': True, 'provider': 'stripe', 'session_id': 'cs_test'})

    original_stripe = webhooks._create_stripe_session
    original_key = webhooks.STRIPE_SECRET_KEY
    webhooks._create_stripe_session = _fake
    webhooks.STRIPE_SECRET_KEY = 'sk_test_fake'
    try:
        r = client.post('/api/payments/create', headers=_h(_token(client, 'admin', 'admin123')),
                        json={'amount': 100, 'country_code': 'MX', 'emp_id': 999})
        assert r.status_code == 200, r.get_data(as_text=True)
    finally:
        webhooks._create_stripe_session = original_stripe
        webhooks.STRIPE_SECRET_KEY = original_key

    assert capturado.get('emp_id') == '1', capturado
