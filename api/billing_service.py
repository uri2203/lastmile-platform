"""
LAST MILE DELIVERY - Automated Billing Service
Handles recurring subscription charging, usage tracking, and limit enforcement.
"""

import fechas
import time as _time
from datetime import datetime, timedelta
from db import query, execute


# ========================================
# LICENSE ENGINE (anti-hack: server-side, cache corto)
# ========================================
_LIC_CACHE_TTL = 60  # segundos; suspend/activar invalidan antes
_lic_cache = {}


def invalidar_cache_licencia(emp_id=None):
    """Invalida el cache de licencias (una o todas)."""
    if emp_id is None:
        _lic_cache.clear()
    else:
        try:
            _lic_cache.pop(int(emp_id), None)
        except (TypeError, ValueError):
            pass


def _parse_fecha(valor):
    """Convierte str/datetime/date de la BD a date. Devuelve None si no se puede."""
    if valor is None or valor == '':
        return None
    if isinstance(valor, datetime):
        return valor.date()
    try:
        from datetime import date as _date
        if isinstance(valor, _date):
            return valor
    except Exception:
        pass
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


def evaluar_licencia(emp_id):
    """Evalua si la licencia de un tenant permite operar.

    Reglas (fail-closed en suspension/vencimiento):
      - EMP_ESTATUS != 'ACTIVA'  -> bloqueado
      - Sin suscripcion registrada -> permitido (tenants legacy/grandfathered)
      - SUS_ESTADO 'SUSPENDIDA'  -> bloqueado
      - SUS_ESTADO 'CANCELADA' con SUS_FECHA_FIN pasada -> bloqueado
      - SUS_ESTADO 'ACTIVA'/'TRIAL' con SUS_FECHA_FIN pasada -> bloqueado (VENCIDA)
      - SUS_ESTADO 'EN_MORA' -> opera mientras la pasarela reintenta (GRACIA_MORA_DIAS
        desde el primer fallo); despues -> bloqueado (PAGO_PENDIENTE)
    `pagable` indica que el propio admin puede resolver el bloqueo pagando
    (vencida, mora o suspendida por falta de pago; no una suspension manual).
    Devuelve dict: ok, code, mensaje, pagable, estado_empresa, estado_sus, fecha_fin, dias_restantes.
    """
    res = {'ok': True, 'code': None, 'mensaje': None, 'pagable': False, 'estado_empresa': None,
           'estado_sus': None, 'fecha_fin': None, 'dias_restantes': None}
    if not emp_id:
        res.update(ok=False, code='EMPRESA_INVALIDA', mensaje='Empresa no especificada')
        return res

    try:
        key = int(emp_id)
    except (TypeError, ValueError):
        res.update(ok=False, code='EMPRESA_INVALIDA', mensaje='Empresa no especificada')
        return res

    cached = _lic_cache.get(key)
    if cached and cached[0] > _time.time():
        return cached[1]

    try:
        from saas_billing import motivo_pagable, GRACIA_MORA_DIAS
        try:
            emp = query("SELECT EMP_ESTATUS, EMP_SUSPENSION_MOTIVO FROM EMPRESAS WHERE EMP_ID=?", [key])
        except Exception:
            emp = query("SELECT EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID=?", [key])
        if not emp:
            res.update(ok=False, code='EMPRESA_NO_ENCONTRADA', mensaje='Empresa no encontrada')
        else:
            est = (emp[0].get('EMP_ESTATUS') or 'ACTIVA').upper()
            res['estado_empresa'] = est
            if est == 'SUSPENDIDA':
                pagable = motivo_pagable(emp[0].get('EMP_SUSPENSION_MOTIVO'))
                res.update(ok=False, code='LICENCIA_SUSPENDIDA', pagable=pagable,
                           mensaje=('Cuenta pausada por falta de pago. Paga tu plan para reactivarla.'
                                    if pagable else 'Licencia suspendida. Contacta a soporte.'))
            elif est != 'ACTIVA':
                res.update(ok=False, code='CUENTA_NO_ACTIVA',
                           mensaje='Cuenta no activa. Verifica tu email o contacta soporte.')
            else:
                sus = query(
                    "SELECT * FROM SAAS_SUSCRIPCIONES "
                    "WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1", [key])
                if sus:
                    se = (sus[0].get('SUS_ESTADO') or '').upper()
                    fin = _parse_fecha(sus[0].get('SUS_FECHA_FIN'))
                    res['estado_sus'] = se
                    res['fecha_fin'] = fin.isoformat() if fin else None
                    hoy = fechas.hoy(key)
                    if fin:
                        res['dias_restantes'] = (fin - hoy).days
                    if se == 'SUSPENDIDA':
                        res.update(ok=False, code='LICENCIA_SUSPENDIDA', pagable=True,
                                   mensaje='Licencia suspendida por falta de pago. Paga tu plan para reactivarla.')
                    elif se == 'CANCELADA':
                        if fin and fin < hoy:
                            res.update(ok=False, code='LICENCIA_VENCIDA', pagable=True,
                                       mensaje='Suscripcion cancelada. Renueva para continuar.')
                    elif se == 'EN_MORA':
                        desde = _parse_fecha(sus[0].get('SUS_MORA_DESDE')) or fin or hoy
                        limite = desde + timedelta(days=GRACIA_MORA_DIAS)
                        if limite < hoy:
                            res.update(ok=False, code='PAGO_PENDIENTE', pagable=True,
                                       mensaje='No pudimos cobrar tu plan. Actualiza tu metodo de pago para '
                                               'seguir operando.')
                    elif se in ('ACTIVA', 'TRIAL'):
                        if fin and fin < hoy:
                            res.update(ok=False, code='LICENCIA_VENCIDA', pagable=True,
                                       mensaje=f'Tu licencia vencio el {fin.isoformat()}. '
                                               'Renueva el plan para seguir operando.')
    except Exception as e:
        # Fail-closed: si no podemos verificar, no bloqueamos (evitar corte masivo
        # por error transitorio de BD), pero dejamos log.
        print(f'[WARN] evaluar_licencia({key}): {e}')

    _lic_cache[key] = (_time.time() + _LIC_CACHE_TTL, res)
    return res


