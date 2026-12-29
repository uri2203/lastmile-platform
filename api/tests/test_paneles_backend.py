"""
Pruebas del backend que alimenta los paneles web con datos reales del tenant.
Ejecutar: cd api && python -m pytest tests/test_paneles_backend.py -v
"""
import base64
import io
import time
import zipfile

import pytest

from db import query, execute


PNG_1PX = base64.b64encode(
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4'
    b'\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
).decode()


def _login(client, user, pwd):
    execute("UPDATE USUARIOS SET USU_FAILED_ATTEMPTS=0, USU_LOCKED_UNTIL=NULL WHERE USU_USUARIO=?", [user])
    r = client.post('/api/auth/login', json={'user': user, 'pass': pwd})
    tok = (r.get_json() or {}).get('token')
    assert tok, f'login {user} fallo: {r.get_json()}'
    return {'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json'}


@pytest.fixture(scope='module')
def H(client, _seed):
    return {
        'admin': _login(client, 'admin', 'admin123'),
        'oper': _login(client, 'operador', 'oper123'),
        'chofer': _login(client, 'chofer1', 'chof123'),
        'cliente': _login(client, 'cliente1', 'clie123'),
        'admin2': _login(client, 'admin2', 'admin123'),
    }


def _crear_pedido(client, h, numero, **extra):
    body = {'pedNumero': numero, 'clienteNombre': 'Prueba Panel', 'destinoDir': 'Calle 1', 'destinoCol': 'Centro',
            'destinoLat': 19.4, 'destinoLon': -99.1, 'bultos': 3, 'costoTotal': 250.5, 'pesoKg': 4.2}
    body.update(extra)
    r = client.post('/api/pedidos', headers=h, json=body)
    assert r.status_code == 200, r.get_json()
    row = query("SELECT PED_ID FROM PEDIDOS WHERE PED_NUMERO=? ORDER BY PED_ID DESC LIMIT 1", [numero])
    return row[0]['PED_ID']


@pytest.fixture(scope='module')
def chofer_ctx(client, H):
    """chofer1 vinculado a un perfil de chofer del tenant 1."""
    uid = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO='chofer1'")[0]['USU_ID']
    cid = query("SELECT MIN(CHO_ID) as C FROM CHOFERES WHERE EMP_ID=1")[0]['C']
    execute("UPDATE CHOFERES SET CHO_USU_ID=NULL WHERE CHO_USU_ID=?", [uid])
    r = client.put(f'/api/choferes/{cid}/link-usuario', headers=H['admin'], json={'usu_id': uid})
    assert r.status_code == 200, r.get_json()
    otro = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 AND CHO_ID<>? LIMIT 1", [cid])[0]['CHO_ID']
    return {'cho_id': cid, 'otro': otro, 'usu_id': uid}


# ---------------- DASHBOARD ----------------

def test_dashboard_trae_metricas_del_periodo(client, H):
    antes = client.get('/api/dashboard/1', headers=H['admin']).get_json()['data']
    for k in ('PEDIDOS_HOY', 'ENTREGAS_HOY', 'FALLIDOS_HOY', 'INGRESOS_HOY', 'TIEMPO_PROMEDIO_MIN',
              'PEDIDOS_PERIODO_ANTERIOR', 'CHOFERES_TOTAL', 'PEDIDOS_EN_RUTA'):
        assert k in antes, k
    _crear_pedido(client, H['admin'], f'DASH-{int(time.time() * 1000)}')
    despues = client.get('/api/dashboard/1', headers=H['admin']).get_json()['data']
    assert despues['PEDIDOS_HOY'] == antes['PEDIDOS_HOY'] + 1
    sem = client.get('/api/dashboard/1?periodo=semana', headers=H['oper']).get_json()['data']
    assert sem['PERIODO'] == 'semana' and sem['PEDIDOS_PERIODO'] >= despues['PEDIDOS_HOY']


def test_dashboard_charts_series_reales(client, H):
    d = client.get('/api/dashboard/1/charts', headers=H['admin']).get_json()['data']
    assert len(d['labels']) == 7 and len(d['pedidos']) == 7 and len(d['revenue']) == 7
    assert sum(d['pedidos']) >= 1  # el pedido creado hoy aparece en la serie
    assert len(d['cancelaciones_mes']) == 7
    assert isinstance(d['actividad'], list)
    assert d['pedidos_semana'][-1]['total'] == d['pedidos'][-1]


