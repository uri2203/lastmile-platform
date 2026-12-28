"""
LAST MILE DELIVERY - Cobro SaaS (suscripciones de los tenants).

Una sola fuente de verdad para:
  - Planes y limites (tabla SAAS_PLANES, editable por superadmin).
  - Limites por plan aplicados ANTES de cada alta (402 + plan sugerido).
  - Suscripcion vigente por tenant: un pago EXTIENDE la existente, no inserta otra.
  - Idempotencia de webhooks (tabla SAAS_EVENTOS_PAGO, UNIQUE(proveedor, evento)).
  - Stripe Billing (suscripcion con tarjeta, OXXO como pago unico mensual,
    portal de cliente, cancelacion al final del periodo, cambio de plan).
  - Mercado Pago (preferencia de pago unico mensual y preapproval recurrente),
    validacion de x-signature.
  - Correos de cobro (Resend) y barrido de morosas.

Todo el SQL usa placeholders `?` y fechas calculadas en Python (TEXT
'YYYY-MM-DD'), asi funciona igual en PostgreSQL (produccion) y SQLite (pruebas).
"""

import calendar
import hashlib
import hmac
import json
import os
from datetime import datetime, date, timezone

from db import query, execute, USE_POSTGRES
from money import to_minor_units, from_minor_units

# ========================================
# PLANES (valores por defecto)
# ========================================
# Para cada plan se toma el limite MAS ALTO que promete cualquier pagina
# publica (landing, landing-v2, register, onboarding, panel, README, docs),
# para no dar menos de lo prometido. None = ilimitado. La tabla de
# discrepancias esta en el PR; el superadmin puede editarlos en SAAS_PLANES.
PLANES_DEFAULT = {
    'STARTER': {
        'nombre': 'Starter', 'precio': 999, 'orden': 1,
        'max_choferes': 10, 'max_pedidos_mes': 1000, 'max_usuarios': 5,
        'features': ['tracking_basico', 'reportes_basicos', 'soporte_email'],
    },
    'PRO': {
        'nombre': 'Pro', 'precio': 2499, 'orden': 2,
        'max_choferes': 50, 'max_pedidos_mes': 10000, 'max_usuarios': 20,
        'features': ['tracking_basico', 'reportes_avanzados', 'soporte_telefono',
                     'api_acceso', 'whatsapp_integration'],
    },
    'ENTERPRISE': {
        'nombre': 'Enterprise', 'precio': 5999, 'orden': 3,
        'max_choferes': None, 'max_pedidos_mes': None, 'max_usuarios': None,
        'features': ['tracking_basico', 'reportes_avanzados', 'soporte_dedicado',
                     'api_acceso', 'whatsapp_integration', 'custom_branding', 'sso',
                     'sla_garantizado'],
    },
}
MONEDA = 'mxn'

# Dias que una cuenta EN_MORA sigue operando mientras la pasarela reintenta
# (pagos.html: "hasta 3 intentos de cobro en un periodo de 7 dias").
GRACIA_MORA_DIAS = 7
# Aviso por correo antes del vencimiento (pagos.html: cargo 3 dias antes).
AVISO_DIAS_ANTES = 3

# Motivos de suspension que el propio admin puede resolver pagando.
_PREFIJOS_MOTIVO_PAGABLE = ('vencida', 'mora', 'impago', 'stripe_', 'mp_')

RECURSOS = {
    'choferes': {'campo': 'max_choferes', 'etiqueta': 'choferes'},
    'pedidos_mes': {'campo': 'max_pedidos_mes', 'etiqueta': 'pedidos este mes'},
    'usuarios': {'campo': 'max_usuarios', 'etiqueta': 'usuarios del panel'},
}


def motivo_pagable(motivo):
    m = (motivo or '').strip().lower()
    return bool(m) and m.startswith(_PREFIJOS_MOTIVO_PAGABLE)


# ========================================
# FECHAS
# ========================================
def hoy(emp_id=None):
    """El dia de hoy para el negocio, no para el servidor (ver api/fechas.py).

    El servidor corre en UTC y Mexico esta en UTC-6: con utcnow() el dia
    cambiaba a las 18:00 hora local, y con el cambiaban los vencimientos.
    Con emp_id es el dia de esa empresa (su zona horaria, ver paises.py).
    """
    from fechas import hoy as hoy_negocio
    return hoy_negocio(emp_id)


def parse_fecha(valor):
    if valor is None or valor == '':
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    s = str(valor).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d', '%Y-%m-%d %H:%M:%S.%f'):
        try:
            return datetime.strptime(s[:26], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).date()
    except Exception:
        return None


def sumar_meses(d, meses=1):
    """Suma meses de calendario (31-ene + 1 = 28/29-feb)."""
    m = d.month - 1 + meses
    y = d.year + m // 12
    m = m % 12 + 1
    dia = min(d.day, calendar.monthrange(y, m)[1])
    return date(y, m, dia)


def fecha_de_timestamp(ts):
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).date()
    except (TypeError, ValueError, OSError):
        return None


# ========================================
# ESQUEMA (migracion idempotente al arrancar, Postgres y SQLite)
# ========================================
def _ddl(statements):
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(statements)
        return
    for sql in statements:
        try:
            execute(sql)
        except Exception:
            pass  # columna/tabla ya existe


def _add_column(tabla, columna, tipo):
    if USE_POSTGRES:
        return f'ALTER TABLE {tabla} ADD COLUMN IF NOT EXISTS {columna} {tipo}'
    return f'ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}'


def ensure_saas_billing_schema():
    """Crea columnas/tablas nuevas y deja SAAS_PLANES como fuente unica."""
    pk = 'SERIAL PRIMARY KEY' if USE_POSTGRES else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    _ddl([
        _add_column('SAAS_PLANES', 'PLAN_CODIGO', 'TEXT'),
        _add_column('SAAS_SUSCRIPCIONES', 'SUS_MORA_DESDE', 'TEXT'),
        _add_column('SAAS_SUSCRIPCIONES', 'SUS_CANCELAR_AL_FIN', "TEXT DEFAULT 'N'"),
        _add_column('SAAS_SUSCRIPCIONES', 'SUS_AVISO_VENC_ENVIADO', 'TEXT'),
        _add_column('SAAS_SUSCRIPCIONES', 'SUS_ULTIMO_PAGO', 'TEXT'),
        _add_column('EMPRESAS', 'EMP_SUSPENSION_MOTIVO', 'TEXT'),
        f"""CREATE TABLE IF NOT EXISTS SAAS_EVENTOS_PAGO (
            EVT_ID {pk},
            EVT_PROVEEDOR TEXT NOT NULL,
            EVT_EVENTO_ID TEXT NOT NULL,
            EVT_TIPO TEXT,
            EVT_EMP_ID INTEGER,
            EVT_FECHA TEXT,
            UNIQUE (EVT_PROVEEDOR, EVT_EVENTO_ID)
        )""",
    ])
    _migrar_planes()
    _migrar_motivos_suspension()


def _migrar_motivos_suspension():
    """Cuentas que el barrido o un webhook ya habian pausado por falta de pago
    (antes el motivo solo quedaba en SUS_NOTAS): se marcan como pagables para
    que el admin pueda pagar y reactivarse solo."""
    try:
        execute(
            "UPDATE EMPRESAS SET EMP_SUSPENSION_MOTIVO='impago_previo' "
            "WHERE EMP_ESTATUS='SUSPENDIDA' AND EMP_SUSPENSION_MOTIVO IS NULL AND EXISTS ("
            "  SELECT 1 FROM SAAS_SUSCRIPCIONES s WHERE s.EMP_ID = EMPRESAS.EMP_ID AND ("
            "  s.SUS_NOTAS LIKE ? OR s.SUS_NOTAS LIKE ? OR s.SUS_NOTAS LIKE ? OR s.SUS_NOTAS LIKE ?))",
            ['%vencida_auto%', '%mora_auto%', '%stripe_payment_failed%', '%(mp_%'])
    except Exception as e:
        print(f'[BILLING] migrar motivos de suspension: {e}')


def _migrar_planes():
    """Marca cada plan con PLAN_CODIGO y fija sus limites por defecto UNA vez.

    Si la fila ya tiene PLAN_CODIGO no se toca: desde ahi manda el superadmin.
    """
    try:
        rows = query("SELECT PLAN_ID, PLAN_NOMBRE, PLAN_CODIGO, PLAN_PRECIO_MENSUAL FROM SAAS_PLANES")
    except Exception as e:
        print(f'[BILLING] SAAS_PLANES no disponible: {e}')
        return
    for codigo, d in PLANES_DEFAULT.items():
        if any((r.get('PLAN_CODIGO') or '').upper() == codigo for r in rows):
            continue
        cand = [r for r in rows if not r.get('PLAN_CODIGO')
                and (r.get('PLAN_NOMBRE') or '').strip().upper() == codigo]
        try:
            if cand:
                r = cand[0]
                precio = r.get('PLAN_PRECIO_MENSUAL') or d['precio']
                execute(
                    "UPDATE SAAS_PLANES SET PLAN_CODIGO=?, PLAN_MAX_CHOFERES=?, PLAN_MAX_ENVIOS_MES=?, "
                    "PLAN_MAX_USUARIOS=?, PLAN_PRECIO_MENSUAL=?, PLAN_ORDEN=?, PLAN_ACTIVO='S' WHERE PLAN_ID=?",
                    [codigo, d['max_choferes'], d['max_pedidos_mes'], d['max_usuarios'],
                     precio, d['orden'], r['PLAN_ID']])
            else:
                execute(
                    "INSERT INTO SAAS_PLANES (PLAN_NOMBRE, PLAN_CODIGO, PLAN_DESCRIPCION, PLAN_PRECIO_MENSUAL, "
                    "PLAN_PRECIO_ANUAL, PLAN_MAX_CHOFERES, PLAN_MAX_ENVIOS_MES, PLAN_MAX_USUARIOS, "
                    "PLAN_FEATURES, PLAN_ACTIVO, PLAN_ORDEN) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'S', ?)",
                    [d['nombre'], codigo, f"Plan {d['nombre']}", d['precio'], d['precio'] * 10,
                     d['max_choferes'], d['max_pedidos_mes'], d['max_usuarios'],
                     ','.join(d['features']), d['orden']])
        except Exception as e:
            print(f'[BILLING] migrar plan {codigo}: {e}')


