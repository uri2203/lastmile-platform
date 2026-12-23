"""Aislamiento entre tenants y alcance por rol dentro del tenant."""
import pytest

from db import execute, query


def _tok(client, u, p):
    return client.post('/api/auth/login', json={'user': u, 'pass': p}).get_json()['token']


def _h(t):
    return {'Authorization': f'Bearer {t}'}


@pytest.fixture(scope='module')
def toks(client, _seed):
    return {u: _tok(client, u, p) for u, p in [
        ('admin', 'admin123'), ('admin2', 'admin123'), ('operador', 'oper123'), ('chofer1', 'chof123'),
        ('chofer2', 'chof123'), ('cliente1', 'clie123'), ('cliente2', 'clie123')]}


@pytest.fixture
def outbox(monkeypatch):
    import server
    sent = []
    ns = server.notification_service
    monkeypatch.setattr(ns.email, 'send', lambda to, subj, html, *a, **k: sent.append(('email', to, subj, html)) or {'success': True})
    monkeypatch.setattr(ns.sms, 'send', lambda to, text, *a, **k: sent.append(('sms', to, text)) or {'success': True})
    if ns.whatsapp:
        monkeypatch.setattr(ns.whatsapp, 'send', lambda to, text, *a, **k: sent.append(('wa', to, text)) or {'success': True})
    return sent


def _ped(emp, estado=None):
    sql = "SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=?"
    params = [emp]
    if estado:
        sql += " AND PED_ESTADO=?"
        params.append(estado)
    return query(sql + " ORDER BY PED_ID LIMIT 1", params)[0]['PED_ID']


# ---------------- 5. notificaciones ----------------
def test_notifications_send_valida_ids_del_tenant(client, toks, outbox):
    ajeno = _ped(1)
    cli_ajeno = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=1 LIMIT 1")[0]['CLI_ID']
    cho_ajeno = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 LIMIT 1")[0]['CHO_ID']
    for body in ({'template': 'pedido_creado', 'pedido_id': ajeno},
                 {'template': 'pedido_creado', 'pedido_id': _ped(2), 'cli_id': cli_ajeno},
                 {'template': 'pedido_asignado_chofer', 'pedido_id': _ped(2), 'chofer_id': cho_ajeno}):
        r = client.post('/api/notifications/send', headers=_h(toks['admin2']), json=body)
        assert r.status_code == 404, body
    assert outbox == []


def test_servicio_no_lee_datos_de_otro_tenant(outbox):
    import server
    ns = server.notification_service
    cli = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=1 AND CLI_EMAIL IS NOT NULL LIMIT 1")[0]['CLI_ID']
    assert ns.get_cliente_contacts(cli, 2)['email'] is None
    assert ns.get_cliente_contacts(cli, 1)['email']
    res = ns.send('pedido_creado', _ped(1), 2, cli_id=cli)
    assert res.get('success') is False
    assert outbox == []


def test_link_de_tracking_lleva_token_valido(client, toks, outbox):
    import server
    ped = _ped(1)
    cli = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=1 AND CLI_EMAIL IS NOT NULL LIMIT 1")[0]['CLI_ID']
    server.notification_service.send('pedido_en_ruta', ped, 1, cli_id=cli, extra={'chofer': 'X'})
    html = [m for m in outbox if m[0] == 'email'][0][3]
    import re
    m = re.search(r'/tracking\?token=([0-9a-f]+)', html)
    assert m, html[:300]
    r = client.get(f'/api/cliente-final/{m.group(1)}')
    assert r.status_code == 200 and r.get_json()['data']['PED_ID'] == ped


