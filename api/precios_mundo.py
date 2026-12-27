# -*- coding: utf-8 -*-
"""
LAST MILE DELIVERY - Precio del plan en la moneda de cada pais y como se cobra.

En Mexico el precio sigue saliendo de SAAS_PLANES (PLAN_PRECIO, en MXN) y se
cobra igual que siempre: tarjeta recurrente u OXXO con Stripe, o Mercado Pago.

Fuera de Mexico el plan se cobra con Stripe en la moneda del pais cuando hay
precio en esa moneda (si no, en dolares), con los metodos locales que Stripe
admite para ese pais (SEPA, iDEAL, Bancontact, Bacs, BECS, ACH, Konbini,
Boleto, PIX, Multibanco, TWINT, PayNow...). Mercado Pago sigue para Mexico y,
con su propia cuenta por pais (MP_ACCESS_TOKEN_<PAIS>), para Latinoamerica.

PRECIOS_INICIALES son equivalentes REDONDEADOS de 999 / 2,499 / 5,999 MXN al
tipo de cambio de dic-2026. Estan marcados "por confirmar": el dueno los revisa
y confirma (o cambia) desde el panel SaaS (PUT /api/saas/precios-moneda); lo
que guarda vive en SAAS_PRECIOS_MONEDA y manda sobre esta tabla.
"""
import os

from db import query, execute, USE_POSTGRES

PLANES = ('STARTER', 'PRO', 'ENTERPRISE')

# Valores iniciales POR CONFIRMAR (moneda -> plan -> precio mensual, sin impuestos).
PRECIOS_INICIALES = {
    'USD': {'STARTER': 55, 'PRO': 135, 'ENTERPRISE': 325},
    'EUR': {'STARTER': 49, 'PRO': 125, 'ENTERPRISE': 299},
    'GBP': {'STARTER': 42, 'PRO': 105, 'ENTERPRISE': 255},
    'CAD': {'STARTER': 75, 'PRO': 185, 'ENTERPRISE': 449},
    'AUD': {'STARTER': 85, 'PRO': 209, 'ENTERPRISE': 499},
    'NZD': {'STARTER': 95, 'PRO': 235, 'ENTERPRISE': 569},
    'CHF': {'STARTER': 45, 'PRO': 115, 'ENTERPRISE': 279},
    'BRL': {'STARTER': 299, 'PRO': 749, 'ENTERPRISE': 1790},
    'JPY': {'STARTER': 8300, 'PRO': 20500, 'ENTERPRISE': 49500},
    'KRW': {'STARTER': 75000, 'PRO': 185000, 'ENTERPRISE': 449000},
    'INR': {'STARTER': 4600, 'PRO': 11500, 'ENTERPRISE': 27500},
    'SGD': {'STARTER': 72, 'PRO': 179, 'ENTERPRISE': 429},
    'HKD': {'STARTER': 429, 'PRO': 1050, 'ENTERPRISE': 2550},
    'TWD': {'STARTER': 1750, 'PRO': 4300, 'ENTERPRISE': 10500},
    'AED': {'STARTER': 199, 'PRO': 499, 'ENTERPRISE': 1199},
    'SAR': {'STARTER': 205, 'PRO': 509, 'ENTERPRISE': 1219},
    'QAR': {'STARTER': 199, 'PRO': 495, 'ENTERPRISE': 1189},
    'KWD': {'STARTER': 16.9, 'PRO': 41.9, 'ENTERPRISE': 99.9},
    'EGP': {'STARTER': 2690, 'PRO': 6690, 'ENTERPRISE': 15990},
    'COP': {'STARTER': 220000, 'PRO': 549000, 'ENTERPRISE': 1319000},
    'ARS': {'STARTER': 65000, 'PRO': 159000, 'ENTERPRISE': 385000},
    'CLP': {'STARTER': 52000, 'PRO': 129000, 'ENTERPRISE': 309000},
    'PEN': {'STARTER': 205, 'PRO': 509, 'ENTERPRISE': 1219},
    'UYU': {'STARTER': 2290, 'PRO': 5690, 'ENTERPRISE': 13690},
}
MONEDA_RESPALDO = 'USD'