# ========================================
# PLANES
# ========================================
def _limite(valor):
    if valor is None or valor == '':
        return None
    try:
        n = int(valor)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _plan_desde_fila(r):
    codigo = (r.get('PLAN_CODIGO') or r.get('PLAN_NOMBRE') or '').strip().upper()
    d = PLANES_DEFAULT.get(codigo, {})
    feats = r.get('PLAN_FEATURES')
    if isinstance(feats, str) and feats and not feats.startswith('{'):
        feats = [f.strip() for f in feats.split(',') if f.strip()]
    elif not isinstance(feats, list):
        feats = d.get('features', [])
    return {
        'codigo': codigo,
        'plan_id': r.get('PLAN_ID'),
        'nombre': r.get('PLAN_NOMBRE') or d.get('nombre') or codigo.title(),
        'precio': float(r.get('PLAN_PRECIO_MENSUAL') or d.get('precio') or 0),
        'max_choferes': _limite(r.get('PLAN_MAX_CHOFERES')),
        'max_pedidos_mes': _limite(r.get('PLAN_MAX_ENVIOS_MES')),
        'max_usuarios': _limite(r.get('PLAN_MAX_USUARIOS')),
        'features': feats,
        'activo': (r.get('PLAN_ACTIVO') or 'S') == 'S',
        'orden': r.get('PLAN_ORDEN') or d.get('orden') or 0,
    }


def _plan_default(codigo):
    d = PLANES_DEFAULT[codigo]
    return {'codigo': codigo, 'plan_id': None, 'nombre': d['nombre'], 'precio': float(d['precio']),
            'max_choferes': d['max_choferes'], 'max_pedidos_mes': d['max_pedidos_mes'],
            'max_usuarios': d['max_usuarios'], 'features': list(d['features']), 'activo': True,
            'orden': d['orden']}


def get_planes(solo_activos=True):
    """Planes desde SAAS_PLANES (fuente unica), ordenados por precio."""
    try:
        rows = query("SELECT * FROM SAAS_PLANES WHERE PLAN_CODIGO IS NOT NULL")
    except Exception:
        rows = []
    planes = [_plan_desde_fila(r) for r in rows]
    if not planes:
        planes = [_plan_default(c) for c in PLANES_DEFAULT]
    if solo_activos:
        planes = [p for p in planes if p['activo']]
    planes.sort(key=lambda p: (p['precio'], p['orden']))
    return planes


def get_plan(codigo):
    codigo = (codigo or '').strip().upper()
    if not codigo:
        return None
    try:
        rows = query("SELECT * FROM SAAS_PLANES WHERE UPPER(PLAN_CODIGO)=? ORDER BY PLAN_ID LIMIT 1", [codigo])
        if not rows:
            rows = query("SELECT * FROM SAAS_PLANES WHERE UPPER(PLAN_NOMBRE)=? ORDER BY PLAN_ID LIMIT 1", [codigo])
        if rows:
            return _plan_desde_fila(rows[0])
    except Exception:
        pass
    if codigo in PLANES_DEFAULT:
        return _plan_default(codigo)
    return None


def get_plan_por_id(plan_id):
    if not plan_id:
        return None
    try:
        rows = query("SELECT * FROM SAAS_PLANES WHERE PLAN_ID=?", [plan_id])
        if rows:
            return _plan_desde_fila(rows[0])
    except Exception:
        pass
    return None


def plan_siguiente(codigo):
    planes = get_planes()
    actual = get_plan(codigo)
    precio = actual['precio'] if actual else 0
    mayores = [p for p in planes if p['precio'] > precio and p['codigo'] != (codigo or '').upper()]
    return mayores[0] if mayores else None


def sus_actual(emp_id):
    try:
        rows = query("SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1", [emp_id])
        return rows[0] if rows else None
    except Exception:
        return None


def plan_de_empresa(emp_id):
    """Plan vigente: el de la suscripcion mas reciente; si no hay, EMP_PLAN."""
    sus = sus_actual(emp_id)
    if sus and sus.get('PLAN_ID'):
        p = get_plan_por_id(sus['PLAN_ID'])
        if p and p['codigo']:
            return p
    try:
        rows = query("SELECT EMP_PLAN FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        if rows and rows[0].get('EMP_PLAN'):
            p = get_plan(rows[0]['EMP_PLAN'])
            if p:
                return p
    except Exception:
        pass
    return get_plan('STARTER')


def sync_limites_empresa(emp_id, plan):
    """Copia los limites del plan a EMPRESAS (solo para mostrar; se aplica desde SAAS_PLANES)."""
    if not plan:
        return
    try:
        execute("UPDATE EMPRESAS SET EMP_PLAN=?, EMP_MAX_USUARIOS=?, EMP_MAX_CHOFERES=?, "
                "EMP_MAX_PEDIDOS_MES=? WHERE EMP_ID=?",
                [plan['codigo'], plan['max_usuarios'], plan['max_choferes'], plan['max_pedidos_mes'], emp_id])
    except Exception as e:
        print(f'[BILLING] sync_limites_empresa({emp_id}): {e}')


def actualizar_plan(plan_id, cambios):
    """Edicion de un plan por el superadmin. `None`/'' en un limite = ilimitado."""
    sets, params = [], []
    mapa = {
        'nombre': 'PLAN_NOMBRE', 'descripcion': 'PLAN_DESCRIPCION', 'precio': 'PLAN_PRECIO_MENSUAL',
        'precio_anual': 'PLAN_PRECIO_ANUAL', 'max_choferes': 'PLAN_MAX_CHOFERES',
        'max_pedidos_mes': 'PLAN_MAX_ENVIOS_MES', 'max_usuarios': 'PLAN_MAX_USUARIOS',
        'orden': 'PLAN_ORDEN',
    }
    for clave, col in mapa.items():
        if clave not in cambios:
            continue
        val = cambios[clave]
        if clave.startswith('max_'):
            if val in (None, '', 'ilimitado'):
                val = None
            else:
                val = int(val)
                if val < 0:
                    raise ValueError(f'{clave} no puede ser negativo')
        elif clave in ('precio', 'precio_anual'):
            val = float(val)
            if val <= 0:
                raise ValueError('El precio debe ser mayor a 0')
        sets.append(f'{col}=?')
        params.append(val)
    if 'activo' in cambios:
        sets.append('PLAN_ACTIVO=?')
        params.append('S' if cambios['activo'] in (True, 'S', 's', 1, '1') else 'N')
    if not sets:
        raise ValueError('Sin cambios')
    params.append(plan_id)
    execute(f"UPDATE SAAS_PLANES SET {', '.join(sets)} WHERE PLAN_ID=?", params)
    plan = get_plan_por_id(plan_id)
    if plan:
        try:
            execute("UPDATE EMPRESAS SET EMP_MAX_USUARIOS=?, EMP_MAX_CHOFERES=?, EMP_MAX_PEDIDOS_MES=? "
                    "WHERE UPPER(EMP_PLAN)=?",
                    [plan['max_usuarios'], plan['max_choferes'], plan['max_pedidos_mes'], plan['codigo']])
        except Exception:
            pass
        _precio_cache.pop(plan['codigo'], None)
    return plan


# ========================================
# LIMITES DE PLAN
# ========================================
def inicio_mes(d=None, emp_id=None):
    d = d or hoy(emp_id)
    return d.replace(day=1).isoformat()


def uso_actual(emp_id, recurso):
    if recurso == 'choferes':
        # Los datos de muestra del alta no ocupan lugar del plan (datos_muestra.py).
        r = query("SELECT COUNT(*) AS N FROM CHOFERES WHERE EMP_ID=? "
                  "AND UPPER(COALESCE(CHO_ESTATUS,'ACTIVO')) <> 'INACTIVO' "
                  "AND COALESCE(CHO_MUESTRA,'N') <> 'S'", [emp_id])
    elif recurso == 'pedidos_mes':
        r = query("SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? "
                  "AND COALESCE(PED_MUESTRA,'N') <> 'S'",
                  [emp_id, inicio_mes(emp_id=emp_id)])
    elif recurso == 'usuarios':
        r = query("SELECT COUNT(*) AS N FROM USUARIOS WHERE USU_EMP_ID=? "
                  "AND USU_ROL IN ('admin','operacion') AND COALESCE(USU_ACTIVO,'S')='S'", [emp_id])
    else:
        raise ValueError(f'Recurso desconocido: {recurso}')
    if not r:
        return 0
    row = r[0]
    return int(row.get('N', row.get('n', 0)) or 0)


def verificar_limite(emp_id, recurso, incremento=1):
    """None si el alta cabe en el plan; si no, dict con el error 402 y el plan sugerido."""
    if not emp_id:
        return None
    plan = plan_de_empresa(emp_id)
    if not plan:
        return None
    maximo = plan.get(RECURSOS[recurso]['campo'])
    if maximo is None:
        return None  # ilimitado de verdad
    usado = uso_actual(emp_id, recurso)
    if usado + incremento <= maximo:
        return None
    etiqueta = RECURSOS[recurso]['etiqueta']
    sig = plan_siguiente(plan['codigo'])
    if sig:
        tope_sig = sig.get(RECURSOS[recurso]['campo'])
        tope_txt = 'sin limite' if tope_sig is None else f'hasta {tope_sig:,}'
        # Precio del plan siguiente en la moneda en que se le cobra a la empresa.
        moneda_sig, precio_sig = 'MXN', sig['precio']
        try:
            from paises import pais_empresa
            from precios_mundo import moneda_cobro, precio_plan
            moneda_sig = moneda_cobro(pais_empresa(emp_id))
            if moneda_sig != 'MXN':
                precio_sig = precio_plan(sig['codigo'], moneda_sig) or sig['precio']
        except Exception:
            moneda_sig, precio_sig = 'MXN', sig['precio']
        if moneda_sig == 'MXN':
            mensaje = (f"Tu plan {plan['nombre']} incluye hasta {maximo:,} {etiqueta} y ya usas {usado:,}. "
                       f"Sube a {sig['nombre']} (${sig['precio']:,.0f} MXN/mes, {tope_txt}) para seguir.")
        else:
            mensaje = (f"Tu plan {plan['nombre']} incluye hasta {maximo:,} {etiqueta} y ya usas {usado:,}. "
                       f"Sube a {sig['nombre']} ({precio_sig:,.0f} {moneda_sig}/mes, {tope_txt}) para seguir.")
        sugerido = {'codigo': sig['codigo'], 'nombre': sig['nombre'], 'precio': precio_sig,
                    'moneda': moneda_sig, 'limite': tope_sig}
    else:
        mensaje = (f"Tu plan {plan['nombre']} incluye hasta {maximo:,} {etiqueta} y ya usas {usado:,}. "
                   "Contacta a soporte para ampliarlo.")
        sugerido = None
    return {
        'success': False, 'error': mensaje, 'code': 'LIMITE_PLAN', 'recurso': recurso,
        'usado': usado, 'maximo': maximo, 'plan': plan['codigo'], 'plan_sugerido': sugerido,
        'upgrade_url': '/panel-admin.html#billing',
    }


def resumen_limites(emp_id):
    plan = plan_de_empresa(emp_id)
    out = {}
    for recurso, cfg in RECURSOS.items():
        maximo = plan.get(cfg['campo']) if plan else None
        try:
            usado = uso_actual(emp_id, recurso)
        except Exception:
            usado = 0
        out[recurso] = {'used': usado, 'max': maximo, 'ilimitado': maximo is None}
    return plan, out


# ========================================
# IDEMPOTENCIA DE EVENTOS
# ========================================
def _es_duplicado(exc):
    nombre = exc.__class__.__name__
    return nombre in ('IntegrityError', 'UniqueViolation') or 'unique' in str(exc).lower()


def reclamar_evento(proveedor, evento_id, tipo='', emp_id=None):
    """Registra el evento. True si es nuevo; False si ya se proceso (duplicado)."""
    try:
        execute("INSERT INTO SAAS_EVENTOS_PAGO (EVT_PROVEEDOR, EVT_EVENTO_ID, EVT_TIPO, EVT_EMP_ID, EVT_FECHA) "
                "VALUES (?, ?, ?, ?, ?)",
                [proveedor, str(evento_id), tipo or '', emp_id, datetime.utcnow().isoformat(timespec='seconds')])
        return True
    except Exception as e:
        if _es_duplicado(e):
            return False
        raise


def liberar_evento(proveedor, evento_id):
    """Si el procesamiento fallo, se libera para que la pasarela reintente."""
    try:
        execute("DELETE FROM SAAS_EVENTOS_PAGO WHERE EVT_PROVEEDOR=? AND EVT_EVENTO_ID=?",
                [proveedor, str(evento_id)])
    except Exception:
        pass


# ========================================
# SUSCRIPCION VIGENTE
# ========================================
def _invalidar(emp_id):
    try:
        from billing_service import invalidar_cache_licencia
        invalidar_cache_licencia(emp_id)
    except Exception:
        pass


def registrar_cobro(emp_id, monto, metodo, referencia=None, estatus='PAGADO', concepto='Mensualidad SaaS',
                    moneda='MXN', notas=None):
    """Inserta o actualiza (por referencia) un cobro en SAAS_COBROS."""
    sus = sus_actual(emp_id)
    sus_id = sus['SUS_ID'] if sus else 0
    ahora = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    aplicado = ahora if estatus == 'PAGADO' else None
    if referencia:
        prev = query("SELECT COB_ID FROM SAAS_COBROS WHERE EMP_ID=? AND COB_REFERENCIA_PAGO=? "
                     "ORDER BY COB_ID DESC LIMIT 1", [emp_id, referencia])
        if prev:
            execute("UPDATE SAAS_COBROS SET COB_ESTATUS=?, COB_MONTO=?, COB_FECHA_APLICADO=?, "
                    "COB_NOTAS=COALESCE(?, COB_NOTAS) WHERE COB_ID=?",
                    [estatus, float(monto or 0), aplicado, notas, prev[0]['COB_ID']])
            return prev[0]['COB_ID']
    execute("INSERT INTO SAAS_COBROS (SUS_ID, EMP_ID, COB_MONTO, COB_MONEDA, COB_CONCEPTO, COB_ESTATUS, "
            "COB_METODO_PAGO, COB_REFERENCIA_PAGO, COB_FECHA_COBRO, COB_FECHA_APLICADO, COB_NOTAS) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [sus_id, emp_id, float(monto or 0), (moneda or 'MXN').upper(), concepto, estatus, metodo,
             referencia or '', ahora, aplicado, notas])
    return None