def test_custom_y_whatsapp_solo_a_contactos_del_tenant(client, toks, outbox):
    r = client.post('/api/notifications/custom', headers=_h(toks['admin2']),
                    json={'to_email': 'juan@perez.mx', 'subject': 'x', 'html': 'x'})  # usuario del tenant 1
    assert r.status_code == 403
    r = client.post('/api/notifications/custom', headers=_h(toks['admin2']),
                    json={'to_email': 'desconocido@example.com', 'subject': 'x', 'html': 'x'})
    assert r.status_code == 403
    r = client.post('/api/notifications/custom', headers=_h(toks['admin2']),
                    json={'to_email': 'tienda@rodriguez.mx', 'subject': 'Hola', 'html': '<p>x</p>'})
    assert r.status_code == 200
    assert [m[1] for m in outbox] == ['tienda@rodriguez.mx']
    r = client.post('/api/notifications/test', headers=_h(toks['admin2']), json={'type': 'email', 'to': 'admin@delivery.mx'})
    assert r.status_code == 403
    r = client.post('/api/whatsapp/send', headers=_h(toks['admin2']), json={'to': '5551001005', 'message': 'hola'})
    assert r.status_code in (403, 503)
    aud = query("SELECT AUD_ACCION FROM AUDIT_LOG WHERE EMP_ID=2 AND AUD_ACCION='notif_custom'")
    assert aud


def test_cupo_diario_por_tenant(client, toks, outbox, monkeypatch):
    monkeypatch.setenv('NOTIF_DAILY_LIMIT_PER_TENANT', '1')
    r = client.post('/api/notifications/custom', headers=_h(toks['admin2']),
                    json={'to_email': 'tienda@rodriguez.mx', 'subject': 'x', 'html': 'x'})
    assert r.status_code == 429


def test_avisos_de_empresa_no_llegan_a_clientes(outbox):
    import server
    contacts = server.notification_service.get_empresa_contacts(1)
    assert 'juan@perez.mx' not in contacts['emails']  # cliente1
    assert 'admin@delivery.mx' in contacts['emails']


# ---------------- 6. estado / asignar ----------------
def test_estado_pedido_ajeno_404_sin_efectos(client, toks, outbox):
    ped = _ped(1, 'PENDIENTE')
    antes = query("SELECT COUNT(*) AS N FROM PEDIDO_HISTORIAL WHERE PED_ID=?", [ped])[0]['N']
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['admin2']), json={'estado': 'CANCELADO'})
    assert r.status_code == 404
    assert query("SELECT COUNT(*) AS N FROM PEDIDO_HISTORIAL WHERE PED_ID=?", [ped])[0]['N'] == antes
    assert query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=?", [ped])[0]['PED_ESTADO'] == 'PENDIENTE'
    assert outbox == []


def test_estado_lista_blanca_transiciones_y_usuario_del_token(client, toks, outbox):
    ped = _ped(1, 'PENDIENTE')
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['admin']), json={'estado': 'HACKEADO'})
    assert r.status_code == 400
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['admin']), json={'estado': 'DEVUELTO'})
    assert r.status_code == 409  # PENDIENTE -> DEVUELTO no existe
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['admin']),
                   json={'estado': 'EN_RUTA', 'usuario': 'otra-persona'})
    assert r.status_code == 200
    h = query("SELECT HIS_USUARIO FROM PEDIDO_HISTORIAL WHERE PED_ID=? ORDER BY HIS_ID DESC LIMIT 1", [ped])[0]
    assert h['HIS_USUARIO'] == 'admin'
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['admin']), json={'estado': 'ENTREGADO'})
    assert r.status_code == 200
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['admin']), json={'estado': 'PENDIENTE'})
    assert r.status_code == 409  # ENTREGADO es final


def test_chofer_no_cancela(client, toks):
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=3")[0]['CHO_ID']
    ped = _ped(1, 'PENDIENTE')
    execute("UPDATE PEDIDOS SET CHO_ID=?, PED_ESTADO='ASIGNADO' WHERE PED_ID=?", [cho, ped])
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['chofer1']), json={'estado': 'CANCELADO'})
    assert r.status_code == 403
    r = client.put(f'/api/pedidos/{ped}/estado', headers=_h(toks['chofer1']), json={'estado': 'EN_RUTA'})
    assert r.status_code == 200


