# -*- coding: utf-8 -*-
"""Datos de prueba y "Entrar como" del superadmin (panel SaaS).

- Crear datos de prueba: 12 empresas (una por idioma/pais) listas para operar,
  idempotente, con contrasenas guardadas solo como hash.
- Entrar como: sesion de soporte de 1 hora, solo en empresas de prueba (salvo
  SOPORTE_ENTRAR_COMO_TODAS=1), con bitacora y sin poder cambiar contrasena,
  correo ni cerrar la cuenta.
- Las empresas de prueba no cobran, no cuentan en metricas y sus avisos no salen.
- Borrar datos de prueba las elimina por completo.
"""
import json

import pytest

from db import query, execute
from tests.billing_fixtures import crear_tenant, superadmin_headers

IDIOMAS = {'MX': 'es', 'US': 'en', 'BR': 'pt', 'FR': 'fr', 'DE': 'de', 'TW': 'zh', 'JP': 'ja', 'KR': 'ko',
           'AE': 'ar', 'IN': 'hi', 'IT': 'it', 'NL': 'nl'}
MONEDAS = {'MX': 'MXN', 'US': 'USD', 'BR': 'BRL', 'FR': 'EUR', 'DE': 'EUR', 'TW': 'TWD', 'JP': 'JPY', 'KR': 'KRW',
           'AE': 'AED', 'IN': 'INR', 'IT': 'EUR', 'NL': 'EUR'}


def _h(tok, lang=None):
    h = {'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json'}
    if lang:
        h['X-Lang'] = lang
    return h


def _sa():
    # Dentro del contexto de la app: el token se firma con su SECRET_KEY aunque
    # el entorno no traiga FLASK_SECRET_KEY (asi corre el paso de pytest del CI).
    from server import app
    with app.app_context():
        return superadmin_headers()


@pytest.fixture(scope='module')
def creados(client):
    """Crea los datos de prueba una vez para el modulo y los borra al final."""
    r = client.post('/api/saas/datos-prueba', headers=_sa())
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    yield body
    client.delete('/api/saas/datos-prueba', headers=_sa())


def _por_pais(body):
    return {e['pais']: e for e in body['data']}


def _usuario(emp, rol):
    return next(u for u in emp['usuarios'] if u['rol'] == rol)


def _entrar(client, usu_id=None, emp_id=None, lang=None):
    datos = {'usu_id': usu_id} if usu_id else {'emp_id': emp_id}
    h = dict(_sa())
    if lang:
        h['X-Lang'] = lang
    return client.post('/api/saas/entrar-como', headers=h, json=datos)


# ---------------------------------------------------------------- crear
def test_crea_una_empresa_lista_por_idioma(creados):
    assert creados['success'] is True
    emps = _por_pais(creados)
    assert set(emps) == set(IDIOMAS)
    for pais, emp in emps.items():
        fila = query("SELECT * FROM EMPRESAS WHERE EMP_ID=?", [emp['emp_id']])[0]
        assert fila['EMP_ES_PRUEBA'] == 'S'
        assert fila['EMP_IDIOMA'] == IDIOMAS[pais] == emp['idioma']
        assert fila['EMP_PAIS'] == pais
        assert fila['EMP_MONEDA'] == MONEDAS[pais] == emp['moneda']
        assert fila['EMP_ZONA_HORARIA'] and fila['EMP_ZONA_HORARIA'] == emp['zona_horaria']
        assert fila['EMP_EMAIL_VERIFIED'] == 'S' and fila['EMP_ESTATUS'] == 'ACTIVA'
        sus = query("SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? ORDER BY SUS_ID DESC", [emp['emp_id']])
        assert len(sus) == 1 and sus[0]['SUS_ESTADO'] == 'TRIAL'
        from billing_service import evaluar_licencia
        assert evaluar_licencia(emp['emp_id'])['ok'] is True
        # Zona y tarifa listas para cotizar.
        zonas = query("SELECT ZON_ID FROM ZONAS WHERE ZON_EMP_ID=?", [emp['emp_id']])
        assert len(zonas) == 1
        assert query("SELECT ZTA_ID FROM ZONA_TARIFAS WHERE ZTA_ZON_ID=? AND ZTA_EMP_ID=?",
                     [zonas[0]['ZON_ID'], emp['emp_id']])
        # Admin, operador, chofer (con vehiculo) y cliente, en el idioma de la empresa.
        assert sorted(u['rol'] for u in emp['usuarios']) == ['admin', 'chofer', 'cliente', 'operacion']
        for u in emp['usuarios']:
            assert u['email'].endswith('@prueba.invalid')
            fu = query("SELECT USU_ROL, USU_IDIOMA, USU_ACTIVO FROM USUARIOS WHERE USU_ID=?", [u['usu_id']])[0]
            assert fu['USU_ROL'] == u['rol'] and fu['USU_IDIOMA'] == IDIOMAS[pais] and fu['USU_ACTIVO'] == 'S'
        cho = _usuario(emp, 'chofer')
        fila_cho = query("SELECT CHO_VEH_ID, CHO_USU_ID FROM CHOFERES WHERE CHO_ID=?", [cho['cho_id']])[0]
        assert fila_cho['CHO_USU_ID'] == cho['usu_id'] and fila_cho['CHO_VEH_ID'] == cho['veh_id']
        assert query("SELECT VEH_ID FROM VEHICULOS WHERE VEH_ID=? AND EMP_ID=?", [cho['veh_id'], emp['emp_id']])
        cli = _usuario(emp, 'cliente')
        assert query("SELECT CLI_ID FROM CLIENTES_LM WHERE CLI_ID=? AND CLI_EMAIL=?", [cli['cli_id'], cli['email']])
        # Mexico: emisor fiscal de prueba listo para el CFDI simulado (CP fiscal incluido).
        from cfdi_service import emisor_config
        em = emisor_config(emp['emp_id'])
        if pais == 'MX':
            assert em['rfc'] == 'EKU9003173C9' and em['regimen'] == '601' and em['cp'] == '06600'
        else:
            assert not em['rfc']