def activar_periodo(emp_id, plan_codigo, metodo, fin, stripe_sub=None, stripe_customer=None, mp_sub=None,
                    notas=None):
    """Deja la suscripcion vigente del tenant ACTIVA hasta `fin` (fija la fecha, nunca la suma).

    Reutiliza la suscripcion existente; solo crea una nueva si no hay ninguna
    o la ultima ya estaba cancelada y vencida.
    """
    plan = get_plan(plan_codigo) or plan_de_empresa(emp_id) or get_plan('STARTER')
    fin_txt = fin.isoformat() if isinstance(fin, date) else str(fin)
    sus = sus_actual(emp_id)
    hoy_txt = hoy(emp_id).isoformat()
    nueva = (sus is None or (
        (sus.get('SUS_ESTADO') or '').upper() == 'CANCELADA'
        and (parse_fecha(sus.get('SUS_FECHA_FIN')) or hoy(emp_id)) < hoy(emp_id)))
    if nueva:
        execute(
            "INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, SUS_FECHA_FIN, "
            "SUS_FECHA_PROXIMO_COBRO, SUS_METODO_PAGO, SUS_STRIPE_SUBSCRIPTION_ID, SUS_STRIPE_CUSTOMER_ID, "
            "SUS_MP_SUBSCRIPTION_ID, SUS_CANCELAR_AL_FIN, SUS_ULTIMO_PAGO, SUS_NOTAS) "
            "VALUES (?, ?, 'ACTIVA', ?, ?, ?, ?, ?, ?, ?, 'N', ?, ?)",
            [emp_id, plan['plan_id'] or 1, hoy_txt, fin_txt, fin_txt, metodo, stripe_sub, stripe_customer,
             mp_sub, hoy_txt, notas])
    else:
        inicio = hoy_txt if (sus.get('SUS_ESTADO') or '').upper() in ('TRIAL', 'CANCELADA') else None
        execute(
            "UPDATE SAAS_SUSCRIPCIONES SET PLAN_ID=?, SUS_ESTADO='ACTIVA', SUS_FECHA_FIN=?, "
            "SUS_FECHA_PROXIMO_COBRO=?, SUS_METODO_PAGO=?, "
            "SUS_FECHA_INICIO=COALESCE(?, SUS_FECHA_INICIO), "
            "SUS_STRIPE_SUBSCRIPTION_ID=COALESCE(?, SUS_STRIPE_SUBSCRIPTION_ID), "
            "SUS_STRIPE_CUSTOMER_ID=COALESCE(?, SUS_STRIPE_CUSTOMER_ID), "
            "SUS_MP_SUBSCRIPTION_ID=COALESCE(?, SUS_MP_SUBSCRIPTION_ID), "
            "SUS_MORA_DESDE=NULL, SUS_ULTIMO_PAGO=?, "
            "SUS_NOTAS=COALESCE(SUS_NOTAS,'') || ? WHERE SUS_ID=?",
            [plan['plan_id'] or sus.get('PLAN_ID') or 1, fin_txt, fin_txt, metodo, inicio, stripe_sub,
             stripe_customer, mp_sub, hoy_txt, f' | {notas}' if notas else '', sus['SUS_ID']])
    _reactivar_empresa(emp_id)
    sync_limites_empresa(emp_id, plan)
    _invalidar(emp_id)
    return sus_actual(emp_id)