def test_asignar_chofer_o_vehiculo_ajeno_404(client, toks):
    ped = _ped(2)
    cho1 = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 LIMIT 1")[0]['CHO_ID']
    veh1 = query("SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=1 LIMIT 1")[0]['VEH_ID']
    cho2 = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=2 LIMIT 1")[0]['CHO_ID']
    antes = query("SELECT COUNT(*) AS N FROM PEDIDO_HISTORIAL WHERE PED_ID=?", [ped])[0]['N']
    assert client.post(f'/api/pedidos/{ped}/asignar', headers=_h(toks['admin2']), json={'cho_id': cho1}).status_code == 404
    assert client.post(f'/api/pedidos/{ped}/asignar', headers=_h(toks['admin2']),
                       json={'cho_id': cho2, 'veh_id': veh1}).status_code == 404
    assert client.post(f'/api/pedidos/{_ped(1)}/asignar', headers=_h(toks['admin2']), json={'cho_id': cho2}).status_code == 404
    assert query("SELECT COUNT(*) AS N FROM PEDIDO_HISTORIAL WHERE PED_ID=?", [ped])[0]['N'] == antes
    assert client.post(f'/api/pedidos/{ped}/asignar', headers=_h(toks['admin2']), json={'cho_id': cho2}).status_code == 200


def test_rendimiento_choferes_cuenta_solo_su_tenant(client, toks):
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=1 ORDER BY CHO_ID LIMIT 1")[0]['CHO_ID']
    # un pedido de OTRO tenant con el mismo CHO_ID no debe sumarle
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_ESTADO, CHO_ID) VALUES (3, 'REND-X', 'ENTREGADO', ?)", [cho])
    row = query("SELECT TOTAL_ASIGNACIONES FROM V_RENDIMIENTO_CHOFERES WHERE CHO_ID=?", [cho])[0]
    propios = query("SELECT COUNT(*) AS N FROM PEDIDOS WHERE CHO_ID=? AND EMP_ID=1", [cho])[0]['N']
    assert row['TOTAL_ASIGNACIONES'] == propios


# ---------------- 7. lecturas por rol dentro del tenant ----------------
def test_cliente_no_lee_choferes_vehiculos_ni_otros_clientes(client, toks):
    h = _h(toks['cliente1'])
    assert client.get('/api/choferes', headers=h).status_code == 403
    assert client.get('/api/vehiculos', headers=h).status_code == 403
    assert client.get('/api/vehiculos/flota', headers=h).status_code == 403
    assert client.get('/api/clientes/top', headers=h).status_code == 403
    assert client.get('/api/rutas', headers=h).status_code == 403
    data = client.get('/api/clientes', headers=h).get_json()['data']
    assert all((c.get('CLI_EMAIL') or '').lower() == 'juan@perez.mx' for c in data)


def test_chofer_solo_lo_suyo(client, toks):
    h = _h(toks['chofer1'])
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=3")[0]['CHO_ID']
    data = client.get('/api/choferes', headers=h).get_json()['data']
    assert [c['CHO_ID'] for c in data] == [cho]
    assert client.get('/api/clientes', headers=h).status_code == 403
    peds = client.get('/api/pedidos?limite=500', headers=h).get_json()['data']
    total_tenant = query("SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID=1")[0]['N']
    assert len(peds) < total_tenant
    assert all(p['CHO_ID'] == cho for p in peds)
    ajeno = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 AND (CHO_ID IS NULL OR CHO_ID<>?) LIMIT 1", [cho])[0]['PED_ID']
    assert client.get(f'/api/pedidos/{ajeno}', headers=h).get_json()['data'] is None
    ents = client.get('/api/entregas', headers=h).get_json()['data']
    assert all(e['CHO_ID'] == cho for e in ents)
    stats = client.get('/api/pedidos/estadisticas', headers=h).get_json()['data']
    assert stats['total'] == len(client.get('/api/pedidos?limite=500', headers=h).get_json()['data'])


def test_chofer_sin_perfil_no_ve_pedidos(client, toks):
    peds = client.get('/api/pedidos', headers=_h(toks['chofer2'])).get_json()['data']
    assert peds == []