def test_contrasenas_fuertes_solo_como_hash_y_sirven_para_entrar(client, creados):
    from security import validate_password_strength, verify_password
    vistos = set()
    for emp in creados['data']:
        for u in emp['usuarios']:
            pw = u['contrasena']
            assert len(pw) >= 16 and validate_password_strength(pw)[0]
            assert pw not in vistos
            vistos.add(pw)
            guardado = query("SELECT USU_PASS FROM USUARIOS WHERE USU_ID=?", [u['usu_id']])[0]['USU_PASS']
            assert guardado != pw and guardado.startswith('$2') and verify_password(pw, guardado)
    # Ninguna contrasena en claro en ninguna columna de USUARIOS ni en la bitacora.
    filas = json.dumps(query("SELECT * FROM USUARIOS"), default=str)
    filas += json.dumps(query("SELECT * FROM AUDIT_LOG"), default=str)
    assert not any(pw in filas for pw in vistos)
    # Cada admin entra con su contrasena, en el idioma de su empresa.
    for emp in creados['data']:
        adm = _usuario(emp, 'admin')
        r = client.post('/api/auth/login', json={'user': adm['usuario'], 'pass': adm['contrasena']})
        assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
        assert r.get_json()['idioma'] == emp['idioma']
        assert r.get_json()['data']['moneda'] == emp['moneda']


def test_la_respuesta_con_contrasenas_no_se_guarda_en_cache(client, creados):
    r = client.post('/api/saas/datos-prueba', headers=_sa())
    assert r.headers.get('Cache-Control') == 'no-store'
    creados['data'] = r.get_json()['data']  # las contrasenas vigentes son las nuevas


