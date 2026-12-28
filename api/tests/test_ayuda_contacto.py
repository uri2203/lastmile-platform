# -*- coding: utf-8 -*-
"""El centro de ayuda (formulario y chat) entrega el mensaje de verdad.

Antes decia "Mensaje enviado" / "Un agente te atendera en breve" sin mandar
nada a nadie."""
import secrets

from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers


def _envio_con_token(emp):
    tok = secrets.token_urlsafe(24)
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO) "
            "VALUES (?, ?, 'Cliente', 'Calle 1', 'EN_RUTA')", [emp, 'AY-' + tok[:6]])
    ped = query("SELECT MAX(PED_ID) AS M FROM PEDIDOS WHERE EMP_ID=?", [emp])[0]['M']
    execute("INSERT INTO CLIENTE_FINAL (EMP_ID, PED_ID, CLIF_NOMBRE, CLIF_TOKEN_TRACKING) VALUES (?, ?, 'Cliente', ?)",
            [emp, ped, tok])
    return tok


def test_con_token_abre_ticket_en_la_empresa_del_envio(client, monkeypatch):
    from notification_service import email_service
    enviados = []
    monkeypatch.setattr(email_service, 'send', lambda **kw: enviados.append(kw) or {'success': True}, raising=False)
    t = crear_tenant('PRO')
    tok = _envio_con_token(t['emp_id'])
    r = client.post('/api/ayuda/contacto', json={'nombre': 'Lupita', 'email': 'lupita@ejemplo.mx', 'asunto': 'No llega',
                                                 'prioridad': 'ALTA', 'mensaje': 'Mi paquete no llega', 'token': tok})
    assert r.status_code == 200, r.get_json()
    num = r.get_json()['ticket']
    fila = query("SELECT * FROM TICKETS WHERE TICKET_NUM=?", [num])[0]
    assert fila['EMP_ID'] == t['emp_id'] and fila['TICKET_PRIORIDAD'] == 'ALTA'
    assert 'Mi paquete no llega' in fila['TICKET_DESCRIPCION'] and 'lupita@ejemplo.mx' in fila['TICKET_DESCRIPCION']
    assert enviados and enviados[0]['to'] == t['email']
    # la empresa lo ve en su Soporte
    lista = client.get('/api/tickets', headers=headers(token(t))).get_json()
    assert any(x.get('TICKET_NUM') == num for x in (lista.get('data') or lista.get('tickets') or []))


def test_chat_con_token_no_exige_email(client):
    t = crear_tenant('PRO')
    tok = _envio_con_token(t['emp_id'])
    r = client.post('/api/ayuda/contacto', json={'mensaje': 'Hola', 'canal': 'CHAT', 'token': tok})
    assert r.status_code == 200 and r.get_json()['ticket']


def test_sin_empresa_va_por_correo_a_soporte_o_dice_que_no_salio(client, monkeypatch):
    from notification_service import email_service
    monkeypatch.delenv('SOPORTE_EMAIL', raising=False)
    r = client.post('/api/ayuda/contacto', json={'email': 'a@b.mx', 'mensaje': 'Hola'})
    assert r.status_code == 503 and r.get_json()['success'] is False
    monkeypatch.setenv('SOPORTE_EMAIL', 'soporte@ejemplo.mx')
    enviados = []
    monkeypatch.setattr(email_service, 'send', lambda **kw: enviados.append(kw) or {'success': True}, raising=False)
    r = client.post('/api/ayuda/contacto', json={'email': 'a@b.mx', 'mensaje': 'Hola <b>x</b>'})
    assert r.status_code == 200 and enviados[0]['to'] == 'soporte@ejemplo.mx'
    assert '<b>' not in enviados[0]['html_body']


def test_validaciones(client):
    assert client.post('/api/ayuda/contacto', json={'email': 'a@b.mx'}).status_code == 400
    assert client.post('/api/ayuda/contacto', json={'mensaje': 'x', 'email': 'malo'}).status_code == 400
    assert client.post('/api/ayuda/contacto', json={'mensaje': 'x'}).status_code == 400


def test_nuevo_ticket_del_panel_se_guarda(client):
    """POST /api/tickets abria una conexion aparte con SSL forzado y fallaba
    fuera de Supabase; ahora usa la conexion normal."""
    t = crear_tenant('PRO')
    h = headers(token(t))
    r = client.post('/api/tickets', headers=h, json={'asunto': 'Duda', 'descripcion': 'x', 'prioridad': 'ALTA'})
    assert r.status_code == 200, r.get_json()
    num = r.get_json()['ticket_num']
    tid = query("SELECT TICKET_ID FROM TICKETS WHERE TICKET_NUM=?", [num])[0]['TICKET_ID']
    assert client.get(f'/api/tickets/{tid}', headers=h).status_code == 200
    assert client.put(f'/api/tickets/{tid}', headers=h, json={'estado': 'RESUELTO'}).status_code == 200
    st = client.get('/api/tickets/stats', headers=h)
    assert st.status_code == 200
