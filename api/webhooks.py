"""Webhook + Payment endpoints for Stripe and MercadoPago multi-country payments."""
from flask import Blueprint, request, jsonify, g
from db import query, execute
from auth import requiere_rol
import os
import json
import logging

webhook_bp = Blueprint('webhooks', __name__)
wh_logger = logging.getLogger('lastmile.webhooks')

STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
MP_ACCESS_TOKEN = os.environ.get('MP_ACCESS_TOKEN', '')


# ========================================
# PROPIEDAD DEL PAGO (anti cross-tenant)
# ========================================
# Los endpoints /api/payments/* mueven dinero real. El tenant SIEMPRE sale del
# token verificado y el pago debe constar como de ese tenant antes de tocarlo.

def _emp_id_actual():
    """Tenant de la request, derivado del token. Nunca del body."""
    return getattr(g, 'emp_id', None)


def _es_superadmin():
    return getattr(g, 'rol', None) == 'superadmin'


def _as_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _registrar_pago(emp_id, referencia, monto, moneda, metodo, ped_id=None, notas=None):
    """Deja constancia local del pago para poder validar su propiedad despues."""
    if not emp_id or not referencia:
        return
    try:
        execute(
            "INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, PED_ID, TRP_NUM_REFERENCIA, TRP_MONTO, "
            "TRP_MONEDA, TRP_METODO, TRP_ESTATUS, TRP_NOTAS) VALUES (?, ?, ?, ?, ?, ?, 'PENDIENTE', ?)",
            [int(emp_id), _as_int(ped_id), str(referencia), float(monto or 0),
             (moneda or 'MXN').upper(), metodo or '', str(notas or '')[:500]],
        )
    except Exception as e:
        wh_logger.warning(f'No se pudo registrar el pago {referencia}: {e}')


def _emp_id_en_proveedor(provider, payment_id):
    """emp_id de la metadata del proveedor, o None si no se puede leer."""
    try:
        if provider == 'stripe' and STRIPE_SECRET_KEY:
            import stripe
            stripe.api_key = STRIPE_SECRET_KEY
            pi = stripe.PaymentIntent.retrieve(payment_id)
            meta = dict(pi.get('metadata') or {})
            return str(meta.get('emp_id') or '') or None
        if provider == 'mercadopago' and MP_ACCESS_TOKEN:
            import requests as _req
            r = _req.get(
                f'https://api.mercadopago.com/v1/payments/{payment_id}',
                headers={'Authorization': f'Bearer {MP_ACCESS_TOKEN}'}, timeout=15,
            )
            if r.status_code == 200:
                meta = r.json().get('metadata') or {}
                return str(meta.get('emp_id') or '') or None
    except Exception as e:
        wh_logger.warning(f'No se pudo leer la metadata de {provider}/{payment_id}: {e}')
    return None


def _pago_es_del_tenant(provider, payment_id, emp_id):
    """Fail-closed: solo True si el pago consta como de este tenant."""
    if not emp_id or not payment_id:
        return False
    try:
        rows = query(
            "SELECT TRP_ID FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? AND TRP_NUM_REFERENCIA=?",
            [int(emp_id), str(payment_id)],
        )
        if rows:
            return True
    except Exception as e:
        wh_logger.warning(f'No se pudo verificar la propiedad de {payment_id}: {e}')
        return False
    # Pagos anteriores al registro local: se compara contra la metadata del proveedor.
    return _emp_id_en_proveedor(provider, payment_id) == str(emp_id)


def _audita_reembolso(provider, payment_id, amount, refund_id):
    """Un reembolso mueve dinero: queda en el log y en AUDIT_LOG."""
    detalle = f'provider={provider} payment_id={payment_id} amount={amount} refund_id={refund_id}'
    try:
        from server import log_audit
        log_audit('payment_refund', detalle, tabla='PAGOS_TRANSACCIONES')
    except Exception as e:
        wh_logger.warning(f'No se pudo auditar el reembolso: {e}')
    try:
        execute(
            "UPDATE PAGOS_TRANSACCIONES SET TRP_ESTATUS='REEMBOLSADO', "
            "TRP_NOTAS=COALESCE(TRP_NOTAS,'') || ? WHERE TRP_NUM_REFERENCIA=? AND EMP_ID=?",
            [f' | reembolso {refund_id}', str(payment_id), int(_emp_id_actual() or 0)],
        )
    except Exception as e:
        wh_logger.warning(f'No se pudo marcar el pago como reembolsado: {e}')


