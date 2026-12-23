"""
LAST MILE DELIVERY - Payment Service
Stripe + MercadoPago integration for SaaS subscriptions
"""

import os
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta
from db import query, execute, USE_POSTGRES

# ========================================
# PLAN CONFIGURATION
# ========================================
PLANS = {
    'STARTER': {
        'name': 'Starter',
        'price_mxn': 999,
        'max_usuarios': 5,
        'max_choferes': 10,
        'max_pedidos_mes': 500,
        'features': ['tracking_basico', 'reportes_basicos', 'soporte_email'],
        'stripe_price_id': os.environ.get('STRIPE_PRICE_STARTER', ''),
        'mp_plan_id': os.environ.get('MP_PLAN_STARTER', ''),
    },
    'PRO': {
        'name': 'Pro',
        'price_mxn': 2499,
        'max_usuarios': 15,
        'max_choferes': 30,
        'max_pedidos_mes': 2000,
        'features': ['tracking_basico', 'reportes_avanzados', 'soporte_telefono', 'api_acceso', 'whatsapp_integration'],
        'stripe_price_id': os.environ.get('STRIPE_PRICE_PRO', ''),
        'mp_plan_id': os.environ.get('MP_PLAN_PRO', ''),
    },
    'ENTERPRISE': {
        'name': 'Enterprise',
        'price_mxn': 5999,
        'max_usuarios': 50,
        'max_choferes': 100,
        'max_pedidos_mes': 10000,
        'features': ['tracking_basico', 'reportes_avanzados', 'soporte_dedicado', 'api_acceso', 'whatsapp_integration', 'custom_branding', 'sso', 'sla_garantizado'],
        'stripe_price_id': os.environ.get('STRIPE_PRICE_ENTERPRISE', ''),
        'mp_plan_id': os.environ.get('MP_PLAN_ENTERPRISE', ''),
    }
}


def get_plan_config(plan_name):
    return PLANS.get(plan_name.upper(), PLANS['STARTER'])


# ========================================
# STRIPE SERVICE
# ========================================
class StripeService:
    # Global payment methods per country
    COUNTRY_PAYMENT_METHODS = {
        'MX': ['card', 'oxxo'],
        'BR': ['card'],
        'CO': ['card'],
        'AR': ['card'],
        'CL': ['card'],
        'PE': ['card'],
        'UY': ['card'],
        'EC': ['card'],
        'US': ['card', 'us_bank_account', 'klarna', 'affirm', 'cashapp'],
        'CA': ['card', 'acss_debit'],
        'GB': ['card', 'bacs_debit'],
        'DE': ['card', 'sepa_debit', 'giropay', 'klarna'],
        'FR': ['card', 'sepa_debit', 'klarna'],
        'IT': ['card', 'sepa_debit', 'klarna'],
        'NL': ['card', 'ideal', 'sepa_debit', 'klarna'],
        'ES': ['card', 'sepa_debit'],
        'PT': ['card', 'sepa_debit'],
        'BE': ['card', 'bancontact', 'sepa_debit'],
        'AT': ['card', 'sepa_debit', 'klarna'],
        'JP': ['card', 'konbini'],
        'CN': ['card', 'alipay', 'wechat_pay'],
        'KR': ['card'],
        'IN': ['card', 'upi'],
        'AU': ['card'],
        'SG': ['card'],
        'SA': ['card', 'mada'],
        'AE': ['card'],
    }

    COUNTRY_CURRENCIES = {
        'MX': 'mxn', 'BR': 'brl', 'CO': 'cop', 'AR': 'ars',
        'CL': 'clp', 'PE': 'pen', 'UY': 'uyu', 'EC': 'usd',
        'US': 'usd', 'CA': 'cad', 'GB': 'gbp', 'EU': 'eur',
        'DE': 'eur', 'FR': 'eur', 'IT': 'eur', 'NL': 'eur',
        'ES': 'eur', 'PT': 'eur', 'BE': 'eur', 'AT': 'eur',
        'JP': 'jpy', 'CN': 'cny', 'KR': 'krw', 'IN': 'inr',
        'AU': 'aud', 'SG': 'sgd', 'SA': 'sar', 'AE': 'aed',
    }

    def __init__(self):
        self.secret_key = os.environ.get('STRIPE_SECRET_KEY', '')
        self.webhook_secret = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
        self.enabled = bool(self.secret_key)

    def _headers(self):
        return {
            'Authorization': f'Bearer {self.secret_key}',
            'Content-Type': 'application/json'
        }

    def get_payment_methods_for_country(self, country_code):
        """Get supported payment methods for a country"""
        return self.COUNTRY_PAYMENT_METHODS.get(country_code.upper(), ['card'])

    def get_currency_for_country(self, country_code):
        """Get currency for a country"""
        return self.COUNTRY_CURRENCIES.get(country_code.upper(), 'usd')

    def create_customer(self, empresa):
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        import requests
        resp = requests.post('https://api.stripe.com/v1/customers', headers=self._headers(), data={
            'name': empresa.get('EMP_NOMBRE', ''),
            'email': empresa.get('EMP_EMAIL', ''),
            'metadata[emp_id]': empresa.get('EMP_ID', ''),
        })
        return resp.json()

    def create_subscription(self, customer_id, price_id):
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        import requests
        resp = requests.post('https://api.stripe.com/v1/subscriptions', headers=self._headers(), data={
            'customer': customer_id,
            'items[0][price]': price_id,
            'payment_behavior': 'default_incomplete',
            'expand[]': 'latest_invoice.payment_intent',
        })
        return resp.json()

    def create_checkout_session(self, emp_id, plan_name, success_url, cancel_url, country_code='MX'):
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        import requests
        
        plan = get_plan_config(plan_name)
        payment_methods = self.get_payment_methods_for_country(country_code)
        currency = self.get_currency_for_country(country_code)
        
        data = {
            'mode': 'subscription',
            'line_items[0][price]': plan['stripe_price_id'],
            'line_items[0][quantity]': 1,
            'success_url': success_url,
            'cancel_url': cancel_url,
            'metadata[emp_id]': emp_id,
            'metadata[plan]': plan_name,
            'metadata[country]': country_code,
        }
        
        # Add payment method types
        for i, method in enumerate(payment_methods):
            data[f'payment_method_types[{i}]'] = method
        
        resp = requests.post('https://api.stripe.com/v1/checkout/sessions', headers=self._headers(), data=data)
        return resp.json()

    def cancel_subscription(self, subscription_id):
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        import requests
        resp = requests.delete(f'https://api.stripe.com/v1/subscriptions/{subscription_id}', headers=self._headers())
        return resp.json()

    def verify_webhook(self, payload, sig_header):
        if not self.webhook_secret:
            return False
        try:
            import stripe
            stripe.api_key = self.secret_key
            event = stripe.Webhook.construct_event(payload, sig_header, self.webhook_secret)
            return event
        except Exception:
            return False


