"""
LAST MILE DELIVERY - Payment Service
Stripe + MercadoPago integration for SaaS subscriptions
"""

import os
from db import query, execute, USE_POSTGRES

# ========================================
# PLAN CONFIGURATION
# ========================================
# Fuente unica: tabla SAAS_PLANES (ver saas_billing). PLANS queda solo como
# vista de compatibilidad con los valores por defecto; get_plan_config() lee
# la tabla editable por el superadmin.
from saas_billing import PLANES_DEFAULT as _PLANES_DEFAULT


def _plan_legacy(codigo, plan):
    return {
        'name': plan['nombre'],
        'price_mxn': plan['precio'],
        'max_usuarios': plan['max_usuarios'],
        'max_choferes': plan['max_choferes'],
        'max_pedidos_mes': plan['max_pedidos_mes'],
        'features': list(plan['features']),
        'stripe_price_id': os.environ.get(f'STRIPE_PRICE_{codigo}', ''),
        'mp_plan_id': os.environ.get(f'MP_PLAN_{codigo}', ''),
    }


PLANS = {codigo: _plan_legacy(codigo, p) for codigo, p in _PLANES_DEFAULT.items()}


def get_plan_config(plan_name):
    """Configuracion del plan leida de SAAS_PLANES (fallback: valores por defecto)."""
    from saas_billing import get_plan
    codigo = (plan_name or 'STARTER').upper()
    plan = get_plan(codigo) or get_plan('STARTER')
    return _plan_legacy(plan['codigo'], plan)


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
        # Solo autenticacion: la API REST de Stripe recibe cuerpos de formulario
        # (requests pone el Content-Type correcto con data=). Antes se mandaba
        # 'application/json' con cuerpo de formulario y Stripe lo rechazaba.
        return {'Authorization': f'Bearer {self.secret_key}'}

    def _sdk(self):
        import stripe
        stripe.api_key = self.secret_key
        return stripe

    def get_payment_methods_for_country(self, country_code):
        """Get supported payment methods for a country"""
        return self.COUNTRY_PAYMENT_METHODS.get(country_code.upper(), ['card'])

    def get_currency_for_country(self, country_code):
        """Get currency for a country"""
        return self.COUNTRY_CURRENCIES.get(country_code.upper(), 'usd')

    def create_customer(self, empresa):
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        try:
            return self._sdk().Customer.create(
                name=empresa.get('EMP_NOMBRE', ''), email=empresa.get('EMP_EMAIL', '') or None,
                metadata={'emp_id': str(empresa.get('EMP_ID', ''))})
        except Exception as e:
            return {'error': str(e)[:200]}

    def create_subscription(self, customer_id, price_id):
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        try:
            return self._sdk().Subscription.create(
                customer=customer_id, items=[{'price': price_id}],
                payment_behavior='default_incomplete', expand=['latest_invoice.payment_intent'])
        except Exception as e:
            return {'error': str(e)[:200]}

    def create_checkout_session(self, emp_id, plan_name, success_url, cancel_url, country_code='MX',
                                metodo='card', email=''):
        """Checkout del plan SaaS. Suscripcion mensual solo con tarjeta (Stripe no admite
        OXXO en mode=subscription); metodo='oxxo' crea un pago unico de un mes."""
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        from saas_billing import crear_checkout_stripe
        try:
            return crear_checkout_stripe(emp_id, plan_name, 'oxxo' if metodo == 'oxxo' else 'card',
                                         success_url, cancel_url, email)
        except ValueError as e:
            return {'error': str(e)}
        except Exception as e:
            print(f'[BILLING] Stripe checkout error: {type(e).__name__}: {e}')
            return {'error': 'No se pudo iniciar el pago con Stripe'}

    def cancel_subscription(self, subscription_id, al_final_del_periodo=True):
        """Cancela al final del periodo pagado (pagos.html); inmediato solo si se pide."""
        if not self.enabled:
            return {'error': 'Stripe no configurado'}
        try:
            stripe = self._sdk()
            if al_final_del_periodo:
                return stripe.Subscription.modify(subscription_id, cancel_at_period_end=True)
            return stripe.Subscription.cancel(subscription_id)
        except Exception as e:
            return {'error': str(e)[:200]}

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

    def create_preference(self, emp_id, plan_name, success_url, failure_url, pending_url,
                          payer_email='', base_url='', recurrente=False):
        """Checkout del plan SaaS: /checkout/preferences (pago unico mensual) o
        /preapproval (recurrente), con el correo del admin como pagador."""
        if not self.enabled:
            return {'error': 'MercadoPago no configurado'}
        from saas_billing import crear_checkout_mp
        try:
            r = crear_checkout_mp(emp_id, plan_name, recurrente, payer_email, success_url, failure_url,
                                  base_url or success_url.split('/panel')[0])
            return {'init_point': r['url'], 'id': r['id'], 'modo': r['modo']}
        except ValueError as e:
            return {'error': str(e)}
        except Exception as e:
            print(f'[BILLING] MP checkout error: {type(e).__name__}: {e}')
            return {'error': 'No se pudo iniciar el pago con Mercado Pago'}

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
    """Compatibilidad: activa/extiende un mes la suscripcion EXISTENTE (no inserta otra).
    Los pagos reales entran por los webhooks (saas_billing)."""
    from saas_billing import extender_un_mes
    prov = (provider or 'MANUAL').upper()
    extender_un_mes(emp_id, plan_name or 'STARTER', prov,
                    mp_sub=external_id if prov == 'MERCADOPAGO' else None)
    return True