def _valida_acceso_a_pago(provider, payment_id, accion):
    """(None, None) si puede operar; si no, (respuesta, codigo)."""
    if provider not in ('stripe', 'mercadopago'):
        return jsonify({'success': False, 'error': 'Unknown provider'}), 400
    if not payment_id:
        return jsonify({'success': False, 'error': 'payment_id requerido'}), 400
    emp_id = _emp_id_actual()
    if _es_superadmin():
        wh_logger.info(f'{accion}: superadmin sobre {provider}/{payment_id}')
        return None, None
    if not _pago_es_del_tenant(provider, payment_id, emp_id):
        wh_logger.warning(f'{accion} BLOQUEADO: emp={emp_id} no es dueno de {provider}/{payment_id}')
        return jsonify({'success': False, 'error': 'El pago no pertenece a esta empresa'}), 403
    return None, None


# ========================================
# WEBHOOKS
# ========================================

@webhook_bp.route('/api/webhooks/stripe', methods=['POST'])
def stripe_webhook():
    payload = request.get_data(as_text=True)
    sig = request.headers.get('Stripe-Signature', '')
    if STRIPE_WEBHOOK_SECRET and sig:
        try:
            import stripe as _s
            _s.api_key = STRIPE_SECRET_KEY
            ev = _s.Webhook.construct_event(payload, sig, STRIPE_WEBHOOK_SECRET)
            _handle_stripe_event(ev)
        except Exception as e:
            wh_logger.warning(f'Stripe wh err: {e}')
            return jsonify({'error': 'Webhook processing failed'}), 400
    elif STRIPE_WEBHOOK_SECRET and not sig:
        return jsonify({'error': 'Missing Stripe-Signature header'}), 400
    else:
        try:
            ev = json.loads(payload)
            wh_logger.info(f'Stripe raw: {ev.get("type", "?")}')
        except Exception:
            return jsonify({'error': 'bad payload'}), 400
    return jsonify({'received': True})


def _handle_stripe_event(ev):
    etype = ev.get('type', '')
    obj = ev.get('data', {}).get('object', {})
    wh_logger.info(f'Stripe event: {etype}')
    if etype == 'checkout.session.completed':
        oid = obj.get('metadata', {}).get('order_id', '')
        total = (obj.get('amount_total') or 0) / 100
        currency = (obj.get('currency') or 'mxn').upper()
        # El reembolso se pide contra el payment_intent: se deja como referencia
        # del registro local para que la validacion de propiedad lo encuentre.
        pi_id = obj.get('payment_intent') or ''
        if pi_id and obj.get('id'):
            try:
                execute(
                    "UPDATE PAGOS_TRANSACCIONES SET TRP_NUM_REFERENCIA=?, TRP_ESTATUS='PAGADO' "
                    "WHERE TRP_NUM_REFERENCIA=?",
                    [str(pi_id), str(obj.get('id'))],
                )
            except Exception as e:
                wh_logger.warning(f'No se pudo actualizar la referencia del pago: {e}')
        if oid:
            try:
                execute("UPDATE PEDIDOS SET PED_ESTADO='PAGADA', PED_MONEDA=?, PED_COSTO_TOTAL=?, PED_PAGO_ESTATUS='PAGADO', PED_PAGO_FECHA=NOW() WHERE PED_ID=?", [currency, total, int(oid)])
            except Exception:
                pass
        wh_logger.info(f'Stripe checkout OK: order={oid} {total} {currency}')
    elif etype == 'payment_intent.succeeded':
        wh_logger.info(f'Stripe PI succeeded: {obj.get("id", "")}')
    elif etype == 'payment_intent.payment_failed':
        wh_logger.warning(f'Stripe PI failed: {obj.get("id", "")}')
    elif etype == 'charge.refunded':
        wh_logger.info(f'Stripe refund: {obj.get("id", "")}')


