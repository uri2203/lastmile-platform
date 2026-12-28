# -*- coding: utf-8 -*-
"""Ciclo completo de un cliente nuevo de punta a punta, en cada uno de los 12
idiomas que promete el sitio.

Recorre, con el cliente de pruebas de Flask y los servicios externos simulados
(Resend, Twilio/WhatsApp, Expo push, storage, FacturAPI, Stripe, Mercado Pago),
lo mismo que haria una empresa que se da de alta hoy:

alta publica -> verificacion de correo (con el enlace del correo) -> login ->
operador, chofer y cliente (y que no se pueda crear superadmin) -> aislamiento
contra otra empresa -> pedido cotizado por zona -> asignacion -> GPS del chofer
(con la autenticacion del websocket) -> entrega con foto y firma y cobro contra
entrega con monto distinto (incidencia) -> liquidacion parcial y completa ->
seguimiento publico con token -> folios, vista previa, timbrado, representacion
impresa y cancelacion con motivo 02 -> Carta Porte entre ciudades -> cobro del
plan con Stripe (checkout + webhook, sin doble mes) y Mercado Pago/OXXO ->
limite de choferes de Starter -> marca propia -> cierre de cuenta.

En cada etapa se comprueba que lo que ve el cliente sale en SU idioma: correos,
SMS/WhatsApp, push, mensajes de la API, etiquetas del seguimiento y la
representacion impresa del CFDI.
"""
import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import date

import pytest

from db import query, execute

IDIOMAS = ['es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl']

STRIPE_WHSEC = 'whsec_ciclo_idiomas'
MP_SECRET = 'mp-secreto-ciclo-idiomas'
PNG_1PX = ('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')


# ---------------------------------------------------------------- dobles
class _Resp:
    def __init__(self, status, data=None, content=None):
        self.status_code = status
        self._data = data if data is not None else {}
        self.content = content if content is not None else json.dumps(self._data).encode()
        self.text = self.content.decode('utf-8', 'replace')

    def json(self):
        return self._data


class FakeFacturapi:
    """FacturAPI v2 simulado (requests.request)."""

    def __init__(self):
        self.calls = []
        self.n = 0

    def __call__(self, method, url, headers=None, json=None, params=None, timeout=None, **kw):
        self.calls.append({'method': method, 'url': url, 'json': json, 'params': params})
        path = url.replace('https://www.facturapi.io/v2', '')
        if method == 'POST' and path == '/invoices':
            self.n += 1
            return _Resp(200, {'id': 'inv_ciclo_%d' % self.n, 'uuid': 'UUID-CICLO-%s' % uuid.uuid4().hex[:8],
                               'status': 'valid', 'cancellation_status': 'none',
                               'folio_number': (json or {}).get('folio_number'), 'series': (json or {}).get('series'),
                               'stamp': {'date': '2026-12-23T10:00:00'},
                               'verification_url': 'https://verificacfdi.facturaelectronica.sat.gob.mx/x'})
        if method == 'GET' and path.endswith('/xml'):
            return _Resp(200, content=b'<?xml version="1.0"?><cfdi:Comprobante Version="4.0"/>')
        if method == 'GET' and path.endswith('/pdf'):
            return _Resp(200, content=b'%PDF-1.4 factura')
        if method == 'DELETE' and path.startswith('/invoices/'):
            return _Resp(200, {'id': path.split('/')[-1], 'status': 'canceled', 'cancellation_status': 'accepted'})
        if method == 'GET' and path.startswith('/invoices/'):
            return _Resp(200, {'id': path.split('/')[-1], 'status': 'valid', 'cancellation_status': 'none'})
        return _Resp(404, {'message': 'not found'})


class Buzon:
    """Todo lo que 'sale' del sistema hacia una persona."""

    def __init__(self):
        self.correos, self.sms, self.whatsapp, self.push = [], [], [], []

    def correos_a(self, email):
        return [c for c in self.correos if c['to'] == email]


@pytest.fixture
def buzon(monkeypatch):
    import notification_service as ns
    b = Buzon()

    def enviar_correo(to, subject, html_body, text_body=None):
        b.correos.append({'to': to, 'subject': subject, 'html': html_body})
        return {'success': True, 'status': 'ENVIADO', 'id': 'em_%d' % len(b.correos)}

    def enviar_sms(to, message, pais='MX'):
        b.sms.append({'to': to, 'texto': message})
        return {'success': True, 'status': 'ENVIADO', 'sid': 'SM%d' % len(b.sms)}

    def enviar_wa(to, evento, texto, variables=None, pais='MX', idioma=None):
        b.whatsapp.append({'to': to, 'evento': evento, 'texto': texto, 'idioma': idioma})
        return {'success': True, 'status': 'ENVIADO', 'sid': 'WA%d' % len(b.whatsapp)}

    def enviar_push(tokens, title, body, data=None):
        b.push.append({'tokens': list(tokens), 'titulo': title, 'cuerpo': body})

    email = ns.notification_service.email
    monkeypatch.setattr(email, 'enabled', True, raising=False)
    monkeypatch.setattr(email, 'send', enviar_correo, raising=False)
    monkeypatch.setattr(ns.notification_service.sms, 'enabled', True, raising=False)
    monkeypatch.setattr(ns.notification_service.sms, 'send', enviar_sms, raising=False)
    if ns.notification_service.whatsapp is not None:
        monkeypatch.setattr(ns.notification_service.whatsapp, 'enabled', True, raising=False)
        monkeypatch.setattr(ns.notification_service.whatsapp, 'send_evento', enviar_wa, raising=False)
    monkeypatch.setattr(ns, '_send_expo_messages', enviar_push)
    monkeypatch.setattr('server._geocode_address', lambda *a, **k: (None, None))
    monkeypatch.setattr('storage_service.upload_evidencia',
                        lambda data, ctype, emp_id, ped_id, tipo='foto': 'sb://evidencias/%s/%s/%s.png'
                        % (emp_id, ped_id, tipo))
    return b