# ========================================
# MERCADOPAGO SERVICE
# ========================================
class MercadoPagoService:
    def __init__(self):
        self.access_token = os.environ.get('MP_ACCESS_TOKEN', '')
        self.public_key = os.environ.get('MP_PUBLIC_KEY', '')
        self.webhook_secret = os.environ.get('MP_WEBHOOK_SECRET', '')
        self.enabled = bool(self.access_token)

    def _headers(self):
        return {
            'Authorization': f'Bearer {self.access_token}',
            'Content-Type': 'application/json'
        }

    def create_preference(self, emp_id, plan_name, success_url, failure_url, pending_url):
        if not self.enabled:
            return {'error': 'MercadoPago no configurado'}
        import requests
        plan = get_plan_config(plan_name)
        resp = requests.post('https://api.mercadopago.com/preference', headers=self._headers(), json={
            'items': [{
                'title': f'Last Mile - Plan {plan["name"]}',
                'quantity': 1,
                'unit_price': plan['price_mxn'],
                'currency_id': 'MXN'
            }],
            'payer': {'email': ''},
            'back_urls': {
                'success': success_url,
                'failure': failure_url,
                'pending': pending_url
            },
            'auto_return': 'approved',
            'external_reference': f'emp_{emp_id}_{plan_name}',
            'notification_url': os.environ.get('MP_WEBHOOK_URL', ''),
        })
        return resp.json()

    def get_payment(self, payment_id):
        if not self.enabled:
            return {'error': 'MercadoPago no configurado'}
        import requests
        resp = requests.get(f'https://api.mercadopago.com/v1/payments/{payment_id}', headers=self._headers())
        return resp.json()


