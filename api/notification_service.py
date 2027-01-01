"""
LAST MILE DELIVERY - Notification Service
Email via Resend + SMS via Twilio. Falls back to console logging.
"""

import os
import json
import logging

logger = logging.getLogger('lastmile.notifications')

# Estado real de cada envio (lo que queda en la bitacora NOTIFICACIONES).
ESTADO_ENVIADO = 'ENVIADO'
ESTADO_FALLIDO = 'FALLIDO'
ESTADO_NO_CONFIGURADO = 'NO_CONFIGURADO'
ESTADO_SIN_DESTINATARIO = 'SIN_DESTINATARIO'
ESTADO_SIMULADO = 'SIMULADO'  # empresa de prueba: el aviso no sale (datos_prueba.py)

# Lada internacional por pais del tenant (para pasar telefonos a E.164).
LADA_PAIS = {
    'MX': '52', 'CO': '57', 'AR': '54', 'CL': '56', 'PE': '51',
    'UY': '598', 'BR': '55', 'EC': '593', 'US': '1',
}
# Lanzamiento mundial: la lada de todos los paises del alta (paises.py).
try:
    from paises import PAISES as _PAISES
    for _cc, _d in _PAISES.items():
        LADA_PAIS.setdefault(_cc, _d['prefijo'])
except Exception:  # pragma: no cover
    pass
# Paises donde el numero nacional se marca con un 0 de larga distancia que NO
# va en E.164 (07700 900123 en Reino Unido -> +44 7700 900123).
TRONCAL_CERO = {'GB', 'IE', 'FR', 'DE', 'AT', 'CH', 'NL', 'BE', 'LU', 'AU', 'NZ', 'JP', 'KR', 'TW',
                'IN', 'EG', 'SA', 'AE'}


def normalizar_telefono(tel, pais='MX'):
    """Devuelve el telefono en formato E.164 (+<lada><numero>) o None.

    - Respeta el codigo de pais si ya viene con '+' o con '00'.
    - Un numero nacional (10 digitos en MX) recibe la lada del pais del tenant
      (+52 por defecto).
    - Acepta el formato viejo de celular MX '521' + 10 digitos y lo deja en +52."""
    if tel is None:
        return None
    raw = str(tel).strip()
    if raw.startswith('whatsapp:'):
        raw = raw[len('whatsapp:'):]
    if not raw:
        return None
    con_mas = raw.startswith('+')
    digitos = ''.join(ch for ch in raw if ch.isdigit())
    if not digitos:
        return None
    if not con_mas and digitos.startswith('00'):
        digitos = digitos[2:]
        con_mas = True
    lada = LADA_PAIS.get(str(pais or 'MX').upper(), '52')
    if not con_mas and str(pais or 'MX').upper() in TRONCAL_CERO and digitos.startswith('0') \
            and not digitos.startswith('00'):
        digitos = digitos[1:]
    if not con_mas:
        if lada == '52' and len(digitos) == 13 and digitos.startswith('521'):
            digitos = '52' + digitos[3:]
        elif lada == '52' and len(digitos) == 12 and digitos.startswith('52'):
            pass
        elif len(digitos) == 10 or (len(digitos) < 10 and len(digitos) >= 7):
            digitos = lada + digitos
        elif not digitos.startswith(lada):
            digitos = lada + digitos
    elif digitos.startswith('521') and len(digitos) == 13:
        digitos = '52' + digitos[3:]
    if len(digitos) < 8 or len(digitos) > 15:
        return None
    return '+' + digitos

# ========================================
# EMAIL SERVICE (Resend)
# ========================================


def _simular(canal, destino, detalle='', emp_id=None):
    """Empresa de prueba (o correo .invalid): el aviso NO sale; queda en la
    bitacora como SIMULADO (datos_prueba.simular_aviso). None = se envia."""
    try:
        from datos_prueba import simular_aviso
        return simular_aviso(canal, destino, detalle, emp_id)
    except Exception:
        return None


def _empresa_en_curso(emp_id):
    try:
        from datos_prueba import empresa_en_curso
        return empresa_en_curso(emp_id)
    except Exception:
        import contextlib
        return contextlib.nullcontext()


def _con_empresa(fn):
    """Lo que envie fn (push) queda a nombre de su emp_id: si es de prueba, se simula."""
    import functools
    import inspect
    firma = inspect.signature(fn)

    @functools.wraps(fn)
    def envoltura(*args, **kwargs):
        try:
            emp = firma.bind_partial(*args, **kwargs).arguments.get('emp_id')
        except TypeError:
            emp = None
        with _empresa_en_curso(emp):
            return fn(*args, **kwargs)
    return envoltura


class EmailService:
    def __init__(self):
        self.api_key = os.environ.get('RESEND_API_KEY', '')
        self.enabled = bool(self.api_key)
        self.from_email = os.environ.get('EMAIL_FROM', 'notificaciones@lastmile.mx')
        self.from_name = os.environ.get('EMAIL_FROM_NAME', 'Last Mile Delivery')
        if self.enabled:
            logger.info('[EMAIL] Resend configured')
        else:
            logger.info('[EMAIL] No RESEND_API_KEY - email disabled')

    def send(self, to, subject, html_body, text_body=None):
        simulado = _simular('email', to, subject)
        if simulado:
            return simulado
        if not self.enabled:
            # Sin llave NO se envio nada: se reporta tal cual (antes respondia
            # success=True y la bitacora quedaba ENVIADO sin que saliera nada).
            logger.info(f'[EMAIL] No configurado, no se envio a {to}: {subject}')
            return {'success': False, 'status': ESTADO_NO_CONFIGURADO, 'provider': 'resend',
                    'error': 'Email no configurado (falta RESEND_API_KEY)'}
        if not to or '@' not in str(to):
            return {'success': False, 'status': ESTADO_FALLIDO, 'error': 'Email destino invalido'}

        try:
            import requests
            resp = requests.post(
                'https://api.resend.com/emails',
                headers={
                    'Authorization': f'Bearer {self.api_key}',
                    'Content-Type': 'application/json'
                },
                json={
                    'from': f'{self.from_name} <{self.from_email}>',
                    'to': [to],
                    'subject': subject,
                    'html': html_body,
                    'text': text_body or html_body
                },
                timeout=15
            )
            if resp.status_code == 200:
                data = resp.json()
                logger.info(f'[EMAIL] Sent to {to}: {data.get("id", "ok")}')
                return {'success': True, 'status': ESTADO_ENVIADO, 'id': data.get('id')}
            else:
                logger.error(f'[EMAIL] Error {resp.status_code}: {resp.text[:200]}')
                return {'success': False, 'status': ESTADO_FALLIDO, 'error': resp.text[:200]}
        except Exception as e:
            logger.error(f'[EMAIL] Exception: {str(e)}')
            return {'success': False, 'status': ESTADO_FALLIDO, 'error': 'Error de notificacion'}


