"""Avisos que dicen la verdad: estado real del envio, destinatarios correctos,
telefonos E.164, plantillas de WhatsApp y Web Push autenticado."""
import os
from unittest import mock

import pytest

from .movil_util import limpiar, app_client, crear_usuario, crear_pedido, h


@pytest.fixture(scope='module')
def c():
    yield app_client()
    limpiar()


def _servicio_sin_llaves():
    import notification_service as ns
    from whatsapp_service import WhatsAppService
    with mock.patch.dict(os.environ, {'RESEND_API_KEY': '', 'TWILIO_ACCOUNT_SID': '', 'TWILIO_AUTH_TOKEN': '',
                                      'TWILIO_PHONE': '', 'TWILIO_WHATSAPP_FROM': ''}):
        svc = ns.NotificationService()
        svc.whatsapp = WhatsAppService()
    return svc


def test_sin_llaves_no_dice_enviado():
    from db import query
    svc = _servicio_sin_llaves()
    assert svc.email.send('a@b.mx', 's', '<p>x</p>')['status'] == 'NO_CONFIGURADO'
    assert svc.email.send('a@b.mx', 's', '<p>x</p>')['success'] is False
    assert svc.sms.send('5512345678', 'x')['status'] == 'NO_CONFIGURADO'
    pid = crear_pedido(email='cli@pruebas.mx', telefono='5512345678')
    res = svc.send('pedido_entregado', pid, 1, extra={'fecha_entrega': 'hoy'})
    assert res['estado'] == 'NO_CONFIGURADO'
    log = query("SELECT NOT_ESTADO FROM NOTIFICACIONES WHERE PED_ID=? ORDER BY NOT_ID DESC LIMIT 1", [pid])[0]
    assert log['NOT_ESTADO'] == 'NO_CONFIGURADO'


def test_falla_del_proveedor_queda_fallido():
    import notification_service as ns
    from db import query
    with mock.patch.dict(os.environ, {'RESEND_API_KEY': 'x'}):
        svc = ns.NotificationService()
    svc.sms.enabled = False
    resp = mock.Mock(status_code=500, text='boom')
    pid = crear_pedido(email='cli2@pruebas.mx')
    with mock.patch('requests.post', return_value=resp):
        res = svc.send('pedido_cancelado', pid, 1, extra={'razon': 'x'})
    assert res['estado'] == 'FALLIDO'
    assert query("SELECT NOT_ESTADO FROM NOTIFICACIONES WHERE PED_ID=? ORDER BY NOT_ID DESC LIMIT 1",
                 [pid])[0]['NOT_ESTADO'] == 'FALLIDO'


def test_copias_de_empresa_solo_admin_y_operacion():
    import notification_service as ns
    chofer = crear_usuario('chofer', emp_id=3)
    cliente = crear_usuario('cliente', emp_id=3)
    contactos = ns.notification_service.get_empresa_contacts(3)
    assert chofer['email'] not in contactos['emails']
    assert cliente['email'] not in contactos['emails']
    assert 'admin@logistica.mx' in contactos['emails']


def test_cliente_de_la_app_recibe_aviso_por_email_del_pedido():
    import notification_service as ns
    pid = crear_pedido(email='appcliente@pruebas.mx', telefono='55 1234 5678')
    svc = ns.notification_service
    enviados = []
    with mock.patch.object(svc.email, 'send', side_effect=lambda to, s, html, text_body=None:
                           enviados.append(to) or {'success': True, 'status': 'ENVIADO'}), \
            mock.patch.object(svc.sms, 'send', return_value={'success': True, 'status': 'ENVIADO'}) as sms:
        res = svc.send('pedido_en_ruta', pid, 1, extra={'chofer': 'Ana'})
    assert 'appcliente@pruebas.mx' in enviados
    assert sms.call_args[0][0] == '55 1234 5678'
    assert res['estado'] in ('ENVIADO', 'PARCIAL')