def _reactivar_empresa(emp_id):
    """Un pago reactiva la cuenta, salvo una suspension manual del superadmin."""
    try:
        rows = query("SELECT EMP_ESTATUS, EMP_SUSPENSION_MOTIVO FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    except Exception:
        rows = query("SELECT EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    if not rows:
        return
    est = (rows[0].get('EMP_ESTATUS') or 'ACTIVA').upper()
    motivo = rows[0].get('EMP_SUSPENSION_MOTIVO')
    if est == 'SUSPENDIDA' and not motivo_pagable(motivo):
        print(f'[BILLING] emp {emp_id}: pago recibido pero suspension manual ({motivo}); sigue suspendida')
        return
    if est in ('ACTIVA', 'SUSPENDIDA'):
        try:
            execute("UPDATE EMPRESAS SET EMP_ESTATUS='ACTIVA', EMP_SUSPENSION_MOTIVO=NULL WHERE EMP_ID=?", [emp_id])
        except Exception:
            execute("UPDATE EMPRESAS SET EMP_ESTATUS='ACTIVA' WHERE EMP_ID=?", [emp_id])


def extender_un_mes(emp_id, plan_codigo, metodo, monto=None, referencia=None, moneda='MXN', concepto=None,
                    mp_sub=None):
    """Pago unico confirmado (OXXO, Mercado Pago, manual): +1 mes desde max(fin, hoy)."""
    sus = sus_actual(emp_id)
    base = hoy(emp_id)
    if sus and (sus.get('SUS_ESTADO') or '').upper() in ('ACTIVA', 'TRIAL', 'EN_MORA'):
        fin = parse_fecha(sus.get('SUS_FECHA_FIN'))
        if fin and fin > base:
            base = fin
    nuevo_fin = sumar_meses(base, 1)
    activar_periodo(emp_id, plan_codigo, metodo, nuevo_fin, mp_sub=mp_sub)
    if monto is not None:
        registrar_cobro(emp_id, monto, metodo, referencia, 'PAGADO',
                        concepto or f'Mensualidad plan {plan_codigo} hasta {nuevo_fin.isoformat()}', moneda)
    return nuevo_fin


def marcar_mora(emp_id, motivo='pago_fallido'):
    """Cobro fallido: EN_MORA con fecha. La cuenta sigue operando GRACIA_MORA_DIAS
    mientras la pasarela reintenta; despues el barrido la suspende."""
    sus = sus_actual(emp_id)
    if not sus:
        return
    if (sus.get('SUS_ESTADO') or '').upper() == 'EN_MORA' and sus.get('SUS_MORA_DESDE'):
        return  # conserva la fecha del primer fallo
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='EN_MORA', SUS_MORA_DESDE=?, "
            "SUS_NOTAS=COALESCE(SUS_NOTAS,'') || ? WHERE SUS_ID=?",
            [hoy(emp_id).isoformat(), f' | mora ({motivo})', sus['SUS_ID']])
    _invalidar(emp_id)


def programar_cancelacion(emp_id, cancelar=True):
    sus = sus_actual(emp_id)
    if not sus:
        return None
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_CANCELAR_AL_FIN=? WHERE SUS_ID=?",
            ['S' if cancelar else 'N', sus['SUS_ID']])
    _invalidar(emp_id)
    return sus_actual(emp_id)


def cerrar_suscripcion(emp_id, motivo='cancelada'):
    """La suscripcion termina; el acceso sigue hasta SUS_FECHA_FIN (ya pagado)."""
    sus = sus_actual(emp_id)
    if not sus:
        return
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='CANCELADA', SUS_CANCELAR_AL_FIN='S', "
            "SUS_NOTAS=COALESCE(SUS_NOTAS,'') || ? WHERE SUS_ID=?", [f' | fin ({motivo})', sus['SUS_ID']])
    _invalidar(emp_id)


def emp_por_stripe_sub(sub_id):
    if not sub_id:
        return None
    rows = query("SELECT EMP_ID FROM SAAS_SUSCRIPCIONES WHERE SUS_STRIPE_SUBSCRIPTION_ID=? "
                 "ORDER BY SUS_ID DESC LIMIT 1", [sub_id])
    return int(rows[0]['EMP_ID']) if rows else None


def emp_por_mp_sub(preapproval_id):
    if not preapproval_id:
        return None
    rows = query("SELECT EMP_ID FROM SAAS_SUSCRIPCIONES WHERE SUS_MP_SUBSCRIPTION_ID=? "
                 "ORDER BY SUS_ID DESC LIMIT 1", [str(preapproval_id)])
    return int(rows[0]['EMP_ID']) if rows else None