def licencia_bloqueo(emp_id):
    """Devuelve None si la licencia permite operar, o dict {code, mensaje} si bloquea."""
    ev = evaluar_licencia(emp_id)
    if ev['ok']:
        return None
    return {'code': ev['code'], 'mensaje': ev['mensaje'], 'pagable': bool(ev.get('pagable'))}


def suspender_licencia(emp_id, motivo='manual'):
    """Suspende empresa + suscripcion ACTIVA/TRIAL/EN_MORA y limpia cache.

    El motivo queda en EMP_SUSPENSION_MOTIVO: si es por falta de pago
    (vencida/mora/impago/...), el admin puede pagar y reactivarse solo.
    """
    try:
        execute("UPDATE EMPRESAS SET EMP_ESTATUS='SUSPENDIDA', EMP_SUSPENSION_MOTIVO=? WHERE EMP_ID=?",
                [motivo, emp_id])
    except Exception:
        execute("UPDATE EMPRESAS SET EMP_ESTATUS='SUSPENDIDA' WHERE EMP_ID=?", [emp_id])
    try:
        execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='SUSPENDIDA', "
                "SUS_NOTAS=COALESCE(SUS_NOTAS,'') || ' | susp (' || ? || ')' "
                "WHERE EMP_ID=? AND SUS_ESTADO IN ('ACTIVA','TRIAL','EN_MORA')",
                [motivo, emp_id])
    except Exception:
        try:
            execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='SUSPENDIDA' "
                    "WHERE EMP_ID=? AND SUS_ESTADO IN ('ACTIVA','TRIAL','EN_MORA')", [emp_id])
        except Exception:
            pass
    invalidar_cache_licencia(emp_id)
    # Las sesiones abiertas del tenant dejan de valer (access y refresh).
    try:
        from auth import bump_tenant_token_version
        bump_tenant_token_version(emp_id)
    except Exception as e:
        print(f'[LICENSE] bump de sesiones fallo: {e}')