def test_crear_es_idempotente_y_renueva_contrasenas(client, creados):
    antes = {e['pais']: e for e in creados['data']}
    conteo = lambda sql: query(sql)[0]['N']  # noqa: E731
    sql_emp = "SELECT COUNT(*) AS N FROM EMPRESAS WHERE EMP_ES_PRUEBA='S'"
    sql_usu = "SELECT COUNT(*) AS N FROM USUARIOS WHERE USU_EMP_ID IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')"
    sql_cho = "SELECT COUNT(*) AS N FROM CHOFERES WHERE EMP_ID IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')"
    sql_zon = "SELECT COUNT(*) AS N FROM ZONA_TARIFAS WHERE ZTA_EMP_ID IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')"
    n = [conteo(s) for s in (sql_emp, sql_usu, sql_cho, sql_zon)]
    assert n == [12, 48, 12, 12]
    r = client.post('/api/saas/datos-prueba', headers=_sa())
    assert r.status_code == 200
    despues = {e['pais']: e for e in r.get_json()['data']}
    assert r.get_json()['nuevas'] == 0
    assert [conteo(s) for s in (sql_emp, sql_usu, sql_cho, sql_zon)] == n
    for pais in IDIOMAS:
        assert despues[pais]['emp_id'] == antes[pais]['emp_id']
        assert not despues[pais]['nueva']
    # La contrasena anterior ya no sirve; la nueva si.
    adm_viejo, adm_nuevo = _usuario(antes['FR'], 'admin'), _usuario(despues['FR'], 'admin')
    assert adm_viejo['usu_id'] == adm_nuevo['usu_id'] and adm_viejo['contrasena'] != adm_nuevo['contrasena']
    r = client.post('/api/auth/login', json={'user': adm_viejo['usuario'], 'pass': adm_viejo['contrasena']})
    assert not r.get_json().get('success')
    r = client.post('/api/auth/login', json={'user': adm_nuevo['usuario'], 'pass': adm_nuevo['contrasena']})
    assert r.get_json().get('success')
    creados['data'] = list(despues.values())


def test_solo_el_superadmin_crea_borra_o_entra_como(client, creados, auth_headers):
    assert client.post('/api/saas/datos-prueba', headers=auth_headers).status_code == 403
    assert client.delete('/api/saas/datos-prueba', headers=auth_headers).status_code == 403
    assert client.get('/api/saas/datos-prueba', headers=auth_headers).status_code == 403
    cli = _usuario(_por_pais(creados)['MX'], 'cliente')
    r = client.post('/api/saas/entrar-como', headers=auth_headers, json={'usu_id': cli['usu_id']})
    assert r.status_code == 403
    r = client.get('/api/saas/datos-prueba', headers=_sa())
    assert r.status_code == 200 and len(r.get_json()['data']) == 12
    assert 'contrasena' not in json.dumps(r.get_json())


# ---------------------------------------------------------------- entrar como
@pytest.mark.parametrize('rol,panel', [('admin', '/panel-admin.html'), ('operacion', '/panel-operacion.html'),
                                       ('chofer', '/panel-chofer.html'), ('cliente', '/panel-cliente.html')])
def test_entrar_como_cada_rol_en_empresa_de_prueba(client, creados, rol, panel):
    from auth import decode_token
    emp = _por_pais(creados)['JP']
    u = _usuario(emp, rol)
    r = _entrar(client, usu_id=u['usu_id'])
    assert r.status_code == 200, r.get_data(as_text=True)
    j = r.get_json()
    assert j['panel'] == panel and j['data']['rol'] == rol and j['data']['emp_id'] == emp['emp_id']
    assert j['idioma'] == 'ja' and j['data']['moneda'] == 'JPY'
    assert 'refresh_token' not in j and j['expires_in'] == 3600
    p = decode_token(j['token'])
    assert p['exp'] - p['iat'] == 3600 and p['imp'] and p['imp_usuario'] == 'root-w4-1'
    tok = j['token']
    assert client.get('/api/auth/perfil', headers=_h(tok)).get_json()['data']['USU_USUARIO'] == u['usuario']
    if rol == 'chofer':
        r = client.get('/api/choferes/me', headers=_h(tok))
        assert r.status_code == 200, r.get_data(as_text=True)
    if rol == 'cliente':
        assert client.get('/api/pedidos', headers=_h(tok)).status_code == 200
    if rol in ('admin', 'operacion'):
        assert client.get('/api/pedidos', headers=_h(tok)).status_code == 200
    # Bitacora: en la del superadmin y en la de la empresa.
    rastro = query("SELECT AUD_USUARIO, AUD_DETALLE, EMP_ID FROM AUDIT_LOG WHERE AUD_ACCION='soporte_entrar_como' "
                   "AND AUD_REGISTRO_ID=? ORDER BY AUD_ID DESC", [u['usu_id']])
    emps = {x['EMP_ID'] for x in rastro}
    assert emp['emp_id'] in emps and 1 in emps
    assert any('root-w4-1' in x['AUD_DETALLE'] and u['usuario'] in x['AUD_DETALLE'] for x in rastro)


def test_entrar_como_desde_la_lista_de_empresas_abre_al_admin(client, creados):
    emp = _por_pais(creados)['BR']
    r = _entrar(client, emp_id=emp['emp_id'])
    assert r.status_code == 200
    assert r.get_json()['data']['usuario'] == _usuario(emp, 'admin')['usuario']