def _emp_existe(emp_id):
    try:
        return bool(query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ID=?", [emp_id]))
    except Exception:
        return False


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ========================================
# CORREOS DE COBRO (Resend)
# ========================================
def _app_url():
    return (os.environ.get('APP_URL') or 'https://lastmile-platform.onrender.com').rstrip('/')


def _email_admin(emp_id):
    try:
        rows = query("SELECT EMP_EMAIL, EMP_NOMBRE FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        nombre = rows[0].get('EMP_NOMBRE') if rows else ''
        email = (rows[0].get('EMP_EMAIL') or '').strip() if rows else ''
        if not email:
            u = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_EMP_ID=? AND USU_ROL='admin' "
                      "AND COALESCE(USU_EMAIL,'')<>'' ORDER BY USU_ID LIMIT 1", [emp_id])
            email = (u[0].get('USU_EMAIL') or '').strip() if u else ''
        return email, nombre or ''
    except Exception:
        return '', ''


_PLANTILLAS = {
    'pago_recibido': ('Recibimos tu pago - Last Mile',
                      '<p>Recibimos tu pago de <strong>{monto}</strong> del plan {plan}. '
                      'Tu servicio queda activo hasta el <strong>{fin}</strong>.</p>'),
    'pago_fallido': ('No pudimos cobrar tu plan - Last Mile',
                     '<p>No pudimos procesar el cobro de tu plan {plan}. Reintentaremos hasta 3 veces '
                     'en los proximos 7 dias. Para evitar la pausa de tu cuenta, actualiza tu metodo de pago '
                     'en <a href="{url}">tu panel</a>.</p>'),
    'aviso_vencimiento': ('Tu plan vence pronto - Last Mile',
                          '<p>Tu plan {plan} vence el <strong>{fin}</strong>. {detalle} '
                          'Puedes revisarlo en <a href="{url}">tu panel</a>.</p>'),
    'cuenta_pausada': ('Tu cuenta fue pausada por falta de pago - Last Mile',
                       '<p>Tu cuenta se pauso porque no recibimos el pago de tu plan {plan}. '
                       'Tus datos se conservan 30 dias. Entra a <a href="{url}">tu panel</a> y paga para '
                       'reactivarla al momento.</p>'),
}


def _servicio_email():
    """El EmailService (Resend) de la instancia global de notificaciones."""
    from notification_service import notification_service
    return notification_service.email


def enviar_correo_cobro(emp_id, tipo, **ctx):
    """Envia el correo y devuelve el estado REAL: enviado / no_configurado / sin_destinatario / error."""
    try:
        email_service = _servicio_email()
    except Exception as e:
        return {'enviado': False, 'estado': 'error', 'detalle': str(e)[:100]}
    email, nombre = _email_admin(emp_id)
    if not email:
        return {'enviado': False, 'estado': 'sin_destinatario'}
    if not getattr(email_service, 'enabled', False):
        print(f'[BILLING] correo {tipo} a emp {emp_id} NO enviado: RESEND_API_KEY no configurada')
        return {'enviado': False, 'estado': 'no_configurado'}
    if tipo not in _PLANTILLAS:
        return {'enviado': False, 'estado': 'error', 'detalle': f'plantilla {tipo} inexistente'}
    # En el idioma de la empresa (EMP_IDIOMA): el aviso de cobro lo lee su admin.
    from idiomas import idioma_empresa, traducir
    from correos_i18n import correo_cobro
    lang = idioma_empresa(emp_id)
    datos = {'plan': '', 'monto': '', 'fin': '', 'detalle': '', 'url': _app_url() + '/panel-admin.html#billing'}
    datos.update({k: v for k, v in ctx.items() if v is not None})
    if datos.get('detalle'):
        datos['detalle'] = traducir(datos['detalle'], lang)[0]
    asunto, html = correo_cobro(lang, tipo, nombre, datos)
    try:
        res = email_service.send(to=email, subject=asunto, html_body=html)
    except Exception as e:
        return {'enviado': False, 'estado': 'error', 'detalle': str(e)[:100]}
    ok = bool(res and res.get('success'))
    return {'enviado': ok, 'estado': 'enviado' if ok else 'error',
            'detalle': None if ok else (res or {}).get('error')}


# ========================================
# STRIPE
# ========================================
_precio_cache = {}


def stripe_habilitado():
    return bool(os.environ.get('STRIPE_SECRET_KEY'))


def _stripe():
    import stripe
    stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
    return stripe


def lookup_key_plan(codigo, moneda=MONEDA):
    """lastmile_<plan>_mensual_<moneda> (el de MXN es el mismo de siempre)."""
    return f'lastmile_{codigo.lower()}_mensual_{(moneda or MONEDA).lower()}'


def asegurar_precio_stripe(stripe, codigo, nombre, precio_mxn, moneda=MONEDA):
    """Producto + precio mensual del plan en `moneda` (MXN por defecto), idempotente
    (product id fijo y lookup_key por moneda).

    Si el precio cambio, crea uno nuevo y le transfiere el lookup_key. Fuera de
    Mexico, con Stripe Tax encendido, el precio es "sin impuestos" (exclusive):
    Stripe suma el IVA/VAT/GST que toque segun la direccion del cliente.
    """
    moneda = (moneda or MONEDA).lower()
    unit_amount = to_minor_units(precio_mxn, moneda)
    key = lookup_key_plan(codigo, moneda)
    from precios_mundo import stripe_tax_activo
    tax_behavior = 'exclusive' if (moneda != MONEDA and stripe_tax_activo()) else None
    existentes = stripe.Price.list(lookup_keys=[key], active=True, limit=1)
    datos = existentes.get('data') if isinstance(existentes, dict) else getattr(existentes, 'data', [])
    if datos:
        precio = datos[0]
        if (int(precio['unit_amount'] or 0) == unit_amount and (precio.get('currency') or MONEDA) == moneda
                and (not tax_behavior or precio.get('tax_behavior') == tax_behavior)):
            return precio['id']
    product_id = f'lastmile_plan_{codigo.lower()}'
    try:
        stripe.Product.retrieve(product_id)
    except Exception:
        stripe.Product.create(id=product_id, name=f'Last Mile - Plan {nombre}',
                              metadata={'plan': codigo, 'platform': 'last-mile-delivery'})
    extra = {'tax_behavior': tax_behavior} if tax_behavior else {}
    precio = stripe.Price.create(
        product=product_id, unit_amount=unit_amount, currency=moneda,
        recurring={'interval': 'month'}, lookup_key=key, transfer_lookup_key=True,
        metadata={'plan': codigo, 'platform': 'last-mile-delivery'}, **extra)
    return precio['id']


def stripe_price_id(codigo, moneda=MONEDA):
    """STRIPE_PRICE_<PLAN> (MXN) o STRIPE_PRICE_<PLAN>_<MONEDA> si esta definida; si no,
    el precio por lookup_key (lo crea si falta)."""
    codigo = codigo.upper()
    moneda = (moneda or MONEDA).lower()
    env_nombre = f'STRIPE_PRICE_{codigo}' if moneda == MONEDA else f'STRIPE_PRICE_{codigo}_{moneda.upper()}'
    env = (os.environ.get(env_nombre) or '').strip()
    if env:
        return env
    clave = codigo if moneda == MONEDA else (codigo, moneda)
    if clave in _precio_cache:
        return _precio_cache[clave]
    plan = get_plan(codigo)
    if not plan:
        raise ValueError(f'Plan desconocido: {codigo}')
    if moneda == MONEDA:
        monto = plan['precio']
    else:
        from precios_mundo import precio_plan
        monto = precio_plan(codigo, moneda.upper())
    pid = asegurar_precio_stripe(_stripe(), codigo, plan['nombre'], monto, moneda)
    _precio_cache[clave] = pid
    return pid


def _region_cobro(emp_id):
    """(pais, moneda en minusculas, recurrentes, pago_unico) del cobro del plan."""
    from paises import pais_empresa
    from precios_mundo import moneda_cobro, metodos_stripe
    pais = pais_empresa(emp_id)
    rec, unico = metodos_stripe(pais)
    return pais, moneda_cobro(pais).lower(), rec, unico


def metodo_stripe_valido(emp_id, metodo):
    _pais, _moneda, rec, unico = _region_cobro(emp_id)
    return metodo in rec or metodo in unico


def _impuestos_stripe(params, pais, customer=None):
    """Stripe Tax fuera de Mexico (STRIPE_TAX_ENABLED): calcula IVA/VAT/GST y pide
    el numero fiscal del cliente (VAT, GST, ABN, EIN...) en el checkout."""
    from precios_mundo import stripe_tax_activo
    if pais == 'MX' or not stripe_tax_activo():
        return params
    params['automatic_tax'] = {'enabled': True}
    params['tax_id_collection'] = {'enabled': True}
    params['billing_address_collection'] = 'required'
    if customer:
        params['customer_update'] = {'address': 'auto', 'name': 'auto'}
    return params


def crear_checkout_stripe(emp_id, plan_codigo, metodo, success_url, cancel_url, email=''):
    """Checkout de Stripe.

    metodo='card' -> suscripcion mensual (Stripe Billing, solo tarjeta).
    metodo='oxxo' -> pago unico de 1 mes (mode=payment); al confirmarse extiende un mes.
    """
    stripe = _stripe()
    plan = get_plan(plan_codigo)
    if not plan or not plan['activo']:
        raise ValueError('Plan no disponible')
    meta = {'emp_id': str(emp_id), 'plan': plan['codigo'], 'origen': 'lastmile_saas'}
    # La pagina de pago de Stripe en el idioma de quien paga.
    from idiomas import idioma_respuesta, locale_stripe
    locale = locale_stripe(idioma_respuesta(emp_id))
    pais, moneda, recurrentes, unicos = _region_cobro(emp_id)
    if metodo != 'card' and metodo not in recurrentes and metodo not in unicos:
        raise ValueError('Metodo de pago no disponible en tu pais')
    if metodo in unicos and metodo != 'oxxo':
        # Pago unico de un mes con el metodo local (Konbini, Boleto, PIX,
        # Multibanco, TWINT, PayNow...): igual que OXXO, extiende un mes cuando
        # Stripe confirma el pago.
        from precios_mundo import precio_plan, opciones_unico
        monto = precio_plan(plan['codigo'], moneda.upper())
        tipo = f'mensualidad_{metodo}'
        params = dict(
            mode='payment', locale=locale, payment_method_types=[metodo],
            line_items=[{'price_data': {
                'currency': moneda, 'unit_amount': to_minor_units(monto, moneda),
                'product_data': {'name': f"Last Mile - Plan {plan['nombre']} (1 mes)"}},
                'quantity': 1}],
            customer_email=email or None, client_reference_id=str(emp_id),
            metadata={**meta, 'tipo': tipo, 'metodo': metodo},
            payment_intent_data={'metadata': {**meta, 'tipo': tipo, 'metodo': metodo}},
            success_url=success_url, cancel_url=cancel_url)
        opciones = opciones_unico(metodo)
        if opciones:
            params['payment_method_options'] = opciones
        sesion = stripe.checkout.Session.create(**_impuestos_stripe(params, pais))
        return {'url': sesion['url'], 'id': sesion['id'], 'modo': 'payment'}
    if metodo == 'oxxo':
        sesion = stripe.checkout.Session.create(
            mode='payment',
            locale=locale,
            payment_method_types=['oxxo'],
            line_items=[{'price_data': {
                'currency': MONEDA, 'unit_amount': to_minor_units(plan['precio'], MONEDA),
                'product_data': {'name': f"Last Mile - Plan {plan['nombre']} (1 mes)"}},
                'quantity': 1}],
            payment_method_options={'oxxo': {'expires_after_days': 3}},
            customer_email=email or None,
            client_reference_id=str(emp_id),
            metadata={**meta, 'tipo': 'mensualidad_oxxo'},
            payment_intent_data={'metadata': {**meta, 'tipo': 'mensualidad_oxxo'}},
            success_url=success_url, cancel_url=cancel_url)
        return {'url': sesion['url'], 'id': sesion['id'], 'modo': 'payment'}

    sus = sus_actual(emp_id)
    sub_id = (sus or {}).get('SUS_STRIPE_SUBSCRIPTION_ID')
    if sub_id and (sus.get('SUS_ESTADO') or '').upper() in ('ACTIVA', 'EN_MORA'):
        return cambiar_plan_stripe(emp_id, sus, plan)

    # Mexico: solo tarjeta, como siempre. Fuera: la tarjeta mas los debitos
    # locales que Stripe admite en suscripcion (SEPA, Bacs, BECS, ACH, iDEAL,
    # Bancontact), o solo el que se eligio.
    if pais == 'MX':
        tipos = ['card']
    else:
        tipos = list(recurrentes) if metodo == 'card' else [metodo]
    params = dict(
        mode='subscription',
        locale=locale,
        payment_method_types=tipos,
        line_items=[{'price': stripe_price_id(plan['codigo'], moneda), 'quantity': 1}],
        client_reference_id=str(emp_id),
        metadata=meta,
        subscription_data={'metadata': meta},
        success_url=success_url, cancel_url=cancel_url)
    customer = (sus or {}).get('SUS_STRIPE_CUSTOMER_ID')
    if customer:
        params['customer'] = customer
    elif email:
        params['customer_email'] = email
    sesion = stripe.checkout.Session.create(**_impuestos_stripe(params, pais, customer))
    return {'url': sesion['url'], 'id': sesion['id'], 'modo': 'subscription'}


def cambiar_plan_stripe(emp_id, sus, plan):
    """Cambio de plan en una suscripcion activa (pagos.html seccion 6):
    upgrade inmediato con prorrateo cobrado al momento; downgrade al siguiente ciclo.
    El plan se aplica en el tenant cuando llega invoice.paid."""
    stripe = _stripe()
    sub_id = sus['SUS_STRIPE_SUBSCRIPTION_ID']
    actual = get_plan_por_id(sus.get('PLAN_ID')) or plan_de_empresa(emp_id)
    if actual and actual['codigo'] == plan['codigo']:
        return {'url': None, 'id': sub_id, 'modo': 'sin_cambio',
                'mensaje': f"Ya tienes el plan {plan['nombre']}"}
    sub = stripe.Subscription.retrieve(sub_id)
    item_id = sub['items']['data'][0]['id']
    upgrade = not actual or plan['precio'] > actual['precio']
    _pais, moneda, _rec, _unico = _region_cobro(emp_id)
    stripe.Subscription.modify(
        sub_id,
        items=[{'id': item_id, 'price': stripe_price_id(plan['codigo'], moneda)}],
        proration_behavior='always_invoice' if upgrade else 'none',
        cancel_at_period_end=False,
        metadata={'emp_id': str(emp_id), 'plan': plan['codigo'], 'origen': 'lastmile_saas'})
    programar_cancelacion(emp_id, False)
    msg = (f"Cambio a {plan['nombre']} aplicado; se cobra la diferencia prorrateada." if upgrade else
           f"Cambio a {plan['nombre']} programado para tu siguiente ciclo de facturacion.")
    return {'url': None, 'id': sub_id, 'modo': 'upgrade' if upgrade else 'downgrade', 'mensaje': msg}


def crear_portal_stripe(emp_id, return_url):
    sus = sus_actual(emp_id)
    customer = (sus or {}).get('SUS_STRIPE_CUSTOMER_ID')
    if not customer:
        raise LookupError('Aun no tienes una tarjeta registrada con Stripe')
    from idiomas import idioma_respuesta, locale_stripe
    locale = locale_stripe(idioma_respuesta(emp_id))
    portal = {'customer': customer, 'return_url': return_url}
    if locale != 'auto':
        portal['locale'] = locale
    sesion = _stripe().billing_portal.Session.create(**portal)
    return sesion['url']


def cancelar_en_pasarela(emp_id, cancelar=True):
    """Cancela (o reanuda) al final del periodo en la pasarela. Devuelve el proveedor usado."""
    sus = sus_actual(emp_id)
    if not sus:
        raise LookupError('No hay suscripcion')
    metodo = (sus.get('SUS_METODO_PAGO') or '').upper()
    if metodo == 'STRIPE' and sus.get('SUS_STRIPE_SUBSCRIPTION_ID'):
        _stripe().Subscription.modify(sus['SUS_STRIPE_SUBSCRIPTION_ID'], cancel_at_period_end=bool(cancelar))
        proveedor = 'stripe'
    elif metodo == 'MERCADOPAGO' and sus.get('SUS_MP_SUBSCRIPTION_ID'):
        if not cancelar:
            raise ValueError('Mercado Pago no permite reanudar una suscripcion cancelada; contrata de nuevo.')
        from paises import pais_empresa
        _mp('PUT', f"/preapproval/{sus['SUS_MP_SUBSCRIPTION_ID']}", {'status': 'cancelled'},
            pais=pais_empresa(emp_id))
        proveedor = 'mercadopago'
    else:
        proveedor = 'sin_renovacion_automatica'
    programar_cancelacion(emp_id, cancelar)
    return proveedor


def _meta_de_factura(inv):
    """Metadata de la suscripcion copiada en la factura (varias versiones de la API)."""
    for ruta in (('subscription_details', 'metadata'),
                 ('parent', 'subscription_details', 'metadata')):
        obj = inv
        for k in ruta:
            obj = (obj or {}).get(k) if isinstance(obj, dict) else None
        if obj:
            return obj
    for linea in ((inv.get('lines') or {}).get('data') or []):
        if linea.get('metadata'):
            return linea['metadata']
    return {}


def _sub_de_factura(inv):
    sub = inv.get('subscription')
    if not sub:
        sub = (((inv.get('parent') or {}).get('subscription_details') or {}).get('subscription'))
    if isinstance(sub, dict):
        sub = sub.get('id')
    return sub


def _plan_de_factura(inv, meta):
    if meta.get('plan'):
        return str(meta['plan']).upper()
    for linea in ((inv.get('lines') or {}).get('data') or []):
        if (linea.get('amount') or 0) < 0:
            continue
        price = linea.get('price') or (linea.get('pricing') or {}).get('price_details') or {}
        pm = (price.get('metadata') or {}) if isinstance(price, dict) else {}
        if pm.get('plan'):
            return str(pm['plan']).upper()
        lk = price.get('lookup_key') if isinstance(price, dict) else None
        for codigo in PLANES_DEFAULT:
            if lk == lookup_key_plan(codigo) or str(lk or '').startswith(f'lastmile_{codigo.lower()}_mensual_'):
                return codigo
    return None


def _fin_de_factura(inv):
    finales = [((linea.get('period') or {}).get('end')) for linea in ((inv.get('lines') or {}).get('data') or [])]
    finales = [f for f in finales if f]
    ts = max(finales) if finales else inv.get('period_end')
    return fecha_de_timestamp(ts)


def _emp_de_factura(inv):
    sub_id = _sub_de_factura(inv)
    emp = emp_por_stripe_sub(sub_id)
    meta = _meta_de_factura(inv)
    if not emp:
        emp = _int(meta.get('emp_id'))
    if not emp and sub_id and stripe_habilitado():
        try:
            sub = _stripe().Subscription.retrieve(sub_id)
            meta = dict(sub.get('metadata') or {}) or meta
            emp = _int(meta.get('emp_id'))
        except Exception as e:
            print(f'[BILLING] no se pudo leer la suscripcion {sub_id}: {e}')
    return emp, sub_id, meta


def procesar_evento_stripe(event):
    """Aplica un evento de Stripe ya verificado. Devuelve (respuesta, status_http)."""
    evt_id = event.get('id')
    tipo = event.get('type', '')
    obj = (event.get('data') or {}).get('object') or {}
    if not evt_id:
        return {'error': 'Evento sin id'}, 400
    if not reclamar_evento('stripe', evt_id, tipo):
        return {'received': True, 'duplicado': True}, 200
    try:
        resultado = _aplicar_evento_stripe(tipo, obj)
    except Exception as e:
        liberar_evento('stripe', evt_id)
        print(f'[BILLING] error procesando {tipo} {evt_id}: {type(e).__name__}: {e}')
        return {'error': 'Error procesando evento'}, 500
    if resultado.get('sin_tenant'):
        liberar_evento('stripe', evt_id)
    return {'received': True, **resultado}, 200


def _metodo_unico(obj):
    """'OXXO' (como siempre) o el metodo local del pago unico (KONBINI, BOLETO...)."""
    m = ((obj.get('metadata') or {}).get('metodo') or 'oxxo')
    return str(m).upper()


def _pago_unico_stripe(emp_id, plan, pi_id, monto_minor, moneda, metodo='OXXO'):
    """Mensualidad pagada como pago unico (OXXO u otro metodo local). Idempotente por PaymentIntent."""
    clave = f'pi:{pi_id}'
    if not reclamar_evento('stripe', clave, 'mensualidad', emp_id):
        return {'accion': 'ya_aplicado'}
    monto = from_minor_units(monto_minor or 0, moneda or MONEDA)
    try:
        fin = extender_un_mes(emp_id, plan, metodo, float(monto), pi_id, (moneda or MONEDA).upper())
    except Exception:
        liberar_evento('stripe', clave)
        raise
    enviar_correo_cobro(emp_id, 'pago_recibido', monto=f'${monto:,.2f} {(moneda or MONEDA).upper()}',
                        plan=plan, fin=fin.isoformat())
    return {'accion': 'mes_extendido', 'fin': fin.isoformat()}


def _aplicar_evento_stripe(tipo, obj):
    if tipo == 'checkout.session.completed':
        meta = obj.get('metadata') or {}
        emp_id = _int(meta.get('emp_id')) or _int(obj.get('client_reference_id'))
        if not emp_id or not _emp_existe(emp_id):
            return {'sin_tenant': True}
        plan = (meta.get('plan') or plan_de_empresa(emp_id)['codigo']).upper()
        if obj.get('mode') == 'subscription':
            sub_id = obj.get('subscription')
            sub_id = sub_id.get('id') if isinstance(sub_id, dict) else sub_id
            customer = obj.get('customer')
            customer = customer.get('id') if isinstance(customer, dict) else customer
            sus = sus_actual(emp_id)
            fin_actual = parse_fecha((sus or {}).get('SUS_FECHA_FIN'))
            if obj.get('payment_status') == 'paid':
                # El periodo exacto lo fija invoice.paid; aqui solo se asegura acceso
                # inmediato aunque invoice.paid llegue despues.
                fin = max(fin_actual or hoy(emp_id), sumar_meses(hoy(emp_id), 1))
                activar_periodo(emp_id, plan, 'STRIPE', fin, stripe_sub=sub_id, stripe_customer=customer)
                return {'accion': 'suscripcion_activada'}
            if sus:
                execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_STRIPE_SUBSCRIPTION_ID=?, SUS_STRIPE_CUSTOMER_ID=? "
                        "WHERE SUS_ID=?", [sub_id, customer, sus['SUS_ID']])
            return {'accion': 'suscripcion_vinculada'}
        if obj.get('mode') != 'payment':
            return {'accion': 'ignorado', 'motivo': f"mode={obj.get('mode')}"}
        pi = obj.get('payment_intent')
        pi = pi.get('id') if isinstance(pi, dict) else pi
        metodo = _metodo_unico(obj)
        if obj.get('payment_status') == 'paid':
            return _pago_unico_stripe(emp_id, plan, pi or obj.get('id'), obj.get('amount_total'),
                                      obj.get('currency'), metodo)
        # OXXO (o Konbini, Boleto...): ficha generada, pendiente de pago.
        moneda_ficha = obj.get('currency') or MONEDA
        registrar_cobro(emp_id, float(from_minor_units(obj.get('amount_total') or 0, moneda_ficha)),
                        metodo, pi or obj.get('id'), 'PENDIENTE',
                        f'Ficha {"OXXO" if metodo == "OXXO" else metodo.title()} plan {plan}',
                        moneda_ficha.upper())
        return {'accion': 'oxxo_pendiente' if metodo == 'OXXO' else 'pago_unico_pendiente'}

    if tipo == 'checkout.session.async_payment_succeeded':
        meta = obj.get('metadata') or {}
        emp_id = _int(meta.get('emp_id')) or _int(obj.get('client_reference_id'))
        if not emp_id or not _emp_existe(emp_id):
            return {'sin_tenant': True}
        plan = (meta.get('plan') or plan_de_empresa(emp_id)['codigo']).upper()
        pi = obj.get('payment_intent')
        pi = pi.get('id') if isinstance(pi, dict) else pi
        return _pago_unico_stripe(emp_id, plan, pi or obj.get('id'), obj.get('amount_total'), obj.get('currency'),
                                  _metodo_unico(obj))

    if tipo == 'checkout.session.async_payment_failed':
        meta = obj.get('metadata') or {}
        emp_id = _int(meta.get('emp_id')) or _int(obj.get('client_reference_id'))
        if not emp_id:
            return {'sin_tenant': True}
        pi = obj.get('payment_intent')
        pi = pi.get('id') if isinstance(pi, dict) else pi
        metodo = _metodo_unico(obj)
        moneda_ficha = obj.get('currency') or MONEDA
        registrar_cobro(emp_id, float(from_minor_units(obj.get('amount_total') or 0, moneda_ficha)),
                        metodo, pi or obj.get('id'), 'FALLIDO',
                        'Ficha OXXO vencida sin pago' if metodo == 'OXXO' else f'Pago {metodo.title()} vencido sin pago',
                        moneda_ficha.upper())
        return {'accion': 'oxxo_vencido' if metodo == 'OXXO' else 'pago_unico_vencido'}

    if tipo == 'invoice.paid':
        emp_id, sub_id, meta = _emp_de_factura(obj)
        if not emp_id or not _emp_existe(emp_id):
            return {'sin_tenant': True}
        plan = _plan_de_factura(obj, meta) or plan_de_empresa(emp_id)['codigo']
        fin = _fin_de_factura(obj) or sumar_meses(hoy(emp_id), 1)
        customer = obj.get('customer')
        customer = customer.get('id') if isinstance(customer, dict) else customer
        activar_periodo(emp_id, plan, 'STRIPE', fin, stripe_sub=sub_id, stripe_customer=customer)
        moneda = obj.get('currency') or MONEDA
        monto = from_minor_units(obj.get('amount_paid') or 0, moneda)
        if monto > 0:
            ref = obj.get('payment_intent')
            ref = ref.get('id') if isinstance(ref, dict) else ref
            registrar_cobro(emp_id, float(monto), 'STRIPE', ref or obj.get('id'), 'PAGADO',
                            f'Plan {plan} hasta {fin.isoformat()}', moneda.upper())
            enviar_correo_cobro(emp_id, 'pago_recibido', monto=f'${monto:,.2f} {moneda.upper()}', plan=plan,
                                fin=fin.isoformat())
        return {'accion': 'periodo_renovado', 'fin': fin.isoformat()}

    if tipo == 'invoice.payment_failed':
        emp_id, sub_id, meta = _emp_de_factura(obj)
        if not emp_id or not _emp_existe(emp_id):
            return {'sin_tenant': True}
        marcar_mora(emp_id, f"stripe intento {obj.get('attempt_count') or 1}")
        moneda = obj.get('currency') or MONEDA
        registrar_cobro(emp_id, float(from_minor_units(obj.get('amount_due') or 0, moneda)), 'STRIPE',
                        obj.get('id'), 'FALLIDO', 'Cobro de renovacion fallido', moneda.upper(),
                        notas=f"intento {obj.get('attempt_count') or 1}")
        plan = plan_de_empresa(emp_id)['codigo']
        correo = enviar_correo_cobro(emp_id, 'pago_fallido', plan=plan)
        # Stripe Smart Retries reintenta; si se agotan, llega subscription.deleted/updated(unpaid).
        return {'accion': 'en_mora', 'correo': correo['estado']}

    if tipo == 'customer.subscription.updated':
        sub_id = obj.get('id')
        emp_id = emp_por_stripe_sub(sub_id) or _int((obj.get('metadata') or {}).get('emp_id'))
        if not emp_id or not _emp_existe(emp_id):
            return {'sin_tenant': True}
        status = obj.get('status')
        programar_cancelacion(emp_id, bool(obj.get('cancel_at_period_end')))
        if status == 'past_due':
            marcar_mora(emp_id, 'stripe past_due')
        elif status == 'unpaid':
            from billing_service import suspender_licencia
            suspender_licencia(emp_id, 'stripe_impago')
            enviar_correo_cobro(emp_id, 'cuenta_pausada', plan=plan_de_empresa(emp_id)['codigo'])
        return {'accion': 'suscripcion_actualizada', 'status': status}

    if tipo == 'customer.subscription.deleted':
        sub_id = obj.get('id')
        emp_id = emp_por_stripe_sub(sub_id) or _int((obj.get('metadata') or {}).get('emp_id'))
        if not emp_id or not _emp_existe(emp_id):
            return {'sin_tenant': True}
        sus = sus_actual(emp_id) or {}
        razon = ((obj.get('cancellation_details') or {}).get('reason') or '')
        impago = razon == 'payment_failed' or (sus.get('SUS_ESTADO') or '').upper() == 'EN_MORA'
        cerrar_suscripcion(emp_id, 'stripe_impago' if impago else 'stripe_cancelada')
        if impago:
            from billing_service import suspender_licencia
            suspender_licencia(emp_id, 'stripe_impago')
            enviar_correo_cobro(emp_id, 'cuenta_pausada', plan=plan_de_empresa(emp_id)['codigo'])
            return {'accion': 'suspendida_por_impago'}
        return {'accion': 'cancelada_al_fin_del_periodo'}

    return {'accion': 'ignorado', 'tipo': tipo}


