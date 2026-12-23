import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

os.environ.pop('ALLOW_SETUP', None)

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


@pytest.fixture(scope='session')
def auth_headers(client, _seed):
    res = client.post('/api/auth/login', json={'user': 'admin', 'pass': 'admin123'})
    data = res.get_json()
    token = data.get('token', '')
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}


@pytest.fixture(scope='session')
def auth_headers_operador(client, _seed):
    res = client.post('/api/auth/login', json={'user': 'operador', 'pass': 'oper123'})
    data = res.get_json()
    token = data.get('token', '')
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}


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
    tok = client.post('/api/auth/login', json={'user': 'admin', 'pass': 'admin123'}).get_json()['token']
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")[0]['CHO_ID']
    r = client.put(f'/api/choferes/{cho}/link-usuario', headers={'Authorization': f'Bearer {tok}'},
                   json={'usu_id': usu})
    assert r.status_code == 200, r.get_data(as_text=True)
    return cho