# ========================================
# BILLING DATABASE OPERATIONS
# ========================================
def get_empresa_billing(emp_id):
    rows = None
    try:
        rows = query(
            "SELECT EMP_ID, EMP_NOMBRE, EMP_EMAIL, EMP_PLAN, EMP_MAX_USUARIOS, EMP_MAX_CHOFERES, EMP_MAX_PEDIDOS_MES "
            "FROM EMPRESAS WHERE EMP_ID = ?", [emp_id]
        )
    except Exception:
        try:
            rows = query("SELECT EMP_ID, EMP_NOMBRE, EMP_EMAIL FROM EMPRESAS WHERE EMP_ID = ?", [emp_id])
        except Exception:
            return None

    if not rows:
        return None
    empresa = rows[0]
    plan_name = empresa.get('EMP_PLAN', 'STARTER') or 'STARTER'
    plan = get_plan_config(plan_name)
    empresa['plan_config'] = plan

    try:
        suscripciones = query(
            "SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID = ? ORDER BY SUS_FECHA_INICIO DESC LIMIT 5", [emp_id]
        )
    except Exception:
        try:
            suscripciones = query(
                "SELECT * FROM SUSCRIPCIONES WHERE EMP_ID = ? ORDER BY SUS_FECHA_INICIO DESC LIMIT 5", [emp_id]
            )
        except Exception:
            suscripciones = []
    empresa['suscripciones'] = suscripciones

    try:
        pagos = query(
            "SELECT * FROM SAAS_COBROS WHERE EMP_ID = ? ORDER BY COB_FECHA_COBRO DESC LIMIT 10", [emp_id]
        )
    except Exception:
        try:
            pagos = query(
                "SELECT * FROM PAGOS_TRANSACCIONES WHERE EMP_ID = ? ORDER BY TRP_FECHA_REGISTRO DESC LIMIT 10", [emp_id]
            )
        except Exception:
            pagos = []
    empresa['pagos_recientes'] = pagos

    return empresa


def ensure_billing_columns():
    """Add missing billing columns/tables to EMPRESAS if they don't exist."""
    if not USE_POSTGRES:
        return
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_PLAN TEXT DEFAULT 'STARTER'")
    except Exception:
        pass
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_MAX_USUARIOS INTEGER DEFAULT 5")
    except Exception:
        pass
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_MAX_CHOFERES INTEGER DEFAULT 10")
    except Exception:
        pass
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_MAX_PEDIDOS_MES INTEGER DEFAULT 500")
    except Exception:
        pass


def create_suscripcion(emp_id, plan_name, provider, external_id=None):
    plan = get_plan_config(plan_name)
    plan_id = 1
    try:
        rows = query("SELECT PLAN_ID FROM SAAS_PLANES WHERE PLAN_NOMBRE=? AND PLAN_ACTIVO='S'",
                     [plan_name.upper()] if plan_name else [])
        if rows:
            plan_id = rows[0].get('PLAN_ID', 1)
        else:
            rows = query("SELECT PLAN_ID FROM SAAS_PLANES WHERE PLAN_NOMBRE=?", [plan_name])
            if rows:
                plan_id = rows[0].get('PLAN_ID', 1)
    except Exception:
        pass
    prov = (provider or '').upper()
    try:
        if prov == 'MERCADOPAGO':
            execute(
                "INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, "
                "SUS_FECHA_FIN, SUS_FECHA_PROXIMO_COBRO, SUS_METODO_PAGO, SUS_MP_SUBSCRIPTION_ID) "
                "VALUES (?, ?, 'ACTIVA', NOW(), CURRENT_DATE + INTERVAL '30 days', "
                "CURRENT_DATE + INTERVAL '30 days', ?, ?)",
                [emp_id, plan_id, prov, external_id or '']
            )
        else:
            execute(
                "INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, "
                "SUS_FECHA_FIN, SUS_FECHA_PROXIMO_COBRO, SUS_METODO_PAGO, SUS_STRIPE_SUBSCRIPTION_ID) "
                "VALUES (?, ?, 'ACTIVA', NOW(), CURRENT_DATE + INTERVAL '30 days', "
                "CURRENT_DATE + INTERVAL '30 days', ?, ?)",
                [emp_id, plan_id, prov, external_id or '']
            )
    except Exception:
        execute(
            "INSERT INTO SUSCRIPCIONES (EMP_ID, SUS_PLAN, SUS_PRECIO_MXN, SUS_PROVEEDOR, SUS_EXTERNAL_ID, SUS_ESTADO, SUS_FECHA_INICIO) "
            "VALUES (?, ?, ?, ?, ?, 'ACTIVA', NOW())",
            [emp_id, plan_name, plan['price_mxn'], provider, external_id or '']
        )
    execute(
        "UPDATE EMPRESAS SET EMP_PLAN=?, EMP_MAX_USUARIOS=?, EMP_MAX_CHOFERES=?, EMP_MAX_PEDIDOS_MES=? WHERE EMP_ID=?",
        [plan_name, plan['max_usuarios'], plan['max_choferes'], plan['max_pedidos_mes'], emp_id]
    )
    try:
        from billing_service import invalidar_cache_licencia, activar_licencia
        activar_licencia(emp_id)
    except Exception:
        try:
            from billing_service import invalidar_cache_licencia
            invalidar_cache_licencia(emp_id)
        except Exception:
            pass
    return True