# Metodos de Stripe para el plan, por pais: (recurrentes, pago unico de 1 mes).
# Los recurrentes van en la suscripcion (Stripe Billing); los de pago unico
# (fichas o transferencias que el cliente paga por su cuenta) extienden un mes
# cuando Stripe confirma el pago, igual que OXXO en Mexico.
_EUR_SEPA = (['card', 'sepa_debit'], [])
METODOS_STRIPE = {
    'MX': (['card'], ['oxxo']),
    'US': (['card', 'us_bank_account'], []),
    'PR': (['card', 'us_bank_account'], []),
    'GB': (['card', 'bacs_debit'], []),
    'AU': (['card', 'au_becs_debit'], []),
    'NL': (['card', 'ideal', 'sepa_debit'], []),
    'BE': (['card', 'bancontact', 'sepa_debit'], []),
    'DE': _EUR_SEPA, 'FR': _EUR_SEPA, 'IT': _EUR_SEPA, 'ES': _EUR_SEPA, 'IE': _EUR_SEPA, 'LU': _EUR_SEPA,
    'AT': (['card', 'sepa_debit'], ['eps']),
    'PT': (['card', 'sepa_debit'], ['multibanco']),
    'CH': (['card'], ['twint']),
    'JP': (['card'], ['konbini']),
    'BR': (['card'], ['boleto', 'pix']),
    'SG': (['card'], ['paynow']),
    'HK': (['card'], ['alipay']),
}
# Opciones que Stripe pide para algunos metodos de pago unico.
_OPCIONES_UNICO = {
    'oxxo': {'oxxo': {'expires_after_days': 3}},
    'konbini': {'konbini': {'expires_after_days': 3}},
    'boleto': {'boleto': {'expires_after_days': 3}},
    'pix': {'pix': {'expires_after_seconds': 86400}},
}


# ---------------------------------------------------------------- tabla
def ensure_tabla():
    serial = 'SERIAL' if USE_POSTGRES else 'INTEGER'
    execute("CREATE TABLE IF NOT EXISTS SAAS_PRECIOS_MONEDA ("
            "PM_ID %s PRIMARY KEY%s, PM_MONEDA TEXT NOT NULL, PM_PLAN TEXT NOT NULL, "
            "PM_PRECIO REAL NOT NULL, PM_CONFIRMADO TEXT DEFAULT 'N', PM_ACTUALIZADO TEXT, "
            "UNIQUE (PM_MONEDA, PM_PLAN))" % (serial, '' if USE_POSTGRES else ' AUTOINCREMENT'))


def _guardados():
    try:
        rows = query("SELECT PM_MONEDA, PM_PLAN, PM_PRECIO, PM_CONFIRMADO FROM SAAS_PRECIOS_MONEDA")
    except Exception:
        return {}
    out = {}
    for r in rows:
        out[(str(r['PM_MONEDA']).upper(), str(r['PM_PLAN']).upper())] = (
            float(r['PM_PRECIO']), (r.get('PM_CONFIRMADO') or 'N') == 'S')
    return out


def monedas_con_precio():
    return ['MXN'] + sorted(PRECIOS_INICIALES)


def moneda_cobro(pais):
    """Moneda en la que se le cobra el plan a una empresa de ese pais."""
    from paises import datos, normalizar
    if (normalizar(pais) or 'MX') == 'MX':
        return 'MXN'
    local = datos(pais)['moneda']
    return local if local in PRECIOS_INICIALES else MONEDA_RESPALDO


def _plan_mxn(codigo):
    from saas_billing import get_plan
    return get_plan(codigo)


def precio_plan(codigo, moneda, guardados=None):
    """Precio mensual del plan en esa moneda. MXN = SAAS_PLANES, sin cambios."""
    codigo = str(codigo or '').upper()
    moneda = str(moneda or 'MXN').upper()
    plan = _plan_mxn(codigo)
    if moneda == 'MXN':
        return float(plan['precio']) if plan else None
    guardados = _guardados() if guardados is None else guardados
    if (moneda, codigo) in guardados:
        return guardados[(moneda, codigo)][0]
    tabla = PRECIOS_INICIALES.get(moneda) or PRECIOS_INICIALES[MONEDA_RESPALDO]
    if codigo in tabla:
        return float(tabla[codigo])
    # Plan creado por el superadmin que no esta en la tabla: misma proporcion que Starter.
    if plan and plan.get('precio'):
        base = _plan_mxn('STARTER')
        if base and base.get('precio'):
            return round(float(plan['precio']) * float(tabla['STARTER']) / float(base['precio']), 2)
    return None


def confirmado(codigo, moneda, guardados=None):
    if str(moneda).upper() == 'MXN':
        return True
    guardados = _guardados() if guardados is None else guardados
    return guardados.get((str(moneda).upper(), str(codigo).upper()), (0, False))[1]


def tabla_precios():
    """Para el panel SaaS: todos los precios con su marca de confirmado."""
    g = _guardados()
    out = []
    for moneda in monedas_con_precio():
        fila = {'moneda': moneda, 'planes': {}}
        for codigo in PLANES:
            fila['planes'][codigo] = {'precio': precio_plan(codigo, moneda, g),
                                      'confirmado': confirmado(codigo, moneda, g),
                                      'inicial': (PRECIOS_INICIALES.get(moneda) or {}).get(codigo)}
        out.append(fila)
    return out


