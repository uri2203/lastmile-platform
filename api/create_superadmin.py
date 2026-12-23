"""
Crea o actualiza un usuario SUPERADMIN (operador de la plataforma).

Es un COMANDO ADMINISTRATIVO: se ejecuta a mano en el servidor, NUNCA se expone
por HTTP. El superadmin es el unico rol que puede gestionar tenants globalmente
(/api/saas/*, /api/admin/*). No se puede crear por self-service.

USO:
    cd api
    python create_superadmin.py <usuario> <password>      # crea o resetea
    python create_superadmin.py --if-missing <u> <p>      # solo si no existe (arranque)
  o con variables de entorno (util en Render / CI):
    SUPERADMIN_USER=... SUPERADMIN_PASS=... python create_superadmin.py

Usa la misma DATABASE_URL que la app (SQLite local o PostgreSQL/Supabase).
El superadmin se ubica en una empresa-plataforma dedicada ("PLATAFORMA"),
separada de los tenants cliente. Idempotente: si el usuario ya existe, lo
promueve a superadmin y actualiza su contraseña (bcrypt).
"""
import os
import sys

from db import query, execute
from security import hash_password

PLATFORM_NAME = 'PLATAFORMA'


def _platform_emp_id():
    """Devuelve el EMP_ID de la empresa-plataforma, creandola si no existe."""
    rows = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_NOMBRE = ?", [PLATFORM_NAME])
    if rows:
        return rows[0]['EMP_ID']
    execute(
        "INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_TELEFONO, EMP_ESTATUS, EMP_PLAN, EMP_EMAIL_VERIFIED) "
        "VALUES (?, '', '', '', 'ACTIVA', 'PLATAFORMA', 'S')",
        [PLATFORM_NAME]
    )
    rows = query(
        "SELECT EMP_ID FROM EMPRESAS WHERE EMP_NOMBRE = ? ORDER BY EMP_ID DESC LIMIT 1",
        [PLATFORM_NAME]
    )
    return rows[0]['EMP_ID']


def _find_superadmin(usuario):
    """Solo cuentas superadmin con ese nombre: un usuario homonimo de un tenant
    cliente (p.ej. su 'admin') NUNCA se promueve ni se mueve de empresa."""
    return query("SELECT USU_ID, USU_EMP_ID FROM USUARIOS WHERE UPPER(USU_USUARIO) = UPPER(?) "
                 "AND USU_ROL = 'superadmin'", [usuario])


def create_or_update_superadmin(usuario, password):
    """Crea el superadmin o le pone esta contrasena. Devuelve (accion, emp_id)."""
    if not usuario or not password:
        raise ValueError('usuario y password son requeridos')
    emp_id = _platform_emp_id()
    pass_hash = hash_password(password)
    existing = _find_superadmin(usuario)
    if existing:
        execute(
            "UPDATE USUARIOS SET USU_PASS=?, USU_EMP_ID=?, USU_ACTIVO='S' WHERE USU_ID=?",
            [pass_hash, emp_id, existing[0]['USU_ID']]
        )
        try:
            from auth import bump_token_version
            bump_token_version(existing[0]['USU_ID'])  # contrasena nueva => sesiones viejas fuera
        except Exception:
            pass
        return ('actualizado', emp_id)
    execute(
        "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO) "
        "VALUES (?, ?, ?, ?, '', 'superadmin', 'S')",
        [emp_id, usuario, pass_hash, f'Superadmin {usuario}']
    )
    return ('creado', emp_id)


def ensure_superadmin(usuario, password, force_reset=False):
    """Para el arranque: crea el superadmin SOLO si no existe. Con force_reset
    (FORCE_SUPERADMIN_RESET=true) le reescribe la contrasena.

    Antes el entrypoint reescribia SUPERADMIN_PASS en cada arranque: un cambio
    de contrasena hecho desde la app se perdia en el siguiente deploy."""
    if _find_superadmin(usuario) and not force_reset:
        return ('sin cambios (ya existe)', None)
    return create_or_update_superadmin(usuario, password)


def _truthy(v):
    return str(v or '').strip().lower() in ('1', 'true', 'yes', 'si')


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    flags = {a for a in sys.argv[1:] if a.startswith('--')}
    usuario = args[0] if len(args) > 0 else os.environ.get('SUPERADMIN_USER', '')
    password = args[1] if len(args) > 1 else os.environ.get('SUPERADMIN_PASS', '')
    if not usuario or not password:
        print('Uso: python create_superadmin.py [--if-missing] [--force] <usuario> <password>')
        print('  (o define las variables de entorno SUPERADMIN_USER y SUPERADMIN_PASS)')
        sys.exit(1)
    from security import validate_password_strength
    ok, err = validate_password_strength(password)
    if not ok:
        print(f'[SUPERADMIN] Contrasena rechazada: {err}')
        sys.exit(1)
    force = '--force' in flags or _truthy(os.environ.get('FORCE_SUPERADMIN_RESET'))
    if '--if-missing' in flags:
        accion, emp_id = ensure_superadmin(usuario, password, force_reset=force)
    else:
        accion, emp_id = create_or_update_superadmin(usuario, password)
    print(f'[SUPERADMIN] Usuario "{usuario}" {accion} (rol=superadmin, emp_id={emp_id}).')