def create_pago(emp_id, monto, metodo, referencia=None, notas=None):
    # Vincular el cobro a la suscripcion vigente del tenant (no SUS_ID=0).
    sus_id = 0
    try:
        rows = query("SELECT SUS_ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? "
                     "ORDER BY SUS_ID DESC LIMIT 1", [emp_id])
        if rows:
            sus_id = rows[0].get('SUS_ID', 0)
    except Exception:
        pass
    try:
        execute(
            "INSERT INTO SAAS_COBROS (SUS_ID, EMP_ID, COB_MONTO, COB_CONCEPTO, COB_ESTATUS, COB_METODO_PAGO, COB_REFERENCIA_PAGO, COB_FECHA_COBRO, COB_FECHA_APLICADO) "
            "VALUES (?, ?, ?, ?, 'PAGADO', ?, ?, NOW(), NOW())",
            [sus_id, emp_id, monto, notas or 'Pago SaaS', metodo, referencia or '']
        )
    except Exception:
        execute(
            "INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, TRP_MONTO, TRP_METODO, TRP_NUM_REFERENCIA, TRP_ESTATUS, TRP_NOTAS) "
            "VALUES (?, ?, ?, ?, 'PAGADO', ?)",
            [emp_id, monto, metodo, referencia or '', notas or '']
        )
    return True


def cancel_suscripcion(emp_id):
    try:
        execute(
            "UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='CANCELADA', SUS_FECHA_FIN=NOW() WHERE EMP_ID=? AND SUS_ESTADO='ACTIVA'",
            [emp_id]
        )
    except Exception:
        pass
    try:
        execute(
            "UPDATE SUSCRIPCIONES SET SUS_ESTADO='CANCELADA', SUS_FECHA_FIN=NOW() WHERE EMP_ID=? AND SUS_ESTADO='ACTIVA'",
            [emp_id]
        )
    except Exception:
        pass
    execute(
        "UPDATE EMPRESAS SET EMP_PLAN='STARTER', EMP_MAX_USUARIOS=5, EMP_MAX_CHOFERES=10, EMP_MAX_PEDIDOS_MES=500 WHERE EMP_ID=?",
        [emp_id]
    )
    try:
        from billing_service import invalidar_cache_licencia
        invalidar_cache_licencia(emp_id)
    except Exception:
        pass
    return True


def get_suscripcion_activa(emp_id):
    try:
        rows = query(
            "SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID = ? AND SUS_ESTADO = 'ACTIVA' ORDER BY SUS_FECHA_INICIO DESC LIMIT 1",
            [emp_id]
        )
        if rows:
            return rows[0]
    except Exception:
        pass
    try:
        rows = query(
            "SELECT * FROM SUSCRIPCIONES WHERE EMP_ID = ? AND SUS_ESTADO = 'ACTIVA' ORDER BY SUS_FECHA_INICIO DESC LIMIT 1",
            [emp_id]
        )
        return rows[0] if rows else None
    except Exception:
        return None


