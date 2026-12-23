"""
Last Mile Platform - AI Endpoints (blueprint)

Todas las rutas exigen JWT (gate de server.py) y aqui ademas:
- el tenant SIEMPRE sale del token (g.emp_id), nunca del body;
- rol adecuado por ruta;
- cada decision queda en AI_DECISION_LOG (regulaciones-ia.html).
"""
from flask import Blueprint, request, jsonify, g

from auth import requiere_rol, requiere_auth
from ai_real import (BUSINESS_ROLES, log_ai_decision, list_ai_decisions, get_pedidos, get_drivers,
                     chofer_position, pedido_destino, DEFAULT_DEPOT)

ai_bp = Blueprint('ai', __name__)

# Import AI service
try:
    from ai_service import chat, optimize_routes, get_suggestions, AI_NOTICE
except ImportError:  # pragma: no cover - fallback si falta ai_service
    AI_NOTICE = 'Soy un asistente automatizado con inteligencia artificial, no una persona.'

    def chat(msg, context=None, chat_history=None):
        return {'response': 'Servicio de IA no disponible', 'type': 'error', 'quick_replies': []}

    def optimize_routes(orders, drivers, start=None):
        return {'routes': {}, 'summary': {'total_orders': len(orders)}}

    def get_suggestions(panel='tenant'):
        return []

CHAT_ROLES = ('admin', 'operacion', 'superadmin', 'chofer', 'cliente')
MAX_HISTORY = 10
MAX_MSG_CHARS = 2000


def _clean_history(raw):
    """Historial del chat: solo turnos user/assistant (nunca 'system', que
    permitia reescribir las instrucciones del modelo), maximo 10, texto acotado."""
    out = []
    if not isinstance(raw, list):
        return out
    for m in raw[-MAX_HISTORY:]:
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        content = m.get('content')
        if role not in ('user', 'assistant') or not isinstance(content, str) or not content.strip():
            continue
        out.append({'role': role, 'content': content[:MAX_MSG_CHARS]})
    return out


# ============================================================
# POST /api/ai/chat  (unica ruta; la duplicada de server.py se elimino)
# ============================================================
@ai_bp.route('/api/ai/chat', methods=['POST'])
@requiere_rol(*CHAT_ROLES)
def ai_chat():
    """
    Body: {"message": "...", "panel": "tenant|support|admin|operacion", "chat_history": [...]}
    Consultas de negocio solo para admin/operacion/superadmin y siempre del
    tenant del token. Cliente y chofer usan el chat de soporte (sin datos de
    negocio). Responde en `data` y en `result` (compatibilidad con panel-ai).
    """
    data = request.get_json(silent=True) or {}
    message = str(data.get('message') or '').strip()
    if not message:
        return jsonify({'success': False, 'error': 'Message required'}), 400
    message = message[:MAX_MSG_CHARS]
    history = _clean_history(data.get('chat_history'))
    panel = str(data.get('panel') or 'support')
    if g.rol not in BUSINESS_ROLES:
        panel = 'support'
    context = {'emp_id': g.emp_id, 'usu_id': g.usu_id, 'rol': g.rol, 'panel': panel}
    result = chat(message, context=context, chat_history=history)
    result = {k: v for k, v in (result or {}).items() if k != 'sql'}
    result['ai_generated'] = True
    result['ai_notice'] = AI_NOTICE
    if not any(m['role'] == 'assistant' for m in history):
        result['response'] = f"_{AI_NOTICE}_\n\n{result.get('response', '')}"
    log_ai_decision('/api/ai/chat', {'message': message, 'panel': panel, 'history_turns': len(history)},
                    {'type': result.get('type'), 'response': result.get('response')},
                    result.get('provider') or 'reglas')
    return jsonify({'success': True, 'data': result, 'result': result})


# ============================================================
# POST /api/ai/optimize-routes
# ============================================================
@ai_bp.route('/api/ai/optimize-routes', methods=['POST'])
@requiere_rol(*BUSINESS_ROLES)
def ai_optimize_routes():
    """
    Body opcion A (datos reales): {"order_ids": [..], "driver_ids": [..], "start_location": {...}}
      -> pedidos y choferes del tenant (posicion y carga reales).
    Body opcion B (simulacion "que pasaria si"): {"orders": [...], "drivers": [...]} con coordenadas.
    """
    data = request.get_json(silent=True) or {}
    start = data.get('start_location')
    order_ids = data.get('order_ids')
    driver_ids = data.get('driver_ids')
    mode = 'simulacion'
    if order_ids or driver_ids or (not data.get('orders') and not data.get('drivers')):
        mode = 'datos_reales'
        try:
            orders, sin_coord = tenant_orders(order_ids)
            drivers = tenant_drivers(driver_ids, start)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'IDs invalidos'}), 400
    else:
        orders, drivers, sin_coord = data.get('orders') or [], data.get('drivers') or [], []
    if not orders or not drivers:
        return jsonify({'success': False, 'error': 'No hay pedidos con coordenadas o choferes disponibles',
                        'orders_without_coordinates': sin_coord}), 400
    result = optimize_routes(orders, drivers, start)
    result['mode'] = mode
    result['orders_without_coordinates'] = sin_coord
    log_ai_decision('/api/ai/optimize-routes', {'mode': mode, 'orders': len(orders), 'drivers': len(drivers)},
                    result.get('summary'), 'nearest-neighbor+2opt')
    return jsonify({'success': True, 'data': result})


