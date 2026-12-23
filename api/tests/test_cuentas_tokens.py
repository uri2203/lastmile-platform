"""
Cuentas y sesiones:
  1. Escalada a superadmin por /api/usuarios (rol del body sin validar).
  2. Saneo global del JSON (antes no hacia nada).
  3. Tokens: refresh como access, refresh revocado, usuario desactivado o bajado
     de rol, cambio/reset de contrasena que no cerraba sesiones, blacklist en memoria.
  4. Freno de login: bloqueo global por nombre de usuario y enumeracion.
  5. Reset de contrasena: varios codigos vivos, sin tope de intentos, en claro.
"""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)

from db import query, execute  # noqa: E402
from security import hash_password  # noqa: E402

PW = 'ClaveSegura123'


@pytest.fixture(scope='module')
def client():
    from server import app, limiter
    app.config['TESTING'] = True
    limiter.enabled = False
    return app.test_client()


@pytest.fixture(autouse=True)
def _limpia_freno():
    execute("DELETE FROM LOGIN_ATTEMPTS")
    yield
    execute("DELETE FROM LOGIN_ATTEMPTS")


def _h(tok):
    return {'Authorization': f'Bearer {tok}', 'Content-Type': 'application/json'}


def _login(client, user, pw=PW, ip='10.9.0.1', **extra):
    body = {'user': user, 'pass': pw}
    body.update(extra)
    return client.post('/api/auth/login', json=body, environ_base={'REMOTE_ADDR': ip})


def _tokens(client, user, pw=PW, ip='10.9.0.1'):
    d = _login(client, user, pw, ip).get_json()
    assert d.get('success'), d
    return d['token'], d['refresh_token']


def _mk_user(usuario, rol='operacion', emp=2, pw=PW, email=None):
    execute("DELETE FROM USUARIOS WHERE USU_USUARIO=? AND USU_EMP_ID=?", [usuario, emp])
    execute(
        "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO) "
        "VALUES (?, ?, ?, ?, ?, ?, 'S')",
        [emp, usuario, hash_password(pw), usuario, email or f'{usuario}@prueba.test', rol])
    return query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=? AND USU_EMP_ID=?", [usuario, emp])[0]['USU_ID']


def _rm_user(usuario):
    execute("DELETE FROM USUARIOS WHERE USU_USUARIO=?", [usuario])


@pytest.fixture
def admin_t2():
    uid = _mk_user('tt_admin2', 'admin')
    yield uid
    _rm_user('tt_admin2')


# =====================================================================
# 1. Escalada de rol
# =====================================================================

def test_admin_no_crea_superadmin(client, admin_t2):
    tok, _ = _tokens(client, 'tt_admin2')
    r = client.post('/api/usuarios', headers=_h(tok),
                    json={'usuario': 'tt_evil', 'nombre': 'x', 'password': PW, 'rol': 'superadmin'})
    try:
        assert r.status_code == 403, r.get_data(as_text=True)
        assert not query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='tt_evil'")
    finally:
        _rm_user('tt_evil')


def test_admin_no_inventa_roles(client, admin_t2):
    tok, _ = _tokens(client, 'tt_admin2')
    r = client.post('/api/usuarios', headers=_h(tok),
                    json={'usuario': 'tt_raro', 'nombre': 'x', 'password': PW, 'rol': 'root'})
    _rm_user('tt_raro')
    assert r.status_code == 400


def test_alta_exige_contrasena_fuerte(client, admin_t2):
    tok, _ = _tokens(client, 'tt_admin2')
    r = client.post('/api/usuarios', headers=_h(tok),
                    json={'usuario': 'tt_debil', 'nombre': 'x', 'password': 'x', 'rol': 'chofer'})
    _rm_user('tt_debil')
    assert r.status_code == 400


