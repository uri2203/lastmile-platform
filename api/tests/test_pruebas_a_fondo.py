# -*- coding: utf-8 -*-
"""Lo que encontraron las pruebas a fondo en Chromium real (31-dic-2026): cada
caso es una falla que se vio en el navegador y quedo arreglada."""
import os
import re

from db import query
from tests.billing_fixtures import crear_tenant, token, headers, superadmin_headers, sus

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web')


def _web(nombre):
    with open(os.path.join(WEB, nombre), encoding='utf-8') as fh:
        return fh.read()


# ---------------------------------------------------------------- recuperar contrasena
def test_el_login_lleva_a_recuperar_la_contrasena():
    html = _web('index.html')
    assert 'href="#" data-i18n="login.olvidaste"' not in html
    assert re.search(r'href="recuperar\.html"[^>]*data-i18n="login\.olvidaste"', html)


def test_recuperar_usa_los_tres_pasos_del_servidor():
    html = _web('recuperar.html')
    for ruta in ('/api/auth/forgot-password', '/api/auth/verify-reset-code', '/api/auth/reset-password'):
        assert ruta in html
    assert 'js/i18n.js' in html and 'id="lang-select"' in html


def test_recuperar_de_punta_a_punta_cierra_las_sesiones(client, monkeypatch):
    t = crear_tenant('STARTER')
    enviados = []
    import notification_service
    monkeypatch.setattr(notification_service.email_service, 'send',
                        lambda to, subject, html_body, text_body=None: enviados.append(html_body) or {'success': True})
    vieja = token(t)
    assert client.get('/api/auth/perfil', headers=headers(vieja)).status_code == 200
    assert client.post('/api/auth/forgot-password', json={'email': t['email']}).get_json()['success']
    codigo = re.search(r'>(\d{6})<', enviados[-1]).group(1)
    r = client.post('/api/auth/verify-reset-code', json={'email': t['email'], 'code': codigo}).get_json()
    assert r['success'] and r['reset_token']
    assert client.post('/api/auth/reset-password', json={'reset_token': r['reset_token'],
                                                         'new_password': 'Nueva-Clave-9'}).get_json()['success']
    assert client.get('/api/auth/perfil', headers=headers(vieja)).status_code == 401
    ok = client.post('/api/auth/login', json={'user': t['usuario'], 'pass': 'Nueva-Clave-9'}).get_json()
    assert ok['success']


def test_el_refresh_es_uno_solo_aunque_fallen_muchas_llamadas():
    js = _web('js/auth.js')
    assert 'refrescarUnaVez' in js and 'sesionTerminada' in js


# ---------------------------------------------------------------- alta publica
def test_alta_no_promete_panel_sin_verificar_y_guarda_el_nombre_de_la_persona():
    html = _web('onboarding.html')
    assert "document.getElementById('usr-nombre')" in html
    assert 'reenviarVerificacion' in html and 'correo_enviado === false' in html
    # regimenes del SAT con su nombre correcto
    assert '612 - Personas Morales' not in html and '621 - Actividades Empresariales' not in html


def test_asistente_fiscal_no_llama_goStep_0():
    assert 'goStep(0)' not in _web('fiscal-onboarding.html')


# ---------------------------------------------------------------- superadmin
def test_tarjetas_de_planes_sin_el_ternario_que_se_tragaba_la_tarjeta():
    js = _web('panel-saas.js')
    assert "+\n        p.stripe_available||p.mp_available?" not in js
    assert 'guardarPreciosMoneda' in js and 'preciosMonedaTabla' in _web('panel-saas.html')


