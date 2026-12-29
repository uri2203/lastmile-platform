"""
Autenticacion real basada en tokens JWT (PyJWT), firmados con FLASK_SECRET_KEY.

Reemplaza la confianza en el header X-Emp-Id (controlable por el cliente) por
un token verificado criptograficamente. El token lleva emp_id y rol, de modo
que el tenant y los permisos se derivan SIEMPRE del token, nunca del header.

Endurecimiento de sesiones:
  - Cada token lleva `jti` (id unico) y `tv` (version de token del usuario).
  - Solo un token `type == 'access'` abre la API; un refresh token (7 dias)
    solo sirve en /api/auth/refresh.
  - En cada request se compara el token contra la BD: usuario activo, mismo
    tenant, mismo rol y misma USU_TOKEN_VERSION. Subir la version (cambio o
    reset de contrasena, desactivar, borrar, cambio de rol, suspension) mata
    TODAS las sesiones del usuario al instante.
  - La blacklist (logout) se guarda en memoria Y en la tabla TOKEN_BLACKLIST,
    asi sobrevive a reinicios/reciclaje del worker y a varios workers.
"""
import os
import time
import uuid
import hashlib
import threading
from functools import wraps

from flask import request, jsonify, g
import jwt

# Vida del token: 12h por defecto, configurable via AUTH_TOKEN_TTL (segundos).
TOKEN_TTL_SECONDS = int(os.environ.get('AUTH_TOKEN_TTL', 12 * 3600))
REFRESH_TTL_SECONDS = 7 * 24 * 3600
ALGORITHM = 'HS256'

# ========================================
# TOKEN BLACKLIST (memoria + BD persistente)
# ========================================
# clave (jti o hash del token) -> exp (epoch). La BD es la fuente de verdad;
# la memoria es un cache para no consultar la BD en tokens ya conocidos.
_blacklist = {}
_blacklist_lock = threading.Lock()

_blacklist_cleanup_interval = 3600
_last_cleanup = 0


def _token_hash(token_str):
    """Hash SHA-256 de un token para almacenar en blacklist sin guardar el token entero."""
    return hashlib.sha256(token_str.encode('utf-8')).hexdigest()


def _db():
    """Import diferido de la capa de BD (auth se importa antes de inicializarla)."""
    import db
    return db