@webhook_bp.route('/api/webhooks/mercadopago', methods=['POST'])
def mercadopago_webhook():
    data = request.get_json(silent=True) or {}
    action = data.get('action', '')
    resource = data.get('resource', '')
    wh_logger.info(f'MP webhook: action={action} resource={resource}')
    if action in ('payment.created', 'payment.updated') and resource and MP_ACCESS_TOKEN:
        try:
            import requests
            pid = resource.split('/')[-1] if '/' in resource else resource
            r = requests.get(
                f'https://api.mercadopago.com/v1/payments/{pid}',
                headers={'Authorization': f'Bearer {MP_ACCESS_TOKEN}'},
                timeout=15,
            )
            if r.status_code == 200:
                pay = r.json()
                status = pay.get('status', '')
                oid = pay.get('external_reference', '')
                amount = pay.get('transaction_amount', 0)
                curr = pay.get('currency_id', 'MXN')
                wh_logger.info(f'MP payment: id={pid} status={status} order={oid} {amount} {curr}')
                if status == 'approved' and oid:
                    from db import execute
                    try:
                        execute("UPDATE PEDIDOS SET PED_ESTADO='PAGADA', PED_MONEDA=?, PED_COSTO_TOTAL=?, PED_PAGO_ESTATUS='PAGADO', PED_PAGO_FECHA=NOW() WHERE PED_ID=?", [curr, amount, int(oid)])
                    except Exception:
                        pass
        except Exception as e:
            wh_logger.error(f'MP webhook fetch err: {e}')
    return jsonify({'received': True})


# ========================================
# PAYMENT ENDPOINTS
# ========================================

COUNTRY_CURRENCIES = {
    'MX': 'mxn', 'BR': 'brl', 'CO': 'cop', 'AR': 'ars',
    'CL': 'clp', 'PE': 'pen', 'UY': 'uyu', 'EC': 'usd',
    'US': 'usd', 'CA': 'cad', 'GB': 'gbp', 'EU': 'eur',
    'DE': 'eur', 'FR': 'eur', 'IT': 'eur', 'NL': 'eur',
    'ES': 'eur', 'PT': 'eur', 'BE': 'eur', 'AT': 'eur',
    'IE': 'eur', 'JP': 'jpy', 'CN': 'cny', 'KR': 'krw',
    'IN': 'inr', 'AU': 'aud', 'SG': 'sgd', 'HK': 'hkd',
    'SA': 'sar', 'AE': 'aed',
}