def test_editar_empresa_conserva_datos_y_cambia_el_plan_de_verdad(client):
    t = crear_tenant('STARTER')
    antes = query("SELECT EMP_NOMBRE, EMP_RFC, EMP_EMAIL FROM EMPRESAS WHERE EMP_ID=?", [t['emp_id']])[0]
    r = client.put('/api/saas/tenants/%d' % t['emp_id'], headers=superadmin_headers(), json={'plan': 'ENTERPRISE'})
    assert r.status_code == 200
    despues = query("SELECT EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_PLAN, EMP_MAX_CHOFERES FROM EMPRESAS WHERE EMP_ID=?",
                    [t['emp_id']])[0]
    assert (despues['EMP_NOMBRE'], despues['EMP_RFC'], despues['EMP_EMAIL']) == (
        antes['EMP_NOMBRE'], antes['EMP_RFC'], antes['EMP_EMAIL'])
    assert despues['EMP_PLAN'] == 'ENTERPRISE' and despues['EMP_MAX_CHOFERES'] is None
    from saas_billing import plan_de_empresa, get_plan_por_id
    assert plan_de_empresa(t['emp_id'])['codigo'] == 'ENTERPRISE'
    assert get_plan_por_id(sus(t['emp_id'])['PLAN_ID'])['codigo'] == 'ENTERPRISE'
    # Enterprise: ya puede crear sucursales
    assert client.post('/api/sucursales', headers=headers(token(t)), json={'nombre': 'Norte'}).status_code in (200, 201)


def test_editar_empresa_rechaza_plan_desconocido(client):
    t = crear_tenant('STARTER')
    r = client.put('/api/saas/tenants/%d' % t['emp_id'], headers=superadmin_headers(), json={'plan': 'NOEXISTE'})
    assert r.status_code == 400


# ---------------------------------------------------------------- plan
def test_aviso_de_limite_ofrece_subir_de_plan():
    js = _web('panel-admin.js')
    assert 'function avisoLimitePlan' in js
    assert js.count('avisoLimitePlan(') >= 4   # definicion + choferes, usuarios, pedidos
    # la sucursal va en el cuerpo del alta del chofer
    i_suc = js.index("if(sucSel&&!isEdit)data.sucId")
    i_post = js.index("apiPost('/api/choferes',data)")
    assert i_suc < i_post


# ---------------------------------------------------------------- datos de muestra y reportes
def test_datos_de_muestra_en_el_idioma_y_moneda_de_la_empresa():
    from db import execute
    import datos_muestra
    t = crear_tenant('STARTER')
    execute("UPDATE EMPRESAS SET EMP_PAIS='JP', EMP_IDIOMA='ja', EMP_MONEDA='JPY' WHERE EMP_ID=?", [t['emp_id']])
    datos_muestra.sembrar(t['emp_id'])
    peds = query("SELECT PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_COSTO_TOTAL FROM PEDIDOS WHERE EMP_ID=? "
                 "AND PED_MUESTRA='S'", [t['emp_id']])
    assert len(peds) == 5
    assert all('Direccion' not in p['PED_DESTINO_DIR'] and 'サンプル' in p['PED_CLIENTE_NOMBRE'] for p in peds)
    assert all(float(p['PED_COSTO_TOTAL']) >= 1000 and float(p['PED_COSTO_TOTAL']) == int(float(p['PED_COSTO_TOTAL']))
               for p in peds)
    clis = query("SELECT CLI_RAZON_SOCIAL FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_MUESTRA='S'", [t['emp_id']])
    assert {c['CLI_RAZON_SOCIAL'] for c in clis} == set(datos_muestra.DEMO['ja'][2])
    datos_muestra.borrar(t['emp_id'])
    assert datos_muestra.contar(t['emp_id'])['total'] == 0


