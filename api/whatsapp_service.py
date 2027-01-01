"""
LAST MILE DELIVERY - WhatsApp Business API Service
Uses Twilio WhatsApp channel (same SDK as SMS, different sending endpoint).

Reglas de WhatsApp Business que respeta este servicio:
- Fuera de la ventana de 24 h (desde el ultimo mensaje que el usuario nos
  mando) solo se pueden enviar PLANTILLAS aprobadas por Meta. En Twilio cada
  plantilla tiene un Content SID (HX...). Se configuran por evento con
  variables de entorno TWILIO_WA_TEMPLATE_<EVENTO> (p. ej.
  TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA=HX...).
- Texto libre solo dentro de la ventana de 24 h. La ventana se abre cuando
  llega un mensaje entrante al webhook (/api/whatsapp/webhook), que registra
  el numero en WHATSAPP_VENTANA.
- Sin credenciales NO se finge un envio: se responde NO_CONFIGURADO.
"""

import json
import logging
import os
from datetime import datetime, timedelta

logger = logging.getLogger('lastmile.whatsapp')

ESTADO_ENVIADO = 'ENVIADO'
ESTADO_FALLIDO = 'FALLIDO'
ESTADO_NO_CONFIGURADO = 'NO_CONFIGURADO'
ESTADO_FUERA_DE_VENTANA = 'FUERA_DE_VENTANA'

VENTANA_HORAS = 24


def _normalizar(tel, pais='MX'):
    from notification_service import normalizar_telefono
    return normalizar_telefono(tel, pais)


def template_sid_para(evento, idioma=None):
    """Content SID de la plantilla aprobada para un evento (o '').

    Meta aprueba cada plantilla por idioma: primero se busca la del idioma del
    destinatario (TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA_EN), y si no hay, la general
    (TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA)."""
    if not evento:
        return ''
    base = f'TWILIO_WA_TEMPLATE_{str(evento).upper()}'
    if idioma:
        sid = os.environ.get(f'{base}_{str(idioma).upper()}', '').strip()
        if sid:
            return sid
    return os.environ.get(base, '').strip()


def registrar_mensaje_entrante(telefono, pais='MX'):
    """Abre/renueva la ventana de 24 h para un numero que nos escribio."""
    tel = _normalizar(telefono, pais)
    if not tel:
        return False
    try:
        from db import execute
        ahora = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        n = execute("UPDATE WHATSAPP_VENTANA SET WAV_ULTIMO_ENTRANTE=? WHERE WAV_TELEFONO=?", [ahora, tel])
        if not n:
            execute("INSERT INTO WHATSAPP_VENTANA (WAV_TELEFONO, WAV_ULTIMO_ENTRANTE) VALUES (?, ?)", [tel, ahora])
        return True
    except Exception as e:
        logger.warning(f'[WHATSAPP] No se pudo registrar la ventana de {tel}: {e}')
        return False


