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

# Lada internacional por pais del tenant (para pasar telefonos a E.164).
LADA_PAIS = {
    'MX': '52', 'CO': '57', 'AR': '54', 'CL': '56', 'PE': '51',
    'UY': '598', 'BR': '55', 'EC': '593', 'US': '1',
}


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

TEMPLATES_I18N = {
    'pedido_creado': {
        'es': {
            'email_subject': 'Pedido #{pedido_id} recibido',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#6366f1;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Pedido confirmado</h2>
                    <p>Tu pedido <strong>#{pedido_id}</strong> ha sido recibido exitosamente.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;font-weight:600;">{destino}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Costo:</td><td style="padding:8px;font-weight:600;">{costo}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Forma de pago:</td><td style="padding:8px;">{pago}</td></tr>
                    </table>
                    <p style="color:#6b7280;font-size:13px;">Podras dar seguimiento desde tu portal de cliente.</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Tu pedido #{pedido_id} fue recibido. Destino: {destino}. Costo: {costo}.'
        },
        'en': {
            'email_subject': 'Order #{pedido_id} received',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#6366f1;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Order confirmed</h2>
                    <p>Your order <strong>#{pedido_id}</strong> has been received successfully.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Destination:</td><td style="padding:8px;font-weight:600;">{destino}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Cost:</td><td style="padding:8px;font-weight:600;">{costo}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Payment method:</td><td style="padding:8px;">{pago}</td></tr>
                    </table>
                    <p style="color:#6b7280;font-size:13px;">You can track your order from your client portal.</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Your order #{pedido_id} was received. Destination: {destino}. Cost: {costo}.'
        },
        'pt': {
            'email_subject': 'Pedido #{pedido_id} recebido',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#6366f1;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Pedido confirmado</h2>
                    <p>Seu pedido <strong>#{pedido_id}</strong> foi recebido com sucesso.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;font-weight:600;">{destino}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Custo:</td><td style="padding:8px;font-weight:600;">{costo}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Forma de pagamento:</td><td style="padding:8px;">{pago}</td></tr>
                    </table>
                    <p style="color:#6b7280;font-size:13px;">Voce pode acompanhar pelo portal do cliente.</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Seu pedido #{pedido_id} foi recebido. Destino: {destino}. Custo: {costo}.'
        }
    },
    'pedido_asignado_chofer': {
        'es': {
            'email_subject': 'Te asignaron el pedido #{pedido_id}',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Nuevo pedido asignado</h2>
                    <p>Se te ha asignado el pedido <strong>#{pedido_id}</strong>.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Cliente:</td><td style="padding:8px;font-weight:600;">{cliente}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Origen:</td><td style="padding:8px;">{origen}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;font-weight:600;">{destino}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Bultos:</td><td style="padding:8px;">{bultos}</td></tr>
                    </table>
                    <a href="{tracking_url}" style="display:inline-block;background:#6366f1;color:white;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600;">Ver detalles</a>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Te asignaron pedido #{pedido_id}. Cliente: {cliente}. Destino: {destino}. Abre la app para ver detalles.'
        },
        'en': {
            'email_subject': 'Order #{pedido_id} assigned to you',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">New order assigned</h2>
                    <p>Order <strong>#{pedido_id}</strong> has been assigned to you.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Client:</td><td style="padding:8px;font-weight:600;">{cliente}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Origin:</td><td style="padding:8px;">{origen}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destination:</td><td style="padding:8px;font-weight:600;">{destino}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Packages:</td><td style="padding:8px;">{bultos}</td></tr>
                    </table>
                    <a href="{tracking_url}" style="display:inline-block;background:#6366f1;color:white;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600;">View details</a>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Order #{pedido_id} assigned to you. Client: {cliente}. Destination: {destino}. Open the app for details.'
        },
        'pt': {
            'email_subject': 'Pedido #{pedido_id} atribuido a voce',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Novo pedido atribuido</h2>
                    <p>O pedido <strong>#{pedido_id}</strong> foi atribuido a voce.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Cliente:</td><td style="padding:8px;font-weight:600;">{cliente}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Origem:</td><td style="padding:8px;">{origen}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;font-weight:600;">{destino}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Pacotes:</td><td style="padding:8px;">{bultos}</td></tr>
                    </table>
                    <a href="{tracking_url}" style="display:inline-block;background:#6366f1;color:white;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600;">Ver detalhes</a>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Pedido #{pedido_id} atribuido a voce. Cliente: {cliente}. Destino: {destino}. Abra o app para detalhes.'
        }
    },
    'pedido_en_ruta': {
        'es': {
            'email_subject': 'Pedido #{pedido_id} en camino',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#2563eb;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Tu pedido va en camino</h2>
                    <p>El pedido <strong>#{pedido_id}</strong> esta en ruta de entrega.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Chofer:</td><td style="padding:8px;font-weight:600;">{chofer}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;">{destino}</td></tr>
                    </table>
                    <a href="{tracking_url}" style="display:inline-block;background:#2563eb;color:white;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600;">Rastrear pedido</a>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Tu pedido #{pedido_id} va en camino. Chofer: {chofer}. Rastrea en: {tracking_url}'
        },
        'en': {
            'email_subject': 'Order #{pedido_id} on the way',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#2563eb;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Your order is on the way</h2>
                    <p>Order <strong>#{pedido_id}</strong> is on its delivery route.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Driver:</td><td style="padding:8px;font-weight:600;">{chofer}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destination:</td><td style="padding:8px;">{destino}</td></tr>
                    </table>
                    <a href="{tracking_url}" style="display:inline-block;background:#2563eb;color:white;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600;">Track order</a>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Your order #{pedido_id} is on the way. Driver: {chofer}. Track at: {tracking_url}'
        },
        'pt': {
            'email_subject': 'Pedido #{pedido_id} a caminho',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#2563eb;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#111827;">Seu pedido esta a caminho</h2>
                    <p>O pedido <strong>#{pedido_id}</strong> esta em rota de entrega.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Motorista:</td><td style="padding:8px;font-weight:600;">{chofer}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;">{destino}</td></tr>
                    </table>
                    <a href="{tracking_url}" style="display:inline-block;background:#2563eb;color:white;padding:12px 24px;border-radius:6px;text-decoration:none;font-weight:600;">Rastrear pedido</a>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Seu pedido #{pedido_id} esta a caminho. Motorista: {chofer}. Rastreie em: {tracking_url}'
        }
    },
    'pedido_entregado': {
        'es': {
            'email_subject': 'Pedido #{pedido_id} entregado',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#059669;">Entrega completada</h2>
                    <p>El pedido <strong>#{pedido_id}</strong> fue entregado exitosamente.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Fecha entrega:</td><td style="padding:8px;font-weight:600;">{fecha_entrega}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;">{destino}</td></tr>
                    </table>
                    <p style="color:#6b7280;font-size:13px;">Gracias por confiar en Last Mile Delivery.</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Tu pedido #{pedido_id} fue entregado. Gracias por tu compra.'
        },
        'en': {
            'email_subject': 'Order #{pedido_id} delivered',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#059669;">Delivery completed</h2>
                    <p>Order <strong>#{pedido_id}</strong> has been delivered successfully.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Delivery date:</td><td style="padding:8px;font-weight:600;">{fecha_entrega}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destination:</td><td style="padding:8px;">{destino}</td></tr>
                    </table>
                    <p style="color:#6b7280;font-size:13px;">Thank you for choosing Last Mile Delivery.</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Your order #{pedido_id} has been delivered. Thank you for your purchase.'
        },
        'pt': {
            'email_subject': 'Pedido #{pedido_id} entregue',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#059669;">Entrega concluida</h2>
                    <p>O pedido <strong>#{pedido_id}</strong> foi entregue com sucesso.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Data de entrega:</td><td style="padding:8px;font-weight:600;">{fecha_entrega}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Destino:</td><td style="padding:8px;">{destino}</td></tr>
                    </table>
                    <p style="color:#6b7280;font-size:13px;">Obrigado por escolher o Last Mile Delivery.</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Seu pedido #{pedido_id} foi entregue. Obrigado pela sua compra.'
        }
    },
    'pedido_cancelado': {
        'es': {
            'email_subject': 'Pedido #{pedido_id} cancelado',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#dc2626;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#dc2626;">Pedido cancelado</h2>
                    <p>El pedido <strong>#{pedido_id}</strong> ha sido cancelado.</p>
                    <p style="color:#6b7280;">Razon: {razon}</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Tu pedido #{pedido_id} fue cancelado. Razon: {razon}'
        },
        'en': {
            'email_subject': 'Order #{pedido_id} cancelled',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#dc2626;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#dc2626;">Order cancelled</h2>
                    <p>Order <strong>#{pedido_id}</strong> has been cancelled.</p>
                    <p style="color:#6b7280;">Reason: {razon}</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Your order #{pedido_id} has been cancelled. Reason: {razon}'
        },
        'pt': {
            'email_subject': 'Pedido #{pedido_id} cancelado',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#dc2626;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#dc2626;">Pedido cancelado</h2>
                    <p>O pedido <strong>#{pedido_id}</strong> foi cancelado.</p>
                    <p style="color:#6b7280;">Motivo: {razon}</p>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Seu pedido #{pedido_id} foi cancelado. Motivo: {razon}'
        }
    },
    'pago_recibido': {
        'es': {
            'email_subject': 'Pago de ${monto} recibido',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#059669;">Pago confirmado</h2>
                    <p>Recibimos tu pago de <strong>{monto}</strong>.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Metodo:</td><td style="padding:8px;">{metodo}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Referencia:</td><td style="padding:8px;">{referencia}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Fecha:</td><td style="padding:8px;">{fecha}</td></tr>
                    </table>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Pago de {monto} recibido via {metodo}. Ref: {referencia}.'
        },
        'en': {
            'email_subject': 'Payment of ${monto} received',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#059669;">Payment confirmed</h2>
                    <p>We received your payment of <strong>{monto}</strong>.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Method:</td><td style="padding:8px;">{metodo}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Reference:</td><td style="padding:8px;">{referencia}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Date:</td><td style="padding:8px;">{fecha}</td></tr>
                    </table>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Payment of {monto} received via {metodo}. Ref: {referencia}.'
        },
        'pt': {
            'email_subject': 'Pagamento de ${monto} recebido',
            'email_html': '''
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;">
                <div style="background:#059669;color:white;padding:20px;text-align:center;">
                    <h1 style="margin:0;font-size:20px;">Last Mile Delivery</h1>
                </div>
                <div style="padding:24px;background:#fff;">
                    <h2 style="color:#059669;">Pagamento confirmado</h2>
                    <p>Recebemos seu pagamento de <strong>{monto}</strong>.</p>
                    <table style="width:100%;border-collapse:collapse;margin:16px 0;">
                        <tr><td style="padding:8px;color:#6b7280;">Metodo:</td><td style="padding:8px;">{metodo}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Referencia:</td><td style="padding:8px;">{referencia}</td></tr>
                        <tr><td style="padding:8px;color:#6b7280;">Data:</td><td style="padding:8px;">{fecha}</td></tr>
                    </table>
                </div>
                <div style="padding:16px;background:#f8f9fc;text-align:center;color:#9ca3af;font-size:11px;">
                    Last Mile Delivery Platform &copy; 2026
                </div>
            </div>
            ''',
            'sms': 'Last Mile: Pagamento de {monto} recebido via {metodo}. Ref: {referencia}.'
        }
    }
}