# ---------------- PEDIDOS ----------------

def test_buscar_pedido_por_numero_y_fechas_timeline(client, H):
    num = f'BUSCA-{int(time.time() * 1000)}'
    _crear_pedido(client, H['admin'], num)
    _crear_pedido(client, H['admin'], num + '-OTRO')
    r = client.get(f'/api/pedidos?numero={num}', headers=H['admin']).get_json()
    assert [p['PED_NUMERO'] for p in r['data']] == [num]
    for k in ('PED_FECHA_ASIGNACION', 'PED_FECHA_SALIDA', 'PED_FECHA_ENTREGA'):
        assert k in r['data'][0]


def test_estado_con_html_se_rechaza(client, H):
    pid = _crear_pedido(client, H['admin'], f'EST-{int(time.time() * 1000)}')
    r = client.put(f'/api/pedidos/{pid}/estado', headers=H['oper'], json={'estado': '<img src=x onerror=alert(1)>'})
    assert r.status_code == 400
    r = client.put(f'/api/pedidos/{pid}/estado', headers=H['oper'], json={'estado': 'EN_RUTA'})
    assert r.status_code == 200
    p = query("SELECT PED_FECHA_RECOLECTA FROM PEDIDOS WHERE PED_ID=?", [pid])[0]
    assert p['PED_FECHA_RECOLECTA']


# ---------------- CHOFER ----------------

def test_entregas_chofer_campos_y_filtro_estado(client, H, chofer_ctx):
    cid = chofer_ctx['cho_id']
    pid = _crear_pedido(client, H['admin'], f'ENT-{int(time.time() * 1000)}')
    assert client.post(f'/api/pedidos/{pid}/asignar', headers=H['oper'], json={'cho_id': cid}).status_code == 200
    d = client.get(f'/api/entregas/chofer/{cid}', headers=H['chofer']).get_json()['data']
    fila = [e for e in d if e['PED_ID'] == pid][0]
    for k in ('PED_DESTINO_COL', 'PED_BULTOS', 'PED_COSTO_TOTAL', 'ENT_HORA_ENTREGA'):
        assert k in fila, k
    assert fila['PED_BULTOS'] == 3 and float(fila['PED_COSTO_TOTAL']) == 250.5
    hist = client.get(f'/api/entregas/chofer/{cid}?estado=ENTREGADO', headers=H['chofer']).get_json()['data']
    assert all(e['ENT_ESTADO'] == 'ENTREGADO' for e in hist)
    assert pid not in [e['PED_ID'] for e in hist]