COUNTRY_PAYMENT_METHODS = {
    'MX': {'stripe': ['card', 'oxxo'], 'mercadopago': ['visa', 'mastercard', 'oxxo']},
    'BR': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'pix', 'boleto']},
    'CO': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'pse', 'nequi']},
    'AR': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'mercadopago_account', 'rapipago']},
    'CL': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'webpay']},
    'PE': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'yape', 'plin']},
    'UY': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'mercadopago_account']},
    'EC': {'stripe': ['card'], 'mercadopago': ['visa', 'mastercard', 'pichincha']},
    'US': {'stripe': ['card', 'us_bank_account', 'klarna', 'affirm', 'cashapp'], 'mercadopago': []},
    'CA': {'stripe': ['card', 'acss_debit'], 'mercadopago': []},
    'GB': {'stripe': ['card', 'bacs_debit'], 'mercadopago': []},
    'DE': {'stripe': ['card', 'sepa_debit', 'giropay', 'klarna'], 'mercadopago': []},
    'FR': {'stripe': ['card', 'sepa_debit', 'klarna'], 'mercadopago': []},
    'IT': {'stripe': ['card', 'sepa_debit', 'klarna'], 'mercadopago': []},
    'NL': {'stripe': ['card', 'ideal', 'sepa_debit', 'klarna'], 'mercadopago': []},
    'ES': {'stripe': ['card', 'sepa_debit'], 'mercadopago': []},
    'PT': {'stripe': ['card', 'sepa_debit'], 'mercadopago': []},
    'BE': {'stripe': ['card', 'bancontact', 'sepa_debit'], 'mercadopago': []},
    'AT': {'stripe': ['card', 'sepa_debit', 'klarna'], 'mercadopago': []},
    'IE': {'stripe': ['card', 'sepa_debit'], 'mercadopago': []},
    'JP': {'stripe': ['card', 'konbini', 'customer_balance'], 'mercadopago': []},
    'CN': {'stripe': ['card', 'alipay', 'wechat_pay'], 'mercadopago': []},
    'KR': {'stripe': ['card'], 'mercadopago': []},
    'IN': {'stripe': ['card', 'upi', 'netbanking'], 'mercadopago': []},
    'AU': {'stripe': ['card', 'au_becs_debit'], 'mercadopago': []},
    'SG': {'stripe': ['card', 'paynow'], 'mercadopago': []},
    'HK': {'stripe': ['card', 'fps'], 'mercadopago': []},
    'SA': {'stripe': ['card', 'mada'], 'mercadopago': []},
    'AE': {'stripe': ['card'], 'mercadopago': []},
}


@webhook_bp.route('/api/payments/create', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def create_payment():
    try:
        data = request.get_json() or {}
        country = data.get('country_code', 'MX').upper()
        method = data.get('payment_method', 'TARJETA').upper()
        try:
            amount = float(data.get('amount', 0))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'amount invalido'}), 400
        if amount <= 0:
            return jsonify({'success': False, 'error': 'amount debe ser mayor a cero'}), 400
        description = data.get('description', 'Delivery payment')
        order_id = data.get('order_id', '')
        # El tenant sale del TOKEN: un emp_id en el body no se mira.
        emp_id = _emp_id_actual() or ''
        currency = COUNTRY_CURRENCIES.get(country, 'mxn')
        metadata = {'order_id': str(order_id), 'emp_id': str(emp_id), 'country': country, 'method': method}

        if method in ('TARJETA', 'OXXO', 'WEBPAY', 'PSE', 'BOLETO') and STRIPE_SECRET_KEY:
            return _create_stripe_session(amount, currency, description, metadata, country, method)
        elif MP_ACCESS_TOKEN:
            if method == 'PIX':
                return _create_mp_pix(amount, currency, description, order_id)
            return _create_mp_preference(amount, currency, description, order_id, metadata)
        return jsonify({'success': False, 'error': 'No payment provider configured'}), 400
    except Exception as e:
        wh_logger.error(f'create_payment err: {e}')
        return jsonify({'success': False, 'error': 'Error processing payment'}), 500


def _create_stripe_session(amount, currency, description, metadata, country, method):
    import stripe
    stripe.api_key = STRIPE_SECRET_KEY
    pm_types = ['card']
    if method == 'OXXO' and country == 'MX':
        pm_types.append('oxxo')
    elif method == 'PSE' and country == 'CO':
        pm_types.append('pse')
    elif method == 'BOLETO' and country == 'BR':
        pm_types.append('boleto')
    session = stripe.checkout.Session.create(
        payment_method_types=pm_types,
        line_items=[{
            'price_data': {
                'currency': currency,
                'product_data': {'name': description},
                'unit_amount': int(amount * 100),
            },
            'quantity': 1,
        }],
        mode='payment',
        metadata=metadata,
    )
    wh_logger.info(f'Stripe session created: {session.id} {amount} {currency}')
    _registrar_pago(metadata.get('emp_id'), getattr(session, 'payment_intent', None) or session.id,
                    amount, currency, method, ped_id=metadata.get('order_id'),
                    notas=f'stripe checkout session {session.id}')
    return jsonify({'success': True, 'provider': 'stripe', 'session_id': session.id, 'url': session.url, 'amount': amount, 'currency': currency})