# Language detection from country code
COUNTRY_LANG = {
    'MX': 'es', 'CO': 'es', 'AR': 'es', 'CL': 'es', 'PE': 'es', 'UY': 'es',
    'BR': 'pt',
    'EC': 'es',
}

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
            rows = query("SELECT TFC_COUNTRY_CODE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
            if rows and rows[0].get('TFC_COUNTRY_CODE'):
                return str(rows[0]['TFC_COUNTRY_CODE']).upper()
        except Exception:
            pass
        return 'MX'

    def _get_tenant_lang(self, emp_id):
        """Detect language from tenant's fiscal country config."""
        return COUNTRY_LANG.get(self._get_tenant_country(emp_id), 'es')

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

    def _enviar_canales(self, template_key, template, vars, email, phone, pais, folio, brand=None, usar=None):
        """Envia por correo/SMS/WhatsApp. `brand`: marca del tenant (whitelabel) en el
        correo; `usar`: canales que el tenant dejo encendidos (por defecto todos)."""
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
                        phone, template_key, sms_text, _wa_variables(template_key, folio, vars), pais=pais)
                elif self.whatsapp.enabled:
                    out['whatsapp'] = self.whatsapp.send(phone, sms_text)
        return out

    def send(self, template_key, pedido_id, emp_id=None, chofer_id=None, cli_id=None, extra=None, lang=None):
        """Send notification using template. Returns dict with the real result per channel
        and recipient, plus 'estado' (ENVIADO/PARCIAL/FALLIDO/NO_CONFIGURADO/SIN_DESTINATARIO)."""
        if not lang and emp_id:
            lang = self._get_tenant_lang(emp_id)
        if not lang:
            lang = 'es'
        lang_templates = TEMPLATES_I18N.get(template_key)
        if not lang_templates:
            return {'success': False, 'error': f'Template {template_key} not found'}
        template = lang_templates.get(lang) or lang_templates.get('es')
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
            'costo': f"${float(pedido_data.get('PED_COSTO_TOTAL', 0) or 0):,.2f}",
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
                canales = self._enviar_canales(template_key, template, vars, dest.get('email'),
                                               dest.get('phone'), pais, folio, brand=brand, usar=usar)
                results['cliente'] = canales
                results.update(canales)

        if chofer_id and template_key == 'pedido_asignado_chofer':
            contacts = self.get_chofer_contacts(chofer_id, emp_id)
            if contacts.get('email') or contacts.get('phone'):
                canales = self._enviar_canales(template_key, template, vars, contacts.get('email'),
                                               contacts.get('phone'), pais, folio, brand=brand, usar=usar)
                results['chofer'] = canales
                results.update(canales)

        if emp_id and template_key in EMPRESA_TEMPLATES:
            contacts = self.get_empresa_contacts(emp_id)
            if usar_email and contacts['emails']:
                subject = template['email_subject'].format(**vars)
                html = _apply_brand(template['email_html'].format(**vars), brand)
                results['empresa'] = [self.email.send(email, subject, html)
                                      for email in contacts['emails'][:MAX_COPIAS_EMPRESA]]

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


