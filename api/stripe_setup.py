"""
LAST MILE DELIVERY - Stripe Products & Prices Setup
Run this script ONCE to create your Stripe products and prices.

Usage:
    1. Set STRIPE_SECRET_KEY in your .env file
    2. Run: python stripe_setup.py
    3. Copy the output Price IDs to your .env file
"""

import os
import sys
from dotenv import load_dotenv

load_dotenv()

STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')

if not STRIPE_SECRET_KEY:
    print("ERROR: STRIPE_SECRET_KEY not found in environment variables.")
    print("Please set it in your .env file or as an environment variable.")
    sys.exit(1)

import stripe
stripe.api_key = STRIPE_SECRET_KEY


# ========================================
# PRODUCTS & PRICES (idempotente)
# ========================================
# Precios y nombres salen de la fuente unica de planes (SAAS_PLANES, con los
# valores por defecto de saas_billing si la BD no esta disponible).
# unit_amount va en CENTAVOS: $999 MXN -> 99900 (helper central con Decimal).
# Cada plan usa un product id fijo y un lookup_key, asi correr el script dos
# veces no duplica nada; si el precio cambio, se crea uno nuevo y se le
# transfiere el lookup_key.
def _planes():
    try:
        from saas_billing import get_planes
        return [(p['codigo'], p['nombre'], p['precio']) for p in get_planes()]
    except Exception:
        from saas_billing import PLANES_DEFAULT
        return [(c, d['nombre'], d['precio']) for c, d in PLANES_DEFAULT.items()]


def create_products():
    from saas_billing import asegurar_precio_stripe, lookup_key_plan
    from money import to_minor_units
    print("=" * 60)
    print("LAST MILE DELIVERY - Stripe Setup")
    print("=" * 60)
    print()

    created = []
    for codigo, nombre, precio_mxn in _planes():
        print(f"Plan {codigo}: ${precio_mxn:,.2f} MXN/mes ({to_minor_units(precio_mxn, 'mxn')} centavos)...")
        price_id = asegurar_precio_stripe(stripe, codigo, nombre, precio_mxn)
        created.append({'price_id': price_id, 'plan': codigo, 'amount': precio_mxn,
                        'lookup_key': lookup_key_plan(codigo)})
        print(f"  ✓ Price:      {price_id}")
        print(f"  ✓ lookup_key: {lookup_key_plan(codigo)}")
        print()

    return created


def create_webhook_endpoint():
    """Create webhook endpoint for Stripe events."""
    print("Creating Webhook Endpoint...")

    webhook_url = os.environ.get('STRIPE_WEBHOOK_URL', 'https://lastmile-platform.onrender.com/api/billing/webhook/stripe')

    try:
        webhook = stripe.WebhookEndpoint.create(
            url=webhook_url,
            enabled_events=[
                'checkout.session.completed',
                'checkout.session.async_payment_succeeded',
                'checkout.session.async_payment_failed',
                'invoice.paid',
                'invoice.payment_failed',
                'customer.subscription.created',
                'customer.subscription.updated',
                'customer.subscription.deleted',
                'payment_intent.succeeded',
                'payment_intent.payment_failed',
            ],
            metadata={
                'platform': 'last-mile-delivery',
            }
        )

        print(f"  ✓ Webhook Endpoint: {webhook.id}")
        print(f"  ✓ Webhook Secret:   {webhook.secret}")
        print()
        return webhook

    except stripe.error.InvalidRequestError as e:
        print(f"  ⚠ Could not create webhook endpoint: {e}")
        print("  You can create it manually in the Stripe Dashboard.")
        print()
        return None


def print_env_config(created, webhook):
    """Print environment variables configuration."""
    print("=" * 60)
    print("ENVIRONMENT VARIABLES - Add to your .env file:")
    print("=" * 60)
    print()

    price_map = {item['plan']: item['price_id'] for item in created}

    print("# Stripe Configuration")
    print(f"STRIPE_SECRET_KEY={STRIPE_SECRET_KEY[:8]}... (keep secure)")
    if webhook:
        print(f"STRIPE_WEBHOOK_SECRET={webhook.secret}")
    else:
        print("STRIPE_WEBHOOK_SECRET=whsec_... (create in Dashboard)")
    print()
    print("# Stripe Price IDs")
    print(f"STRIPE_PRICE_STARTER={price_map.get('STARTER', 'price_...')}")
    print(f"STRIPE_PRICE_PRO={price_map.get('PRO', 'price_...')}")
    print(f"STRIPE_PRICE_ENTERPRISE={price_map.get('ENTERPRISE', 'price_...')}")
    print()
    print("=" * 60)
    print("NEXT STEPS:")
    print("=" * 60)
    print()
    print("1. (Opcional) Copia los Price IDs; si no, el checkout los encuentra por lookup_key")
    print("2. If webhook secret was created, copy it too")
    print("3. If not, create webhook in Dashboard:")
    print("   URL: https://lastmile-platform.onrender.com/api/billing/webhook/stripe")
    print("   Events: checkout.session.completed, checkout.session.async_payment_succeeded,")
    print("           checkout.session.async_payment_failed, invoice.paid, invoice.payment_failed,")
    print("           customer.subscription.updated, customer.subscription.deleted")
    print("   Billing > Reintentos: 3 intentos en 7 dias; al agotarse: cancelar la suscripcion")
    print("   Billing > Portal de clientes: activar (cambiar tarjeta, facturas, cancelar)")
    print("4. Deploy to Render with these environment variables")
    print()


if __name__ == '__main__':
    try:
        created = create_products()
        webhook = create_webhook_endpoint()
        print_env_config(created, webhook)
    except stripe.error.AuthenticationError:
        print("ERROR: Invalid Stripe API key. Please check your STRIPE_SECRET_KEY.")
        sys.exit(1)
    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)