def get_billing_stats(emp_id):
    pagos = None
    try:
        pagos = query(
            "SELECT COUNT(*) as total_pagos, SUM(COB_MONTO) as monto_total, "
            "SUM(CASE WHEN COB_ESTATUS IN ('PAGADO','COMPLETADO') THEN COB_MONTO ELSE 0 END) as monto_completado "
            "FROM SAAS_COBROS WHERE EMP_ID = ?", [emp_id]
        )
    except Exception:
        try:
            pagos = query(
                "SELECT COUNT(*) as total_pagos, SUM(TRP_MONTO) as monto_total, "
                "SUM(CASE WHEN TRP_ESTATUS='COMPLETADO' THEN TRP_MONTO ELSE 0 END) as monto_completado "
                "FROM PAGOS_TRANSACCIONES WHERE EMP_ID = ?", [emp_id]
            )
        except Exception:
            pass

    suscripcion = get_suscripcion_activa(emp_id)

    plan_name = 'STARTER'
    try:
        empresa = query("SELECT EMP_PLAN FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        if empresa and empresa[0].get('EMP_PLAN'):
            plan_name = empresa[0]['EMP_PLAN']
    except Exception:
        pass

    plan = get_plan_config(plan_name)

    total_pagos = 0
    monto_total = 0
    monto_completado = 0
    if pagos and len(pagos) > 0:
        total_pagos = pagos[0].get('total_pagos', 0) or 0
        monto_total = float(pagos[0].get('monto_total', 0) or 0)
        monto_completado = float(pagos[0].get('monto_completado', 0) or 0)

    # Real usage counts
    pedidos_usados = 0
    choferes_count = 0
    usuarios_count = 0
    try:
        r = query("SELECT COUNT(*) as total FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '30 days'", [emp_id])
        if r: pedidos_usados = r[0].get('TOTAL', 0) or 0
    except Exception: pass
    try:
        r = query("SELECT COUNT(*) as total FROM CHOFERES WHERE EMP_ID=?", [emp_id])
        if r: choferes_count = r[0].get('TOTAL', 0) or 0
    except Exception: pass
    try:
        r = query("SELECT COUNT(*) as total FROM USUARIOS WHERE USU_EMP_ID=?", [emp_id])
        if r: usuarios_count = r[0].get('TOTAL', 0) or 0
    except Exception: pass

    return {
        'plan_actual': plan_name,
        'plan_nombre': plan['name'],
        'precio_mensual': plan['price_mxn'],
        'suscripcion_activa': suscripcion is not None,
        'suscripcion_inicio': str(suscripcion.get('SUS_FECHA_INICIO', '')) if suscripcion else None,
        'total_pagos': total_pagos,
        'monto_total': monto_total,
        'monto_completado': monto_completado,
        'limite_usuarios': plan['max_usuarios'],
        'limite_choferes': plan['max_choferes'],
        'limite_pedidos_mes': plan['max_pedidos_mes'],
        'pedidos_usados': pedidos_usados,
        'choferes': choferes_count,
        'usuarios': usuarios_count,
    }


stripe_service = StripeService()
mp_service = MercadoPagoService()


# ========================================
# COBRO DE PEDIDOS: OXXO y SPEI con Stripe (PaymentIntents)
# ========================================
# La referencia la genera Stripe (no la plataforma) y el pago se confirma SOLO
# por webhook firmado (payment_intent.succeeded) -> procesar_evento_stripe_pedido().
import logging as _logging

_pay_logger = _logging.getLogger('lastmile.pagos')

OXXO_MONTO_MIN = 10.0       # limites de Stripe para OXXO (MXN)
OXXO_MONTO_MAX = 10000.0
OXXO_DIAS_VIGENCIA = 3
METODOS_PEDIDO_STRIPE = ('OXXO', 'SPEI')


class PagoPedidoError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def _ahora_txt():
    return datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')


def stripe_pedidos_habilitado():
    return bool(stripe_service.secret_key)


def _stripe_sdk():
    import stripe
    stripe.api_key = stripe_service.secret_key
    return stripe


def _attr(obj, *path):
    """Lee obj.a.b.c sobre StripeObject o dict sin reventar si falta algo."""
    cur = obj
    for p in path:
        if cur is None:
            return None
        if isinstance(cur, dict):
            cur = cur.get(p)
        else:
            cur = getattr(cur, p, None)
    return cur


def metodos_pago_pedido(emp_id, ped_id):
    """Metodos con que se puede cobrar un pedido y si estan operativos."""
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    rows = query("SELECT PED_ID, PED_COSTO_TOTAL, PED_FORMA_PAGO, PED_PAGO_ESTATUS FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?",
                 [ped_id, emp_id])
    if not rows:
        return None
    ped = rows[0]
    monto = float(ped.get('PED_COSTO_TOTAL') or 0)
    stripe_ok = stripe_pedidos_habilitado()
    oxxo_ok = stripe_ok and OXXO_MONTO_MIN <= monto <= OXXO_MONTO_MAX
    metodos = [
        {'metodo': 'EFECTIVO', 'nombre': 'Efectivo contra entrega', 'disponible': True, 'proveedor': None},
        {'metodo': 'TARJETA', 'nombre': 'Tarjeta (Stripe)', 'disponible': stripe_ok, 'proveedor': 'stripe'},
        {'metodo': 'MERCADOPAGO', 'nombre': 'Mercado Pago', 'disponible': mp_service.enabled, 'proveedor': 'mercadopago'},
        {'metodo': 'OXXO', 'nombre': 'Pago en OXXO (referencia)', 'disponible': oxxo_ok, 'proveedor': 'stripe',
         'endpoint': f'/api/pedidos/{ped_id}/pago/oxxo',
         'motivo': None if oxxo_ok else ('Stripe no configurado' if not stripe_ok else
                                         f'OXXO acepta de ${OXXO_MONTO_MIN:,.0f} a ${OXXO_MONTO_MAX:,.0f} MXN')},
        {'metodo': 'SPEI', 'nombre': 'Transferencia SPEI (CLABE)', 'disponible': stripe_ok, 'proveedor': 'stripe',
         'endpoint': f'/api/pedidos/{ped_id}/pago/spei',
         'motivo': None if stripe_ok else 'Stripe no configurado'},
    ]
    pendientes = query("SELECT TRP_ID, TRP_METODO, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_ESTATUS, TRP_DATOS FROM PAGOS_TRANSACCIONES "
                       "WHERE EMP_ID=? AND PED_ID=? ORDER BY TRP_ID DESC LIMIT 10", [emp_id, ped_id])
    for p in pendientes:
        try:
            p['TRP_DATOS'] = json.loads(p.get('TRP_DATOS') or '{}')
        except Exception:
            p['TRP_DATOS'] = {}
    return {'ped_id': ped_id, 'monto': monto, 'moneda': 'MXN', 'pago_estatus': ped.get('PED_PAGO_ESTATUS'),
            'metodos': metodos, 'transacciones': pendientes}


def _referencia_vigente(emp_id, ped_id, metodo, cents):
    rows = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? AND PED_ID=? AND TRP_METODO=? AND TRP_ESTATUS='PENDIENTE' "
                 "AND TRP_PROVEEDOR='STRIPE' ORDER BY TRP_ID DESC LIMIT 1", [emp_id, ped_id, metodo])
    if not rows:
        return None
    r = rows[0]
    try:
        datos = json.loads(r.get('TRP_DATOS') or '{}')
    except Exception:
        datos = {}
    if int(round(float(r.get('TRP_MONTO') or 0) * 100)) != cents:
        return None  # cambio el monto del pedido: se genera otra
    expira = datos.get('expira')
    if expira and int(expira) < int(time.time()):
        return None
    return r, datos