def tenant_orders(order_ids=None, estados=('PENDIENTE', 'ASIGNADO', 'EN_RUTA'), cho_id=None):
    """Pedidos del tenant (los activos si no se dan IDs) con coordenadas
    reales de destino. Devuelve (orders, ids_sin_coordenadas)."""
    rows = get_pedidos(g.emp_id, ids=order_ids, estados=None if order_ids else estados, cho_id=cho_id, limit=500)
    orders, sin = [], []
    for p in rows:
        d = pedido_destino(p)
        if not d:
            sin.append(p['PED_ID'])
            continue
        orders.append({
            'id': p['PED_ID'], 'lat': d[0], 'lng': d[1],
            'priority': _priority(p),
            'name': p.get('PED_CLIENTE_NOMBRE') or '', 'address': p.get('PED_DESTINO_DIR') or '',
            'numero': p.get('PED_NUMERO'),
        })
    return orders, sin


def _priority(p):
    pr = (p.get('PED_PRIORIDAD') or p.get('PED_TIPO_ENVIO') or 'normal').lower()
    if pr in ('urgente', 'urgent', 'alta'):
        return 'urgente'
    if pr in ('express', 'expres'):
        return 'express'
    return 'normal'


def tenant_drivers(driver_ids=None, start=None):
    drivers = []
    for d in get_drivers(g.emp_id, ids=driver_ids):
        lat, lng = d['lat'], d['lng']
        if lat is None:
            if start and start.get('lat') is not None:
                lat, lng = float(start['lat']), float(start['lng'])
            else:
                lat, lng = DEFAULT_DEPOT
        drivers.append({'id': d['id'], 'name': d['name'], 'lat': lat, 'lng': lng,
                        'capacity': d['max_orders'], 'current_orders': [None] * d['active_orders'],
                        'position_source': d['position_source'] or 'base'})
    return drivers


# ============================================================
# GET /api/ai/suggestions
# ============================================================
@ai_bp.route('/api/ai/suggestions', methods=['GET'])
@requiere_auth
def ai_suggestions():
    panel = request.args.get('panel', 'tenant')
    if g.rol not in BUSINESS_ROLES:
        panel = 'support'
    return jsonify({'success': True, 'data': get_suggestions(panel)})


# ============================================================
# POST /api/ai/route-preview
# ============================================================
@ai_bp.route('/api/ai/route-preview', methods=['POST'])
@requiere_rol(*BUSINESS_ROLES)
def ai_route_preview():
    """
    Previa de ruta para UN chofer sobre pedidos REALES del tenant.
    Body: {"order_ids": [1, 2, 3], "cho_id": 5}  (o driver_lat/driver_lng)
    El punto de salida es la posicion real del chofer (TRACKING); si no se da
    chofer, driver_lat/driver_lng o la base por defecto. Sin coordenadas al azar.
    """
    data = request.get_json(silent=True) or {}
    order_ids = data.get('order_ids') or []
    cho_id = data.get('cho_id')
    try:
        name, source = 'Chofer', 'body'
        lat, lng = data.get('driver_lat'), data.get('driver_lng')
        if cho_id:
            drv = get_drivers(g.emp_id, ids=[int(cho_id)], only_active=False)
            if not drv:
                return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404
            name = drv[0]['name']
            pos = chofer_position(g.emp_id, int(cho_id))
            if pos:
                lat, lng, source = pos['lat'], pos['lng'], pos['source']
        orders, sin = tenant_orders(order_ids or None, cho_id=int(cho_id) if (cho_id and not order_ids) else None)
        if lat is None or lng is None:
            lat, lng, source = DEFAULT_DEPOT[0], DEFAULT_DEPOT[1], 'base'
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Parametros invalidos'}), 400
    if not orders:
        return jsonify({'success': False, 'error': 'Ninguno de esos pedidos tiene coordenadas de destino',
                        'orders_without_coordinates': sin}), 400
    drivers = [{'id': int(cho_id) if cho_id else 0, 'lat': lat, 'lng': lng,
                'capacity': max(len(orders), 1), 'current_orders': [], 'name': name}]
    result = optimize_routes(orders, drivers, {'lat': lat, 'lng': lng})
    result['start_source'] = source
    result['orders_without_coordinates'] = sin
    log_ai_decision('/api/ai/route-preview', {'order_ids': order_ids, 'cho_id': cho_id},
                    result.get('summary'), 'nearest-neighbor+2opt')
    return jsonify({'success': True, 'data': result})


# ============================================================
# GET /api/ai/decisions  (bitacora de decisiones de IA del tenant)
# ============================================================
@ai_bp.route('/api/ai/decisions', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def ai_decisions():
    """Bitacora de decisiones de IA del tenant, paginada (?page=&per_page=&endpoint=)."""
    try:
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 50))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'page/per_page invalidos'}), 400
    data = list_ai_decisions(g.emp_id, page, per_page, request.args.get('endpoint') or None)
    return jsonify({'success': True, 'data': data['items'], 'total': data['total'], 'page': data['page'],
                    'per_page': data['per_page'], 'pages': data['pages']})