def test_admin_crea_roles_permitidos(client, admin_t2):
    tok, _ = _tokens(client, 'tt_admin2')
    try:
        for rol in ('admin', 'operacion', 'chofer', 'cliente'):
            r = client.post('/api/usuarios', headers=_h(tok),
                            json={'usuario': f'tt_ok_{rol}', 'nombre': 'x', 'password': PW, 'rol': rol})
            assert r.status_code == 200, (rol, r.get_data(as_text=True))
        rows = query("SELECT USU_ROL FROM USUARIOS WHERE USU_USUARIO LIKE 'tt_ok_%' AND USU_EMP_ID=2")
        assert sorted(r['USU_ROL'] for r in rows) == ['admin', 'chofer', 'cliente', 'operacion']
        assert query("SELECT 1 FROM AUDIT_LOG WHERE AUD_ACCION='usuario_created' AND EMP_ID=2")
    finally:
        execute("DELETE FROM USUARIOS WHERE USU_USUARIO LIKE 'tt_ok_%'")


def test_admin_no_se_sube_el_rol(client, admin_t2):
    tok, _ = _tokens(client, 'tt_admin2')
    r = client.put(f'/api/usuarios/{admin_t2}', headers=_h(tok),
                   json={'usuario': 'tt_admin2', 'nombre': 'A', 'rol': 'superadmin', 'activo': 'S'})
    assert r.status_code == 403
    assert query("SELECT USU_ROL FROM USUARIOS WHERE USU_ID=?", [admin_t2])[0]['USU_ROL'] == 'admin'
    # Tampoco se baja a si mismo
    r = client.put(f'/api/usuarios/{admin_t2}', headers=_h(tok), json={'rol': 'chofer'})
    assert r.status_code == 403


def test_admin_no_sube_a_otro_a_superadmin(client, admin_t2):
    uid = _mk_user('tt_ops2', 'operacion')
    try:
        tok, _ = _tokens(client, 'tt_admin2')
        r = client.put(f'/api/usuarios/{uid}', headers=_h(tok), json={'rol': 'superadmin'})
        assert r.status_code == 403
        assert query("SELECT USU_ROL FROM USUARIOS WHERE USU_ID=?", [uid])[0]['USU_ROL'] == 'operacion'
    finally:
        _rm_user('tt_ops2')


def test_admin_no_toca_cuenta_superadmin_de_su_tenant(client, admin_t2):
    sa = _mk_user('tt_sa_t2', 'superadmin')
    try:
        tok, _ = _tokens(client, 'tt_admin2')
        r = client.put(f'/api/usuarios/{sa}', headers=_h(tok), json={'password': 'OtraClave999'})
        assert r.status_code == 403
        r = client.delete(f'/api/usuarios/{sa}', headers=_h(tok))
        assert r.status_code == 403
        assert query("SELECT 1 FROM USUARIOS WHERE USU_ID=?", [sa])
    finally:
        _rm_user('tt_sa_t2')


def test_put_sin_rol_no_degrada(client, admin_t2):
    uid = _mk_user('tt_chofer2', 'chofer')
    try:
        tok, _ = _tokens(client, 'tt_admin2')
        r = client.put(f'/api/usuarios/{uid}', headers=_h(tok), json={'nombre': 'Nuevo nombre'})
        assert r.status_code == 200
        row = query("SELECT USU_ROL, USU_NOMBRE FROM USUARIOS WHERE USU_ID=?", [uid])[0]
        assert row['USU_ROL'] == 'chofer' and row['USU_NOMBRE'] == 'Nuevo nombre'
    finally:
        _rm_user('tt_chofer2')