def crear_pago_pedido(emp_id, ped_id, metodo, nombre=None, email=None):
    """Genera (o reutiliza si sigue vigente) la referencia OXXO o la CLABE SPEI
    de un pedido con un PaymentIntent de Stripe. Devuelve dict para el cliente."""
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    metodo = (metodo or '').upper()
    if metodo not in METODOS_PEDIDO_STRIPE:
        raise PagoPedidoError('Metodo no soportado (OXXO o SPEI)')
    rows = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not rows:
        raise PagoPedidoError('Pedido no encontrado', 404)
    ped = rows[0]
    if (ped.get('PED_ESTADO') or '').upper() in ('CANCELADO', 'CANCELADA'):
        raise PagoPedidoError('El pedido esta cancelado', 409)
    pagado = query("SELECT TRP_ID FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? AND PED_ID=? AND TRP_ESTATUS='PAGADO'", [emp_id, ped_id])
    if pagado or ((ped.get('PED_PAGO_ESTATUS') or '').upper() in ('PAGADO', 'COBRADO') and ped.get('PED_PAGO_FECHA')):
        raise PagoPedidoError('El pedido ya esta pagado', 409)
    monto = round(float(ped.get('PED_COSTO_TOTAL') or 0), 2)
    if monto <= 0:
        raise PagoPedidoError('El pedido no tiene monto a cobrar')
    if metodo == 'OXXO' and not (OXXO_MONTO_MIN <= monto <= OXXO_MONTO_MAX):
        raise PagoPedidoError(f'OXXO acepta pagos de ${OXXO_MONTO_MIN:,.0f} a ${OXXO_MONTO_MAX:,.0f} MXN; usa SPEI o tarjeta')
    cents = int(round(monto * 100))

    vigente = _referencia_vigente(emp_id, ped_id, metodo, cents)
    if vigente:
        r, datos = vigente
        return {'success': True, 'reutilizada': True, 'trp_id': r['TRP_ID'], 'metodo': metodo, 'monto': monto,
                'referencia': r.get('TRP_NUM_REFERENCIA'), 'payment_intent': r.get('TRP_PROVEEDOR_ID'), **datos}

    if not stripe_pedidos_habilitado():
        raise PagoPedidoError('Stripe no esta configurado: no se puede generar la referencia de pago', 503)
    nombre = (nombre or ped.get('PED_CLIENTE_NOMBRE') or '').strip()
    email = (email or ped.get('PED_CLIENTE_EMAIL') or '').strip()
    if not nombre or not email or '@' not in email:
        raise PagoPedidoError('Para generar la referencia se requieren nombre y correo del cliente del pedido')

    previas = query("SELECT COUNT(*) AS N FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? AND PED_ID=? AND TRP_METODO=?",
                    [emp_id, ped_id, metodo])
    n_prev = int((previas[0].get('N') if previas else 0) or 0)
    idem = f'lm-ped-{emp_id}-{ped_id}-{metodo}-{cents}-{n_prev}'
    metadata = {'lastmile_tipo': 'PEDIDO', 'emp_id': str(emp_id), 'ped_id': str(ped_id), 'metodo': metodo}
    descripcion = f'Pedido {ped.get("PED_NUMERO") or ped_id}'
    stripe = _stripe_sdk()
    try:
        if metodo == 'OXXO':
            pi = stripe.PaymentIntent.create(
                amount=cents, currency='mxn', payment_method_types=['oxxo'],
                payment_method_data={'type': 'oxxo', 'billing_details': {'name': nombre, 'email': email}},
                payment_method_options={'oxxo': {'expires_after_days': OXXO_DIAS_VIGENCIA}},
                confirm=True, description=descripcion, metadata=metadata, idempotency_key=idem)
            det = _attr(pi, 'next_action', 'oxxo_display_details') or {}
            referencia = _attr(det, 'number')
            datos = {'tipo': 'OXXO', 'referencia': referencia, 'voucher_url': _attr(det, 'hosted_voucher_url'),
                     'expira': _attr(det, 'expires_after')}
        else:
            cus = stripe.Customer.create(name=nombre, email=email, metadata={'emp_id': str(emp_id), 'ped_id': str(ped_id)},
                                         idempotency_key=idem + '-cus')
            pi = stripe.PaymentIntent.create(
                amount=cents, currency='mxn', customer=_attr(cus, 'id'),
                payment_method_types=['customer_balance'],
                payment_method_data={'type': 'customer_balance'},
                payment_method_options={'customer_balance': {
                    'funding_type': 'bank_transfer', 'bank_transfer': {'type': 'mx_bank_transfer'}}},
                confirm=True, description=descripcion, metadata=metadata, idempotency_key=idem)
            ins = _attr(pi, 'next_action', 'display_bank_transfer_instructions') or {}
            clabe = banco = None
            for fa in (_attr(ins, 'financial_addresses') or []):
                spei = _attr(fa, 'spei')
                if spei:
                    clabe, banco = _attr(spei, 'clabe'), _attr(spei, 'bank_name')
                    break
            referencia = _attr(ins, 'reference') or clabe
            datos = {'tipo': 'SPEI', 'clabe': clabe, 'banco': banco, 'referencia': referencia,
                     'instrucciones_url': _attr(ins, 'hosted_instructions_url'),
                     'monto_pendiente': (_attr(ins, 'amount_remaining') or cents) / 100}
    except Exception as e:
        msg = getattr(e, 'user_message', None) or 'Stripe no pudo generar la referencia de pago'
        _pay_logger.error(f'[PAGOS] Stripe {metodo} ped={ped_id} emp={emp_id}: {e}')
        raise PagoPedidoError(msg, 502)
    pi_id = _attr(pi, 'id')
    if not referencia:
        _pay_logger.error(f'[PAGOS] Stripe {metodo} sin instrucciones de pago: {pi_id}')
        raise PagoPedidoError('Stripe no devolvio las instrucciones de pago', 502)
    execute("INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, PED_ID, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_MONEDA, TRP_METODO, "
            "TRP_ESTATUS, TRP_PROVEEDOR, TRP_PROVEEDOR_ID, TRP_DATOS, TRP_NOTAS) "
            "VALUES (?, ?, ?, ?, 'MXN', ?, 'PENDIENTE', 'STRIPE', ?, ?, ?)",
            [emp_id, ped_id, str(referencia), monto, metodo, pi_id, json.dumps(datos), descripcion])
    execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='PENDIENTE' WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    trp = query("SELECT TRP_ID FROM PAGOS_TRANSACCIONES WHERE TRP_PROVEEDOR_ID=? AND EMP_ID=? ORDER BY TRP_ID DESC LIMIT 1",
                [pi_id, emp_id])
    return {'success': True, 'reutilizada': False, 'trp_id': trp[0]['TRP_ID'] if trp else None, 'metodo': metodo,
            'monto': monto, 'payment_intent': pi_id, **datos}