def test_entrega_guarda_foto_y_firma_reales_e_idempotente(client, H, chofer_ctx):
    cid = chofer_ctx['cho_id']
    pid = _crear_pedido(client, H['admin'], f'EVI-{int(time.time() * 1000)}')
    client.post(f'/api/pedidos/{pid}/asignar', headers=H['oper'], json={'cho_id': cid})
    ent_id = query("SELECT ENT_ID FROM ENTREGAS WHERE PED_ID=?", [pid])[0]['ENT_ID']
    body = {'estado': 'ENTREGADO', 'evidencia': 'EVID_123', 'evidenciaBase64': 'data:image/jpeg;base64,' + PNG_1PX,
            'firmaBase64': 'data:image/png;base64,' + PNG_1PX}
    # Contra entrega: sin el monto cobrado el chofer no puede cerrarla.
    r = client.put(f'/api/entregas/{ent_id}', headers=H['chofer'], json=body)
    assert r.status_code == 400 and r.get_json()['code'] == 'COBRO_REQUERIDO'
    assert r.get_json()['monto_esperado'] == 250.5
    body['cod_amount'] = 250.5
    r = client.put(f'/api/entregas/{ent_id}', headers=H['chofer'], json=body)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['cobro']['monto'] == 250.5 and not r.get_json()['cobro']['incidencia']
    e = query("SELECT ENT_EVIDENCIA, ENT_FIRMA, ENT_FECHA_LLEGADA FROM ENTREGAS WHERE ENT_ID=?", [ent_id])[0]
    assert e['ENT_EVIDENCIA'].startswith('data:image/jpeg;base64,')
    assert e['ENT_FIRMA'].startswith('data:image/png;base64,')
    assert query("SELECT PED_FECHA_ENTREGA_REAL FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['PED_FECHA_ENTREGA_REAL']
    # Reenvio de la cola offline: no duplica ni pisa la fecha.
    r2 = client.put(f'/api/entregas/{ent_id}', headers=H['chofer'], json=body)
    assert r2.status_code == 200 and r2.get_json().get('duplicada') is True
    hist = client.get(f'/api/entregas/chofer/{cid}?estado=ENTREGADO', headers=H['chofer']).get_json()['data']
    fila = [x for x in hist if x['ENT_ID'] == ent_id][0]
    assert fila['ENT_HORA_ENTREGA']


def test_tracking_chofer_usa_su_propio_cho_id(client, H, chofer_ctx):
    execute("UPDATE CHOFERES SET CHO_LAT_ACTUAL=NULL WHERE CHO_ID=?", [chofer_ctx['otro']])
    # Con el choId de OTRO chofer: desde #46 se rechaza con 403 (antes de #49 se
    # ignoraba en silencio); en ningun caso se mueve el pin del otro.
    r = client.post('/api/tracking', headers=H['chofer'],
                    json={'choId': chofer_ctx['otro'], 'latitud': 19.5, 'longitud': -99.2})
    assert r.status_code == 403
    otro = query("SELECT CHO_LAT_ACTUAL FROM CHOFERES WHERE CHO_ID=?", [chofer_ctx['otro']])[0]['CHO_LAT_ACTUAL']
    assert otro != 19.5
    # Sin choId (o con el suyo) se registra con SU CHO_ID, el de su cuenta vinculada.
    r = client.post('/api/tracking', headers=H['chofer'], json={'latitud': 19.5, 'longitud': -99.2})
    assert r.status_code == 200
    ultimo = query("SELECT CHO_ID FROM TRACKING ORDER BY TRK_ID DESC LIMIT 1")[0]['CHO_ID']
    assert int(ultimo) == chofer_ctx['cho_id']
    r = client.post('/api/tracking', headers=H['oper'], json={'choId': 'chofer1', 'latitud': 1, 'longitud': 1})
    assert r.status_code == 400


# ---------------- REPORTES / SAAS ----------------

def test_reportes_abiertos_a_operacion_solo_su_tenant(client, H):
    for path in ('/api/reportes/entregas', '/api/reportes/rendimiento-choferes'):
        r = client.get(path, headers=H['oper'])
        assert r.status_code == 200, path
    rend = client.get('/api/reportes/rendimiento-choferes', headers=H['oper']).get_json()['data']
    assert all(x['EMP_ID'] == 1 for x in rend)
    assert client.get('/api/reportes/entregas', headers=H['cliente']).status_code == 403


def test_saas_charts_claves_en_minusculas(client, monkeypatch):
    import server
    from create_superadmin import create_or_update_superadmin
    # Desde #44 el token se valida contra la BD: hace falta un superadmin real.
    create_or_update_superadmin('superadmin', 'super123')
    tok = client.post('/api/auth/login', json={'user': 'superadmin', 'pass': 'super123'}).get_json()['token']
    h = {'Authorization': 'Bearer ' + tok}
    monkeypatch.setattr(server, 'query', lambda *a, **k: [{'MES': '2026-12', 'TOTAL': 10, 'COBRADO': 5}])
    d = client.get('/api/saas/revenue-chart', headers=h).get_json()['data']
    assert d == [{'mes': '2026-12', 'total': 10, 'cobrado': 5}]
    monkeypatch.setattr(server, 'query', lambda *a, **k: [{'PLAN_ID': 2, 'TOTAL': 7}])
    d = client.get('/api/saas/tenants-chart', headers=h).get_json()['data']
    assert d == [{'plan_id': 2, 'total': 7}]


# ---------------- FACTURAS DEL CLIENTE ----------------

def test_facturas_del_cliente_acotadas(client, H):
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_RECEPTOR_EMAIL, FAC_ESTATUS) "
            "VALUES (1, 'T', 'CLI-MIA', 116, 'juan@perez.mx', 'TIMBRADA')")
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_RECEPTOR_EMAIL, FAC_ESTATUS) "
            "VALUES (1, 'T', 'CLI-AJENA', 50, 'otro@cliente.mx', 'TIMBRADA')")
    r = client.get('/api/cliente/facturas', headers=H['cliente'])
    assert r.status_code == 200
    folios = [f['FAC_FOLIO'] for f in r.get_json()['data']]
    assert 'CLI-MIA' in folios and 'CLI-AJENA' not in folios
    f = [x for x in r.get_json()['data'] if x['FAC_FOLIO'] == 'CLI-MIA'][0]
    for k in ('FAC_ID', 'FAC_FECHA_EMISION', 'FAC_ESTATUS', 'FAC_TOTAL'):
        assert k in f
    assert client.get('/api/cliente/facturas', headers=H['chofer']).status_code == 403