def test_admin_de_tenant_nuevo_no_llega_a_superadmin(client):
    """La cadena completa: un tenant recien dado de alta (lo que deja
    /api/onboarding/register: empresa + usuario rol admin) intenta superadmin."""
    rfc = 'TTO' + str(int(time.time()))[-7:] + 'X1'
    execute("INSERT INTO EMPRESAS (EMP_RFC, EMP_NOMBRE, EMP_EMAIL, EMP_ESTATUS, EMP_EMAIL_VERIFIED) "
            "VALUES (?, 'TT Nuevo', 'tt@x.test', 'ACTIVA', 'S')", [rfc])
    emp = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC=?", [rfc])[0]['EMP_ID']
    me = _mk_user(f'tt_nuevo_{emp}', 'admin', emp=emp)
    try:
        tok, _ = _tokens(client, f'tt_nuevo_{emp}')
        r = client.post('/api/usuarios', headers=_h(tok),
                        json={'usuario': f'tt_nuevo_sa_{emp}', 'nombre': 'x', 'password': PW, 'rol': 'superadmin'})
        assert r.status_code == 403
        r = client.put(f'/api/usuarios/{me}', headers=_h(tok), json={'rol': 'superadmin'})
        assert r.status_code == 403
        assert not query("SELECT 1 FROM USUARIOS WHERE USU_EMP_ID=? AND USU_ROL='superadmin'", [emp])
        tok2, _ = _tokens(client, f'tt_nuevo_{emp}')
        assert client.get('/api/saas/tenants', headers=_h(tok2)).status_code == 403
    finally:
        # AUDIT_LOG tiene FK a EMPRESAS (Postgres la hace cumplir): las altas
        # rechazadas de arriba dejan su rastro y hay que quitarlo antes.
        execute("DELETE FROM AUDIT_LOG WHERE EMP_ID=?", [emp])
        execute("DELETE FROM USUARIOS WHERE USU_EMP_ID=?", [emp])
        execute("DELETE FROM EMPRESAS WHERE EMP_ID=?", [emp])


def test_superadmin_si_puede_asignar_superadmin(client):
    from create_superadmin import create_or_update_superadmin
    create_or_update_superadmin('tt_root', PW)
    try:
        tok, _ = _tokens(client, 'tt_root')
        r = client.post('/api/usuarios', headers=_h(tok),
                        json={'usuario': 'tt_root2', 'nombre': 'x', 'password': PW, 'rol': 'superadmin'})
        assert r.status_code == 200, r.get_data(as_text=True)
    finally:
        _rm_user('tt_root')
        _rm_user('tt_root2')


# =====================================================================
# 2. Saneo del JSON
# =====================================================================

def test_saneo_quita_etiquetas_y_respeta_contrasenas(client, admin_t2):
    tok, _ = _tokens(client, 'tt_admin2')
    pw_rara = 'Abc<b>123</b>x'
    r = client.post('/api/usuarios', headers=_h(tok), json={
        'usuario': 'tt_xss', 'nombre': '<img src=x onerror=alert(1)>Juan', 'password': pw_rara, 'rol': 'chofer'})
    try:
        assert r.status_code == 200, r.get_data(as_text=True)
        row = query("SELECT USU_NOMBRE FROM USUARIOS WHERE USU_USUARIO='tt_xss'")[0]
        assert row['USU_NOMBRE'] == 'Juan'
        # La contrasena llega intacta: se puede iniciar sesion con ella.
        assert _login(client, 'tt_xss', pw_rara).get_json().get('success') is True
    finally:
        _rm_user('tt_xss')


def test_saneo_aplica_a_get_json_force_y_exime_html_legitimo():
    from server import app
    with app.test_request_context('/api/pedidos', method='POST', data='{"a": "<script>x</script>ok"}',
                                  content_type='text/plain'):
        from flask import request
        assert request.get_json(force=True) == {'a': 'xok'}
    with app.test_request_context('/api/whitelabel/config', method='POST',
                                  json={'custom_js': 'if (a < b && c > d) {}', 'nombre': '<i>T</i>'}):
        from flask import request
        d = request.json
        assert d['custom_js'] == 'if (a < b && c > d) {}'
        assert d['nombre'] == 'T'
    with app.test_request_context('/api/webhooks/stripe', method='POST', json={'x': '<b>y</b>'}):
        from flask import request
        assert request.json == {'x': '<b>y</b>'}


# =====================================================================
# 3. Tokens y sesiones
# =====================================================================

@pytest.fixture
def ops_user():
    uid = _mk_user('tt_ops', 'operacion')
    yield uid
    _rm_user('tt_ops')


def test_refresh_token_no_sirve_como_access(client, ops_user):
    acc, ref = _tokens(client, 'tt_ops')
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 200
    assert client.get('/api/pedidos?limite=1', headers=_h(ref)).status_code == 401


def test_logout_revoca_access_y_refresh(client, ops_user):
    acc, ref = _tokens(client, 'tt_ops')
    assert client.post('/api/auth/logout', headers=_h(acc), json={'refresh_token': ref}).status_code == 200
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401