def guardar_precio(moneda, codigo, precio, confirmar=True):
    moneda, codigo = str(moneda or '').upper(), str(codigo or '').upper()
    if moneda == 'MXN':
        raise ValueError('El precio en MXN se edita en el plan (SAAS_PLANES)')
    if moneda not in PRECIOS_INICIALES:
        raise ValueError('Moneda sin tabla de precios: %s' % moneda)
    if codigo not in PLANES and not _plan_mxn(codigo):
        raise ValueError('Plan desconocido: %s' % codigo)
    precio = float(precio)
    if precio <= 0:
        raise ValueError('El precio debe ser mayor a cero')
    from datetime import datetime, timezone
    ahora = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    marca = 'S' if confirmar else 'N'
    if query("SELECT PM_ID FROM SAAS_PRECIOS_MONEDA WHERE PM_MONEDA=? AND PM_PLAN=?", [moneda, codigo]):
        execute("UPDATE SAAS_PRECIOS_MONEDA SET PM_PRECIO=?, PM_CONFIRMADO=?, PM_ACTUALIZADO=? "
                "WHERE PM_MONEDA=? AND PM_PLAN=?", [precio, marca, ahora, moneda, codigo])
    else:
        execute("INSERT INTO SAAS_PRECIOS_MONEDA (PM_MONEDA, PM_PLAN, PM_PRECIO, PM_CONFIRMADO, PM_ACTUALIZADO) "
                "VALUES (?, ?, ?, ?, ?)", [moneda, codigo, precio, marca, ahora])
    try:
        from saas_billing import _precio_cache
        _precio_cache.clear()
    except Exception:
        pass
    return precio_plan(codigo, moneda)


# ---------------------------------------------------------------- metodos
def metodos_stripe(pais):
    from paises import normalizar
    rec, unico = METODOS_STRIPE.get(normalizar(pais) or 'MX', (['card'], []))
    return list(rec), list(unico)


def opciones_unico(metodo):
    return dict(_OPCIONES_UNICO.get(metodo) or {})


def stripe_tax_activo():
    """Stripe Tax (IVA/VAT/GST automatico) se enciende con STRIPE_TAX_ENABLED=1
    cuando el dueno ya registro sus obligaciones en Stripe (OSS, VAT UK...)."""
    return (os.environ.get('STRIPE_TAX_ENABLED') or '').strip().lower() in ('1', 'true', 'si', 'yes', 'on')


def mp_disponible(pais):
    """Mercado Pago: Mexico con MP_ACCESS_TOKEN; Latinoamerica con la cuenta de su pais."""
    from paises import datos, normalizar
    c = normalizar(pais) or 'MX'
    if c == 'MX':
        return True
    return bool(datos(c)['mercado_pago'] and os.environ.get('MP_ACCESS_TOKEN_' + c))


def opciones_de_pago(pais):
    """Lo que el panel ofrece en "Pagar ahora" (en este orden)."""
    from paises import normalizar
    c = normalizar(pais) or 'MX'
    if c == 'MX':
        # Exactamente las cuatro opciones de siempre.
        return [{'provider': 'stripe', 'metodo': 'card', 'recurrente': True},
                {'provider': 'stripe', 'metodo': 'oxxo', 'recurrente': False},
                {'provider': 'mercadopago', 'recurrente': False},
                {'provider': 'mercadopago', 'recurrente': True}]
    rec, unico = metodos_stripe(c)
    out = [{'provider': 'stripe', 'metodo': 'card', 'recurrente': True, 'incluye': rec}]
    out += [{'provider': 'stripe', 'metodo': m, 'recurrente': True} for m in rec if m != 'card']
    out += [{'provider': 'stripe', 'metodo': m, 'recurrente': False} for m in unico]
    if mp_disponible(c):
        out += [{'provider': 'mercadopago', 'recurrente': False}, {'provider': 'mercadopago', 'recurrente': True}]
    return out


def precios_publicos(pais):
    """Planes con el precio que de verdad se le cobrara a ese pais (landing y alta)."""
    from saas_billing import get_planes
    moneda = moneda_cobro(pais)
    g = _guardados()
    out = []
    for plan in get_planes():
        out.append({'id': plan['codigo'], 'name': plan['nombre'], 'precio': precio_plan(plan['codigo'], moneda, g),
                    'moneda': moneda, 'price_mxn': plan['precio'],
                    'max_usuarios': plan['max_usuarios'], 'max_choferes': plan['max_choferes'],
                    'max_pedidos_mes': plan['max_pedidos_mes']})
    return out