# ========================================
# MERCADO PAGO
# ========================================
MP_API = 'https://api.mercadopago.com'


def _mp_token(pais='MX'):
    """Cada cuenta de Mercado Pago cobra solo en su pais y su moneda: Mexico usa
    MP_ACCESS_TOKEN (como siempre); Argentina, Brasil, Chile, Colombia, Peru y
    Uruguay usan MP_ACCESS_TOKEN_<PAIS> de su propia cuenta."""
    pais = (pais or 'MX').upper()
    if pais == 'MX':
        return os.environ.get('MP_ACCESS_TOKEN', '')
    return os.environ.get(f'MP_ACCESS_TOKEN_{pais}', '')


def mp_habilitado(pais='MX'):
    return bool(_mp_token(pais))


def mp_secreto_webhook(pais='MX'):
    pais = (pais or 'MX').upper()
    if pais == 'MX':
        return os.environ.get('MP_WEBHOOK_SECRET', '')
    return os.environ.get(f'MP_WEBHOOK_SECRET_{pais}', '') or os.environ.get('MP_WEBHOOK_SECRET', '')


def _mp_request(metodo, ruta, payload=None, pais='MX'):
    """Llamada autenticada a la API de Mercado Pago. Devuelve el JSON o lanza RuntimeError."""
    import requests
    token = _mp_token(pais)
    if not token:
        raise RuntimeError('Mercado Pago no configurado')
    resp = requests.request(metodo, MP_API + ruta, json=payload, timeout=20,
                            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'})
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        raise RuntimeError(f"Mercado Pago {resp.status_code}: {str(data.get('message') or data)[:200]}")
    return data


def _mp(metodo, ruta, payload=None, pais='MX'):
    """_mp_request con la cuenta del pais (Mexico: la llamada de siempre)."""
    if (pais or 'MX').upper() == 'MX':
        return _mp_request(metodo, ruta, payload)
    return _mp_request(metodo, ruta, payload, pais=pais)


def _mp_notification_url(base_url, pais='MX'):
    url = (os.environ.get('MP_WEBHOOK_URL') or '').strip()
    if not url:
        url = base_url.rstrip('/') + '/api/billing/webhook/mercadopago'
    sep = '&' if '?' in url else '?'
    extra = '' if (pais or 'MX').upper() == 'MX' else f'&pais={pais.upper()}'
    return url + sep + 'source_news=webhooks' + extra


def ref_externa(emp_id, plan_codigo):
    return f'emp_{int(emp_id)}_{plan_codigo.upper()}'


def parse_ref_externa(ref):
    ref = str(ref or '')
    if not ref.startswith('emp_'):
        return None, None
    partes = ref.split('_')
    emp = _int(partes[1]) if len(partes) > 1 else None
    plan = partes[2].upper() if len(partes) > 2 and partes[2] else None
    return emp, plan


def crear_checkout_mp(emp_id, plan_codigo, recurrente, email, success_url, failure_url, base_url):
    """recurrente=True -> /preapproval (cobro mensual automatico);
    False -> /checkout/preferences (pago unico de un mes: tarjeta, OXXO, etc.)."""
    plan = get_plan(plan_codigo)
    if not plan or not plan['activo']:
        raise ValueError('Plan no disponible')
    if not email:
        raise ValueError('La empresa no tiene correo; Mercado Pago lo exige para el pagador')
    from paises import pais_empresa, datos as datos_pais
    pais = pais_empresa(emp_id)
    if pais != 'MX':
        return _crear_checkout_mp_pais(emp_id, plan, pais, datos_pais(pais), recurrente, email, success_url,
                                       failure_url, base_url)
    ref = ref_externa(emp_id, plan['codigo'])
    if recurrente:
        data = _mp_request('POST', '/preapproval', {
            'reason': f"Last Mile - Plan {plan['nombre']}",
            'external_reference': ref,
            'payer_email': email,
            'back_url': success_url,
            'status': 'pending',
            'auto_recurring': {
                'frequency': 1, 'frequency_type': 'months',
                'transaction_amount': float(plan['precio']), 'currency_id': 'MXN',
            },
            'notification_url': _mp_notification_url(base_url),
        })
        return {'url': data.get('init_point'), 'id': data.get('id'), 'modo': 'preapproval'}
    data = _mp_request('POST', '/checkout/preferences', {
        'items': [{'id': plan['codigo'], 'title': f"Last Mile - Plan {plan['nombre']} (1 mes)",
                   'quantity': 1, 'unit_price': float(plan['precio']), 'currency_id': 'MXN'}],
        'payer': {'email': email},
        'back_urls': {'success': success_url, 'failure': failure_url, 'pending': success_url},
        'auto_return': 'approved',
        'external_reference': ref,
        'notification_url': _mp_notification_url(base_url),
        'metadata': {'emp_id': int(emp_id), 'plan': plan['codigo'], 'origen': 'lastmile_saas'},
    })
    return {'url': data.get('init_point'), 'id': data.get('id'), 'modo': 'preference'}


def _crear_checkout_mp_pais(emp_id, plan, pais, dp, recurrente, email, success_url, failure_url, base_url):
    """Mercado Pago fuera de Mexico: la cuenta del pais, en su moneda y con el precio
    de la tabla por moneda (precios_mundo)."""
    from precios_mundo import precio_plan
    if not dp.get('mercado_pago'):
        raise ValueError('Mercado Pago no opera en tu pais; paga con Stripe')
    if not mp_habilitado(pais):
        raise ValueError('Mercado Pago no esta configurado para tu pais todavia; paga con Stripe')
    moneda = dp['moneda']
    monto = float(precio_plan(plan['codigo'], moneda))
    ref = ref_externa(emp_id, plan['codigo'])
    if recurrente:
        data = _mp('POST', '/preapproval', {
            'reason': f"Last Mile - Plan {plan['nombre']}", 'external_reference': ref,
            'payer_email': email, 'back_url': success_url, 'status': 'pending',
            'auto_recurring': {'frequency': 1, 'frequency_type': 'months',
                               'transaction_amount': monto, 'currency_id': moneda},
            'notification_url': _mp_notification_url(base_url, pais),
        }, pais=pais)
        return {'url': data.get('init_point'), 'id': data.get('id'), 'modo': 'preapproval'}
    data = _mp('POST', '/checkout/preferences', {
        'items': [{'id': plan['codigo'], 'title': f"Last Mile - Plan {plan['nombre']} (1 mes)",
                   'quantity': 1, 'unit_price': monto, 'currency_id': moneda}],
        'payer': {'email': email},
        'back_urls': {'success': success_url, 'failure': failure_url, 'pending': success_url},
        'auto_return': 'approved', 'external_reference': ref,
        'notification_url': _mp_notification_url(base_url, pais),
        'metadata': {'emp_id': int(emp_id), 'plan': plan['codigo'], 'origen': 'lastmile_saas', 'pais': pais},
    }, pais=pais)
    return {'url': data.get('init_point'), 'id': data.get('id'), 'modo': 'preference'}


def verificar_firma_mp(x_signature, x_request_id, data_id, secret):
    """Valida x-signature de Mercado Pago (formato oficial).

    Header: "ts=<ts>,v1=<hmac>". Manifest: "id:<data.id>;request-id:<x-request-id>;ts:<ts>;"
    (las partes ausentes se omiten); HMAC-SHA256 hex con la clave secreta del webhook.
    """
    if not secret or not x_signature:
        return False
    partes = {}
    for p in str(x_signature).split(','):
        if '=' in p:
            k, v = p.split('=', 1)
            partes[k.strip()] = v.strip()
    ts, v1 = partes.get('ts'), partes.get('v1')
    if not ts or not v1:
        return False
    did = str(data_id or '')
    if did.isalnum():
        did = did.lower()
    manifest = ''
    if did:
        manifest += f'id:{did};'
    if x_request_id:
        manifest += f'request-id:{x_request_id};'
    manifest += f'ts:{ts};'
    esperado = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, v1.lower())


