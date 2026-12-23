"""
Last Mile Platform - AI Agent Service
Cascade: Rules → Groq x N accounts → Gemini → OpenAI → Fallback
"""
import os
import json
import time
import re
import hashlib
from datetime import datetime, timedelta  # noqa: F401
from dotenv import load_dotenv
try:
    import requests as _requests
except ImportError:
    _requests = None

# Load .env from same directory
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

# ============================================================
# CONFIGURATION - Groq Multi-Account Cascade
# ============================================================
# Support multiple keys: comma-separated in .env
# Each key = 14,400 req/day + 30 RPM + 6,000 TPM
_groq_keys_raw = os.environ.get('GROQ_API_KEYS', '')
if not _groq_keys_raw:
    _groq_keys_raw = os.environ.get('GROQ_API_KEY', '')

GROQ_KEYS = [k.strip() for k in _groq_keys_raw.split(',') if k.strip()]
GROQ_BASE_URL = 'https://api.groq.com/openai/v1'
GROQ_MODEL = 'llama-3.1-8b-instant'  # Free, fast

# Track which key to use next and error counts
_groq_key_index = 0
_groq_key_errors = {}  # key -> consecutive error count

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', '')

# Simple in-memory cache (production: use Redis)
_cache = {}
CACHE_TTL = 300  # 5 minutes

# ============================================================
# RESPONSE CACHE
# ============================================================


def cache_get(key):
    if key in _cache:
        val, ts = _cache[key]
        if time.time() - ts < CACHE_TTL:
            return val
        del _cache[key]
    return None


def cache_set(key, val):
    _cache[key] = (val, time.time())


def cache_key(text, context=None):
    raw = text.strip().lower()
    if context:
        raw += json.dumps(context, sort_keys=True)
    return hashlib.md5(raw.encode()).hexdigest()

# ============================================================
# RULE-BASED RESPONSES (FREE, instant)
# ============================================================
# Las respuestas de soporte describen lo que el sistema HACE de verdad, o leen
# la configuracion del tenant (TENANT_CONFIG.TC_FEATURES / PAGOS_METODOS).
# Antes inventaban politicas (cancelacion en 15 min con penalizacion 15-25 %,
# reembolso automatico, horarios de atencion) que la plataforma no aplica.


def _rule_cancelar(ctx):
    pol = ctx.get('policies', {}).get('politica_cancelacion')
    base = ('Puedes cancelar un envio desde la app en **Mis envios** (opcion Cancelar). '
            'La plataforma no cobra penalizaciones automaticas por cancelar.')
    if pol:
        return base + '\n\nPolitica de tu empresa de envios: ' + pol
    return base + ' Si tu empresa de envios tiene una politica propia, te la confirma por soporte.'


def _rule_pago(ctx):
    metodos = ctx.get('payment_methods') or []
    if metodos:
        return 'Metodos de pago que tiene activos tu empresa de envios:\n\n' + '\n'.join(f'- **{m}**' for m in metodos)
    return ('Tu empresa de envios no ha publicado sus metodos de pago en la plataforma. '
            'Abre un ticket de soporte y te los confirman.')


def _rule_horario(ctx):
    h = ctx.get('policies', {}).get('horario_soporte')
    if h:
        return f'Horario de atencion de tu empresa de envios: {h}\n\nEste asistente responde 24/7.'
    return ('Este asistente responde 24/7. Para hablar con una persona abre un ticket de soporte '
            '(o escribe "hablar con agente") y el equipo de tu empresa de envios lo atiende.')


def _rule_reembolso(ctx):
    pol = ctx.get('policies', {}).get('politica_reembolso')
    base = ('Los reembolsos no son automaticos: los revisa y aprueba tu empresa de envios. '
            'Abre un ticket de soporte con tu numero de pedido para solicitarlo.')
    return base + ('\n\nPolitica de tu empresa de envios: ' + pol if pol else '')


def _rule_entrega(ctx):
    t = ctx.get('policies', {}).get('tiempos_entrega')
    base = 'Para darte el estado real de tu envio, comparteme tu **numero de pedido** (por ejemplo PED-2026-0001).'
    return base + ('\n\nTiempos de entrega de tu empresa de envios: ' + t if t else '')