# ---------------- LINK DE SEGUIMIENTO ----------------

def test_cliente_final_link_y_respuesta_publica(client, H):
    pid = _crear_pedido(client, H['admin'], f'TRK-{int(time.time() * 1000)}', clienteTelefono='5512345678')
    execute("UPDATE PEDIDOS SET PED_REFERENCIA='REF-9', PED_FECHA_ENTREGA_EST='2026-12-31 10:00:00' WHERE PED_ID=?",
            [pid])
    assert client.post('/api/cliente-final', headers=H['cliente'], json={'pedId': pid}).status_code == 403
    assert client.post('/api/cliente-final', headers=H['admin2'], json={'pedId': pid}).status_code == 404
    r = client.post('/api/cliente-final', headers=H['oper'], json={'pedId': pid})
    body = r.get_json()
    # El enlace abre la pagina en el idioma del destinatario (el de sus avisos).
    assert r.status_code == 200 and body['url'].endswith('/tracking?token=' + body['token'] + '&lang=es')
    # Reusar el mismo link
    assert client.post('/api/cliente-final', headers=H['admin'], json={'pedId': pid}).get_json()['token'] == body['token']
    pub = client.get('/api/cliente-final/' + body['token']).get_json()['data']
    assert pub['PED_PESO'] == 4.2 and pub['PED_REF_CLIENTE'] == 'REF-9' and pub['ETA_ENTREGA'].startswith('2026-12-31')
    assert 'CLIF_TELEFONO' not in pub and 'CLIF_EMAIL' not in pub and 'CHO_TELEFONO' not in pub


def test_correo_usa_link_con_token(client, H, monkeypatch):
    # El link del correo sale de tracking_tokens.ensure_tracking_token (#45,
    # acotado al tenant); se verifica en el correo que de verdad se envia.
    from notification_service import notification_service
    from tracking_tokens import ensure_tracking_token
    monkeypatch.setenv('BASE_URL', 'https://x.test')
    pid = _crear_pedido(client, H['admin'], f'MAIL-{int(time.time() * 1000)}', clienteEmail='destino@x.test')
    enviados = []
    monkeypatch.setattr(notification_service.email, 'send',
                        lambda to, subject, html, *a, **k: enviados.append((to, html)) or {'success': True})
    notification_service.send('pedido_en_ruta', pid, 1, extra={'chofer': 'Chofer Uno'})
    html = [h for to, h in enviados if to == 'destino@x.test'][0]
    tok = ensure_tracking_token(1, pid)
    assert 'https://x.test/tracking?token=' + tok in html
    assert client.get('/api/cliente-final/' + tok).status_code == 200
    assert ensure_tracking_token(1, pid) == tok
    assert ensure_tracking_token(2, pid) is None  # otro tenant no obtiene link de este pedido


# ---------------- EXPORT ----------------

def test_export_xlsx_y_permisos_operacion(client, H):
    r = client.get('/api/export/pedidos?format=xlsx', headers=H['admin'])
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.data))
    assert 'xl/worksheets/sheet1.xml' in z.namelist()
    assert b'Folio' in z.read('xl/worksheets/sheet1.xml')
    assert client.get('/api/export/pedidos?format=csv', headers=H['oper']).status_code == 200
    assert client.get('/api/export/usuarios?format=csv', headers=H['oper']).status_code == 403


# ---------------- WHITELABEL ----------------