def test_pdf_con_logo_roto_sale_sin_logo_en_vez_de_500():
    import base64
    from export_service import ExportService
    roto = 'data:image/png;base64,' + base64.b64encode(
        base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2') + b'\x00' * 40).decode()
    marca = {'nombre': 'X', 'logo_url': roto, 'color_primary': '#e11d48'}
    r = ExportService().to_pdf([{'a': 1}], {'a': 'A'}, title='Prueba', marca=marca)
    assert r['success'] and r['content'][:4] == b'%PDF'


# ---------------------------------------------------------------- roles, tiempo real, referidos
def test_cada_panel_exige_su_rol():
    esperado = {'panel-admin.html': "requireRol(['admin','superadmin'])", 'panel-saas.html': "requireRol(['superadmin'])",
                'panel-chofer.html': "requireRol(['chofer'])", 'panel-cliente.html': "requireRol(['cliente'])",
                'panel-operacion.html': "requireRol(['operacion','admin','superadmin'])"}
    for pagina, guardia in esperado.items():
        assert guardia in _web(pagina), pagina
    for js in ('js/auth.js', 'js/app.js'):
        assert 'requireRol: function' in _web(js) and 'refrescarUnaVez' in _web(js)


def test_mapa_de_operacion_se_suscribe_aunque_user_no_sea_json():
    html = _web('panel-operacion.html')
    i = html.index("ws.on('connect'")
    bloque = html[i:i + 900]
    assert 'try { user = JSON.parse' in bloque


def test_alta_desde_la_landing_conserva_el_codigo_de_referido():
    onb = _web('onboarding.html')
    assert 'id="emp-referral"' in onb and "get('ref')" in onb and 'referral_code:' in onb
    assert "onboarding.html?ref=" in _web('landing.html')


def test_el_panel_muestra_a_quien_tiene_la_sesion():
    html = _web('panel-admin.html')
    assert 'admin@lastmile.mx' not in html and 'id="ses-nombre"' in html
    assert 'function pintarUsuarioSesion' in _web('panel-admin.js')


def test_liquidacion_de_efectivo_tiene_pantalla():
    assert 'id="liq-card"' in _web('panel-admin.html')
    js = _web('panel-admin.js')
    for ruta in ('/api/cod/dashboard', '/api/settlements', '/api/settlements/generate'):
        assert ruta in js


def test_liquidacion_parcial_y_completa(client):
    from db import execute
    t = crear_tenant('STARTER')
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_ESTATUS) VALUES (?, 'Cobrador', 'ACTIVO')", [t['emp_id']])
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=? AND CHO_NOMBRE='Cobrador'", [t['emp_id']])[0]['CHO_ID']
    for monto in (100, 50.5):
        execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_COSTO_TOTAL, PED_ESTADO) VALUES (?, 'C', ?, 'ENTREGADO')",
                [t['emp_id'], monto])
        ped = query("SELECT MAX(PED_ID) AS ID FROM PEDIDOS WHERE EMP_ID=?", [t['emp_id']])[0]
        ped = ped.get('ID', ped.get('id'))
        execute("INSERT INTO DRIVER_CASH_HOLDINGS (EMP_ID, CHO_ID, PED_ID, CASH_MONTO, CASH_ESTADO, CASH_FECHA_COBRO) "
                "VALUES (?, ?, ?, ?, 'HOLDING', CURRENT_TIMESTAMP)", [t['emp_id'], cho, ped, monto])
    h = headers(token(t))
    g = client.post('/api/settlements/generate', headers=h, json={'cho_id': cho}).get_json()
    assert g['success'] and g['pedidos'] == 2 and abs(g['a_depositar'] - 150.5) < 0.001
    p1 = client.post('/api/settlements/%d/deposit' % g['settlement_id'], headers=h, json={'monto': 60}).get_json()
    assert p1['estatus'] == 'PARCIAL' and abs(p1['diferencia'] - 90.5) < 0.001
    p2 = client.post('/api/settlements/%d/deposit' % g['settlement_id'], headers=h, json={'monto': 90.5}).get_json()
    assert p2['estatus'] == 'COMPLETADO'
    assert not query("SELECT 1 FROM DRIVER_CASH_HOLDINGS WHERE EMP_ID=? AND CASH_ESTADO='HOLDING'", [t['emp_id']])