RULES = {
    r'donde.*(mi pedido|mi envio|paquete|orden)': {
        'response': 'Para rastrear tu pedido necesito el **numero de pedido** (por ejemplo PED-2026-0001). Compartemelo y te digo su estado.',
        'quick_replies': ['Tengo el numero de pedido', 'Hablar con agente']
    },
    r'cuando.*(llega|entrega|recibo|llegar)': {
        'fn': _rule_entrega,
        'quick_replies': ['Ver mi pedido', 'Hablar con agente']
    },
    r'cancel': {
        'fn': _rule_cancelar,
        'quick_replies': ['Ver mis envios', 'Hablar con agente']
    },
    r'(como.*(pagar|pago|cobrar)|metodos? de pago|formas? de pago)': {
        'fn': _rule_pago,
        'quick_replies': ['Hablar con agente']
    },
    r'(hora|horario).*(atencion|soporte|servicio)': {
        'fn': _rule_horario,
        'quick_replies': ['Hablar con agente']
    },
    r'(reembolso|devolver|devolucion.*dinero)': {
        'fn': _rule_reembolso,
        'quick_replies': ['Abrir ticket', 'Ver mis pedidos']
    },
    r'(factura|cfdi)': {
        'fn': lambda ctx: ('Tu empresa de envios emite las facturas CFDI desde su panel. '
                           + (f"Escribe a {ctx['policies']['email_facturacion']} con tu numero de pedido."
                              if ctx.get('policies', {}).get('email_facturacion')
                              else 'Pidela abriendo un ticket de soporte con tu numero de pedido.')),
        'quick_replies': ['Abrir ticket']
    },
    r'(gracias|muchas gracias|gracias!)': {
        'response': 'De nada! Si necesitas algo mas, estoy aqui para ayudarte.',
        'quick_replies': []
    },
    r'(hola|buenos dias|buenas tardes|buenas noches|hey)': {
        'response': 'Hola! Bienvenido a **Last Mile**. Como puedo ayudarte hoy?',
        'quick_replies': ['Rastrear pedido', 'Hacer un envio', 'Consultar factura', 'Hablar con soporte']
    },
}

ESCALATION_PATTERN = r'(hablar con (alguien|un agente|agente|una persona|soporte)|agente humano|soporte humano|queja|reclamo|abrir ticket)'
ORDER_NUMBER_PATTERN = r'\bPED-[A-Z0-9-]+\b'


def _period_start(period):
    now = datetime.now()
    if period == 'hoy':
        return now.strftime('%Y-%m-%d')
    if period == 'semana':
        return (now - timedelta(days=7)).strftime('%Y-%m-%d')
    return now.replace(day=1).strftime('%Y-%m-%d')