def test_whitelabel_sanitiza_y_se_aplica(client, H):
    r = client.post('/api/whitelabel/config', headers=H['admin'], json={
        'nombre': 'Envios Juan', 'logo_url': 'javascript:alert(1)',
        'color_primary': 'red;background:url(x)', 'color_secondary': '#112233', 'dominio': 'https://Envios.Juan.MX/x'})
    assert r.status_code == 200
    b = client.get('/api/whitelabel/1', headers=H['admin']).get_json()['data']['branding']
    assert b['nombre'] == 'Envios Juan' and b['logo_url'] == '' and b['color_primary'] == '#4F46E5'
    assert b['color_secondary'] == '#112233' and b['dominio'] == 'envios.juan.mx'
    pub = client.get('/api/branding?host=envios.juan.mx').get_json()['data']
    assert pub['nombre'] == 'Envios Juan' and 'dominio' not in pub
    assert client.get('/api/branding?host=otro.mx').get_json()['data'] is None
    # Otro tenant no puede reclamar el mismo dominio
    r2 = client.post('/api/whitelabel/config', headers=H['admin2'], json={'dominio': 'envios.juan.mx'})
    assert r2.status_code == 409
    from notification_service import _apply_brand
    html = _apply_brand('<h1 style="x">Last Mile Delivery</h1><div style="background:#6366f1;color:white;">'
                        'Last Mile Delivery Platform &copy; 2026', b)
    assert 'Envios Juan' in html and 'background:#6366f1' not in html
    client.post('/api/whitelabel/config', headers=H['admin'], json={})


# ---------------- ALTA DE TENANT ----------------

def test_registro_usa_email_como_usuario_y_guarda_datos(client):
    from paneles import datos_registro
    reg, err = datos_registro({'rfc': 'xaxx010101000'}, {'email': 'nuevo@x.mx'})
    assert err is None and reg['usuario'] == 'nuevo@x.mx'
    _, err = datos_registro({}, {'email': 'a@b.mx', 'usuario': 'admin'})
    assert err and 'uso' in err
    _, err = datos_registro({}, {'email': 'a@b.mx', 'fecha_nacimiento': '2015-01-01'})
    assert err
    # El endpoint rechaza un usuario ya tomado (antes todo tenant era "admin").
    r = client.post('/api/onboarding/register', json={
        'empresa': {'nombre': 'Choque', 'rfc': 'CHO010101AA1'},
        'usuario': {'email': 'choque@x.mx', 'usuario': 'admin', 'password': 'Clave-Segura-2026!'}})
    assert r.status_code == 400 and 'uso' in r.get_json()['error']
    # Guardado de lo capturado (EMPRESAS / fiscal / consentimiento IA)
    from paneles import guardar_datos_registro
    stamp = int(time.time() * 1000)
    execute("INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC) VALUES (?, ?)", [f'Alta {stamp}', 'AAA010101AA1'])
    emp_id = query("SELECT MAX(EMP_ID) as M FROM EMPRESAS")[0]['M']
    execute("INSERT INTO LEGAL_ACCEPTANCE (EMP_ID, USR_ID, LA_TERMINOS) VALUES (?, 77, 'S')", [emp_id])
    reg, err = datos_registro({'rfc': 'AAA010101AA1', 'razon_social': 'ALTA SA DE CV', 'regimen_fiscal': '601',
                               'codigo_postal': '06600', 'telefono': '5511112222', 'ciudad': 'CDMX'},
                              {'email': f'alta{stamp}@x.mx', 'nombre': 'Duena', 'fecha_nacimiento': '1990-05-01'})
    assert err is None
    guardar_datos_registro(emp_id, 77, reg, {'ia': True})
    f = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])[0]
    assert f['FISC_REGIMEN_FISCAL'] == '601' and f['FISC_CODIGO_POSTAL'] == '06600'
    assert f['FISC_RAZON_SOCIAL'] == 'ALTA SA DE CV' and f['FISC_MUNICIPIO'] == 'CDMX'
    e = query("SELECT EMP_TELEFONO, EMP_CONTACTO FROM EMPRESAS WHERE EMP_ID=?", [emp_id])[0]
    assert e['EMP_TELEFONO'] == '5511112222' and e['EMP_CONTACTO'] == 'Duena'
    la = query("SELECT LA_IA, LA_FECHA_NACIMIENTO, LA_MAYOR_EDAD FROM LEGAL_ACCEPTANCE WHERE EMP_ID=?", [emp_id])[0]
    assert la['LA_IA'] == 'S' and la['LA_FECHA_NACIMIENTO'] == '1990-05-01' and la['LA_MAYOR_EDAD'] == 'S'


# ---------------- PORTAL CLIENTE: crear envio ----------------