def test_entrar_como_en_empresa_real_no_salvo_con_la_variable(client, creados, monkeypatch):
    real = crear_tenant('PRO')
    monkeypatch.delenv('SOPORTE_ENTRAR_COMO_TODAS', raising=False)
    r = _entrar(client, usu_id=real['usu_id'], lang='ar')
    assert r.status_code == 403 and r.get_json()['code'] == 'SOPORTE_SOLO_PRUEBA'
    import idiomas
    assert r.get_json()['error'] == idiomas.t('api."Entrar como" solo está permitido en empresas de prueba', 'ar')
    assert r.get_json()['error'] != '"Entrar como" solo está permitido en empresas de prueba'
    assert query("SELECT 1 AS X FROM AUDIT_LOG WHERE AUD_ACCION='soporte_entrar_como_denegado' AND AUD_REGISTRO_ID=?",
                 [real['usu_id']])
    monkeypatch.setenv('SOPORTE_ENTRAR_COMO_TODAS', '1')
    r = _entrar(client, usu_id=real['usu_id'])
    assert r.status_code == 200, r.get_data(as_text=True)
    tok = r.get_json()['token']
    assert client.get('/api/auth/perfil', headers=_h(tok)).status_code == 200
    # Sin la variable, la sesion abierta deja de servir al momento.
    monkeypatch.delenv('SOPORTE_ENTRAR_COMO_TODAS')
    assert client.get('/api/auth/perfil', headers=_h(tok)).status_code == 401


def test_no_se_entra_como_otro_superadmin(client, creados):
    sa = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='root-w4-1'")[0]['USU_ID']
    assert _entrar(client, usu_id=sa).status_code == 403
    assert _entrar(client).status_code == 400
    assert _entrar(client, usu_id=99999999).status_code == 404


def test_restricciones_durante_la_sesion_de_soporte(client, creados):
    emp = _por_pais(creados)['DE']
    adm = _usuario(emp, 'admin')
    tok = _entrar(client, usu_id=adm['usu_id'], lang='de').get_json()['token']
    h = _h(tok, 'de')
    r = client.post('/api/auth/change-password', headers=h,
                    json={'current_password': adm['contrasena'], 'new_password': 'NuevaClave-123x'})
    assert r.status_code == 403 and r.get_json()['code'] == 'SOPORTE_RESTRINGIDO'
    import idiomas
    from server import SOPORTE_RESTRINGIDO_MSG
    assert r.get_json()['error'] == idiomas.t('api.' + SOPORTE_RESTRINGIDO_MSG, 'de') != SOPORTE_RESTRINGIDO_MSG
    r = client.put('/api/auth/perfil', headers=h, json={'nombre': 'Otro', 'email': 'otro@ejemplo.de'})
    assert r.status_code == 403
    r = client.put('/api/auth/perfil', headers=h, json={'nombre': 'Test-Admin (Support)', 'email': adm['email']})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert client.post('/api/empresa/baja', headers=h, json={'password': adm['contrasena']}).status_code == 403
    r = client.put('/api/usuarios/%s' % adm['usu_id'], headers=h, json={'password': 'OtraClave-123x'})
    assert r.status_code == 403
    r = client.put('/api/usuarios/%s' % adm['usu_id'], headers=h, json={'email': 'x@ejemplo.de'})
    assert r.status_code == 403
    assert client.delete('/api/usuarios/%s' % adm['usu_id'], headers=h).status_code == 403
    cho = _usuario(emp, 'chofer')
    tok_cho = _entrar(client, usu_id=cho['usu_id']).get_json()['token']
    assert client.delete('/api/mobile/account', headers=_h(tok_cho),
                         json={'password': cho['contrasena']}).status_code == 403
    # Nada cambio: la contrasena y el correo siguen iguales y la cuenta activa.
    from security import verify_password
    fila = query("SELECT USU_PASS, USU_EMAIL, USU_ACTIVO FROM USUARIOS WHERE USU_ID=?", [adm['usu_id']])[0]
    assert verify_password(adm['contrasena'], fila['USU_PASS']) and fila['USU_EMAIL'] == adm['email']
    assert fila['USU_ACTIVO'] == 'S'
    assert query("SELECT 1 AS X FROM AUDIT_LOG WHERE AUD_ACCION='soporte_accion_bloqueada' AND EMP_ID=?",
                 [emp['emp_id']])
    # La bitacora de lo que se hizo en la sesion dice quien actuo de verdad.
    rastro = query("SELECT AUD_USUARIO FROM AUDIT_LOG WHERE AUD_ACCION='perfil_actualizado' AND EMP_ID=?",
                   [emp['emp_id']])
    assert rastro and '[soporte: root-w4-1]' in rastro[-1]['AUD_USUARIO']