def _create_mp_preference(amount, currency, description, order_id, metadata):
    import requests as _req
    body = {
        'items': [{'title': description, 'quantity': 1, 'unit_price': float(amount), 'currency_id': currency.upper()}],
        'external_reference': str(order_id),
        'metadata': metadata,
    }
    r = _req.post(
        'https://api.mercadopago.com/checkout/preferences',
        headers={'Authorization': f'Bearer {MP_ACCESS_TOKEN}', 'Content-Type': 'application/json'},
        json=body, timeout=30,
    )
    if r.status_code in (200, 201):
        pref = r.json()
        wh_logger.info(f'MP preference created: {pref["id"]} {amount} {currency}')
        _registrar_pago(metadata.get('emp_id'), pref['id'], amount, currency, 'MERCADOPAGO',
                        ped_id=order_id, notas='mercadopago preference')
        return jsonify({'success': True, 'provider': 'mercadopago', 'preference_id': pref['id'], 'url': pref.get('init_point'), 'amount': amount, 'currency': currency})
    return jsonify({'success': False, 'error': f'MP API error: {r.status_code}'}), 400


def _create_mp_pix(amount, currency, description, order_id):
    import requests as _req
    body = {
        'transaction_amount': float(amount),
        'description': description,
        'payment_method_id': 'pix',
        'external_reference': str(order_id),
    }
    r = _req.post(
        'https://api.mercadopago.com/v1/payments',
        headers={'Authorization': f'Bearer {MP_ACCESS_TOKEN}', 'Content-Type': 'application/json'},
        json=body, timeout=30,
    )
    if r.status_code in (200, 201):
        pay = r.json()
        qr = pay.get('point_of_interaction', {}).get('transaction_data', {}).get('qr_code_base64')
        ticket = pay.get('point_of_interaction', {}).get('transaction_data', {}).get('ticket_url')
        wh_logger.info(f'MP PIX created: {pay["id"]} {amount} {currency}')
        _registrar_pago(_emp_id_actual(), pay['id'], amount, currency, 'PIX',
                        ped_id=order_id, notas='mercadopago pix')
        return jsonify({'success': True, 'provider': 'mercadopago', 'payment_id': pay['id'], 'qr_code': qr, 'ticket_url': ticket, 'amount': amount, 'currency': currency})
    return jsonify({'success': False, 'error': f'MP PIX error: {r.status_code}'}), 400