# Business query patterns (for tenant assistant). SQL neutral (SQLite y
# Postgres): la fecha de corte se calcula en Python y va como parametro.
# Siempre filtra por el EMP_ID del token, nunca por uno que mande el cliente.
BUSINESS_RULES = {
    r'(cuantos|cuantas).*(envio|pedido|entrega).*hoy': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? AND PED_ESTADO <> 'ELIMINADO'",
        'period': 'hoy', 'template': 'Hoy tienes **{TOTAL} envios** registrados.'
    },
    r'(cuantos|cuantas).*(envio|pedido|entrega).*(semana|esta semana)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? AND PED_ESTADO <> 'ELIMINADO'",
        'period': 'semana', 'template': 'En los ultimos 7 dias tienes **{TOTAL} envios**.'
    },
    r'(cuantos|cuantas).*(envio|pedido|entrega).*(mes|este mes)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? AND PED_ESTADO <> 'ELIMINADO'",
        'period': 'mes', 'template': 'Este mes tienes **{TOTAL} envios**.'
    },
    r'(entregados|exitosos|completados).*hoy': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO = 'ENTREGADO' AND PED_FECHA_PEDIDO >= ?",
        'period': 'hoy', 'template': 'Hoy tienes **{TOTAL} entregas exitosas**.'
    },
    r'(pendientes|por entregar|en transito)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO IN ('PENDIENTE','ASIGNADO','EN_RUTA')",
        'template': 'Tienes **{TOTAL} envios pendientes** (creados, asignados o en transito).'
    },
    r'(fallidos|no entregados|devueltos)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO IN ('FALLIDO','NO_ENTREGADO','DEVUELTO')",
        'template': 'Tienes **{TOTAL} envios fallidos o no entregados**.'
    },
    r'(cancelados|cancelacion)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO = 'CANCELADO'",
        'template': 'Tienes **{TOTAL} envios cancelados**.'
    },
    r'(mejor chofer|mejor.*rendimiento|mas entregas)': {
        'sql': "SELECT C.CHO_NOMBRE AS CHO_NOMBRE, COUNT(*) AS ENTREGAS FROM PEDIDOS P JOIN CHOFERES C ON C.CHO_ID = P.CHO_ID AND C.EMP_ID = P.EMP_ID "
               "WHERE P.EMP_ID=? AND P.PED_ESTADO = 'ENTREGADO' GROUP BY C.CHO_ID, C.CHO_NOMBRE ORDER BY ENTREGAS DESC LIMIT 1",
        'template': 'Tu mejor chofer es **{CHO_NOMBRE}** con **{ENTREGAS} entregas**.',
        'empty': 'Todavia no hay entregas con chofer asignado para calcular un ranking.'
    },
    r'(peor chofer|menos entregas|menor rendimiento)': {
        'sql': "SELECT C.CHO_NOMBRE AS CHO_NOMBRE, COUNT(*) AS ENTREGAS FROM PEDIDOS P JOIN CHOFERES C ON C.CHO_ID = P.CHO_ID AND C.EMP_ID = P.EMP_ID "
               "WHERE P.EMP_ID=? AND P.PED_ESTADO = 'ENTREGADO' GROUP BY C.CHO_ID, C.CHO_NOMBRE ORDER BY ENTREGAS ASC LIMIT 1",
        'template': 'El chofer con menos entregas es **{CHO_NOMBRE}** con **{ENTREGAS} entregas**.',
        'empty': 'Todavia no hay entregas con chofer asignado para calcular un ranking.'
    },
    r'(revenue|ingreso|ganancia|facturado|facture).*(hoy|dia)': {
        'sql': "SELECT COALESCE(SUM(PED_COSTO_TOTAL),0) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? AND PED_ESTADO NOT IN ('CANCELADO','ELIMINADO')",
        'period': 'hoy', 'template': 'Tu revenue de hoy es **${TOTAL:,.2f}** MXN.'
    },
    r'(revenue|ingreso|ganancia|facturado|facture).*(mes|este mes)': {
        'sql': "SELECT COALESCE(SUM(PED_COSTO_TOTAL),0) AS TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= ? AND PED_ESTADO NOT IN ('CANCELADO','ELIMINADO')",
        'period': 'mes', 'template': 'Tu revenue de este mes es **${TOTAL:,.2f}** MXN.'
    },
    r'(cuantos chofer|choferes activos|total chofer)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM CHOFERES WHERE EMP_ID=? AND CHO_ESTATUS = 'ACTIVO'",
        'template': 'Tienes **{TOTAL} choferes activos**.'
    },
    r'(cuantos vehiculo|vehiculos activos|total vehiculo)': {
        'sql': "SELECT COUNT(*) AS TOTAL FROM VEHICULOS WHERE EMP_ID=? AND VEH_ESTATUS = 'ACTIVO'",
        'template': 'Tienes **{TOTAL} vehiculos activos**.'
    },
}

AI_NOTICE = ('Soy un asistente automatizado con inteligencia artificial, no una persona. '
             'Puedo equivocarme; si necesitas a alguien del equipo escribe "hablar con agente".')

# Fallback responses
FALLBACK_RESPONSE = {
    'response': 'No estoy seguro de como ayudarte con eso. Puedo ayudarte con:\n\n- **Rastrear pedidos** - dime tu numero de pedido\n- **Consultas de negocio** - envios, revenue, choferes\n- **Soporte** - pagos, cancelaciones, facturacion\n\nO puedes hablar con un agente humano.',
    'quick_replies': ['Rastrear pedido', 'Hablar con agente']
}

# ============================================================
# GROQ API (FREE - 30 RPM, 14,400 req/day)
# ============================================================