def test_salir_cierra_la_sesion_de_soporte(client, creados):
    u = _usuario(_por_pais(creados)['IT'], 'operacion')
    tok = _entrar(client, usu_id=u['usu_id']).get_json()['token']
    assert client.post('/api/auth/logout', headers=_h(tok)).status_code == 200
    assert client.get('/api/auth/perfil', headers=_h(tok)).status_code == 401
    assert query("SELECT 1 AS X FROM AUDIT_LOG WHERE AUD_ACCION='soporte_salir' AND AUD_REGISTRO_ID=?", [u['usu_id']])


def test_sesion_de_soporte_muere_si_el_superadmin_deja_de_serlo(client, creados):
    from auth import bump_token_version
    u = _usuario(_por_pais(creados)['NL'], 'cliente')
    tok = _entrar(client, usu_id=u['usu_id']).get_json()['token']
    assert client.get('/api/auth/perfil', headers=_h(tok)).status_code == 200
    sa = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='root-w4-1'")[0]['USU_ID']
    bump_token_version(sa)  # p. ej. el superadmin cambio su contrasena
    assert client.get('/api/auth/perfil', headers=_h(tok)).status_code == 401


def test_el_token_de_soporte_no_se_renueva(client, creados):
    u = _usuario(_por_pais(creados)['KR'], 'admin')
    tok = _entrar(client, usu_id=u['usu_id']).get_json()['token']
    r = client.post('/api/auth/refresh', json={'refresh_token': tok})
    assert not r.get_json().get('success')


# ---------------------------------------------------------------- no cobran, no cuentan
def test_no_cuentan_en_metricas_ni_ingresos(client, creados):
    emps = [e['emp_id'] for e in creados['data']]
    stats = client.get('/api/saas/global-stats', headers=_sa()).get_json()['data']
    resumen = client.get('/api/saas/cobros/resumen', headers=_sa()).get_json()['data']
    chart = client.get('/api/saas/tenants-chart', headers=_sa()).get_json()['data']
    dash = client.get('/api/saas/dashboard-billing', headers=_sa()).get_json()['data']
    # Un cobro (que no deberia existir) de una empresa de prueba no suma.
    sus = query("SELECT SUS_ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=?", [emps[0]])[0]['SUS_ID']
    execute("INSERT INTO SAAS_COBROS (SUS_ID, EMP_ID, COB_MONTO, COB_CONCEPTO, COB_ESTATUS, COB_FECHA_COBRO) "
            "VALUES (?, ?, 777777, 'prueba', 'PAGADO', CURRENT_TIMESTAMP)", [sus, emps[0]])
    s2 = client.get('/api/saas/global-stats', headers=_sa()).get_json()['data']
    r2 = client.get('/api/saas/cobros/resumen', headers=_sa()).get_json()['data']
    assert client.get('/api/saas/tenants-chart', headers=_sa()).get_json()['data'] == chart
    d2 = client.get('/api/saas/dashboard-billing', headers=_sa()).get_json()['data']
    assert s2 == stats and r2 == resumen and d2['empresas_activas'] == dash['empresas_activas']
    total_emp = query("SELECT COUNT(*) AS N FROM EMPRESAS")[0]['N']
    assert stats['empresas_total'] == total_emp - 12
    assert stats['usuarios_total'] == query("SELECT COUNT(*) AS N FROM USUARIOS")[0]['N'] - 48
    for c in client.get('/api/saas/cobros', headers=_sa()).get_json()['data']:
        assert c['EMP_ID'] not in emps
    for s in client.get('/api/saas/suscripciones', headers=_sa()).get_json()['data']:
        assert s['EMP_ID'] not in emps
    mon = client.get('/api/saas/licencias/monitor', headers=_sa()).get_json()['data']
    assert mon['licencias'] and all(t['EMP_ID'] not in emps for t in mon['licencias'])
    # La lista de empresas si las muestra, marcadas, para poder entrar como.
    lista = client.get('/api/saas/tenants', headers=_sa()).get_json()['data']
    marcadas = [t for t in lista if t['EMP_ID'] in emps]
    assert len(marcadas) == 12 and all(t['EMP_ES_PRUEBA'] == 'S' for t in marcadas)
    execute("DELETE FROM SAAS_COBROS WHERE EMP_ID=? AND COB_MONTO=777777", [emps[0]])