@webhook_bp.route('/api/payments/status/<provider>/<payment_id>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_payment_status(payment_id, provider):
    err, code = _valida_acceso_a_pago(provider, payment_id, 'consulta de pago')
    if err is not None:
        return err, code
    try:
        if provider == 'stripe' and STRIPE_SECRET_KEY:
            import stripe
            stripe.api_key = STRIPE_SECRET_KEY
            pi = stripe.PaymentIntent.retrieve(payment_id)
            return jsonify({'success': True, 'provider': 'stripe', 'status': pi.status, 'amount': pi.amount / 100, 'currency': pi.currency})
        elif provider == 'mercadopago' and MP_ACCESS_TOKEN:
            import requests as _req
            r = _req.get(f'https://api.mercadopago.com/v1/payments/{payment_id}', headers={'Authorization': f'Bearer {MP_ACCESS_TOKEN}'}, timeout=15)
            if r.status_code == 200:
                pay = r.json()
                return jsonify({'success': True, 'provider': 'mercadopago', 'status': pay.get('status'), 'status_detail': pay.get('status_detail'), 'amount': pay.get('transaction_amount'), 'currency': pay.get('currency_id')})
            return jsonify({'success': False, 'error': f'MP API: {r.status_code}'}), 400
        return jsonify({'success': False, 'error': 'Unknown provider'}), 400
    except Exception as e:
        print(f'[WEBHOOK] payment-status error: {type(e).__name__}: {e}')
        return jsonify({'success': False, 'error': 'Error checking payment status'}), 500


@webhook_bp.route('/api/payments/refund', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def refund_payment():
    data = request.get_json() or {}
    provider = data.get('provider', '')
    payment_id = data.get('payment_id', '')
    amount = data.get('amount')
    if amount is not None:
        try:
            amount = float(amount)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'amount invalido'}), 400
        if amount <= 0:
            return jsonify({'success': False, 'error': 'amount debe ser mayor a cero'}), 400
    err, code = _valida_acceso_a_pago(provider, payment_id, 'reembolso')
    if err is not None:
        return err, code
    try:
        if provider == 'stripe' and STRIPE_SECRET_KEY:
            import stripe
            stripe.api_key = STRIPE_SECRET_KEY
            params = {'payment_intent': payment_id}
            if amount:
                params['amount'] = int(float(amount) * 100)
            ref = stripe.Refund.create(**params)
            wh_logger.info(f'Stripe refund: {ref.id} for {payment_id}')
            _audita_reembolso('stripe', payment_id, amount, ref.id)
            return jsonify({'success': True, 'refund_id': ref.id, 'status': ref.status})
        elif provider == 'mercadopago' and MP_ACCESS_TOKEN:
            import requests as _req
            body = {}
            if amount:
                body['amount'] = float(amount)
            r = _req.post(f'https://api.mercadopago.com/v1/payments/{payment_id}/refunds', headers={'Authorization': f'Bearer {MP_ACCESS_TOKEN}', 'Content-Type': 'application/json'}, json=body, timeout=30)
            if r.status_code in (200, 201):
                ref = r.json()
                wh_logger.info(f'MP refund: {ref.get("id")} for {payment_id}')
                _audita_reembolso('mercadopago', payment_id, amount, ref.get('id'))
                return jsonify({'success': True, 'refund_id': ref.get('id'), 'status': ref.get('status')})
            return jsonify({'success': False, 'error': f'MP API: {r.status_code}'}), 400
        return jsonify({'success': False, 'error': 'Proveedor de pago no configurado'}), 400
    except Exception as e:
        print(f'[WEBHOOK] refund error: {type(e).__name__}: {e}')
        return jsonify({'success': False, 'error': 'Error processing refund'}), 500


@webhook_bp.route('/api/payments/methods/<country_code>', methods=['GET'])
def get_country_payment_methods(country_code):
    cc = country_code.upper()
    methods = COUNTRY_PAYMENT_METHODS.get(cc, {})
    from db import query
    db_methods = query("SELECT PMC_METHOD_CODE, PMC_METHOD_NAME, PMC_PROVIDER FROM PAYMENT_METHODS_COUNTRY WHERE PMC_COUNTRY_CODE=? AND PMC_ACTIVO='S'", [cc])
    return jsonify({'success': True, 'country': cc, 'currency': COUNTRY_CURRENCIES.get(cc, 'usd'), 'stripe_methods': methods.get('stripe', []), 'mercadopago_methods': methods.get('mercadopago', []), 'db_methods': db_methods})


@webhook_bp.route('/api/payments/countries', methods=['GET'])
def payment_countries():
    return jsonify({'success': True, 'data': list(COUNTRY_CURRENCIES.keys())})


@webhook_bp.route('/api/payments/status-summary', methods=['GET'])
def payment_status_summary():
    summary = {
        'stripe': {'configured': bool(STRIPE_SECRET_KEY), 'countries': list(COUNTRY_PAYMENT_METHODS.keys())},
        'mercadopago': {'configured': bool(MP_ACCESS_TOKEN), 'countries': list(COUNTRY_PAYMENT_METHODS.keys())},
    }
    return jsonify({'success': True, 'data': summary})


# ===== MULTI-COUNTRY ANALYTICS =====