@pytest.fixture
def pasarelas(monkeypatch):
    """Stripe, Mercado Pago y FacturAPI simulados."""
    import payment_service
    import saas_billing
    import stripe
    import requests
    monkeypatch.setattr(payment_service.stripe_service, 'webhook_secret', STRIPE_WHSEC)
    monkeypatch.setattr(payment_service.stripe_service, 'secret_key', 'sk_test_ciclo')
    monkeypatch.setattr(payment_service.stripe_service, 'enabled', True)
    monkeypatch.setattr(payment_service.mp_service, 'enabled', True)
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_test_ciclo')
    for plan in ('STARTER', 'PRO', 'ENTERPRISE'):
        monkeypatch.delenv('STRIPE_PRICE_%s' % plan, raising=False)
    saas_billing._precio_cache.clear()
    estado = {'sesiones': [], 'mp': [], 'mp_respuestas': {}}

    monkeypatch.setattr(stripe.checkout.Session, 'create', staticmethod(
        lambda **kw: estado['sesiones'].append(kw) or {'id': 'cs_ciclo', 'url': 'https://checkout.stripe.test/cs'}))
    monkeypatch.setattr(stripe.Price, 'list', staticmethod(lambda **kw: {'data': []}))
    monkeypatch.setattr(stripe.Price, 'create', staticmethod(lambda **kw: {'id': 'price_%s' % kw['lookup_key'], **kw}))
    monkeypatch.setattr(stripe.Product, 'retrieve', staticmethod(lambda pid, **kw: {'id': pid}))
    monkeypatch.setattr(stripe.Subscription, 'retrieve', staticmethod(
        lambda sid, **kw: {'id': sid, 'items': {'data': [{'id': 'si_1'}]}, 'metadata': {}}))
    monkeypatch.setattr(stripe.Subscription, 'modify', staticmethod(lambda sid, **kw: {'id': sid, **kw}))
    monkeypatch.setattr(stripe.Subscription, 'delete', staticmethod(lambda sid, **kw: {'id': sid, 'status': 'canceled'}),
                        raising=False)
    monkeypatch.setattr(stripe.Subscription, 'cancel', staticmethod(lambda sid, **kw: {'id': sid, 'status': 'canceled'}),
                        raising=False)

    monkeypatch.setenv('MP_WEBHOOK_SECRET', MP_SECRET)
    monkeypatch.setenv('MP_ACCESS_TOKEN', 'TEST-ciclo')

    def mp_fake(metodo, ruta, payload=None):
        estado['mp'].append((metodo, ruta, payload))
        if ruta in estado['mp_respuestas']:
            return estado['mp_respuestas'][ruta]
        return {'id': 'pref-ciclo', 'init_point': 'https://mp.test/checkout'}
    monkeypatch.setattr(saas_billing, '_mp_request', mp_fake)

    monkeypatch.setenv('FACTURAPI_API_KEY', 'sk_test_CICLO_NO_REAL')
    fake = FakeFacturapi()
    monkeypatch.setattr(requests, 'request', fake)
    estado['facturapi'] = fake
    return estado


@pytest.fixture
def freno_de_login_intacto():
    """El ciclo intenta entrar a la cuenta ya cerrada (un fallo de login a
    proposito). Ese fallo cuenta en el freno por IP (LOGIN_ATTEMPTS) que
    comparte toda la suite: el ciclo arranca sin fallos ajenos y al final la
    tabla queda como estaba, para no frenar los logins de otras pruebas."""
    import login_throttle
    login_throttle.ensure_login_attempts_table()
    antes = query("SELECT LA_KEY, LA_FAILS, LA_LAST_FAIL, LA_BLOCKED_UNTIL FROM LOGIN_ATTEMPTS")
    execute("DELETE FROM LOGIN_ATTEMPTS")
    yield
    execute("DELETE FROM LOGIN_ATTEMPTS")
    for f in antes:
        execute("INSERT INTO LOGIN_ATTEMPTS (LA_KEY, LA_FAILS, LA_LAST_FAIL, LA_BLOCKED_UNTIL) VALUES (?, ?, ?, ?)",
                [f['LA_KEY'], f['LA_FAILS'], f['LA_LAST_FAIL'], f['LA_BLOCKED_UNTIL']])


# ---------------------------------------------------------------- utilidades
class Api:
    """Cliente HTTP 'como el panel': manda su idioma en X-Lang y guarda cada
    respuesta para revisar despues que ningun mensaje quedo sin traducir."""

    def __init__(self, client, lang):
        self.c = client
        self.lang = lang
        self.respuestas = []

    def _h(self, token=None, extra=None, con_idioma=True):
        h = {'Content-Type': 'application/json'}
        if con_idioma:
            h['X-Lang'] = self.lang
        if token:
            h['Authorization'] = 'Bearer ' + token
        h.update(extra or {})
        return h

    def __call__(self, metodo, url, token=None, json_=None, headers=None, con_idioma=True, **kw):
        r = getattr(self.c, metodo)(url, headers=self._h(token, headers, con_idioma), json=json_, **kw)
        self.respuestas.append((metodo.upper(), url, r))
        return r


def _sin_traducir():
    from idiomas import FALTANTES
    return FALTANTES


def _firmar_stripe(payload):
    import stripe
    ts = int(time.time())
    sig = stripe.WebhookSignature._compute_signature('%d.%s' % (ts, payload), STRIPE_WHSEC)
    return 't=%d,v1=%s' % (ts, sig)


def _post_stripe(client, evento):
    payload = json.dumps(evento)
    return client.post('/api/billing/webhook/stripe', data=payload,
                       headers={'Stripe-Signature': _firmar_stripe(payload), 'Content-Type': 'application/json'})


def _firma_mp(data_id, request_id):
    ts = str(int(time.time() * 1000))
    manifest = 'id:%s;request-id:%s;ts:%s;' % (str(data_id).lower(), request_id, ts)
    return 'ts=%s,v1=%s' % (ts, hmac.new(MP_SECRET.encode(), manifest.encode(), hashlib.sha256).hexdigest())


def _post_mp(client, tipo, data_id):
    rid = 'req-%d' % time.time_ns()
    return client.post('/api/billing/webhook/mercadopago?data.id=%s&type=%s' % (data_id, tipo),
                       headers={'x-request-id': rid, 'Content-Type': 'application/json',
                                'x-signature': _firma_mp(data_id, rid)},
                       data=json.dumps({'type': tipo, 'action': tipo + '.created', 'data': {'id': str(data_id)}}))


def _sus(emp_id):
    return query("SELECT * FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1", [emp_id])[0]