def send_push_to_chofer(cho_id, emp_id, title, body, data=None):
    """Envia una notificacion push (Expo Push API) a todos los dispositivos
    Expo registrados de un chofer, y Web Push a su PWA. Lee de:
    - NOTIF_DISPOSITIVOS (panel web, DISP_PLATAFORMA='EXPO')
    - MOBILE_PUSH_TOKENS (apps Expo nativas, registran por usu_id)
    - PUSH_SUBSCRIPTIONS (Web Push de la PWA)
    No falla el flujo que la llama si el envio no funciona -- es best-effort."""
    if not cho_id:
        return
    try:
        from db import query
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


def send_push_to_admins(emp_id, title, body, data=None):
    """Envia una notificacion push a todos los usuarios admin/operacion del
    tenant que tengan un dispositivo Expo registrado, en CUALQUIERA de las dos
    fuentes: NOTIF_DISPOSITIVOS (via USR_ID) o MOBILE_PUSH_TOKENS (apps nativas),
    y Web Push a sus suscripciones de la PWA. Best-effort."""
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
        send_web_push_to_users(emp_id, usu_ids, title, body, '/panel-admin.html', data)
        tokens = _mobile_tokens_de_usuarios(emp_id, usu_ids)
        if not tokens:
            return
        _send_expo_messages(tokens, title, body, data)
    except Exception as e:
        logger.warning(f'[EXPO PUSH] Error enviando a admins de emp {emp_id}: {str(e)}')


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


def send_push_to_clientes(emp_id, title, body, ped_id=None):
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
        send_web_push_to_users(emp_id, usu_ids, title, body, '/panel-cliente.html', data)
        tokens = _mobile_tokens_de_usuarios(emp_id, usu_ids)
        if not tokens:
            return
        _send_expo_messages(tokens, title, body, data)
    except Exception as e:
        logger.warning(f'[EXPO PUSH] Error enviando al cliente del pedido {ped_id}: {str(e)}')


send_push_to_cliente_del_pedido = send_push_to_clientes


# Singleton
notification_service = NotificationService()

# Alias que importan el alta (verificación de correo), el reenvío de
# verificación y la recuperación de contraseña: antes no existía, el import
# tronaba dentro de un try/except y esos correos nunca salían.
email_service = notification_service.email