def test_staff_sigue_viendo_todo(client, toks):
    for u in ('admin', 'operador'):
        h = _h(toks[u])
        assert len(client.get('/api/choferes', headers=h).get_json()['data']) >= 2
        assert client.get('/api/vehiculos', headers=h).status_code == 200
        assert client.get('/api/clientes', headers=h).status_code == 200
        assert client.get('/api/entregas', headers=h).status_code == 200


def test_legal_my_acceptance_solo_del_usuario_y_accept_guarda(client, toks):
    execute("INSERT INTO LEGAL_ACCEPTANCE (EMP_ID, USR_ID, LA_IP, LA_TERMINOS) VALUES (1, 1, '10.0.0.1', 'S')")
    h = _h(toks['chofer1'])
    r = client.get('/api/legal/my-acceptance?usr_id=1', headers=h)
    assert r.status_code == 200
    assert all(int(x['USR_ID']) == 3 for x in r.get_json()['data'])
    for doc in ('terminos-condiciones', 'aviso-privacidad', 'politica-cobros', 'deslinde', 'sla', 'politica-cookies'):
        r = client.post('/api/legal/accept', headers=h, json={'document_id': doc, 'accepted': True})
        assert r.status_code == 200 and r.get_json()['recorded'] is True
    assert r.get_json()['accepted_all'] is True
    rows = client.get('/api/legal/my-acceptance', headers=h).get_json()['data']
    assert rows[0]['LA_DOCUMENTO'] == 'politica-cookies' and rows[0]['LA_ACCEPTED_ALL'] == 'S'
    assert client.post('/api/legal/accept', headers=h, json={'document_id': 'inventado', 'accepted': True}).status_code == 400


# ---------------- 8. cliente final / tracking publico ----------------
def test_crear_link_tracking_solo_staff_y_pedido_del_tenant(client, toks):
    ajeno = _ped(1)
    assert client.post('/api/cliente-final', headers=_h(toks['cliente1']), json={'pedId': ajeno}).status_code == 403
    assert client.post('/api/cliente-final', headers=_h(toks['chofer1']), json={'pedId': ajeno}).status_code == 403
    assert client.post('/api/cliente-final', headers=_h(toks['admin2']), json={'pedId': ajeno, 'nombre': 'x'}).status_code == 404
    r = client.post('/api/cliente-final', headers=_h(toks['admin']), json={'pedId': ajeno})
    assert r.status_code == 200 and '/tracking?token=' in r.get_json()['tracking_url']


def test_timeline_publico_por_ped_y_emp_del_registro(client, toks):
    import secrets
    ped1 = _ped(1)
    tok = secrets.token_hex(16)
    # registro "plantado" con EMP_ID 2 apuntando a un pedido del tenant 1
    execute("INSERT INTO CLIENTE_FINAL (EMP_ID, PED_ID, CLIF_TOKEN_TRACKING) VALUES (2, ?, ?)", [ped1, tok])
    assert client.get(f'/api/cliente-final/{tok}/timeline').status_code == 404
    assert client.get(f'/api/cliente-final/{tok}').status_code == 404
    good = client.post('/api/cliente-final', headers=_h(toks['admin']), json={'pedId': ped1}).get_json()['token']
    r = client.get(f'/api/cliente-final/{good}/timeline')
    assert r.status_code == 200
    assert all('usuario' not in t for t in r.get_json()['data'])


