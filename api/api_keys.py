# -*- coding: utf-8 -*-
"""Llaves de API de cada empresa (integraciones con sistemas externos).

El plan Pro/Enterprise promete acceso a la API REST ("api_acceso"); la pantalla
de la cuenta mostraba una llave inventada y botones que solo decian "copiada" o
"revocada". Ahora:
- POST /api/empresa/api-keys genera una llave real (lmk_...). Se muestra UNA
  sola vez; en la base solo queda su hash SHA-256 y un prefijo para reconocerla.
- La llave se usa como `Authorization: Bearer lmk_...` o `X-API-Key: lmk_...`
  y actua con el rol y la empresa ACTUALES de quien la creo (si esa cuenta se
  desactiva o deja de ser admin/operador, la llave deja de abrir la API).
- Solo funciona mientras el plan incluya la API (o la cuenta este a prueba).
- Con una llave no se gestionan llaves ni se cambia la contrasena o el perfil.
"""
import hashlib
import logging
import secrets
from datetime import datetime

from db import query, execute, USE_POSTGRES

logger = logging.getLogger(__name__)

PREFIJO = 'lmk_'
ROLES_CON_LLAVE = ('admin', 'operacion')
MAX_LLAVES_ACTIVAS = 10


def ensure_tabla():
    if USE_POSTGRES:
        sql = """CREATE TABLE IF NOT EXISTS API_KEYS (
            KEY_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL, USU_ID INTEGER NOT NULL,
            KEY_NOMBRE TEXT, KEY_PREFIJO TEXT NOT NULL, KEY_HASH TEXT NOT NULL UNIQUE,
            KEY_CREADA TIMESTAMP DEFAULT NOW(), KEY_ULTIMO_USO TIMESTAMP, KEY_REVOCADA TEXT DEFAULT 'N')"""
    else:
        sql = """CREATE TABLE IF NOT EXISTS API_KEYS (
            KEY_ID INTEGER PRIMARY KEY AUTOINCREMENT, EMP_ID INTEGER NOT NULL, USU_ID INTEGER NOT NULL,
            KEY_NOMBRE TEXT, KEY_PREFIJO TEXT NOT NULL, KEY_HASH TEXT NOT NULL UNIQUE,
            KEY_CREADA TEXT DEFAULT (datetime('now')), KEY_ULTIMO_USO TEXT, KEY_REVOCADA TEXT DEFAULT 'N')"""
    try:
        execute(sql)
    except Exception as e:
        logger.warning(f'[API_KEYS] tabla omitida: {e}')


def _hash(llave):
    return hashlib.sha256(llave.encode('utf-8')).hexdigest()


def api_permitida(emp_id):
    """El plan incluye la API (api_acceso) o la cuenta esta a prueba."""
    try:
        from saas_billing import plan_de_empresa, sus_actual
        sus = sus_actual(emp_id) or {}
        if str(sus.get('SUS_ESTADO') or '').upper() == 'TRIAL':
            return True
        plan = plan_de_empresa(emp_id) or {}
        # Pro y Enterprise prometen la API; un plan editado por el superadmin
        # la incluye si trae la funcion (api_acceso / api / todo).
        if str(plan.get('codigo') or '').upper() in ('PRO', 'ENTERPRISE'):
            return True
        return bool({'api_acceso', 'api', 'todo'} & set(plan.get('features') or []))
    except Exception:
        return False


def listar(emp_id):
    filas = query("SELECT KEY_ID, KEY_NOMBRE, KEY_PREFIJO, KEY_CREADA, KEY_ULTIMO_USO, USU_ID FROM API_KEYS "
                  "WHERE EMP_ID=? AND COALESCE(KEY_REVOCADA,'N')='N' ORDER BY KEY_ID DESC", [emp_id])
    for f in filas:
        for k in ('KEY_CREADA', 'KEY_ULTIMO_USO'):
            if f.get(k) is not None and not isinstance(f[k], str):
                f[k] = f[k].isoformat(sep=' ', timespec='seconds')
    return filas


def crear(emp_id, usu_id, nombre=''):
    """Devuelve (llave_en_claro, fila) o (None, mensaje_de_error)."""
    activas = query("SELECT COUNT(*) AS N FROM API_KEYS WHERE EMP_ID=? AND COALESCE(KEY_REVOCADA,'N')='N'",
                    [emp_id])
    n = int((activas[0].get('N', activas[0].get('n', 0)) if activas else 0) or 0)
    if n >= MAX_LLAVES_ACTIVAS:
        return None, 'Ya tienes 10 llaves activas: revoca una antes de generar otra'
    llave = PREFIJO + secrets.token_urlsafe(32)
    nombre = (str(nombre or '').strip() or 'API')[:60]
    execute("INSERT INTO API_KEYS (EMP_ID, USU_ID, KEY_NOMBRE, KEY_PREFIJO, KEY_HASH) VALUES (?, ?, ?, ?, ?)",
            [emp_id, usu_id, nombre, llave[:12], _hash(llave)])
    fila = query("SELECT KEY_ID, KEY_NOMBRE, KEY_PREFIJO, KEY_CREADA FROM API_KEYS WHERE KEY_HASH=?",
                 [_hash(llave)])
    return llave, (fila[0] if fila else {})


def revocar(emp_id, key_id):
    return execute("UPDATE API_KEYS SET KEY_REVOCADA='S' WHERE KEY_ID=? AND EMP_ID=? "
                   "AND COALESCE(KEY_REVOCADA,'N')='N'", [key_id, emp_id]) or 0


def verificar(llave):
    """Identidad de una llave vigente, o None."""
    if not llave or not llave.startswith(PREFIJO) or len(llave) > 200:
        return None
    try:
        filas = query("SELECT KEY_ID, EMP_ID, USU_ID FROM API_KEYS WHERE KEY_HASH=? "
                      "AND COALESCE(KEY_REVOCADA,'N')='N'", [_hash(llave)])
    except Exception:
        return None
    if not filas:
        return None
    k = filas[0]
    usr = query("SELECT USU_ID, USU_EMP_ID, USU_ROL, USU_ACTIVO, USU_USUARIO FROM USUARIOS WHERE USU_ID=?",
                [k['USU_ID']])
    if not usr:
        return None
    u = usr[0]
    if (str(u.get('USU_ACTIVO') or 'S').upper() != 'S' or u.get('USU_ROL') not in ROLES_CON_LLAVE
            or int(u.get('USU_EMP_ID') or 0) != int(k['EMP_ID'])):
        return None
    if not api_permitida(k['EMP_ID']):
        return None
    try:
        execute("UPDATE API_KEYS SET KEY_ULTIMO_USO=? WHERE KEY_ID=?",
                [datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'), k['KEY_ID']])
    except Exception:
        pass
    return {'usu_id': u['USU_ID'], 'emp_id': k['EMP_ID'], 'rol': u['USU_ROL'], 'usuario': u.get('USU_USUARIO', ''),
            'type': 'access', 'via': 'api_key', 'key_id': k['KEY_ID']}