def test_envio_cliente_respeta_prioridad_bultos_y_origen(client, H, monkeypatch):
    import server
    monkeypatch.setattr(server, '_geocode_address', lambda *a, **k: (None, None))
    r = client.post('/api/shipments', headers=H['cliente'], json={
        'origin_address': 'Bodega Norte 12', 'destination_address': 'Av. Sur 3', 'destination_contact': 'Ana',
        'destination_phone': '5500000000', 'weight_kg': 2, 'packages': 4, 'priority': 'URGENTE'})
    assert r.status_code == 200, r.get_json()
    tn = r.get_json()['shipment']['tracking_number']
    p = query("SELECT PED_BULTOS, PED_PRIORIDAD, PED_ORIGEN_DIR FROM PEDIDOS WHERE PED_NUMERO=?", [tn])[0]
    assert p['PED_BULTOS'] == 4 and p['PED_PRIORIDAD'] == 'URGENTE' and p['PED_ORIGEN_DIR'] == 'Bodega Norte 12'


# ---------------- PANEL ADMIN: botones que ahora hacen lo que dicen ----------------

def test_nuevo_pedido_guarda_extras_y_devuelve_id(client, H):
    cli = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=1 LIMIT 1")[0]['CLI_ID']
    r = client.post('/api/pedidos', headers=H['admin'], json={
        'pedNumero': f'NP-{int(time.time() * 1000)}', 'cliId': cli, 'clienteNombre': 'Ana', 'destinoDir': 'Calle 2',
        'destinoLat': 19.4, 'destinoLon': -99.1, 'prioridad': 'URGENTE', 'fechaEntregaEst': '2026-12-30 23:59:00',
        'instrucciones': 'Tocar timbre', 'origenDir': 'Bodega', 'clienteEmail': 'ana@x.mx'})
    body = r.get_json()
    assert r.status_code == 200 and body['ped_id']
    p = query("SELECT * FROM PEDIDOS WHERE PED_ID=?", [body['ped_id']])[0]
    assert p['PED_PRIORIDAD'] == 'URGENTE' and p['PED_INSTRUCCIONES'] == 'Tocar timbre'
    assert p['PED_FECHA_ENTREGA_EST'].startswith('2026-12-30') and p['PED_ORIGEN_DIR'] == 'Bodega'
    otro_cli = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=2 LIMIT 1")
    if otro_cli:
        r = client.post('/api/pedidos', headers=H['admin'], json={'cliId': otro_cli[0]['CLI_ID'], 'destinoDir': 'x',
                                                                  'destinoLat': 1, 'destinoLon': 1})
        assert r.status_code == 400


def test_chofer_con_vehiculo_asignado(client, H, chofer_ctx):
    veh = query("SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=1 LIMIT 1")[0]['VEH_ID']
    cid = chofer_ctx['otro']
    c = query("SELECT * FROM CHOFERES WHERE CHO_ID=?", [cid])[0]
    r = client.put(f'/api/choferes/{cid}', headers=H['admin'], json={
        'nombre': c['CHO_NOMBRE'], 'telefono': c['CHO_TELEFONO'], 'estatus': 'ACTIVO', 'veh_id': veh})
    assert r.status_code == 200
    assert query("SELECT CHO_VEH_ID FROM CHOFERES WHERE CHO_ID=?", [cid])[0]['CHO_VEH_ID'] == veh
    pid = _crear_pedido(client, H['admin'], f'VEH-{int(time.time() * 1000)}')
    client.post(f'/api/pedidos/{pid}/asignar', headers=H['oper'], json={'cho_id': cid})
    assert query("SELECT VEH_ID FROM PEDIDOS WHERE PED_ID=?", [pid])[0]['VEH_ID'] == veh


def test_config_del_tenant_se_fusiona(client, H):
    client.post('/api/tenant/config', headers=H['admin'], json={'coverage_radius_km': 33})
    client.post('/api/tenant/config', headers=H['admin'], json={'cancel_policy': {'ventana_horas': 1, 'penalizacion_pct': 10}})
    cfg = client.get('/api/tenant/config', headers=H['admin']).get_json()['data']
    assert cfg['coverage_radius_km'] == 33 and cfg['cancel_policy']['penalizacion_pct'] == 10


def test_cancelacion_guarda_motivo_y_resumen(client, H):
    pid = _crear_pedido(client, H['admin'], f'CAN-{int(time.time() * 1000)}', costoTotal=200)
    client.post('/api/tenant/config', headers=H['admin'], json={'cancel_policy': {'ventana_horas': 2, 'penalizacion_pct': 10}})
    antes = client.get('/api/dashboard/1/charts', headers=H['admin']).get_json()['data']['cancelaciones_resumen']
    r = client.put(f'/api/pedidos/{pid}/estado', headers=H['admin'], json={'estado': 'CANCELADO', 'razon': 'Clima adverso'})
    assert r.status_code == 200
    h = query("SELECT HIS_OBSERVACIONES FROM PEDIDO_HISTORIAL WHERE PED_ID=? AND HIS_ESTADO='CANCELADO'", [pid])[0]
    assert h['HIS_OBSERVACIONES'] == 'Clima adverso'
    desp = client.get('/api/dashboard/1/charts', headers=H['admin']).get_json()['data']['cancelaciones_resumen']
    assert desp['mes'] == antes['mes'] + 1
    assert round(desp['penalizaciones'] - antes['penalizaciones'], 2) == 20.0


