"""Utilidades compartidas por las pruebas de cobro SaaS y limites de plan.

Cada prueba crea su propio tenant (RFC/correo unicos) para no tocar los
tenants semilla que usan las demas pruebas.
"""
import uuid
from datetime import timedelta

from db import query, execute


def _hoy():
    """El dia del negocio (Mexico), el que usan saas_billing/billing_service (api/fechas.py)."""
    from fechas import hoy
    return hoy()


def plan_id(codigo):
    rows = query("SELECT PLAN_ID FROM SAAS_PLANES WHERE UPPER(PLAN_CODIGO)=?", [codigo.upper()])
    return rows[0]['PLAN_ID']


def crear_tenant(plan='STARTER', estado='ACTIVA', dias=20, metodo=None, stripe_sub=None,
                 stripe_customer=None, mp_sub=None, email=None):
    """Empresa + admin + suscripcion vigente. Devuelve dict con ids."""
    tag = uuid.uuid4().hex[:10].upper()
    rfc = f'W4{tag}'
    email = email or f'admin-{tag.lower()}@w4test.mx'
    execute("INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_ESTATUS, EMP_PLAN, EMP_EMAIL_VERIFIED) "
            "VALUES (?, ?, ?, 'ACTIVA', ?, 'S')", [f'Tenant {tag}', rfc, email, plan])
    emp_id = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC=?", [rfc])[0]['EMP_ID']
    from security import hash_password
    usuario = f'adm{tag.lower()}'
    execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO) "
            "VALUES (?, ?, ?, ?, ?, 'admin', 'S')",
            [emp_id, usuario, hash_password('Clave-123'), f'Admin {tag}', email])
    usu_id = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", [usuario])[0]['USU_ID']
    fin = (_hoy() + timedelta(days=dias)).isoformat()
    execute("INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, SUS_FECHA_FIN, "
            "SUS_FECHA_PROXIMO_COBRO, SUS_METODO_PAGO, SUS_STRIPE_SUBSCRIPTION_ID, SUS_STRIPE_CUSTOMER_ID, "
            "SUS_MP_SUBSCRIPTION_ID) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [emp_id, plan_id(plan), estado, _hoy().isoformat(), fin, fin, metodo, stripe_sub,
             stripe_customer, mp_sub])
    from billing_service import invalidar_cache_licencia
    invalidar_cache_licencia(emp_id)
    return {'emp_id': emp_id, 'usu_id': usu_id, 'usuario': usuario, 'email': email, 'rfc': rfc}


def token(t, rol='admin'):
    from auth import generate_token
    return generate_token(t['usu_id'], t['emp_id'], rol, t['usuario'])


def headers(tok):
    return {'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}


def superadmin_headers(emp_id=None):
    """Token de un superadmin REAL en USUARIOS. Desde #44 cada token se compara
    contra la BD (usuario activo, mismo rol, mismo tenant y version), asi que un
    usu_id inventado ya no abre la API: se crea (una vez) la cuenta superadmin."""
    from auth import generate_token
    from security import hash_password
    emp = emp_id if emp_id is not None else 1
    usuario = f'root-w4-{emp}'
    rows = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", [usuario])
    if not rows:
        execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, "
                "USU_ACTIVO) VALUES (?, ?, ?, ?, ?, 'superadmin', 'S')",
                [emp, usuario, hash_password('Clave-Root-123'), 'Root W4', f'{usuario}@w4test.mx'])
        rows = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", [usuario])
    return headers(generate_token(rows[0]['USU_ID'], emp, 'superadmin', usuario))


def sus(emp_id):
    return query("SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1", [emp_id])[0]


def n_suscripciones(emp_id):
    return len(query("SELECT SUS_ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=?", [emp_id]))


def cobros(emp_id):
    return query("SELECT * FROM SAAS_COBROS WHERE EMP_ID=? ORDER BY COB_ID", [emp_id])


def empresa(emp_id):
    return query("SELECT * FROM EMPRESAS WHERE EMP_ID=?", [emp_id])[0]


def fijar(emp_id, **campos):
    sets = ', '.join(f'{k}=?' for k in campos)
    execute(f"UPDATE SAAS_SUSCRIPCIONES SET {sets} WHERE SUS_ID=?",
            list(campos.values()) + [sus(emp_id)['SUS_ID']])
    from billing_service import invalidar_cache_licencia
    invalidar_cache_licencia(emp_id)