def test_asignado_chofer_no_llega_al_cliente():
    import notification_service as ns
    pid = crear_pedido(email='nolerecibe@pruebas.mx')
    svc = ns.notification_service
    enviados = []
    with mock.patch.object(svc.email, 'send', side_effect=lambda to, s, html, text_body=None:
                           enviados.append(to) or {'success': True, 'status': 'ENVIADO'}):
        svc.send('pedido_asignado_chofer', pid, 1, chofer_id=None)
    assert 'nolerecibe@pruebas.mx' not in enviados


@pytest.mark.parametrize('entrada,pais,esperado', [
    ('5512345678', 'MX', '+525512345678'),
    ('55 1234-5678', 'MX', '+525512345678'),
    ('(55) 1234 5678', 'MX', '+525512345678'),
    ('+1 415 555 2671', 'MX', '+14155552671'),
    ('0014155552671', 'MX', '+14155552671'),
    ('5215512345678', 'MX', '+525512345678'),
    ('525512345678', 'MX', '+525512345678'),
    ('+5215512345678', 'MX', '+525512345678'),
    ('3001234567', 'CO', '+573001234567'),
    ('whatsapp:+525512345678', 'MX', '+525512345678'),
    ('abc', 'MX', None),
    ('', 'MX', None),
])
def test_e164(entrada, pais, esperado):
    from notification_service import normalizar_telefono
    assert normalizar_telefono(entrada, pais) == esperado


def test_whatsapp_plantilla_y_ventana_24h():
    from whatsapp_service import WhatsAppService, registrar_mensaje_entrante
    with mock.patch.dict(os.environ, {'TWILIO_ACCOUNT_SID': 'AC1', 'TWILIO_AUTH_TOKEN': 't',
                                      'TWILIO_WHATSAPP_FROM': '+15550001111'}):
        wa = WhatsAppService()
    # Numero nuevo en cada corrida (la ventana queda guardada en la BD de pruebas)
    nacional = '55' + str(int.from_bytes(os.urandom(4), 'big') % 100000000).zfill(8)
    creados = []
    fake_msg = mock.Mock(sid='SM1', status='queued')
    with mock.patch.object(wa, '_create', side_effect=lambda **kw: creados.append(kw) or fake_msg):
        # Sin plantilla y sin ventana: no se manda nada ni se finge
        with mock.patch.dict(os.environ, {'TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA': ''}):
            r = wa.send_evento(nacional, 'pedido_en_ruta', 'hola', {'1': 'X'})
        assert r['success'] is False and r['status'] == 'FUERA_DE_VENTANA' and not creados
        # Con plantilla aprobada: content_sid + variables JSON y numero E.164
        with mock.patch.dict(os.environ, {'TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA': 'HXabc'}):
            r = wa.send_evento(nacional, 'pedido_en_ruta', 'hola', {'1': 'LM-1', '2': 'Ana'})
        assert r['success'] and r['modo'] == 'plantilla'
        assert creados[-1]['content_sid'] == 'HXabc'
        assert creados[-1]['to'] == f'whatsapp:+52{nacional}'
        assert '"1": "LM-1"' in creados[-1]['content_variables']
        # Dentro de la ventana de 24 h: texto libre
        assert registrar_mensaje_entrante(f'whatsapp:+52{nacional}')
        with mock.patch.dict(os.environ, {'TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA': ''}):
            r = wa.send_evento(f'{nacional[:2]} {nacional[2:6]} {nacional[6:]}', 'pedido_en_ruta', 'hola libre')
        assert r['success'] and r['modo'] == 'texto_libre' and creados[-1]['body'] == 'hola libre'


def test_web_push_subscribe_exige_token_y_guarda_tenant(c):
    from db import query
    sub = {'endpoint': 'https://push.example.com/abc-' + os.urandom(4).hex(),
           'keys': {'p256dh': 'BPk', 'auth': 'aut'}}
    assert c.post('/api/push/subscribe', json={'user_id': 'admin', 'subscription': sub}).status_code == 401
    u = crear_usuario('cliente')
    r = c.post('/api/push/subscribe', headers=h(c, u), json={'user_id': 'otro', 'subscription': sub})
    assert r.status_code == 200
    fila = query("SELECT * FROM PUSH_SUBSCRIPTIONS WHERE endpoint=?", [sub['endpoint']])[0]
    fila = {k.lower(): v for k, v in fila.items()}
    assert fila['emp_id'] == 1 and fila['user_id'] == str(u['usu_id'])