def _alta_publica(api, lang, tag):
    datos = {
        'empresa': {'nombre': 'CICLO %s %s' % (lang.upper(), tag), 'rfc': 'CIC%s0A1' % tag[:6],
                    'ciudad': 'Guadalajara', 'codigoPostal': '45040', 'idioma': lang},
        'usuario': {'nombre': 'Duena %s' % lang, 'usuario': 'ciclo%s%s' % (lang, tag.lower()),
                    'email': 'ciclo.%s.%s@ejemplo.mx' % (lang, tag.lower()),
                    'password': 'Abcd1234!xy', 'telefono': '3312345678'},
        'legal': {'terminos': True, 'privacidad': True, 'pagos': True, 'deslinde': True, 'sla': True,
                  'cookies': True, 'mayor_edad': True},
        'plan': 'STARTER',
    }
    r = api('post', '/api/onboarding/register', json_=datos)
    assert r.status_code == 200, r.get_data(as_text=True)
    return datos, r.get_json()


# ---------------------------------------------------------------- el ciclo
@pytest.mark.parametrize('lang', IDIOMAS)
def test_ciclo_completo_en_cada_idioma(lang, client, buzon, pasarelas, monkeypatch, freno_de_login_intacto):
    import idiomas
    idiomas.FALTANTES.clear()
    api = Api(client, lang)
    tag = uuid.uuid4().hex[:6].upper()

    # 1. Alta publica de la empresa ----------------------------------------
    datos, alta = _alta_publica(api, lang, tag)
    emp_id = alta['emp_id']
    email_admin = datos['usuario']['email']
    assert alta['correo_enviado'] is True
    assert query("SELECT EMP_IDIOMA FROM EMPRESAS WHERE EMP_ID=?", [emp_id])[0]['EMP_IDIOMA'] == lang

    # 2. Verificacion con el enlace que llego en el correo ------------------
    correo = buzon.correos_a(email_admin)[-1]
    assert idiomas.t('correo.verificacion.asunto', lang) == correo['subject']
    assert 'lang="%s"' % lang in correo['html']
    enlace = re.search(r'href="([^"]*verify-email\?token=[^"]+)"', correo['html']).group(1)
    ruta = enlace.split('://', 1)[-1].split('/', 1)[1]
    r = api('get', '/' + ruta)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['message'] == idiomas.t('api.Email verificado. Ya puedes iniciar sesión.', lang)

    # 3. Login --------------------------------------------------------------
    r = api('post', '/api/auth/login', json_={'user': alta['login'], 'pass': datos['usuario']['password']})
    assert r.status_code == 200, r.get_data(as_text=True)
    sesion = r.get_json()
    assert sesion['idioma'] == lang
    tok = sesion['token']

    # 4. Operador, chofer y cliente; superadmin no --------------------------
    r = api('post', '/api/usuarios', tok, {'usuario': 'op%s' % tag.lower(), 'nombre': 'Operador',
                                           'email': 'op.%s@ejemplo.mx' % tag.lower(), 'password': 'Oper1234!xy',
                                           'rol': 'operacion', 'idioma': lang})
    assert r.status_code == 200, r.get_data(as_text=True)
    r = api('post', '/api/usuarios', tok, {'usuario': 'root%s' % tag.lower(), 'nombre': 'Intruso',
                                           'password': 'Root1234!xy', 'rol': 'superadmin'})
    assert r.status_code == 403
    assert query("SELECT 1 FROM USUARIOS WHERE USU_USUARIO=?", ['root%s' % tag.lower()]) == []

    email_chofer = 'cho.%s@ejemplo.mx' % tag.lower()
    r = api('post', '/api/usuarios', tok, {'usuario': 'cho%s' % tag.lower(), 'nombre': 'Chofer',
                                           'email': email_chofer, 'password': 'Chof1234!xy', 'rol': 'chofer',
                                           'idioma': lang})
    assert r.status_code == 200, r.get_data(as_text=True)
    usu_chofer = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", ['cho%s' % tag.lower()])[0]['USU_ID']
    r = api('post', '/api/choferes', tok, {'nombre': 'Chofer', 'apellido': 'Ciclo', 'telefono': '3311112222',
                                           'email': email_chofer, 'rfc': 'CICJ800101AB1', 'licencia': 'LIC-%s' % tag})
    assert r.status_code == 200, r.get_data(as_text=True)
    cho_id = query("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=? AND CHO_EMAIL=?", [emp_id, email_chofer])[0]['CHO_ID']
    r = api('put', '/api/choferes/%s/link-usuario' % cho_id, tok, {'usu_id': usu_chofer})
    assert r.status_code == 200, r.get_data(as_text=True)

    email_cliente = 'cli.%s@ejemplo.mx' % tag.lower()
    r = api('post', '/api/clientes', tok, {'razon_social': 'CLIENTE CICLO SA DE CV', 'rfc': 'CCI010101AB1',
                                           'contacto': 'Compras', 'telefono': '3399998888', 'email': email_cliente,
                                           'cp': '44100', 'regimen_fiscal': '601', 'uso_cfdi': 'G03',
                                           'idioma': lang})
    assert r.status_code == 200, r.get_data(as_text=True)
    cli_id = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_EMAIL=?", [emp_id, email_cliente])[0]['CLI_ID']
    r = api('post', '/api/usuarios', tok, {'usuario': 'cli%s' % tag.lower(), 'nombre': 'Cliente',
                                           'email': email_cliente, 'password': 'Clie1234!xy', 'rol': 'cliente',
                                           'idioma': lang})
    assert r.status_code == 200, r.get_data(as_text=True)

    r = api('post', '/api/auth/login', json_={'user': 'cho%s' % tag.lower(), 'pass': 'Chof1234!xy'})
    tok_chofer = r.get_json()['token']
    r = api('post', '/api/auth/login', json_={'user': 'cli%s' % tag.lower(), 'pass': 'Clie1234!xy'})
    tok_cliente = r.get_json()['token']
    # El operador entra, ve la operacion y no administra usuarios.
    r = api('post', '/api/auth/login', json_={'user': 'op%s' % tag.lower(), 'pass': 'Oper1234!xy'})
    assert r.status_code == 200 and r.get_json()['idioma'] == lang, r.get_data(as_text=True)
    tok_op = r.get_json()['token']
    assert api('get', '/api/pedidos', tok_op).status_code == 200
    r = api('post', '/api/usuarios', tok_op, {'usuario': 'y%s' % tag.lower(), 'nombre': 'Y',
                                              'password': 'Yyyy1234!xy', 'rol': 'chofer'})
    assert r.status_code == 403, r.get_data(as_text=True)
    # Las apps del chofer y del cliente registran su dispositivo para push.
    push_chofer, push_cliente = 'ExponentPushToken[cho-%s]' % tag, 'ExponentPushToken[cli-%s]' % tag
    for tk, dispositivo in ((tok_chofer, push_chofer), (tok_cliente, push_cliente)):
        r = api('post', '/api/push/register', tk, {'push_token': dispositivo, 'platform': 'android'})
        assert r.status_code == 200, r.get_data(as_text=True)

    # 5. Aislamiento: otra empresa no ve nada de esta ------------------------
    from tests.billing_fixtures import crear_tenant, token as token_de
    otra = crear_tenant('PRO')
    tok_otra = token_de(otra)

    # 6. Pedido con cotizacion por zona -------------------------------------
    r = api('post', '/api/zonas', tok, {'nombre': 'Centro %s' % tag, 'radio_km': 8, 'tarifas': [
        {'servicio': 'ESTANDAR', 'monto_base': 120, 'monto_por_kg': 10, 'monto_por_km': 5, 'monto_minimo': 90}]})
    assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
    zon_id = r.get_json()['zon_id']
    r = api('post', '/api/zonas/cotizar', tok, {'zona_id': zon_id, 'peso_kg': 3, 'distancia_km': 10})
    assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
    cotizacion = r.get_json()['data']['total']
    assert cotizacion == 120 + 3 * 10 + 10 * 5
    r = api('post', '/api/pedidos', tok, {
        'pedNumero': 'CIC-%s' % tag, 'cliId': cli_id, 'clienteNombre': 'CLIENTE CICLO SA DE CV',
        'clienteTelefono': '3399998888', 'clienteEmail': email_cliente, 'destinoDir': 'Av. Juarez 100',
        'destinoCiudad': 'Guadalajara', 'destinoCp': '44100', 'destinoEstado': 'JAL', 'origenDir': 'Bodega 5',
        'origenCp': '45040', 'distanciaKm': 10, 'pesoKg': 3, 'destinoLat': 20.67, 'destinoLon': -103.35,
        'costoTotal': cotizacion, 'formaPago': 'EFECTIVO'})
    assert r.status_code == 200, r.get_data(as_text=True)
    ped_id = r.get_json()['ped_id']
    assert ped_id
    # El cliente recibe el aviso de pedido creado en su idioma (correo y SMS).
    aviso = buzon.correos_a(email_cliente)[-1]
    assert aviso['subject'] == idiomas.t('notif.pedido_creado.asunto', lang, pedido_id='CIC-%s' % tag)
    assert 'lang="%s"' % lang in aviso['html']
    sms_creado = idiomas.t('notif.pedido_creado.sms', lang, pedido_id='CIC-%s' % tag,
                           destino='Av. Juarez 100', costo='${:,.2f}'.format(cotizacion))
    assert any(m['texto'] == sms_creado for m in buzon.sms)
    # WhatsApp: mismo texto en su idioma y la plantilla aprobada de ese idioma.
    wa = [m for m in buzon.whatsapp if m['evento'] == 'pedido_creado']
    assert wa and wa[-1]['idioma'] == lang and wa[-1]['texto'] == sms_creado

    # El cliente ve su pedido desde su portal y no puede administrar la cuenta.
    mios = api('get', '/api/pedidos?limite=500', tok_cliente).get_json().get('data') or []
    assert any(p.get('PED_ID') == ped_id for p in mios), 'el cliente ve su propio pedido'
    r = api('post', '/api/usuarios', tok_cliente, {'usuario': 'x%s' % tag.lower(), 'nombre': 'X',
                                                   'password': 'Xxxx1234!xy', 'rol': 'admin'})
    assert r.status_code == 403, r.get_data(as_text=True)  # y el mensaje en su idioma (FALTANTES, al final)

    # La otra empresa no ve el pedido, el chofer ni el GPS de esta.
    assert not any(p.get('PED_ID') == ped_id for p in
                   (api('get', '/api/pedidos?limite=500', tok_otra).get_json().get('data') or []))
    assert api('get', '/api/pedidos/%s' % ped_id, tok_otra).get_json().get('data') is None
    assert not any(c.get('CHO_ID') == cho_id for c in
                   (api('get', '/api/choferes', tok_otra).get_json().get('data') or []))
    r = api('post', '/api/pedidos/%s/asignar' % ped_id, tok_otra, {'cho_id': cho_id})
    assert r.status_code == 404
    assert r.get_json()['error'] == idiomas.t('api.Pedido no encontrado', lang)

    # 7. Asignar chofer -------------------------------------------------------
    r = api('post', '/api/pedidos/%s/asignar' % ped_id, tok, {'cho_id': cho_id})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['message'] == idiomas.t('api.Chofer asignado al pedido', lang)
    al_chofer = [p for p in buzon.push if push_chofer in p['tokens']]
    assert al_chofer and al_chofer[-1]['titulo'] == idiomas.t('push.asignado.titulo', lang), \
        'el push de pedido asignado llega al chofer en su idioma'
    assert al_chofer[-1]['cuerpo'] == idiomas.t('push.asignado.cuerpo', lang, numero='CIC-%s' % tag,
                                                destino='Av. Juarez 100')

    # 8. GPS del chofer, con la autenticacion del websocket -------------------
    from server import app as flask_app, socketio
    sin_token = socketio.test_client(flask_app)
    assert not sin_token.is_connected(), 'el websocket no debe aceptar conexiones sin token'
    ws_admin = socketio.test_client(flask_app, auth={'token': tok})
    assert ws_admin.is_connected()
    ws_admin.emit('subscribe', {'emp_id': emp_id})
    ws_admin.get_received()
    ws_otra = socketio.test_client(flask_app, auth={'token': tok_otra})
    ws_otra.emit('subscribe', {'emp_id': emp_id})
    assert any(e['name'] == 'subscribe_error' for e in ws_otra.get_received())
    r = api('post', '/api/tracking', tok_chofer, {'latitud': 20.66, 'longitud': -103.34})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert any(e['name'] == 'driver_location' for e in ws_admin.get_received())
    assert not any(e['name'] == 'driver_location' for e in ws_otra.get_received())
    ws_admin.disconnect()
    ws_otra.disconnect()
    vivos = api('get', '/api/tracking/live', tok).get_json()['data']
    assert any(v['CHO_ID'] == cho_id for v in vivos)
    assert not any(v['CHO_ID'] == cho_id for v in api('get', '/api/tracking/live', tok_otra).get_json()['data'])
    assert api('get', '/api/tracking/%s' % cho_id, tok_otra).get_json().get('data') in (None, [], {})

    # 9. En ruta, entrega con foto y firma, cobro distinto => incidencia -------
    r = api('put', '/api/deliveries/%s/status' % ped_id, tok_chofer, {'status': 'EN_RUTA'})
    assert r.status_code == 200, r.get_data(as_text=True)
    al_cliente = [p for p in buzon.push if push_cliente in p['tokens']]
    assert al_cliente and al_cliente[-1]['titulo'] == idiomas.t('push.en_ruta.titulo', lang)
    assert not any(push_cliente in p['tokens'] and push_chofer in p['tokens'] for p in buzon.push)
    wa = [m for m in buzon.whatsapp if m['evento'] == 'pedido_en_ruta']
    assert wa and wa[-1]['idioma'] == lang
    r = api('put', '/api/deliveries/%s/status' % ped_id, tok_chofer, {'status': 'ENTREGADO'})
    assert r.status_code == 400 and r.get_json()['code'] == 'COBRO_REQUERIDO'
    assert r.get_json()['error'] == idiomas.t(
        'api.Este pedido es contra entrega: registra el monto cobrado (cod_amount).', lang)
    cobrado = cotizacion - 20
    r = api('put', '/api/deliveries/%s/status' % ped_id, tok_chofer, {
        'status': 'ENTREGADO', 'cod_amount': cobrado, 'evidence_photos': [PNG_1PX], 'signature': PNG_1PX,
        'notes': 'Recibio porteria'})
    assert r.status_code == 200, r.get_data(as_text=True)
    cobro = r.get_json()['cobro']
    assert cobro['incidencia'] is True and cobro['diferencia'] == -20
    assert query("SELECT 1 FROM INCIDENCIAS WHERE PED_ID=? AND INC_TIPO='DIFERENCIA_COBRO'", [ped_id])
    ent = query("SELECT ENT_FIRMA, ENT_EVIDENCIA FROM ENTREGAS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])[0]
    assert ent['ENT_FIRMA'] and 'firma' in ent['ENT_FIRMA']
    assert ent['ENT_EVIDENCIA'] and 'foto' in ent['ENT_EVIDENCIA']
    hist = query("SELECT HIS_OBSERVACIONES FROM PEDIDO_HISTORIAL WHERE PED_ID=? AND HIS_ESTADO='ENTREGADO'", [ped_id])
    assert any('Fotos:' in (h['HIS_OBSERVACIONES'] or '') for h in hist)
    aviso = buzon.correos_a(email_cliente)[-1]
    assert aviso['subject'] == idiomas.t('notif.pedido_entregado.asunto', lang, pedido_id='CIC-%s' % tag)
    al_cliente = [p for p in buzon.push if push_cliente in p['tokens']]
    assert al_cliente[-1]['titulo'] == idiomas.t('push.entregado.titulo', lang)

    # 10. Liquidacion parcial y luego completa --------------------------------
    r = api('post', '/api/settlements/generate', tok, {'cho_id': cho_id})
    assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
    liq = r.get_json()
    assert liq['total_cod'] == cobrado
    r = api('post', '/api/settlements/%s/deposit' % liq['settlement_id'], tok, {'monto': 50, 'referencia': 'dep-1'})
    assert r.status_code == 200 and r.get_json()['estatus'] == 'PARCIAL', r.get_data(as_text=True)
    r = api('post', '/api/settlements/%s/deposit' % liq['settlement_id'], tok,
            {'monto': cobrado - 50, 'referencia': 'dep-2'})
    assert r.status_code == 200 and r.get_json()['estatus'] == 'COMPLETADO', r.get_data(as_text=True)
    r = api('post', '/api/settlements/%s/deposit' % liq['settlement_id'], tok, {'monto': 1, 'referencia': 'dep-3'})
    assert r.status_code == 409

    # 11. Seguimiento publico con token ---------------------------------------
    from tracking_tokens import get_tracking_token
    tok_seg = get_tracking_token(emp_id, ped_id)
    assert tok_seg, 'el aviso al cliente debe haber generado su enlace de seguimiento'
    en_ruta = [c for c in buzon.correos_a(email_cliente)
               if c['subject'] == idiomas.t('notif.pedido_en_ruta.asunto', lang, pedido_id='CIC-%s' % tag)]
    assert en_ruta and ('/tracking?token=%s' % tok_seg) in en_ruta[-1]['html']
    assert idiomas.t('notif.pedido_en_ruta.boton', lang) in en_ruta[-1]['html']
    r = client.get('/api/cliente/tracking/%s' % tok_seg, headers={'Accept-Language': '%s;q=1' % lang})
    assert r.status_code == 200
    seg = r.get_json()
    assert seg['idioma'] == lang and seg['dir'] == ('rtl' if lang == 'ar' else 'ltr')
    assert seg['data']['pedido']['PED_ESTADO'] == 'ENTREGADO'
    assert seg['data']['status_labels']['ENTREGADO'] == idiomas.t('seguimiento.ENTREGADO', lang)
    assert client.get('/api/cliente/tracking/%s' % ('0' * 64)).status_code == 404

    # 12. Facturacion: serie, vista previa, timbrado, impresa, cancelacion --
    r = api('put', '/api/cfdi/empresa-fiscal', tok, {
        'rfc': 'CIC%s0A1' % tag[:6], 'razonSocial': 'CICLO %s SA DE CV' % tag, 'regimenFiscal': '601',
        'codigoPostal': '45040', 'estado': 'JAL', 'email': 'facturas.%s@ejemplo.mx' % tag.lower(),
        'claveProdCp': '24112004'})
    assert r.status_code == 200, r.get_data(as_text=True)
    r = api('post', '/api/cfdi/folios', tok, {'serie': 'F%s' % tag[:3], 'inicio': 1, 'final': 5000})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['message'] == idiomas.t('api.Serie {serie} activa desde el folio {inicio}', lang,
                                                serie='F%s' % tag[:3], inicio=1)
    r = api('get', '/api/cfdi/pedidos-facturables', tok)
    assert r.status_code == 200
    fila = [p for p in r.get_json()['data'] if p['PED_ID'] == ped_id]
    assert fila, 'el pedido entregado y cobrado debe poder facturarse'
    vista = fila[0]['VISTA']
    # Se factura el servicio cotizado. El chofer cobro de menos (incidencia
    # abierta): queda saldo, asi que es PPD con forma 99 hasta que se liquide.
    assert vista['receptor']['rfc'] == 'CCI010101AB1' and vista['total'] == cotizacion
    assert vista['forma_pago'] == '99' and vista['metodo_pago'] == 'PPD'
    r = api('post', '/api/cfdi/facturas', tok, {'pedId': ped_id})
    assert r.status_code == 200, r.get_data(as_text=True)
    fac_id = r.get_json()['fac_id']
    r = api('post', '/api/cfdi/facturas/%s/timbrar' % fac_id, tok, {})
    assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
    fac = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=?", [fac_id])[0]
    assert fac['FAC_ESTATUS'] == 'TIMBRADA' and fac['FAC_SERIE'] == 'F%s' % tag[:3]
    assert fac['FAC_RECEPTOR_RFC'] == vista['receptor']['rfc'] and round(float(fac['FAC_TOTAL']), 2) == vista['total']
    r = api('get', '/api/cfdi/facturas/%s/representacion' % fac_id, tok)
    assert r.status_code == 200
    impresa = r.get_data(as_text=True)
    assert '<html lang="%s" dir="%s">' % (lang, 'rtl' if lang == 'ar' else 'ltr') in impresa
    assert idiomas.t('cfdi.receptor', lang) in impresa and idiomas.t('cfdi.importes', lang) in impresa
    assert fac['FAC_UUID'] in impresa and 'CCI010101AB1' in impresa
    assert idiomas.t('cfdi.pie', 'es') in impresa, 'el pie legal va siempre tambien en espanol'
    r = api('post', '/api/cfdi/facturas/%s/cancelar' % fac_id, tok, {'motivo': '02'})
    assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
    assert query("SELECT FAC_ESTATUS FROM CFDI_FACTURAS WHERE FAC_ID=?", [fac_id])[0]['FAC_ESTATUS'] == 'CANCELADA'
    borrado = [c for c in pasarelas['facturapi'].calls if c['method'] == 'DELETE']
    assert borrado and borrado[-1]['params'].get('motive') == '02'

    # 13. Carta Porte en un pedido entre ciudades ---------------------------
    r = api('post', '/api/vehiculos', tok, {'unidad': 'U-%s' % tag, 'placas': 'JAL1234', 'anio': '2022',
                                            'configSat': 'C2', 'permisoSct': 'TPAF01', 'numPermisoSct': 'SCT-1',
                                            'aseguradora': 'GNP', 'poliza': 'POL-%s' % tag, 'pesoBrutoT': 7.5})
    assert r.status_code == 200, r.get_data(as_text=True)
    veh_id = query("SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=? AND VEH_UNIDAD=?", [emp_id, 'U-%s' % tag])[0]['VEH_ID']
    r = api('post', '/api/pedidos', tok, {
        'pedNumero': 'CP-%s' % tag, 'cliId': cli_id, 'clienteNombre': 'CLIENTE CICLO SA DE CV',
        'destinoDir': 'Av. Reforma 222', 'destinoCiudad': 'Ciudad de Mexico', 'destinoCp': '06600',
        'destinoEstado': 'CMX', 'origenDir': 'Bodega 5, Zapopan', 'origenCp': '45040', 'distanciaKm': 540,
        'pesoKg': 120.5, 'bultos': 3, 'destinoLat': 19.43, 'destinoLon': -99.16, 'costoTotal': 8500,
        'formaPago': 'TRANSFERENCIA'})
    assert r.status_code == 200, r.get_data(as_text=True)
    ped_cp = r.get_json()['ped_id']
    assert api('post', '/api/pedidos/%s/asignar' % ped_cp, tok, {'cho_id': cho_id, 'veh_id': veh_id}).status_code == 200
    r = api('post', '/api/cfdi/carta-porte/preview', tok, {'pedId': ped_cp})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['carta_porte']['placa'] == 'JAL1234'
    r = api('post', '/api/cfdi/carta-porte', tok, {'pedId': ped_cp})
    assert r.status_code == 200, r.get_data(as_text=True)
    cp_fac = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=?", [r.get_json()['fac_id']])[0]
    assert cp_fac['FAC_TIPO'] == 'T' and cp_fac['FAC_CARTA_PORTE'] == 'S' and float(cp_fac['FAC_TOTAL']) == 0
    r = api('post', '/api/cfdi/carta-porte', tok, {'pedId': ped_cp})
    assert r.status_code == 409

    # 14. Cobro del plan: Stripe (checkout + webhook) ------------------------
    from saas_billing import sumar_meses, fecha_de_timestamp
    r = api('post', '/api/billing/checkout', tok, {'plan': 'STARTER', 'provider': 'stripe'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['checkout_url'].startswith('https://checkout.stripe.test')
    sesion_stripe = pasarelas['sesiones'][-1]
    assert sesion_stripe['client_reference_id'] == str(emp_id) and sesion_stripe['customer_email'] == email_admin
    assert sesion_stripe.get('locale') == idiomas.locale_stripe(lang), 'el checkout de Stripe sale en su idioma'
    assert _sus(emp_id)['SUS_ESTADO'] == 'TRIAL', 'iniciar el checkout no activa nada'
    sub_id = 'sub_ciclo_%s' % emp_id
    ev = {'id': 'evt_cs_%s' % tag, 'object': 'event', 'type': 'checkout.session.completed', 'data': {'object': {
        'id': 'cs_%s' % tag, 'object': 'checkout.session', 'mode': 'subscription', 'payment_status': 'paid',
        'client_reference_id': str(emp_id), 'metadata': {'emp_id': str(emp_id), 'plan': 'STARTER'},
        'subscription': sub_id, 'customer': 'cus_%s' % tag}}}
    assert _post_stripe(client, ev).status_code == 200
    assert _sus(emp_id)['SUS_ESTADO'] == 'ACTIVA'
    fin_periodo = int(time.time()) + 31 * 86400
    factura = {'id': 'in_%s' % tag, 'object': 'invoice', 'subscription': sub_id, 'customer': 'cus_%s' % tag,
               'metadata': {}, 'amount_paid': 99900, 'currency': 'mxn', 'payment_intent': 'pi_%s' % tag,
               'lines': {'data': [{'amount': 99900, 'period': {'start': int(time.time()), 'end': fin_periodo},
                                   'price': {'lookup_key': 'lastmile_starter_mensual_mxn',
                                             'metadata': {'plan': 'STARTER'}}}]}}
    inv = {'id': 'evt_inv_%s' % tag, 'object': 'event', 'type': 'invoice.paid', 'data': {'object': factura}}
    assert _post_stripe(client, inv).status_code == 200
    fin_stripe = _sus(emp_id)['SUS_FECHA_FIN']
    assert fin_stripe == fecha_de_timestamp(fin_periodo).isoformat(), 'el pago avanza al siguiente mes'
    r = _post_stripe(client, inv)
    assert r.status_code == 200 and r.get_json().get('duplicado') is True
    assert _sus(emp_id)['SUS_FECHA_FIN'] == fin_stripe, 'reenviar el webhook no suma otro mes'
    pagados = [c for c in query("SELECT * FROM SAAS_COBROS WHERE EMP_ID=?", [emp_id]) if c['COB_ESTATUS'] == 'PAGADO']
    assert len(pagados) == 1
    recibo = [c for c in buzon.correos_a(email_admin) if c['subject'] == idiomas.t('cobro.pago_recibido.asunto', lang)]
    assert recibo and 'lang="%s"' % lang in recibo[-1]['html'], 'el recibo del plan llega en su idioma'

    # 15. Cobro con Mercado Pago (pago reenviado: un solo mes) --------------
    r = api('post', '/api/billing/checkout', tok, {'plan': 'STARTER', 'provider': 'mercadopago'})
    assert r.status_code == 200, r.get_data(as_text=True)
    metodo, ruta, payload = pasarelas['mp'][-1]
    assert ruta == '/checkout/preferences' and payload['external_reference'] == 'emp_%s_STARTER' % emp_id
    pago_mp = 900000 + emp_id
    pasarelas['mp_respuestas']['/v1/payments/%s' % pago_mp] = {
        'id': pago_mp, 'status': 'approved', 'transaction_amount': 999, 'currency_id': 'MXN',
        'external_reference': 'emp_%s_STARTER' % emp_id}
    for _ in range(3):
        assert _post_mp(client, 'payment', pago_mp).status_code == 200
    fin_mp = _sus(emp_id)['SUS_FECHA_FIN']
    assert date.fromisoformat(fin_mp) == sumar_meses(date.fromisoformat(fin_stripe), 1)

    # 16. OXXO (Stripe, pago unico): pendiente y luego pagado, un solo mes ---
    r = api('post', '/api/billing/checkout', tok, {'plan': 'STARTER', 'provider': 'stripe', 'metodo': 'oxxo'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert pasarelas['sesiones'][-1]['payment_method_types'] == ['oxxo']
    oxxo = {'id': 'cs_oxxo_%s' % tag, 'object': 'checkout.session', 'mode': 'payment', 'payment_status': 'unpaid',
            'client_reference_id': str(emp_id), 'amount_total': 99900, 'currency': 'mxn',
            'payment_intent': 'pi_oxxo_%s' % tag,
            'metadata': {'emp_id': str(emp_id), 'plan': 'STARTER', 'tipo': 'mensualidad_oxxo'}}
    ev = {'id': 'evt_oxxo1_%s' % tag, 'object': 'event', 'type': 'checkout.session.completed', 'data': {'object': oxxo}}
    assert _post_stripe(client, ev).status_code == 200
    assert _sus(emp_id)['SUS_FECHA_FIN'] == fin_mp, 'la ficha OXXO sin pagar no da servicio'
    for n in range(2):
        ev = {'id': 'evt_oxxo_ok%d_%s' % (n, tag), 'object': 'event',
              'type': 'checkout.session.async_payment_succeeded',
              'data': {'object': dict(oxxo, payment_status='paid')}}
        assert _post_stripe(client, ev).status_code == 200
    assert date.fromisoformat(_sus(emp_id)['SUS_FECHA_FIN']) == sumar_meses(date.fromisoformat(fin_mp), 1)

    # 17. Limite de choferes del plan Starter --------------------------------
    limite = None
    for i in range(80):
        r = api('post', '/api/choferes', tok, {'nombre': 'Extra %d' % i, 'apellido': tag})
        if r.status_code == 402:
            limite = r.get_json()
            break
        assert r.status_code == 200, r.get_data(as_text=True)
    assert limite and limite['code'] == 'LIMITE_PLAN' and limite['recurso'] == 'choferes'
    assert limite['plan'] == 'STARTER' and limite['usado'] == limite['maximo']
    assert limite['error'] == idiomas.t(
        'api.Tu plan {plan} incluye hasta {maximo} {etiqueta} y ya usas {usado}. '
        'Sube a {siguiente} (${precio} MXN/mes, {tope}) para seguir.', lang,
        plan='Starter', maximo='{:,}'.format(limite['maximo']), etiqueta=idiomas.t('api.choferes', lang),
        usado='{:,}'.format(limite['usado']), siguiente=limite['plan_sugerido']['nombre'],
        precio='{:,.0f}'.format(limite['plan_sugerido']['precio']),
        tope=idiomas.t('api.hasta {n}', lang, n='{:,}'.format(limite['plan_sugerido']['limite'])))

    # 18. Marca propia ----------------------------------------------------------
    r = api('post', '/api/whitelabel/config', tok, {'nombre': 'Envios %s' % tag, 'color_primary': '#ff6600',
                                                    'logo_url': 'https://cdn.ejemplo.mx/logo.png',
                                                    'footer_text': 'Envios %s - Guadalajara' % tag})
    assert r.status_code == 200 and r.get_json()['success'], r.get_data(as_text=True)
    marca = api('get', '/api/whitelabel/%s' % emp_id, tok).get_json()
    assert 'Envios %s' % tag in json.dumps(marca)
    # El aviso al cliente sale con la marca y en su idioma.
    r = api('post', '/api/pedidos', tok, {'pedNumero': 'MP-%s' % tag, 'cliId': cli_id, 'clienteNombre': 'CLIENTE',
                                          'clienteEmail': email_cliente, 'destinoDir': 'Calle 2',
                                          'destinoLat': 20.6, 'destinoLon': -103.3, 'costoTotal': 150,
                                          'formaPago': 'TARJETA'})
    assert r.status_code == 200, r.get_data(as_text=True)
    ped_marca = r.get_json()['ped_id']
    aviso = buzon.correos_a(email_cliente)[-1]
    assert 'Envios %s' % tag in aviso['html'] and '#ff6600' in aviso['html'] and 'lang="%s"' % lang in aviso['html']

    # 19. Cierre de cuenta desde la web -------------------------------------
    nombre_emp = datos['empresa']['nombre']
    r = api('post', '/api/empresa/baja', tok, {'password': datos['usuario']['password'], 'confirmacion': nombre_emp})
    assert r.status_code == 409, r.get_data(as_text=True)
    assert r.get_json()['error'] == idiomas.t(
        'api.Tienes {n} envio(s) en camino. Podras cerrar la cuenta cuando se entreguen.', lang, n=1)
    assert api('put', '/api/deliveries/%s/status' % ped_cp, tok_chofer, {'status': 'EN_RUTA'}).status_code == 200
    assert api('put', '/api/deliveries/%s/status' % ped_cp, tok_chofer, {'status': 'ENTREGADO'}).status_code == 200
    r = api('post', '/api/empresa/baja', tok, {'password': 'otra', 'confirmacion': nombre_emp})
    assert r.status_code == 403
    assert r.get_json()['error'] == idiomas.t('api.Contrasena incorrecta', lang)
    r = api('post', '/api/empresa/baja', tok, {'password': datos['usuario']['password'], 'confirmacion': nombre_emp})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['message'] == idiomas.t(
        'api.Tu cuenta quedo cerrada. Ya nadie puede entrar y el cobro se detuvo.', lang)
    assert query("SELECT EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID=?", [emp_id])[0]['EMP_ESTATUS'] == 'CANCELADA'
    r = api('post', '/api/auth/login', json_={'user': alta['login'], 'pass': datos['usuario']['password']})
    assert r.get_json()['success'] is False and not r.get_json().get('token')
    assert r.get_json()['error'] == idiomas.t('api.Usuario o contrasena incorrectos', lang)
    assert api('get', '/api/pedidos', tok).status_code in (401, 403)
    # Se conservan las facturas (CFF art. 30) aunque la cuenta se cierre.
    assert query("SELECT 1 FROM CFDI_FACTURAS WHERE FAC_ID=?", [fac_id])
    assert ped_marca

    # Ningun mensaje que vio el cliente en este ciclo se quedo sin traducir.
    faltan = sorted(v for (lg, v) in idiomas.FALTANTES if lg == lang)
    assert not faltan, 'mensajes sin traducir al %s: %s' % (lang, faltan)


# ---------------------------------------------------------------- avisos al panel
@pytest.mark.parametrize('lang', IDIOMAS)
def test_avisos_al_panel_en_cada_idioma(lang, client, buzon, monkeypatch):
    """Lo que el chofer dispara desde su app y le llega al admin/operador por
    push: percance (con y sin motivo) y baja de la cuenta del chofer. Antes
    salia siempre en espanol; ahora cada admin lo recibe en su idioma."""
    import idiomas
    from tests.billing_fixtures import crear_tenant, token as token_de
    from security import hash_password
    idiomas.FALTANTES.clear()
    t = crear_tenant('PRO')
    emp, tag = t['emp_id'], uuid.uuid4().hex[:6]
    execute("UPDATE EMPRESAS SET EMP_IDIOMA=? WHERE EMP_ID=?", [lang, emp])
    execute("UPDATE USUARIOS SET USU_IDIOMA=? WHERE USU_ID=?", [lang, t['usu_id']])
    # Un segundo admin en otro idioma: cada quien en el suyo, un aviso por dispositivo.
    otro = 'en' if lang != 'en' else 'ja'
    execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO, "
            "USU_IDIOMA) VALUES (?, ?, ?, 'Operador 2', ?, 'operacion', 'S', ?)",
            [emp, 'op2%s' % tag, hash_password('Oper1234!xy'), 'op2.%s@ejemplo.mx' % tag, otro])
    execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO, "
            "USU_IDIOMA) VALUES (?, ?, ?, 'Chofer', ?, 'chofer', 'S', ?)",
            [emp, 'ch%s' % tag, hash_password('Chof1234!xy'), 'ch.%s@ejemplo.mx' % tag, lang])
    usu_cho = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", ['ch%s' % tag])[0]['USU_ID']
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_EMAIL, CHO_USU_ID) VALUES (?, 'Sam', 'Ruiz', ?, ?)",
            [emp, 'ch.%s@ejemplo.mx' % tag, usu_cho])
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=?", [usu_cho])[0]['CHO_ID']

    api = Api(client, lang)
    tok_admin = token_de(t)
    r = api('post', '/api/auth/login', json_={'user': 'op2%s' % tag, 'pass': 'Oper1234!xy'})
    tok_op2 = r.get_json()['token']
    r = api('post', '/api/auth/login', json_={'user': 'ch%s' % tag, 'pass': 'Chof1234!xy'})
    tok_cho = r.get_json()['token']
    disp_admin, disp_op2 = 'ExponentPushToken[adm-%s]' % tag, 'ExponentPushToken[op2-%s]' % tag
    assert api('post', '/api/push/register', tok_admin, {'push_token': disp_admin}).status_code == 200
    assert api('post', '/api/push/register', tok_op2, {'push_token': disp_op2}).status_code == 200

    def ultimo(disp):
        return [p for p in buzon.push if disp in p['tokens']][-1]

    # Percance con motivo: la respuesta al chofer y el push al panel en su idioma.
    r = api('post', '/api/choferes/%s/percance' % cho, tok_cho, {'motivo': 'Llanta ponchada'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()['message'] == idiomas.t('api.Percance reportado, operacion fue notificada', lang)
    p = ultimo(disp_admin)
    assert p['titulo'] == idiomas.t('push.percance.titulo', lang)
    assert p['cuerpo'] == idiomas.t('push.percance.cuerpo', lang, chofer='Sam Ruiz', motivo='Llanta ponchada', n=0)
    assert ultimo(disp_op2)['titulo'] == idiomas.t('push.percance.titulo', otro)
    assert not any(disp_admin in x['tokens'] and disp_op2 in x['tokens'] and lang != otro for x in buzon.push)

    # Sin motivo: no se mete una frase en espanol dentro del aviso traducido.
    api('post', '/api/choferes/%s/percance' % cho, tok_cho, {})
    assert ultimo(disp_admin)['cuerpo'] == idiomas.t('push.percance_sin_motivo.cuerpo', lang, chofer='Sam Ruiz', n=0)

    # El chofer elimina su cuenta desde la app: el panel se entera en su idioma.
    r = api('delete', '/api/mobile/account', tok_cho, {'password': 'Chof1234!xy'})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert ultimo(disp_admin)['titulo'] == idiomas.t('push.baja_chofer.titulo', lang)
    assert ultimo(disp_op2)['cuerpo'] == idiomas.t('push.baja_chofer.cuerpo', otro)

    faltan = sorted(v for (lg, v) in idiomas.FALTANTES if lg == lang)
    assert not faltan, 'mensajes sin traducir al %s: %s' % (lang, faltan)
