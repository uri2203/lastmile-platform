import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

os.environ.pop('ALLOW_SETUP', None)
# La BD de pruebas usa los usuarios demo (admin/admin123, ...): se piden explicitos.
os.environ.setdefault('SEED_DEMO', 'true')
# Sin cache del estado de usuario: las pruebas cambian roles/activo directo en BD.
os.environ.setdefault('AUTH_USER_CACHE_TTL', '0')

from server import app as flask_app
from server import limiter


@pytest.fixture(scope='session')
def app():
    flask_app.config['TESTING'] = True
    limiter.enabled = False
    yield flask_app


@pytest.fixture(scope='session')
def client(app):
    return app.test_client()


@pytest.fixture(scope='session')
def _seed(client):
    from db import check_empty, execute
    from seed import seed
    if check_empty():
        try:
            seed()
        except Exception:
            pass
    # El lockout de login persiste en lastmile.db entre sesiones de pytest:
    # tests que fallan logins a proposito acumulan intentos y bloquean al
    # usuario para ejecuciones siguientes. Se reinicia aqui.
    try:
        execute("UPDATE USUARIOS SET USU_FAILED_ATTEMPTS=0, USU_LOCKED_UNTIL=NULL")
    except Exception:
        pass
    # El freno de login vive en LOGIN_ATTEMPTS (por usuario+tenant, usuario+IP e IP).
    try:
        execute("DELETE FROM LOGIN_ATTEMPTS")
    except Exception:
        pass


_TOKENS = {}


def _headers_for(client, user, password):
    """Token de sesion reutilizable; se renueva si quedo invalidado (p.ej. una
    prueba suspendio el tenant o cambio la contrasena: eso sube la version de
    token y mata las sesiones abiertas, como debe ser)."""
    from auth import verify_access_token
    token = _TOKENS.get(user)
    if not token or not verify_access_token(token):
        res = client.post('/api/auth/login', json={'user': user, 'pass': password})
        token = (res.get_json() or {}).get('token', '')
        _TOKENS[user] = token
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}


@pytest.fixture
def auth_headers(client, _seed):
    return _headers_for(client, 'admin', 'admin123')


@pytest.fixture
def auth_headers_operador(client, _seed):
    return _headers_for(client, 'operador', 'oper123')


@pytest.fixture(scope='session')
def chofer1_cho_id(client, _seed):
    """CHO_ID del perfil de CHOFERES ligado a la cuenta chofer1 (tenant 1).
    El seed no liga CHOFERES con USUARIOS: se liga con el endpoint real
    (PUT /api/choferes/<id>/link-usuario) en vez de depender del orden de las
    pruebas o de que chofer1 tenga un USU_ID fijo."""
    from db import query
    usu = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='chofer1'")[0]['USU_ID']
    rows = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 AND CHO_USU_ID=? ORDER BY CHO_ID", [usu])
    if rows:
        return rows[0]['CHO_ID']
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")[0]['CHO_ID']
    r = client.put(f'/api/choferes/{cho}/link-usuario', headers=_headers_for(client, 'admin', 'admin123'),
                   json={'usu_id': usu})
    assert r.status_code == 200, r.get_data(as_text=True)
    return cho