def call_groq(messages, system_prompt=''):
    """
    Call Groq API with multi-account cascade.
    Rotates through N API keys. Each key = 14,400 req/day.
    On 429 (rate limit), tries next key automatically.
    """
    global _groq_key_index

    if not GROQ_KEYS or not _requests:
        return None

    api_messages = []
    if system_prompt:
        api_messages.append({'role': 'system', 'content': system_prompt})
    api_messages.extend(messages)

    payload = {
        'model': GROQ_MODEL,
        'messages': api_messages,
        'max_tokens': 500,
        'temperature': 0.7
    }

    # Try each key (max one full rotation)
    attempts = 0
    while attempts < len(GROQ_KEYS):
        key = GROQ_KEYS[_groq_key_index % len(GROQ_KEYS)]
        _groq_key_index = (_groq_key_index + 1) % len(GROQ_KEYS)
        attempts += 1

        try:
            resp = _requests.post(
                f'{GROQ_BASE_URL}/chat/completions',
                headers={
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {key}'
                },
                json=payload,
                timeout=15
            )

            if resp.status_code == 200:
                data = resp.json()
                _groq_key_errors[key] = 0  # Reset errors
                return data['choices'][0]['message']['content']

            elif resp.status_code == 429:
                # Rate limit on this key, try next
                _groq_key_errors[key] = _groq_key_errors.get(key, 0) + 1
                print(f'Groq key #{_groq_key_index} rate limited (429), trying next...')
                continue

            else:
                print(f'Groq error {resp.status_code}: {resp.text[:200]}')
                return None

        except Exception as e:
            print(f'Groq error: {e}')
            return None

    print(f'Groq: all {len(GROQ_KEYS)} keys exhausted')
    return None

# ============================================================
# GEMINI API (FREE TIER)
# ============================================================


def call_gemini(messages, system_prompt=''):
    """Call Google Gemini API (free tier: 15 req/min)"""
    if not GEMINI_API_KEY:
        return None

    try:
        import urllib.request
        import urllib.parse

        url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_API_KEY}'

        # Build content
        contents = []
        if system_prompt:
            contents.append({'role': 'user', 'parts': [{'text': system_prompt}]})
            contents.append({'role': 'model', 'parts': [{'text': 'Entendido. Respondere como asistente de Last Mile Platform.'}]})

        for msg in messages:
            role = 'user' if msg['role'] == 'user' else 'model'
            contents.append({'role': role, 'parts': [{'text': msg['content']}]})

        payload = json.dumps({'contents': contents}).encode('utf-8')

        req = urllib.request.Request(url, data=payload, headers={
            'Content-Type': 'application/json'
        })

        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
            if 'candidates' in data and data['candidates']:
                return data['candidates'][0]['content']['parts'][0]['text']
    except Exception as e:
        print(f'Gemini error: {e}')
    return None

# ============================================================
# OPENAI API (FREE CREDIT)
# ============================================================


def call_openai(messages, system_prompt=''):
    """Call OpenAI API (free $5 credit for new accounts)"""
    if not OPENAI_API_KEY:
        return None

    try:
        import urllib.request

        url = 'https://api.openai.com/v1/chat/completions'

        api_messages = []
        if system_prompt:
            api_messages.append({'role': 'system', 'content': system_prompt})
        api_messages.extend(messages)

        payload = json.dumps({
            'model': 'gpt-4o-mini',
            'messages': api_messages,
            'max_tokens': 500,
            'temperature': 0.7
        }).encode('utf-8')

        req = urllib.request.Request(url, data=payload, headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {OPENAI_API_KEY}'
        })

        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            return data['choices'][0]['message']['content']
    except Exception as e:
        print(f'OpenAI error: {e}')
    return None


# ============================================================
# SYSTEM PROMPTS
# ============================================================
SUPPORT_SYSTEM_PROMPT = """Eres un asistente de soporte de Last Mile Platform, una plataforma SaaS de delivery en Mexico.

Tu trabajo es ayudar a clientes con:
- Rastreo de pedidos (necesitan numero de guia)
- Informacion sobre tiempos de entrega
- Metodos de pago aceptados
- Proceso de cancelacion y politicas
- Facturacion CFDI
- Problemas con entregas

Reglas:
- Responde en espanol, se amable y profesional
- Si no tienes info especifica del pedido, pide el numero de guia
- Manten respuestas cortas (2-3 parrafos max)
- Ofrece acciones concretas cuando sea posible
- Si el cliente esta molesto, muestra empatia y ofrece escalar a agente humano
- NO inventes informacion que no tengas: no prometas plazos, penalizaciones, reembolsos automaticos ni horarios que no te hayan dado
- Si no sabes una politica, di que la empresa de envios la confirma por ticket de soporte"""