def test_no_timbra_ante_el_sat(creados, monkeypatch):
    """Sus facturas salen en modo PRUEBA aunque la plataforma tenga llave de FacturAPI."""
    import cfdi_service
    monkeypatch.setenv('FACTURAPI_API_KEY', 'sk_live_NO_DEBE_USARSE')
    assert cfdi_service.get_client(_por_pais(creados)['MX']['emp_id']) is None
    real = crear_tenant('PRO')
    assert cfdi_service.get_client(real['emp_id']) is not None


def test_no_cobran(client, creados):
    emp = _por_pais(creados)['US']
    tok = _entrar(client, usu_id=_usuario(emp, 'admin')['usu_id']).get_json()['token']
    for ruta in ('/api/billing/portal', '/api/billing/suscripcion', '/api/billing/pago'):
        r = client.post(ruta, headers=_h(tok), json={'plan': 'PRO', 'provider': 'stripe'})
        assert r.status_code == 403 and r.get_json()['code'] == 'EMPRESA_DE_PRUEBA', ruta
    # Tampoco se le cobra a sus destinatarios con la pasarela (OXXO / SPEI).
    for ruta in ('/api/pedidos/1/pago/oxxo', '/api/pagos/oxxo', '/api/pagos/spei'):
        r = client.post(ruta, headers=_h(tok), json={'pedId': 1})
        assert r.status_code == 403 and r.get_json()['code'] == 'EMPRESA_DE_PRUEBA', ruta
    from billing_service import process_subscription_charge, get_due_subscriptions, suspender_licencias_vencidas
    sus = query("SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=?", [emp['emp_id']])[0]
    assert process_subscription_charge(dict(sus))['status'] == 'empresa_de_prueba'
    # Aunque su plan venciera, ni se cobra ni se suspende ni recibe avisos.
    execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='ACTIVA', SUS_FECHA_PROXIMO_COBRO='2020-01-01', "
            "SUS_FECHA_FIN='2020-01-01' WHERE SUS_ID=?", [sus['SUS_ID']])
    try:
        assert all(s['EMP_ID'] != emp['emp_id'] for s in get_due_subscriptions())
        suspender_licencias_vencidas(enviar_correos=False)
        assert query("SELECT EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID=?", [emp['emp_id']])[0]['EMP_ESTATUS'] == 'ACTIVA'
        assert query("SELECT COUNT(*) AS N FROM SAAS_COBROS WHERE EMP_ID=?", [emp['emp_id']])[0]['N'] == 0
    finally:
        execute("UPDATE SAAS_SUSCRIPCIONES SET SUS_ESTADO='TRIAL', SUS_FECHA_PROXIMO_COBRO='2099-01-01', "
                "SUS_FECHA_FIN='2099-01-01' WHERE SUS_ID=?", [sus['SUS_ID']])
        from billing_service import invalidar_cache_licencia
        invalidar_cache_licencia(emp['emp_id'])


# ---------------------------------------------------------------- avisos simulados
class _Transporte:
    """Lo que de verdad saldria a Resend, Twilio, Expo o Web Push."""

    def __init__(self):
        self.http, self.twilio = [], []


@pytest.fixture
def transporte(monkeypatch):
    import requests
    import notification_service as ns
    t = _Transporte()

    class _R:
        status_code = 200
        text = '{}'

        def json(self):
            return {'id': 'x'}

    monkeypatch.setattr(requests, 'post', lambda url, *a, **k: t.http.append(url) or _R())
    email = ns.notification_service.email
    monkeypatch.setattr(email, 'enabled', True)
    monkeypatch.setattr(email, 'api_key', 're_test')
    sms = ns.notification_service.sms
    monkeypatch.setattr(sms, 'enabled', True)
    import twilio.rest

    class _Cliente:
        def __init__(self, *a, **k):
            t.twilio.append(a)
            raise AssertionError('Twilio no debe usarse en una empresa de prueba')
    monkeypatch.setattr(twilio.rest, 'Client', _Cliente)
    if ns.notification_service.whatsapp is not None:
        monkeypatch.setattr(ns.notification_service.whatsapp, 'enabled', True)
    monkeypatch.setattr('server._geocode_address', lambda *a, **k: (None, None))
    return t