def _monto_suficiente(monto, plan, moneda, emp_id=None):
    """El pago cubre el plan en la moneda que se le cobra a la empresa (MXN en
    Mexico, como siempre; la de su pais para las cuentas de Mercado Pago de
    Latinoamerica)."""
    if not plan:
        return False
    esperada = 'MXN'
    if emp_id:
        from paises import pais_empresa, datos as datos_pais
        pais = pais_empresa(emp_id)
        if pais != 'MX':
            esperada = datos_pais(pais)['moneda']
    if (moneda or 'MXN').upper() != esperada:
        return False
    try:
        if esperada == 'MXN':
            return to_minor_units(monto, 'mxn') >= to_minor_units(plan['precio'], 'mxn')
        from precios_mundo import precio_plan
        return to_minor_units(monto, esperada) >= to_minor_units(precio_plan(plan['codigo'], esperada), esperada)
    except (ValueError, TypeError):
        return False


def _aplicar_pago_mp(emp_id, plan_codigo, pago, mp_sub=None):
    """Pago aprobado de MP: extiende un mes (idempotente por payment id)."""
    pid = str(pago.get('id'))
    clave = f'payment:{pid}:approved'
    if not reclamar_evento('mercadopago', clave, 'payment', emp_id):
        return {'accion': 'ya_aplicado'}
    try:
        monto = pago.get('transaction_amount') or 0
        moneda = pago.get('currency_id') or 'MXN'
        plan = get_plan(plan_codigo) or plan_de_empresa(emp_id)
        if not _monto_suficiente(monto, plan, moneda, emp_id):
            registrar_cobro(emp_id, monto, 'MERCADOPAGO', pid, 'REVISION',
                            f'Monto {monto} {moneda} no cubre el plan', moneda)
            return {'accion': 'monto_insuficiente'}
        fin = extender_un_mes(emp_id, plan['codigo'], 'MERCADOPAGO', monto, pid, moneda, mp_sub=mp_sub)
    except Exception:
        liberar_evento('mercadopago', clave)
        raise
    enviar_correo_cobro(emp_id, 'pago_recibido', monto=f'${float(monto):,.2f} {moneda}', plan=plan['codigo'],
                        fin=fin.isoformat())
    return {'accion': 'mes_extendido', 'fin': fin.isoformat()}