BUSINESS_SYSTEM_PROMPT = """Eres un asistente de negocio para la plataforma Last Mile. Ayudas a los clientes a entender sus metricas de delivery.

Puedes consultar:
- Numero de envios (hoy, semana, mes)
- Entregas exitosas, fallidas, canceladas
- Revenue e ingresos
- Rendimiento de choferes
- Estado de la flota

Reglas:
- Responde en espanol con datos concretos
- Usa formato de moneda mexicana ($XX,XXX.XX MXN)
- Si la consulta es ambigua, pide clarificacion
- Muestra tendencias cuando sea posible (↑ 12% vs semana pasada)
- Manten respuestas concisas y accionables"""

# ============================================================
# MAIN CHAT FUNCTION
# ============================================================
BUSINESS_PANELS = ('tenant', 'admin', 'operacion')


def _upper_keys(row):
    return {str(k).upper(): v for k, v in (row or {}).items()}


def _business_answer(rule, emp_id):
    from db import query as db_query
    params = [emp_id]
    if rule.get('period'):
        params.append(_period_start(rule['period']))
    rows = db_query(rule['sql'], params)
    row = _upper_keys(rows[0]) if rows else {}
    if not rows or (rule.get('empty') and not row.get('CHO_NOMBRE')):
        return rule.get('empty') or rule['template'].format(TOTAL=0)
    for k in ('TOTAL', 'ENTREGAS'):
        if k in row and row[k] is not None:
            row[k] = float(row[k]) if '{TOTAL:,.2f}' in rule['template'] and k == 'TOTAL' else int(row[k])
    return rule['template'].format(**row)


def _escalate(context, message):
    """Escalamiento REAL: abre un ticket en TICKETS para que el equipo lo vea
    en Soporte. Si no se puede abrir, dice como hacerlo (no promete un agente
    en linea que no existe)."""
    emp_id = context.get('emp_id')
    try:
        from db import query as db_query, execute as db_execute
        n = db_query('SELECT COUNT(*) AS N FROM TICKETS WHERE EMP_ID = ?', [emp_id])
        num = int(_upper_keys(n[0]).get('N') or 0) + 1 if n else 1
        ticket_num = f'TKT-{emp_id}-{num:05d}-AI'
        db_execute("INSERT INTO TICKETS (EMP_ID, TICKET_NUM, TICKET_ASUNTO, TICKET_DESCRIPCION, TICKET_PRIORIDAD, "
                   "TICKET_CATEGORIA, TICKET_CREADO_POR) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [emp_id, ticket_num, 'Solicitud desde el asistente', str(message)[:2000], 'MEDIA', 'CHAT',
                    context.get('usu_id')])
        return {'response': f'Abri el ticket **{ticket_num}** con tu mensaje. Una persona del equipo lo revisa en Soporte y te responde por ahi.',
                'type': 'escalation', 'ticket': ticket_num, 'quick_replies': []}
    except Exception:
        return {'response': 'Para hablar con una persona abre un ticket en la seccion **Soporte** de tu panel; el equipo lo atiende desde ahi.',
                'type': 'escalation', 'quick_replies': ['Abrir ticket']}


def _order_lookup(context, numero):
    try:
        from ai_real import order_status_for_user
        p = order_status_for_user(context.get('emp_id'), numero, context.get('rol'), context.get('usu_id'))
    except Exception:
        p = None
    if not p:
        return {'response': f'No encontre el pedido **{numero}** entre los pedidos a los que tienes acceso. Revisa el numero o abre un ticket.',
                'type': 'order_lookup', 'quick_replies': ['Hablar con agente']}
    p = _upper_keys(p)
    estado = (p.get('PED_ESTADO') or 'PENDIENTE').replace('_', ' ')
    txt = f"El pedido **{p.get('PED_NUMERO')}** esta **{estado}**."
    if p.get('PED_FECHA_ENTREGA_REAL'):
        txt += f" Se entrego el {str(p['PED_FECHA_ENTREGA_REAL'])[:16].replace('T', ' ')}."
    elif p.get('PED_FECHA_ENTREGA_EST'):
        txt += f" Entrega estimada: {str(p['PED_FECHA_ENTREGA_EST'])[:16].replace('T', ' ')}."
    return {'response': txt, 'type': 'order_lookup', 'quick_replies': []}