def _marcar_trp_pagado(trp, proveedor, proveedor_id, monto=None):
    """Marca el pago como PAGADO y CONCILIADO con el id del proveedor y paga el pedido."""
    if (trp.get('TRP_ESTATUS') or '') == 'PAGADO' and (trp.get('TRP_CONCILIADO') or 'N') == 'S':
        return {'success': True, 'trp_id': trp['TRP_ID'], 'ya_procesado': True}
    esperado = float(trp.get('TRP_MONTO') or 0)
    if monto is not None and float(monto) + 0.005 < esperado:
        execute("UPDATE PAGOS_TRANSACCIONES SET TRP_ESTATUS='PARCIAL', TRP_NOTAS=? WHERE TRP_ID=? AND EMP_ID=?",
                [f'Recibido {float(monto):.2f} de {esperado:.2f} ({proveedor}:{proveedor_id})', trp['TRP_ID'], trp['EMP_ID']])
        return {'success': False, 'trp_id': trp['TRP_ID'], 'parcial': True}
    ahora = _ahora_txt()
    execute("UPDATE PAGOS_TRANSACCIONES SET TRP_ESTATUS='PAGADO', TRP_FECHA_PAGO=?, TRP_CONCILIADO='S', "
            "TRP_FECHA_CONCILIACION=?, TRP_CONCILIADO_POR=?, TRP_PROVEEDOR=COALESCE(TRP_PROVEEDOR, ?), "
            "TRP_PROVEEDOR_ID=COALESCE(TRP_PROVEEDOR_ID, ?) WHERE TRP_ID=? AND EMP_ID=?",
            [ahora, ahora, f'{proveedor}:{proveedor_id}', proveedor, proveedor_id, trp['TRP_ID'], trp['EMP_ID']])
    if trp.get('PED_ID'):
        execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='PAGADO', PED_PAGO_FECHA=NOW() WHERE PED_ID=? AND EMP_ID=?",
                [trp['PED_ID'], trp['EMP_ID']])
    return {'success': True, 'trp_id': trp['TRP_ID'], 'ped_id': trp.get('PED_ID')}