@webhook_bp.route('/api/analytics/multi-country', methods=['GET'])
def multi_country_analytics():
    """Analytics multi-pais.

    - Admin/operacion de un tenant: SOLO los numeros de su empresa (su pais
      fiscal, sus documentos, los metodos de pago de su pais, sus pedidos).
    - Superadmin: el agregado global de la plataforma (todos los tenants).
    Antes cualquier usuario autenticado veia el agregado de todos los tenants.
    """
    rol = getattr(g, 'rol', None)
    emp_id = getattr(g, 'emp_id', None)
    if rol not in ('admin', 'operacion', 'superadmin'):
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    try:
        from db import query

        def _n(row, key):
            return row.get(key, row.get(key.upper(), row.get(key.lower(), 0))) or 0

        data = {'countries_supported': list(COUNTRY_CURRENCIES.keys()), 'currencies': dict(COUNTRY_CURRENCIES)}
        if rol == 'superadmin':
            data['scope'] = 'global'
            w_tfc, w_fd, w_ped, params = '', '', '', []
        else:
            data['scope'] = 'tenant'
            w_tfc, w_fd, w_ped, params = ' WHERE EMP_ID=?', ' WHERE EMP_ID=?', ' WHERE EMP_ID=?', [emp_id]
        try:
            rows = query("SELECT TFC_COUNTRY_CODE, COUNT(*) AS CNT FROM TENANT_FISCAL_CONFIG" + w_tfc
                         + " GROUP BY TFC_COUNTRY_CODE", params)
            data['fiscal_configured'] = [{'country': r.get('TFC_COUNTRY_CODE', ''), 'tenants': _n(r, 'CNT')} for r in rows]
        except Exception:
            data['fiscal_configured'] = []
        try:
            rows = query("SELECT FD_COUNTRY_CODE, FD_ESTATUS, COUNT(*) AS CNT FROM FISCAL_DOCUMENTS" + w_fd
                         + " GROUP BY FD_COUNTRY_CODE, FD_ESTATUS", params)
            data['fiscal_documents'] = [{'country': r.get('FD_COUNTRY_CODE', ''), 'status': r.get('FD_ESTATUS', ''), 'count': _n(r, 'CNT')} for r in rows]
        except Exception:
            data['fiscal_documents'] = []
        try:
            if data['scope'] == 'tenant':
                # Catalogo de metodos del pais fiscal del tenant (MX si no lo ha configurado).
                country = (data['fiscal_configured'][0]['country'] if data['fiscal_configured'] else 'MX') or 'MX'
                data['tenant_country'] = country
                rows = query("SELECT PMC_COUNTRY_CODE, COUNT(*) AS CNT FROM PAYMENT_METHODS_COUNTRY WHERE PMC_ACTIVO='S' "
                             "AND PMC_COUNTRY_CODE=? GROUP BY PMC_COUNTRY_CODE", [country])
            else:
                rows = query("SELECT PMC_COUNTRY_CODE, COUNT(*) AS CNT FROM PAYMENT_METHODS_COUNTRY WHERE PMC_ACTIVO='S' "
                             "GROUP BY PMC_COUNTRY_CODE")
            data['payment_methods'] = [{'country': r.get('PMC_COUNTRY_CODE', ''), 'methods': _n(r, 'CNT')} for r in rows]
        except Exception:
            data['payment_methods'] = []
        if data['scope'] == 'global':
            try:
                rows = query("SELECT COUNT(*) AS CNT FROM EMPRESAS")
                data['total_tenants'] = _n(rows[0], 'CNT') if rows else 0
            except Exception:
                data['total_tenants'] = 0
        else:
            data['total_tenants'] = 1  # solo su propia empresa
        try:
            rows = query("SELECT PED_ESTADO, COUNT(*) AS CNT, COALESCE(SUM(PED_COSTO_TOTAL), 0) AS REVENUE FROM PEDIDOS" + w_ped
                         + " GROUP BY PED_ESTADO ORDER BY CNT DESC LIMIT 10", params)
            data['orders_by_status'] = [{'status': r.get('PED_ESTADO', ''), 'orders': _n(r, 'CNT'), 'revenue': float(_n(r, 'REVENUE'))} for r in rows]
        except Exception:
            data['orders_by_status'] = []
        data['total_orders'] = sum(x['orders'] for x in data['orders_by_status'])
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        print(f'[WEBHOOK] analytics error: {type(e).__name__}: {e}')
        return jsonify({'success': False, 'error': 'Error interno del servidor'}), 500
