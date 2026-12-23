"""
Freno de fuerza bruta del login con retardo progresivo (sin bloqueo duro global).

Antes: 3 fallos con un nombre de usuario bloqueaban 15 min a TODOS los usuarios
con ese nombre en TODAS las empresas (p.ej. todos los 'admin', incluido el
superadmin si se conocia su usuario), y el mensaje "Te quedan N intentos" solo
salia si el usuario existia (enumeracion de cuentas).

Ahora se cuentan fallos en tres llaves, guardadas en la tabla LOGIN_ATTEMPTS
(sobrevive reinicios y sirve con varios workers):

  uip:<USUARIO>:<emp|*>:<ip>  fallos de ese usuario desde esa IP. Freno rapido
                              (3 fallos) que solo castiga al que se equivoca.
  u:<USUARIO>:<emp>           fallos contra la cuenta de ese tenant desde
                              cualquier IP (fuerza bruta distribuida). Umbral
                              alto para que un atacante no deje fuera al dueno.
  ip:<ip>                     fallos desde una IP contra cualquier usuario.

Pasado el umbral, cada fallo duplica la espera (30 s, 60 s, 120 s ... hasta
15 min). Los contadores se olvidan tras una ventana sin fallos. Las llaves
existen igual para usuarios que no existen, asi que la respuesta es identica
exista o no la cuenta.
"""
import os
import time

from db import query, execute, USE_POSTGRES


def _cfg(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _rules():
    """(umbral de fallos libres, retardo base en s) por tipo de llave."""
    return {
        'uip': (_cfg('LOGIN_THROTTLE_USER_IP_FREE', 3), _cfg('LOGIN_THROTTLE_BASE_SECONDS', 30)),
        'u': (_cfg('LOGIN_THROTTLE_USER_FREE', 10), _cfg('LOGIN_THROTTLE_BASE_SECONDS', 30)),
        'ip': (_cfg('LOGIN_THROTTLE_IP_FREE', 20), _cfg('LOGIN_THROTTLE_BASE_SECONDS', 30)),
    }


def _max_delay():
    return _cfg('LOGIN_THROTTLE_MAX_SECONDS', 15 * 60)


def _window():
    return _cfg('LOGIN_THROTTLE_WINDOW_SECONDS', 15 * 60)


def ensure_login_attempts_table():
    """Migracion idempotente (PostgreSQL y SQLite)."""
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(["""CREATE TABLE IF NOT EXISTS LOGIN_ATTEMPTS (
            LA_KEY TEXT PRIMARY KEY,
            LA_FAILS INTEGER DEFAULT 0,
            LA_LAST_FAIL DOUBLE PRECISION,
            LA_BLOCKED_UNTIL DOUBLE PRECISION)"""])
        return
    try:
        execute("""CREATE TABLE IF NOT EXISTS LOGIN_ATTEMPTS (
            LA_KEY TEXT PRIMARY KEY,
            LA_FAILS INTEGER DEFAULT 0,
            LA_LAST_FAIL REAL,
            LA_BLOCKED_UNTIL REAL)""")
    except Exception as e:
        print(f'[LOGIN] LOGIN_ATTEMPTS migration skipped: {e}')


def _norm_user(usuario):
    return (usuario or '').strip().upper()


def user_ip_key(usuario, emp_scope, ip):
    return f'uip:{_norm_user(usuario)}:{emp_scope if emp_scope else "*"}:{ip or "-"}'


def user_key(usuario, emp_id):
    return f'u:{_norm_user(usuario)}:{emp_id if emp_id else "*"}'


def ip_key(ip):
    return f'ip:{ip or "-"}'


def _get(keys):
    if not keys:
        return {}
    try:
        rows = query(
            f"SELECT LA_KEY, LA_FAILS, LA_LAST_FAIL, LA_BLOCKED_UNTIL FROM LOGIN_ATTEMPTS "
            f"WHERE LA_KEY IN ({','.join('?' for _ in keys)})", list(keys))
    except Exception:
        return {}
    return {r['LA_KEY']: r for r in rows}


def blocked_seconds(keys):
    """Segundos que faltan de espera (0 si ninguna llave esta frenada)."""
    now = time.time()
    worst = 0.0
    for r in _get(keys).values():
        until = float(r.get('LA_BLOCKED_UNTIL') or 0)
        if until > now:
            worst = max(worst, until - now)
    return int(worst) + (1 if worst > int(worst) else 0)


_last_cleanup = 0.0


def register_failure(keys):
    """Suma un fallo a cada llave y aplica el retardo progresivo."""
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup > 3600:  # limpieza periodica de llaves viejas
        _last_cleanup = now
        cleanup()
    rules = _rules()
    current = _get(keys)
    for key in keys:
        kind = key.split(':', 1)[0]
        free, base = rules.get(kind, rules['u'])
        row = current.get(key)
        fails = 0
        if row:
            last = float(row.get('LA_LAST_FAIL') or 0)
            fails = int(row.get('LA_FAILS') or 0) if now - last < _window() else 0
        fails += 1
        blocked_until = None
        if fails >= free:
            delay = min(_max_delay(), base * (2 ** (fails - free)))
            blocked_until = now + delay
        try:
            if row:
                execute("UPDATE LOGIN_ATTEMPTS SET LA_FAILS=?, LA_LAST_FAIL=?, LA_BLOCKED_UNTIL=? WHERE LA_KEY=?",
                        [fails, now, blocked_until, key])
            else:
                execute("INSERT INTO LOGIN_ATTEMPTS (LA_KEY, LA_FAILS, LA_LAST_FAIL, LA_BLOCKED_UNTIL) "
                        "VALUES (?, ?, ?, ?)", [key, fails, now, blocked_until])
        except Exception as e:
            print(f'[LOGIN] register_failure {kind} failed: {e}')


def clear(keys):
    if not keys:
        return
    try:
        execute(f"DELETE FROM LOGIN_ATTEMPTS WHERE LA_KEY IN ({','.join('?' for _ in keys)})", list(keys))
    except Exception:
        pass


def clear_user(usuario, emp_id):
    """Desbloqueo manual (admin): borra la llave de la cuenta y sus llaves por IP."""
    u = _norm_user(usuario)
    try:
        execute("DELETE FROM LOGIN_ATTEMPTS WHERE LA_KEY = ? OR LA_KEY LIKE ? OR LA_KEY LIKE ?",
                [user_key(u, emp_id), f'uip:{u}:{emp_id}:%', f'uip:{u}:*:%'])
    except Exception:
        pass


def cleanup(older_than=None):
    """Borra contadores viejos (sin fallos dentro de la ventana y sin espera vigente)."""
    now = time.time()
    limit = now - (older_than if older_than is not None else _window())
    try:
        return execute("DELETE FROM LOGIN_ATTEMPTS WHERE LA_LAST_FAIL < ? "
                       "AND (LA_BLOCKED_UNTIL IS NULL OR LA_BLOCKED_UNTIL < ?)", [limit, now])
    except Exception:
        return 0
