"""Tests del emisor push: debe leer NOTIF_DISPOSITIVOS y MOBILE_PUSH_TOKENS."""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)


@pytest.fixture(scope='module')
def client():
    from server import app, limiter
    app.config['TESTING'] = True
    limiter.enabled = False
    from db import check_empty
    from seed import seed
    if check_empty():
        try:
            seed()
        except Exception:
            pass
    return app.test_client()


def _ensure_mobile_table():
    from db import USE_POSTGRES, execute
    pk = 'SERIAL PRIMARY KEY' if USE_POSTGRES else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    execute(f'''CREATE TABLE IF NOT EXISTS MOBILE_PUSH_TOKENS (
        id {pk},
        emp_id INTEGER, usu_id INTEGER, push_token TEXT,
        platform TEXT, role TEXT, created_at TIMESTAMP
    )''')


def test_send_push_to_chofer_incluye_token_de_app_nativa(client):
    from db import execute, query
    _ensure_mobile_table()
    cho = query("SELECT CHO_ID, CHO_USU_ID FROM CHOFERES WHERE EMP_ID=1 AND CHO_USU_ID IS NOT NULL LIMIT 1")
    if not cho:
        # vincular si hace falta
        user = query("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=1 AND USU_ROL='chofer' LIMIT 1")
        cho_row = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 LIMIT 1")
        if not (user and cho_row):
            pytest.skip('sin chofer vinculado en seed')
        execute("UPDATE CHOFERES SET CHO_USU_ID=? WHERE CHO_ID=?", [user[0]['USU_ID'], cho_row[0]['CHO_ID']])
        cho = query("SELECT CHO_ID, CHO_USU_ID FROM CHOFERES WHERE CHO_ID=?", [cho_row[0]['CHO_ID']])
    cho_id, usu_id = cho[0]['CHO_ID'], cho[0]['CHO_USU_ID']
    execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE emp_id=1")
    execute("INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role) VALUES (?,?,?,?,?)",
            [1, usu_id, 'ExponentPushToken[test-chofer]', 'ios', 'chofer'])

    with mock.patch('requests.post') as post:
        from notification_service import send_push_to_chofer
        send_push_to_chofer(cho_id, 1, 'hola', 'texto')
        assert post.called
        sent = post.call_args.kwargs.get('json') or post.call_args[1].get('json')
        toks = [m['to'] for m in sent]
        assert 'ExponentPushToken[test-chofer]' in toks


def test_send_push_to_admins_incluye_token_de_app_nativa(client):
    from db import execute, query
    _ensure_mobile_table()
    user = query("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=1 AND USU_ROL='admin' LIMIT 1")
    assert user
    execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE emp_id=1")
    execute("INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role) VALUES (?,?,?,?,?)",
            [1, user[0]['USU_ID'], 'ExponentPushToken[test-admin]', 'android', 'admin'])

    with mock.patch('requests.post') as post:
        from notification_service import send_push_to_admins
        send_push_to_admins(1, 'hola', 'texto')
        assert post.called
        sent = post.call_args.kwargs.get('json') or post.call_args[1].get('json')
        toks = [m['to'] for m in sent]
        assert 'ExponentPushToken[test-admin]' in toks