def create_pago(emp_id, monto, metodo, referencia=None, notas=None):
    """Registra un cobro PAGADO en SAAS_COBROS (idempotente por referencia)."""
    from saas_billing import registrar_cobro
    registrar_cobro(emp_id, monto, (metodo or 'MANUAL').upper(), referencia, 'PAGADO', notas or 'Pago SaaS')
    return True


def cancel_suscripcion(emp_id):
    """Cancela la renovacion: el acceso sigue hasta SUS_FECHA_FIN (pagos.html)."""
    from saas_billing import programar_cancelacion
    programar_cancelacion(emp_id, True)
    return True


def get_suscripcion_activa(emp_id):
    """Suscripcion vigente (ACTIVA, TRIAL o EN_MORA) mas reciente."""
    try:
        rows = query(
            "SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID = ? AND SUS_ESTADO IN ('ACTIVA','TRIAL','EN_MORA') "
            "ORDER BY SUS_ID DESC LIMIT 1",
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
    from saas_billing import resumen_limites, sus_actual
    plan, limites = resumen_limites(emp_id)
    plan_name = plan['codigo']
    ultima = sus_actual(emp_id) or {}

    total_pagos = 0
    monto_total = 0
    monto_completado = 0
    if pagos and len(pagos) > 0:
        total_pagos = pagos[0].get('total_pagos', 0) or 0
        monto_total = float(pagos[0].get('monto_total', 0) or 0)
        monto_completado = float(pagos[0].get('monto_completado', 0) or 0)

    return {
        'plan_actual': plan_name,
        'plan_nombre': plan['nombre'],
        'precio_mensual': plan['precio'],
        'suscripcion_activa': suscripcion is not None,
        'suscripcion_inicio': str(suscripcion.get('SUS_FECHA_INICIO', '')) if suscripcion else None,
        'estado_suscripcion': ultima.get('SUS_ESTADO'),
        'fecha_fin': ultima.get('SUS_FECHA_FIN'),
        'proximo_cobro': ultima.get('SUS_FECHA_PROXIMO_COBRO'),
        'metodo_pago': ultima.get('SUS_METODO_PAGO'),
        'renovacion_automatica': bool(
            (ultima.get('SUS_STRIPE_SUBSCRIPTION_ID') or ultima.get('SUS_MP_SUBSCRIPTION_ID'))
            and (ultima.get('SUS_CANCELAR_AL_FIN') or 'N') != 'S'),
        'cancelar_al_fin': (ultima.get('SUS_CANCELAR_AL_FIN') or 'N') == 'S',
        'en_mora_desde': ultima.get('SUS_MORA_DESDE'),
        'tarjeta_registrada': bool(ultima.get('SUS_STRIPE_CUSTOMER_ID')),
        'total_pagos': total_pagos,
        'monto_total': monto_total,
        'monto_completado': monto_completado,
        'limite_usuarios': limites['usuarios']['max'],
        'limite_choferes': limites['choferes']['max'],
        'limite_pedidos_mes': limites['pedidos_mes']['max'],
        'pedidos_usados': limites['pedidos_mes']['used'],
        'choferes': limites['choferes']['used'],
        'usuarios': limites['usuarios']['used'],
    }


stripe_service = StripeService()
mp_service = MercadoPagoService()