def ensure_auth_tables():
    """Migracion idempotente: columna USU_TOKEN_VERSION y tabla TOKEN_BLACKLIST.

    Funciona en PostgreSQL (produccion) y SQLite (dev/pruebas)."""
    db = _db()
    if db.USE_POSTGRES:
        db.run_setup_sql([
            "ALTER TABLE USUARIOS ADD COLUMN IF NOT EXISTS USU_TOKEN_VERSION INTEGER DEFAULT 0",
            """CREATE TABLE IF NOT EXISTS TOKEN_BLACKLIST (
                TB_JTI TEXT PRIMARY KEY,
                TB_USU_ID INTEGER,
                TB_EXPIRES_AT DOUBLE PRECISION NOT NULL,
                TB_CREATED_AT TIMESTAMP DEFAULT NOW())""",
            "CREATE INDEX IF NOT EXISTS IX_TB_EXPIRES ON TOKEN_BLACKLIST(TB_EXPIRES_AT)",
        ])
        return
    try:
        cols = db.query("PRAGMA table_info(USUARIOS)")
        names = {str(c.get('name', '')).upper() for c in cols}
        if names and 'USU_TOKEN_VERSION' not in names:
            db.execute("ALTER TABLE USUARIOS ADD COLUMN USU_TOKEN_VERSION INTEGER DEFAULT 0")
    except Exception as e:
        print(f'[AUTH] USU_TOKEN_VERSION migration skipped: {e}')
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS TOKEN_BLACKLIST (
            TB_JTI TEXT PRIMARY KEY,
            TB_USU_ID INTEGER,
            TB_EXPIRES_AT REAL NOT NULL,
            TB_CREATED_AT TEXT DEFAULT (datetime('now')))""")
        db.execute("CREATE INDEX IF NOT EXISTS IX_TB_EXPIRES ON TOKEN_BLACKLIST(TB_EXPIRES_AT)")
    except Exception as e:
        print(f'[AUTH] TOKEN_BLACKLIST migration skipped: {e}')


def _blacklist_key(token_str, payload=None):
    if payload is None:
        payload = decode_token(token_str) or {}
    return payload.get('jti') or _token_hash(token_str)


def blacklist_token(token_str, payload=None):
    """Revoca un token (logout). Se guarda en memoria y en BD hasta que expire."""
    if not token_str:
        return
    if payload is None:
        payload = decode_token(token_str)
    if not payload:
        return  # firma invalida o ya expirado: no hay nada que revocar
    key = _blacklist_key(token_str, payload)
    exp = float(payload.get('exp') or (time.time() + REFRESH_TTL_SECONDS))
    with _blacklist_lock:
        _blacklist[key] = exp
    try:
        # ON CONFLICT ... DO NOTHING sirve igual en PostgreSQL y en SQLite (>= 3.24).
        _db().execute(
            "INSERT INTO TOKEN_BLACKLIST (TB_JTI, TB_USU_ID, TB_EXPIRES_AT) VALUES (?, ?, ?) "
            "ON CONFLICT (TB_JTI) DO NOTHING",
            [key, payload.get('usu_id'), exp])
    except Exception as e:
        print(f'[AUTH] blacklist DB write failed: {e}')


def is_token_blacklisted(token_str, payload=None):
    """True si el token fue revocado (memoria o BD)."""
    if not token_str:
        return False
    if payload is None:
        payload = decode_token(token_str) or {}
    keys = {_token_hash(token_str)}
    if payload.get('jti'):
        keys.add(payload['jti'])
    with _blacklist_lock:
        if any(k in _blacklist for k in keys):
            return True
    try:
        db = _db()
        placeholders = ','.join('?' for _ in keys)
        rows = db.query(
            f"SELECT TB_JTI, TB_EXPIRES_AT FROM TOKEN_BLACKLIST WHERE TB_JTI IN ({placeholders})",
            list(keys))
    except Exception:
        return False
    if rows:
        with _blacklist_lock:
            for r in rows:
                _blacklist[r.get('TB_JTI')] = float(r.get('TB_EXPIRES_AT') or 0)
        return True
    return False


def cleanup_blacklist(force=False):
    """Borra entradas expiradas de la blacklist (memoria y BD). Corre cada hora."""
    global _last_cleanup
    now = time.time()
    if not force and now - _last_cleanup < _blacklist_cleanup_interval:
        return 0
    _last_cleanup = now
    with _blacklist_lock:
        for k in [k for k, exp in _blacklist.items() if exp < now]:
            _blacklist.pop(k, None)
    try:
        return _db().execute("DELETE FROM TOKEN_BLACKLIST WHERE TB_EXPIRES_AT < ?", [now]) or 0
    except Exception:
        return 0


# Alias historico
_cleanup_blacklist = cleanup_blacklist


# ========================================
# VERSION DE TOKEN POR USUARIO
# ========================================
_user_cache = {}
_user_cache_lock = threading.Lock()


def _user_cache_ttl():
    try:
        return float(os.environ.get('AUTH_USER_CACHE_TTL', '5'))
    except ValueError:
        return 5.0


def invalidate_user_cache(usu_id=None):
    with _user_cache_lock:
        if usu_id is None:
            _user_cache.clear()
        else:
            try:
                _user_cache.pop(int(usu_id), None)
            except (TypeError, ValueError):
                pass


def _load_user_state(usu_id):
    """Estado vigente del usuario en BD: activo, rol, tenant y version de token."""
    try:
        usu_id = int(usu_id)
    except (TypeError, ValueError):
        return None
    ttl = _user_cache_ttl()
    now = time.time()
    if ttl > 0:
        with _user_cache_lock:
            hit = _user_cache.get(usu_id)
        if hit and hit[0] > now:
            return hit[1]
    db = _db()
    try:
        rows = db.query(
            "SELECT USU_ID, USU_EMP_ID, USU_ROL, USU_ACTIVO, USU_USUARIO, "
            "COALESCE(USU_TOKEN_VERSION, 0) AS USU_TOKEN_VERSION "
            "FROM USUARIOS WHERE USU_ID = ?", [usu_id])
    except Exception:
        # BD sin la columna (migracion pendiente): versiona como 0
        try:
            rows = db.query(
                "SELECT USU_ID, USU_EMP_ID, USU_ROL, USU_ACTIVO, USU_USUARIO, 0 AS USU_TOKEN_VERSION "
                "FROM USUARIOS WHERE USU_ID = ?", [usu_id])
        except Exception:
            return None
    state = rows[0] if rows else {}
    if ttl > 0:
        with _user_cache_lock:
            _user_cache[usu_id] = (now + ttl, state)
    return state


def get_token_version(usu_id):
    state = _load_user_state(usu_id) or {}
    try:
        return int(state.get('USU_TOKEN_VERSION') or 0)
    except (TypeError, ValueError):
        return 0


def bump_token_version(usu_id):
    """Invalida TODAS las sesiones (access y refresh) de un usuario."""
    try:
        _db().execute(
            "UPDATE USUARIOS SET USU_TOKEN_VERSION = COALESCE(USU_TOKEN_VERSION, 0) + 1 WHERE USU_ID = ?",
            [usu_id])
    except Exception as e:
        print(f'[AUTH] bump_token_version failed: {e}')
    invalidate_user_cache(usu_id)


def bump_tenant_token_version(emp_id):
    """Invalida las sesiones de todos los usuarios de un tenant (suspension)."""
    try:
        _db().execute(
            "UPDATE USUARIOS SET USU_TOKEN_VERSION = COALESCE(USU_TOKEN_VERSION, 0) + 1 WHERE USU_EMP_ID = ?",
            [emp_id])
    except Exception as e:
        print(f'[AUTH] bump_tenant_token_version failed: {e}')
    invalidate_user_cache()


def _matches_db(payload, state):
    """El token sigue vigente solo si coincide con el estado actual del usuario."""
    if not state:
        return False
    if str(state.get('USU_ACTIVO') or '').upper() != 'S':
        return False
    if (state.get('USU_ROL') or '') != (payload.get('rol') or ''):
        return False
    try:
        if int(state.get('USU_EMP_ID')) != int(payload.get('emp_id')):
            return False
    except (TypeError, ValueError):
        return False
    try:
        tv = int(payload.get('tv') or 0)
    except (TypeError, ValueError):
        return False
    return tv == int(state.get('USU_TOKEN_VERSION') or 0)


# ========================================
# EMISION Y VERIFICACION
# ========================================
def _secret():
    """Clave de firma. Misma que usa Flask (FLASK_SECRET_KEY)."""
    try:
        from flask import current_app
        return current_app.config.get('SECRET_KEY') or os.environ.get('FLASK_SECRET_KEY', '')
    except RuntimeError:
        return os.environ.get('FLASK_SECRET_KEY', '')


def _encode(usu_id, emp_id, rol, usuario, ttl, kind, tv=None):
    now = int(time.time())
    if tv is None:
        tv = get_token_version(usu_id)
    payload = {
        'usu_id': usu_id,
        'emp_id': emp_id,
        'rol': rol,
        'usuario': usuario,
        'iat': now,
        'exp': now + ttl,
        'type': kind,
        'tv': int(tv or 0),
        'jti': uuid.uuid4().hex,
    }
    return jwt.encode(payload, _secret(), algorithm=ALGORITHM)


def generate_token(usu_id, emp_id, rol, usuario='', tv=None):
    """Emite un JWT de acceso firmado con la identidad del usuario autenticado."""
    return _encode(usu_id, emp_id, rol, usuario, TOKEN_TTL_SECONDS, 'access', tv)


SOPORTE_TTL_SECONDS = 3600


def generate_support_token(usu_id, emp_id, rol, usuario, superadmin_id, superadmin_usuario, superadmin_emp):
    """Token de ACCESO de una sesion de soporte ("Entrar como"): abre la sesion
    del usuario sin su contrasena, dura 1 hora, no tiene refresh y lleva quien
    entro (imp*) para la bitacora y las restricciones de la sesion."""
    now = int(time.time())
    payload = {
        'usu_id': usu_id,
        'emp_id': emp_id,
        'rol': rol,
        'usuario': usuario,
        'iat': now,
        'exp': now + SOPORTE_TTL_SECONDS,
        'type': 'access',
        'tv': get_token_version(usu_id),
        'jti': uuid.uuid4().hex,
        'imp': superadmin_id,
        'imp_usuario': superadmin_usuario,
        'imp_emp': superadmin_emp,
        'imp_tv': get_token_version(superadmin_id),
    }
    return jwt.encode(payload, _secret(), algorithm=ALGORITHM), payload


def _soporte_vigente(payload):
    """Una sesion de soporte sigue viva solo si quien entro sigue siendo un
    superadmin activo con la misma version de token, y la empresa la permite
    (de prueba, o SOPORTE_ENTRAR_COMO_TODAS=1)."""
    sa = _load_user_state(payload.get('imp'))
    if not sa or str(sa.get('USU_ACTIVO') or '').upper() != 'S' or sa.get('USU_ROL') != 'superadmin':
        return False
    try:
        if int(payload.get('imp_tv') or 0) != int(sa.get('USU_TOKEN_VERSION') or 0):
            return False
    except (TypeError, ValueError):
        return False
    try:
        from datos_prueba import entrar_como_permitido
        return entrar_como_permitido(payload.get('emp_id'))
    except Exception:
        return False


def generate_refresh_token(usu_id, emp_id, rol, usuario='', tv=None):
    """Emite un refresh token con vida larga (7 dias). Solo sirve en /api/auth/refresh."""
    return _encode(usu_id, emp_id, rol, usuario, REFRESH_TTL_SECONDS, 'refresh', tv)


def decode_token(token):
    """Devuelve el payload si el token es valido y no expiro, o None.
    Solo verifica firma y expiracion; para autorizar usa verify_access_token."""
    try:
        return jwt.decode(token, _secret(), algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None


def verify_access_token(token):
    """Payload de un token de ACCESO vigente (firma, tipo, blacklist y estado en BD) o None."""
    if not token:
        return None
    payload = decode_token(token)
    if not payload or payload.get('type') != 'access':
        return None
    if is_token_blacklisted(token, payload):
        return None
    cleanup_blacklist()
    if not _matches_db(payload, _load_user_state(payload.get('usu_id'))):
        return None
    if payload.get('imp') and not _soporte_vigente(payload):
        return None
    return payload


def refresh_access_token(refresh_token):
    """Intercambia un refresh token por un nuevo access token. Devuelve (token, error).

    Revisa blacklist, usuario activo, version de token y emite el access con el
    rol y tenant ACTUALES de la BD (nunca los viejos del refresh)."""
    payload = decode_token(refresh_token)
    if not payload:
        return None, 'Token invalido o expirado'
    if payload.get('type') != 'refresh':
        return None, 'No es un refresh token'
    if is_token_blacklisted(refresh_token, payload):
        return None, 'Token revocado'
    state = _load_user_state(payload.get('usu_id'))
    if not _matches_db(payload, state):
        return None, 'Sesion invalida. Inicia sesion nuevamente'
    new_token = generate_token(
        state['USU_ID'], state['USU_EMP_ID'], state['USU_ROL'],
        state.get('USU_USUARIO') or payload.get('usuario', ''),
        tv=state.get('USU_TOKEN_VERSION') or 0,
    )
    return new_token, None


def _bearer_token():
    """Extrae el token del header Authorization: Bearer <token> (o una llave de
    API en X-API-Key)."""
    header = request.headers.get('Authorization', '')
    if header.startswith('Bearer '):
        return header[7:].strip()
    llave = (request.headers.get('X-API-Key') or '').strip()
    if llave:
        return llave
    return None


def current_identity():
    """Identidad verificada a partir del header Authorization, o None.

    Se memoriza por request (gate + decorador no repiten las consultas)."""
    token = _bearer_token()
    if not token:
        return None
    # En el environ de la request (no en flask.g, que puede compartirse entre
    # requests si hay un app context externo activo).
    cached = request.environ.get('lastmile.auth_ident')
    if cached and cached[0] == token:
        return cached[1]
    if token.startswith('lmk_'):
        # Llave de API de la empresa (api_keys.py): actua con el rol vigente
        # de quien la creo, solo si el plan incluye la API.
        from api_keys import verificar
        ident = verificar(token)
    else:
        ident = verify_access_token(token)
    request.environ['lastmile.auth_ident'] = (token, ident)
    return ident


def via_api_key():
    """True si la request se autentico con una llave de API (no con sesion)."""
    ident = current_identity()
    return bool(ident and ident.get('via') == 'api_key')


def current_token():
    """Devuelve el token crudo actual (para blacklisting)."""
    return _bearer_token()


def _apply_identity(ident):
    """Guarda la identidad verificada en el contexto de la request (flask.g)."""
    g.emp_id = ident.get('emp_id')
    g.rol = ident.get('rol')
    g.usu_id = ident.get('usu_id')
    g.usuario = ident.get('usuario', '')
    g.soporte = ident.get('imp_usuario') if ident.get('imp') else None


def requiere_auth(fn):
    """Exige un token valido. Deja la identidad en flask.g."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        ident = current_identity()
        if not ident:
            return jsonify({'success': False, 'error': 'No autenticado'}), 401
        _apply_identity(ident)
        return fn(*args, **kwargs)
    return wrapper


def requiere_rol(*roles):
    """Exige un token valido cuyo rol este en `roles` (ej. 'admin')."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ident = current_identity()
            if not ident:
                return jsonify({'success': False, 'error': 'No autenticado'}), 401
            if ident.get('rol') not in roles:
                return jsonify({'success': False, 'error': 'No autorizado'}), 403
            _apply_identity(ident)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def requiere_superadmin(fn):
    """
    Exige rol 'superadmin' (operador de la plataforma).
    Para la gestion GLOBAL de tenants: un admin de un tenant cliente NO pasa.
    """
    return requiere_rol('superadmin')(fn)