def activar_licencia(emp_id, renovar_dias=None):
    """Reactiva empresa y su suscripcion mas reciente.

    Si la suscripcion ya vencio (o no tiene fecha), la renueva por 30 dias
    (o `renovar_dias` si se indico) para que el activar restaure el acceso real.
    """
    try:
        execute("UPDATE EMPRESAS SET EMP_ESTATUS='ACTIVA', EMP_SUSPENSION_MOTIVO=NULL WHERE EMP_ID=?", [emp_id])
    except Exception:
        execute("UPDATE EMPRESAS SET EMP_ESTATUS='ACTIVA' WHERE EMP_ID=?", [emp_id])
    try:
        rows = query("SELECT SUS_ID, SUS_FECHA_FIN FROM SAAS_SUSCRIPCIONES "
                     "WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1", [emp_id])
        if rows:
            sus = rows[0]
            fin = _parse_fecha(sus.get('SUS_FECHA_FIN'))
            hoy = fechas.hoy(emp_id)
            vencida = (fin is None) or (fin < hoy)
            if renovar_dias or vencida:
                dias = int(renovar_dias) if renovar_dias else 30
                nueva = (hoy + timedelta(days=dias)).isoformat()
                execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='ACTIVA', "
                        "SUS_FECHA_FIN=?, SUS_FECHA_PROXIMO_COBRO=? WHERE SUS_ID=?",
                        [nueva, nueva, sus['SUS_ID']])
            else:
                execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='ACTIVA' "
                        "WHERE SUS_ID=?", [sus['SUS_ID']])
    except Exception as e:
        print(f'[WARN] activar_licencia({emp_id}): {e}')
    invalidar_cache_licencia(emp_id)


def marcar_pago_exitoso(emp_id):
    """Un pago confirmado reactiva la licencia del tenant."""
    try:
        execute("UPDATE EMPRESAS SET EMP_ESTATUS='ACTIVA' WHERE EMP_ID=?", [emp_id])
        execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='ACTIVA' "
                "WHERE SUS_ID=(SELECT SUS_ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? "
                "ORDER BY SUS_ID DESC LIMIT 1)", [emp_id])
        invalidar_cache_licencia(emp_id)
    except Exception as e:
        print(f'[WARN] marcar_pago_exitoso({emp_id}): {e}')


def _suscripciones_vigentes():
    """Ultima suscripcion de cada tenant activo, con todas sus columnas."""
    return query(
        "SELECT s.*, e.EMP_NOMBRE, e.EMP_EMAIL FROM SAAS_SUSCRIPCIONES s "
        "JOIN EMPRESAS e ON e.EMP_ID = s.EMP_ID "
        # Las empresas de prueba (datos_prueba.py) no se cobran, no vencen ni reciben avisos.
        "WHERE e.EMP_ESTATUS='ACTIVA' AND COALESCE(e.EMP_ES_PRUEBA, 'N') <> 'S' AND s.SUS_ID = ("
        "  SELECT MAX(s2.SUS_ID) FROM SAAS_SUSCRIPCIONES s2 WHERE s2.EMP_ID = s.EMP_ID)")


def suspender_licencias_vencidas(grace_days=3, enviar_correos=True):
    """Barrido de morosas: suspende licencias vencidas o en mora sin pago.

    Reglas (sobre la suscripcion vigente de cada tenant ACTIVO):
      1. ACTIVA/TRIAL con SUS_FECHA_FIN < hoy                 -> VENCIDA
      2. EN_MORA con SUS_MORA_DESDE + GRACIA_MORA_DIAS < hoy   -> MORA (la pasarela agoto reintentos)
      3. ACTIVA con SUS_FECHA_PROXIMO_COBRO < hoy - grace       -> MORA (cobro manual sin pagar)
      4. CANCELADA con SUS_FECHA_FIN < hoy                     -> se bloquea sola en evaluar_licencia
    Cada suspension manda el correo de cuenta pausada (estado real en el resultado).
    Devuelve lista de {'emp_id', 'motivo', 'correo'} suspendidas.
    """
    from saas_billing import GRACIA_MORA_DIAS, enviar_correo_cobro, plan_de_empresa
    suspendidas = []
    hoy = fechas.hoy()
    limite_cobro = hoy - timedelta(days=grace_days)
    try:
        rows = _suscripciones_vigentes()
    except Exception as e:
        print(f'[WARN] suspender_licencias_vencidas: {e}')
        return suspendidas
    for r in rows:
        # El dia de CADA empresa (su zona horaria), no el del servidor.
        hoy = fechas.hoy(r['EMP_ID'])
        limite_cobro = hoy - timedelta(days=grace_days)
        estado = (r.get('SUS_ESTADO') or '').upper()
        fin = _parse_fecha(r.get('SUS_FECHA_FIN'))
        prox = _parse_fecha(r.get('SUS_FECHA_PROXIMO_COBRO'))
        motivo = None
        if estado in ('ACTIVA', 'TRIAL') and fin and fin < hoy:
            motivo = 'vencida'
        elif estado == 'EN_MORA':
            desde = _parse_fecha(r.get('SUS_MORA_DESDE')) or fin or hoy
            if desde + timedelta(days=GRACIA_MORA_DIAS) < hoy:
                motivo = 'mora'
        elif estado == 'ACTIVA' and prox and prox < limite_cobro:
            motivo = 'mora'
        if not motivo:
            continue
        try:
            suspender_licencia(r['EMP_ID'], f'{motivo}_auto')
        except Exception as e:
            print(f'[WARN] suspender {r["EMP_ID"]}: {e}')
            continue
        correo = None
        if enviar_correos:
            try:
                plan = plan_de_empresa(r['EMP_ID'])
                correo = enviar_correo_cobro(r['EMP_ID'], 'cuenta_pausada',
                                             plan=plan['nombre'] if plan else '')['estado']
            except Exception as e:
                correo = f'error: {e}'
        suspendidas.append({'emp_id': r['EMP_ID'], 'motivo': motivo, 'correo': correo})
    return suspendidas