def test_ninguna_notificacion_sale_de_una_empresa_de_prueba(client, creados, transporte):
    emp = _por_pais(creados)['MX']
    adm, cho, cli = _usuario(emp, 'admin'), _usuario(emp, 'chofer'), _usuario(emp, 'cliente')
    tok = _entrar(client, usu_id=adm['usu_id']).get_json()['token']
    tok_cho = _entrar(client, usu_id=cho['usu_id']).get_json()['token']
    assert client.post('/api/push/register', headers=_h(tok_cho),
                       json={'push_token': 'ExponentPushToken[prueba-mx]', 'platform': 'android'}).status_code == 200
    # Un destinatario con datos REALES capturados a mano: aun asi no le llega nada.
    r = client.post('/api/pedidos', headers=_h(tok), json={
        'pedNumero': 'PRB-MX-1', 'cliId': cli['cli_id'], 'clienteNombre': 'Destinatario Real',
        'clienteTelefono': '5512345678', 'clienteEmail': 'alguien.real@gmail.com', 'destinoDir': 'Av. Juárez 100',
        'destinoCiudad': 'Ciudad de México', 'destinoCp': '06000', 'origenDir': 'Bodega 1', 'distanciaKm': 5,
        'pesoKg': 2, 'costoTotal': 150, 'formaPago': 'EFECTIVO'})
    assert r.status_code == 200, r.get_data(as_text=True)
    ped_id = r.get_json()['ped_id']
    r = client.post('/api/pedidos/%s/asignar' % ped_id, headers=_h(tok), json={'cho_id': cho['cho_id']})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert not [u for u in transporte.http if 'resend' in u or 'exp.host' in u or 'twilio' in u], transporte.http
    assert transporte.twilio == []
    estados = [n['NOT_ESTADO'] for n in query("SELECT NOT_ESTADO FROM NOTIFICACIONES WHERE PED_ID=?", [ped_id])]
    assert estados and set(estados) == {'SIMULADO'}
    simulados = query("SELECT AUD_TABLA, AUD_DETALLE FROM AUDIT_LOG WHERE EMP_ID=? AND AUD_ACCION='aviso_simulado'",
                      [emp['emp_id']])
    canales = {s['AUD_TABLA'] for s in simulados}
    assert {'EMAIL', 'SMS'} <= canales and 'PUSH' in canales
    # El destino queda oculto en la bitacora.
    assert not any('alguien.real@gmail.com' in s['AUD_DETALLE'] or '5512345678' in s['AUD_DETALLE'] for s in simulados)


def test_una_empresa_real_si_envia(client, creados, transporte):
    """La simulacion es solo para las de prueba: un aviso de una empresa real sale."""
    from notification_service import notification_service
    real = crear_tenant('PRO')
    from datos_prueba import empresa_en_curso
    with empresa_en_curso(real['emp_id']):
        res = notification_service.email.send('cliente.real@ejemplo.com', 'Hola', '<p>x</p>')
    assert res['status'] == 'ENVIADO' and any('resend' in u for u in transporte.http)
    with empresa_en_curso(real['emp_id']):
        res = notification_service.email.send('alguien@prueba.invalid', 'Hola', '<p>x</p>')
    assert res['status'] == 'SIMULADO'