# ========================================
# SMS SERVICE (Twilio)
# ========================================

def _costo_texto(emp_id, pedido):
    """Costo del pedido para los avisos: en Mexico "$1,234.50" (como siempre);
    fuera, con la moneda del pedido o de la empresa ("1.234,50 EUR")."""
    monto = float((pedido or {}).get('PED_COSTO_TOTAL', 0) or 0)
    moneda = str((pedido or {}).get('PED_MONEDA') or '').upper()
    pais = 'MX'
    try:
        from paises import config_empresa
        cfg = config_empresa(emp_id)
        pais = cfg['pais']
        moneda = moneda or cfg['moneda']
    except Exception:
        pass
    if pais == 'MX' and moneda in ('', 'MXN'):
        return f"${monto:,.2f}"
    try:
        from factura_generica import _monto
        from idiomas import idioma_respuesta
        return _monto(monto, moneda or 'MXN', idioma_respuesta(emp_id), pais)
    except Exception:
        return f"{monto:,.2f} {moneda}"


class SMSService:
    def __init__(self):
        self.account_sid = os.environ.get('TWILIO_ACCOUNT_SID', '')
        self.auth_token = os.environ.get('TWILIO_AUTH_TOKEN', '')
        self.from_number = os.environ.get('TWILIO_PHONE', '')
        self.enabled = bool(self.account_sid and self.auth_token and self.from_number)
        if self.enabled:
            logger.info(f'[SMS] Twilio configured: {self.from_number}')
        else:
            logger.info('[SMS] No Twilio credentials - SMS disabled')

    def send(self, to, message, pais='MX'):
        simulado = _simular('sms', to, message)
        if simulado:
            return simulado
        if not self.enabled:
            logger.info(f'[SMS] No configurado, no se envio a {to}: {message[:50]}...')
            return {'success': False, 'status': ESTADO_NO_CONFIGURADO, 'provider': 'twilio',
                    'error': 'SMS no configurado (faltan credenciales de Twilio)'}
        destino = normalizar_telefono(to, pais)
        if not destino:
            return {'success': False, 'status': ESTADO_FALLIDO, 'error': 'Telefono destino invalido'}

        try:
            from twilio.rest import Client
            client = Client(self.account_sid, self.auth_token)
            sms = client.messages.create(
                body=message,
                from_=self.from_number,
                to=destino
            )
            logger.info(f'[SMS] Sent to {destino}: {sms.sid}')
            return {'success': True, 'status': ESTADO_ENVIADO, 'sid': sms.sid}
        except Exception as e:
            logger.error(f'[SMS] Exception: {str(e)}')
            return {'success': False, 'status': ESTADO_FALLIDO, 'error': 'Error de notificacion'}


# ========================================
# NOTIFICATION TEMPLATES (MULTI-LANGUAGE)
# ========================================

# Las plantillas se arman desde los textos de cada idioma (textos_i18n_*.py):
# mismo diseno para los 12 idiomas, con lang/dir en el correo (arabe RTL).
_EVENTOS = {
    # evento: (color, color del titulo, filas [(etiqueta, variable, negrita)], boton, nota)
    'pedido_creado': ('#6366f1', '#111827',
                      [('destino', 'destino', True), ('costo', 'costo', True), ('pago', 'pago', False)],
                      False, True),
    'pedido_asignado_chofer': ('#059669', '#111827',
                               [('cliente', 'cliente', True), ('origen', 'origen', False),
                                ('destino', 'destino', True), ('bultos', 'bultos', False)],
                               True, False),
    'pedido_en_ruta': ('#2563eb', '#111827', [('chofer', 'chofer', True), ('destino', 'destino', False)],
                       True, False),
    'pedido_entregado': ('#059669', '#059669',
                         [('fecha_entrega', 'fecha_entrega', True), ('destino', 'destino', False)], False, True),
    'pedido_cancelado': ('#dc2626', '#dc2626', [], False, False),
    'pago_recibido': ('#059669', '#059669',
                      [('metodo', 'metodo', False), ('referencia', 'referencia', False), ('fecha', 'fecha', False)],
                      False, False),
}


def _llaves(texto):
    """Escapa llaves para str.format dejando solo las {variables} del evento."""
    return texto.replace('{', '{{').replace('}', '}}')