def _support_context(context):
    ctx = {'policies': {}, 'payment_methods': []}
    emp_id = context.get('emp_id')
    if emp_id:
        try:
            from ai_real import tenant_policies, tenant_payment_methods
            ctx['policies'] = tenant_policies(emp_id)
            ctx['payment_methods'] = tenant_payment_methods(emp_id)
        except Exception:
            pass
    return ctx


def chat(user_message, context=None, chat_history=None):
    """
    Cascada: escalamiento -> numero de pedido -> reglas de negocio (solo roles
    admin/operacion/superadmin, con el EMP_ID del token) -> reglas de soporte
    (con datos reales del tenant) -> Groq -> Gemini -> OpenAI -> fallback.
    `context` lo arma el servidor (emp_id, usu_id, rol, panel); nunca viene del
    cliente. La respuesta NO incluye el SQL.
    """
    context = context or {}
    chat_history = chat_history or []
    emp_id = context.get('emp_id')
    msg_lower = user_message.lower().strip()

    if re.search(ESCALATION_PATTERN, msg_lower):
        return _escalate(context, user_message)

    m = re.search(ORDER_NUMBER_PATTERN, user_message, re.IGNORECASE)
    if m:
        return _order_lookup(context, m.group(0))

    is_business = context.get('rol') in ('admin', 'operacion', 'superadmin') and context.get('panel') in BUSINESS_PANELS
    ckey = cache_key(user_message, {'emp_id': emp_id, 'business': is_business})
    cached = cache_get(ckey)
    if cached:
        return dict(cached)

    if is_business and emp_id:
        for pattern, rule in BUSINESS_RULES.items():
            if re.search(pattern, msg_lower):
                try:
                    response = {'response': _business_answer(rule, emp_id), 'type': 'data',
                                'provider': 'reglas', 'quick_replies': ['Ver reporte completo', 'Actualizar datos']}
                    cache_set(ckey, response)
                    return dict(response)
                except Exception as e:
                    print(f'[AI] business rule error: {e}')
                    break

    sctx = None
    for pattern, rule in RULES.items():
        if re.search(pattern, msg_lower):
            if 'fn' in rule:
                sctx = sctx or _support_context(context)
                text = rule['fn'](sctx)
            else:
                text = rule['response']
            response = {'response': text, 'type': 'info', 'provider': 'reglas',
                        'quick_replies': rule.get('quick_replies', [])}
            if 'fn' not in rule:
                cache_set(ckey, response)
            return dict(response)

    # LLM: historial ya saneado por el endpoint (solo user/assistant).
    messages = chat_history + [{'role': 'user', 'content': user_message}]
    system = BUSINESS_SYSTEM_PROMPT if is_business else SUPPORT_SYSTEM_PROMPT
    for provider, fn in (('groq', call_groq), ('gemini', call_gemini), ('openai', call_openai)):
        resp = fn(messages, system)
        if resp:
            response = {'response': resp, 'type': 'ai', 'provider': provider, 'quick_replies': []}
            cache_set(ckey, response)
            return dict(response)

    return {'response': FALLBACK_RESPONSE['response'], 'type': 'fallback', 'provider': 'reglas',
            'quick_replies': FALLBACK_RESPONSE['quick_replies']}

# ============================================================
# ROUTE OPTIMIZER (No AI needed - pure algorithm)
# ============================================================


