# -*- coding: utf-8 -*-
"""Programa de referidos: "Por cada amigo que se registre, ambos ganan 2
semanas extra de prueba" (register.html).

Antes solo se guardaba la relacion en REFERRALS y nadie ganaba nada. Ahora:
- la empresa referida nace con su prueba + 14 dias (al darse de alta);
- la que refirio gana 14 dias cuando la referida VERIFICA su correo (asi una
  alta falsa no regala tiempo). Si paga con tarjeta (suscripcion de Stripe) se
  recorre 14 dias su siguiente cobro en Stripe; si no, se alarga su vigencia.
Cada empresa referida da el bono una sola vez.
"""
import logging
from datetime import timedelta, datetime, timezone

from db import query, execute, USE_POSTGRES

logger = logging.getLogger(__name__)
BONO_DIAS = 14


def ensure_tabla():
    if USE_POSTGRES:
        return  # schema_postgres.sql ya la crea
    try:
        execute("""CREATE TABLE IF NOT EXISTS REFERRALS (
            ID INTEGER PRIMARY KEY AUTOINCREMENT, REF_REFERRER_EMP_ID INTEGER NOT NULL,
            REFREFERRED_EMP_ID INTEGER NOT NULL UNIQUE, REFREFERRED_USR_ID INTEGER, REFREFERRED_NAME TEXT,
            REFREFERRED_EMAIL TEXT, REF_FECHA TEXT DEFAULT (datetime('now')), REF_BONUS_DAYS INTEGER DEFAULT 14,
            REF_STATUS TEXT DEFAULT 'ACTIVE')""")
    except Exception as e:
        logger.warning(f'[REFERIDOS] tabla omitida: {e}')


def _fecha(v):
    from saas_billing import parse_fecha
    return parse_fecha(v)


def bono_al_referente(emp_referida):
    """Se llama al verificar el correo de la empresa referida. Devuelve los dias
    aplicados (0 si no habia bono pendiente)."""
    filas = query("SELECT ID, REF_REFERRER_EMP_ID, REF_BONUS_DAYS FROM REFERRALS WHERE REFREFERRED_EMP_ID=? "
                  "AND REF_STATUS='PENDIENTE'", [emp_referida])
    if not filas:
        return 0
    ref = filas[0]
    # Se marca primero: dos verificaciones simultaneas no dan doble bono.
    if not execute("UPDATE REFERRALS SET REF_STATUS='ACTIVE' WHERE ID=? AND REF_STATUS='PENDIENTE'", [ref['ID']]):
        return 0
    dias = int(ref.get('REF_BONUS_DAYS') or BONO_DIAS)
    emp = ref['REF_REFERRER_EMP_ID']
    try:
        execute("UPDATE EMPRESAS SET EMP_REFERRAL_BONUS_DAYS=COALESCE(EMP_REFERRAL_BONUS_DAYS,0)+? WHERE EMP_ID=?",
                [dias, emp])
    except Exception:
        pass
    from saas_billing import sus_actual, stripe_habilitado
    from fechas import hoy
    sus = sus_actual(emp)
    if not sus:
        return dias
    sub_id = sus.get('SUS_STRIPE_SUBSCRIPTION_ID')
    if sub_id and str(sus.get('SUS_ESTADO') or '').upper() == 'ACTIVA' and stripe_habilitado():
        # Con tarjeta el periodo lo fija Stripe en cada cobro: se recorre alla.
        try:
            from saas_billing import _stripe
            stripe = _stripe()
            sub = stripe.Subscription.retrieve(sub_id)
            fin = int(sub.get('trial_end') or 0) or int(sub['current_period_end'])
            nuevo = fin + dias * 86400
            stripe.Subscription.modify(sub_id, trial_end=nuevo, proration_behavior='none')
            execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_FECHA_FIN=?, SUS_FECHA_PROXIMO_COBRO=? WHERE SUS_ID=?",
                    [datetime.fromtimestamp(nuevo, timezone.utc).date().isoformat()] * 2 + [sus['SUS_ID']])
        except Exception as e:
            logger.error(f'[REFERIDOS] no se pudo recorrer el cobro en Stripe de emp {emp}: {e}')
    elif str(sus.get('SUS_ESTADO') or '').upper() in ('TRIAL', 'ACTIVA', 'EN_MORA'):
        base = max(_fecha(sus.get("SUS_FECHA_FIN")) or hoy(emp), hoy(emp))
        nuevo = (base + timedelta(days=dias)).isoformat()
        execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_FECHA_FIN=?, SUS_FECHA_PROXIMO_COBRO=? WHERE SUS_ID=?",
                [nuevo, nuevo, sus['SUS_ID']])
    try:
        from billing_service import invalidar_cache_licencia
        invalidar_cache_licencia(emp)
    except Exception:
        pass
    logger.info(f'[REFERIDOS] +{dias} dias a emp {emp} por la empresa referida {emp_referida}')
    return dias