def _plantilla(evento, lang):
    from idiomas import t, direccion
    color, color_titulo, filas, boton, nota = _EVENTOS[evento]
    pre = 'notif.%s.' % evento
    # {pedido} y {monto_html} son marcadores del texto traducido: se cambian
    # por la variable con su formato antes de escapar el resto.
    intro = t(pre + 'intro', lang, pedido='\x00P\x00', monto_html='\x00M\x00')
    intro = _llaves(intro).replace('\x00P\x00', '<strong>#{pedido_id}</strong>').replace(
        '\x00M\x00', '<strong>{monto}</strong>')
    tabla = ''
    if filas:
        celdas = ''.join(
            '<tr><td style="padding:8px;color:#6b7280;">%s:</td><td style="padding:8px;%s">{%s}</td></tr>'
            % (_llaves(t('notif.l.' + etiqueta, lang)), 'font-weight:600;' if negrita else '', var)
            for etiqueta, var, negrita in filas)
        tabla = '<table style="width:100%;border-collapse:collapse;margin:16px 0;">' + celdas + '</table>'
    extra = ''
    if evento == 'pedido_cancelado':
        extra = '<p style="color:#6b7280;">%s: {razon}</p>' % _llaves(t('notif.l.razon', lang))
    if boton:
        extra += ('<a href="{tracking_url}" style="display:inline-block;background:%s;color:white;padding:12px 24px;'
                  'border-radius:6px;text-decoration:none;font-weight:600;">%s</a>'
                  % ('#2563eb' if evento == 'pedido_en_ruta' else '#6366f1', _llaves(t(pre + 'boton', lang))))
    if nota:
        extra += '<p style="color:#6b7280;font-size:13px;">%s</p>' % _llaves(t(pre + 'nota', lang))
    html = ('<div lang="%s" dir="%s" style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">'
            '<div style="background:%s;color:white;padding:20px;text-align:center;">'
            '<h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1></div>'
            '<div style="padding:24px;background:#fff;"><h2 style="color:%s;">%s</h2><p>%s</p>%s%s</div>'
            '<div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">'
            'Last Mile Delivery Platform &copy; 2026</div></div>'
            % (lang, direccion(lang), color, color_titulo, _llaves(t(pre + 'titulo', lang)), intro, tabla, extra))
    return {'email_subject': t(pre + 'asunto', lang, pedido_id='{pedido_id}', monto='{monto}'),
            'email_html': html,
            'sms': t(pre + 'sms', lang)}


def _construir_plantillas():
    from idiomas import IDIOMAS
    return {ev: {lang: _plantilla(ev, lang) for lang in IDIOMAS} for ev in _EVENTOS}


TEMPLATES_I18N = _construir_plantillas()

# Pais fiscal -> idioma (respaldo cuando la empresa no eligio idioma).
from idiomas import IDIOMA_DEL_PAIS as COUNTRY_LANG  # noqa: E402,F401  (se sigue exportando)

# Legacy templates fallback (Spanish only, for backward compatibility)
TEMPLATES = {}
for tk, langs in TEMPLATES_I18N.items():
    TEMPLATES[tk] = langs['es']


# ========================================
# MARCA DEL TENANT Y LINK DE SEGUIMIENTO
# ========================================
def _tenant_brand(emp_id):
    """Marca del tenant (whitelabel) para los correos; None si no tiene."""
    if not emp_id:
        return None
    try:
        from paneles import branding_for
        return branding_for(emp_id=emp_id)
    except Exception:
        return None


def _apply_brand(html, brand):
    """Aplica nombre comercial, logo, color y pie del tenant al correo."""
    if not brand:
        return html
    from html import escape as _esc
    nombre = _esc(brand.get('nombre') or 'Last Mile Delivery')
    cabecera = nombre
    if brand.get('logo_url', '').startswith('https://'):
        cabecera = (f'<img src="{_esc(brand["logo_url"])}" alt="{nombre}" '
                    f'style="max-height:40px;vertical-align:middle;margin-right:8px;">{nombre}')
    html = html.replace('>Last Mile Delivery</h1>', f'>{cabecera}</h1>')
    color = brand.get('color_primary') or '#6366f1'
    for c in ('#6366f1', '#059669', '#2563eb'):
        html = html.replace(f'background:{c};color:white', f'background:{color};color:white')
    pie = _esc(brand.get('footer_text') or f'{brand.get("nombre") or "Last Mile Delivery"}')
    html = html.replace('Last Mile Delivery Platform &copy; 2026', pie)
    return html


# ========================================
# NOTIFICATION SERVICE
# ========================================

# Plantillas dirigidas al cliente que pidio el envio.
CLIENT_TEMPLATES = ('pedido_creado', 'pedido_en_ruta', 'pedido_entregado', 'pedido_cancelado', 'pago_recibido')
# Plantillas que tambien se copian a admin/operacion del tenant.
EMPRESA_TEMPLATES = ('pedido_creado', 'pedido_entregado', 'pedido_cancelado', 'pago_recibido')
# Roles internos que reciben las copias del tenant (el docstring siempre dijo "admin").
ROLES_EMPRESA = ('admin', 'operacion')
MAX_COPIAS_EMPRESA = 3


def _wa_variables(template_key, folio, vars):
    """Variables para la plantilla de WhatsApp del evento.
    Todas las plantillas aprobadas usan el mismo esquema:
    {{1}} = folio del pedido, {{2}} = detalle del evento, {{3}} = enlace de rastreo."""
    detalle = {
        'pedido_creado': vars.get('destino'),
        'pedido_asignado_chofer': vars.get('destino'),
        'pedido_en_ruta': vars.get('chofer'),
        'pedido_entregado': vars.get('fecha_entrega'),
        'pedido_cancelado': vars.get('razon'),
        'pago_recibido': vars.get('monto'),
    }.get(template_key) or ''
    return {'1': str(folio), '2': str(detalle), '3': str(vars.get('tracking_url') or '')}


def _iter_resultados(results):
    """Recorre todos los resultados de canal (dicts) dentro de results."""
    if isinstance(results, dict):
        if 'status' in results and ('success' in results):
            yield results
            return
        for k, v in results.items():
            if k == 'estado':
                continue
            yield from _iter_resultados(v)
    elif isinstance(results, (list, tuple)):
        for v in results:
            yield from _iter_resultados(v)


def estado_agregado(results):
    """Estado real para la bitacora: ENVIADO / PARCIAL / FALLIDO /
    NO_CONFIGURADO / SIN_DESTINATARIO."""
    vistos = {}
    for r in _iter_resultados(results):
        st = r.get('status') or (ESTADO_ENVIADO if r.get('success') else ESTADO_FALLIDO)
        vistos[st] = vistos.get(st, 0) + 1
    if not vistos:
        return ESTADO_SIN_DESTINATARIO
    if set(vistos) == {ESTADO_SIMULADO}:
        return ESTADO_SIMULADO  # empresa de prueba: nada salio, todo quedo en la bitacora
    vistos.pop(ESTADO_SIMULADO, None)
    if not vistos:
        return ESTADO_SIMULADO
    enviados = vistos.get(ESTADO_ENVIADO, 0)
    fallidos = sum(n for st, n in vistos.items() if st not in (ESTADO_ENVIADO, ESTADO_NO_CONFIGURADO))
    if enviados and not fallidos and len(vistos) == 1:
        return ESTADO_ENVIADO
    if enviados:
        return 'PARCIAL'
    if fallidos:
        return ESTADO_FALLIDO
    return ESTADO_NO_CONFIGURADO