def test_web_push_se_envia_con_el_mismo_evento():
    from db import execute
    import notification_service as ns
    duena = crear_usuario('cliente')
    endpoint = 'https://push.example.com/e-' + os.urandom(4).hex()
    execute("INSERT INTO PUSH_SUBSCRIPTIONS (emp_id, user_id, endpoint, p256dh, auth) VALUES (1, ?, ?, 'k', 'a')",
            [str(duena['usu_id']), endpoint])
    pid = crear_pedido(email=duena['email'], estado='EN_RUTA')
    with mock.patch.dict(os.environ, {'VAPID_PRIVATE_KEY': 'clave', 'VAPID_SUBJECT': 'mailto:x@y.mx'}), \
            mock.patch('pywebpush.webpush') as wp, mock.patch('notification_service._send_expo_messages'):
        ns.send_push_to_clientes(1, 'Tu pedido va en camino', 'x', pid)
    assert wp.called
    assert wp.call_args.kwargs['subscription_info']['endpoint'] == endpoint
    assert wp.call_args.kwargs['vapid_private_key'] == 'clave'
    # Sin llaves VAPID no se finge
    with mock.patch.dict(os.environ, {'VAPID_PRIVATE_KEY': ''}):
        assert ns.send_web_push_to_users(1, [duena['usu_id']], 't', 'b')['status'] == 'NO_CONFIGURADO'


def test_pywebpush_en_requirements():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for ruta in (os.path.join(base, 'requirements.txt'), os.path.join(base, '..', 'requirements.txt')):
        with open(ruta) as f:
            assert 'pywebpush' in f.read().lower(), ruta


def test_storage_privado_valida_y_firma():
    import base64
    import storage_service as st
    png = base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'0' * 50).decode()
    jpg = base64.b64encode(b'\xff\xd8\xff' + b'0' * 50).decode()
    assert st.validar_imagen(png, 'image/png')[2] is None
    assert st.validar_imagen(jpg, 'image/jpeg')[2] is None
    assert st.validar_imagen(png, 'image/gif')[2]           # tipo no permitido
    assert st.validar_imagen(base64.b64encode(b'<svg/>').decode(), 'image/png')[2]  # bytes no son imagen
    grande = base64.b64encode(b'\xff\xd8\xff' + b'0' * (st.MAX_EVIDENCIA_BYTES + 10)).decode()
    assert st.validar_imagen(grande, 'image/jpeg')[2]
    with mock.patch.object(st, 'ENABLED', True), mock.patch.object(st, 'SUPABASE_URL', 'https://sb.example.co'), \
            mock.patch.object(st, 'SUPABASE_SERVICE_KEY', 'k'):
        with mock.patch('requests.post', return_value=mock.Mock(status_code=200)) as post:
            ref = st.upload_evidencia(jpg, 'image/jpeg', 1, 9)
        assert ref.startswith('sb://entregas-evidencia/emp1/ent9_')
        assert '/object/public/' not in post.call_args[0][0]
        firmado = mock.Mock(status_code=200)
        firmado.json.return_value = {'signedURL': '/object/sign/entregas-evidencia/emp1/x.jpg?token=abc'}
        with mock.patch('requests.post', return_value=firmado) as post:
            url = st.firmar_url(ref)
        assert url == 'https://sb.example.co/storage/v1/object/sign/entregas-evidencia/emp1/x.jpg?token=abc'
        assert post.call_args.kwargs['json']['expiresIn'] == st.SIGNED_URL_TTL
        # Una URL firmada que regresa de la app se guarda como referencia estable
        assert st.referencia_estable(url) == 'sb://entregas-evidencia/emp1/x.jpg'
        viejo = 'https://sb.example.co/storage/v1/object/public/entregas-evidencia/emp1/old.jpg'
        assert st.referencia_estable(viejo) == 'sb://entregas-evidencia/emp1/old.jpg'