def test_blacklist_persiste_fuera_de_memoria(client, ops_user):
    import auth
    acc, ref = _tokens(client, 'tt_ops')
    client.post('/api/auth/logout', headers=_h(acc), json={'refresh_token': ref})
    auth._blacklist.clear()  # simula reinicio / otro worker
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401


def test_limpieza_de_blacklist_borra_expirados():
    import auth
    execute("DELETE FROM TOKEN_BLACKLIST WHERE TB_JTI='tt-viejo'")
    execute("INSERT INTO TOKEN_BLACKLIST (TB_JTI, TB_USU_ID, TB_EXPIRES_AT) VALUES ('tt-viejo', 0, ?)",
            [time.time() - 10])
    assert query("SELECT 1 FROM TOKEN_BLACKLIST WHERE TB_JTI='tt-viejo'")
    auth.cleanup_blacklist(force=True)
    assert not query("SELECT 1 FROM TOKEN_BLACKLIST WHERE TB_JTI='tt-viejo'")


def test_usuario_desactivado_pierde_acceso_y_refresh(client, ops_user):
    acc, ref = _tokens(client, 'tt_ops')
    execute("UPDATE USUARIOS SET USU_ACTIVO='N' WHERE USU_ID=?", [ops_user])
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401


def test_rol_bajado_en_bd_invalida_token_viejo(client, admin_t2):
    acc, ref = _tokens(client, 'tt_admin2')
    assert client.get('/api/usuarios', headers=_h(acc)).status_code == 200
    execute("UPDATE USUARIOS SET USU_ROL='chofer' WHERE USU_ID=?", [admin_t2])
    assert client.get('/api/usuarios', headers=_h(acc)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401


def test_cambio_de_rol_por_api_cierra_sesiones_del_afectado(client, admin_t2, ops_user):
    adm, _ = _tokens(client, 'tt_admin2')
    acc, ref = _tokens(client, 'tt_ops')
    r = client.put(f'/api/usuarios/{ops_user}', headers=_h(adm), json={'rol': 'chofer'})
    assert r.status_code == 200
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401
    # Al volver a entrar recibe el rol nuevo
    import jwt
    tok, _ = _tokens(client, 'tt_ops')
    assert jwt.decode(tok, options={'verify_signature': False})['rol'] == 'chofer'


def test_desactivar_y_borrar_por_api_cierran_sesiones(client, admin_t2, ops_user):
    adm, _ = _tokens(client, 'tt_admin2')
    acc, _ = _tokens(client, 'tt_ops')
    assert client.put(f'/api/usuarios/{ops_user}', headers=_h(adm), json={'activo': 'N'}).status_code == 200
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    uid = _mk_user('tt_borrar', 'operacion')
    acc2, ref2 = _tokens(client, 'tt_borrar')
    assert client.delete(f'/api/usuarios/{uid}', headers=_h(adm)).status_code == 200
    assert client.get('/api/pedidos?limite=1', headers=_h(acc2)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref2}).status_code == 401


def test_cambio_de_contrasena_cierra_todas_las_sesiones(client, ops_user):
    acc1, ref1 = _tokens(client, 'tt_ops')
    acc2, ref2 = _tokens(client, 'tt_ops')
    r = client.post('/api/auth/change-password', headers=_h(acc1),
                    json={'current_password': PW, 'new_password': 'NuevaClave456'})
    assert r.status_code == 200, r.get_data(as_text=True)
    for acc in (acc1, acc2):
        assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    for ref in (ref1, ref2):
        assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401
    assert _login(client, 'tt_ops', 'NuevaClave456').get_json().get('success') is True


def test_refresh_emite_con_estado_actual(client, ops_user):
    import jwt
    _, ref = _tokens(client, 'tt_ops')
    r = client.post('/api/auth/refresh', json={'refresh_token': ref})
    assert r.status_code == 200
    payload = jwt.decode(r.get_json()['token'], options={'verify_signature': False})
    assert payload['type'] == 'access' and payload['rol'] == 'operacion'


