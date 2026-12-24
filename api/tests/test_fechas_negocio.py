"""El dia lo marca el calendario del cliente, no el reloj del servidor.

El servidor corre en UTC y Mexico esta en UTC-6: de las 18:00 en adelante
`datetime.utcnow().date()` ya devolvia el dia siguiente, y con el se adelantaban
vencimientos y cobros. Estas pruebas fijan el instante, asi que no dependen de
la hora a la que se corran.
"""
import io
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import fechas
from db import query, execute

# Las 02:30 UTC del 24 son todavia las 20:30 del 23 en Mexico: el instante
# exacto en el que el bug cambiaba el dia.
MADRUGADA_UTC = datetime(2026, 12, 24, 2, 30, tzinfo=timezone.utc)


@pytest.fixture
def madrugada(monkeypatch):
    monkeypatch.setattr(fechas, '_ahora_utc', lambda: MADRUGADA_UTC)
    return MADRUGADA_UTC


def test_el_dia_del_negocio_va_detras_del_utc_de_madrugada(madrugada):
    assert madrugada.date().isoformat() == '2026-12-24', 'en UTC ya es dia 24'
    assert fechas.hoy().isoformat() == '2026-12-23', 'para el cliente sigue siendo 23'


def test_la_zona_se_puede_cambiar(monkeypatch, madrugada):
    monkeypatch.setenv('TZ_NEGOCIO', 'America/Tijuana')
    assert fechas.zona() == 'America/Tijuana'
    assert fechas.hoy().isoformat() == '2026-12-23'
    monkeypatch.setenv('TZ_NEGOCIO', 'UTC')
    assert fechas.hoy().isoformat() == '2026-12-24', 'con UTC manda el reloj del servidor'


def test_sin_base_de_zonas_horarias_sigue_dando_el_dia_correcto(monkeypatch, madrugada):
    """python:slim no trae tzdata; si falta, el respaldo tiene que funcionar."""
    import builtins
    real_import = builtins.__import__

    def sin_zoneinfo(nombre, *a, **k):
        if nombre == 'zoneinfo':
            raise ImportError('sin tzdata')
        return real_import(nombre, *a, **k)

    monkeypatch.setattr(builtins, '__import__', sin_zoneinfo)
    assert fechas.hoy().isoformat() == '2026-12-23'
    assert fechas.ahora().utcoffset() == timedelta(hours=-6)


def test_el_inicio_de_mes_es_el_del_calendario_del_cliente(monkeypatch):
    monkeypatch.setattr(fechas, '_ahora_utc',
                        lambda: datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc))
    assert fechas.hoy().isoformat() == '2026-12-31', 'en Mexico todavia es diciembre'
    assert fechas.inicio_de_mes().isoformat() == '2026-12-01', \
        'el "mes en curso" no puede saltar antes que el calendario'


def test_todo_el_cobro_usa_la_misma_fecha(madrugada):
    """Si cada modulo calcula su propio hoy, se contradicen entre si."""
    import saas_billing
    assert saas_billing.hoy() == fechas.hoy()


def test_ningun_modulo_de_cobro_vuelve_a_calcular_el_dia_por_su_cuenta():
    base = os.path.join(os.path.dirname(__file__), '..')
    for archivo in ('billing_service.py', 'saas_billing.py'):
        codigo = io.open(os.path.join(base, archivo), encoding='utf-8').read()
        assert 'utcnow().date()' not in codigo, \
            '%s volvio a sacar la fecha del reloj del servidor' % archivo
        assert 'date.today()' not in codigo, \
            '%s usa la fecha local del servidor' % archivo


# --- lo que esto significa en dinero ---------------------------------------

@pytest.fixture
def empresa_con_suscripcion():
    suf = uuid.uuid4().hex[:6].upper()
    rfc = 'FEC%s0A1' % suf[:6]
    emp_id = None
    try:
        execute("INSERT INTO EMPRESAS (EMP_RFC, EMP_NOMBRE, EMP_EMAIL, EMP_ESTATUS, EMP_EMAIL_VERIFIED) "
                "VALUES (?, ?, ?, 'ACTIVA', 'S')", [rfc, 'FECHAS %s' % suf, 'f.%s@ejemplo.mx' % suf.lower()])
        emp_id = query('SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC = ?', [rfc])[0]['EMP_ID']
        yield emp_id
    finally:
        if emp_id:
            for t, col in (('SAAS_SUSCRIPCIONES', 'EMP_ID'), ('USUARIOS', 'USU_EMP_ID'), ('EMPRESAS', 'EMP_ID')):
                try:
                    execute('DELETE FROM %s WHERE %s = ?' % (t, col), [emp_id])
                except Exception:
                    pass


def _suscripcion(emp_id, fin, proximo_cobro, estado='ACTIVA'):
    execute("INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, "
            "SUS_FECHA_FIN, SUS_FECHA_PROXIMO_COBRO, SUS_METODO_PAGO) "
            "VALUES (?, 2, ?, '2026-11-23', ?, ?, 'STRIPE')",
            [emp_id, estado, fin, proximo_cobro])


def test_no_se_cobra_un_dia_antes(madrugada, empresa_con_suscripcion):
    """El cobro tocaba el 24; a las 20:30 del 23 en Mexico todavia no toca."""
    import billing_service
    _suscripcion(empresa_con_suscripcion, fin='2027-01-23', proximo_cobro='2026-12-24')
    pendientes = [s for s in billing_service.get_due_subscriptions()
                  if s['EMP_ID'] == empresa_con_suscripcion]
    assert not pendientes, 'le cobraria un dia antes de lo que dice su propio calendario'


def test_el_ultimo_dia_todavia_cuenta(madrugada, empresa_con_suscripcion):
    """Una suscripcion que termina el 23 no esta vencida el 23 por la noche."""
    import billing_service
    billing_service.invalidar_cache_licencia(empresa_con_suscripcion)
    _suscripcion(empresa_con_suscripcion, fin='2026-12-23', proximo_cobro='2026-12-23')
    res = billing_service.evaluar_licencia(empresa_con_suscripcion)
    assert res.get('dias_restantes') == 0, \
        'el ultimo dia salia como vencido (%s)' % res.get('dias_restantes')
    billing_service.invalidar_cache_licencia(empresa_con_suscripcion)