def test_cliente_tracking_y_rate_publicos_con_token(client, toks):
    ped = _ped(1)
    tok = client.post('/api/cliente-final', headers=_h(toks['admin']), json={'pedId': ped}).get_json()['token']
    r = client.get(f'/api/cliente/tracking/{tok}')  # sin JWT
    assert r.status_code == 200 and r.get_json()['data']['pedido']['PED_ID'] == ped
    assert client.get('/api/cliente/tracking/' + 'f' * 40).status_code == 404
    execute("UPDATE PEDIDOS SET PED_ESTADO='EN_RUTA' WHERE PED_ID=?", [ped])
    assert client.post('/api/cliente/rate', json={'token': tok, 'rating': 5}).status_code == 409
    execute("UPDATE PEDIDOS SET PED_ESTADO='ENTREGADO' WHERE PED_ID=?", [ped])
    assert client.post('/api/cliente/rate', json={'token': tok, 'rating': 9}).status_code == 400
    r = client.post('/api/cliente/rate', json={'token': tok, 'rating': 4, 'comment': 'Muy bien'})
    assert r.status_code == 200
    row = query("SELECT PED_CALIFICACION, PED_COMENTARIO FROM PEDIDOS WHERE PED_ID=?", [ped])[0]
    assert row['PED_CALIFICACION'] == 4 and row['PED_COMENTARIO'] == 'Muy bien'


# ---------------- 9. webhook e-commerce ----------------
def _firmar(secret, body):
    import hashlib
    import hmac
    return 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_webhook_ecommerce_hmac_idempotente(client, toks):
    import json
    import random
    r = client.post('/api/ecommerce/webhook/secret', headers=_h(toks['admin2']))
    assert r.status_code == 200
    secret = r.get_json()['secret']
    assert 'tenant=2' in r.get_json()['webhook_url']
    assert client.post('/api/ecommerce/webhook/secret', headers=_h(toks['cliente1'])).status_code == 403
    ext = f'SHOP-{random.randint(1, 10**9)}'
    body = json.dumps({'order': {'id': ext, 'customer_name': 'Ana', 'address': 'Calle 1 #2', 'packages': 2, 'total': 150}}).encode()
    # sin firma / firma mala / tenant equivocado
    assert client.post('/api/ecommerce/webhook?tenant=2', data=body, content_type='application/json').status_code == 401
    assert client.post('/api/ecommerce/webhook?tenant=2', data=body, content_type='application/json',
                       headers={'X-Webhook-Signature': _firmar('otro', body)}).status_code == 401
    assert client.post('/api/ecommerce/webhook?tenant=1', data=body, content_type='application/json',
                       headers={'X-Webhook-Signature': _firmar(secret, body)}).status_code == 401
    # JWT de un rol bajo ya no sirve
    assert client.post('/api/ecommerce/webhook', headers=_h(toks['cliente1']),
                       json={'order': {'customer_name': 'x', 'address': 'y', 'total': 1}}).status_code == 401
    ok = client.post('/api/ecommerce/webhook?tenant=2', data=body, content_type='application/json',
                     headers={'X-Webhook-Signature': _firmar(secret, body), 'X-Platform': 'shopify'})
    assert ok.status_code == 201
    numero = ok.get_json()['numero']
    assert query("SELECT EMP_ID FROM PEDIDOS WHERE PED_NUMERO=?", [numero])[0]['EMP_ID'] == 2
    dup = client.post('/api/ecommerce/webhook?tenant=2', data=body, content_type='application/json',
                      headers={'X-Webhook-Signature': _firmar(secret, body), 'X-Platform': 'shopify'})
    assert dup.status_code == 200 and dup.get_json()['duplicate'] is True and dup.get_json()['numero'] == numero
    assert query("SELECT COUNT(*) AS N FROM PEDIDOS WHERE PED_REFERENCIA=?", [f'shopify:{ext}'])[0]['N'] == 1
    malo = json.dumps({'order': {'customer_name': 'Sin id', 'address': 'x'}}).encode()
    assert client.post('/api/ecommerce/webhook?tenant=2', data=malo, content_type='application/json',
                       headers={'X-Webhook-Signature': _firmar(secret, malo)}).status_code == 400
    # rotar invalida el secreto anterior
    client.post('/api/ecommerce/webhook/secret', headers=_h(toks['admin2']))
    assert client.post('/api/ecommerce/webhook?tenant=2', data=body, content_type='application/json',
                       headers={'X-Webhook-Signature': _firmar(secret, body)}).status_code == 401