def test_export_filtros_de_reporte(client, H):
    num = f'EXP-{int(time.time() * 1000)}'
    pid = _crear_pedido(client, H['admin'], num)
    client.put(f'/api/pedidos/{pid}/estado', headers=H['admin'], json={'estado': 'CANCELADO'})
    r = client.get('/api/export/pedidos?format=csv&estado=CANCELADO', headers=H['admin'])
    txt = r.data.decode()
    assert num in txt and all(',CANCELADO,' in ln for ln in txt.splitlines()[1:] if ln.strip())
    r = client.get('/api/export/pedidos?format=csv&desde=2000-01-01&hasta=2000-01-02', headers=H['admin'])
    assert r.status_code == 200 and len(r.data.decode().strip().splitlines()) == 1
    assert client.get('/api/export/rutas?format=xlsx', headers=H['admin']).status_code == 200


def test_preferencias_de_notificacion_apagan_envios(client, H, monkeypatch):
    from notification_service import notification_service as ns
    enviados = []
    monkeypatch.setattr(ns.email, 'send', lambda *a, **k: enviados.append('email') or {'success': True})
    monkeypatch.setattr(ns.sms, 'send', lambda *a, **k: enviados.append('sms') or {'success': True})
    pid = _crear_pedido(client, H['admin'], f'NOT-{int(time.time() * 1000)}')
    client.post('/api/tenant/config', headers=H['admin'], json={'notif_eventos': {'pedido_cancelado': False}})
    enviados.clear()
    res = ns.send('pedido_cancelado', pid, 1, cli_id=1)
    assert res.get('skipped') and enviados == []
    prefs = {'notif_eventos': {'pedido_cancelado': True}, 'notif_canales': {'email': False, 'sms': True}}
    client.post('/api/tenant/config', headers=H['admin'], json=prefs)
    ns.send('pedido_cancelado', pid, 1, cli_id=1)
    assert 'email' not in enviados
    client.post('/api/tenant/config', headers=H['admin'], json={'notif_canales': {'email': True, 'sms': True}})


# ---------------- RENDIMIENTO / REPORTES ----------------

def test_rendimiento_con_campos_de_los_paneles(client, H, chofer_ctx):
    cid = chofer_ctx['cho_id']
    execute("DELETE FROM TRACKING WHERE CHO_ID=?", [cid])
    for lat in (19.40, 19.41):  # ~1.1 km reales entre lecturas
        client.post('/api/tracking', headers=H['chofer'], json={'choId': cid, 'latitud': lat, 'longitud': -99.1})
    rows = client.get('/api/choferes/rendimiento', headers=H['chofer']).get_json()['data']
    assert len(rows) == 1 and rows[0]['CHO_ID'] == cid
    r = rows[0]
    for k in ('ENTREGAS_HOY', 'ENTREGAS_FALLIDAS', 'TIEMPO_PROM_MIN', 'KM_HOY', 'CALIFICACION_PROMEDIO', 'CHO_ESTATUS'):
        assert k in r, k
    assert 0.9 < r['KM_HOY'] < 1.3
    ops = client.get('/api/choferes/rendimiento', headers=H['oper']).get_json()['data']
    assert all('ENTREGAS_HOY' in x for x in ops)


def test_reporte_entregas_con_rango(client, H):
    num = f'REP-{int(time.time() * 1000)}'
    _crear_pedido(client, H['admin'], num)
    hoy = time.strftime('%Y-%m-%d', time.gmtime())
    d = client.get(f'/api/reportes/entregas?desde={hoy}&hasta={hoy}', headers=H['oper']).get_json()['data']
    assert num in [x['PED_NUMERO'] for x in d]
    d = client.get('/api/reportes/entregas?desde=2000-01-01&hasta=2000-01-02', headers=H['oper']).get_json()['data']
    assert d == []