def marcar_pago_confirmado_proveedor(proveedor, proveedor_id, monto=None, emp_id=None):
    """Para webhooks verificados (Stripe/Mercado Pago): busca el pago por el id
    del proveedor (o la referencia) y lo deja PAGADO + conciliado automatico.
    Enganche de una linea en webhooks.py (PR #39) para pagos de Mercado Pago."""
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    if not proveedor_id:
        return None
    sql = "SELECT * FROM PAGOS_TRANSACCIONES WHERE (TRP_PROVEEDOR_ID=? OR TRP_NUM_REFERENCIA=?)"
    params = [str(proveedor_id), str(proveedor_id)]
    if emp_id:
        sql += " AND EMP_ID=?"
        params.append(int(emp_id))
    rows = query(sql + " ORDER BY TRP_ID DESC LIMIT 1", params)
    if not rows:
        return None
    return _marcar_trp_pagado(rows[0], proveedor.upper(), str(proveedor_id), monto)


def procesar_evento_stripe_pedido(event):
    """Manejo de payment_intent.* para cobros de pedidos (OXXO/SPEI/tarjeta).
    Se llama SOLO con eventos cuya firma ya verifico el webhook. Ignora los
    PaymentIntents que no son de pedidos (p. ej. los de suscripciones)."""
    from finanzas_schema import ensure_finanzas_schema
    etype = _attr(event, 'type') or ''
    if not etype.startswith('payment_intent.'):
        return None
    obj = _attr(event, 'data', 'object') or {}
    pi_id = _attr(obj, 'id')
    md = _attr(obj, 'metadata') or {}
    md_tipo = _attr(md, 'lastmile_tipo')
    ensure_finanzas_schema()
    rows = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE TRP_PROVEEDOR_ID=? OR TRP_NUM_REFERENCIA=? ORDER BY TRP_ID DESC LIMIT 1",
                 [pi_id, pi_id]) if pi_id else []
    if not rows:
        if md_tipo != 'PEDIDO':
            return None
        try:
            emp_id, ped_id = int(_attr(md, 'emp_id')), int(_attr(md, 'ped_id'))
        except (TypeError, ValueError):
            return None
        if not query("SELECT PED_ID FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id]):
            _pay_logger.warning(f'[PAGOS] PI {pi_id} apunta a pedido inexistente emp={emp_id} ped={ped_id}')
            return None
        execute("INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, PED_ID, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_MONEDA, TRP_METODO, "
                "TRP_ESTATUS, TRP_PROVEEDOR, TRP_PROVEEDOR_ID) VALUES (?, ?, ?, ?, 'MXN', ?, 'PENDIENTE', 'STRIPE', ?)",
                [emp_id, ped_id, pi_id, (_attr(obj, 'amount') or 0) / 100, _attr(md, 'metodo') or 'TARJETA', pi_id])
        rows = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE TRP_PROVEEDOR_ID=? ORDER BY TRP_ID DESC LIMIT 1", [pi_id])
    trp = rows[0]
    if etype == 'payment_intent.succeeded':
        if (_attr(obj, 'currency') or 'mxn').lower() != (trp.get('TRP_MONEDA') or 'MXN').lower():
            _pay_logger.error(f'[PAGOS] PI {pi_id} moneda distinta a la del pago {trp["TRP_ID"]}')
            return {'success': False, 'error': 'moneda'}
        monto = (_attr(obj, 'amount_received') or _attr(obj, 'amount') or 0) / 100
        return _marcar_trp_pagado(trp, 'STRIPE', pi_id, monto)
    if etype in ('payment_intent.payment_failed', 'payment_intent.canceled'):
        if (trp.get('TRP_ESTATUS') or '') != 'PAGADO':
            nuevo = 'FALLIDO' if etype.endswith('failed') else 'CANCELADO'
            execute("UPDATE PAGOS_TRANSACCIONES SET TRP_ESTATUS=? WHERE TRP_ID=? AND EMP_ID=?", [nuevo, trp['TRP_ID'], trp['EMP_ID']])
            return {'success': True, 'trp_id': trp['TRP_ID'], 'estatus': nuevo}
    return {'success': True, 'trp_id': trp['TRP_ID'], 'ignorado': etype}