def enviar_avisos_vencimiento(dias_antes=None):
    """Correo de aviso AVISO_DIAS_ANTES antes de SUS_FECHA_FIN (una vez por periodo)."""
    from saas_billing import AVISO_DIAS_ANTES, enviar_correo_cobro, plan_de_empresa
    dias_antes = AVISO_DIAS_ANTES if dias_antes is None else dias_antes
    hoy = fechas.hoy()
    out = []
    try:
        rows = _suscripciones_vigentes()
    except Exception as e:
        print(f'[WARN] enviar_avisos_vencimiento: {e}')
        return out
    for r in rows:
        estado = (r.get('SUS_ESTADO') or '').upper()
        fin = _parse_fecha(r.get('SUS_FECHA_FIN'))
        if estado not in ('ACTIVA', 'TRIAL') or not fin:
            continue
        hoy = fechas.hoy(r['EMP_ID'])
        restantes = (fin - hoy).days
        if restantes < 0 or restantes > dias_antes:
            continue
        if (r.get('SUS_AVISO_VENC_ENVIADO') or '') == fin.isoformat():
            continue
        auto = ((r.get('SUS_METODO_PAGO') or '').upper() == 'STRIPE' and r.get('SUS_STRIPE_SUBSCRIPTION_ID')) or \
               ((r.get('SUS_METODO_PAGO') or '').upper() == 'MERCADOPAGO' and r.get('SUS_MP_SUBSCRIPTION_ID'))
        cancelar = (r.get('SUS_CANCELAR_AL_FIN') or 'N') == 'S'
        if estado == 'TRIAL':
            detalle = 'Tu prueba gratis termina; registra tu metodo de pago para no pausar tu cuenta.'
        elif auto and not cancelar:
            detalle = 'Se renovara automaticamente con tu metodo de pago registrado.'
        elif cancelar:
            detalle = 'Cancelaste la renovacion; tu cuenta se pausara al terminar el periodo.'
        else:
            detalle = 'Paga la siguiente mensualidad para no pausar tu cuenta.'
        plan = plan_de_empresa(r['EMP_ID'])
        res = enviar_correo_cobro(r['EMP_ID'], 'aviso_vencimiento', plan=plan['nombre'] if plan else '',
                                  fin=fin.isoformat(), detalle=detalle)
        if res.get('enviado'):
            try:
                execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_AVISO_VENC_ENVIADO=? WHERE SUS_ID=?",
                        [fin.isoformat(), r['SUS_ID']])
            except Exception:
                pass
        out.append({'emp_id': r['EMP_ID'], 'fin': fin.isoformat(), 'correo': res['estado']})
    return out