class NotificationService:
    def __init__(self):
        self.email = EmailService()
        self.sms = SMSService()
        try:
            from whatsapp_service import whatsapp_service
            self.whatsapp = whatsapp_service
        except Exception:
            self.whatsapp = None

    def _get_tenant_country(self, emp_id):
        if not emp_id:
            return 'MX'
        from db import query
        try:
            # El pais elegido en el alta manda; las empresas de antes (sin pais)
            # siguen con el de su configuracion fiscal, como siempre.
            rows = query("SELECT EMP_PAIS FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
            if rows and rows[0].get('EMP_PAIS'):
                return str(rows[0]['EMP_PAIS']).upper()
        except Exception:
            pass
        try:
            rows = query("SELECT TFC_COUNTRY_CODE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
            if rows and rows[0].get('TFC_COUNTRY_CODE'):
                return str(rows[0]['TFC_COUNTRY_CODE']).upper()
        except Exception:
            pass
        return 'MX'

    def _get_tenant_lang(self, emp_id):
        """Idioma de la empresa: el que eligio (EMP_IDIOMA) o el de su pais fiscal."""
        from idiomas import idioma_empresa
        return idioma_empresa(emp_id)

    def _idioma_cliente_final(self, pedido_data, cli_id, emp_id):
        return idioma_destinatario(pedido_data, cli_id, emp_id)

    def _idioma_cliente_final_impl(self, pedido_data, cli_id, emp_id):
        """Idioma del destinatario del pedido: el del cliente del catalogo, o el de
        su cuenta de cliente (mismo email), o el de la empresa."""
        import idiomas
        from db import query
        cli_id = cli_id or (pedido_data or {}).get('CLI_ID')
        if cli_id:
            f = query("SELECT CLI_IDIOMA FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [cli_id, emp_id])
            lang = idiomas.normalizar((f[0] if f else {}).get('CLI_IDIOMA'))
            if lang:
                return lang
        email = (pedido_data or {}).get('PED_CLIENTE_EMAIL')
        if email:
            try:
                f = query("SELECT USU_IDIOMA FROM USUARIOS WHERE USU_EMP_ID=? AND LOWER(USU_EMAIL)=LOWER(?) "
                          "AND USU_IDIOMA IS NOT NULL ORDER BY USU_ID LIMIT 1", [emp_id, email])
                lang = idiomas.normalizar((f[0] if f else {}).get('USU_IDIOMA'))
                if lang:
                    return lang
            except Exception:
                pass
        return idiomas.idioma_empresa(emp_id)

    def _idiomas_de_correos(self, emp_id, emails):
        """{email: idioma} de los usuarios de la empresa (para las copias internas)."""
        import idiomas
        from db import query
        out = {}
        for e in emails:
            try:
                f = query("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=? AND USU_EMAIL=? ORDER BY USU_ID LIMIT 1",
                          [emp_id, e])
                out[e] = idiomas.idioma_usuario(f[0]['USU_ID'], emp_id) if f else idiomas.idioma_empresa(emp_id)
            except Exception:
                out[e] = idiomas.idioma_empresa(emp_id)
        return out

    def get_empresa_contacts(self, emp_id):
        """Email y telefono de admin/operacion del tenant (nunca choferes ni
        clientes): admin primero, luego operacion."""
        from db import query
        contacts = {'emails': [], 'phones': []}
        try:
            users = query(
                "SELECT USU_EMAIL, USU_TELEFONO, USU_ROL FROM USUARIOS WHERE USU_EMP_ID=? AND USU_ACTIVO='S' "
                "AND LOWER(COALESCE(USU_ROL,'')) IN ('admin','operacion') ORDER BY USU_ID",
                [emp_id])
            users = sorted(users or [], key=lambda u: 0 if str(u.get('USU_ROL') or '').lower() == 'admin' else 1)
            for u in users:
                if u.get('USU_EMAIL') and '@' in str(u['USU_EMAIL']) and u['USU_EMAIL'] not in contacts['emails']:
                    contacts['emails'].append(u['USU_EMAIL'])
                if u.get('USU_TELEFONO') and len(str(u['USU_TELEFONO'])) >= 10:
                    contacts['phones'].append(u['USU_TELEFONO'])
        except Exception:
            pass
        return contacts

    def get_chofer_contacts(self, chofer_id, emp_id=None):
        """Get chofer email and phone (solo del tenant indicado)."""
        from db import query
        if emp_id is None:
            return {'email': None, 'phone': None}
        try:
            ch = query("SELECT CHO_EMAIL, CHO_TELEFONO FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [chofer_id, emp_id])
            if ch:
                return {
                    'email': ch[0].get('CHO_EMAIL'),
                    'phone': ch[0].get('CHO_TELEFONO')
                }
        except Exception:
            pass
        return {'email': None, 'phone': None}

    def get_cliente_contacts(self, cli_id, emp_id=None):
        """Get client email and phone (solo del tenant indicado)."""
        from db import query
        if emp_id is None:
            return {'email': None, 'phone': None, 'name': None}
        try:
            cl = query("SELECT CLI_EMAIL, CLI_TELEFONO, CLI_CONTACTO FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [cli_id, emp_id])
            if cl:
                return {
                    'email': cl[0].get('CLI_EMAIL'),
                    'phone': cl[0].get('CLI_TELEFONO'),
                    'name': cl[0].get('CLI_CONTACTO')
                }
        except Exception:
            pass
        return {'email': None, 'phone': None, 'name': None}

    def get_destinatario_pedido(self, pedido_data, cli_id=None, emp_id=None):
        """Contacto del cliente final de un pedido. Primero el cliente del
        catalogo (CLI_ID); si no hay o le falta un dato, el email/telefono
        capturado en el propio pedido (los pedidos de la app traen
        PED_CLIENTE_EMAIL/TELEFONO sin CLI_ID)."""
        pedido_data = pedido_data or {}
        cli_id = cli_id or pedido_data.get('CLI_ID')
        dest = {'email': None, 'phone': None, 'name': None}
        if cli_id:
            dest.update({k: v for k, v in self.get_cliente_contacts(cli_id, emp_id).items() if v})
        if not dest.get('email') and pedido_data.get('PED_CLIENTE_EMAIL'):
            dest['email'] = pedido_data.get('PED_CLIENTE_EMAIL')
        if not dest.get('phone') and pedido_data.get('PED_CLIENTE_TELEFONO'):
            dest['phone'] = pedido_data.get('PED_CLIENTE_TELEFONO')
        if not dest.get('name'):
            dest['name'] = pedido_data.get('PED_CLIENTE_NOMBRE')
        return dest

    def _enviar_canales(self, template_key, template, vars, email, phone, pais, folio, brand=None, usar=None,
                        lang=None):
        """Envia por correo/SMS/WhatsApp. `brand`: marca del tenant (whitelabel) en el
        correo; `usar`: canales que el tenant dejo encendidos (por defecto todos);
        `lang`: idioma del destinatario (elige tambien la plantilla de WhatsApp)."""
        usar = usar or {}
        out = {'email': None, 'sms': None, 'whatsapp': None}
        if email and usar.get('email', True):
            subject = template['email_subject'].format(**vars)
            html = _apply_brand(template['email_html'].format(**vars), brand)
            out['email'] = self.email.send(email, subject, html)
        if phone:
            sms_text = template['sms'].format(**vars)
            if usar.get('sms', True):
                out['sms'] = self.sms.send(phone, sms_text, pais=pais)
            if self.whatsapp and usar.get('whatsapp', True):
                if hasattr(self.whatsapp, 'send_evento'):
                    out['whatsapp'] = self.whatsapp.send_evento(
                        phone, template_key, sms_text, _wa_variables(template_key, folio, vars), pais=pais,
                        idioma=lang)
                elif self.whatsapp.enabled:
                    out['whatsapp'] = self.whatsapp.send(phone, sms_text)
        return out

    def send(self, template_key, pedido_id, emp_id=None, chofer_id=None, cli_id=None, extra=None, lang=None):
        """Envia el aviso de la empresa emp_id (si es de prueba, todo queda SIMULADO)."""
        with _empresa_en_curso(emp_id):
            return self._send(template_key, pedido_id, emp_id=emp_id, chofer_id=chofer_id, cli_id=cli_id,
                              extra=extra, lang=lang)

    def _send(self, template_key, pedido_id, emp_id=None, chofer_id=None, cli_id=None, extra=None, lang=None):
        """Send notification using template. Returns dict with the real result per channel
        and recipient, plus 'estado' (ENVIADO/PARCIAL/FALLIDO/NO_CONFIGURADO/SIN_DESTINATARIO)."""
        # Idioma: si quien llama lo fija, ese para todos; si no, cada destinatario
        # recibe el suyo (cliente, chofer, admin), con el de la empresa de respaldo.
        lang_fijo = lang
        lang_templates = TEMPLATES_I18N.get(template_key)
        if not lang_templates:
            return {'success': False, 'error': f'Template {template_key} not found'}

        def plantilla(lang_dest):
            return lang_templates.get(lang_dest) or lang_templates.get('es')

        pais = self._get_tenant_country(emp_id)

        extra = extra or {}
        base_url = os.environ.get('BASE_URL', 'https://lastmile-platform.onrender.com')

        # Get pedido data for template variables
        # Todo se busca DENTRO del tenant: sin emp_id no se toca ningun pedido,
        # cliente ni chofer (antes un admin podia mandar correos/SMS a clientes
        # de otro tenant con datos de pedidos ajenos).
        pedido_data = {}
        if pedido_id and emp_id is not None:
            from db import query
            try:
                p = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [pedido_id, emp_id])
                if p:
                    pedido_data = p[0]
            except Exception:
                pass
        if pedido_id and not pedido_data:
            return {'success': False, 'error': 'Pedido no encontrado'}
        tracking_url = f"{base_url}/tracking"
        if pedido_data:
            try:
                from tracking_tokens import ensure_tracking_token
                tok = ensure_tracking_token(emp_id, pedido_id)
                if tok:
                    tracking_url = f"{base_url}/tracking?token={tok}"
            except Exception as e:
                print(f'[NOTIF] tracking token error: {e}')

        # Build template vars
        vars = {
            # Al destinatario se le muestra el numero de pedido (PED_NUMERO), no el id interno.
            'pedido_id': pedido_data.get('PED_NUMERO') or pedido_id,
            'destino': pedido_data.get('PED_DESTINO_DIR', extra.get('destino', 'N/A')),
            'origen': pedido_data.get('PED_ORIGEN_DIR', extra.get('origen', 'N/A')),
            'costo': _costo_texto(emp_id, pedido_data),
            'pago': pedido_data.get('PED_FORMA_PAGO', 'N/A'),
            'cliente': pedido_data.get('PED_CLIENTE_NOMBRE', extra.get('cliente', 'N/A')),
            'chofer': extra.get('chofer', 'N/A'),
            'bultos': pedido_data.get('PED_BULTOS', 1),
            'fecha_entrega': extra.get('fecha_entrega', 'N/A'),
            'razon': extra.get('razon', 'N/A'),
            'monto': extra.get('monto', 'N/A'),
            'metodo': extra.get('metodo', 'N/A'),
            'referencia': extra.get('referencia', 'N/A'),
            'fecha': extra.get('fecha', 'N/A'),
            'tracking_url': tracking_url,
        }
        folio = pedido_data.get('PED_NUMERO') or pedido_id
        brand = _tenant_brand(emp_id)

        def vars_en(lang_dest):
            """Los datos no se traducen; las palabras que pone el sistema, si."""
            from idiomas import t
            v = dict(vars)
            if '?token=' in str(v.get('tracking_url') or '') and lang_dest:
                v['tracking_url'] = f"{v['tracking_url']}&lang={lang_dest}"
            forma = str(v.get('pago') or '').upper()
            if forma and forma != 'N/A':
                trad = t('notif.forma.' + forma, lang_dest)
                if trad != 'notif.forma.' + forma:
                    v['pago'] = trad
            if extra.get('razon') == 'Sin especificar':
                v['razon'] = t('notif.sin_especificar', lang_dest)
            if extra.get('chofer') == 'Chofer':
                v['chofer'] = t('notif.chofer', lang_dest)
            return v

        results = {'email': None, 'sms': None, 'whatsapp': None}

        # Preferencias del tenant (Config > Notificaciones): eventos y canales
        # apagados no se envian.
        try:
            from paneles import canal_activo, evento_activo
        except Exception:
            def canal_activo(_e, _c):
                return True

            def evento_activo(_e, _k):
                return True
        if not evento_activo(emp_id, template_key):
            return {'success': True, 'skipped': 'evento desactivado por el tenant', 'estado': 'DESACTIVADO'}
        usar = {'email': canal_activo(emp_id, 'email'), 'sms': canal_activo(emp_id, 'sms'),
                'whatsapp': canal_activo(emp_id, 'whatsapp')}
        usar_email = usar['email']

        # Cliente final: solo plantillas pensadas para el (antes tambien le
        # llegaba "Te asignaron el pedido" del chofer).
        if template_key in CLIENT_TEMPLATES:
            dest = self.get_destinatario_pedido(pedido_data, cli_id, emp_id)
            if dest.get('email') or dest.get('phone'):
                lang_dest = lang_fijo or self._idioma_cliente_final(pedido_data, cli_id, emp_id)
                canales = self._enviar_canales(template_key, plantilla(lang_dest), vars_en(lang_dest),
                                               dest.get('email'), dest.get('phone'), pais, folio, brand=brand,
                                               usar=usar, lang=lang_dest)
                results['cliente'] = canales
                results.update(canales)

        if chofer_id and template_key == 'pedido_asignado_chofer':
            contacts = self.get_chofer_contacts(chofer_id, emp_id)
            if contacts.get('email') or contacts.get('phone'):
                from idiomas import idioma_chofer
                lang_dest = lang_fijo or idioma_chofer(chofer_id, emp_id)
                canales = self._enviar_canales(template_key, plantilla(lang_dest), vars_en(lang_dest),
                                               contacts.get('email'), contacts.get('phone'), pais, folio,
                                               brand=brand, usar=usar, lang=lang_dest)
                results['chofer'] = canales
                results.update(canales)

        if emp_id and template_key in EMPRESA_TEMPLATES:
            contacts = self.get_empresa_contacts(emp_id)
            if usar_email and contacts['emails']:
                copias = contacts['emails'][:MAX_COPIAS_EMPRESA]
                idiomas_copias = {e: lang_fijo for e in copias} if lang_fijo else self._idiomas_de_correos(emp_id, copias)
                results['empresa'] = []
                for email in copias:
                    lang_dest = idiomas_copias.get(email) or 'es'
                    tpl, v = plantilla(lang_dest), vars_en(lang_dest)
                    results['empresa'].append(self.email.send(
                        email, tpl['email_subject'].format(**v), _apply_brand(tpl['email_html'].format(**v), brand)))

        results['estado'] = estado_agregado(results)

        # Log to DB
        self._log_notification(template_key, pedido_id, emp_id, results, extra)

        return results

    def _log_notification(self, template_key, pedido_id, emp_id, results, extra):
        """Log notification to database con el estado REAL del envio."""
        from db import execute
        try:
            estado = results.get('estado') or estado_agregado(results)
            execute(
                "INSERT INTO NOTIFICACIONES (EMP_ID, NOT_TIPO, NOT_MENSAJE, NOT_ESTADO, PED_ID, NOT_CREATED) "
                "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                [emp_id, template_key,
                 json.dumps({'template': template_key, 'pedido_id': pedido_id, 'results': str(results)})[:4000],
                 estado,
                 pedido_id]
            )
        except Exception:
            pass

    def send_custom(self, to_email=None, to_phone=None, subject=None, html=None, sms_text=None, whatsapp_text=None):
        """Send custom notification."""
        results = {'email': None, 'sms': None, 'whatsapp': None}
        if to_email and subject and html:
            results['email'] = self.email.send(to_email, subject, html)
        if to_phone and sms_text:
            results['sms'] = self.sms.send(to_phone, sms_text)
        if to_phone and (whatsapp_text or sms_text) and self.whatsapp and self.whatsapp.enabled:
            results['whatsapp'] = self.whatsapp.send(to_phone, whatsapp_text or sms_text)
        results['estado'] = estado_agregado(results)
        return results


# ========================================
# PUSH (Expo para apps nativas + Web Push para la PWA)
# ========================================

def _col(row, name):
    """Lee una columna sin importar mayusculas (SQLite conserva el nombre
    declarado; Postgres lo devuelve en mayusculas via _row_to_dict)."""
    if row is None:
        return None
    if name in row:
        return row[name]
    up, low = name.upper(), name.lower()
    return row.get(up, row.get(low))


def _send_expo_messages(tokens, title, body, data=None):
    """Envia mensajes a Expo Push API (best-effort, tokens ya validados)."""
    if _simular('push', list(tokens or []), title):
        return
    import requests
    messages = [{'to': t, 'title': title, 'body': body, 'data': data or {}, 'sound': 'default'} for t in tokens]
    requests.post(
        'https://exp.host/--/api/v2/push/send',
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
        json=messages,
        timeout=10
    )


def send_web_push_to_users(emp_id, usu_ids, title, body, url='/', data=None):
    """Web Push (PWA) a las suscripciones de esos usuarios del tenant.
    Usa VAPID_PRIVATE_KEY / VAPID_SUBJECT del entorno. Sin llaves no se finge
    nada: devuelve NO_CONFIGURADO. Borra suscripciones vencidas (404/410)."""
    usu_ids = [u for u in (usu_ids or []) if u]
    if emp_id and usu_ids:
        simulado = _simular('web_push', ['usu:%s' % u for u in usu_ids], title, emp_id=emp_id)
        if simulado:
            return dict(simulado, enviados=0)
    priv = os.environ.get('VAPID_PRIVATE_KEY', '').strip()
    subject = os.environ.get('VAPID_SUBJECT', 'mailto:admin@lastmile.app')
    if not priv:
        return {'success': False, 'status': ESTADO_NO_CONFIGURADO, 'enviados': 0}
    if not emp_id or not usu_ids:
        return {'success': False, 'status': ESTADO_SIN_DESTINATARIO, 'enviados': 0}
    try:
        from pywebpush import webpush, WebPushException
    except Exception:
        logger.warning('[WEB PUSH] pywebpush no instalado')
        return {'success': False, 'status': ESTADO_NO_CONFIGURADO, 'enviados': 0}
    from db import query, execute
    placeholders = ','.join('?' * len(usu_ids))
    try:
        subs = query(
            f"SELECT endpoint, p256dh, auth FROM PUSH_SUBSCRIPTIONS WHERE emp_id=? AND user_id IN ({placeholders})",
            [emp_id] + [str(u) for u in usu_ids])
    except Exception:
        subs = []
    if not subs:
        return {'success': False, 'status': ESTADO_SIN_DESTINATARIO, 'enviados': 0}
    payload = json.dumps({'title': title, 'body': body, 'url': url, 'data': data or {}})
    enviados, fallidos = 0, 0
    for sub in subs:
        endpoint = _col(sub, 'endpoint')
        try:
            webpush(subscription_info={'endpoint': endpoint,
                                       'keys': {'p256dh': _col(sub, 'p256dh'), 'auth': _col(sub, 'auth')}},
                    data=payload, vapid_private_key=priv, vapid_claims={'sub': subject}, timeout=10)
            enviados += 1
        except WebPushException as e:
            fallidos += 1
            code = getattr(getattr(e, 'response', None), 'status_code', None)
            if code in (404, 410):
                try:
                    execute("DELETE FROM PUSH_SUBSCRIPTIONS WHERE endpoint=?", [endpoint])
                except Exception:
                    pass
        except Exception as e:
            fallidos += 1
            logger.warning(f'[WEB PUSH] Error: {e}')
    status = ESTADO_ENVIADO if enviados and not fallidos else ('PARCIAL' if enviados else ESTADO_FALLIDO)
    return {'success': bool(enviados), 'status': status, 'enviados': enviados, 'fallidos': fallidos}


def _mobile_tokens_de_usuarios(emp_id, usu_ids):
    """Tokens Expo de esos usuarios en las dos fuentes (apps nativas y panel)."""
    from db import query
    usu_ids = [u for u in (usu_ids or []) if u]
    if not usu_ids:
        return []
    placeholders = ','.join('?' * len(usu_ids))
    tokens = []
    try:
        rows = query(
            f"SELECT push_token FROM MOBILE_PUSH_TOKENS WHERE emp_id=? AND usu_id IN ({placeholders}) "
            "AND push_token IS NOT NULL", [emp_id] + usu_ids)
        tokens += [_col(r, 'push_token') for r in rows if _col(r, 'push_token')]
    except Exception:
        pass  # tabla puede no existir aun
    try:
        rows = query(
            f"SELECT DISP_TOKEN FROM NOTIF_DISPOSITIVOS WHERE USR_ID IN ({placeholders}) AND EMP_ID=? "
            "AND DISP_PLATAFORMA='EXPO' AND COALESCE(DISP_ACTIVO,'S')='S'", usu_ids + [emp_id])
        tokens += [r.get('DISP_TOKEN') for r in rows if r.get('DISP_TOKEN')]
    except Exception:
        pass
    return list(dict.fromkeys(tokens))


def textos_push(clave, lang, vars=None):
    """(titulo, cuerpo) de un push en el idioma de quien lo recibe."""
    from idiomas import t
    vars = vars or {}
    return t('push.%s.titulo' % clave, lang, **vars), t('push.%s.cuerpo' % clave, lang, **vars)


def _por_idioma(emp_id, usu_ids):
    """{idioma: [usu_id, ...]} segun el idioma de cada usuario."""
    from idiomas import idioma_usuario
    grupos = {}
    for u in usu_ids:
        grupos.setdefault(idioma_usuario(u, emp_id), []).append(u)
    return grupos


@_con_empresa
def send_push_to_chofer(cho_id, emp_id, title, body, data=None, clave=None, vars=None):
    """Envia una notificacion push (Expo Push API) a todos los dispositivos
    Expo registrados de un chofer, y Web Push a su PWA. Lee de:
    - NOTIF_DISPOSITIVOS (panel web, DISP_PLATAFORMA='EXPO')
    - MOBILE_PUSH_TOKENS (apps Expo nativas, registran por usu_id)
    - PUSH_SUBSCRIPTIONS (Web Push de la PWA)
    No falla el flujo que la llama si el envio no funciona -- es best-effort.
    Con `clave` (push.<clave>.titulo/cuerpo) el texto sale en el idioma del chofer."""
    if not cho_id:
        return
    try:
        from db import query
        if clave:
            from idiomas import idioma_chofer
            title, body = textos_push(clave, idioma_chofer(cho_id, emp_id), vars)
        rows = query(
            "SELECT DISP_TOKEN FROM NOTIF_DISPOSITIVOS WHERE CHO_ID=? AND EMP_ID=? AND DISP_PLATAFORMA='EXPO' AND DISP_ACTIVO='S'",
            [cho_id, emp_id]
        )
        tokens = [r['DISP_TOKEN'] for r in rows if r.get('DISP_TOKEN')]
        usu_id = None
        try:
            ch = query("SELECT CHO_USU_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id])
            usu_id = ch[0].get('CHO_USU_ID') if ch else None
        except Exception:
            usu_id = None
        if usu_id:
            tokens += _mobile_tokens_de_usuarios(emp_id, [usu_id])
            send_web_push_to_users(emp_id, [usu_id], title, body, '/panel-chofer.html', data)
        tokens = list(dict.fromkeys(tokens))  # dedupe preservando orden
        if not tokens:
            return
        _send_expo_messages(tokens, title, body, data)
    except Exception as e:
        logger.warning(f'[EXPO PUSH] Error enviando a chofer {cho_id}: {str(e)}')


@_con_empresa
def send_push_to_admins(emp_id, title, body, data=None, clave=None, vars=None):
    """Envia una notificacion push a todos los usuarios admin/operacion del
    tenant que tengan un dispositivo Expo registrado, en CUALQUIERA de las dos
    fuentes: NOTIF_DISPOSITIVOS (via USR_ID) o MOBILE_PUSH_TOKENS (apps nativas),
    y Web Push a sus suscripciones de la PWA. Best-effort.
    Con `clave` (push.<clave>.titulo/cuerpo) cada admin lo recibe en su idioma."""
    if not emp_id:
        return
    try:
        from db import query
        usuarios = query(
            "SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=? AND USU_ROL IN ('admin','operacion') AND USU_ACTIVO='S'",
            [emp_id]
        )
        usu_ids = [u['USU_ID'] for u in usuarios if u.get('USU_ID')]
        if not usu_ids:
            return
        _push_por_idioma(emp_id, usu_ids, title, body, data, '/panel-admin.html', clave, vars)
    except Exception as e:
        logger.warning(f'[EXPO PUSH] Error enviando a admins de emp {emp_id}: {str(e)}')


def _push_por_idioma(emp_id, usu_ids, title, body, data, url, clave=None, vars=None):
    """Web Push + Expo a `usu_ids`, cada grupo en su idioma si hay `clave`.
    Un mismo dispositivo (token) recibe UN solo aviso aunque lo compartan dos
    cuentas con idiomas distintos."""
    grupos = _por_idioma(emp_id, usu_ids) if clave else {None: usu_ids}
    vistos = set()
    for lang, ids in grupos.items():
        t_title, t_body = textos_push(clave, lang, vars) if clave else (title, body)
        send_web_push_to_users(emp_id, ids, t_title, t_body, url, data)
        tokens = [tk for tk in _mobile_tokens_de_usuarios(emp_id, ids) if tk not in vistos]
        vistos.update(tokens)
        if tokens:
            _send_expo_messages(tokens, t_title, t_body, data)


def usuarios_cliente_del_pedido(emp_id, ped_id):
    """USU_ID de la(s) cuenta(s) cliente duenas de un pedido: la cuenta cuyo
    email es PED_CLIENTE_EMAIL, o la del cliente del catalogo (CLI_ID).
    Nunca todos los clientes del tenant."""
    from db import query
    if not emp_id or not ped_id:
        return []
    ped = query("SELECT CLI_ID, PED_CLIENTE_EMAIL FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not ped:
        return []
    emails = set()
    if ped[0].get('PED_CLIENTE_EMAIL'):
        emails.add(str(ped[0]['PED_CLIENTE_EMAIL']).strip().lower())
    if ped[0].get('CLI_ID'):
        try:
            cli = query("SELECT CLI_EMAIL FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [ped[0]['CLI_ID'], emp_id])
            if cli and cli[0].get('CLI_EMAIL'):
                emails.add(str(cli[0]['CLI_EMAIL']).strip().lower())
        except Exception:
            pass
    emails.discard('')
    if not emails:
        return []
    placeholders = ','.join('?' * len(emails))
    rows = query(
        "SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=? AND LOWER(COALESCE(USU_ROL,''))='cliente' "
        f"AND COALESCE(USU_ACTIVO,'S')='S' AND LOWER(COALESCE(USU_EMAIL,'')) IN ({placeholders})",
        [emp_id] + sorted(emails))
    return [r['USU_ID'] for r in rows if r.get('USU_ID')]


@_con_empresa
def send_push_to_clientes(emp_id, title, body, ped_id=None, clave=None, vars=None):
    """Push (Expo + Web Push) SOLO al cliente dueno del pedido (email del
    pedido o su CLI_ID). Antes llegaba a todos los clientes del tenant y a
    cualquiera que se registrara con role='cliente' en el body.
    El payload incluye ped_id, cho_id y type (estado actual del pedido).
    Sin ped_id no se envia nada. Best-effort."""
    if not emp_id or not ped_id:
        return
    try:
        from db import query
        cho_id = None
        tipo = 'pedido'
        ped = query("SELECT CHO_ID, PED_ESTADO FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        if ped:
            cho_id = ped[0].get('CHO_ID')
            estado = str(ped[0].get('PED_ESTADO') or '').lower()
            tipo = f'pedido_{estado}' if estado else 'pedido'
        usu_ids = usuarios_cliente_del_pedido(emp_id, ped_id)
        if not usu_ids:
            return
        data = {'ped_id': ped_id, 'cho_id': cho_id, 'type': tipo}
        # Con `clave` cada cliente lo recibe en su idioma.
        _push_por_idioma(emp_id, usu_ids, title, body, data, '/panel-cliente.html', clave, vars)
    except Exception as e:
        logger.warning(f'[EXPO PUSH] Error enviando al cliente del pedido {ped_id}: {str(e)}')


send_push_to_cliente_del_pedido = send_push_to_clientes


# Singleton
notification_service = NotificationService()

# Alias que importan el alta (verificación de correo), el reenvío de
# verificación y la recuperación de contraseña: antes no existía, el import
# tronaba dentro de un try/except y esos correos nunca salían.
email_service = notification_service.email


def idioma_destinatario(pedido_data, cli_id, emp_id):
    """Idioma del destinatario de un pedido (avisos y pagina de seguimiento)."""
    return NotificationService._idioma_cliente_final_impl(None, pedido_data, cli_id, emp_id)
