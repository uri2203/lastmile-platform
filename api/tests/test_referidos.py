# -*- coding: utf-8 -*-
"""Referidos: "Por cada amigo que se registre, ambos ganan 2 semanas extra de
prueba" (register.html). Antes nadie ganaba nada."""
import uuid
from datetime import date, timedelta

from db import query, execute
from tests.billing_fixtures import crear_tenant, sus


def _alta(client, codigo):
    suf = uuid.uuid4().hex[:6].upper()
    r = client.post('/api/onboarding/register', json={
        'empresa': {'nombre': 'Referida ' + suf, 'rfc': 'REF%s0A1' % suf, 'ciudad': 'CDMX', 'codigoPostal': '01000',
                    'referral_code': codigo},
        'usuario': {'nombre': 'Ref', 'usuario': 'ref' + suf.lower(), 'email': 'ref.%s@ejemplo.mx' % suf.lower(),
                    'password': 'Abcd1234!xy', 'telefono': '5512345678'},
        'plan': 'STARTER'})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['emp_id']


def _codigo(emp):
    codigo = 'R' + uuid.uuid4().hex[:7].upper()
    execute("UPDATE EMPRESAS SET EMP_REFERRAL_CODE=? WHERE EMP_ID=?", [codigo, emp])
    return codigo


def _fin(emp):
    v = sus(emp)['SUS_FECHA_FIN']
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _verificar(client, emp):
    tok = query("SELECT EMP_VERIFICATION_TOKEN FROM EMPRESAS WHERE EMP_ID=?", [emp])[0]['EMP_VERIFICATION_TOKEN']
    r = client.get('/api/auth/verify-email?token=' + tok)
    assert r.status_code in (200, 302)


def test_la_referida_nace_con_dos_semanas_extra_y_la_referente_las_gana_al_verificar(client):
    ref = crear_tenant('STARTER', estado='TRIAL', dias=5)
    fin_antes = _fin(ref['emp_id'])
    nueva = _alta(client, _codigo(ref['emp_id']))
    hoy = date.today()
    assert (_fin(nueva) - hoy).days >= 27, 'la referida debe tener 14 + 14 dias de prueba'
    assert _fin(ref['emp_id']) == fin_antes, 'el bono de quien refiere espera a la verificacion'
    _verificar(client, nueva)
    assert _fin(ref['emp_id']) == fin_antes + timedelta(days=14)
    # una sola vez por empresa referida
    from referidos import bono_al_referente
    assert bono_al_referente(nueva) == 0
    assert _fin(ref['emp_id']) == fin_antes + timedelta(days=14)
    st = query("SELECT REF_STATUS FROM REFERRALS WHERE REFREFERRED_EMP_ID=?", [nueva])[0]['REF_STATUS']
    assert st == 'ACTIVE'


def test_sin_codigo_no_hay_bono(client):
    nueva = _alta(client, '')
    assert (_fin(nueva) - date.today()).days <= 15


def test_con_tarjeta_se_recorre_el_cobro_en_stripe(client, monkeypatch):
    ref = crear_tenant('PRO', estado='ACTIVA', dias=10, metodo='STRIPE', stripe_sub='sub_ref_' + uuid.uuid4().hex[:6])
    import saas_billing

    llamadas = {}

    class FakeSub:
        @staticmethod
        def retrieve(sid):
            return {'id': sid, 'current_period_end': 1_900_000_000, 'trial_end': None}

        @staticmethod
        def modify(sid, **kw):
            llamadas.update(kw)

    class FakeStripe:
        Subscription = FakeSub

    monkeypatch.setattr(saas_billing, 'stripe_habilitado', lambda: True)
    monkeypatch.setattr(saas_billing, '_stripe', lambda: FakeStripe)
    nueva = _alta(client, _codigo(ref['emp_id']))
    _verificar(client, nueva)
    assert llamadas == {'trial_end': 1_900_000_000 + 14 * 86400, 'proration_behavior': 'none'}