def monitor_licencias():
    """Vista global de licencias para el panel superadmin."""
    try:
        rows = query('''
            SELECT e.EMP_ID, e.EMP_NOMBRE, e.EMP_EMAIL, e.EMP_PLAN, e.EMP_ESTATUS,
                   p.PLAN_NOMBRE, p.PLAN_PRECIO_MENSUAL,
                   s.SUS_ESTADO, s.SUS_FECHA_INICIO, s.SUS_FECHA_FIN, s.SUS_FECHA_PROXIMO_COBRO,
                   (SELECT COUNT(*) FROM USUARIOS u WHERE u.USU_EMP_ID = e.EMP_ID) as TOTAL_USUARIOS,
                   (SELECT COUNT(*) FROM CHOFERES c WHERE c.EMP_ID = e.EMP_ID) as TOTAL_CHOFERES,
                   (SELECT MAX(c2.COB_FECHA_COBRO) FROM SAAS_COBROS c2 WHERE c2.EMP_ID = e.EMP_ID) as ULTIMO_COBRO_FECHA,
                   (SELECT c2.COB_ESTATUS FROM SAAS_COBROS c2 WHERE c2.EMP_ID = e.EMP_ID
                    ORDER BY c2.COB_ID DESC LIMIT 1) as ULTIMO_COBRO_ESTADO,
                   (SELECT c2.COB_MONTO FROM SAAS_COBROS c2 WHERE c2.EMP_ID = e.EMP_ID
                    ORDER BY c2.COB_ID DESC LIMIT 1) as ULTIMO_COBRO_MONTO
            FROM EMPRESAS e
            LEFT JOIN SAAS_SUSCRIPCIONES s ON s.SUS_ID =
                (SELECT s2.SUS_ID FROM SAAS_SUSCRIPCIONES s2 WHERE s2.EMP_ID = e.EMP_ID
                 ORDER BY s2.SUS_ID DESC LIMIT 1)
            LEFT JOIN SAAS_PLANES p ON p.PLAN_ID = s.PLAN_ID
            WHERE COALESCE(e.EMP_ES_PRUEBA, 'N') <> 'S'
            ORDER BY e.EMP_ID
        ''')
    except Exception as e:
        print(f'[ERROR] monitor_licencias: {e}')
        rows = []

    hoy = fechas.hoy()
    out = []
    resumen = {'activas': 0, 'trial': 0, 'vencidas': 0, 'suspendidas': 0,
               'canceladas': 0, 'morosas': 0, 'bloqueadas': 0}
    for r in rows:
        ev = evaluar_licencia(r['EMP_ID'])
        hoy = fechas.hoy(r['EMP_ID'])
        fin = _parse_fecha(r.get('SUS_FECHA_FIN'))
        prox = _parse_fecha(r.get('SUS_FECHA_PROXIMO_COBRO'))
        dias = (fin - hoy).days if fin else None
        morosa = bool(
            ev['ok'] and prox and prox < hoy and (r.get('SUS_ESTADO') or '').upper() == 'ACTIVA'
        )
        estado_lic = 'ACTIVA'
        if not ev['ok']:
            estado_lic = ev['code']
        elif (r.get('SUS_ESTADO') or '').upper() == 'TRIAL':
            estado_lic = 'TRIAL'
        elif morosa:
            estado_lic = 'MOROSA'
        elif not r.get('SUS_ESTADO'):
            estado_lic = 'SIN_SUSCRIPCION'
        if estado_lic == 'ACTIVA':
            resumen['activas'] += 1
        elif estado_lic == 'TRIAL':
            resumen['trial'] += 1
        elif estado_lic == 'LICENCIA_VENCIDA':
            resumen['vencidas'] += 1
            resumen['bloqueadas'] += 1
        elif estado_lic == 'LICENCIA_SUSPENDIDA':
            resumen['suspendidas'] += 1
            resumen['bloqueadas'] += 1
        elif estado_lic == 'MOROSA':
            resumen['morosas'] += 1
        elif estado_lic == 'CANCELADA':
            resumen['canceladas'] += 1
        out.append({
            'EMP_ID': r['EMP_ID'], 'EMP_NOMBRE': r.get('EMP_NOMBRE'),
            'EMP_EMAIL': r.get('EMP_EMAIL'), 'EMP_PLAN': r.get('EMP_PLAN'),
            'EMP_ESTATUS': r.get('EMP_ESTATUS'), 'PLAN_NOMBRE': r.get('PLAN_NOMBRE'),
            'PLAN_PRECIO_MENSUAL': r.get('PLAN_PRECIO_MENSUAL'),
            'SUS_ESTADO': r.get('SUS_ESTADO'), 'SUS_FECHA_FIN': r.get('SUS_FECHA_FIN'),
            'SUS_FECHA_PROXIMO_COBRO': r.get('SUS_FECHA_PROXIMO_COBRO'),
            'DIAS_RESTANTES': dias, 'MOROSA': morosa, 'ESTADO_LICENCIA': estado_lic,
            'ACCESO_BLOQUEADO': not ev['ok'], 'MOTIVO_BLOQUEO': ev.get('mensaje'),
            'TOTAL_USUARIOS': r.get('TOTAL_USUARIOS', 0),
            'TOTAL_CHOFERES': r.get('TOTAL_CHOFERES', 0),
            'ULTIMO_COBRO_FECHA': r.get('ULTIMO_COBRO_FECHA'),
            'ULTIMO_COBRO_ESTADO': r.get('ULTIMO_COBRO_ESTADO'),
            'ULTIMO_COBRO_MONTO': r.get('ULTIMO_COBRO_MONTO'),
        })
    return {'licencias': out, 'resumen': resumen}