def optimize_routes(orders, drivers, start_location=None):
    """
    Optimize delivery routes using nearest neighbor + 2-opt improvement.

    Args:
        orders: list of {id, lat, lng, time_window_start, time_window_end, priority}
        drivers: list of {id, lat, lng, capacity, current_orders}
        start_location: {lat, lng} - depot location

    Returns:
        Optimized routes for each driver
    """
    import math

    if not start_location:
        start_location = {'lat': 19.4326, 'lng': -99.1332}  # Mexico City default

    def distance(a, b):
        """Haversine distance in km"""
        R = 6371
        lat1, lon1 = math.radians(a['lat']), math.radians(a['lng'])
        lat2, lon2 = math.radians(b['lat']), math.radians(b['lng'])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a_val = math.sin(dlat / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2)**2
        return R * 2 * math.asin(math.sqrt(a_val))

    def total_distance(route):
        total = 0
        for i in range(len(route) - 1):
            total += distance(route[i], route[i + 1])
        return total

    def two_opt_improve(route):
        """2-opt local search improvement"""
        improved = True
        best = route[:]
        while improved:
            improved = False
            for i in range(1, len(best) - 1):
                for j in range(i + 1, len(best)):
                    new_route = best[:i] + best[i:j + 1][::-1] + best[j + 1:]
                    if total_distance(new_route) < total_distance(best):
                        best = new_route
                        improved = True
        return best

    # Sort orders by priority (urgent first)
    priority_order = {'urgente': 0, 'express': 1, 'normal': 2}
    sorted_orders = sorted(orders, key=lambda o: priority_order.get(o.get('priority', 'normal'), 2))

    # Assign orders to drivers (nearest driver first)
    unassigned = sorted_orders[:]
    routes = {}

    for driver in drivers:
        if not unassigned:
            break

        driver_start = {'lat': driver['lat'], 'lng': driver['lng']}
        capacity = driver.get('capacity', 10)
        current = len(driver.get('current_orders', []))
        available = capacity - current

        if available <= 0:
            continue

        # Greedy nearest neighbor
        route = [driver_start]
        remaining = unassigned[:]

        while remaining and len(route) - 1 < available:
            current_pos = route[-1]
            nearest = min(remaining, key=lambda o: distance(current_pos, o))
            route.append(nearest)
            remaining.remove(nearest)

        route.append(driver_start)  # Return to start

        # Improve with 2-opt
        if len(route) > 3:
            route = two_opt_improve(route)

        # Calculate metrics
        total_dist = total_distance(route)
        estimated_time = total_dist * 3  # ~3 min per km in city

        routes[driver['id']] = {
            'driver_id': driver['id'],
            'driver_name': driver.get('name', f'Driver {driver["id"]}'),
            'stops': len(route) - 2,  # Exclude start/end
            'route': route,
            'total_distance_km': round(total_dist, 2),
            'estimated_time_min': round(estimated_time),
            'estimated_fuel_cost': round(total_dist * 2.5, 2),  # ~$2.5/km
            'efficiency_score': round((len(route) - 2) / max(total_dist, 1) * 10, 1)
        }

        # Remove assigned orders
        assigned_ids = {o['id'] for o in route if 'id' in o}
        unassigned = [o for o in unassigned if o['id'] not in assigned_ids]

    # Summary
    total_orders_assigned = sum(r['stops'] for r in routes.values())
    total_distance = sum(r['total_distance_km'] for r in routes.values())
    total_fuel = sum(r['estimated_fuel_cost'] for r in routes.values())

    return {
        'routes': routes,
        'summary': {
            'total_orders': len(orders),
            'orders_assigned': total_orders_assigned,
            'orders_unassigned': len(orders) - total_orders_assigned,
            'drivers_used': len(routes),
            'total_distance_km': round(total_distance, 2),
            'total_estimated_time_min': round(total_distance * 3),
            'total_estimated_fuel_cost': round(total_fuel, 2),
            'avg_efficiency': round(sum(r['efficiency_score'] for r in routes.values()) / max(len(routes), 1), 1)
        }
    }

# ============================================================
# QUICK SUGGESTIONS
# ============================================================


def get_suggestions(panel_type='tenant'):
    """Get contextual quick action suggestions"""
    if panel_type == 'tenant':
        return [
            {'icon': '📦', 'text': 'Cuántos envíos llevo hoy?', 'action': 'query', 'query': 'cuantos envios hoy'},
            {'icon': '🚚', 'text': 'Cuáles están en tránsito?', 'action': 'query', 'query': 'envios en transito'},
            {'icon': '💰', 'text': 'Cuánto facturé este mes?', 'action': 'query', 'query': 'revenue este mes'},
            {'icon': '⭐', 'text': 'Quién es mi mejor chofer?', 'action': 'query', 'query': 'mejor chofer'},
        ]
    elif panel_type == 'support':
        return [
            {'icon': '📍', 'text': 'Rastrear mi pedido', 'action': 'query', 'query': 'donde esta mi pedido'},
            {'icon': '❌', 'text': 'Cómo cancelo?', 'action': 'query', 'query': 'como cancelar pedido'},
            {'icon': '💳', 'text': 'Métodos de pago', 'action': 'query', 'query': 'como pagar'},
            {'icon': '👤', 'text': 'Hablar con agente', 'action': 'escalate'},
        ]
    return []