def procesar_notificacion_mp(tipo, data_id, pais='MX'):
    """Aplica una notificacion de Mercado Pago (firma ya validada). Re-consulta el
    recurso en la API (con la cuenta del pais que la mando): el cuerpo de la
    notificacion nunca se toma como verdad."""
    tipo = (tipo or '').strip()
    pais = (pais or 'MX').upper()
    if not data_id:
        return {'accion': 'ignorado', 'motivo': 'sin data.id'}
    if tipo == 'payment':
        pago = _mp('GET', f'/v1/payments/{data_id}', pais=pais)
        status = pago.get('status') or ''
        emp_id, plan = parse_ref_externa(pago.get('external_reference'))
        meta = pago.get('metadata') or {}
        pre_id = meta.get('preapproval_id') or pago.get('preapproval_id')
        if not emp_id and pre_id:
            emp_id = emp_por_mp_sub(pre_id)
        if not emp_id or not _emp_existe(emp_id):
            return {'accion': 'ignorado', 'motivo': 'no es un cobro SaaS'}
        if status == 'approved':
            return _aplicar_pago_mp(emp_id, plan, pago, mp_sub=pre_id)
        if not reclamar_evento('mercadopago', f'payment:{data_id}:{status}', 'payment', emp_id):
            return {'accion': 'ya_aplicado'}
        monto = pago.get('transaction_amount') or 0
        if status in ('rejected', 'cancelled'):
            registrar_cobro(emp_id, monto, 'MERCADOPAGO', str(data_id), 'FALLIDO', f'Pago {status}')
            if pre_id or (sus_actual(emp_id) or {}).get('SUS_MP_SUBSCRIPTION_ID'):
                marcar_mora(emp_id, f'mp {status}')
                enviar_correo_cobro(emp_id, 'pago_fallido', plan=plan)
                return {'accion': 'en_mora'}
            return {'accion': 'pago_rechazado'}
        if status in ('charged_back', 'refunded'):
            registrar_cobro(emp_id, monto, 'MERCADOPAGO', str(data_id), 'REEMBOLSADO', f'Pago {status}')
            if status == 'charged_back':
                from billing_service import suspender_licencia
                suspender_licencia(emp_id, 'mp_contracargo')
            return {'accion': status}
        return {'accion': 'pendiente', 'status': status}

    if tipo in ('subscription_preapproval', 'preapproval'):
        pre = _mp('GET', f'/preapproval/{data_id}', pais=pais)
        status = pre.get('status') or ''
        emp_id, plan = parse_ref_externa(pre.get('external_reference'))
        emp_id = emp_id or emp_por_mp_sub(data_id)
        if not emp_id or not _emp_existe(emp_id):
            return {'accion': 'ignorado', 'motivo': 'no es una suscripcion SaaS'}
        if not reclamar_evento('mercadopago', f"preapproval:{data_id}:{status}:{pre.get('last_modified', '')}",
                               'preapproval', emp_id):
            return {'accion': 'ya_aplicado'}
        sus = sus_actual(emp_id)
        if status == 'authorized':
            if sus:
                execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_MP_SUBSCRIPTION_ID=?, SUS_METODO_PAGO='MERCADOPAGO', "
                        "SUS_CANCELAR_AL_FIN='N' WHERE SUS_ID=?", [str(data_id), sus['SUS_ID']])
            return {'accion': 'preapproval_autorizada'}
        if status in ('cancelled', 'paused'):
            if sus and (sus.get('SUS_ESTADO') or '').upper() == 'EN_MORA':
                cerrar_suscripcion(emp_id, 'mp_impago')
                from billing_service import suspender_licencia
                suspender_licencia(emp_id, 'mp_impago')
                enviar_correo_cobro(emp_id, 'cuenta_pausada', plan=plan)
                return {'accion': 'suspendida_por_impago'}
            programar_cancelacion(emp_id, True)
            return {'accion': 'cancelada_al_fin_del_periodo'}
        return {'accion': 'preapproval_' + (status or 'desconocido')}

    if tipo in ('subscription_authorized_payment', 'authorized_payment'):
        ap = _mp('GET', f'/authorized_payments/{data_id}', pais=pais)
        pre_id = ap.get('preapproval_id')
        emp_id = emp_por_mp_sub(pre_id)
        plan = None
        if not emp_id and pre_id:
            pre = _mp('GET', f'/preapproval/{pre_id}', pais=pais)
            emp_id, plan = parse_ref_externa(pre.get('external_reference'))
        if not emp_id or not _emp_existe(emp_id):
            return {'accion': 'ignorado', 'motivo': 'no es una suscripcion SaaS'}
        pago = ap.get('payment') or {}
        status = pago.get('status') or ap.get('status') or ''
        if status == 'approved' and pago.get('id'):
            datos = {'id': pago['id'], 'transaction_amount': ap.get('transaction_amount'),
                     'currency_id': ap.get('currency_id') or 'MXN'}
            return _aplicar_pago_mp(emp_id, plan, datos, mp_sub=pre_id)
        if status in ('rejected', 'cancelled'):
            if not reclamar_evento('mercadopago', f'authorized_payment:{data_id}:{status}', 'authorized_payment',
                                   emp_id):
                return {'accion': 'ya_aplicado'}
            marcar_mora(emp_id, f'mp recurrente {status}')
            registrar_cobro(emp_id, ap.get('transaction_amount') or 0, 'MERCADOPAGO', f'ap:{data_id}', 'FALLIDO',
                            'Cobro recurrente fallido')
            enviar_correo_cobro(emp_id, 'pago_fallido', plan=plan_de_empresa(emp_id)['codigo'])
            return {'accion': 'en_mora'}
        return {'accion': 'pendiente', 'status': status}

    return {'accion': 'ignorado', 'tipo': tipo}


def json_seguro(raw):
    try:
        return json.loads(raw or '{}')
    except (ValueError, TypeError):
        return {}