def test_websocket_rechaza_refresh_token(client, ops_user):
    from server import app, socketio
    _, ref = _tokens(client, 'tt_ops')
    sio = socketio.test_client(app, query_string=f'token={ref}')
    assert not sio.is_connected()
    acc, _ = _tokens(client, 'tt_ops')
    sio = socketio.test_client(app, query_string=f'token={acc}')
    assert sio.is_connected()
    sio.disconnect()


def test_cache_de_estado_se_invalida_al_subir_version(ops_user, monkeypatch):
    import auth
    monkeypatch.setenv('AUTH_USER_CACHE_TTL', '60')
    auth.invalidate_user_cache()
    v0 = auth.get_token_version(ops_user)
    auth.bump_token_version(ops_user)
    assert auth.get_token_version(ops_user) == v0 + 1
    auth.invalidate_user_cache()


# =====================================================================
# 4. Freno de login
# =====================================================================

def test_fallos_contra_un_nombre_no_bloquean_otro_tenant(client):
    _mk_user('tt_dup', 'admin', emp=2, pw='TenantDos123')
    _mk_user('tt_dup', 'admin', emp=3, pw='TenantTres123')
    try:
        # Un atacante (varias IPs) falla 5 veces con "tt_dup"
        for i in range(5):
            _login(client, 'tt_dup', 'mala', ip=f'10.8.0.{i}')
        # El dueno del tenant 3 entra sin problema desde su IP
        d = _login(client, 'tt_dup', 'TenantTres123', ip='10.7.7.7').get_json()
        assert d.get('success') is True, d
        assert d['data']['emp_id'] == 3
    finally:
        _rm_user('tt_dup')


def test_mensaje_uniforme_exista_o_no(client, ops_user):
    a = _login(client, 'tt_ops', 'mala', ip='10.6.0.1')
    b = _login(client, 'tt_no_existe_jamas', 'mala', ip='10.6.0.2')
    assert a.status_code == b.status_code
    assert a.get_json()['error'] == b.get_json()['error']
    assert 'intentos' not in a.get_json()['error']


def test_retardo_progresivo_por_usuario_e_ip(client, ops_user):
    import login_throttle
    codes = []
    for _ in range(3):
        codes.append(_login(client, 'tt_ops', 'mala', ip='10.5.0.1').status_code)
    assert codes[-1] == 429
    # Ni la contrasena correcta pasa desde esa IP mientras dura la espera...
    assert _login(client, 'tt_ops', PW, ip='10.5.0.1').status_code == 429
    # ...y un usuario inexistente recibe exactamente el mismo trato.
    for _ in range(3):
        last = _login(client, 'tt_fantasma', 'mala', ip='10.5.0.2')
    assert last.status_code == 429
    # Otra IP no queda bloqueada por lo que hizo la primera.
    assert _login(client, 'tt_ops', PW, ip='10.5.0.3').get_json().get('success') is True
    # La espera crece con cada fallo despues del umbral
    key = login_throttle.user_ip_key('tt_ops', None, '10.5.0.9')
    login_throttle.register_failure([key, key, key][:1])
    login_throttle.register_failure([key])
    login_throttle.register_failure([key])
    w1 = login_throttle.blocked_seconds([key])
    execute("UPDATE LOGIN_ATTEMPTS SET LA_BLOCKED_UNTIL=0 WHERE LA_KEY=?", [key])
    login_throttle.register_failure([key])
    w2 = login_throttle.blocked_seconds([key])
    assert 0 < w1 < w2


def test_fuerza_bruta_distribuida_frena_la_cuenta(client, ops_user, monkeypatch):
    monkeypatch.setenv('LOGIN_THROTTLE_USER_FREE', '4')
    for i in range(4):
        _login(client, 'tt_ops', 'mala', ip=f'10.4.0.{i}')
    r = _login(client, 'tt_ops', PW, ip='10.4.1.1')
    assert r.status_code == 429
    # El admin desbloquea
    adm_uid = _mk_user('tt_admin_unlock', 'admin')
    try:
        tok, _ = _tokens(client, 'tt_admin_unlock', ip='10.4.2.2')
        assert client.post(f'/api/usuarios/{ops_user}/unlock', headers=_h(tok)).status_code == 200
        assert _login(client, 'tt_ops', PW, ip='10.4.1.1').get_json().get('success') is True
    finally:
        _rm_user('tt_admin_unlock')
        assert adm_uid