def dentro_de_ventana(telefono, pais='MX'):
    """True si el numero nos escribio en las ultimas 24 h."""
    tel = _normalizar(telefono, pais)
    if not tel:
        return False
    try:
        from db import query
        rows = query("SELECT WAV_ULTIMO_ENTRANTE FROM WHATSAPP_VENTANA WHERE WAV_TELEFONO=?", [tel])
    except Exception:
        return False
    if not rows:
        return False
    valor = rows[0].get('WAV_ULTIMO_ENTRANTE')
    if not valor:
        return False
    if isinstance(valor, datetime):
        ultimo = valor.replace(tzinfo=None)
    else:
        try:
            ultimo = datetime.strptime(str(valor)[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            try:
                ultimo = datetime.fromisoformat(str(valor)[:19])
            except ValueError:
                return False
    return datetime.utcnow() - ultimo <= timedelta(hours=VENTANA_HORAS)


def _simular(destino, texto):
    """Empresa de prueba: el WhatsApp no sale; queda SIMULADO en la bitacora."""
    try:
        from datos_prueba import simular_aviso
        return simular_aviso('whatsapp', destino, texto)
    except Exception:
        return None


class WhatsAppService:
    """Send WhatsApp messages via Twilio WhatsApp Business API."""

    def __init__(self):
        self.account_sid = os.environ.get('TWILIO_ACCOUNT_SID', '')
        self.auth_token = os.environ.get('TWILIO_AUTH_TOKEN', '')
        self.from_number = os.environ.get('TWILIO_WHATSAPP_FROM', '')
        self.enabled = bool(self.account_sid and self.auth_token and self.from_number)
        if self.enabled:
            logger.info(f'[WHATSAPP] Twilio WhatsApp configured: {self.from_number}')
        else:
            logger.info('[WHATSAPP] No Twilio WhatsApp credentials - WhatsApp disabled')

    def _no_configurado(self):
        return {'success': False, 'status': ESTADO_NO_CONFIGURADO, 'provider': 'twilio_whatsapp',
                'error': 'WhatsApp no configurado (faltan credenciales de Twilio)'}

    def _from(self):
        return self.from_number if self.from_number.startswith('whatsapp:') else f'whatsapp:{self.from_number}'

    def _create(self, **kwargs):
        from twilio.rest import Client
        client = Client(self.account_sid, self.auth_token)
        return client.messages.create(from_=self._from(), **kwargs)

    def send(self, to, message, template_sid=None, template_vars=None, pais='MX'):
        """
        Send a WhatsApp message.

        Args:
            to: Recipient phone (se normaliza a E.164; +52 por defecto en MX)
            message: Plain text message (used when no template_sid)
            template_sid: Optional Twilio Content SID for pre-approved templates
            template_vars: Optional dict of template variables

        Returns:
            dict with 'success', 'status' and 'sid' or 'error'
        """
        simulado = _simular(to, message)
        if simulado:
            return simulado
        if not self.enabled:
            logger.info(f'[WHATSAPP] No configurado, no se envio a {to}')
            return self._no_configurado()

        destino = _normalizar(to, pais)
        if not destino:
            return {'success': False, 'status': ESTADO_FALLIDO, 'error': 'Telefono destino invalido'}

        try:
            if template_sid:
                # Plantilla aprobada (obligatoria fuera de la ventana de 24 h)
                msg = self._create(
                    content_sid=template_sid,
                    content_variables=json.dumps(template_vars) if template_vars else None,
                    to=f'whatsapp:{destino}',
                )
            else:
                # Texto libre (solo funciona dentro de la ventana de 24 h)
                msg = self._create(body=message, to=f'whatsapp:{destino}')
            logger.info(f'[WHATSAPP] Sent to {destino}: {msg.sid}')
            return {'success': True, 'status': ESTADO_ENVIADO, 'sid': msg.sid,
                    'twilio_status': getattr(msg, 'status', None)}
        except Exception as e:
            logger.error(f'[WHATSAPP] Exception sending to {destino}: {str(e)}')
            return {'success': False, 'status': ESTADO_FALLIDO, 'error': 'Error de WhatsApp'}

    def send_evento(self, to, evento, texto, variables=None, pais='MX', idioma=None):
        """Envia la notificacion de un evento por WhatsApp como permite Meta:
        con la plantilla aprobada del evento si esta configurada; si no hay
        plantilla, texto libre solo si el destinatario nos escribio en las
        ultimas 24 h. Fuera de la ventana y sin plantilla no se manda nada y
        se reporta FUERA_DE_VENTANA (no se finge el envio). `idioma`: el del
        destinatario; elige la plantilla aprobada en ese idioma y el texto libre
        ya llega traducido."""
        simulado = _simular(to, texto)
        if simulado:
            return dict(simulado, modo='simulado', idioma=idioma)
        if not self.enabled:
            return self._no_configurado()
        sid = template_sid_para(evento, idioma)
        if sid:
            res = self.send(to, texto, template_sid=sid, template_vars=variables or {}, pais=pais)
            res['modo'] = 'plantilla'
            res['idioma'] = idioma
            return res
        if dentro_de_ventana(to, pais):
            res = self.send(to, texto, pais=pais)
            res['modo'] = 'texto_libre'
            return res
        return {'success': False, 'status': ESTADO_FUERA_DE_VENTANA,
                'error': (f'Sin plantilla aprobada para {evento} (TWILIO_WA_TEMPLATE_{str(evento).upper()}) '
                          'y el destinatario no ha escrito en las ultimas 24 h')}

    def send_template(self, to, template_sid, language='es', variables=None, pais='MX'):
        """
        Send a pre-approved WhatsApp template message.
        Required for first contact or messages outside the 24h window.

        Args:
            to: Recipient phone (se normaliza a E.164)
            template_sid: Twilio Content SID for the template
            language: idioma de la plantilla (uno de los 12); el Content SID ya es
                el aprobado para ese idioma (ver template_sid_para)
            variables: Dict of template variables e.g. {"1": "Juan", "2": "PED-001"}
        """
        if not self.enabled:
            logger.info(f'[WHATSAPP] No configurado, plantilla no enviada a {to}: {template_sid}')
            return self._no_configurado()
        return self.send(to, '', template_sid=template_sid, template_vars=variables, pais=pais)

    def get_status(self):
        """Return service configuration status."""
        return {
            'enabled': self.enabled,
            'provider': 'twilio_whatsapp',
            'from_number': self.from_number if self.enabled else None,
            'has_credentials': bool(self.account_sid and self.auth_token),
            'plantillas': {ev: bool(template_sid_para(ev)) for ev in (
                'pedido_creado', 'pedido_asignado_chofer', 'pedido_en_ruta',
                'pedido_entregado', 'pedido_cancelado', 'pago_recibido')},
        }


# Singleton
whatsapp_service = WhatsAppService()