# ---------------------------------------------------------------- borrar
def test_borrar_datos_de_prueba_las_elimina_por_completo(client, creados):
    emps = [e['emp_id'] for e in creados['data']]
    usus = [u['usu_id'] for e in creados['data'] for u in e['usuarios']]
    adm = _usuario(creados['data'][0], 'admin')
    tok = _entrar(client, usu_id=adm['usu_id']).get_json()['token']
    otra = crear_tenant('STARTER')
    r = client.delete('/api/saas/datos-prueba', headers=_sa())
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['data']['empresas'] == 12
    marcas = ','.join('?' * len(emps))
    assert query("SELECT COUNT(*) AS N FROM EMPRESAS WHERE EMP_ID IN (%s)" % marcas, emps)[0]['N'] == 0
    for tabla, col in (('USUARIOS', 'USU_EMP_ID'), ('CHOFERES', 'EMP_ID'), ('VEHICULOS', 'EMP_ID'),
                       ('CLIENTES_LM', 'EMP_ID'), ('ZONAS', 'ZON_EMP_ID'), ('ZONA_TARIFAS', 'ZTA_EMP_ID'),
                       ('PEDIDOS', 'EMP_ID'), ('SAAS_SUSCRIPCIONES', 'EMP_ID'), ('NOTIFICACIONES', 'EMP_ID'),
                       ('AUDIT_LOG', 'EMP_ID')):
        assert query("SELECT COUNT(*) AS N FROM %s WHERE %s IN (%s)" % (tabla, col, marcas), emps)[0]['N'] == 0, tabla
    assert query("SELECT COUNT(*) AS N FROM USUARIOS WHERE USU_ID IN (%s)" % ','.join('?' * len(usus)),
                 usus)[0]['N'] == 0
    r = client.get('/api/auth/perfil', headers=_h(tok))
    assert r.status_code in (401, 403) and not r.get_json().get('success')
    # Lo demas sigue intacto (la otra empresa y la bitacora del superadmin).
    assert query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ID=?", [otra['emp_id']])
    assert query("SELECT 1 AS X FROM AUDIT_LOG WHERE EMP_ID=1 AND AUD_ACCION='soporte_entrar_como'")
    r = client.delete('/api/saas/datos-prueba', headers=_sa())
    assert r.get_json()['data']['empresas'] == 0
    # Se pueden volver a crear despues de borrarlas.
    r = client.post('/api/saas/datos-prueba', headers=_sa())
    assert r.status_code == 200 and r.get_json()['nuevas'] == 12
    creados['data'] = r.get_json()['data']


def test_checkout_simulado_sin_tocar_la_pasarela(client, creados, monkeypatch):
    """Con llaves de produccion el checkout de una empresa de prueba se recorre
    completo pero es simulado: la pasarela ni se entera."""
    import saas_billing
    llamadas = []
    monkeypatch.setattr(saas_billing, 'crear_checkout_stripe', lambda *a, **k: llamadas.append(a) or {'url': 'x'})
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_live_NO_DEBE_USARSE')
    monkeypatch.setenv('MP_ACCESS_TOKEN', 'APP_USR-NO_DEBE_USARSE')
    emp = _por_pais(creados)['US']
    tok = _entrar(client, usu_id=_usuario(emp, 'admin')['usu_id']).get_json()['token']
    for cuerpo in ({'plan': 'PRO', 'provider': 'stripe', 'metodo': 'card'}, {'plan': 'STARTER', 'provider': 'mercadopago'}):
        r = client.post('/api/billing/checkout', headers=_h(tok), json=cuerpo)
        d = r.get_json()
        assert r.status_code == 200 and d['simulado'] and d['modo'] == 'simulado', d
        assert 'billing=simulado' in d['checkout_url'] and 'plan=' + cuerpo['plan'] in d['checkout_url']
    assert not llamadas


def test_checkout_de_prueba_con_llave_de_prueba(client, creados, monkeypatch):
    """Con la llave de PRUEBA de Stripe (sk_test_) si se crea la sesion de checkout:
    es el modo de prueba de la pasarela, sin dinero real."""
    import saas_billing
    import datos_prueba
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_test_ambiente')
    assert datos_prueba.checkout_real_permitido('stripe')
    monkeypatch.setattr(saas_billing, 'crear_checkout_stripe',
                        lambda *a, **k: {'url': 'https://checkout.stripe.com/c/pay/cs_test_1', 'id': 'cs_test_1',
                                         'modo': 'subscription'})
    import server
    monkeypatch.setattr(server.stripe_service, 'enabled', True, raising=False)
    emp = _por_pais(creados)['US']
    tok = _entrar(client, usu_id=_usuario(emp, 'admin')['usu_id']).get_json()['token']
    r = client.post('/api/billing/checkout', headers=_h(tok), json={'plan': 'PRO', 'provider': 'stripe', 'metodo': 'card'})
    d = r.get_json()
    assert r.status_code == 200 and d['session_id'] == 'cs_test_1' and not d.get('simulado'), d
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_live_x')
    assert not datos_prueba.checkout_real_permitido('stripe')
    assert not datos_prueba.checkout_real_permitido('otro')