# ========================================
# USAGE TRACKING
# ========================================
def track_usage(emp_id, metric, count=1):
    """Track usage metric for a tenant (pedidos, choferes, etc.)."""
    try:
        execute(
            "INSERT INTO SAAS_USO_MES (EMP_ID, USO_METRICA, USO_CONTEO, USO_MES) "
            "VALUES (?, ?, ?, EXTRACT(YEAR FROM CURRENT_DATE)::text || '-' || LPAD(EXTRACT(MONTH FROM CURRENT_DATE)::text, 2, '0')) "
            "ON CONFLICT (EMP_ID, USO_METRICA, USO_MES) DO UPDATE SET USO_CONTEO = SAAS_USO_MES.USO_CONTEO + ?",
            [emp_id, metric, count, count]
        )
    except Exception:
        # Table might not exist yet, try simple insert
        try:
            execute(
                "INSERT INTO SAAS_USO_MES (EMP_ID, USO_METRICA, USO_CONTEO, USO_MES) "
                "VALUES (?, ?, ?, TO_CHAR(CURRENT_DATE, 'YYYY-MM'))",
                [emp_id, metric, count]
            )
        except Exception:
            pass


def get_usage(emp_id, metric=None):
    """Get current month usage for a tenant."""
    try:
        if metric:
            rows = query(
                "SELECT USO_METRICA, USO_CONTEO FROM SAAS_USO_MES "
                "WHERE EMP_ID = ? AND USO_METRICA = ? AND USO_MES = TO_CHAR(CURRENT_DATE, 'YYYY-MM')",
                [emp_id, metric]
            )
            return rows[0]['USO_CONTEO'] if rows else 0
        else:
            rows = query(
                "SELECT USO_METRICA, USO_CONTEO FROM SAAS_USO_MES "
                "WHERE EMP_ID = ? AND USO_MES = TO_CHAR(CURRENT_DATE, 'YYYY-MM')",
                [emp_id]
            )
            return {r['USO_METRICA']: r['USO_CONTEO'] for r in rows}
    except Exception:
        return 0 if metric else {}


def check_limits(emp_id):
    """Uso vs limites del plan vigente (fuente: SAAS_PLANES). max None = ilimitado.

    Es la vista informativa; el bloqueo real ocurre antes de cada alta
    (saas_billing.verificar_limite -> 402).
    """
    try:
        from saas_billing import resumen_limites
        plan, limites = resumen_limites(emp_id)
    except Exception:
        return {'allowed': True, 'warnings': [], 'plan': None, 'limits': {}}
    warnings = []
    blocked = False
    etiquetas = {'usuarios': 'Usuarios', 'choferes': 'Choferes', 'pedidos_mes': 'Pedidos mes'}
    for recurso, d in limites.items():
        mx, used = d['max'], d['used']
        if mx is None:
            continue
        if used >= mx:
            blocked = True
            warnings.append(f'{etiquetas[recurso]}: {used}/{mx} (LIMITE ALCANZADO)')
        elif used >= mx * 0.8:
            warnings.append(f'{etiquetas[recurso]}: {used}/{mx} (cerca del limite)')
    return {
        'allowed': not blocked,
        'warnings': warnings,
        'plan': plan['codigo'] if plan else None,
        'limits': limites,
    }


# ========================================
# RECURRING BILLING
# ========================================
def get_due_subscriptions():
    """Suscripciones vigentes (ACTIVA) cuyo cobro toca hoy o ya paso."""
    # Un dia de holgura en la consulta y luego el filtro con el "hoy" de cada
    # empresa: en Tokio ya es manana cuando en Mexico todavia es hoy.
    hoy = (fechas.hoy() + timedelta(days=1)).isoformat()
    try:
        filas = query(
            "SELECT s.SUS_ID, s.EMP_ID, s.PLAN_ID, s.SUS_FECHA_PROXIMO_COBRO, s.SUS_FECHA_FIN, "
            "s.SUS_METODO_PAGO, s.SUS_STRIPE_SUBSCRIPTION_ID, s.SUS_MP_SUBSCRIPTION_ID, "
            "e.EMP_NOMBRE, e.EMP_EMAIL "
            "FROM SAAS_SUSCRIPCIONES s "
            "JOIN EMPRESAS e ON s.EMP_ID = e.EMP_ID "
            "WHERE s.SUS_ESTADO = 'ACTIVA' AND COALESCE(e.EMP_ES_PRUEBA, 'N') <> 'S' "
            "AND s.SUS_FECHA_PROXIMO_COBRO IS NOT NULL AND s.SUS_FECHA_PROXIMO_COBRO <= ? "
            "AND s.SUS_ID = (SELECT MAX(s2.SUS_ID) FROM SAAS_SUSCRIPCIONES s2 WHERE s2.EMP_ID = s.EMP_ID)",
            [hoy])
    except Exception as e:
        print(f'[WARN] get_due_subscriptions: {e}')
        return []
    return [f for f in filas
            if str(f.get('SUS_FECHA_PROXIMO_COBRO'))[:10] <= fechas.hoy(f['EMP_ID']).isoformat()]