# =====================================================================
# 5. Reset de contrasena
# =====================================================================

@pytest.fixture
def reset_user(monkeypatch):
    uid = _mk_user('tt_reset', 'operacion', email='tt.reset@prueba.test')
    yield uid
    execute("DELETE FROM PASSWORD_RESET_TOKENS WHERE USU_ID=?", [uid])
    _rm_user('tt_reset')


def _forgot(client, monkeypatch, code):
    import server
    monkeypatch.setattr(server, '_generate_reset_code', lambda length=6: code)
    r = client.post('/api/auth/forgot-password', json={'email': 'tt.reset@prueba.test'})
    assert r.status_code == 200


def test_un_solo_codigo_vivo_y_guardado_con_hash(client, monkeypatch, reset_user):
    _forgot(client, monkeypatch, '111111')
    _forgot(client, monkeypatch, '222222')
    rows = query("SELECT PRT_CODE, PRT_USED FROM PASSWORD_RESET_TOKENS WHERE USU_ID=?", [reset_user])
    assert all(r['PRT_CODE'] not in ('111111', '222222') for r in rows)
    assert sum(1 for r in rows if r['PRT_USED'] == 'N') == 1
    r = client.post('/api/auth/verify-reset-code', json={'email': 'tt.reset@prueba.test', 'code': '111111'})
    assert r.status_code == 400
    r = client.post('/api/auth/verify-reset-code', json={'email': 'tt.reset@prueba.test', 'code': '222222'})
    assert r.status_code == 200 and r.get_json()['reset_token']


def test_maximo_cinco_intentos_por_codigo(client, monkeypatch, reset_user):
    _forgot(client, monkeypatch, '333333')
    for i in range(5):
        r = client.post('/api/auth/verify-reset-code',
                        json={'email': 'tt.reset@prueba.test', 'code': f'00000{i}'})
        assert r.status_code == 400
    # Agotados los intentos, ni el codigo correcto sirve
    r = client.post('/api/auth/verify-reset-code', json={'email': 'tt.reset@prueba.test', 'code': '333333'})
    assert r.status_code == 400


def test_reset_cierra_sesiones(client, monkeypatch, reset_user):
    acc, ref = _tokens(client, 'tt_reset')
    _forgot(client, monkeypatch, '444444')
    r = client.post('/api/auth/verify-reset-code', json={'email': 'tt.reset@prueba.test', 'code': '444444'})
    rt = r.get_json()['reset_token']
    r = client.post('/api/auth/reset-password', json={'reset_token': rt, 'new_password': 'Restablecida789'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert client.get('/api/pedidos?limite=1', headers=_h(acc)).status_code == 401
    assert client.post('/api/auth/refresh', json={'refresh_token': ref}).status_code == 401
    assert _login(client, 'tt_reset', 'Restablecida789').get_json().get('success') is True


def test_alta_saas_de_tenant_exige_contrasena_fuerte(client):
    from create_superadmin import create_or_update_superadmin
    create_or_update_superadmin('tt_root3', PW)
    try:
        tok, _ = _tokens(client, 'tt_root3')
        r = client.post('/api/saas/tenants', headers=_h(tok),
                        json={'nombre': 'TT Tenant Debil', 'admin_user': 'tt_tadm', 'admin_pass': 'admin123'})
        assert r.status_code == 400
        assert not query("SELECT 1 FROM EMPRESAS WHERE EMP_NOMBRE='TT Tenant Debil'")
    finally:
        _rm_user('tt_root3')


def test_limpieza_de_contadores_viejos():
    import login_throttle
    execute("INSERT INTO LOGIN_ATTEMPTS (LA_KEY, LA_FAILS, LA_LAST_FAIL, LA_BLOCKED_UNTIL) VALUES ('tt:viejo', 9, 1, NULL)")
    login_throttle.cleanup()
    assert not query("SELECT 1 FROM LOGIN_ATTEMPTS WHERE LA_KEY='tt:viejo'")