def process_subscription_charge(subscription):
    """Revisa el cobro de una suscripcion vencida contra el estado REAL guardado por webhooks.

    - Stripe/Mercado Pago recurrentes: la pasarela cobra sola y el webhook mueve
      SUS_FECHA_FIN. Solo se da por pagado si el webhook ya lo confirmo
      (SUS_FECHA_FIN >= hoy); si no, queda 'sin_confirmar' y el barrido decide.
    - Sin cobro automatico: se deja un cobro PENDIENTE (uno por periodo).
    """
    emp_id = subscription['EMP_ID']
    try:
        from datos_prueba import es_prueba
        if es_prueba(emp_id):
            return {'status': 'empresa_de_prueba', 'monto': 0, 'message': 'Empresa de prueba: no se cobra'}
    except Exception:
        pass
    provider = (subscription.get('SUS_METODO_PAGO') or 'MANUAL').upper()
    hoy = fechas.hoy(emp_id)
    fin = _parse_fecha(subscription.get('SUS_FECHA_FIN'))
    try:
        from saas_billing import get_plan_por_id
        plan = get_plan_por_id(subscription.get('PLAN_ID'))
        monto = float(plan['precio']) if plan else 999.0
    except Exception:
        monto = 999.0

    auto = (provider == 'STRIPE' and subscription.get('SUS_STRIPE_SUBSCRIPTION_ID')) or \
           (provider == 'MERCADOPAGO' and subscription.get('SUS_MP_SUBSCRIPTION_ID'))
    if auto:
        if fin and fin >= hoy:
            return {'status': 'confirmado_por_webhook', 'monto': monto,
                    'message': f'{provider} confirmo el pago; vigente hasta {fin.isoformat()}'}
        return {'status': 'sin_confirmar', 'monto': monto,
                'message': f'{provider} no ha confirmado el cobro del periodo'}

    referencia = f"auto:{subscription['SUS_ID']}:{subscription.get('SUS_FECHA_PROXIMO_COBRO')}"
    try:
        existe = query("SELECT COB_ID FROM SAAS_COBROS WHERE EMP_ID=? AND COB_REFERENCIA_PAGO=?",
                       [emp_id, referencia])
        if not existe:
            execute(
                "INSERT INTO SAAS_COBROS (SUS_ID, EMP_ID, COB_MONTO, COB_CONCEPTO, COB_ESTATUS, COB_METODO_PAGO, "
                "COB_REFERENCIA_PAGO, COB_FECHA_COBRO) VALUES (?, ?, ?, ?, 'PENDIENTE', ?, ?, ?)",
                [subscription['SUS_ID'], emp_id, monto,
                 f'Cobro automatico - {subscription.get("EMP_NOMBRE", "")}', provider, referencia,
                 datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')])
    except Exception as e:
        print(f'[WARN] cobro pendiente {emp_id}: {e}')

    return {
        'status': 'pending_manual',
        'message': f'Pago pendiente de procesar via {provider}',
        'monto': monto
    }


def process_all_due_charges():
    """Revisa los cobros vencidos y corre el barrido de morosas. Lo llama el cron diario.

    Nunca avanza fechas por su cuenta: SUS_FECHA_FIN / SUS_FECHA_PROXIMO_COBRO
    solo se mueven con un pago confirmado (webhook o registro del superadmin).
    """
    due = get_due_subscriptions()
    results = []

    for sub in due:
        result = process_subscription_charge(sub)
        results.append({
            'emp_id': sub['EMP_ID'],
            'empresa': sub.get('EMP_NOMBRE', ''),
            'result': result
        })

    # Barrido de morosas/vencidas del mismo cron
    try:
        suspendidas = suspender_licencias_vencidas()
        for s in suspendidas:
            results.append({'emp_id': s['emp_id'], 'empresa': '',
                            'result': {'status': 'suspended', 'correo': s.get('correo'),
                                       'message': f"Licencia suspendida por {s['motivo']}"}})
    except Exception as e:
        print(f'[ERROR] suspender_licencias_vencidas en cron: {e}')

    return results


# ========================================
# BILLING DASHBOARD DATA
# ========================================
def get_billing_dashboard(emp_id):
    """Get comprehensive billing data for tenant dashboard."""
    data = {
        'plan': {},
        'usage': {},
        'limits': {},
        'usage_pct': {},
        'next_billing': None,
        'last_payment': None,
        'total_paid': 0,
        'warnings': [],
    }

    # Plan y uso vs limites (fuente unica: SAAS_PLANES)
    try:
        from saas_billing import resumen_limites
        plan, limites = resumen_limites(emp_id)
        if plan:
            data['plan'] = {'name': plan['codigo'], 'nombre': plan['nombre'], 'precio': plan['precio'],
                            'features': plan['features']}
        for key, d in limites.items():
            data['usage'][key] = d['used']
            data['limits'][key] = d['max']
    except Exception:
        pass

    try:
        r = query(
            "SELECT COALESCE(SUM(PED_COSTO_TOTAL), 0) as total FROM PEDIDOS "
            "WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? AND PED_ESTADO='ENTREGADO'",
            [emp_id, fechas.inicio_de_mes(emp_id).isoformat()]
        )
        data['usage']['ingresos_mes'] = float(r[0]['total'] if r else 0)
    except Exception:
        data['usage']['ingresos_mes'] = 0

    # Usage percentages (max None = ilimitado)
    for key in ['usuarios', 'choferes', 'pedidos_mes']:
        used = data['usage'].get(key, 0)
        mx = data['limits'].get(key)
        if not mx:
            data['usage_pct'][key] = 0
            continue
        pct = round(used / mx * 100, 1)
        data['usage_pct'][key] = pct
        if pct >= 90:
            data['warnings'].append(f'{key}: {used}/{mx} ({pct}%) - URGENTE')
        elif pct >= 75:
            data['warnings'].append(f'{key}: {used}/{mx} ({pct}%) - Cerca del limite')

    # Next billing
    try:
        r = query(
            "SELECT SUS_FECHA_PROXIMO_COBRO FROM SAAS_SUSCRIPCIONES "
            "WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1",
            [emp_id]
        )
        if r:
            data['next_billing'] = str(r[0].get('SUS_FECHA_PROXIMO_COBRO', ''))
    except Exception:
        pass

    # Last payment
    try:
        r = query(
            "SELECT COB_MONTO, COB_FECHA_COBRO, COB_ESTATUS FROM SAAS_COBROS "
            "WHERE EMP_ID=? ORDER BY COB_FECHA_COBRO DESC LIMIT 1",
            [emp_id]
        )
        if r:
            data['last_payment'] = {
                'monto': float(r[0].get('COB_MONTO', 0)),
                'fecha': str(r[0].get('COB_FECHA_COBRO', '')),
                'estatus': r[0].get('COB_ESTATUS', ''),
            }
    except Exception:
        pass

    # Total paid
    try:
        r = query(
            "SELECT COALESCE(SUM(COB_MONTO), 0) as total FROM SAAS_COBROS "
            "WHERE EMP_ID=? AND COB_ESTATUS IN ('PAGADO','COMPLETADO')",
            [emp_id]
        )
        data['total_paid'] = float(r[0]['total'] if r else 0)
    except Exception:
        pass

    return data


# ========================================
# AUTO-BILLING CRON (for Render Cron Job)
# ========================================
def run_auto_billing():
    """Main entry point for automated billing. Call from cron job endpoint."""
    results = process_all_due_charges()
    try:
        avisos = enviar_avisos_vencimiento()
    except Exception as e:
        print(f'[ERROR] avisos de vencimiento: {e}')
        avisos = []

    # Check for limit warnings across all active tenants
    try:
        empresas = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ESTATUS='ACTIVA' AND COALESCE(EMP_ES_PRUEBA, 'N') <> 'S'")
        limit_warnings = []
        for emp in empresas:
            check = check_limits(emp['EMP_ID'])
            if check['warnings']:
                limit_warnings.append({
                    'emp_id': emp['EMP_ID'],
                    'warnings': check['warnings']
                })
    except Exception:
        limit_warnings = []

    return {
        'charges_processed': len(results),
        'charge_results': results,
        'limit_warnings': limit_warnings,
        'avisos_vencimiento': avisos,
        'timestamp': datetime.now().isoformat()
    }
