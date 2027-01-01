"""
LAST MILE DELIVERY SYSTEM - Backend API v3.0 (Python/Flask + SQLite/PostgreSQL)
Migrado desde un sistema legacy a SQLite/PostgreSQL.
Multi-database: SQLite (dev) + PostgreSQL/Supabase (produccion via DATABASE_URL).
Multi-tenant: cada request lleva X-Emp-Id
Produccion-ready: HTTPS, rate limiting, logging, CORS restricciones
"""

from flask import Flask, Request, request, jsonify, send_from_directory, g, Response, redirect
from werkzeug.exceptions import HTTPException
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_socketio import SocketIO, emit, join_room, leave_room
from dotenv import load_dotenv
from db import query, execute, execute_returning, init_schema, check_empty, get_db_info, USE_POSTGRES
from auth import generate_token, generate_refresh_token, refresh_access_token, current_identity, current_token, blacklist_token, requiere_auth, requiere_rol, requiere_superadmin
from security import hash_password, verify_password, is_legacy_hash, validate_password_strength
from webhooks import webhook_bp
from mobile_api import mobile_bp
from migraciones_movil import ensure_esquema_movil
import pedido_eventos
from paneles import paneles_bp
from monitoring import init_monitoring
from agents import RouteOptimizer, SmartAssignment, ETAPredictor, SupportChatbot, DemandForecaster, DynamicPricing, FraudDetector, SentimentAnalyzer
from ai_service import optimize_routes
import os
import sys
import time
import re
import json
import io
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime, timedelta, timezone
import paises as _paises_mod
import hmac as _hmac
import yaml


def _strip_html_tags(value):
    """Remove HTML tags from a string to prevent XSS."""
    if not isinstance(value, str):
        return value
    return re.sub(r'<[^>]+>', '', value)


# Llaves que NUNCA se tocan: contrasenas (una contrasena con "<x>" dejaria de
# coincidir) y credenciales opacas.
_SANITIZE_SKIP_KEYS = frozenset({
    'pass', 'password', 'new_password', 'current_password', 'admin_pass', 'USU_PASS',
    'refresh_token', 'reset_token', 'token', 'code',
})

# Endpoints que reciben HTML/CSS/JS legitimo en campos concretos (tienen su
# propio saneo o el contenido ES html, p.ej. cuerpo de un correo).
_SANITIZE_EXEMPT_FIELDS = {
    '/api/whitelabel/config': frozenset({'custom_css', 'custom_js'}),
    '/api/email/enviar': frozenset({'bodyHtml'}),
    '/api/notifications/custom': frozenset({'html'}),
}

# Webhooks de terceros: el payload se procesa tal cual llega (firmas, ids).
_SANITIZE_EXEMPT_PREFIXES = (
    '/api/webhooks/', '/api/billing/webhook/', '/api/pagos/mercado-pago/webhook',
    '/api/whatsapp/webhook',
)


def _sanitize_input(data, skip=frozenset()):
    """Recursively sanitize all string values in a dict/list to strip HTML tags."""
    if isinstance(data, dict):
        return {k: (v if (k in _SANITIZE_SKIP_KEYS or k in skip) else _sanitize_input(v, skip))
                for k, v in data.items()}
    elif isinstance(data, list):
        return [_sanitize_input(item, skip) for item in data]
    elif isinstance(data, str):
        return _strip_html_tags(data)
    return data


def _sanitize_policy(path):
    """None si el endpoint queda fuera del saneo; si no, las llaves exentas."""
    if not path.startswith('/api/'):
        return None
    if any(path.startswith(p) for p in _SANITIZE_EXEMPT_PREFIXES):
        return None
    return _SANITIZE_EXEMPT_FIELDS.get(path, frozenset())


class SanitizedRequest(Request):
    """Request cuyo JSON llega ya saneado (sin etiquetas HTML) a TODOS los
    handlers: request.json, request.get_json() y get_json(force/silent).

    Antes el saneo hacia `request.json = ...` en before_request; esa propiedad
    es de solo lectura, lanzaba AttributeError y el try se lo tragaba: no se
    saneaba nada."""

    def get_json(self, force=False, silent=False, cache=True):
        data = super().get_json(force=force, silent=silent, cache=cache)
        if data is None:
            return data
        skip = _sanitize_policy(self.path)
        if skip is None:
            return data
        cached = self.environ.get('lastmile.sanitized_json')
        if cached is not None and cached[0] is data:
            return cached[1]
        clean = _sanitize_input(data, skip)
        self.environ['lastmile.sanitized_json'] = (data, clean)
        return clean


# ========================================
# CARGAR VARIABLES DE ENTORNO
# ========================================
load_dotenv(os.path.join(os.path.dirname(__file__), '.env'))

# Servir archivos estaticos desde /web
app = Flask(__name__, static_folder='web', static_url_path='')
app.request_class = SanitizedRequest
app.register_blueprint(webhook_bp)
from finanzas_bp import finanzas_bp  # noqa: E402
app.register_blueprint(finanzas_bp)
from mundial_bp import mundial_bp  # noqa: E402
app.register_blueprint(mundial_bp)
app.register_blueprint(mobile_bp)
app.register_blueprint(paneles_bp)
from sucursales import sucursales_bp  # noqa: E402
app.register_blueprint(sucursales_bp)
from mantenimiento import mantenimiento_bp  # noqa: E402
app.register_blueprint(mantenimiento_bp)

# ========================================
# MONITORING: Sentry + metrics
# ========================================
init_monitoring(app)

# Max request body size: 10MB
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024

# Validate FLASK_SECRET_KEY - always require it, generate random in dev only
_secret_key = os.environ.get('FLASK_SECRET_KEY', '')
if not _secret_key or _secret_key == 'lastmile-dev-key-change-in-prod':
    if os.environ.get('FLASK_ENV') == 'production' or os.environ.get('RENDER'):
        print('[SECURITY] FATAL: FLASK_SECRET_KEY not set. Aborting startup to prevent JWT forgery.')
        sys.exit(1)
    else:
        import secrets as _secrets
        _secret_key = _secrets.token_hex(32)
        print('[SECURITY] WARNING: Using random FLASK_SECRET_KEY for this session. Set FLASK_SECRET_KEY env var for persistence.')
app.secret_key = _secret_key

# ========================================
# CORS: Restringido por origen en produccion
# ========================================
# Dominio publico de la plataforma (se suma a RENDER_EXTERNAL_URL).
PUBLIC_ORIGIN_DEFAULT = 'https://lastmile-platform.onrender.com'
_DEV_ORIGINS = ['http://localhost:5000', 'http://127.0.0.1:5000', 'http://localhost:8080',
                'http://localhost:8081', 'http://localhost:19006', 'http://localhost:3000']


def _build_allowed_origins():
    """Lista EXPLICITA de origenes. Nunca '*' con credenciales.

    ALLOWED_ORIGINS (coma) manda; si no, RENDER_EXTERNAL_URL + PUBLIC_ORIGIN
    (default el dominio de Render). Fuera de produccion se suman localhost."""
    raw = os.environ.get('ALLOWED_ORIGINS', '')
    origins = [o.strip().rstrip('/') for o in raw.split(',') if o.strip()]
    if not origins:
        for o in (os.environ.get('RENDER_EXTERNAL_URL', ''),
                  os.environ.get('PUBLIC_ORIGIN', PUBLIC_ORIGIN_DEFAULT)):
            o = (o or '').strip().rstrip('/')
            if o and o not in origins:
                origins.append(o)
        is_prod = os.environ.get('FLASK_ENV') == 'production' or os.environ.get('RENDER')
        if not is_prod:
            origins += [o for o in _DEV_ORIGINS if o not in origins]
    if '*' in origins:
        print('[CORS] ALLOWED_ORIGINS contiene "*": se ignora (no se permite comodin con credenciales).')
        origins = [o for o in origins if o != '*']
    return origins


ALLOWED_ORIGINS = _build_allowed_origins()
CORS(app, origins=ALLOWED_ORIGINS, supports_credentials=True,
     allow_headers=['Content-Type', 'X-Emp-Id', 'Authorization'],
     methods=['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'])

# ========================================
# WEBSOCKET: Flask-SocketIO para GPS tiempo real
# ========================================
# Socket.IO: misma lista; vacia => solo mismo origen (None en python-socketio).
socketio = SocketIO(app, cors_allowed_origins=ALLOWED_ORIGINS or None, async_mode='eventlet',
                    ping_timeout=30, ping_interval=25)

# ========================================
# PROXY: IP real del cliente detras del balanceador (Render/Fly/nginx)
# ========================================
# Sin esto request.remote_addr es la IP del proxy: el rate limit, el freno de
# login, el freno de altas y la IP legal del onboarding contaban a TODA la
# plataforma como un solo cliente. TRUSTED_PROXIES = cuantos proxies de
# confianza hay delante (Render: 1). Default 1 si corre en Render/Fly, 0 local.


def _trusted_proxies():
    raw = os.environ.get('TRUSTED_PROXIES', '').strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            print(f'[PROXY] TRUSTED_PROXIES invalido ({raw!r}); se usa 0')
            return 0
    return 1 if (os.environ.get('RENDER') or os.environ.get('FLY_APP_NAME')) else 0


def _wrap_proxy_fix(wsgi_app, n):
    if n <= 0:
        return wsgi_app
    from werkzeug.middleware.proxy_fix import ProxyFix
    return ProxyFix(wsgi_app, x_for=n, x_proto=n)


app.wsgi_app = _wrap_proxy_fix(app.wsgi_app, _trusted_proxies())

# ========================================
# VAPID: Push notifications keys (fallback)
# ========================================
VAPID_PUBLIC_KEY = os.environ.get('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY = os.environ.get('VAPID_PRIVATE_KEY', '')
VAPID_SUBJECT = os.environ.get('VAPID_SUBJECT', 'mailto:admin@lastmile.app')


@app.route('/api/vapid-public-key', methods=['GET'])
def get_vapid_key():
    return jsonify({'publicKey': VAPID_PUBLIC_KEY})


@app.route('/api/push/subscribe', methods=['POST'])
@requiere_auth
def subscribe_push():
    """Suscripcion Web Push de la PWA. Exige token: el tenant y el usuario
    salen del JWT (antes era publico, aceptaba cualquier user_id del body y
    guardaba emp_id NULL, asi que nunca se podia enviar nada)."""
    emp_id = get_emp_id()
    usu_id = getattr(g, 'usu_id', None)
    data = request.get_json(silent=True) or {}
    subscription = data.get('subscription')
    if not isinstance(subscription, dict):
        return jsonify({'success': False, 'error': 'Missing subscription'}), 400
    endpoint = str(subscription.get('endpoint') or '')
    keys = subscription.get('keys') or {}
    if not endpoint.startswith('https://') or len(endpoint) > 1000 or not keys.get('p256dh') or not keys.get('auth'):
        return jsonify({'success': False, 'error': 'Suscripcion invalida'}), 400
    try:
        # Un navegador = una suscripcion: si el endpoint ya existia (otro
        # usuario en el mismo navegador) se reasigna al usuario actual.
        execute('DELETE FROM PUSH_SUBSCRIPTIONS WHERE endpoint=?', [endpoint])
        execute(
            'INSERT INTO PUSH_SUBSCRIPTIONS (emp_id, user_id, endpoint, p256dh, auth) VALUES (?, ?, ?, ?, ?)',
            [emp_id, str(usu_id), endpoint, str(keys.get('p256dh'))[:200], str(keys.get('auth'))[:100]]
        )
    except Exception as e:
        app.logger.warning(f'Push subscribe error: {e}')
        return jsonify({'success': False, 'error': 'No se pudo guardar la suscripcion'}), 500
    return jsonify({'success': True})


def send_push_notification(emp_id, user_id, title, body, url='/panel-chofer.html'):
    """Web Push a un usuario (VAPID_* desde el entorno)."""
    try:
        from notification_service import send_web_push_to_users
        return send_web_push_to_users(emp_id, [user_id], title, body, url)
    except Exception as e:
        app.logger.warning(f'Web push error: {e}')
        return {'success': False, 'status': 'FALLIDO'}

# ========================================
# BACKUP: Exportación de base de datos
# ========================================


# ========================================
# ALLOWED TABLES (whitelist for f-string queries)
# ========================================
_ALLOWED_TABLES = {
    'TENANTS', 'USUARIOS', 'CHOFERES', 'VEHICULOS', 'CLIENTES_LM', 'PEDIDOS',
    'TRACKING', 'PEDIDO_HISTORIAL', 'INCIDENCIAS', 'EMPRESAS',
    'DRIVER_CASH_HOLDINGS', 'DRIVER_SETTLEMENTS', 'SETTLEMENT_LINE_ITEMS',
    'NOTIFICACIONES', 'LEGAL_ACCEPTANCE', 'TENANT_FISCAL_CONFIG',
    'PUSH_SUBSCRIPTIONS', 'TENANT_PAYMENT_METHODS', 'FISCAL_INVOICES',
    'FISCAL_CONFIG', 'FISCAL_DOCUMENTS', 'TENANTS', 'CLIENTES',
    'PAGOS_TRANSACCIONES', 'CFDI_FACTURAS',
}


@app.route('/api/cron/backup', methods=['POST'])
def cron_backup():
    """Export tenant-scoped tables as JSON for backup. Auth via CRON_API_KEY.
    Backs up only the tenant identified by emp_id query param, or all tenants if not specified.
    """
    key = request.headers.get('X-Cron-Key') or request.args.get('key')
    expected = os.environ.get('CRON_API_KEY', '')
    if not expected or not key or not _hmac.compare_digest(key, expected):
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        emp_id = request.args.get('emp_id')
        tables = ['USUARIOS', 'CHOFERES', 'VEHICULOS', 'CLIENTES_LM', 'PEDIDOS',
                  'TRACKING', 'PEDIDO_HISTORIAL', 'INCIDENCIAS', 'NOTIFICACIONES']
        backup = {'timestamp': datetime.now().isoformat(), 'tables': {}}
        for table in tables:
            if table not in _ALLOWED_TABLES:
                continue
            try:
                if emp_id:
                    data = query(f'SELECT * FROM {table} WHERE EMP_ID=%s LIMIT 10000', [int(emp_id)])
                else:
                    data = query(f'SELECT * FROM {table} LIMIT 5000', [])
                backup['tables'][table] = data
            except Exception:
                backup['tables'][table] = []
        backup['emp_id_filter'] = emp_id
        return jsonify({'success': True, 'backup': backup, 'size': len(json.dumps(backup, default=str))})
    except Exception:
        return jsonify({'error': 'Backup failed'}), 500


@app.route('/api/cron/backup/download', methods=['GET'])
def cron_backup_download():
    """Download backup as JSON file."""
    key = request.args.get('key')
    expected = os.environ.get('CRON_API_KEY', '')
    if not expected or not key or not _hmac.compare_digest(key, expected):
        return jsonify({'error': 'Unauthorized'}), 401
    try:
        emp_id = request.args.get('emp_id')
        tables = ['USUARIOS', 'CHOFERES', 'VEHICULOS', 'CLIENTES_LM', 'PEDIDOS',
                  'TRACKING', 'PEDIDO_HISTORIAL', 'INCIDENCIAS', 'NOTIFICACIONES']
        backup = {'timestamp': datetime.now().isoformat(), 'version': '1.0', 'tables': {}}
        for table in tables:
            if table not in _ALLOWED_TABLES:
                continue
            try:
                if emp_id:
                    data = query(f'SELECT * FROM {table} WHERE EMP_ID=%s LIMIT 10000', [int(emp_id)])
                else:
                    data = query(f'SELECT * FROM {table} LIMIT 5000', [])
                backup['tables'][table] = data
            except Exception:
                backup['tables'][table] = []
        filename = f'lastmile_backup_{datetime.now().strftime("%Y%m%d_%H%M%S")}.json'
        return Response(
            json.dumps(backup, default=str, ensure_ascii=False),
            mimetype='application/json',
            headers={'Content-Disposition': f'attachment; filename={filename}'}
        )
    except Exception:
        return jsonify({'error': 'Backup failed'}), 500


# Estado por conexion Socket.IO. Flask-SocketIO crea un objeto `request`
# NUEVO para cada evento, asi que lo que se guardaba en `request.emp_id_ws`
# durante `connect` ya no existia en `subscribe`/`gps_update`: el chequeo de
# tenant nunca corria. Se guarda aqui, por sid, la identidad verificada.
_ws_sessions = {}
_WS_FLEET_ROLES = ('admin', 'operacion', 'chofer', 'superadmin')


def _ws_identity():
    return _ws_sessions.get(request.sid) or {}


def _ws_tracking_order(tracking_token):
    """Valida un token de tracking de cliente final (CLIF_TOKEN_TRACKING) y
    devuelve (ped_id, emp_id) del pedido, o None. El pedido debe existir en el
    mismo tenant que registro el token."""
    if not tracking_token or not isinstance(tracking_token, str) or len(tracking_token) > 128:
        return None
    try:
        rows = query('''SELECT CF.PED_ID, CF.EMP_ID FROM CLIENTE_FINAL CF
                        JOIN PEDIDOS P ON P.PED_ID = CF.PED_ID AND P.EMP_ID = CF.EMP_ID
                        WHERE CF.CLIF_TOKEN_TRACKING = ?''', [tracking_token])
    except Exception:
        return None
    if not rows:
        return None
    return int(rows[0]['PED_ID']), int(rows[0]['EMP_ID'])


@socketio.on('connect')
def handle_connect(auth=None):
    from auth import verify_access_token
    token = None
    # Prefer auth dict (Socket.IO 5.x+), fallback to query param for backward compat
    if isinstance(auth, dict):
        token = auth.get('token') or ''
    if not token:
        auth_data = getattr(request, 'auth', None)
        if isinstance(auth_data, dict):
            token = auth_data.get('token', '')
    if not token:
        token = request.args.get('token', '')
    # Conexion anonima SOLO para el tracking del cliente final: no puede
    # entrar a ninguna sala hasta presentar un token de tracking valido.
    is_client_tracking = request.args.get('client', '') == '1'
    # Solo un token de ACCESO vigente (firma, tipo, blacklist, usuario activo y
    # version de token) identifica al socket; un refresh token no sirve.
    ident = verify_access_token(token) if token else None
    if not ident and not is_client_tracking:
        print(f'[WS] Client rejected (no valid token): {request.sid}')
        return False
    _ws_sessions[request.sid] = {
        'usu_id': ident.get('usu_id') if ident else None,
        'emp_id': ident.get('emp_id') if ident else None,
        'rol': ident.get('rol') if ident else None,
        'orders': set(),
    }
    print(f'[WS] Client connected: {request.sid} user={_ws_sessions[request.sid]["usu_id"] or "anonymous"}')


@socketio.on('disconnect')
def handle_disconnect(*args):
    _ws_sessions.pop(request.sid, None)
    print(f'[WS] Client disconnected: {request.sid}')


@socketio.on('subscribe')
def handle_subscribe(data):
    """Une al socket a la sala de su flota (emp_<id>). Solo con un JWT
    verificado de un rol de flota y del MISMO tenant (superadmin: cualquiera).
    Un anonimo o un token de otro tenant no entra (antes recibia nombre y GPS
    de los choferes de cualquier empresa)."""
    ident = _ws_identity()
    rol = ident.get('rol')
    if not ident.get('emp_id') or rol not in _WS_FLEET_ROLES:
        emit('subscribe_error', {'error': 'No autorizado'})
        return
    try:
        emp_id = int((data or {}).get('emp_id') or ident['emp_id'])
    except (TypeError, ValueError):
        emit('subscribe_error', {'error': 'emp_id invalido'})
        return
    if rol != 'superadmin' and emp_id != int(ident['emp_id']):
        print(f'[WS] Unauthorized subscribe: {request.sid} tried emp_{emp_id}')
        emit('subscribe_error', {'error': 'No autorizado'})
        return
    room = f'emp_{emp_id}'
    join_room(room)
    emit('subscribed', {'room': room})
    print(f'[WS] Client {request.sid} subscribed to room {room}')


@socketio.on('unsubscribe')
def handle_unsubscribe(data):
    emp_id = (data or {}).get('emp_id')
    if emp_id:
        room = f'emp_{emp_id}'
        leave_room(room)


@socketio.on('gps_update')
def handle_gps_update(data):
    ident = _ws_identity()
    data = data or {}
    cho_id = data.get('choId')
    client_rol = ident.get('rol')
    if not ident.get('emp_id') or client_rol not in ('admin', 'chofer', 'operacion', 'superadmin') or not cho_id:
        return
    emp_id = int(ident['emp_id'])
    if client_rol == 'superadmin' and data.get('emp_id'):
        emp_id = int(data.get('emp_id'))
    elif data.get('emp_id') and int(data.get('emp_id')) != emp_id:
        print(f'[WS] Unauthorized GPS update: {request.sid} tried emp_{data.get("emp_id")}')
        return
    try:
        cho = query('SELECT CHO_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_USU_ID FROM CHOFERES WHERE CHO_ID = ? AND EMP_ID = ?',
                    [cho_id, emp_id])
    except Exception:
        cho = query('SELECT CHO_ID, CHO_NOMBRE, CHO_APELLIDO FROM CHOFERES WHERE CHO_ID = ? AND EMP_ID = ?',
                    [cho_id, emp_id])
    if not cho:
        return
    # Un chofer solo reporta su propia posicion (si su usuario esta ligado).
    if client_rol == 'chofer' and cho[0].get('CHO_USU_ID') and int(cho[0]['CHO_USU_ID']) != int(ident.get('usu_id') or 0):
        return
    try:
        execute(
            '''INSERT INTO TRACKING (EMP_ID, CHO_ID, VEH_ID, TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_RUMBO, TRK_BATERIA)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            [emp_id, cho_id, data.get('vehId'),
             data.get('latitud'), data.get('longitud'),
             data.get('velocidad', 0), data.get('rumbo', 0), data.get('bateria', 100)]
        )
        room = f'emp_{emp_id}'
        emit('driver_location', {
            'choId': cho_id,
            'nombre': cho[0].get('CHO_NOMBRE') or '',
            'apellido': cho[0].get('CHO_APELLIDO') or '',
            'lat': data.get('latitud'),
            'lng': data.get('longitud'),
            'speed': data.get('velocidad', 0),
            'heading': data.get('rumbo', 0),
            'battery': data.get('bateria', 100),
            'timestamp': datetime.now().isoformat()
        }, room=room)
    except Exception as e:
        print(f'[WS] GPS update error: {e}')


@socketio.on('client_subscribe_order')
def handle_client_subscribe(data):
    """El cliente final se une a order_<PED_ID> SOLO presentando su token de
    tracking (el que recibio por correo/SMS). Los PED_ID son secuenciales:
    aceptar un pedido_id suelto dejaba a cualquiera seguir cualquier pedido.
    Un usuario de flota autenticado puede seguir pedidos de su propio tenant."""
    data = data or {}
    tracking = _ws_tracking_order(data.get('token') or data.get('tracking_token'))
    ped_id = None
    if tracking:
        ped_id = tracking[0]
    else:
        ident = _ws_identity()
        if ident.get('emp_id') and ident.get('rol') in _WS_FLEET_ROLES and data.get('pedido_id'):
            try:
                rows = query('SELECT PED_ID FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?',
                             [int(data.get('pedido_id')), int(ident['emp_id'])])
            except (TypeError, ValueError):
                rows = []
            if rows:
                ped_id = int(rows[0]['PED_ID'])
    if not ped_id:
        emit('subscribe_error', {'error': 'Token de tracking invalido'})
        return
    room = f'order_{ped_id}'
    join_room(room)
    sess = _ws_sessions.get(request.sid)
    if sess is not None:
        sess['orders'].add(ped_id)
    emit('subscribed', {'room': room})
    print(f'[WS] Client subscribed to order {room}')


@socketio.on('client_unsubscribe_order')
def handle_client_unsubscribe(data):
    pedido_id = (data or {}).get('pedido_id')
    if pedido_id:
        room = f'order_{pedido_id}'
        leave_room(room)


# ========================================
# RATE LIMITING: 200 req/min por IP general, 10/min para auth
# Intenta Redis para multi-worker, fallback a memory
# ========================================
_redis_url = os.environ.get('REDIS_URL', '')
if _redis_url:
    storage_uri = _redis_url
    print(f'[RATELIMIT] Using Redis: {_redis_url[:30]}...')
else:
    storage_uri = "memory://"
    print('[RATELIMIT] Using in-memory (single-worker only). Set REDIS_URL for multi-worker.')


def _jwt_tenant():
    """Tenant de un access token bien firmado en el header (sin ir a la BD).

    El limiter corre ANTES del gate de auth, asi que g.emp_id aun no existe:
    por eso antes el cupo por tenant nunca aplicaba."""
    header = request.headers.get('Authorization', '')
    if not header.startswith('Bearer '):
        return None
    from auth import decode_token
    payload = decode_token(header[7:].strip())
    if payload and payload.get('type') == 'access' and payload.get('emp_id'):
        return payload['emp_id']
    return None


def _rate_limit_key():
    """Cupo por tenant si viene un access token valido; si no, por IP real (ProxyFix)."""
    try:
        emp = _jwt_tenant()
        if emp:
            return f'tenant:{emp}'
    except Exception:
        pass
    return get_remote_address()


def _default_rate_limit():
    """Un tenant reparte su cupo entre todos sus usuarios/choferes: mas holgado."""
    try:
        if _jwt_tenant():
            return os.environ.get('RATELIMIT_TENANT_DEFAULT', '1200 per minute')
    except Exception:
        pass
    return os.environ.get('RATELIMIT_IP_DEFAULT', '300 per minute')


limiter = Limiter(
    _rate_limit_key,
    app=app,
    default_limits=[_default_rate_limit],
    storage_uri=storage_uri,
)

# ========================================
# LOGGING: Rotating file + console
# ========================================
LOG_DIR = os.path.join(os.path.dirname(__file__), 'logs')
os.makedirs(LOG_DIR, exist_ok=True)

request_logger = logging.getLogger('request')
request_logger.setLevel(logging.INFO)
req_handler = RotatingFileHandler(
    os.path.join(LOG_DIR, 'requests.log'),
    maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8'
)
req_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
request_logger.addHandler(req_handler)

error_logger = logging.getLogger('error')
error_logger.setLevel(logging.ERROR)
err_handler = RotatingFileHandler(
    os.path.join(LOG_DIR, 'errors.log'),
    maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8'
)
err_handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
error_logger.addHandler(err_handler)

console_handler = logging.StreamHandler()
console_handler.setFormatter(logging.Formatter('%(asctime)s %(message)s', datefmt='%H:%M:%S'))
request_logger.addHandler(console_handler)

# ========================================
# AUDIT LOGGING: Sensitive operations tracking
# ========================================
audit_logger = logging.getLogger('audit')
audit_logger.setLevel(logging.INFO)
audit_handler = RotatingFileHandler(
    os.path.join(LOG_DIR, 'audit.log'),
    maxBytes=5 * 1024 * 1024, backupCount=10, encoding='utf-8'
)
audit_handler.setFormatter(logging.Formatter('%(asctime)s [AUDIT] %(message)s'))
audit_logger.addHandler(audit_handler)


def log_audit(action, details=None, tabla=None, registro_id=None):
    """Log a sensitive operation for audit trail (file + DB)."""
    user = getattr(g, 'usuario', 'system')
    if getattr(g, 'soporte', None):
        # Sesion de soporte: la bitacora dice quien actuo de verdad.
        user = f'{user} [soporte: {g.soporte}]'
    emp = getattr(g, 'emp_id', None)
    ip = request.remote_addr or '-'
    msg = f'action={action} user={user} emp={emp} ip={ip}'
    if details:
        msg += f' details={details}'
    audit_logger.info(msg)
    # Also write to AUDIT_LOG DB table
    try:
        if emp:
            execute(
                "INSERT INTO AUDIT_LOG (EMP_ID, AUD_USUARIO, AUD_ACCION, AUD_TABLA, AUD_REGISTRO_ID, AUD_DETALLE, AUD_IP) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [emp, user, action, tabla, registro_id, str(details)[:500] if details else None, ip]
            )
    except Exception as e:
        print(f'[AUDIT] DB write failed: {e}')


def safe_error(e, action='operation'):
    """Return a safe error response without leaking internals. Log details server-side."""
    import traceback as _tb
    err_id = f'{action}_{int(time.time() * 1000) % 100000}'
    print(f'[ERROR] {err_id}: {type(e).__name__}: {e}')
    print(f'[ERROR] {err_id} trace: {_tb.format_exc()[:500]}')
    is_prod = os.environ.get('FLASK_ENV') == 'production' or os.environ.get('RENDER')
    detail = str(e)[:80] if not is_prod else f'Error interno (ref: {err_id})'
    return jsonify({'success': False, 'error': detail}), 500


# ========================================
# DATABASE: Auto-detect SQLite or PostgreSQL via DATABASE_URL
# ========================================

def _seed_demo_enabled():
    """Los datos demo (admin/admin123, operador, choferes y clientes de prueba)
    solo se siembran si se pide con SEED_DEMO=true. Antes se sembraban en
    cualquier BD vacia, incluido el PostgreSQL de produccion."""
    return os.environ.get('SEED_DEMO', '').strip().lower() in ('1', 'true', 'yes', 'si')


# Auto-initialize database on first run
db_info = get_db_info()
if db_info['type'] == 'SQLite':
    DATA_DIR = os.environ.get('DATA_DIR', os.path.dirname(os.path.abspath(__file__)))
    DB_PATH = os.path.join(DATA_DIR, 'lastmile.db')

    if not os.path.exists(DB_PATH):
        print(f'[DB] First run - initializing SQLite database at {DB_PATH}')
        seeded = False
        if _seed_demo_enabled():
            try:
                from seed import seed
                seed()
                seeded = True
            except Exception as e:
                print(f'[DB] Seed failed ({e}), falling back to schema only')
        if not seeded:
            from database import init_db
            init_db()
    elif check_empty() and _seed_demo_enabled():
        print('[DB] Database exists but is empty - running seed (SEED_DEMO=true)...')
        try:
            from seed import seed
            seed()
        except Exception as e:
            print(f'[DB] Seed failed: {e}')
    # Migraciones SQLite (columnas de lockout, verificacion, COD, etc.): la
    # semilla demo crea sus propias tablas sin ellas. init_db es idempotente.
    try:
        from database import init_db
        init_db()
    except Exception as e:
        print(f'[DB] SQLite migrations skipped: {e}')
else:
    # PostgreSQL: initialize schema; datos demo solo con SEED_DEMO=true
    init_schema()
    if check_empty():
        if _seed_demo_enabled():
            print('[DB] PostgreSQL empty - running demo seed (SEED_DEMO=true)...')
            try:
                from seed import seed_pg
                seed_pg()
            except Exception as e:
                print(f'[DB] PG seed skipped ({e}). Run: python migrate_to_pg.py DATABASE_URL')
        else:
            print('[DB] PostgreSQL vacio: sin datos demo (SEED_DEMO no activo). '
                  'Crea el superadmin con SUPERADMIN_USER/SUPERADMIN_PASS.')

# El catalogo de planes no es demo: se asegura siempre (solo si la tabla esta vacia).
try:
    from seed import seed_catalogo_planes
    seed_catalogo_planes()
except Exception as e:
    print(f'[DB] Catalogo de planes omitido: {e}')

    # Auto-add billing columns if missing
    try:
        from payment_service import ensure_billing_columns
        ensure_billing_columns()
    except Exception as e:
        print(f'[DB] Billing columns check skipped: {e}')

    # El resto de las migraciones ensure_*() se definen mas abajo en este mismo
    # archivo -- llamarlas aca (antes de que Python llegue a esas lineas `def`)
    # da NameError. Se disparan en _run_deferred_postgres_migrations(), invocada
    # al final del archivo una vez que todas las funciones ya existen.

# Cobro SaaS: columnas/tablas nuevas y SAAS_PLANES como fuente unica de planes
# (idempotente; corre en Postgres y en SQLite).
try:
    from saas_billing import ensure_saas_billing_schema
    ensure_saas_billing_schema()
except Exception as e:
    print(f'[DB] SaaS billing schema check skipped: {e}')


def ensure_chofer_usu_id_column():
    """Add CHO_USU_ID (link to USUARIOS) to CHOFERES if it doesn't exist."""
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    run_setup_sql([
        "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_USU_ID INTEGER REFERENCES USUARIOS(USU_ID)",
        "CREATE INDEX IF NOT EXISTS idx_choferes_usu_id ON CHOFERES(CHO_USU_ID)",
    ])


def ensure_saas_config_table():
    """Create SaaS configuration table if it doesn't exist."""
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    run_setup_sql([
        """CREATE TABLE IF NOT EXISTS SAAS_CONFIG (
            CONFIG_ID SERIAL PRIMARY KEY,
            CONFIG_KEY TEXT UNIQUE NOT NULL,
            CONFIG_VALUE TEXT,
            CONFIG_TYPE TEXT DEFAULT 'text',
            UPDATED_AT TIMESTAMP DEFAULT NOW()
        )""",
    ])


def ensure_tickets_table():
    """Create support tickets table if it doesn't exist."""
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    run_setup_sql([
        """CREATE TABLE IF NOT EXISTS TICKETS (
            TICKET_ID SERIAL PRIMARY KEY,
            EMP_ID INTEGER NOT NULL,
            TICKET_NUM TEXT UNIQUE,
            TICKET_ASUNTO TEXT NOT NULL,
            TICKET_DESCRIPCION TEXT,
            TICKET_ESTADO TEXT DEFAULT 'ABIERTO',
            TICKET_PRIORIDAD TEXT DEFAULT 'MEDIA',
            TICKET_CATEGORIA TEXT DEFAULT 'GENERAL',
            TICKET_CREADO_POR INTEGER,
            TICKET_ASIGNADO_A INTEGER,
            TICKET_FECHA_CREACION TIMESTAMP DEFAULT NOW(),
            TICKET_FECHA_ACTUALIZACION TIMESTAMP DEFAULT NOW(),
            TICKET_FECHA_CIERRE TIMESTAMP,
            TICKET_RESPUESTA TEXT)""",
        "CREATE INDEX IF NOT EXISTS idx_tickets_emp ON TICKETS(EMP_ID)",
    ])


def ensure_lockout_columns():
    """Add account lockout and email verification columns if they don't exist."""
    if not USE_POSTGRES:
        return
    # Lockout columns
    try:
        execute("ALTER TABLE USUARIOS ADD COLUMN IF NOT EXISTS USU_FAILED_ATTEMPTS INTEGER DEFAULT 0")
    except Exception:
        pass
    try:
        execute("ALTER TABLE USUARIOS ADD COLUMN IF NOT EXISTS USU_LOCKED_UNTIL TIMESTAMP")
    except Exception:
        pass
    try:
        execute("ALTER TABLE USUARIOS ADD COLUMN IF NOT EXISTS USU_LAST_FAILED_AT TIMESTAMP")
    except Exception:
        pass
    # Email verification columns
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_EMAIL_VERIFIED TEXT DEFAULT 'N'")
    except Exception:
        pass
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_VERIFICATION_TOKEN TEXT")
    except Exception:
        pass
    try:
        execute("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_VERIFICATION_EXPIRES TIMESTAMP")
    except Exception:
        pass
    # Auto-verify existing users created before email verification was added
    try:
        execute("UPDATE EMPRESAS SET EMP_EMAIL_VERIFIED='S' WHERE EMP_EMAIL_VERIFIED='N' AND EMP_VERIFICATION_TOKEN IS NULL")
    except Exception:
        pass


def ensure_cod_columns():
    """Add COD columns and tables if they don't exist."""
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    statements = [
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_MONEDA TEXT DEFAULT 'MXN'",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_TIPO_ENVIO TEXT DEFAULT 'ESTANDAR'",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_PAGO_ESTATUS TEXT DEFAULT 'PENDIENTE'",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_PAGO_FECHA TIMESTAMP",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_CANTIDAD_COBRADA REAL DEFAULT 0",
        """CREATE TABLE IF NOT EXISTS DRIVER_CASH_HOLDINGS (
            HOLDING_ID SERIAL PRIMARY KEY,
            EMP_ID INTEGER NOT NULL, CHO_ID INTEGER NOT NULL, PED_ID INTEGER NOT NULL,
            CASH_MONTO REAL NOT NULL, CASH_MONEDA TEXT DEFAULT 'MXN',
            CASH_ESTADO TEXT DEFAULT 'HOLDING', CASH_FECHA_COBRO TIMESTAMP DEFAULT NOW(),
            CASH_FECHA_DEPOSITO TIMESTAMP, CASH_NOTAS TEXT, CASH_DEPOSITO_REF TEXT)""",
        """CREATE TABLE IF NOT EXISTS DRIVER_SETTLEMENTS (
            SETTLE_ID SERIAL PRIMARY KEY,
            EMP_ID INTEGER NOT NULL, CHO_ID INTEGER NOT NULL,
            SETTLE_FECHA_INICIO TIMESTAMP NOT NULL, SETTLE_FECHA_FIN TIMESTAMP NOT NULL,
            SETTLE_TOTAL_PEDIDOS INTEGER DEFAULT 0, SETTLE_TOTAL_COD REAL DEFAULT 0,
            SETTLE_TOTAL_COMISION REAL DEFAULT 0, SETTLE_TOTAL_A_DEPOSITAR REAL DEFAULT 0,
            SETTLE_DEPOSITADO REAL DEFAULT 0, SETTLE_FECHA_DEPOSITO TIMESTAMP,
            SETTLE_ESTATUS TEXT DEFAULT 'PENDIENTE', SETTLE_CREATED TIMESTAMP DEFAULT NOW(),
            SETTLE_NOTAS TEXT)""",
        """CREATE TABLE IF NOT EXISTS SETTLEMENT_LINE_ITEMS (
            SLI_ID SERIAL PRIMARY KEY, SETTLE_ID INTEGER NOT NULL, PED_ID INTEGER NOT NULL,
            SLI_MONTO_ESPERADO REAL NOT NULL, SLI_MONTO_COBRADO REAL DEFAULT 0,
            SLI_DIFERENCIA REAL DEFAULT 0, SLI_ESTADO TEXT DEFAULT 'PENDIENTE')""",
        """CREATE TABLE IF NOT EXISTS NOTIFICACIONES (
            NOT_ID SERIAL PRIMARY KEY, EMP_ID INTEGER,
            NOT_TIPO TEXT, NOT_MENSAJE TEXT, NOT_ESTADO TEXT DEFAULT 'PENDIENTE',
            PED_ID INTEGER, NOT_CREATED TIMESTAMP DEFAULT NOW())""",
    ]
    run_setup_sql(statements)


def ensure_views():
    """Create critical views independently of init_schema.
    If init_schema fails (e.g. a later statement errors), views won't be created.
    This function ensures they exist regardless."""
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    views = [
        ("V_PEDIDOS_COMPLETO", """CREATE OR REPLACE VIEW V_PEDIDOS_COMPLETO AS
            SELECT p.*, e.EMP_NOMBRE,
                (SELECT COUNT(*) FROM PEDIDO_HISTORIAL h WHERE h.PED_ID = p.PED_ID) as TOTAL_MOVIMIENTOS
            FROM PEDIDOS p
            LEFT JOIN EMPRESAS e ON p.EMP_ID = e.EMP_ID"""),
        ("V_RENDIMIENTO_CHOFERES", """CREATE OR REPLACE VIEW V_RENDIMIENTO_CHOFERES AS
            SELECT c.CHO_ID, c.EMP_ID, c.CHO_NOMBRE, c.CHO_APELLIDO,
                (SELECT COUNT(*) FROM PEDIDOS p WHERE p.CHO_ID = c.CHO_ID AND p.EMP_ID = c.EMP_ID AND p.PED_ESTADO = 'ENTREGADO') as ENTREGAS_REALIZADAS,
                (SELECT COUNT(*) FROM PEDIDOS p WHERE p.CHO_ID = c.CHO_ID AND p.EMP_ID = c.EMP_ID) as TOTAL_ASIGNACIONES,
                CASE WHEN (SELECT COUNT(*) FROM PEDIDOS p WHERE p.CHO_ID = c.CHO_ID AND p.EMP_ID = c.EMP_ID) > 0
                    THEN ROUND(CAST((SELECT COUNT(*) FROM PEDIDOS p WHERE p.CHO_ID = c.CHO_ID AND p.EMP_ID = c.EMP_ID AND p.PED_ESTADO = 'ENTREGADO') AS NUMERIC) * 100.0 / (SELECT COUNT(*) FROM PEDIDOS p WHERE p.CHO_ID = c.CHO_ID AND p.EMP_ID = c.EMP_ID), 1)
                    ELSE 0 END as TASA_EXITO,
                (SELECT AVG(CASE WHEN p.PED_FECHA_ENTREGA_REAL IS NOT NULL AND p.PED_FECHA_RECOLECTA IS NOT NULL
                    THEN EXTRACT(EPOCH FROM (p.PED_FECHA_ENTREGA_REAL::timestamp - p.PED_FECHA_RECOLECTA::timestamp)) / 3600
                    ELSE NULL END)
                    FROM PEDIDOS p WHERE p.CHO_ID = c.CHO_ID AND p.EMP_ID = c.EMP_ID AND p.PED_ESTADO = 'ENTREGADO') as PROMEDIO_HORAS,
                (SELECT COALESCE(SUM(t.TRK_VELOCIDAD), 0) / CASE WHEN COUNT(t.TRK_ID) > 0 THEN COUNT(t.TRK_ID) ELSE 1 END
                    FROM TRACKING t WHERE t.CHO_ID = c.CHO_ID AND t.EMP_ID = c.EMP_ID) as VELOCIDAD_PROMEDIO
            FROM CHOFERES c"""),
        ("V_DASHBOARD_RESUMEN", """CREATE OR REPLACE VIEW V_DASHBOARD_RESUMEN AS
            SELECT e.EMP_ID, e.EMP_NOMBRE,
                (SELECT COUNT(*) FROM PEDIDOS p WHERE p.EMP_ID = e.EMP_ID AND p.PED_FECHA_PEDIDO >= CURRENT_DATE) as PEDIDOS_HOY,
                (SELECT COUNT(*) FROM PEDIDOS p WHERE p.EMP_ID = e.EMP_ID AND p.PED_ESTADO = 'EN_RUTA') as EN_RUTA,
                (SELECT COUNT(*) FROM PEDIDOS p WHERE p.EMP_ID = e.EMP_ID AND p.PED_ESTADO = 'ENTREGADO' AND p.PED_FECHA_PEDIDO >= CURRENT_DATE) as ENTREGADOS_HOY,
                (SELECT COALESCE(SUM(p2.PED_COSTO_TOTAL), 0) FROM PEDIDOS p2 WHERE p2.EMP_ID = e.EMP_ID AND p2.PED_ESTADO = 'ENTREGADO') as INGRESOS_MES
            FROM EMPRESAS e"""),
    ]
    for name, ddl in views:
        try:
            run_setup_sql([ddl])
            print(f'[DB] View ensured: {name}')
        except Exception as e:
            print(f'[DB] View FAIL [{name}]: {e}')


def ensure_gps_columns():
    """Add GPS and rating columns if missing."""
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    run_setup_sql([
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_LATITUD REAL",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_LONGITUD REAL",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_CALIFICACION INTEGER",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_COMENTARIO TEXT",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_TOKEN TEXT",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_NOTAS TEXT",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_MONEDA TEXT DEFAULT 'MXN'",
        "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_LAT_ACTUAL REAL",
        "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_LNG_ACTUAL REAL",
    ])


def ensure_cliente_fiscal_columns():
    """Regimen fiscal y uso de CFDI del cliente (migracion 008).

    Sin estas dos columnas, cfdi_service.py timbraba a todos con regimen '601'
    (Personas Morales) y el SAT rechazaba la factura de cualquier cliente
    persona fisica o en RESICO.
    """
    if not USE_POSTGRES:
        return
    from db import run_setup_sql
    run_setup_sql([
        "ALTER TABLE CLIENTES_LM ADD COLUMN IF NOT EXISTS CLI_REGIMEN_FISCAL TEXT",
        "ALTER TABLE CLIENTES_LM ADD COLUMN IF NOT EXISTS CLI_USO_CFDI TEXT",
        "ALTER TABLE CFDI_FACTURAS ALTER COLUMN FAC_RECEPTOR_REGIMEN DROP DEFAULT",
        "ALTER TABLE CFDI_FACTURAS ALTER COLUMN FAC_RECEPTOR_CP DROP DEFAULT",
    ])


def _ensure_panel_columns():
    from paneles import ensure_panel_columns
    ensure_panel_columns()


def _run_deferred_postgres_migrations():
    """Corre las migraciones ensure_*() de PostgreSQL que dependen de columnas
    dinamicas. Se invoca aca (justo despues de que todas quedan definidas)
    en vez de en el bloque de inicializacion de mas arriba en el archivo,
    porque ese bloque corre a nivel de modulo ANTES de llegar a estas
    definiciones `def` -- llamarlas ahi da NameError y la migracion se salta
    en silencio (asi paso con CHO_USU_ID, lockout, COD, views, GPS, tickets
    y SaaS config, todas fallando con "is not defined" en produccion)."""
    if not USE_POSTGRES:
        return
    migrations = [
        ('Lockout columns', ensure_lockout_columns),
        ('COD columns', ensure_cod_columns),
        ('Views', ensure_views),
        ('GPS columns', ensure_gps_columns),
        ('Tickets table', ensure_tickets_table),
        ('SaaS config table', ensure_saas_config_table),
        ('CHO_USU_ID column', ensure_chofer_usu_id_column),
        ('Cliente fiscal columns', ensure_cliente_fiscal_columns),
        ('Esquema movil/COD/avisos', ensure_esquema_movil),
        ('Panel columns', _ensure_panel_columns),
    ]
    for label, fn in migrations:
        try:
            fn()
        except Exception as e:
            print(f'[DB] {label} check skipped: {e}')


_run_deferred_postgres_migrations()
if not USE_POSTGRES:
    try:
        ensure_esquema_movil()
    except Exception as _e:
        print(f'[DB] Esquema movil check skipped: {_e}')
    try:
        _ensure_panel_columns()
    except Exception as _e:
        print(f'[DB] Panel columns check skipped: {_e}')

if not USE_POSTGRES:
    try:
        from database import ensure_tenant_views
        ensure_tenant_views()
    except Exception as _tv_err:
        print(f'[DB] tenant views check skipped: {_tv_err}')


def ensure_security_tables():
    """Migraciones de sesiones y login (PostgreSQL y SQLite): USU_TOKEN_VERSION,
    TOKEN_BLACKLIST, LOGIN_ATTEMPTS. Idempotente; corre en cada arranque."""
    from auth import ensure_auth_tables
    from login_throttle import ensure_login_attempts_table
    for label, fn in (('Auth tables', ensure_auth_tables),
                      ('Login attempts table', ensure_login_attempts_table)):
        try:
            fn()
        except Exception as e:
            print(f'[DB] {label} check skipped: {e}')


ensure_security_tables()

try:
    # Idioma de empresa / usuario / cliente (EMP_IDIOMA, USU_IDIOMA, CLI_IDIOMA).
    from idiomas import ensure_columnas as _ensure_columnas_idioma
    _ensure_columnas_idioma()
except Exception as _e:
    print(f'[DB] Idioma columns check skipped: {_e}')

try:
    # Pais de la empresa (EMP_PAIS, zona, moneda, unidades) y precios por moneda.
    from paises import ensure_columnas as _ensure_columnas_pais
    _ensure_columnas_pais()
    from precios_mundo import ensure_tabla as _ensure_precios_moneda
    _ensure_precios_moneda()
    from factura_generica import ensure_tabla as _ensure_facturas_genericas
    _ensure_facturas_genericas()
except Exception as _e:
    print(f'[DB] Pais columns check skipped: {_e}')

try:
    # Empresas de prueba del superadmin (EMP_ES_PRUEBA): no cobran, no cuentan
    # en metricas y sus avisos se simulan (datos_prueba.py).
    from datos_prueba import ensure_columnas as _ensure_columnas_prueba
    _ensure_columnas_prueba()
except Exception as _e:
    print(f'[DB] Datos de prueba column check skipped: {_e}')

try:
    # Facturacion/cobros/conciliacion: idempotente, corre en PostgreSQL y SQLite.
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
except Exception as _e:
    print(f'[DB] Finanzas schema check skipped: {_e}')


def get_emp_id():
    """Tenant de la request, derivado del TOKEN verificado (nunca del header)."""
    return getattr(g, 'emp_id', None)


def _moneda_emp(emp_id):
    """Moneda de operacion de la empresa (MXN para las de Mexico, como siempre)."""
    try:
        from paises import moneda_empresa
        return moneda_empresa(emp_id)
    except Exception:
        return 'MXN'


def get_rol():
    """Rol del usuario autenticado, derivado del token."""
    return getattr(g, 'rol', None)


def _limite_plan(recurso, incremento=1, emp_id=None):
    """Respuesta 402 (con mensaje de upgrade y plan sugerido) si el alta excede
    el plan del tenant; None si cabe. Fuente de limites: SAAS_PLANES."""
    if get_rol() == 'superadmin' and emp_id is None:
        return None
    try:
        from saas_billing import verificar_limite
        err = verificar_limite(emp_id or get_emp_id(), recurso, incremento)
    except Exception as e:
        print(f'[BILLING] verificar_limite({recurso}): {e}')
        return None
    if err:
        return jsonify(err), 402
    return None


# ========================================
# CONTROL DE ACCESO
# ========================================
# Rutas /api publicas: no requieren token.
PUBLIC_API_PATHS = {
    '/api/paises',                # lanzamiento mundial: lista de paises del alta
    '/api/billing/precios',       # precio del plan en la moneda de cada pais (landing y alta)
    '/api/legal/region',          # aviso de privacidad / cookies de la region
    '/api/health',
    '/api/idiomas',
    '/api/auth/login',
    '/api/auth/refresh',
    '/api/auth/forgot-password',
    '/api/auth/verify-reset-code',
    '/api/auth/reset-password',
    '/api/auth/verify-email',
    '/api/auth/resend-verification',
    '/api/docs',
    '/api/onboarding/register',
    '/api/mobile/client/register',
    '/api/saas/planes',
    '/api/billing/planes',
    '/api/billing/webhook/stripe',
    '/api/billing/webhook/mercadopago',
    '/api/pagos/mercado-pago/webhook',
    '/api/whatsapp/webhook',
    '/api/vapid-public-key',
    '/api/legal/documents',
    '/api/legal/consent',
    '/api/legal/accept',
    '/api/legal/age-verify',
    '/api/cliente/rate',          # publico: autenticado por token de tracking
    '/api/ecommerce/webhook',     # publico: autenticado por firma HMAC del tenant
    '/api/branding',
    '/api/ayuda/contacto',        # publico: formulario y chat del centro de ayuda (limitado por IP)
}
# Prefijos publicos: tracking del cliente final por token opaco en la URL.
PUBLIC_API_PREFIXES = ('/api/cliente-final/', '/api/cliente/tracking/', '/api/saas/planes', '/api/webhooks/')
# Endpoint(s) servicio-a-servicio: autenticados por CRON_API_KEY, no por JWT.
CRON_API_PATHS = {'/api/billing/auto-charge', '/api/cron/backup', '/api/cron/backup/download'}
# Con la licencia vencida o pausada por falta de pago, el admin del tenant
# todavia puede ver su estado y pagar para reactivarse solo.
BILLING_REACTIVATION_PATHS = {
    '/api/billing/checkout', '/api/billing/estado', '/api/billing/planes',
    '/api/billing/portal', '/api/billing/pagos',
}
# Lo que cobra o toca la pasarela: cerrado para las empresas de prueba.
# El checkout NO va aqui: una empresa de prueba lo recorre completo y termina en
# un checkout simulado (o en el modo de prueba de la pasarela), sin cobrar.
COBRO_API_PATHS = {
    '/api/billing/portal', '/api/billing/suscripcion', '/api/billing/pago',
    '/api/billing/cancelar', '/api/billing/reanudar',
}
# Cobros a los destinatarios con la pasarela (Stripe: tarjeta, OXXO, SPEI).
COBRO_PEDIDO_RE = re.compile(r'^/api/(pedidos/\d+/pago/[\w-]+|pagos/oxxo|pagos/spei)$')
SOPORTE_RESTRINGIDO_MSG = ('No disponible en una sesión de soporte: no se puede cambiar la contraseña ni el correo '
                           'de esta persona ni cerrar su cuenta')


def _bloqueo_sesion_soporte(path, method):
    """Mensaje si la accion no se permite en una sesion de soporte ("Entrar
    como"); None si se permite."""
    if (path, method) in (('/api/auth/change-password', 'POST'), ('/api/empresa/baja', 'POST')):
        return SOPORTE_RESTRINGIDO_MSG
    if path == '/api/mobile/account' and method in ('DELETE', 'POST'):
        return SOPORTE_RESTRINGIDO_MSG
    data = request.get_json(silent=True) if method in ('PUT', 'PATCH', 'POST') else None
    data = data if isinstance(data, dict) else {}
    if path == '/api/auth/perfil' and method == 'PUT':
        nuevo = str(data.get('email') or '').strip().lower()
        try:
            actual = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID=?", [g.usu_id])
            actual = str((actual[0].get('USU_EMAIL') if actual else '') or '').strip().lower()
        except Exception:
            actual = ''
        if nuevo != actual:
            return SOPORTE_RESTRINGIDO_MSG
    m = re.match(r'^/api/usuarios/(\d+)$', path)
    if m and str(m.group(1)) == str(g.usu_id):
        if method == 'DELETE':
            return SOPORTE_RESTRINGIDO_MSG
        if method in ('PUT', 'PATCH'):
            if data.get('password') or data.get('USU_PASS'):
                return SOPORTE_RESTRINGIDO_MSG
            for k in ('email', 'USU_EMAIL'):
                if k in data:
                    try:
                        actual = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID=?", [g.usu_id])
                        actual = str((actual[0].get('USU_EMAIL') if actual else '') or '').strip().lower()
                    except Exception:
                        actual = ''
                    if str(data.get(k) or '').strip().lower() != actual:
                        return SOPORTE_RESTRINGIDO_MSG
            for k in ('activo', 'USU_ACTIVO'):
                if k in data and _norm_activo(data.get(k)) == 'N':
                    return SOPORTE_RESTRINGIDO_MSG
    return None


# Prefijos de gestion GLOBAL de la plataforma: solo 'superadmin'.
# El admin de un tenant cliente NO puede gestionar otros tenants ni la plataforma.
SUPERADMIN_API_PREFIXES = ('/api/admin/', '/api/saas/')
SETUP_API_PREFIX = '/api/setup/'


def _is_public_api(path, method):
    if method == 'OPTIONS':
        return True  # preflight CORS
    if path in PUBLIC_API_PATHS:
        return True
    return any(path.startswith(p) for p in PUBLIC_API_PREFIXES)


def _licencia_bloqueo_de_token(token):
    """Si un access token bien firmado fue rechazado porque su tenant esta
    suspendido/vencido, devuelve el bloqueo de licencia (para responder con su
    code en vez de un 401 mudo). No autoriza nada."""
    if not token:
        return None
    try:
        from auth import decode_token
        payload = decode_token(token)
        if not payload or payload.get('type') != 'access' or payload.get('rol') == 'superadmin':
            return None
        if not payload.get('emp_id'):
            return None
        from billing_service import licencia_bloqueo
        return licencia_bloqueo(payload['emp_id'])
    except Exception:
        return None


# ========================================
# REQUEST MIDDLEWARE (gate de autenticacion/autorizacion, fail-closed)
# ========================================
@app.before_request
def before_request():
    request.start_time = time.time()
    path = request.path
    method = request.method

    # Rutas no-/api => paginas estaticas / landing (publicas).
    if not path.startswith('/api/'):
        return

    # El saneo del JSON (quitar etiquetas HTML) lo hace SanitizedRequest al
    # leerlo: request.json / get_json() ya devuelven el dato limpio.

    # Endpoints publicos legitimos.
    if _is_public_api(path, method):
        return

    # Cron: autenticado por CRON_API_KEY dentro del propio handler.
    if path in CRON_API_PATHS:
        return

    # A partir de aqui se EXIGE un token valido (access, vigente en BD).
    ident = current_identity()
    if not ident:
        bloqueo = _licencia_bloqueo_de_token(current_token())
        if bloqueo:
            # Sesion cerrada por suspension: se dice por que (las apps cierran sesion con el code).
            return jsonify({'success': False, 'error': bloqueo['mensaje'], 'code': bloqueo['code']}), 403
        return jsonify({'success': False, 'error': 'No autenticado'}), 401
    g.emp_id = ident.get('emp_id')
    g.rol = ident.get('rol')
    g.usu_id = ident.get('usu_id')
    g.usuario = ident.get('usuario', '')
    g.soporte = ident.get('imp_usuario') if ident.get('imp') else None

    # Sesion de soporte ("Entrar como"): no se cambia la contrasena ni el correo
    # de la persona, ni se cierra su cuenta.
    if g.soporte:
        bloqueo = _bloqueo_sesion_soporte(path, method)
        if bloqueo:
            log_audit('soporte_accion_bloqueada', f'{method} {path}', 'USUARIOS', g.usu_id)
            return jsonify({'success': False, 'code': 'SOPORTE_RESTRINGIDO', 'error': bloqueo}), 403

    # Empresa de prueba: aqui no se cobra (ni el plan ni a sus destinatarios).
    if g.emp_id and g.rol != 'superadmin' and (path in COBRO_API_PATHS or COBRO_PEDIDO_RE.match(path)):
        try:
            from datos_prueba import es_prueba
            if es_prueba(g.emp_id):
                return jsonify({'success': False, 'code': 'EMPRESA_DE_PRUEBA',
                                'error': 'Empresa de prueba: aquí no se cobra nada'}), 403
        except Exception:
            pass

    # Endpoints destructivos /api/setup/* (DROP TABLE global): superadmin + ALLOW_SETUP=true.
    if path.startswith(SETUP_API_PREFIX):
        if g.rol != 'superadmin':
            return jsonify({'success': False, 'error': 'No autorizado'}), 403
        if os.environ.get('ALLOW_SETUP', '').lower() != 'true':
            return jsonify({'success': False, 'error': 'Setup deshabilitado (ALLOW_SETUP no activo)'}), 403
    # Gestion global de la plataforma (/api/admin/*, /api/saas/*): solo superadmin.
    elif any(path.startswith(p) for p in SUPERADMIN_API_PREFIXES):
        if g.rol != 'superadmin':
            return jsonify({'success': False, 'error': 'No autorizado'}), 403

    # Anti-IDOR: si la URL trae emp_id, solo el superadmin accede a otros tenants.
    view_args = request.view_args or {}
    if 'emp_id' in view_args and g.rol != 'superadmin':
        try:
            if int(view_args['emp_id']) != int(g.emp_id):
                return jsonify({'success': False, 'error': 'No autorizado'}), 403
        except (ValueError, TypeError):
            return jsonify({'success': False, 'error': 'No autorizado'}), 403

    # Maintenance mode: block all non-superadmin API requests
    if g.rol != 'superadmin':
        try:
            rows = query("SELECT CONFIG_VALUE FROM SAAS_CONFIG WHERE CONFIG_KEY = 'maintenance_mode' LIMIT 1")
            if rows and rows[0]['CONFIG_VALUE'].lower() in ('true', '1', 'yes'):
                return jsonify({'success': False, 'error': 'Sistema en mantenimiento. Intente mas tarde.'}), 503
        except Exception:
            pass  # table might not exist yet

    # Gate de LICENCIA: empresa suspendida/vencida no opera apps ni panel (fail-closed).
    # Superadmin y logout quedan exentos.
    if g.rol != 'superadmin' and g.emp_id and path not in ('/api/auth/logout', '/api/mobile/account'):
        try:
            from billing_service import licencia_bloqueo
            bloqueo = licencia_bloqueo(g.emp_id)
            if bloqueo and not (bloqueo.get('pagable') and g.rol == 'admin'
                                and path in BILLING_REACTIVATION_PATHS):
                return jsonify({
                    'success': False,
                    'error': bloqueo['mensaje'],
                    'code': bloqueo['code'],
                    'pagable': bool(bloqueo.get('pagable')),
                }), 403
        except Exception:
            pass  # no cortar la plataforma por un error transitorio de billing

    # Contexto de tenant para RLS (best-effort; no-op en SQLite).
    try:
        if g.emp_id:
            from db import set_tenant_context
            set_tenant_context(int(g.emp_id))
    except Exception:
        pass


@app.teardown_request
def _devolver_conexion_db(_exc=None):
    """Devuelve al pool la conexion que haya quedado tomada en la peticion.

    set_tenant_context() toma una conexion al inicio de cada peticion con
    empresa; si el endpoint ya no consultaba la base (respuestas en cache,
    validaciones que cortan antes) la conexion se quedaba en el greenlet de
    eventlet que muere al terminar la peticion y nunca volvia al pool. Tras unas
    cuantas, "connection pool exhausted" y 500 en todo el panel."""
    try:
        from db import liberar_conexion
        liberar_conexion()
    except Exception:
        pass


@app.after_request
def after_request(response):
    # Security headers
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    if os.environ.get('FLASK_ENV') == 'production' or os.environ.get('RENDER'):
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    if request.path.startswith('/api/'):
        response.headers['Content-Security-Policy'] = "default-src 'none'"
    elif request.path.endswith('.html') or request.path == '/' or not request.path.startswith('/api/'):
        # CSP for HTML pages: restrict scripts to self + inline (needed for existing code)
        # Upgrade to nonce-based in future
        csp = (
            "default-src 'self'; "
            # cdn.socket.io: cliente de websockets (tracking en vivo) que usan 4 paneles.
            # unpkg en style-src: leaflet.css, que cargan 6 paginas con mapa.
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com "
            "https://unpkg.com https://cdn.socket.io; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com "
            "https://fonts.googleapis.com https://unpkg.com; "
            "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; "
            # blob:: la foto de evidencia del chofer se previsualiza y comprime desde
            # un blob (URL.createObjectURL); sin esto la PWA no podia tomar la foto.
            "img-src 'self' data: blob: https:; "
            "connect-src 'self' wss: ws: https:; "
            "frame-ancestors 'none'"
        )
        response.headers['Content-Security-Policy'] = csp
    if hasattr(request, 'start_time'):
        elapsed = round((time.time() - request.start_time) * 1000, 1)
        status = response.status_code
        path = request.path
        method = request.method
        emp_id = getattr(g, 'emp_id', '-')
        ip = request.remote_addr or '-'
        request_logger.info(f'{method} {path} => {status} [{elapsed}ms] emp={emp_id} ip={ip}')
    # Mensajes de la API en el idioma de quien los pide (X-Lang / usuario / navegador).
    from idiomas import traducir_respuesta
    return traducir_respuesta(response)


@app.errorhandler(429)
def handle_rate_limit(e):
    return jsonify({'success': False, 'error': 'Demasiados intentos. Espera un momento e intenta de nuevo.'}), 429


@app.errorhandler(404)
def handle_not_found(e):
    if request.path.startswith('/api/'):
        return jsonify({'success': False, 'error': 'Endpoint no encontrado'}), 404
    # La pagina 404 existia y no la usaba nadie: una direccion mal escrita
    # mostraba el error pelon de Flask, sin forma de volver al sistema.
    try:
        return send_from_directory('web', '404.html'), 404
    except Exception:
        return e


@app.errorhandler(413)
def handle_too_large(e):
    return jsonify({'success': False, 'error': 'Request demasiado grande. Maximo 10MB.'}), 413


@app.errorhandler(Exception)
def handle_exception(e):
    if isinstance(e, HTTPException):
        return e
    error_msg = f'Unhandled: {type(e).__name__}: {str(e)}'
    error_logger.error(error_msg, exc_info=True)
    print(f'[ERROR] {error_msg}')
    is_prod = os.environ.get('FLASK_ENV') == 'production' or os.environ.get('RENDER')
    detail = str(e)[:200] if not is_prod else None
    resp = {'success': False, 'error': 'Error interno del servidor'}
    if detail:
        resp['detail'] = detail
    return jsonify(resp), 500


# ========================================
# STATIC ROUTES
# ========================================
@app.route('/')
def root():
    return send_from_directory('web', 'landing.html')


@app.route('/login')
def login_page():
    return send_from_directory('web', 'index.html')


@app.route('/saas')
def saas_panel():
    return send_from_directory('web', 'panel-saas.html')


# /robots.txt y /sitemap.xml de la parte publica (api/seo.py).
import seo as _seo  # noqa: E402
_seo.registrar(app)


@app.route('/<path:filename>')
def serve_static(filename):
    return send_from_directory('web', filename)


# ========================================
# MODULO: ONBOARDING
# ========================================
@app.route('/register')
def register_page():
    return send_from_directory('web', 'register.html')


@app.route('/terminos')
def terminos_page():
    return send_from_directory('web', 'terminos.html')


@app.route('/privacidad')
def privacidad_page():
    return send_from_directory('web', 'privacidad.html')


@app.route('/pagos')
def pagos_page():
    return send_from_directory('web', 'pagos.html')


@app.route('/deslinde')
def deslinde_page():
    return send_from_directory('web', 'deslinde.html')


@app.route('/sla')
def sla_page():
    return send_from_directory('web', 'sla.html')


@app.route('/cookies')
def cookies_page():
    return send_from_directory('web', 'cookies.html')


@app.route('/demo')
def demo_video():
    return send_from_directory('web', 'demo-video.html')


@app.route('/proteccion-datos')
def proteccion_datos():
    return send_from_directory('web', 'proteccion-datos.html')


@app.route('/regulaciones-ia')
def regulaciones_ia():
    return send_from_directory('web', 'regulaciones-ia.html')


@app.route('/privacidad-eeuu')
def privacidad_eeuu():
    return send_from_directory('web', 'privacidad-eeuu.html')


@app.route('/panel-admin')
def panel_admin():
    return send_from_directory('web', 'panel-admin.html')


@app.route('/panel-ai')
def panel_ai():
    return send_from_directory('web', 'panel-ai.html')


@app.route('/panel-chofer')
def panel_chofer():
    return send_from_directory('web', 'panel-chofer.html')


@app.route('/panel-cliente')
def panel_cliente():
    return send_from_directory('web', 'panel-cliente.html')


@app.route('/panel-operacion')
def panel_operacion():
    return send_from_directory('web', 'panel-operacion.html')


@app.route('/panel-tenant')
def panel_tenant():
    return send_from_directory('web', 'panel-tenant.html')


@app.route('/onboarding')
def onboarding():
    return send_from_directory('web', 'onboarding.html')


@app.route('/tracking')
def tracking_cliente():
    return send_from_directory('web', 'tracking-cliente.html')


@app.route('/ayuda')
def ayuda_cliente():
    return send_from_directory('web', 'ayuda-cliente.html')


ESTATUS_CANCELADA = 'CANCELADA'


@app.route('/api/empresa/baja', methods=['POST'])
@requiere_rol('admin')
def dar_de_baja_empresa():
    """Cierra la cuenta de la empresa a peticion de quien la contrato.

    Hasta ahora el unico borrado de cuenta era el de cliente y chofer
    (/api/mobile/account): quien dio de alta la empresa desde la web no tenia
    por donde salirse, y eso es justo lo que exige el aviso de privacidad.

    Se pide la contrasena y escribir el nombre de la empresa: son dos cosas que
    solo sabe quien manda, y evitan la baja por un clic de mas.

    Que pasa: se cancela el cobro en la pasarela (para que no siga cobrando),
    los envios PENDIENTES se cancelan, la empresa queda CANCELADA y sus
    usuarios quedan inactivos y anonimizados, asi que ya nadie puede entrar.
    Se CONSERVAN las facturas CFDI y los importes, porque la ley fiscal obliga
    a guardarlos (CFF art. 30: 5 anos); solo pierden el vinculo con la persona.
    Con envios en camino no se cierra: primero hay que entregarlos.
    """
    from security import verify_password, hash_password
    import secrets as _sec
    emp_id = get_emp_id()
    usu_id = getattr(g, 'usu_id', None)
    data = request.get_json(silent=True) or {}
    password = data.get('password') or ''
    confirmacion = (data.get('confirmacion') or '').strip()

    filas = query('SELECT EMP_NOMBRE, EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID = ?', [emp_id])
    if not filas:
        return jsonify({'success': False, 'error': 'Empresa no encontrada'}), 404
    empresa = filas[0]
    if (empresa.get('EMP_ESTATUS') or '').upper() == ESTATUS_CANCELADA:
        return jsonify({'success': False, 'error': 'Esta cuenta ya esta cerrada'}), 409

    usuarios = query('SELECT USU_ID, USU_PASS FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?',
                     [usu_id, emp_id])
    if not usuarios:
        return jsonify({'success': False, 'error': 'Cuenta no encontrada'}), 404
    if not password or not verify_password(password, usuarios[0].get('USU_PASS') or ''):
        return jsonify({'success': False, 'error': 'Contrasena incorrecta'}), 403

    nombre = (empresa.get('EMP_NOMBRE') or '').strip()
    if confirmacion.upper() != nombre.upper():
        return jsonify({'success': False, 'code': 'CONFIRMACION',
                        'error': 'Escribe el nombre de tu empresa tal cual para confirmar: %s' % nombre}), 400

    en_curso = query("SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO IN "
                     "('ASIGNADO','RECOLECTADO','EN_RUTA')", [emp_id])
    n_curso = int((en_curso[0].get('N') if en_curso else 0) or 0)
    if n_curso:
        return jsonify({'success': False, 'code': 'ENVIOS_EN_CURSO',
                        'error': 'Tienes %s envio(s) en camino. Podras cerrar la cuenta cuando se entreguen.'
                                 % n_curso}), 409

    # Primero el cobro: si algo falla despues, al menos ya no se le cobra.
    cobro = 'sin_suscripcion'
    try:
        import saas_billing
        cobro = saas_billing.cancelar_en_pasarela(emp_id, True) or 'cancelado'
    except LookupError:
        cobro = 'sin_suscripcion'
    except Exception as e:
        cobro = 'error'
        print('[ERROR] Baja %s: no se pudo cancelar el cobro: %s' % (emp_id, str(e)[:120]))

    pendientes = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO = 'PENDIENTE'", [emp_id])
    for pr in pendientes:
        try:
            execute("UPDATE PEDIDOS SET PED_ESTADO='CANCELADO' WHERE PED_ID=? AND EMP_ID=?",
                    [pr['PED_ID'], emp_id])
        except Exception:
            pass

    execute("UPDATE EMPRESAS SET EMP_ESTATUS=? WHERE EMP_ID = ?", [ESTATUS_CANCELADA, emp_id])

    # Sin usuarios activos no se puede entrar: la consulta del login ya filtra
    # por USU_ACTIVO='S', asi que esto es lo que de verdad cierra la puerta.
    cuentas = query('SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID = ?', [emp_id])
    from auth import bump_token_version
    for c in cuentas:
        try:
            execute("UPDATE USUARIOS SET USU_ACTIVO='N', USU_EMAIL=?, USU_NOMBRE='Cuenta cerrada', "
                    "USU_TELEFONO=NULL, USU_PASS=? WHERE USU_ID=? AND USU_EMP_ID=?",
                    ['cerrada+%s@baja.invalid' % c['USU_ID'],
                     hash_password(_sec.token_urlsafe(24)), c['USU_ID'], emp_id])
            # Desactivar la cuenta cierra el login, pero NO las sesiones ya
            # abiertas: el token sigue valido hasta que caduque. Subir la
            # version del token las corta todas, que es lo que espera quien
            # pide la baja.
            bump_token_version(c['USU_ID'])
        except Exception:
            pass

    log_audit('empresa_baja', {'envios_cancelados': len(pendientes), 'usuarios': len(cuentas),
                               'cobro': cobro}, tabla='EMPRESAS', registro_id=emp_id)
    try:
        from auth import current_token, blacklist_token
        tok = current_token()
        if tok:
            blacklist_token(tok)
    except Exception:
        pass

    return jsonify({
        'success': True,
        'message': 'Tu cuenta quedo cerrada. Ya nadie puede entrar y el cobro se detuvo.',
        'envios_cancelados': len(pendientes),
        'usuarios_cerrados': len(cuentas),
        'cobro': cobro,
        # Mexico: CFDI y CFF art. 30 (como siempre). Fuera: la ley fiscal de su pais.
        'conservado': ('Las facturas (CFDI) y los importes se conservan 5 anos por obligacion '
                       'fiscal (CFF art. 30), sin vinculo con ninguna persona.'
                       if _paises_mod.pais_empresa(emp_id) == 'MX' else
                       'Las facturas y los importes se conservan el tiempo que exige la ley fiscal de tu pais, '
                       'sin vinculo con ninguna persona.')
    })


@app.route('/api/onboarding/register', methods=['POST'])
@limiter.limit(lambda: os.environ.get('RATELIMIT_ONBOARDING', '5 per hour;20 per day'),
               key_func=get_remote_address)
def onboarding_register():
    """Register a new tenant with admin user."""
    data = request.get_json() or {}

    emp_data = data.get('empresa', {})
    usr_data = data.get('usuario', {})
    plan = data.get('plan', 'STARTER')

    # Pais de la empresa (lanzamiento mundial): de el salen moneda, zona
    # horaria, unidades, lada, numero fiscal y facturacion. Sin pais = Mexico,
    # exactamente como antes (RFC obligatorio).
    import paises as _paises
    pais_txt = str(emp_data.get('pais') or data.get('pais') or '').strip()
    pais = _paises.normalizar(pais_txt) if pais_txt else _paises.POR_DEFECTO
    if not pais:
        return jsonify({'success': False, 'error': 'Pais no disponible'}), 400
    emp_data['rfc'] = str(emp_data.get('rfc') or emp_data.get('num_fiscal') or '').strip()

    # Validate
    if not emp_data.get('nombre'):
        return jsonify({'success': False, 'error': 'Nombre de empresa requerido'}), 400
    if pais == 'MX' and not emp_data.get('rfc'):
        return jsonify({'success': False, 'error': 'RFC requerido'}), 400
    if pais != 'MX':
        emp_data['rfc'] = _paises.normalizar_fiscal(emp_data['rfc'])
        if not _paises.validar_fiscal(pais, emp_data['rfc']):
            return jsonify({'success': False, 'error': 'Numero fiscal invalido para tu pais'}), 400
        cp_ext = str(emp_data.get('codigo_postal') or emp_data.get('cp') or '').strip().upper()
        if not _paises.validar_cp(pais, cp_ext):
            return jsonify({'success': False, 'error': 'Codigo postal invalido para tu pais'}), 400
    if not usr_data.get('email') or '@' not in usr_data.get('email', ''):
        return jsonify({'success': False, 'error': 'Email inválido'}), 400
    pwd = usr_data.get('password', '')
    pwd_ok, pwd_err = validate_password_strength(pwd)
    if not pwd_ok:
        return jsonify({'success': False, 'error': pwd_err}), 400

    # Check if RFC already exists (fuera de Mexico: mismo numero fiscal en el mismo pais)
    try:
        if pais == 'MX':
            existing = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC=? AND COALESCE(EMP_PAIS, 'MX')='MX'",
                             [emp_data['rfc'].upper()])
        elif emp_data['rfc']:
            existing = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC=? AND EMP_PAIS=?",
                             [emp_data['rfc'].upper(), pais])
        else:
            existing = []
        if existing:
            return jsonify({'success': False, 'error': ('Ya existe una empresa con ese RFC' if pais == 'MX'
                                                        else 'Ya existe una empresa con ese numero fiscal')}), 400
    except Exception:
        pass

    # Check if email already exists
    try:
        existing = query("SELECT USU_ID FROM USUARIOS WHERE USU_EMAIL=?", [usr_data['email']])
        if existing:
            return jsonify({'success': False, 'error': 'Ya existe una cuenta con ese email'}), 400
    except Exception:
        pass

    # Usuario de acceso: el que capturo la persona o, si no, su email. Antes
    # todo tenant nacia con USU_USUARIO="admin" (choca en el login y en el
    # bloqueo por intentos, que van por nombre de usuario).
    from paneles import datos_registro, guardar_datos_registro
    reg, reg_err = datos_registro(emp_data, usr_data, pais)
    if reg_err:
        return jsonify({'success': False, 'error': reg_err}), 400
    usr_data['usuario'] = reg['usuario']

    # Idioma de la empresa y de su admin: el que eligio en la pantalla de alta
    # (register.html lo manda), si no el de la pantalla/navegador, si no espanol.
    import idiomas as _idiomas
    idioma = (_idiomas.normalizar(emp_data.get('idioma') or data.get('idioma') or usr_data.get('idioma'))
              or _idiomas.idioma_de_pantalla()
              or _idiomas.de_accept_language(request.headers.get('Accept-Language'))
              or (_paises.PAISES[pais]['idioma'] if pais != 'MX' else None)
              or _idiomas.POR_DEFECTO)
    zona_emp = _paises.zona_valida(pais, emp_data.get('zona_horaria'))
    unidades_emp = _paises.unidades_validas(pais, emp_data.get('unidades'))

    # Create empresa
    import string
    import random
    # Limites del plan desde SAAS_PLANES (fuente unica; None = ilimitado).
    from saas_billing import get_plan as _get_plan
    plan_cfg = _get_plan(plan) or _get_plan('STARTER')
    plan = plan_cfg['codigo']
    # Generate unique referral code
    referral_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
    try:
        existing_code = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_REFERRAL_CODE=?", [referral_code])
        if existing_code:
            referral_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=10))
    except Exception:
        pass

    # Process referral if code provided
    referrer_emp_id = None
    input_referral_code = emp_data.get('referral_code', '').strip().upper()
    if input_referral_code:
        try:
            referrer = query("SELECT EMP_ID, EMP_NOMBRE FROM EMPRESAS WHERE EMP_REFERRAL_CODE=?", [input_referral_code])
            if referrer:
                referrer_emp_id = referrer[0].get('EMP_ID', referrer[0].get('emp_id'))
        except Exception:
            pass

    referred_by = referrer_emp_id if referrer_emp_id else None

    # Generate email verification token
    import secrets as _secrets
    verification_token = _secrets.token_urlsafe(32)
    verification_expires = datetime.utcnow() + timedelta(hours=24)

    try:
        emp_id = execute_returning(
            "INSERT INTO EMPRESAS (EMP_RFC, EMP_NOMBRE, EMP_EMAIL, EMP_ESTATUS, EMP_PLAN, "
            "EMP_MAX_USUARIOS, EMP_MAX_CHOFERES, EMP_MAX_PEDIDOS_MES, EMP_REFERRAL_CODE, EMP_REFERRED_BY, "
            "EMP_EMAIL_VERIFIED, EMP_VERIFICATION_TOKEN, EMP_VERIFICATION_EXPIRES, EMP_IDIOMA, "
            "EMP_PAIS, EMP_ZONA_HORARIA, EMP_MONEDA, EMP_UNIDADES) "
            "VALUES (?, ?, ?, 'PENDIENTE_VERIFICACION', ?, ?, ?, ?, ?, ?, 'N', ?, ?, ?, ?, ?, ?, ?) RETURNING EMP_ID",
            [emp_data['rfc'].upper(), emp_data['nombre'],
             usr_data.get('email', ''),
             plan, plan_cfg['max_usuarios'], plan_cfg['max_choferes'], plan_cfg['max_pedidos_mes'],
             referral_code, referred_by, verification_token, verification_expires, idioma,
             pais, zona_emp if (pais != 'MX' or emp_data.get('zona_horaria')) else None,
             _paises.PAISES[pais]['moneda'], unidades_emp]
        )
        if not emp_id:
            r = query("SELECT MAX(EMP_ID) as id FROM EMPRESAS")
            emp_id = r[0].get('ID', r[0].get('id', 1)) if r else 1
        print(f'[ONBOARDING] Empresa creada emp_id={emp_id}')
    except Exception as e:
        print(f'[ERROR] Creando empresa: {e}')
        return jsonify({'success': False, 'error': f'Error al crear empresa: {str(e)[:100]}'}), 500

    # Record referral relationship
    if referrer_emp_id:
        try:
            execute(
                "INSERT INTO REFERRALS (REF_REFERRER_EMP_ID, REFREFERRED_EMP_ID, REFREFERRED_USR_ID, "
                "REFREFERRED_NAME, REFREFERRED_EMAIL, REF_BONUS_DAYS, REF_STATUS) "
                "VALUES (?, ?, 0, ?, ?, 14, 'PENDIENTE')",
                [referrer_emp_id, emp_id, emp_data['nombre'], usr_data.get('email', '')]
            )
        except Exception:
            pass

    # Create admin user
    password_hash = hash_password(usr_data['password'])
    try:
        usr_id = execute_returning(
            "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, "
            "USU_TELEFONO, USU_ROL, USU_ACTIVO, USU_CREATED, USU_IDIOMA) "
            "VALUES (?, ?, ?, ?, ?, ?, 'admin', 'S', NOW(), ?) RETURNING USU_ID",
            [emp_id, usr_data.get('usuario', 'admin'), password_hash,
             usr_data.get('nombre', usr_data.get('email', 'Admin')),
             usr_data.get('email', ''),
             (usr_data.get('telefono', '') if pais == 'MX'
              else (_paises.telefono_e164(usr_data.get('telefono'), pais) or usr_data.get('telefono', ''))),
             idioma]
        )
        if not usr_id:
            usr_row = query("SELECT MAX(USR_ID) as id FROM USUARIOS WHERE USU_EMP_ID=?", [emp_id])
            usr_id = usr_row[0].get('ID', usr_row[0].get('id', 0)) if usr_row else 0
        print(f'[ONBOARDING] Usuario creado usr_id={usr_id} emp_id={emp_id}')
    except Exception as e:
        print(f'[ERROR] Creando usuario: {e}')
        return jsonify({'success': False, 'error': f'Error al crear usuario: {str(e)[:100]}'}), 500

    # Record legal acceptance for legal protection
    legal_data = data.get('legal', {})
    # IP real ya corregida por ProxyFix (el header crudo lo escribe el cliente).
    client_ip = request.remote_addr or 'unknown'
    user_agent = request.headers.get('User-Agent', 'unknown')
    try:
        execute(
            "INSERT INTO LEGAL_ACCEPTANCE (EMP_ID, USR_ID, LA_IP, LA_USER_AGENT, "
            "LA_TERMINOS, LA_PRIVACIDAD, LA_PAGOS, LA_DESLINDE, LA_SLA, LA_COOKIES, LA_MAYOR_EDAD, "
            "LA_FECHA, LA_ACCEPTED_ALL) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 'S')",
            [emp_id, usr_id, client_ip, user_agent,
             'S' if legal_data.get('terminos') else 'N',
             'S' if legal_data.get('privacidad') else 'N',
             'S' if legal_data.get('pagos') else 'N',
             'S' if legal_data.get('deslinde') else 'N',
             'S' if legal_data.get('sla') else 'N',
             'S' if legal_data.get('cookies') else 'N',
             'S' if legal_data.get('mayor_edad') else 'N']
        )
    except Exception as e:
        print(f'[ERROR] Legal acceptance: {e}')
    try:
        pid = plan_cfg.get('plan_id') or 1
        # Toda licencia nueva nace TRIAL con vencimiento real (anti-hack:
        # sin fecha de fin la licencia no puede vencer jamas).
        trial_days = 14
        try:
            cfg = query("SELECT CONFIG_VALUE FROM SAAS_CONFIG WHERE CONFIG_KEY='trial_days' LIMIT 1")
            if cfg and cfg[0].get('CONFIG_VALUE'):
                trial_days = int(cfg[0]['CONFIG_VALUE'])
        except Exception:
            pass
        # Referidos: la empresa que llega con codigo valido gana 2 semanas
        # extra de prueba (register.html lo promete). La que refirio las gana
        # al verificarse el correo (referidos.bono_al_referente).
        if referrer_emp_id:
            from referidos import BONO_DIAS
            trial_days += BONO_DIAS
        fin = (datetime.utcnow() + timedelta(days=trial_days)).strftime('%Y-%m-%d')
        execute(
            "INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, "
            "SUS_FECHA_FIN, SUS_FECHA_PROXIMO_COBRO) "
            "VALUES (?, ?, 'TRIAL', CURRENT_TIMESTAMP, ?, ?)",
            [emp_id, pid, fin, fin]
        )
    except Exception as e:
        print(f'[ERROR] Suscripcion: {e}')

    # Datos de empresa/fiscales y consentimientos que el formulario captura
    # (antes se descartaban: regimen, CP, telefono, razon social, ciudad,
    # fecha de nacimiento y consentimiento de IA).
    guardar_datos_registro(emp_id, usr_id, reg, data.get('legal', {}))

    # Seed some sample data for the new tenant
    try:
        _seed_demo_data(emp_id)
    except Exception as e:
        print(f'[ERROR] Seed data: {e}')

    # Correo de verificacion, en el idioma de la empresa. El enlace lleva el
    # idioma para que la pagina de confirmacion tambien salga en el suyo.
    from correos_i18n import correo_verificacion
    verify_url = (f'{request.host_url.rstrip("/")}/api/auth/verify-email?token={verification_token}'
                  f'&lang={idioma}')
    asunto_verif, html_body = correo_verificacion(idioma, usr_data.get('nombre') or usr_data.get('email', ''),
                                                  emp_data.get('nombre', ''), verify_url)
    # El correo decide si el cliente puede entrar: la cuenta nace como
    # PENDIENTE_VERIFICACION y el login la rechaza hasta que verifique. Si el
    # envio falla hay que DECIRLO; callarlo deja a la persona esperando un
    # correo que no va a llegar, sin saber por que no puede entrar.
    correo = {'success': False, 'status': 'FALLIDO', 'error': 'no se intento'}
    try:
        from notification_service import email_service
        correo = email_service.send(
            to=usr_data['email'],
            subject=asunto_verif,
            html_body=html_body
        ) or correo
    except Exception as e:
        correo = {'success': False, 'status': 'FALLIDO', 'error': str(e)[:120]}
    enviado = bool(correo.get('success'))
    if not enviado:
        # Nivel error a proposito: esto deja cuentas inservibles y tiene que
        # verse en el monitoreo, no solo en la bitacora.
        print('[ERROR] Alta %s: el correo de verificacion NO salio (%s: %s)' % (
            emp_id, correo.get('status'), correo.get('error')))

    return jsonify({
        'success': True,
        'message': ('Cuenta creada. Te enviamos un correo: verificalo para poder entrar.'
                    if enviado else
                    'Tu cuenta quedo creada, pero no pudimos enviarte el correo de '
                    'verificacion, asi que todavia no puedes entrar. Pide que te la '
                    'activen y entras enseguida.'),
        'emp_id': emp_id,
        'idioma': idioma,
        'pais': pais,
        'moneda': _paises.PAISES[pais]['moneda'],
        'login': usr_data.get('usuario', 'admin'),
        'email': usr_data.get('email', ''),
        'referral_code': referral_code,
        'email_verification_required': True,
        'correo_enviado': enviado,
        'correo_estado': correo.get('status')
    })


def _seed_demo_data(emp_id):
    """Datos de muestra de una empresa nueva (marcados: no cuentan contra el
    plan y se borran de un clic; ver datos_muestra.py)."""
    from datos_muestra import sembrar
    sembrar(emp_id)


@app.route('/api/empresa/datos-muestra', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def datos_muestra_resumen():
    from datos_muestra import contar
    return jsonify({'success': True, 'data': contar(get_emp_id())})


@app.route('/api/empresa/datos-muestra', methods=['DELETE'])
@requiere_rol('admin', 'superadmin')
def datos_muestra_borrar():
    from datos_muestra import borrar, contar
    emp_id = get_emp_id()
    try:
        res = borrar(emp_id)
    except Exception as e:
        return safe_error(e, 'datos_muestra_borrar')
    log_audit('datos_muestra_borrados', json.dumps(res))
    res['restantes'] = contar(emp_id)
    return jsonify({'success': True, 'data': res, 'message': 'Datos de muestra borrados'})


# ========================================
# MODULO: BILLING & USAGE DASHBOARD
# ========================================
@app.route('/api/billing/dashboard', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def billing_dashboard():
    """Get billing dashboard data for current tenant."""
    emp_id = get_emp_id()
    try:
        from billing_service import get_billing_dashboard
        data = get_billing_dashboard(emp_id)
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        return safe_error(e, 'get_billing_dashboard')


@app.route('/api/billing/limits', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def billing_limits():
    """Check if tenant is within plan limits."""
    emp_id = get_emp_id()
    try:
        from billing_service import check_limits
        result = check_limits(emp_id)
        return jsonify({'success': True, 'data': result})
    except Exception as e:
        return safe_error(e, 'check_billing_limits')


@app.route('/api/billing/track', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def billing_track():
    """Track usage metric for current tenant."""
    emp_id = get_emp_id()
    data = request.get_json() or {}
    metric = data.get('metric', '')
    count = data.get('count', 1)
    if not metric:
        return jsonify({'success': False, 'error': 'metric required'}), 400
    try:
        from billing_service import track_usage
        track_usage(emp_id, metric, count)
        return jsonify({'success': True})
    except Exception as e:
        return safe_error(e, 'track_usage')


@app.route('/api/billing/auto-charge', methods=['POST'])
def auto_charge():
    """Process all due subscription charges. Protected endpoint."""
    # Simple API key protection
    api_key = request.headers.get('X-Cron-Key', '')
    expected = os.environ.get('CRON_API_KEY')
    if not expected or api_key != expected:
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    try:
        from billing_service import run_auto_billing
        result = run_auto_billing()
        return jsonify({'success': True, 'data': result})
    except Exception as e:
        return safe_error(e, 'auto_charge')


@app.route('/api/billing/usage', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def billing_usage():
    """Get current month usage for tenant."""
    emp_id = get_emp_id()
    try:
        from billing_service import get_usage
        usage = get_usage(emp_id)
        return jsonify({'success': True, 'data': usage})
    except Exception as e:
        return safe_error(e, 'get_billing_usage')


@app.route('/api/admin/tenants-usage', methods=['GET'])
@requiere_superadmin
def admin_tenants_usage():
    """Get usage for all tenants (admin only)."""
    try:
        rows = query(
            "SELECT e.EMP_ID, e.EMP_NOMBRE, e.EMP_PLAN, e.EMP_ESTATUS, "
            "(SELECT COUNT(*) FROM USUARIOS u WHERE u.USU_EMP_ID = e.EMP_ID) as usuarios, "
            "(SELECT COUNT(*) FROM CHOFERES c WHERE c.EMP_ID = e.EMP_ID) as choferes, "
            "(SELECT COUNT(*) FROM PEDIDOS p WHERE p.EMP_ID = e.EMP_ID AND p.PED_FECHA_PEDIDO >= DATE_TRUNC('month', CURRENT_DATE)) as pedidos_mes, "
            "(SELECT COALESCE(SUM(PED_COSTO_TOTAL), 0) FROM PEDIDOS p2 WHERE p2.EMP_ID = e.EMP_ID AND p2.PED_ESTADO='ENTREGADO' AND p2.PED_FECHA_PEDIDO >= DATE_TRUNC('month', CURRENT_DATE)) as ingresos_mes "
            "FROM EMPRESAS e WHERE e.EMP_ESTATUS='ACTIVA' AND COALESCE(e.EMP_ES_PRUEBA, 'N') <> 'S' ORDER BY e.EMP_ID"
        )
        return jsonify({'success': True, 'data': rows})
    except Exception as e:
        return safe_error(e, 'admin_tenants_usage')


@app.route('/api/referrals/my-code', methods=['GET'])
def my_referral_code():
    """Get current user's referral code."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'Emp ID required'}), 400
    try:
        rows = query("SELECT EMP_REFERRAL_CODE FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        if rows:
            code = rows[0].get('EMP_REFERRAL_CODE', rows[0].get('emp_referral_code', ''))
            return jsonify({'success': True, 'referral_code': code, 'referral_link': f'/register?ref={code}'})
        return jsonify({'success': False, 'error': 'Empresa no encontrada'}), 404
    except Exception as e:
        return safe_error(e, 'get_referral_code')


@app.route('/api/referrals/stats', methods=['GET'])
def referral_stats():
    """Get referral statistics for current user's company."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'Emp ID required'}), 400
    try:
        # Get referral code
        code_rows = query("SELECT EMP_REFERRAL_CODE FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        code = code_rows[0].get('EMP_REFERRAL_CODE', '') if code_rows else ''

        # Get referrals made
        referrals = query(
            "SELECT r.*, e.EMP_NOMBRE as referrer_name "
            "FROM REFERRALS r "
            "LEFT JOIN EMPRESAS e ON r.REF_REFERRER_EMP_ID = e.EMP_ID "
            "WHERE r.REF_REFERRER_EMP_ID=? "
            "ORDER BY r.REF_FECHA DESC", [emp_id]
        )

        # Count total referrals and active
        total_referrals = len(referrals) if referrals else 0
        active_referrals = len([r for r in (referrals or []) if r.get('REF_STATUS') == 'ACTIVE'])

        # Check if this company was referred by someone
        referred_by_rows = query(
            "SELECT e.EMP_NOMBRE, e.EMP_REFERRAL_CODE "
            "FROM EMPRESAS e "
            "WHERE e.EMP_ID = (SELECT EMP_REFERRED_BY FROM EMPRESAS WHERE EMP_ID=?)",
            [emp_id]
        )
        referred_by = referred_by_rows[0].get('EMP_NOMBRE', 'N/A') if referred_by_rows else None

        return jsonify({
            'success': True,
            'referral_code': code,
            'referral_link': f'/register?ref={code}',
            'total_referrals': total_referrals,
            'active_referrals': active_referrals,
            'referred_by': referred_by,
            'referrals': referrals or []
        })
    except Exception as e:
        return safe_error(e, 'get_referral_stats')


@app.route('/api/admin/legal-acceptance', methods=['GET'])
@requiere_superadmin
def admin_legal_acceptance():
    """Get all legal acceptance records for legal protection."""
    try:
        emp_id = request.args.get('emp_id')
        if emp_id:
            rows = query(
                "SELECT la.*, u.USU_NOMBRE, u.USU_EMAIL, e.EMP_NOMBRE "
                "FROM LEGAL_ACCEPTANCE la "
                "LEFT JOIN USUARIOS u ON la.USR_ID = u.USU_ID "
                "LEFT JOIN EMPRESAS e ON la.EMP_ID = e.EMP_ID "
                "WHERE la.EMP_ID=? ORDER BY la.LA_FECHA DESC", [emp_id]
            )
        else:
            rows = query(
                "SELECT la.*, u.USU_NOMBRE, u.USU_EMAIL, e.EMP_NOMBRE "
                "FROM LEGAL_ACCEPTANCE la "
                "LEFT JOIN USUARIOS u ON la.USR_ID = u.USU_ID "
                "LEFT JOIN EMPRESAS e ON la.EMP_ID = e.EMP_ID "
                "ORDER BY la.LA_FECHA DESC LIMIT 500"
            )
        return jsonify({'success': True, 'data': rows})
    except Exception as e:
        return safe_error(e, 'admin_legal_acceptance')


def ensure_legal_acceptance_table():
    """LEGAL_ACCEPTANCE en SQLite y Postgres (idempotente), con las columnas
    LA_DOCUMENTO/LA_VERSION para registrar cada aceptacion individual."""
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql([
            """CREATE TABLE IF NOT EXISTS LEGAL_ACCEPTANCE (
                ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL REFERENCES EMPRESAS(EMP_ID), USR_ID INTEGER,
                LA_IP TEXT, LA_USER_AGENT TEXT, LA_TERMINOS TEXT DEFAULT 'N', LA_PRIVACIDAD TEXT DEFAULT 'N',
                LA_PAGOS TEXT DEFAULT 'N', LA_DESLINDE TEXT DEFAULT 'N', LA_SLA TEXT DEFAULT 'N',
                LA_COOKIES TEXT DEFAULT 'N', LA_MAYOR_EDAD TEXT DEFAULT 'N', LA_FECHA TIMESTAMP DEFAULT NOW(),
                LA_ACCEPTED_ALL TEXT DEFAULT 'N')""",
            "ALTER TABLE LEGAL_ACCEPTANCE ADD COLUMN IF NOT EXISTS LA_DOCUMENTO TEXT",
            "ALTER TABLE LEGAL_ACCEPTANCE ADD COLUMN IF NOT EXISTS LA_VERSION TEXT",
            "CREATE INDEX IF NOT EXISTS IDX_LEGAL_EMP ON LEGAL_ACCEPTANCE(EMP_ID)",
            "CREATE INDEX IF NOT EXISTS IDX_LEGAL_USR ON LEGAL_ACCEPTANCE(USR_ID)",
        ])
        return
    execute("""CREATE TABLE IF NOT EXISTS LEGAL_ACCEPTANCE (
        ID INTEGER PRIMARY KEY AUTOINCREMENT, EMP_ID INTEGER NOT NULL, USR_ID INTEGER,
        LA_IP TEXT, LA_USER_AGENT TEXT, LA_TERMINOS TEXT DEFAULT 'N', LA_PRIVACIDAD TEXT DEFAULT 'N',
        LA_PAGOS TEXT DEFAULT 'N', LA_DESLINDE TEXT DEFAULT 'N', LA_SLA TEXT DEFAULT 'N',
        LA_COOKIES TEXT DEFAULT 'N', LA_MAYOR_EDAD TEXT DEFAULT 'N', LA_FECHA TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        LA_ACCEPTED_ALL TEXT DEFAULT 'N', LA_DOCUMENTO TEXT, LA_VERSION TEXT)""")
    cols = {r['name'].upper() for r in query("PRAGMA table_info(LEGAL_ACCEPTANCE)")}
    for col in ('LA_DOCUMENTO', 'LA_VERSION'):
        if col not in cols:
            execute(f"ALTER TABLE LEGAL_ACCEPTANCE ADD COLUMN {col} TEXT")
    execute("CREATE INDEX IF NOT EXISTS IDX_LEGAL_EMP ON LEGAL_ACCEPTANCE(EMP_ID)")
    execute("CREATE INDEX IF NOT EXISTS IDX_LEGAL_USR ON LEGAL_ACCEPTANCE(USR_ID)")


try:
    ensure_legal_acceptance_table()
except Exception as _la_err:
    print(f'[DB] LEGAL_ACCEPTANCE check skipped: {_la_err}')

# document_id de /api/legal/documents -> columna de LEGAL_ACCEPTANCE
_LEGAL_DOC_COLUMNS = {
    'terminos-condiciones': 'LA_TERMINOS', 'terminos': 'LA_TERMINOS',
    'aviso-privacidad': 'LA_PRIVACIDAD', 'privacidad': 'LA_PRIVACIDAD',
    'politica-cobros': 'LA_PAGOS', 'pagos': 'LA_PAGOS',
    'deslinde': 'LA_DESLINDE',
    'sla': 'LA_SLA',
    'politica-cookies': 'LA_COOKIES', 'cookies': 'LA_COOKIES',
    'mayor-edad': 'LA_MAYOR_EDAD',
    'politica-ia': None,
}
_LEGAL_ALL_COLS = ('LA_TERMINOS', 'LA_PRIVACIDAD', 'LA_PAGOS', 'LA_DESLINDE', 'LA_SLA', 'LA_COOKIES')


@app.route('/api/legal/my-acceptance', methods=['GET'])
@requiere_auth
def my_legal_acceptance():
    """Aceptaciones legales del usuario AUTENTICADO (antes tomaba usr_id del
    query y, sin el, devolvia las de todo el tenant con sus IP)."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'Emp ID required'}), 400
    try:
        rows = query("SELECT * FROM LEGAL_ACCEPTANCE WHERE EMP_ID=? AND USR_ID=? ORDER BY LA_FECHA DESC, ID DESC",
                     [emp_id, g.usu_id])
        return jsonify({'success': True, 'data': rows})
    except Exception as e:
        return safe_error(e, 'get_my_legal_acceptance')


@app.route('/api/legal/verify/<int:usr_id>', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def verify_legal_acceptance(usr_id):
    """Verify if a user has accepted all legal documents.

    Solo usuarios del propio tenant: antes un admin leia la aceptacion y la IP
    de cualquier usuario de cualquier empresa.
    """
    if get_rol() != 'superadmin':
        if not query("SELECT USU_ID FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?",
                     [usr_id, get_emp_id()]):
            return jsonify({'success': False, 'error': 'Usuario no encontrado'}), 404
    try:
        rows = query(
            "SELECT LA_TERMINOS, LA_PRIVACIDAD, LA_PAGOS, LA_DESLINDE, LA_SLA, LA_COOKIES, "
            "LA_FECHA, LA_IP, LA_ACCEPTED_ALL "
            "FROM LEGAL_ACCEPTANCE WHERE USR_ID=? ORDER BY LA_FECHA DESC LIMIT 1",
            [usr_id]
        )
        if rows:
            r = rows[0]
            all_accepted = all([
                r.get('LA_TERMINOS') == 'S',
                r.get('LA_PRIVACIDAD') == 'S',
                r.get('LA_PAGOS') == 'S',
                r.get('LA_DESLINDE') == 'S',
                r.get('LA_SLA') == 'S',
                r.get('LA_COOKIES') == 'S'
            ])
            return jsonify({
                'success': True,
                'accepted': all_accepted,
                'details': r
            })
        return jsonify({'success': True, 'accepted': False, 'details': None})
    except Exception as e:
        return safe_error(e, 'verify_legal_acceptance')


@app.route('/api/legal/documents', methods=['GET'])
def legal_documents():
    """List all available legal documents."""
    docs = [
        {'id': 'terminos-condiciones', 'title': 'Terminos y Condiciones', 'url': '/legal/terminos-condiciones.html', 'version': '1.0', 'updated': '2026-08-09'},
        {'id': 'aviso-privacidad', 'title': 'Aviso de Privacidad', 'url': '/legal/aviso-privacidad.html', 'version': '1.0', 'updated': '2026-08-09'},
        {'id': 'politica-cookies', 'title': 'Politica de Cookies', 'url': '/legal/politica-cookies.html', 'version': '1.0', 'updated': '2026-08-09'},
        {'id': 'politica-cobros', 'title': 'Politica de Cobros y Reembolsos', 'url': '/legal/politica-cobros-reembolsos.html', 'version': '1.0', 'updated': '2026-08-09'},
        {'id': 'deslinde', 'title': 'Deslinde de Responsabilidades', 'url': '/legal/deslinde-responsabilidades.html', 'version': '1.0', 'updated': '2026-08-09'},
        {'id': 'politica-ia', 'title': 'Politica de Regulaciones de IA', 'url': '/legal/politica-ia.html', 'version': '1.0', 'updated': '2026-08-09'},
    ]
    return jsonify({'documents': docs, 'success': True})


@app.route('/api/legal/accept', methods=['POST'])
@requiere_auth
def accept_legal():
    """Registra la aceptacion de un documento legal en LEGAL_ACCEPTANCE (antes
    solo escribia el log y no guardaba nada). Cada aceptacion es una fila nueva
    (historial con IP, user agent, documento y version) que arrastra las
    aceptaciones previas del usuario, asi /api/legal/verify sigue funcionando."""
    data = request.get_json(silent=True) or {}
    doc_id = str(data.get('document_id') or '').strip()
    accepted = bool(data.get('accepted', False))
    if not doc_id:
        return jsonify({'error': 'document_id required'}), 400
    if doc_id not in _LEGAL_DOC_COLUMNS:
        return jsonify({'success': False, 'error': 'document_id desconocido'}), 400
    emp_id = get_emp_id()
    if not accepted:
        log_audit('LEGAL_ACCEPT', f'Document: {doc_id}, Accepted: False')
        return jsonify({'success': True, 'document_id': doc_id, 'accepted': False, 'recorded': False})
    try:
        prev = query("SELECT * FROM LEGAL_ACCEPTANCE WHERE EMP_ID=? AND USR_ID=? ORDER BY LA_FECHA DESC, ID DESC LIMIT 1",
                     [emp_id, g.usu_id])
        flags = {c: (prev[0].get(c) if prev else 'N') or 'N' for c in _LEGAL_ALL_COLS + ('LA_MAYOR_EDAD',)}
        col = _LEGAL_DOC_COLUMNS[doc_id]
        if col:
            flags[col] = 'S'
        all_ok = 'S' if all(flags[c] == 'S' for c in _LEGAL_ALL_COLS) else 'N'
        version = str(data.get('version') or '1.0')[:20]
        client_ip = request.headers.get('X-Forwarded-For', request.remote_addr or 'unknown')
        execute(
            "INSERT INTO LEGAL_ACCEPTANCE (EMP_ID, USR_ID, LA_IP, LA_USER_AGENT, LA_TERMINOS, LA_PRIVACIDAD, LA_PAGOS, "
            "LA_DESLINDE, LA_SLA, LA_COOKIES, LA_MAYOR_EDAD, LA_FECHA, LA_ACCEPTED_ALL, LA_DOCUMENTO, LA_VERSION) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?)",
            [emp_id, g.usu_id, client_ip[:200], request.headers.get('User-Agent', 'unknown')[:500],
             flags['LA_TERMINOS'], flags['LA_PRIVACIDAD'], flags['LA_PAGOS'], flags['LA_DESLINDE'],
             flags['LA_SLA'], flags['LA_COOKIES'], flags['LA_MAYOR_EDAD'], all_ok, doc_id, version])
    except Exception as e:
        return safe_error(e, 'accept_legal')
    log_audit('LEGAL_ACCEPT', f'Document: {doc_id}, Accepted: True', 'LEGAL_ACCEPTANCE', g.usu_id)
    return jsonify({'success': True, 'document_id': doc_id, 'accepted': True, 'recorded': True, 'accepted_all': all_ok == 'S'})


@app.route('/api/legal/consent', methods=['POST'])
def record_cookie_consent():
    """Record cookie consent (no auth required)."""
    data = request.get_json() or {}
    consent = data.get('consent', {})
    return jsonify({'success': True, 'consent': consent})


@app.route('/api/legal/age-verify', methods=['POST'])
def verify_age():
    """Verify user is 18+ years old."""
    data = request.get_json() or {}
    dob = data.get('date_of_birth')
    if not dob:
        return jsonify({'error': 'date_of_birth required (YYYY-MM-DD)'}), 400
    try:
        birth = datetime.strptime(dob, '%Y-%m-%d').date()
        # La fecha del negocio: con date.today() en UTC, quien cumple 18 hoy en
        # Mexico seguia siendo menor hasta las 18:00.
        from fechas import hoy as _hoy_negocio
        today = _hoy_negocio()
        age = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
        if age < 18:
            return jsonify({'success': False, 'error': 'Debes ser mayor de 18 anos', 'age': age}), 403
        return jsonify({'success': True, 'age': age})
    except ValueError:
        return jsonify({'error': 'Formato invalido. Usa YYYY-MM-DD'}), 400


# ========================================
# HEALTH CHECK
# ========================================
_last_lic_sweep = 0.0  # timestamp del ultimo barrido de licencias vencidas


@app.route('/api/health', methods=['GET'])
def health():
    # Barrido opportunista de licencias vencidas/morosas (max 1 vez por hora).
    try:
        global _last_lic_sweep
        if time.time() - _last_lic_sweep > 3600:
            _last_lic_sweep = time.time()
            from billing_service import suspender_licencias_vencidas
            susp = suspender_licencias_vencidas()
            if susp:
                print(f'[LICENSE] Barrido automatico suspendio: {susp}')
    except Exception as e:
        print(f'[WARN] barrido licencias en health: {e}')

    checks = {'database': 'UNKNOWN', 'stripe': 'NOT_CONFIGURED', 'mp': 'NOT_CONFIGURED', 'redis': 'NOT_CONFIGURED', 'websocket': 'UNKNOWN'}

    # DB check
    try:
        start = time.time()
        query("SELECT 1")
        db_ms = round((time.time() - start) * 1000, 1)
        checks['database'] = 'OK'
        db_latency = f'{db_ms}ms'
    except Exception as e:
        checks['database'] = f'ERROR: {str(e)[:60]}'
        db_latency = 'N/A'

    # Stripe check
    if os.environ.get('STRIPE_SECRET_KEY'):
        checks['stripe'] = 'CONFIGURED'

    # MercadoPago check
    if os.environ.get('MP_ACCESS_TOKEN'):
        checks['mp'] = 'CONFIGURED'

    # Redis check
    redis_url = os.environ.get('REDIS_URL', '')
    if redis_url:
        try:
            import redis as redis_lib
            r = redis_lib.from_url(redis_url, socket_connect_timeout=3)
            r.ping()
            checks['redis'] = 'CONNECTED'
        except Exception:
            checks['redis'] = 'ERROR'
    else:
        checks['redis'] = 'IN_MEMORY'

    # WebSocket check
    try:
        checks['websocket'] = 'ACTIVE' if socketio else 'UNAVAILABLE'
    except Exception:
        checks['websocket'] = 'UNKNOWN'

    # DB info
    db_info = get_db_info()

    overall = 'OK' if checks['database'] == 'OK' else 'DEGRADED'
    return jsonify({
        'status': overall,
        'timestamp': datetime.now().isoformat(),
        'version': '3.0.0',
        'database': {
            'engine': db_info['type'],
            'status': checks['database'],
            'latency': db_latency,
        },
        'services': {
            'stripe': checks['stripe'],
            'mercadopago': checks['mp'],
            'redis': checks['redis'],
            'websocket': checks['websocket'],
            'rate_limit': '300/min',
        }
    })


@app.route('/api/docs', methods=['GET'])
def api_docs():
    """Serve the OpenAPI spec as JSON."""
    docs_path = os.path.join(os.path.dirname(__file__), 'openapi.yaml')
    if os.path.exists(docs_path):
        with open(docs_path, 'r') as f:
            spec = yaml.safe_load(f)
        return jsonify(spec)
    return jsonify({'error': 'API docs not found'}), 404


@app.route('/docs')
def swagger_ui():
    """Serve Swagger UI for API documentation."""
    return send_from_directory('web', 'swagger.html')


# ========================================
# AUTH: Login
# ========================================
LOGIN_FAIL_MESSAGE = 'Usuario o contrasena incorrectos'
_lockout_cols_migrated = False
_DUMMY_HASH = None


def _dummy_password_check(plain):
    """bcrypt contra un hash de relleno: el tiempo de respuesta no delata si el
    usuario existe."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password('relleno-' + secrets.token_hex(8))
    verify_password(plain, _DUMMY_HASH)


def _throttled_response(seconds):
    return jsonify({
        'success': False,
        'error': f'Demasiados intentos fallidos. Intenta de nuevo en {max(1, int(seconds))} segundos',
        'retry_after': max(1, int(seconds)),
    }), 429


def _idioma_al_entrar(usuario):
    """Idioma del usuario al iniciar sesion. Si nunca eligio uno, se queda con
    el de la pantalla desde la que entro (X-Lang): asi sus correos, avisos y
    push le llegan en el idioma en que usa el sistema."""
    import idiomas as _idiomas
    usu_id = usuario.get('USU_ID')
    try:
        fila = query("SELECT USU_IDIOMA FROM USUARIOS WHERE USU_ID=?", [usu_id])
        guardado = _idiomas.normalizar((fila[0] if fila else {}).get('USU_IDIOMA'))
    except Exception:
        guardado = None
    if guardado:
        return guardado
    pantalla = _idiomas.idioma_de_pantalla()
    if pantalla:
        try:
            execute("UPDATE USUARIOS SET USU_IDIOMA=? WHERE USU_ID=?", [pantalla, usu_id])
        except Exception:
            pass
        return pantalla
    return _idiomas.idioma_usuario(usu_id, usuario.get('USU_EMP_ID'))


@app.route('/api/idiomas', methods=['GET'])
def idiomas_disponibles():
    """Los 12 idiomas y el que corresponde a quien pregunta."""
    import idiomas as _idiomas
    lang = _idiomas.idioma_respuesta()
    return jsonify({'success': True, 'idiomas': list(_idiomas.IDIOMAS), 'rtl': list(_idiomas.RTL),
                    'idioma': lang, 'dir': _idiomas.direccion(lang)})


@app.route('/api/auth/idioma', methods=['GET', 'PUT'])
@requiere_auth
def idioma_propio():
    """Idioma del usuario de la sesion (correos, avisos, push y mensajes de la API).
    El panel lo manda al cambiar de idioma."""
    import idiomas as _idiomas
    if request.method == 'PUT':
        data = request.get_json(silent=True) or {}
        lang = _idiomas.normalizar(data.get('idioma') or data.get('lang'))
        if not lang:
            return jsonify({'success': False, 'error': 'Idioma no soportado',
                            'idiomas': list(_idiomas.IDIOMAS)}), 400
        execute("UPDATE USUARIOS SET USU_IDIOMA=? WHERE USU_ID=? AND USU_EMP_ID=?", [lang, g.usu_id, g.emp_id])
        request.environ['lastmile.idioma'] = lang
        return jsonify({'success': True, 'idioma': lang, 'dir': _idiomas.direccion(lang),
                        'message': 'Idioma actualizado'})
    lang = _idiomas.idioma_usuario(g.usu_id, g.emp_id)
    return jsonify({'success': True, 'idioma': lang, 'dir': _idiomas.direccion(lang),
                    'idioma_empresa': _idiomas.idioma_empresa(g.emp_id)})


@app.route('/api/empresa/idioma', methods=['GET', 'PUT'])
@requiere_rol('admin', 'superadmin')
def idioma_de_la_empresa():
    """Idioma de la empresa: el de sus clientes y choferes que no eligieron
    uno, el de las facturas impresas y el de los correos de cobro."""
    import idiomas as _idiomas
    emp_id = get_emp_id()
    if request.method == 'PUT':
        data = request.get_json(silent=True) or {}
        lang = _idiomas.normalizar(data.get('idioma') or data.get('lang'))
        if not lang:
            return jsonify({'success': False, 'error': 'Idioma no soportado',
                            'idiomas': list(_idiomas.IDIOMAS)}), 400
        execute("UPDATE EMPRESAS SET EMP_IDIOMA=? WHERE EMP_ID=?", [lang, emp_id])
        log_audit('empresa_idioma', f'idioma={lang}', 'EMPRESAS', emp_id)
        return jsonify({'success': True, 'idioma': lang, 'message': 'Idioma actualizado'})
    lang = _idiomas.idioma_empresa(emp_id)
    return jsonify({'success': True, 'idioma': lang, 'dir': _idiomas.direccion(lang)})


@app.route('/api/auth/login', methods=['POST'])
@limiter.limit("10 per minute")
def auth_login():
    global _lockout_cols_migrated
    import login_throttle
    data = request.get_json() or {}
    user = (data.get('user') or '').strip()
    passwd = data.get('pass') or ''
    emp_id_param = data.get('emp_id')

    if not user or not passwd:
        return jsonify({'success': False, 'error': 'Usuario y contrasena requeridos'})

    # Ensure lockout columns exist (run once)
    if not _lockout_cols_migrated:
        try:
            ensure_lockout_columns()
            _lockout_cols_migrated = True
        except Exception:
            pass

    plain = passwd.strip()
    ip = request.remote_addr or '-'  # IP real (ProxyFix)
    try:
        emp_scope = int(emp_id_param) if emp_id_param else None
    except (TypeError, ValueError):
        emp_scope = None
    uip = login_throttle.user_ip_key(user, emp_scope, ip)
    ipk = login_throttle.ip_key(ip)

    # Freno de quien se equivoca (misma respuesta exista o no la cuenta).
    wait = login_throttle.blocked_seconds([uip, ipk])
    if wait:
        return _throttled_response(wait)

    try:
        sql = (
            "SELECT U.USU_ID, U.USU_USUARIO, U.USU_NOMBRE, U.USU_ROL, U.USU_EMAIL, "
            "U.USU_EMP_ID, U.USU_PASS, E.EMP_NOMBRE, E.EMP_EMAIL_VERIFIED, "
            "COALESCE(U.USU_TOKEN_VERSION, 0) AS USU_TOKEN_VERSION "
            "FROM USUARIOS U "
            "LEFT JOIN EMPRESAS E ON U.USU_EMP_ID = E.EMP_ID "
            "WHERE UPPER(U.USU_USUARIO) = UPPER(?) AND U.USU_ACTIVO = 'S'"
        )
        params = [user]
        if emp_scope:
            sql += " AND U.USU_EMP_ID = ?"
            params.append(emp_scope)
        rows = query(sql, params)
    except Exception:
        try:
            sql = (
                "SELECT U.USU_ID, U.USU_USUARIO, U.USU_NOMBRE, U.USU_ROL, "
                "U.USU_EMP_ID, U.USU_PASS, E.EMP_NOMBRE "
                "FROM USUARIOS U "
                "LEFT JOIN EMPRESAS E ON U.USU_EMP_ID = E.EMP_ID "
                "WHERE UPPER(U.USU_USUARIO) = UPPER(?) AND U.USU_ACTIVO = 'S'"
            )
            params = [user]
            if emp_scope:
                sql += " AND U.USU_EMP_ID = ?"
                params.append(emp_scope)
            rows = query(sql, params)
        except Exception:
            return jsonify({'success': False, 'error': 'Tabla USUARIOS no existe. Ejecuta el script de setup.'})

    # Verifica la contrasena de cada usuario que coincide (usuarios duplicados entre tenants)
    matched = None
    if not rows:
        _dummy_password_check(plain)
    for row in rows:
        db_pass = str(row.get('USU_PASS', '')).strip()
        if verify_password(plain, db_pass):
            matched = row
            break

    if not matched:
        # Fallo: cuenta por (usuario, tenant) de cada cuenta candidata, por
        # (usuario, IP) y por IP. Nunca bloquea a otros tenants por si solo.
        emps = sorted({r.get('USU_EMP_ID') for r in rows if r.get('USU_EMP_ID')}) or [emp_scope]
        keys = [uip, ipk] + [login_throttle.user_key(user, e) for e in emps]
        login_throttle.register_failure(keys)
        for row in rows:  # informativo para /api/usuarios/lock-status
            try:
                acct_wait = login_throttle.blocked_seconds([login_throttle.user_key(user, row.get('USU_EMP_ID'))])
                execute(
                    "UPDATE USUARIOS SET USU_FAILED_ATTEMPTS=COALESCE(USU_FAILED_ATTEMPTS, 0)+1, "
                    "USU_LAST_FAILED_AT=NOW(), USU_LOCKED_UNTIL=? WHERE USU_ID=?",
                    [datetime.utcnow() + timedelta(seconds=acct_wait) if acct_wait else None, row['USU_ID']])
            except Exception:
                pass
        wait = login_throttle.blocked_seconds(keys)
        if wait:
            return _throttled_response(wait)
        # 200 como antes: las apps moviles tratan un 401 como sesion vencida.
        return jsonify({'success': False, 'error': LOGIN_FAIL_MESSAGE})

    # Contrasena correcta, pero la cuenta esta frenada por fuerza bruta distribuida:
    # misma respuesta que con contrasena incorrecta frenada.
    ukey = login_throttle.user_key(user, matched.get('USU_EMP_ID'))
    wait = login_throttle.blocked_seconds([ukey])
    if wait:
        return _throttled_response(wait)

    # Login exitoso: reset de contadores de esa cuenta
    login_throttle.clear([uip, ukey])
    try:
        execute(
            "UPDATE USUARIOS SET USU_FAILED_ATTEMPTS=0, USU_LOCKED_UNTIL=NULL, USU_LAST_FAILED_AT=NULL WHERE USU_ID=?",
            [matched['USU_ID']]
        )
    except Exception:
        pass

    # Check email verification (skip for superadmin and existing users without the column)
    email_verified = matched.get('EMP_EMAIL_VERIFIED')
    if email_verified is None and matched.get('USU_EMP_ID'):
        # La consulta de respaldo (la del except de arriba) no trae la columna,
        # y entonces esto se saltaba la verificacion por completo. Se pregunta
        # aparte: si la base sí tiene la columna, la puerta sigue cerrada.
        try:
            _ev = query('SELECT EMP_EMAIL_VERIFIED FROM EMPRESAS WHERE EMP_ID = ?',
                        [matched['USU_EMP_ID']])
            if _ev:
                email_verified = _ev[0].get('EMP_EMAIL_VERIFIED')
        except Exception:
            pass
    if email_verified is not None and email_verified != 'S':
        return jsonify({
            'success': False,
            'error': 'Email no verificado. Revisa tu correo o solicita un nuevo enlace.',
            'email_verification_required': True,
            'email': matched.get('USU_EMAIL', '')
        }), 403

    # Gate de LICENCIA: sin licencia vigente no hay token (apps chofer/cliente y panel).
    if matched.get('USU_ROL') != 'superadmin' and matched.get('USU_EMP_ID'):
        try:
            from billing_service import licencia_bloqueo
            bloqueo = licencia_bloqueo(matched['USU_EMP_ID'])
            if bloqueo:
                resp = {
                    'success': False,
                    'error': bloqueo['mensaje'],
                    'code': bloqueo['code'],
                }
                # Vencida o pausada por falta de pago: el admin recibe un token que
                # SOLO abre /api/billing/{estado,planes,checkout,portal,pagos} (el gate
                # de licencia bloquea todo lo demas) para que pague y se reactive solo.
                if bloqueo.get('pagable') and matched.get('USU_ROL') == 'admin':
                    resp['pagable'] = True
                    resp['billing_token'] = generate_token(
                        matched['USU_ID'], matched['USU_EMP_ID'], matched['USU_ROL'], matched['USU_USUARIO'])
                    resp['billing_url'] = '/panel-admin.html#billing'
                    resp['data'] = {'emp_id': matched['USU_EMP_ID'], 'usuario': matched['USU_USUARIO'],
                                    'nombre': matched['USU_NOMBRE'], 'rol': matched['USU_ROL'],
                                    'empresa': matched.get('EMP_NOMBRE', '')}
                return jsonify(resp), 403
        except Exception:
            pass

    # Migracion transparente: si el hash almacenado era SHA-256 heredado, re-hashea a bcrypt.
    if is_legacy_hash(str(matched.get('USU_PASS', '')).strip()):
        try:
            execute("UPDATE USUARIOS SET USU_PASS=? WHERE USU_ID=?",
                    [hash_password(plain), matched['USU_ID']])
        except Exception:
            pass

    tv = matched.get('USU_TOKEN_VERSION')
    token = generate_token(
        matched['USU_ID'], matched['USU_EMP_ID'], matched['USU_ROL'], matched['USU_USUARIO'], tv=tv
    )
    refresh = generate_refresh_token(
        matched['USU_ID'], matched['USU_EMP_ID'], matched['USU_ROL'], matched['USU_USUARIO'], tv=tv
    )
    idioma = _idioma_al_entrar(matched)
    # Pais, moneda y unidades de la empresa: las apps moviles y el panel
    # muestran montos y distancias como opera esa empresa (MXN y km en Mexico).
    try:
        from paises import config_empresa
        _reg = config_empresa(matched['USU_EMP_ID'])
    except Exception:
        _reg = {'pais': 'MX', 'moneda': 'MXN', 'unidades': 'km'}
    return jsonify({
        'success': True,
        'token': token,
        'refresh_token': refresh,
        'expires_in': 43200,
        'idioma': idioma,
        'dir': 'rtl' if idioma == 'ar' else 'ltr',
        'data': {
            'emp_id': matched['USU_EMP_ID'],
            'usuario': matched['USU_USUARIO'],
            'nombre': matched['USU_NOMBRE'],
            'rol': matched['USU_ROL'],
            'email': matched.get('USU_EMAIL', ''),
            'empresa': matched.get('EMP_NOMBRE', ''),
            'pais': _reg['pais'],
            'moneda': _reg['moneda'],
            'unidades': _reg['unidades'],
        }
    })


@app.route('/api/auth/refresh', methods=['POST'])
@limiter.limit("30 per minute")
def auth_refresh():
    """Intercambia un refresh token por un nuevo access token.

    Revisa blacklist, usuario activo, version de token y rol vigente en BD."""
    data = request.get_json() or {}
    refresh_token = data.get('refresh_token') or ''
    if not refresh_token:
        return jsonify({'success': False, 'error': 'refresh_token requerido'}), 400
    # Revalidar licencia en cada refresh: una licencia suspendida/vencida
    # no puede seguir renovando tokens (life 7 dias).
    try:
        from auth import decode_token
        payload = decode_token(refresh_token)
        if payload and payload.get('rol') != 'superadmin' and payload.get('emp_id'):
            from billing_service import licencia_bloqueo
            bloqueo = licencia_bloqueo(payload['emp_id'])
            if bloqueo:
                return jsonify({'success': False, 'error': bloqueo['mensaje'], 'code': bloqueo['code']}), 401
    except Exception:
        pass
    new_token, err = refresh_access_token(refresh_token)
    if err:
        return jsonify({'success': False, 'error': err}), 401
    return jsonify({'success': True, 'token': new_token, 'expires_in': 43200})


@app.route('/api/auth/logout', methods=['POST'])
@requiere_auth
def auth_logout():
    """Cierra sesion: invalida el token actual y su refresh (blacklist persistente)."""
    from auth import decode_token
    token = current_token()
    if token:
        blacklist_token(token)
    if getattr(g, 'soporte', None):
        log_audit('soporte_salir', f'superadmin={g.soporte} salio de la sesion de {g.usuario}', 'USUARIOS', g.usu_id)
    # También blacklistear el refresh token si viene en el body (solo si es del mismo usuario)
    data = request.get_json(silent=True) or {}
    refresh_tok = data.get('refresh_token', '')
    if refresh_tok:
        payload = decode_token(refresh_tok)
        if payload and str(payload.get('usu_id')) == str(g.usu_id):
            blacklist_token(refresh_tok, payload)
    return jsonify({'success': True, 'message': 'Sesion cerrada'})


@app.route('/api/auth/change-password', methods=['POST'])
@requiere_auth
def change_password():
    """Cambia la contrasena del usuario autenticado. Invalida TODAS sus sesiones."""
    from auth import bump_token_version, via_api_key
    if via_api_key():
        return jsonify({'success': False, 'error': 'Esta accion requiere iniciar sesion (no una llave de API)'}), 403
    data = request.get_json() or {}
    current_pass = data.get('current_password', '')
    new_pass = data.get('new_password', '')

    if not current_pass or not new_pass:
        return jsonify({'success': False, 'error': 'Contraseña actual y nueva requeridas'}), 400

    pwd_ok, pwd_err = validate_password_strength(new_pass)
    if not pwd_ok:
        return jsonify({'success': False, 'error': pwd_err}), 400

    try:
        rows = query(
            "SELECT USU_ID, USU_PASS FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?",
            [g.usu_id, g.emp_id]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error consultando usuario'}), 500

    if not rows:
        return jsonify({'success': False, 'error': 'Usuario no encontrado'}), 404

    user = rows[0]
    if not verify_password(current_pass, str(user.get('USU_PASS', '')).strip()):
        return jsonify({'success': False, 'error': 'Contraseña actual incorrecta'}), 400

    new_hash = hash_password(new_pass)
    try:
        execute(
            "UPDATE USUARIOS SET USU_PASS=?, USU_UPDATED=NOW() WHERE USU_ID=?",
            [new_hash, g.usu_id]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error actualizando contraseña'}), 500

    # Invalidar TODOS los tokens del usuario (access y refresh de cualquier sesion)
    bump_token_version(g.usu_id)
    token = current_token()
    if token:
        blacklist_token(token)
    log_audit('password_changed', f'usu_id={g.usu_id}', 'USUARIOS', g.usu_id)

    return jsonify({'success': True, 'message': 'Contraseña actualizada. Inicia sesion nuevamente.'})


# ========================================
# MI CUENTA: perfil y llaves de API
# ========================================
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _solo_sesion():
    """Perfil y llaves se gestionan con sesion, no con una llave de API."""
    from auth import via_api_key
    if via_api_key():
        return jsonify({'success': False, 'error': 'Esta accion requiere iniciar sesion (no una llave de API)'}), 403
    return None


@app.route('/api/auth/perfil', methods=['GET', 'PUT'])
@requiere_auth
def mi_perfil():
    """Datos de la persona que inicio sesion (Mi cuenta > Mi perfil)."""
    if request.method == 'GET':
        rows = query("SELECT USU_USUARIO, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, USU_CARGO FROM USUARIOS "
                     "WHERE USU_ID=? AND USU_EMP_ID=?", [g.usu_id, g.emp_id])
        if not rows:
            return jsonify({'success': False, 'error': 'Usuario no encontrado'}), 404
        return jsonify({'success': True, 'data': rows[0]})
    bloqueo = _solo_sesion()
    if bloqueo:
        return bloqueo
    data = request.get_json(silent=True) or {}
    nombre = str(data.get('nombre') or '').strip()[:120]
    email = str(data.get('email') or '').strip()[:160]
    telefono = re.sub(r'[^\d+]', '', str(data.get('telefono') or ''))[:20]
    cargo = str(data.get('cargo') or '').strip()[:80]
    if not nombre:
        return jsonify({'success': False, 'error': 'El nombre es obligatorio'}), 400
    if email and not _EMAIL_RE.match(email):
        return jsonify({'success': False, 'error': 'Email invalido'}), 400
    if email and query("SELECT USU_ID FROM USUARIOS WHERE UPPER(USU_EMAIL)=UPPER(?) AND USU_ID<>? AND USU_ROL<>'cliente'",
                       [email, g.usu_id]):
        return jsonify({'success': False, 'error': 'Ese email ya lo usa otra cuenta'}), 400
    execute("UPDATE USUARIOS SET USU_NOMBRE=?, USU_EMAIL=?, USU_TELEFONO=?, USU_CARGO=? WHERE USU_ID=? AND USU_EMP_ID=?",
            [nombre, email, telefono, cargo, g.usu_id, g.emp_id])
    log_audit('perfil_actualizado', f'usu_id={g.usu_id}', 'USUARIOS', g.usu_id)
    return jsonify({'success': True, 'message': 'Perfil actualizado'})


@app.route('/api/empresa/api-keys', methods=['GET', 'POST'])
@requiere_rol('admin')
def empresa_api_keys():
    import api_keys
    bloqueo = _solo_sesion()
    if bloqueo:
        return bloqueo
    emp_id = get_emp_id()
    permitida = api_keys.api_permitida(emp_id)
    if request.method == 'GET':
        return jsonify({'success': True, 'data': api_keys.listar(emp_id), 'permitida': permitida})
    if not permitida:
        return jsonify({'success': False, 'code': 'PLAN_SIN_API', 'upgrade_url': '/panel-admin.html#billing',
                        'error': 'Tu plan no incluye la API: sube a Pro o Enterprise para generar llaves'}), 402
    llave, fila = api_keys.crear(emp_id, g.usu_id, (request.get_json(silent=True) or {}).get('nombre'))
    if not llave:
        return jsonify({'success': False, 'error': fila}), 400
    log_audit('api_key_creada', f'key_id={fila.get("KEY_ID")}', 'API_KEYS', fila.get('KEY_ID'))
    return jsonify({'success': True, 'data': dict(fila, llave=llave),
                    'message': 'Copia la llave ahora: no se volvera a mostrar'})


@app.route('/api/empresa/api-keys/<int:key_id>', methods=['DELETE'])
@requiere_rol('admin')
def empresa_api_key_revocar(key_id):
    import api_keys
    bloqueo = _solo_sesion()
    if bloqueo:
        return bloqueo
    if not api_keys.revocar(get_emp_id(), key_id):
        return jsonify({'success': False, 'error': 'Llave no encontrada'}), 404
    log_audit('api_key_revocada', f'key_id={key_id}', 'API_KEYS', key_id)
    return jsonify({'success': True, 'message': 'Llave revocada'})


# ========================================
# AUTH: Email Verification
# ========================================
@app.route('/api/auth/verify-email', methods=['GET'])
def verify_email():
    """Verifica el email de una cuenta nueva con el token enviado."""
    # Ensure verification columns exist
    try:
        ensure_lockout_columns()
    except Exception:
        pass

    token = request.args.get('token', '').strip()
    if not token:
        return send_from_directory('web', 'landing.html')

    try:
        rows = query(
            "SELECT EMP_ID, EMP_NOMBRE, EMP_EMAIL FROM EMPRESAS "
            "WHERE EMP_VERIFICATION_TOKEN=? AND EMP_EMAIL_VERIFIED='N' "
            "AND EMP_VERIFICATION_EXPIRES > NOW()",
            [token]
        )
    except Exception:
        return send_from_directory('web', 'landing.html')

    # Quien abre el enlace del correo es una persona en su navegador: en vez del
    # JSON crudo se le lleva al login, que le avisa en su idioma si quedo
    # verificada (verificado=1/0) y abre en el idioma de la cuenta (lang=xx).
    # Un cliente de la API sigue recibiendo JSON.
    import idiomas as _idiomas
    desde_navegador = request.accept_mimetypes.best_match(['application/json', 'text/html']) == 'text/html'

    if not rows:
        if desde_navegador:
            return redirect('/login?verificado=0&lang=%s' % _idiomas.idioma_respuesta())
        return jsonify({'success': False, 'error': 'Token inválido, expirado o ya utilizado'}), 400

    empresa = rows[0]

    try:
        execute(
            "UPDATE EMPRESAS SET EMP_EMAIL_VERIFIED='S', EMP_ESTATUS='ACTIVA', "
            "EMP_VERIFICATION_TOKEN=NULL, EMP_VERIFICATION_EXPIRES=NULL WHERE EMP_ID=?",
            [empresa['EMP_ID']]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error activando cuenta'}), 500
    try:
        from referidos import bono_al_referente
        bono_al_referente(empresa['EMP_ID'])
    except Exception as e:
        print(f'[REFERIDOS] bono omitido: {e}')

    if desde_navegador:
        lang = _idiomas.idioma_de_pantalla() or _idiomas.idioma_empresa(empresa['EMP_ID'])
        return redirect('/login?verificado=1&lang=%s' % lang)
    return jsonify({
        'success': True,
        'message': 'Email verificado. Ya puedes iniciar sesión.',
        'empresa': empresa.get('EMP_NOMBRE', ''),
        'email': empresa.get('EMP_EMAIL', '')
    })


@app.route('/api/auth/resend-verification', methods=['POST'])
@limiter.limit("3 per minute")
def resend_verification():
    """Reenvía el email de verificación."""
    # Ensure verification columns exist
    try:
        ensure_lockout_columns()
    except Exception:
        pass

    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()

    if not email:
        return jsonify({'success': False, 'error': 'Email requerido'}), 400

    # Antes de consultar la cuenta: si el sistema no puede enviar correos, la
    # respuesta tiene que ser la misma exista o no la cuenta, o el 503 delataria
    # cuales existen.
    try:
        from notification_service import email_service as _es
        if not getattr(_es, 'enabled', False):
            print('[ERROR] Reenvio de verificacion: el correo no esta configurado')
            return jsonify({
                'success': False,
                'error': 'Ahora mismo no podemos enviar correos. Pide que te activen la cuenta.',
                'correo_estado': 'NO_CONFIGURADO'
            }), 503
    except Exception:
        pass

    try:
        rows = query(
            "SELECT EMP_ID, EMP_NOMBRE, EMP_EMAIL, EMP_VERIFICATION_TOKEN "
            "FROM EMPRESAS WHERE UPPER(EMP_EMAIL)=UPPER(?) AND EMP_EMAIL_VERIFIED='N'",
            [email]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error consultando cuenta'}), 500

    if not rows:
        return jsonify({
            'success': True,
            'message': 'Si el email existe y no está verificado, recibirás un correo.'
        })

    empresa = rows[0]
    token = empresa.get('EMP_VERIFICATION_TOKEN')
    if not token:
        import secrets as _secrets
        token = _secrets.token_urlsafe(32)
        expires = datetime.utcnow() + timedelta(hours=24)
        try:
            execute(
                "UPDATE EMPRESAS SET EMP_VERIFICATION_TOKEN=?, EMP_VERIFICATION_EXPIRES=? WHERE EMP_ID=?",
                [token, expires, empresa['EMP_ID']]
            )
        except Exception:
            pass

    from correos_i18n import correo_verificacion
    from idiomas import idioma_empresa
    idioma = idioma_empresa(empresa['EMP_ID'])
    verify_url = f'{request.host_url.rstrip("/")}/api/auth/verify-email?token={token}&lang={idioma}'
    asunto_verif, html_body = correo_verificacion(idioma, empresa.get('EMP_NOMBRE', ''), None, verify_url)
    correo = {'success': False, 'status': 'FALLIDO'}
    try:
        from notification_service import email_service
        correo = email_service.send(
            to=email,
            subject=asunto_verif,
            html_body=html_body
        ) or correo
    except Exception as e:
        correo = {'success': False, 'status': 'FALLIDO', 'error': str(e)[:120]}

    if not correo.get('success'):
        print('[ERROR] Reenvio de verificacion: no salio (%s)' % correo.get('status'))

    return jsonify({
        'success': True,
        'message': 'Si el email existe y no está verificado, recibirás un correo.'
    })


# ========================================
# AUTH: Password Reset (Forgot Password)
# ========================================
import secrets
import string


def _generate_reset_code(length=6):
    """Genera un codigo numerico de 6 digitos para reset de contrasena."""
    return ''.join(secrets.choice(string.digits) for _ in range(length))


def _generate_reset_token():
    """Genera un token unico para el link de reset."""
    return secrets.token_urlsafe(32)


def _get_reset_table_sql():
    """SQL para crear la tabla de tokens si no existe."""
    if USE_POSTGRES:
        return """
            CREATE TABLE IF NOT EXISTS PASSWORD_RESET_TOKENS (
                PRT_ID SERIAL PRIMARY KEY,
                EMP_ID INTEGER NOT NULL,
                USU_ID INTEGER NOT NULL,
                PRT_TOKEN TEXT NOT NULL,
                PRT_CODE TEXT NOT NULL,
                PRT_EXPIRES_AT TIMESTAMP NOT NULL,
                PRT_USED TEXT DEFAULT 'N',
                PRT_ATTEMPTS INTEGER DEFAULT 0,
                PRT_CREATED_AT TIMESTAMP DEFAULT NOW(),
                PRT_IP_ADDRESS TEXT,
                UNIQUE(PRT_TOKEN)
            )
        """
    else:
        return """
            CREATE TABLE IF NOT EXISTS PASSWORD_RESET_TOKENS (
                PRT_ID INTEGER PRIMARY KEY AUTOINCREMENT,
                EMP_ID INTEGER NOT NULL,
                USU_ID INTEGER NOT NULL,
                PRT_TOKEN TEXT NOT NULL UNIQUE,
                PRT_CODE TEXT NOT NULL,
                PRT_EXPIRES_AT TIMESTAMP NOT NULL,
                PRT_USED TEXT DEFAULT 'N',
                PRT_ATTEMPTS INTEGER DEFAULT 0,
                PRT_CREATED_AT TIMESTAMP DEFAULT (datetime('now')),
                PRT_IP_ADDRESS TEXT
            )
        """


RESET_CODE_MAX_ATTEMPTS = 5


def _ensure_reset_table():
    """Crea PASSWORD_RESET_TOKENS y agrega PRT_ATTEMPTS si falta (idempotente)."""
    try:
        execute(_get_reset_table_sql())
    except Exception:
        pass
    try:
        if USE_POSTGRES:
            from db import run_setup_sql
            run_setup_sql(["ALTER TABLE PASSWORD_RESET_TOKENS ADD COLUMN IF NOT EXISTS PRT_ATTEMPTS INTEGER DEFAULT 0"])
        else:
            cols = {str(c.get('name', '')).upper() for c in query("PRAGMA table_info(PASSWORD_RESET_TOKENS)")}
            if cols and 'PRT_ATTEMPTS' not in cols:
                execute("ALTER TABLE PASSWORD_RESET_TOKENS ADD COLUMN PRT_ATTEMPTS INTEGER DEFAULT 0")
    except Exception as e:
        print(f'[RESET] PRT_ATTEMPTS migration skipped: {e}')


_reset_table_ready = False


def _reset_table_once():
    global _reset_table_ready
    if not _reset_table_ready:
        _ensure_reset_table()
        _reset_table_ready = True


def _hash_reset_code(reset_token, code):
    """HMAC del codigo (con el token de la fila como sal): la BD nunca guarda el
    codigo en claro y un volcado no permite probar el millon de combinaciones
    sin la llave del servidor."""
    key = (app.secret_key or '').encode('utf-8')
    return _hmac.new(key, f'{reset_token}:{code}'.encode('utf-8'), 'sha256').hexdigest()


def _reset_code_matches(record, code):
    stored = str(record.get('PRT_CODE') or '')
    if re.fullmatch(r'\d{6}', stored):  # filas viejas (antes del hash)
        return _hmac.compare_digest(stored, code)
    return _hmac.compare_digest(stored, _hash_reset_code(record.get('PRT_TOKEN', ''), code))


@app.route('/api/auth/forgot-password', methods=['POST'])
@limiter.limit("5 per minute")
def forgot_password():
    """
    Solicita reset de contrasena.
    Envía un codigo de 6 digitos al email del usuario.
    """
    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()
    emp_id_param = data.get('emp_id')

    if not email:
        return jsonify({'success': False, 'error': 'Email requerido'}), 400

    _reset_table_once()

    try:
        sql = (
            "SELECT U.USU_ID, U.USU_EMP_ID, U.USU_USUARIO, U.USU_NOMBRE, U.USU_EMAIL "
            "FROM USUARIOS U "
            "WHERE UPPER(U.USU_EMAIL) = UPPER(?) AND U.USU_ACTIVO = 'S'"
        )
        params = [email]
        if emp_id_param:
            sql += " AND U.USU_EMP_ID = ?"
            params.append(emp_id_param)
        rows = query(sql, params)
    except Exception:
        return jsonify({'success': False, 'error': 'Error consultando usuario'}), 500

    if not rows:
        return jsonify({
            'success': True,
            'message': 'Si el email existe, recibirás un código de verificación'
        })

    user = rows[0]
    reset_code = _generate_reset_code()
    reset_token = _generate_reset_token()
    expires_at = datetime.utcnow() + timedelta(minutes=15)
    ip_address = request.remote_addr or ''

    try:
        # Un solo codigo vivo por usuario: el nuevo anula los anteriores.
        execute(
            "UPDATE PASSWORD_RESET_TOKENS SET PRT_USED = 'X' WHERE USU_ID = ? AND PRT_USED IN ('N', 'V')",
            [user['USU_ID']]
        )
        execute(
            "INSERT INTO PASSWORD_RESET_TOKENS (EMP_ID, USU_ID, PRT_TOKEN, PRT_CODE, PRT_EXPIRES_AT, PRT_IP_ADDRESS, "
            "PRT_ATTEMPTS) VALUES (?, ?, ?, ?, ?, ?, 0)",
            [user['USU_EMP_ID'], user['USU_ID'], reset_token, _hash_reset_code(reset_token, reset_code),
             expires_at, ip_address]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error generando código'}), 500

    from correos_i18n import correo_recuperacion
    from idiomas import idioma_usuario
    asunto_reset, html_body = correo_recuperacion(idioma_usuario(user['USU_ID'], user.get('USU_EMP_ID')),
                                                  user.get('USU_NOMBRE') or '', reset_code)

    try:
        from notification_service import email_service
        email_service.send(
            to=email,
            subject=asunto_reset,
            html_body=html_body
        )
    except Exception:
        pass

    return jsonify({
        'success': True,
        'message': 'Si el email existe, recibirás un código de verificación'
    })


@app.route('/api/auth/verify-reset-code', methods=['POST'])
@limiter.limit("10 per minute")
def verify_reset_code():
    """
    Verifica el código de reset de contraseña.
    Devuelve un token temporal para usar en reset-password.
    """
    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()
    code = (data.get('code') or '').strip()

    if not email or not code:
        return jsonify({'success': False, 'error': 'Email y código requeridos'}), 400

    _reset_table_once()
    invalid = (jsonify({'success': False, 'error': 'Código inválido o expirado'}), 400)

    # Solo el codigo vivo mas reciente cuenta (forgot anula los anteriores).
    try:
        rows = query(
            "SELECT PRT.*, U.USU_USUARIO, U.USU_NOMBRE "
            "FROM PASSWORD_RESET_TOKENS PRT "
            "JOIN USUARIOS U ON PRT.USU_ID = U.USU_ID "
            "WHERE UPPER(U.USU_EMAIL) = UPPER(?) AND PRT.PRT_USED = 'N' "
            "AND PRT.PRT_EXPIRES_AT > NOW() "
            "ORDER BY PRT.PRT_ID DESC LIMIT 1",
            [email]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error verificando código'}), 500

    if not rows:
        return invalid

    token_record = rows[0]
    attempts = int(token_record.get('PRT_ATTEMPTS') or 0)
    if attempts >= RESET_CODE_MAX_ATTEMPTS:
        try:
            execute("UPDATE PASSWORD_RESET_TOKENS SET PRT_USED = 'X' WHERE PRT_ID = ?", [token_record['PRT_ID']])
        except Exception:
            pass
        return invalid

    if not _reset_code_matches(token_record, code):
        attempts += 1
        try:
            execute(
                "UPDATE PASSWORD_RESET_TOKENS SET PRT_ATTEMPTS = ?, "
                "PRT_USED = CASE WHEN ? >= ? THEN 'X' ELSE PRT_USED END WHERE PRT_ID = ?",
                [attempts, attempts, RESET_CODE_MAX_ATTEMPTS, token_record['PRT_ID']]
            )
        except Exception:
            pass
        return invalid

    try:
        execute(
            "UPDATE PASSWORD_RESET_TOKENS SET PRT_USED = 'V' WHERE PRT_ID = ?",
            [token_record['PRT_ID']]
        )
    except Exception:
        pass

    return jsonify({
        'success': True,
        'message': 'Código verificado correctamente',
        'reset_token': token_record['PRT_TOKEN'],
        'usuario': token_record.get('USU_USUARIO', ''),
        'expires_in': 900
    })


@app.route('/api/auth/reset-password', methods=['POST'])
@limiter.limit("5 per minute")
def reset_password():
    """
    Restablece la contraseña usando el token de reset.
    """
    data = request.get_json() or {}
    reset_token = (data.get('reset_token') or '').strip()
    new_password = data.get('new_password') or ''

    if not reset_token or not new_password:
        return jsonify({'success': False, 'error': 'Token y nueva contraseña requeridos'}), 400

    pwd_ok, pwd_err = validate_password_strength(new_password)
    if not pwd_ok:
        return jsonify({'success': False, 'error': pwd_err}), 400

    try:
        rows = query(
            "SELECT PRT.* FROM PASSWORD_RESET_TOKENS PRT "
            "WHERE PRT.PRT_TOKEN = ? AND PRT.PRT_USED = 'V' AND PRT.PRT_EXPIRES_AT > NOW()",
            [reset_token]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error verificando token'}), 500

    if not rows:
        return jsonify({'success': False, 'error': 'Token inválido, expirado o ya utilizado'}), 400

    token_record = rows[0]
    hashed_password = hash_password(new_password)

    try:
        execute(
            "UPDATE USUARIOS SET USU_PASS = ?, USU_UPDATED = NOW() WHERE USU_ID = ?",
            [hashed_password, token_record['USU_ID']]
        )
    except Exception:
        return jsonify({'success': False, 'error': 'Error actualizando contraseña'}), 500

    try:
        execute(
            "UPDATE PASSWORD_RESET_TOKENS SET PRT_USED = 'Y' WHERE PRT_ID = ?",
            [token_record['PRT_ID']]
        )
    except Exception:
        pass

    # Quien tenia la sesion abierta (o el token robado) queda fuera.
    from auth import bump_token_version
    bump_token_version(token_record['USU_ID'])

    return jsonify({
        'success': True,
        'message': 'Contraseña actualizada correctamente'
    })


# ========================================
# SETUP: Crear tabla USUARIOS (temporal)
# ========================================
@app.route('/api/setup/usuarios', methods=['POST'])
@limiter.limit("2 per hour")
@requiere_superadmin
def setup_usuarios():
    """Crea la tabla USUARIOS y carga datos de prueba."""
    try:
        try:
            execute("DROP TABLE IF EXISTS USUARIOS CASCADE")
        except Exception:
            pass

        if USE_POSTGRES:
            execute("""
                CREATE TABLE USUARIOS (
                    USU_ID SERIAL PRIMARY KEY,
                    USU_EMP_ID INTEGER NOT NULL,
                    USU_USUARIO TEXT NOT NULL,
                    USU_PASS TEXT NOT NULL,
                    USU_NOMBRE TEXT NOT NULL,
                    USU_EMAIL TEXT,
                    USU_TELEFONO TEXT,
                    USU_ROL TEXT NOT NULL DEFAULT 'operacion',
                    USU_ACTIVO TEXT DEFAULT 'S',
                    USU_CREATED TIMESTAMP DEFAULT NOW(),
                    USU_UPDATED TIMESTAMP DEFAULT NOW()
                )
            """)
        else:
            execute("""
                CREATE TABLE USUARIOS (
                    USU_ID INTEGER PRIMARY KEY AUTOINCREMENT,
                    USU_EMP_ID INTEGER NOT NULL,
                    USU_USUARIO TEXT NOT NULL,
                    USU_PASS TEXT NOT NULL,
                    USU_NOMBRE TEXT NOT NULL,
                    USU_EMAIL TEXT,
                    USU_TELEFONO TEXT,
                    USU_ROL TEXT NOT NULL DEFAULT 'operacion',
                    USU_ACTIVO TEXT DEFAULT 'S',
                    USU_CREATED TEXT DEFAULT (datetime('now')),
                    USU_UPDATED TEXT DEFAULT (datetime('now'))
                )
            """)

        try:
            execute("CREATE INDEX IX_USU_USER ON USUARIOS(USU_USUARIO)")
            execute("CREATE INDEX IX_USU_EMP ON USUARIOS(USU_EMP_ID)")
        except Exception:
            pass

        users = [
            (1, 'admin', 'admin123', 'Administrador', 'admin@delivery.mx', 'admin'),
            (1, 'operador', 'oper123', 'Operador General', 'ops@delivery.mx', 'operacion'),
            (1, 'chofer1', 'chof123', 'Carlos Rodriguez', 'carlos@delivery.mx', 'chofer'),
            (1, 'chofer2', 'chof123', 'Maria Lopez', 'maria@delivery.mx', 'chofer'),
            (1, 'cliente1', 'clie123', 'Juan Perez Store', 'juan@perez.mx', 'cliente'),
            (1, 'cliente2', 'clie123', 'Ana Garcia Shop', 'ana@garcia.mx', 'cliente'),
            (2, 'admin2', 'admin123', 'Admin Transporte Rapido', 'admin@transporte.mx', 'admin'),
            (2, 'ops2', 'oper123', 'Operador TR', 'ops@transporte.mx', 'operacion'),
            (2, 'chofer3', 'chof123', 'Pedro Sanchez', 'pedro@transporte.mx', 'chofer'),
            (2, 'cliente3', 'clie123', 'Tienda Rodriguez', 'tienda@rodriguez.mx', 'cliente'),
            (3, 'admin3', 'admin123', 'Admin Logistica Integral', 'admin@logistica.mx', 'admin'),
            (3, 'ops3', 'oper123', 'Operador LI', 'ops@logistica.mx', 'operacion'),
            (3, 'chofer4', 'chof123', 'Roberto Diaz', 'roberto@logistica.mx', 'chofer'),
            (3, 'cliente4', 'clie123', 'Comercial Torres', 'torres@comercial.mx', 'cliente'),
        ]

        for u in users:
            hashed_pass = hash_password(u[2].strip())
            execute(
                "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL) VALUES (?,?,?,?,?,?)",
                [u[0], u[1], hashed_pass, u[3], u[4], u[5]]
            )

        return jsonify({'success': True, 'message': f'Tabla USUARIOS creada con {len(users)} usuarios'})
    except Exception as e:
        return safe_error(e, 'setup_usuarios')


# ========================================
# SETUP: Crear tablas ZONAS y ZONA_TARIFAS
# ========================================
@app.route('/api/setup/zonas', methods=['POST'])
@limiter.limit("2 per hour")
@requiere_superadmin
def setup_zonas():
    """Crea las tablas de zonas y tarifas."""
    try:
        try:
            execute("DROP TABLE ZONA_TARIFAS")
        except Exception:
            pass
        try:
            execute("DROP TABLE ZONAS")
        except Exception:
            pass

        execute("""
            CREATE TABLE ZONAS (
                ZON_ID INTEGER PRIMARY KEY AUTOINCREMENT,
                ZON_EMP_ID INTEGER NOT NULL,
                ZON_NOMBRE TEXT NOT NULL,
                ZON_DESCRIPCION TEXT,
                ZON_COLOR TEXT DEFAULT '#6366f1',
                ZON_RADIO_KM REAL DEFAULT 5.0,
                ZON_CENTRO_LAT REAL,
                ZON_CENTRO_LNG REAL,
                ZON_ACTIVO TEXT DEFAULT 'S',
                ZON_CREATED TEXT DEFAULT (datetime('now')),
                ZON_UPDATED TEXT DEFAULT (datetime('now'))
            )
        """)

        execute("""
            CREATE TABLE ZONA_TARIFAS (
                ZTA_ID INTEGER PRIMARY KEY AUTOINCREMENT,
                ZTA_ZON_ID INTEGER NOT NULL,
                ZTA_EMP_ID INTEGER NOT NULL,
                ZTA_SERVICIO TEXT DEFAULT 'ESTANDAR',
                ZTA_MONTO_BASE REAL DEFAULT 0,
                ZTA_MONTO_POR_KG REAL DEFAULT 0,
                ZTA_MONTO_POR_KM REAL DEFAULT 0,
                ZTA_MONTO_POR_M3 REAL DEFAULT 0,
                ZTA_PESO_MIN_KG REAL DEFAULT 0.5,
                ZTA_PESO_MAX_KG REAL DEFAULT 30.0,
                ZTA_DISTANCIA_MAX_KM REAL DEFAULT 50.0,
                ZTA_MONTO_MINIMO REAL DEFAULT 35.0,
                ZTA_SEGURO_PCT REAL DEFAULT 0,
                ZTA_RECARGO_URGENTE REAL DEFAULT 50,
                ZTA_ACTIVO TEXT DEFAULT 'S',
                ZTA_CREATED TEXT DEFAULT (datetime('now'))
            )
        """)

        try:
            execute("CREATE INDEX IX_ZON_EMP ON ZONAS(ZON_EMP_ID)")
        except Exception:
            pass
        try:
            execute("CREATE INDEX IX_ZTA_EMP ON ZONA_TARIFAS(ZTA_EMP_ID)")
        except Exception:
            pass
        try:
            execute("CREATE INDEX IX_ZTA_ZON ON ZONA_TARIFAS(ZTA_ZON_ID)")
        except Exception:
            pass

        zones = [
            (1, 'Centro Historico', 'Zona centro historico de CDMX', '#6366f1', 3.0, 19.4326, -99.1332),
            (1, 'Polanco / Reforma', 'Zona premium Polanco y Paseo Reforma', '#10b981', 4.0, 19.4350, -99.1950),
            (1, 'Roma / Condesa', 'Zonas populares Roma Norte y Condesa', '#f59e0b', 3.5, 19.4126, -99.1600),
            (1, 'Coyoacan / San Angel', 'Zona sur artistica y residencial', '#8b5cf6', 5.0, 19.3500, -99.1550),
            (1, 'Santa Fe / Cuajimalpa', 'Zona corporativa y comercial', '#ef4444', 6.0, 19.3600, -99.2700),
            (1, 'Del Valle / Narvarte', 'Zona residencial sur', '#06b6d4', 3.0, 19.3900, -99.1700),
            (1, 'Escandon / Tacubaya', 'Zona mixta poniente', '#ec4899', 2.5, 19.4050, -99.2000),
        ]

        for z in zones:
            execute("INSERT INTO ZONAS (ZON_EMP_ID, ZON_NOMBRE, ZON_DESCRIPCION, ZON_COLOR, ZON_RADIO_KM, ZON_CENTRO_LAT, ZON_CENTRO_LNG) VALUES (?,?,?,?,?,?,?)", list(z))

        tariffs = [
            (1, 1, 'EXPRESS', 45.00, 8.00, 5.00, 0, 0.5, 15.0, 20.0, 45.00, 2.0),
            (1, 1, 'ESTANDAR', 35.00, 5.00, 3.50, 0, 0.5, 30.0, 50.0, 35.00, 0),
            (1, 1, 'ECONOMICO', 25.00, 3.00, 2.00, 0, 1.0, 30.0, 50.0, 25.00, 0),
            (2, 1, 'EXPRESS', 55.00, 10.00, 6.00, 0, 0.5, 15.0, 25.0, 55.00, 3.0),
            (2, 1, 'ESTANDAR', 45.00, 7.00, 4.00, 0, 0.5, 30.0, 50.0, 45.00, 0),
            (2, 1, 'ECONOMICO', 35.00, 4.00, 2.50, 0, 1.0, 30.0, 50.0, 35.00, 0),
        ]

        for t in tariffs:
            execute("INSERT INTO ZONA_TARIFAS (ZTA_ZON_ID, ZTA_EMP_ID, ZTA_SERVICIO, ZTA_MONTO_BASE, ZTA_MONTO_POR_KG, ZTA_MONTO_POR_KM, ZTA_MONTO_POR_M3, ZTA_PESO_MIN_KG, ZTA_PESO_MAX_KG, ZTA_DISTANCIA_MAX_KM, ZTA_MONTO_MINIMO, ZTA_SEGURO_PCT) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", list(t))

        return jsonify({'success': True, 'message': f'Zonas creadas: {len(zones)} zonas, {len(tariffs)} tarifas'})
    except Exception as e:
        return safe_error(e, 'setup_zonas')


# ========================================
# CRUD: ZONAS DE COBERTURA
# ========================================
def _recargo_urgente_de(t):
    """Recargo por prioridad URGENTE que captura Zonas y tarifas (sin dato: el
    que promete la web, +$50; nunca negativo)."""
    from tarifas import recargo_urgente_de_entrada
    return recargo_urgente_de_entrada(t.get('recargo_urgente'))


@app.route('/api/zonas', methods=['GET'])
def get_zonas():
    emp_id = get_emp_id()
    zonas = query("SELECT * FROM ZONAS WHERE ZON_EMP_ID = ? AND ZON_ACTIVO = 'S' ORDER BY ZON_NOMBRE", [emp_id])
    for z in zonas:
        z['tarifas'] = query("SELECT * FROM ZONA_TARIFAS WHERE ZTA_ZON_ID = ? AND ZTA_EMP_ID = ? AND ZTA_ACTIVO = 'S' ORDER BY ZTA_MONTO_BASE", [z['ZON_ID'], emp_id])
    return jsonify({'success': True, 'data': zonas})


@app.route('/api/zonas', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def create_zona():
    emp_id = get_emp_id()
    data = request.get_json() or {}
    nombre = data.get('nombre', '').strip()
    if not nombre:
        return jsonify({'success': False, 'error': 'Nombre de zona requerido'})

    try:
        execute("INSERT INTO ZONAS (ZON_EMP_ID, ZON_NOMBRE, ZON_DESCRIPCION, ZON_COLOR, ZON_RADIO_KM, ZON_CENTRO_LAT, ZON_CENTRO_LNG) VALUES (?,?,?,?,?,?,?)",
                [emp_id, nombre, data.get('descripcion', ''), data.get('color', '#6366f1'),
                 data.get('radio_km', 5.0), data.get('centro_lat', 19.4326), data.get('centro_lng', -99.1332)])

        rows = query("SELECT ZON_ID FROM ZONAS WHERE ZON_EMP_ID = ? AND ZON_NOMBRE = ? ORDER BY ZON_ID DESC LIMIT 1", [emp_id, nombre])
        zon_id = rows[0]['ZON_ID'] if rows else None

        for t in data.get('tarifas', []):
            execute("INSERT INTO ZONA_TARIFAS (ZTA_ZON_ID, ZTA_EMP_ID, ZTA_SERVICIO, ZTA_MONTO_BASE, ZTA_MONTO_POR_KG, ZTA_MONTO_POR_KM, ZTA_MONTO_POR_M3, ZTA_PESO_MIN_KG, ZTA_PESO_MAX_KG, ZTA_DISTANCIA_MAX_KM, ZTA_MONTO_MINIMO, ZTA_SEGURO_PCT, ZTA_RECARGO_URGENTE) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [zon_id, emp_id, t.get('servicio', 'ESTANDAR'),
                     t.get('monto_base', 0), t.get('monto_por_kg', 0), t.get('monto_por_km', 0),
                     t.get('monto_por_m3', 0), t.get('peso_min_kg', 0.5), t.get('peso_max_kg', 30.0),
                     t.get('distancia_max_km', 50.0), t.get('monto_minimo', 35.0), t.get('seguro_pct', 0),
                     _recargo_urgente_de(t)])

        return jsonify({'success': True, 'message': f'Zona "{nombre}" creada', 'zon_id': zon_id})
    except Exception as e:
        return safe_error(e, 'create_zona')


@app.route('/api/zonas/<int:zon_id>', methods=['GET'])
def get_zona(zon_id):
    emp_id = get_emp_id()
    rows = query("SELECT * FROM ZONAS WHERE ZON_ID = ? AND ZON_EMP_ID = ?", [zon_id, emp_id])
    if not rows:
        return jsonify({'success': False, 'error': 'Zona no encontrada'}), 404
    zona = rows[0]
    zona['tarifas'] = query("SELECT * FROM ZONA_TARIFAS WHERE ZTA_ZON_ID = ? AND ZTA_EMP_ID = ? ORDER BY ZTA_SERVICIO", [zon_id, emp_id])
    return jsonify({'success': True, 'data': zona})


@app.route('/api/zonas/<int:zon_id>', methods=['PUT'])
@requiere_rol('admin', 'superadmin')
def update_zona(zon_id):
    emp_id = get_emp_id()
    data = request.get_json() or {}
    _now_sql = 'NOW()' if USE_POSTGRES else "datetime('now')"
    try:
        execute(f"UPDATE ZONAS SET ZON_NOMBRE=?, ZON_DESCRIPCION=?, ZON_COLOR=?, ZON_RADIO_KM=?, ZON_CENTRO_LAT=?, ZON_CENTRO_LNG=?, ZON_UPDATED={_now_sql} WHERE ZON_ID=? AND ZON_EMP_ID=?",
                [data.get('nombre', ''), data.get('descripcion', ''), data.get('color', '#6366f1'),
                 data.get('radio_km', 5.0), data.get('centro_lat', 19.4326), data.get('centro_lng', -99.1332),
                 zon_id, emp_id])

        for t in data.get('tarifas', []):
            zta_id = t.get('id')
            if not zta_id:
                # El panel edita las tarifas por servicio: si ya hay una activa
                # de ese servicio en la zona se ACTUALIZA. Antes cada edicion
                # insertaba otra fila y la cotizacion seguia tomando la vieja.
                previa = query("SELECT ZTA_ID FROM ZONA_TARIFAS WHERE ZTA_ZON_ID=? AND ZTA_EMP_ID=? "
                               "AND ZTA_SERVICIO=? AND COALESCE(ZTA_ACTIVO,'S')='S' ORDER BY ZTA_ID LIMIT 1",
                               [zon_id, emp_id, t.get('servicio', 'ESTANDAR')])
                zta_id = previa[0]['ZTA_ID'] if previa else None
            if zta_id:
                execute("UPDATE ZONA_TARIFAS SET ZTA_SERVICIO=?, ZTA_MONTO_BASE=?, ZTA_MONTO_POR_KG=?, ZTA_MONTO_POR_KM=?, ZTA_MONTO_POR_M3=?, ZTA_PESO_MIN_KG=?, ZTA_PESO_MAX_KG=?, ZTA_DISTANCIA_MAX_KM=?, ZTA_MONTO_MINIMO=?, ZTA_SEGURO_PCT=?, ZTA_RECARGO_URGENTE=? WHERE ZTA_ID=? AND ZTA_EMP_ID=? AND ZTA_ZON_ID=?",
                        [t.get('servicio', 'ESTANDAR'), t.get('monto_base', 0), t.get('monto_por_kg', 0),
                         t.get('monto_por_km', 0), t.get('monto_por_m3', 0), t.get('peso_min_kg', 0.5),
                         t.get('peso_max_kg', 30.0), t.get('distancia_max_km', 50.0), t.get('monto_minimo', 35.0),
                         t.get('seguro_pct', 0), _recargo_urgente_de(t), zta_id, emp_id, zon_id])
            else:
                execute("INSERT INTO ZONA_TARIFAS (ZTA_ZON_ID, ZTA_EMP_ID, ZTA_SERVICIO, ZTA_MONTO_BASE, ZTA_MONTO_POR_KG, ZTA_MONTO_POR_KM, ZTA_MONTO_POR_M3, ZTA_PESO_MIN_KG, ZTA_PESO_MAX_KG, ZTA_DISTANCIA_MAX_KM, ZTA_MONTO_MINIMO, ZTA_SEGURO_PCT, ZTA_RECARGO_URGENTE) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [zon_id, emp_id, t.get('servicio', 'ESTANDAR'), t.get('monto_base', 0), t.get('monto_por_kg', 0),
                         t.get('monto_por_km', 0), t.get('monto_por_m3', 0), t.get('peso_min_kg', 0.5),
                         t.get('peso_max_kg', 30.0), t.get('distancia_max_km', 50.0), t.get('monto_minimo', 35.0),
                         t.get('seguro_pct', 0), _recargo_urgente_de(t)])

        return jsonify({'success': True, 'message': 'Zona actualizada'})
    except Exception as e:
        return safe_error(e, 'update_zona')


@app.route('/api/zonas/<int:zon_id>', methods=['DELETE'])
@requiere_rol('admin', 'superadmin')
def delete_zona(zon_id):
    emp_id = get_emp_id()
    _now_sql = 'NOW()' if USE_POSTGRES else "datetime('now')"
    try:
        execute(f"UPDATE ZONAS SET ZON_ACTIVO='N', ZON_UPDATED={_now_sql} WHERE ZON_ID=? AND ZON_EMP_ID=?", [zon_id, emp_id])
        execute("UPDATE ZONA_TARIFAS SET ZTA_ACTIVO='N' WHERE ZTA_ZON_ID=? AND ZTA_EMP_ID=?", [zon_id, emp_id])
        log_audit('zona_deleted', f'zon_id={zon_id}')
        return jsonify({'success': True, 'message': 'Zona eliminada'})
    except Exception as e:
        return safe_error(e, 'delete_zona')


@app.route('/api/zonas/cotizar', methods=['POST'])
def cotizar_envio():
    emp_id = get_emp_id()
    data = request.get_json() or {}
    zon_id = data.get('zona_id')
    servicio = data.get('servicio', 'ESTANDAR')
    peso_kg = float(data.get('peso_kg', 1.0))
    largo_cm = float(data.get('largo_cm', 0))
    ancho_cm = float(data.get('ancho_cm', 0))
    alto_cm = float(data.get('alto_cm', 0))
    distancia_km = float(data.get('distancia_km', 0))
    valor_declarado = float(data.get('valor_declarado', 0))
    from tarifas import es_urgente, recargo_urgente_de_tarifa
    urgente = es_urgente(data.get('prioridad') or data.get('priority'))

    if not zon_id:
        return jsonify({'success': False, 'error': 'zona_id requerido'})

    rows = query("SELECT * FROM ZONA_TARIFAS WHERE ZTA_ZON_ID=? AND ZTA_EMP_ID=? AND ZTA_SERVICIO=? AND ZTA_ACTIVO='S'",
                 [zon_id, emp_id, servicio])
    if not rows:
        return jsonify({'success': False, 'error': f'No hay tarifa para servicio {servicio} en esta zona'})

    t = rows[0]
    peso_vol = (largo_cm * ancho_cm * alto_cm) / 5000.0 if all([largo_cm, ancho_cm, alto_cm]) else 0
    peso_cobrar = max(peso_kg, peso_vol)

    monto_base = float(t.get('ZTA_MONTO_BASE', 0))
    costo_kg = peso_cobrar * float(t.get('ZTA_MONTO_POR_KG', 0))
    costo_km = distancia_km * float(t.get('ZTA_MONTO_POR_KM', 0))
    costo_vol = 0
    if peso_vol > peso_kg:
        m3 = (largo_cm * ancho_cm * alto_cm) / 1000000.0
        costo_vol = m3 * float(t.get('ZTA_MONTO_POR_M3', 0))

    subtotal = monto_base + costo_kg + costo_km + costo_vol
    seguro = valor_declarado * float(t.get('ZTA_SEGURO_PCT', 0)) / 100.0 if valor_declarado > 0 else 0
    total = subtotal + seguro
    monto_min = float(t.get('ZTA_MONTO_MINIMO', 0))
    if total < monto_min:
        total = monto_min
    # Prioridad URGENTE: recargo fijo de la tarifa (Zonas y tarifas), encima
    # del minimo. Antes se guardaba la prioridad pero se cobraba como normal.
    recargo = recargo_urgente_de_tarifa(t) if urgente else 0.0
    total += recargo

    return jsonify({
        'success': True,
        'data': {
            'peso_real_kg': peso_kg,
            'peso_volumetrico_kg': round(peso_vol, 2),
            'peso_cobrar_kg': round(peso_cobrar, 2),
            'monto_base': monto_base,
            'costo_peso': round(costo_kg, 2),
            'costo_distancia': round(costo_km, 2),
            'costo_volumen': round(costo_vol, 2),
            'seguro': round(seguro, 2),
            'subtotal': round(subtotal, 2),
            'monto_minimo': monto_min,
            'urgente': urgente,
            'recargo_urgente': round(recargo, 2),
            'total': round(max(total, monto_min), 2)
        }
    })


# ========================================
# MODULO: EMPRESAS
# ========================================
# Columnas de EMPRESAS que nunca salen por la API: el token de verificacion es
# una credencial, no un dato de la empresa.
_EMPRESA_CAMPOS_PRIVADOS = ('EMP_VERIFICATION_TOKEN', 'EMP_VERIFICATION_EXPIRES')


def _empresa_publica(row):
    """Copia de la fila sin las columnas sensibles."""
    if not row:
        return row
    return {k: v for k, v in row.items() if k.upper() not in _EMPRESA_CAMPOS_PRIVADOS}


@app.route('/api/empresas', methods=['GET'])
def get_empresas():
    """Listado de empresas. Un tenant SOLO se ve a si mismo: el listado global
    de la plataforma es del superadmin (antes devolvia todos los tenants con su
    RFC, contacto y token de verificacion a cualquier usuario autenticado)."""
    if get_rol() == 'superadmin':
        rows = query('SELECT * FROM EMPRESAS ORDER BY EMP_ID')
    else:
        rows = query('SELECT * FROM EMPRESAS WHERE EMP_ID = ? ORDER BY EMP_ID', [get_emp_id()])
    return jsonify({'success': True, 'data': [_empresa_publica(r) for r in rows]})


@app.route('/api/empresas/<int:emp_id>', methods=['GET'])
def get_empresa(emp_id):
    # El middleware ya impide que un tenant pida el emp_id de otro.
    data = query('SELECT * FROM EMPRESAS WHERE EMP_ID = ?', [emp_id])
    return jsonify({'success': True, 'data': _empresa_publica(data[0]) if data else None})


# ========================================
# MODULO: DASHBOARD
# ========================================
@app.route('/api/dashboard/<int:emp_id>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_dashboard(emp_id):
    data = query('SELECT * FROM V_DASHBOARD_RESUMEN WHERE EMP_ID = ?', [emp_id])
    out = dict(data[0]) if data else {}
    # Metricas reales del periodo (hoy|semana|mes) que los paneles muestran como
    # "Pedidos hoy", "Entregas", "Fallidos", "Tiempo prom."; antes no existian
    # y los paneles pintaban 0 o un "28m" fijo.
    try:
        from paneles import dashboard_periodo
        out.update(dashboard_periodo(emp_id, request.args.get('periodo', 'hoy')))
    except Exception as e:
        app.logger.warning(f'dashboard_periodo error: {str(e)}')
    return jsonify({'success': True, 'data': out})


@app.route('/api/dashboard/<int:emp_id>/charts', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_dashboard_charts(emp_id):
    """Series reales del tenant para las graficas del dashboard.
    Antes usaba SQL solo-Postgres (::date, INTERVAL) que en SQLite fallaba en
    silencio, y el panel leia data.pedidos/data.revenue que no existian, asi
    que siempre pintaba numeros de demostracion. Ahora se calcula en Python
    (portable) y se devuelven ambas formas: arrays (labels/pedidos/revenue)
    y las listas historicas (pedidos_semana/ingresos_semana)."""
    from paneles import dashboard_charts
    result = dashboard_charts(emp_id)
    result['estados_pie'] = {}
    result['top_choferes'] = []
    try:
        rows = query("SELECT PED_ESTADO, COUNT(*) as TOTAL FROM PEDIDOS WHERE EMP_ID=? GROUP BY PED_ESTADO", [emp_id])
        result['estados_pie'] = {r.get('PED_ESTADO', ''): r.get('TOTAL', 0) for r in (rows or [])}
    except Exception:
        pass
    try:
        rows = query(
            "SELECT c.CHO_NOMBRE, c.CHO_APELLIDO, COUNT(p.PED_ID) as ENTREGAS "
            "FROM CHOFERES c LEFT JOIN PEDIDOS p ON c.CHO_ID = p.CHO_ID AND p.PED_ESTADO = 'ENTREGADO' "
            "WHERE c.EMP_ID=? GROUP BY c.CHO_ID, c.CHO_NOMBRE, c.CHO_APELLIDO "
            "ORDER BY ENTREGAS DESC LIMIT 5",
            [emp_id]
        )
        result['top_choferes'] = [
            {'nombre': f"{r.get('CHO_NOMBRE', '') or ''} {r.get('CHO_APELLIDO', '') or ''}".strip(), 'entregas': r.get('ENTREGAS', 0)}
            for r in (rows or [])
        ]
    except Exception:
        pass
    return jsonify({'success': True, 'data': result})


# ========================================
# MODULO: PEDIDOS
# ========================================
def _cliente_email_scope(emp_id):
    """Email del cliente autenticado, o None si no es rol cliente."""
    if getattr(g, 'rol', '') != 'cliente':
        return None
    rows = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?",
                 [getattr(g, 'usu_id', None), emp_id])
    return (rows[0].get('USU_EMAIL') or '').strip().lower() if rows else ''


_STAFF_ROLES = ('admin', 'operacion', 'superadmin')


def _own_cho_id(emp_id):
    """CHO_ID del chofer autenticado (perfil ligado por CHO_USU_ID) o None."""
    rows = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [getattr(g, 'usu_id', None), emp_id])
    return rows[0]['CHO_ID'] if rows else None


def _forbidden():
    return jsonify({'success': False, 'error': 'No autorizado'}), 403


@app.route('/api/pedidos', methods=['GET'])
def get_pedidos():
    emp_id = get_emp_id()
    estado = request.args.get('estado')
    limite = request.args.get('limite', '100')
    try:
        limite_int = min(int(limite), 500)
    except (ValueError, TypeError):
        limite_int = 100

    sql = 'SELECT * FROM V_PEDIDOS_COMPLETO WHERE EMP_ID = ?'
    params = [emp_id]
    cliente_email = _cliente_email_scope(emp_id)
    if cliente_email is not None:
        if not cliente_email:
            return jsonify({'success': True, 'data': [], 'total': 0})
        sql += " AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?"
        params.append(cliente_email)
    elif g.rol == 'chofer':
        # Un chofer solo ve los pedidos que tiene asignados.
        own = _own_cho_id(emp_id)
        if not own:
            return jsonify({'success': True, 'data': [], 'total': 0})
        sql += ' AND CHO_ID = ?'
        params.append(own)
    elif g.rol not in _STAFF_ROLES:
        return _forbidden()
    if estado:
        sql += ' AND PED_ESTADO = ?'
        params.append(estado)
    # Busqueda por numero de pedido (panel-cliente "Rastrear"); antes se
    # ignoraba y devolvia el pedido mas reciente en vez del buscado.
    numero = (request.args.get('numero') or '').strip()
    if numero:
        sql += ' AND UPPER(PED_NUMERO) = UPPER(?)'
        params.append(numero)
    # Multi-sucursal: la vista no trae la columna nueva, se filtra por PEDIDOS.
    suc = (request.args.get('sucursal') or '').strip()
    if suc.isdigit():
        sql += ' AND PED_ID IN (SELECT PED_ID FROM PEDIDOS WHERE EMP_ID = ? AND PED_SUC_ID = ?)'
        params += [emp_id, int(suc)]
    sql += f' ORDER BY PED_FECHA_PEDIDO DESC LIMIT {limite_int}'

    data = query(sql, params)
    if numero:
        from paneles import enrich_fechas
        enrich_fechas(data)
    return jsonify({'success': True, 'data': data, 'total': len(data)})


@app.route('/api/pedidos/<int:ped_id>', methods=['GET'])
def get_pedido(ped_id):
    emp_id = get_emp_id()
    cliente_email = _cliente_email_scope(emp_id)
    sql = 'SELECT * FROM V_PEDIDOS_COMPLETO WHERE PED_ID = ? AND EMP_ID = ?'
    params = [ped_id, emp_id]
    if cliente_email is not None:
        if not cliente_email:
            return jsonify({'success': True, 'data': None})
        sql += " AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?"
        params.append(cliente_email)
    elif g.rol == 'chofer':
        own = _own_cho_id(emp_id)
        if not own:
            return jsonify({'success': True, 'data': None})
        sql += ' AND CHO_ID = ?'
        params.append(own)
    elif g.rol not in _STAFF_ROLES:
        return _forbidden()
    data = query(sql, params)
    if data:
        from paneles import enrich_fechas
        enrich_fechas(data)
    return jsonify({'success': True, 'data': data[0] if data else None})


def _geocode_address(direccion, colonia=None, ciudad=None, pais=None):
    """Geocodifica una direccion a lat/lng via Nominatim (OpenStreetMap,
    gratis, sin API key). Best-effort: si falla o tarda, se sigue sin
    coordenadas en vez de bloquear la creacion del pedido -- sin esto, los
    pedidos nuevos nunca tenian coordenadas y el optimizador de rutas
    (POST /api/ai/route) no tenia nada que optimizar."""
    if not direccion:
        return None, None
    # Mexico: la misma consulta de siempre. Otro pais: sin ", Mexico" y
    # acotada al pais de la empresa (countrycodes de Nominatim).
    pais = (pais or 'MX').upper()
    params = {'format': 'json', 'limit': 1}
    if pais == 'MX':
        params['q'] = ', '.join(filter(None, [direccion, colonia, ciudad, 'Mexico']))
    else:
        params['q'] = ', '.join(filter(None, [direccion, colonia, ciudad]))
        params['countrycodes'] = pais.lower()
    try:
        import requests
        resp = requests.get(
            'https://nominatim.openstreetmap.org/search',
            params=params,
            headers={'User-Agent': 'LastMileDelivery/1.0'},
            timeout=5
        )
        results = resp.json()
        if results:
            return float(results[0]['lat']), float(results[0]['lon'])
    except Exception as e:
        app.logger.warning(f'Geocoding error: {str(e)}')
    return None, None


@app.route('/api/pedidos', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def create_pedido():
    emp_id = get_emp_id()
    p = request.json
    if not p:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    limite = _limite_plan('pedidos_mes')
    if limite:
        return limite
    if p.get('cliId') and not query("SELECT CLI_ID FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [p.get('cliId'), emp_id]):
        return jsonify({'success': False, 'error': 'Cliente no encontrado en este tenant'}), 400
    destino_lat, destino_lon = p.get('destinoLat'), p.get('destinoLon')
    if destino_lat is None and destino_lon is None:
        from paises import pais_empresa
        destino_lat, destino_lon = _geocode_address(p.get('destinoDir'), p.get('destinoCol'), p.get('destinoCiudad'),
                                                    pais_empresa(emp_id))
    from db import execute_returning
    nuevo_id = execute_returning(
        '''INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, CLI_ID, PED_CLIENTE_NOMBRE,
           PED_CLIENTE_TELEFONO, PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD,
           PED_PESO_KG, PED_BULTOS, PED_COSTO_TOTAL, PED_FORMA_PAGO, PED_MONEDA,
           PED_TIPO_ENVIO, PED_PAGO_ESTATUS, PED_ESTADO, PED_PRIORIDAD,
           PED_DESTINO_LAT, PED_DESTINO_LON, PED_LATITUD, PED_LONGITUD)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDIENTE', ?, ?, ?, ?, ?) RETURNING PED_ID''',
        [emp_id, p.get('pedNumero'), p.get('cliId'), p.get('clienteNombre'),
         _paises_mod.tel_empresa(emp_id, p.get('clienteTelefono')), p.get('destinoDir'), p.get('destinoCol'),
         p.get('destinoCiudad'), p.get('pesoKg', 0), p.get('bultos', 1),
         p.get('costoTotal', 0), p.get('formaPago', 'EFECTIVO'),
         (p.get('moneda') or _moneda_emp(emp_id)), p.get('tipoEnvio', 'ESTANDAR'),
         # El pago queda PENDIENTE hasta que lo confirme un webhook del
         # procesador, el cobro contra entrega del chofer o el registro manual
         # del admin (POST /api/pedidos/<id>/pago-manual, con auditoria).
         'PENDIENTE',
         p.get('prioridad', 'NORMAL'),
         # Coordenadas del destino: si el creador ya las mando (p.ej. un mapa
         # en el panel web) se usan tal cual; si no, se geocodificaron arriba
         # a partir de la direccion. Se guardan duplicadas en
         # PED_LATITUD/PED_LONGITUD porque el optimizador de rutas (RouteOptimizer,
         # /api/ai/route) y las columnas historicas del schema usan nombres distintos.
         destino_lat, destino_lon, destino_lat, destino_lon]
    )
    try:
        new_id = nuevo_id
        if not new_id:
            last = query("SELECT MAX(PED_ID) as id FROM PEDIDOS WHERE EMP_ID=?", [emp_id])
            new_id = (last[0].get('id') or last[0].get('ID')) if last else None
        if new_id and not (p.get('pedNumero') or '').strip():
            # Sin folio capturado: PED-<id> (el mismo que ya mostraba el panel). Sin
            # folio el chofer, el seguimiento publico y los avisos no tenian numero.
            execute("UPDATE PEDIDOS SET PED_NUMERO=? WHERE PED_ID=? AND EMP_ID=? AND (PED_NUMERO IS NULL OR PED_NUMERO='')",
                    [f'PED-{new_id}', new_id, emp_id])
        # Fecha compromiso, instrucciones, origen y email del destinatario que
        # captura el modal "Nuevo pedido" del panel admin.
        extras = {'PED_FECHA_ENTREGA_EST': p.get('fechaEntregaEst'), 'PED_INSTRUCCIONES': p.get('instrucciones'),
                  'PED_ORIGEN_DIR': p.get('origenDir'), 'PED_CLIENTE_EMAIL': p.get('clienteEmail'),
                  'PED_DESTINO_CP': p.get('destinoCp'), 'PED_REFERENCIA': p.get('referencia'),
                  # Carta Porte: el estado va con la clave del SAT (JAL, CMX...).
                  'PED_DESTINO_ESTADO': p.get('destinoEstado'), 'PED_CP_ORIGEN': p.get('origenCp'),
                  'PED_DISTANCIA_KM': p.get('distanciaKm'),
                  # Lo que captura "Nuevo envio" con cotizacion por zona.
                  'PED_DESCRIPCION': p.get('descripcion'), 'PED_VALOR_DECLARADO': p.get('valorDeclarado')}
        from sucursales import sucursal_valida
        suc = sucursal_valida(emp_id, p.get('sucId'))
        if suc:
            extras['PED_SUC_ID'] = suc
        extras = {k: str(v)[:500] for k, v in extras.items() if v not in (None, '')}
        if new_id and extras:
            execute("UPDATE PEDIDOS SET " + ', '.join(f'{k}=?' for k in extras) + " WHERE PED_ID=? AND EMP_ID=?",
                    list(extras.values()) + [new_id, emp_id])
        # Send notification
        try:
            if notification_service:
                notification_service.send('pedido_creado', new_id, emp_id,
                                          cli_id=p.get('cliId'),
                                          extra={'destino': p.get('destinoDir', '')})
        except Exception:
            pass
    except Exception:
        new_id = None
    return jsonify({'success': True, 'message': 'Pedido creado', 'ped_id': new_id})


@app.route('/api/pedidos/<int:ped_id>/asignar', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def asignar_pedido(ped_id):
    """Asigna chofer (y vehiculo) a un pedido. 404 si el pedido, el chofer o el
    vehiculo no son del tenant, ANTES de cualquier efecto (antes respondia 200 e
    insertaba historial sobre pedidos ajenos)."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    cho_id = data.get('cho_id')
    veh_id = data.get('veh_id')
    notas = data.get('notas', '')
    ped = query("SELECT PED_ID, PED_ESTADO FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not ped:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    ch = []
    try:
        if cho_id:
            ch = query("SELECT CHO_NOMBRE, CHO_APELLIDO, CHO_VEH_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [int(cho_id), emp_id])
            if not ch:
                return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404
        if veh_id and not query("SELECT 1 AS X FROM VEHICULOS WHERE VEH_ID=? AND EMP_ID=?", [int(veh_id), emp_id]):
            return jsonify({'success': False, 'error': 'Vehiculo no encontrado'}), 404
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'IDs invalidos'}), 400
    if ch and not veh_id:
        # Sin vehiculo explicito se usa el que tiene asignado el chofer (del mismo tenant).
        veh_id = ch[0].get('CHO_VEH_ID') or None
    try:
        updates = ["CHO_ID=?"]
        params = [cho_id]
        if veh_id:
            updates.append("VEH_ID=?")
            params.append(veh_id)
        if ch:
            nombre = (ch[0].get('CHO_NOMBRE', '') or '') + ' ' + (ch[0].get('CHO_APELLIDO', '') or '')
            updates.append("CHOFER_ASIGNADO=?")
            params.append(nombre.strip())
        if cho_id and ped[0].get('PED_ESTADO') == 'PENDIENTE':
            updates.append("PED_ESTADO='ASIGNADO'")
        params.extend([ped_id, emp_id])
        execute(f"UPDATE PEDIDOS SET {', '.join(updates)} WHERE PED_ID=? AND EMP_ID=?", params)
        execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, 'ASIGNADO', ?, ?)",
                [ped_id, getattr(g, 'usuario', None) or 'SYSTEM', notas])
        if cho_id:
            _ensure_entrega_row(ped_id, emp_id, cho_id, veh_id)
        return jsonify({'success': True, 'message': 'Chofer asignado al pedido'})
    except Exception as e:
        return safe_error(e, 'asignar_pedido')


def _ensure_entrega_row(ped_id, emp_id, cho_id, veh_id=None):
    """Crea (o actualiza el chofer/vehiculo de) la fila ENTREGAS ligada a un pedido.
    Se llama siempre que un pedido se asigna a un chofer, para que el panel/app del
    chofer tenga un registro real de la entrega que debe ejecutar. Tambien avisa
    por push (app nativa) al chofer asignado, si tiene un dispositivo registrado."""
    try:
        existing = query("SELECT ENT_ID FROM ENTREGAS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        if existing:
            execute("UPDATE ENTREGAS SET CHO_ID=?, VEH_ID=?, ENT_ESTADO='PENDIENTE' WHERE ENT_ID=?",
                    [cho_id, veh_id, existing[0]['ENT_ID']])
        else:
            execute("INSERT INTO ENTREGAS (EMP_ID, PED_ID, CHO_ID, VEH_ID, ENT_ESTADO) VALUES (?, ?, ?, ?, 'PENDIENTE')",
                    [emp_id, ped_id, cho_id, veh_id])
    except Exception as e:
        app.logger.warning(f'_ensure_entrega_row error: {str(e)}')

    try:
        from paneles import canal_activo, evento_activo
        if not (canal_activo(emp_id, 'push') and evento_activo(emp_id, 'pedido_asignado')):
            return
    except Exception:
        pass
    try:
        from notification_service import send_push_to_chofer
        ped = query("SELECT PED_NUMERO, PED_DESTINO_DIR FROM PEDIDOS WHERE PED_ID=?", [ped_id])
        numero = ped[0].get('PED_NUMERO', f'#{ped_id}') if ped else f'#{ped_id}'
        destino = ped[0].get('PED_DESTINO_DIR', '') if ped else ''
        send_push_to_chofer(cho_id, emp_id, 'Nuevo pedido asignado',
                            f'{numero} - {destino}', {'ped_id': ped_id},
                            clave='asignado', vars={'numero': numero, 'destino': destino})
    except Exception as e:
        app.logger.warning(f'send_push_to_chofer error: {str(e)}')


def _notify_clientes_push(emp_id, ped_id, title, body):
    """Push best-effort SOLO al cliente dueno del pedido (ver send_push_to_clientes)."""
    try:
        from paneles import canal_activo
        if not canal_activo(emp_id, 'push'):
            return
    except Exception:
        pass
    try:
        from notification_service import send_push_to_clientes
        send_push_to_clientes(emp_id, title, body, ped_id)
    except Exception as e:
        app.logger.warning(f'send_push_to_clientes error: {str(e)}')


# Estados validos de un pedido y transiciones permitidas.
PEDIDO_TRANSICIONES = {
    'PENDIENTE': {'ASIGNADO', 'RECOLECTADO', 'EN_RUTA', 'CANCELADO'},
    'ASIGNADO': {'PENDIENTE', 'RECOLECTADO', 'EN_RUTA', 'NO_ENTREGADO', 'CANCELADO'},
    'RECOLECTADO': {'EN_RUTA', 'ENTREGADO', 'NO_ENTREGADO', 'FALLIDO', 'CANCELADO'},
    'EN_RUTA': {'ENTREGADO', 'NO_ENTREGADO', 'FALLIDO', 'DEVUELTO', 'ASIGNADO', 'CANCELADO'},
    'NO_ENTREGADO': {'PENDIENTE', 'ASIGNADO', 'EN_RUTA', 'DEVUELTO', 'CANCELADO'},
    'FALLIDO': {'PENDIENTE', 'ASIGNADO', 'EN_RUTA', 'DEVUELTO', 'CANCELADO'},
    'DEVUELTO': {'PENDIENTE'},
    'ENTREGADO': set(),
    'CANCELADO': {'PENDIENTE'},
}
# Lo que un chofer puede marcar desde su app sobre SUS pedidos.
PEDIDO_TRANSICIONES_CHOFER = {'RECOLECTADO', 'EN_RUTA', 'ENTREGADO', 'NO_ENTREGADO', 'FALLIDO'}


@app.route('/api/pedidos/<int:ped_id>/estado', methods=['PUT', 'POST'])
@requiere_rol('admin', 'operacion', 'chofer', 'superadmin')
def update_estado_pedido(ped_id):
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    estado = str(data.get('estado') or '').strip().upper()
    usuario = getattr(g, 'usuario', None) or 'SYSTEM'  # del token, nunca del body

    # 404 si el pedido no es del tenant, ANTES de cualquier efecto (antes
    # respondia 200, insertaba historial y mandaba correo con datos ajenos).
    actual = query("SELECT PED_ESTADO, CHO_ID FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not actual:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    if estado not in PEDIDO_TRANSICIONES:
        return jsonify({'success': False, 'error': f'Estado invalido: {estado or "(vacio)"}',
                        'estados_validos': sorted(PEDIDO_TRANSICIONES)}), 400
    estado_actual = (actual[0].get('PED_ESTADO') or 'PENDIENTE').upper()

    if g.rol == 'chofer':
        # Un chofer solo puede cambiar el estado de pedidos que tiene asignados.
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        own_cho_id = own[0]['CHO_ID'] if own else None
        if not own_cho_id or actual[0].get('CHO_ID') != own_cho_id:
            return jsonify({'success': False, 'error': 'No autorizado: este pedido no esta asignado a tu perfil de chofer'}), 403
        if estado not in PEDIDO_TRANSICIONES_CHOFER:
            return jsonify({'success': False, 'error': f'Un chofer no puede marcar un pedido como {estado}'}), 403
        # Mismas transiciones del chofer que la app nativa y la PWA (pedido_eventos).
        err_trans = pedido_eventos.validar_transicion_chofer(estado_actual, estado) if estado != estado_actual else None
        if err_trans:
            return jsonify({'success': False, 'error': err_trans}), 409

    if estado == estado_actual:
        return jsonify({'success': True, 'message': f'El pedido ya estaba en {estado}'})
    if estado not in PEDIDO_TRANSICIONES.get(estado_actual, set()):
        return jsonify({'success': False, 'error': f'Transicion no permitida: {estado_actual} -> {estado}',
                        'permitidas': sorted(PEDIDO_TRANSICIONES.get(estado_actual, set()))}), 409

    from paneles import estado_valido, marcar_fechas_estado
    if not estado_valido(estado):
        return jsonify({'success': False, 'error': 'estado invalido (usa MAYUSCULAS, p.ej. EN_RUTA)'}), 400
    if not query('SELECT PED_ID FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [ped_id, emp_id]):
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    execute('UPDATE PEDIDOS SET PED_ESTADO = ? WHERE PED_ID = ? AND EMP_ID = ?', [estado, ped_id, emp_id])
    execute('INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, ?, ?, ?)',
            [ped_id, estado, usuario, str(data.get('razon') or data.get('notas') or '')[:500] or None])
    marcar_fechas_estado(ped_id, emp_id, estado)

    # Flujo comun (el mismo que usa la app nativa): ENTREGAS + correo/SMS/
    # WhatsApp + push solo al cliente del pedido.
    pedido_eventos.sincronizar_entrega(emp_id, ped_id, estado)
    pedido_eventos.notificar_cambio_estado(emp_id, ped_id, estado, razon=data.get('razon'))

    return jsonify({'success': True, 'message': f'Estado actualizado a {estado}'})


@app.route('/api/pedidos/<int:ped_id>', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'superadmin')
def update_pedido(ped_id):
    emp_id = get_emp_id()
    p = request.json
    if not p:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    try:
        execute(
            # COALESCE en las coordenadas: si el caller no manda destinoLat/destinoLon
            # (la mayoria de los editores no geocodifican), se conserva lo que ya
            # habia en vez de borrarlo con NULL en cada edicion del pedido.
            "UPDATE PEDIDOS SET PED_CLIENTE_NOMBRE=?, PED_CLIENTE_TELEFONO=?, PED_DESTINO_DIR=?, PED_DESTINO_COL=?, PED_DESTINO_CIUDAD=?, PED_PESO_KG=?, PED_BULTOS=?, PED_COSTO_TOTAL=?, PED_FORMA_PAGO=?, PED_ESTADO=?, PED_PRIORIDAD=?, PED_DESTINO_LAT=COALESCE(?, PED_DESTINO_LAT), PED_DESTINO_LON=COALESCE(?, PED_DESTINO_LON), PED_LATITUD=COALESCE(?, PED_LATITUD), PED_LONGITUD=COALESCE(?, PED_LONGITUD) WHERE PED_ID=? AND EMP_ID=?",
            [p.get('clienteNombre', p.get('PED_CLIENTE_NOMBRE', '')),
             _paises_mod.tel_empresa(emp_id, p.get('clienteTelefono', p.get('PED_CLIENTE_TELEFONO', ''))),
             p.get('destinoDir', p.get('PED_DESTINO_DIR', '')),
             p.get('destinoCol', p.get('PED_DESTINO_COL', '')),
             p.get('destinoCiudad', p.get('PED_DESTINO_CIUDAD', '')),
             p.get('pesoKg', p.get('PED_PESO_KG', 0)),
             p.get('bultos', p.get('PED_BULTOS', 1)),
             p.get('costoTotal', p.get('PED_COSTO_TOTAL', 0)),
             p.get('formaPago', p.get('PED_FORMA_PAGO', 'EFECTIVO')),
             p.get('estado', p.get('PED_ESTADO', 'PENDIENTE')),
             p.get('prioridad', p.get('PED_PRIORIDAD', 'NORMAL')),
             p.get('destinoLat'), p.get('destinoLon'), p.get('destinoLat'), p.get('destinoLon'),
             ped_id, emp_id]
        )
        return jsonify({'success': True, 'message': 'Pedido actualizado'})
    except Exception as e:
        return safe_error(e, 'update_pedido')


@app.route('/api/pedidos/estadisticas', methods=['GET'])
def get_pedidos_estadisticas():
    emp_id = get_emp_id()
    where, params = 'EMP_ID = ?', [emp_id]
    cliente_email = _cliente_email_scope(emp_id)
    if cliente_email is not None:
        where += " AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?"
        params.append(cliente_email or '__sin_email__')
    elif g.rol == 'chofer':
        where += ' AND CHO_ID = ?'
        params.append(_own_cho_id(emp_id) or -1)
    elif g.rol not in _STAFF_ROLES:
        return _forbidden()
    data = query(
        "SELECT COUNT(*) as total, SUM(CASE WHEN PED_ESTADO = 'PENDIENTE' THEN 1 ELSE 0 END) as pendientes, "
        "SUM(CASE WHEN PED_ESTADO = 'EN_RUTA' THEN 1 ELSE 0 END) as en_ruta, "
        "SUM(CASE WHEN PED_ESTADO = 'ENTREGADO' THEN 1 ELSE 0 END) as entregados, "
        "SUM(CASE WHEN PED_ESTADO = 'CANCELADO' THEN 1 ELSE 0 END) as cancelados, "
        "COALESCE(SUM(PED_COSTO_TOTAL), 0) as ingresos_totales "
        "FROM PEDIDOS WHERE " + where, params)
    row = data[0] if data else {}
    stats = {str(k).lower(): v for k, v in row.items()}
    return jsonify({'success': True, 'data': stats})


# ========================================
# MODULO: COD (CONTRA ENTREGA) + CONCILIACION
# ========================================

@app.route('/api/pedidos/<int:ped_id>/collect-cash', methods=['POST'])
@requiere_rol('admin', 'operacion', 'chofer', 'superadmin')
def collect_cash(ped_id):
    """Registra el efectivo cobrado de un pedido contra entrega.

    Chofer: solo pedidos asignados a su perfil. Admin/operacion: registro
    manual (queda en auditoria). Un solo cobro por pedido; el monto esperado
    lo pone el servidor (PED_COSTO_TOTAL) y si no cuadra se abre una
    incidencia DIFERENCIA_COBRO."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    cho_actor = None
    if g.rol == 'chofer':
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        cho_actor = own[0]['CHO_ID'] if own else None
        if not cho_actor:
            return jsonify({'success': False, 'error': 'Tu usuario no esta ligado a un perfil de chofer'}), 409
    try:
        res = pedido_eventos.registrar_cobro_contraentrega(
            emp_id, ped_id, data.get('monto'), g.usuario or g.rol, g.rol,
            cho_id_actor=cho_actor, notas=str(data.get('notas') or ''))
    except pedido_eventos.CobroError as e:
        return jsonify({'success': False, 'error': e.mensaje, 'code': e.codigo}), e.status
    if g.rol != 'chofer':
        log_audit('cobro_cod_manual', f"ped_id={ped_id} monto={res['monto']} esperado={res['esperado']}",
                  tabla='DRIVER_CASH_HOLDINGS', registro_id=ped_id)
    msg = f"Cobro de ${res['monto']:,.2f} registrado"
    if res['incidencia']:
        msg += f" (diferencia de ${res['diferencia']:,.2f} contra lo esperado; se abrio una incidencia)"
    return jsonify({'success': True, 'message': msg, 'data': res})


@app.route('/api/pedidos/<int:ped_id>/pago-manual', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def registrar_pago_manual(ped_id):
    """Confirma a mano el pago de un pedido que no se cobra en efectivo
    (transferencia, OXXO o terminal fuera de linea). Queda en AUDIT_LOG.
    Los pagos en linea los confirma el webhook del procesador."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    referencia = str(data.get('referencia') or '').strip()
    if not referencia:
        return jsonify({'success': False, 'error': 'referencia requerida (folio, autorizacion o comprobante)'}), 400
    rows = query("SELECT PED_ID, PED_FORMA_PAGO, PED_PAGO_ESTATUS, PED_COSTO_TOTAL FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?",
                 [ped_id, emp_id])
    if not rows:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    ped = rows[0]
    if str(ped.get('PED_PAGO_ESTATUS') or '').upper() in pedido_eventos.ESTATUS_PAGO_LIQUIDADO:
        return jsonify({'success': False, 'error': 'El pedido ya esta pagado'}), 409
    if pedido_eventos.es_forma_pago_efectivo(ped.get('PED_FORMA_PAGO') or 'EFECTIVO'):
        return jsonify({'success': False, 'error': 'Pedido contra entrega: registra el cobro con /collect-cash'}), 400
    try:
        monto = round(float(data.get('monto', ped.get('PED_COSTO_TOTAL') or 0)), 2)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Monto invalido'}), 400
    execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='PAGADO', PED_PAGO_FECHA=NOW(), PED_CANTIDAD_COBRADA=? "
            "WHERE PED_ID=? AND EMP_ID=?", [monto, ped_id, emp_id])
    execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, 'PAGO_MANUAL', ?, ?)",
            [ped_id, g.usuario or 'ADMIN', f'Pago {ped.get("PED_FORMA_PAGO")} confirmado a mano: {monto:.2f} ref {referencia[:80]}'])
    log_audit('pago_manual', f'ped_id={ped_id} monto={monto} ref={referencia[:80]}', tabla='PEDIDOS', registro_id=ped_id)
    return jsonify({'success': True, 'message': 'Pago registrado', 'monto': monto})


@app.route('/api/choferes/<int:cho_id>/cash-summary', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_cash_summary(cho_id):
    """Get cash holdings summary for a driver."""
    emp_id = get_emp_id()

    holdings = query(
        "SELECT h.*, p.PED_NUMERO, p.PED_CLIENTE_NOMBRE, p.PED_DESTINO_DIR "
        "FROM DRIVER_CASH_HOLDINGS h "
        "LEFT JOIN PEDIDOS p ON h.PED_ID = p.PED_ID "
        "WHERE h.EMP_ID=? AND h.CHO_ID=? AND h.CASH_ESTADO='HOLDING' "
        "ORDER BY h.CASH_FECHA_COBRO DESC",
        [emp_id, cho_id]
    )

    total_holding = query(
        "SELECT COALESCE(SUM(CASH_MONTO), 0) as total "
        "FROM DRIVER_CASH_HOLDINGS "
        "WHERE EMP_ID=? AND CHO_ID=? AND CASH_ESTADO='HOLDING'",
        [emp_id, cho_id]
    )

    total_delivered_cod = query(
        "SELECT COUNT(*) as count, COALESCE(SUM(PED_CANTIDAD_COBRADA), 0) as total "
        "FROM PEDIDOS "
        "WHERE EMP_ID=? AND CHO_ID=? AND PED_PAGO_ESTATUS='COBRADO'",
        [emp_id, cho_id]
    )

    return jsonify({
        'success': True,
        'data': {
            'holdings': holdings,
            'total_holding': total_holding[0]['total'] if total_holding else 0,
            'total_delivered_cod': total_delivered_cod[0]['total'] if total_delivered_cod else 0,
            'count_delivered_cod': total_delivered_cod[0]['count'] if total_delivered_cod else 0,
        }
    })


@app.route('/api/settlements/generate', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def generate_settlement():
    """Genera la liquidacion de los cobros contra entrega de un chofer.

    Cada cobro queda amarrado a UNA liquidacion (CASH_SETTLE_ID): generar
    otra vez ya no vuelve a contar los mismos cobros."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    cho_id = data.get('cho_id')
    fecha_inicio = data.get('fecha_inicio') or '2000-01-01'
    fecha_fin = data.get('fecha_fin') or '2099-12-31'

    if not cho_id:
        return jsonify({'success': False, 'error': 'cho_id required'}), 400
    if not query("SELECT CHO_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id]):
        return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404

    # Cobros sin depositar y sin liquidacion asignada
    holdings = query(
        "SELECT * FROM DRIVER_CASH_HOLDINGS "
        "WHERE EMP_ID=? AND CHO_ID=? AND CASH_ESTADO='HOLDING' AND CASH_SETTLE_ID IS NULL "
        "AND CASH_FECHA_COBRO BETWEEN ? AND ?",
        [emp_id, cho_id, fecha_inicio, fecha_fin]
    )

    if not holdings:
        return jsonify({'success': False, 'error': 'No hay cobros pendientes para este chofer'}), 400

    total_cod = round(sum(float(h.get('CASH_MONTO') or 0) for h in holdings), 2)
    # Get driver commission percentage (safe if column doesn't exist)
    try:
        cho_data = query("SELECT CHO_COMISION_PCT FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id])
        comision_pct = float(cho_data[0].get('CHO_COMISION_PCT', 0) or 0) if cho_data else 0
    except Exception:
        comision_pct = 0
    comision = round(total_cod * (comision_pct / 100), 2)
    a_depositar = round(total_cod - comision, 2)

    insert_sql = (
        "INSERT INTO DRIVER_SETTLEMENTS "
        "(EMP_ID, CHO_ID, SETTLE_FECHA_INICIO, SETTLE_FECHA_FIN, SETTLE_TOTAL_PEDIDOS, "
        "SETTLE_TOTAL_COD, SETTLE_TOTAL_COMISION, SETTLE_TOTAL_A_DEPOSITAR, SETTLE_ESTATUS, SETTLE_DIFERENCIA, "
        "SETTLE_MONEDA) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDIENTE', ?, ?)"
    )
    from paises import moneda_empresa
    insert_params = [emp_id, cho_id, fecha_inicio, fecha_fin, len(holdings), total_cod, comision, a_depositar,
                     a_depositar, moneda_empresa(emp_id)]
    if USE_POSTGRES:
        settle_id = execute_returning(insert_sql + ' RETURNING SETTLE_ID', insert_params)
    else:
        execute(insert_sql, insert_params)
        settle_row = query("SELECT MAX(SETTLE_ID) as id FROM DRIVER_SETTLEMENTS WHERE EMP_ID=? AND CHO_ID=?", [emp_id, cho_id])
        settle_id = (settle_row[0].get('id') or settle_row[0].get('ID')) if settle_row else None

    incluidos = []
    for h in holdings:
        # Amarre atomico: si otra peticion ya lo tomo, no se cuenta aqui.
        n = execute("UPDATE DRIVER_CASH_HOLDINGS SET CASH_SETTLE_ID=? WHERE HOLDING_ID=? AND CASH_SETTLE_ID IS NULL",
                    [settle_id, h['HOLDING_ID']])
        if not n:
            continue
        incluidos.append(h)
        esperado = h.get('CASH_MONTO_ESPERADO')
        esperado = float(esperado) if esperado is not None else float(h['CASH_MONTO'])
        execute(
            "INSERT INTO SETTLEMENT_LINE_ITEMS (SETTLE_ID, PED_ID, SLI_MONTO_ESPERADO, SLI_MONTO_COBRADO, SLI_DIFERENCIA) "
            "VALUES (?, ?, ?, ?, ?)",
            [settle_id, h['PED_ID'], esperado, float(h['CASH_MONTO']), round(float(h['CASH_MONTO']) - esperado, 2)]
        )
    if len(incluidos) != len(holdings):
        total_cod = round(sum(float(h.get('CASH_MONTO') or 0) for h in incluidos), 2)
        comision = round(total_cod * (comision_pct / 100), 2)
        a_depositar = round(total_cod - comision, 2)
        execute("UPDATE DRIVER_SETTLEMENTS SET SETTLE_TOTAL_PEDIDOS=?, SETTLE_TOTAL_COD=?, SETTLE_TOTAL_COMISION=?, "
                "SETTLE_TOTAL_A_DEPOSITAR=?, SETTLE_DIFERENCIA=? WHERE SETTLE_ID=?",
                [len(incluidos), total_cod, comision, a_depositar, a_depositar, settle_id])

    return jsonify({
        'success': True,
        'settlement_id': settle_id,
        'total_cod': total_cod,
        'comision': comision,
        'a_depositar': a_depositar,
        'pedidos': len(incluidos)
    })


@app.route('/api/settlements/<int:settle_id>/deposit', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def record_deposit(settle_id):
    """Registra un deposito del chofer contra UNA liquidacion.

    Los depositos se acumulan. Solo queda COMPLETADO cuando lo depositado
    cubre lo esperado; si no, PARCIAL con la diferencia. Solo se marcan
    DEPOSITED los cobros de esta liquidacion (antes un deposito de $0.01
    cerraba todo y marcaba tambien cobros posteriores)."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    referencia = str(data.get('referencia') or '')[:200]
    try:
        monto = round(float(data.get('monto', 0)), 2)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Monto invalido'}), 400
    if monto <= 0:
        return jsonify({'success': False, 'error': 'Monto invalido'}), 400

    rows = query("SELECT * FROM DRIVER_SETTLEMENTS WHERE SETTLE_ID=? AND EMP_ID=?", [settle_id, emp_id])
    if not rows:
        return jsonify({'success': False, 'error': 'Settlement no encontrado'}), 404
    settlement = rows[0]
    if str(settlement.get('SETTLE_ESTATUS') or '').upper() == 'COMPLETADO':
        return jsonify({'success': False, 'error': 'La liquidacion ya esta completada'}), 409

    esperado = round(float(settlement.get('SETTLE_TOTAL_A_DEPOSITAR') or 0), 2)
    depositado = round(float(settlement.get('SETTLE_DEPOSITADO') or 0) + monto, 2)
    diferencia = round(esperado - depositado, 2)
    completo = depositado + 0.005 >= esperado
    estatus = 'COMPLETADO' if completo else 'PARCIAL'
    notas_prev = settlement.get('SETTLE_NOTAS') or ''
    notas = (notas_prev + ' | ' if notas_prev else '') + f'Deposito {monto:.2f} ref {referencia}'
    execute(
        "UPDATE DRIVER_SETTLEMENTS SET SETTLE_DEPOSITADO=?, SETTLE_FECHA_DEPOSITO=NOW(), "
        "SETTLE_ESTATUS=?, SETTLE_DIFERENCIA=?, SETTLE_NOTAS=? WHERE SETTLE_ID=? AND EMP_ID=?",
        [depositado, estatus, diferencia, notas[:2000], settle_id, emp_id]
    )
    if completo:
        execute(
            "UPDATE DRIVER_CASH_HOLDINGS SET CASH_ESTADO='DEPOSITED', CASH_FECHA_DEPOSITO=NOW(), "
            "CASH_DEPOSITO_REF=? WHERE CASH_SETTLE_ID=? AND EMP_ID=? AND CASH_ESTADO='HOLDING'",
            [referencia, settle_id, emp_id]
        )
        execute("UPDATE SETTLEMENT_LINE_ITEMS SET SLI_ESTADO='DEPOSITADO' WHERE SETTLE_ID=?", [settle_id])
    log_audit('deposito_liquidacion', f'settle_id={settle_id} monto={monto} total={depositado} esperado={esperado}',
              tabla='DRIVER_SETTLEMENTS', registro_id=settle_id)

    # Mexico como siempre ($); fuera, con el codigo de la moneda de la liquidacion.
    moneda_liq = str(settlement.get('SETTLE_MONEDA') or '').upper() or _paises_mod.moneda_empresa(emp_id)
    return jsonify({'success': True,
                    'message': ('Deposito registrado' if completo else
                                f'Deposito registrado; faltan ${diferencia:,.2f}' if moneda_liq == 'MXN' else
                                f'Deposito registrado; faltan {diferencia:,.2f} {moneda_liq}'),
                    'moneda': moneda_liq,
                    'estatus': estatus, 'depositado': depositado, 'esperado': esperado,
                    'diferencia': diferencia})


@app.route('/api/settlements', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_settlements():
    """List settlements for the tenant."""
    emp_id = get_emp_id()
    cho_id = request.args.get('cho_id')

    sql = "SELECT s.*, c.CHO_NOMBRE, c.CHO_APELLIDO FROM DRIVER_SETTLEMENTS s " \
          "LEFT JOIN CHOFERES c ON s.CHO_ID = c.CHO_ID WHERE s.EMP_ID=?"
    params = [emp_id]
    if cho_id:
        sql += " AND s.CHO_ID=?"
        params.append(cho_id)
    sql += " ORDER BY s.SETTLE_CREATED DESC"

    settlements = query(sql, params)
    return jsonify({'success': True, 'data': settlements})


@app.route('/api/cod/dashboard', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def cod_dashboard():
    """COD overview dashboard for admin."""
    emp_id = get_emp_id()

    # "Hoy" es el dia de la empresa (su zona horaria), no el del servidor.
    from paneles import _local_midnight_utc, DB_FMT as _DB_FMT
    inicio_hoy = _local_midnight_utc(0, emp_id)
    total_cod_hoy = query(
        "SELECT COUNT(*) as count, COALESCE(SUM(PED_CANTIDAD_COBRADA), 0) as total "
        "FROM PEDIDOS WHERE EMP_ID=? AND PED_PAGO_ESTATUS='COBRADO' "
        "AND PED_PAGO_FECHA >= ? AND PED_PAGO_FECHA < ?",
        [emp_id, inicio_hoy.strftime(_DB_FMT), (inicio_hoy + timedelta(days=1)).strftime(_DB_FMT)]
    )

    total_holdings = query(
        "SELECT COALESCE(SUM(CASH_MONTO), 0) as total, COUNT(*) as count "
        "FROM DRIVER_CASH_HOLDINGS WHERE EMP_ID=? AND CASH_ESTADO='HOLDING'",
        [emp_id]
    )

    choferes_con_cobros = query(
        "SELECT h.CHO_ID, c.CHO_NOMBRE, c.CHO_APELLIDO, "
        "COUNT(*) as pedidos, SUM(h.CASH_MONTO) as total "
        "FROM DRIVER_CASH_HOLDINGS h "
        "LEFT JOIN CHOFERES c ON h.CHO_ID = c.CHO_ID "
        "WHERE h.EMP_ID=? AND h.CASH_ESTADO='HOLDING' "
        "GROUP BY h.CHO_ID, c.CHO_NOMBRE, c.CHO_APELLIDO",
        [emp_id]
    )

    settlements_pendientes = query(
        "SELECT COUNT(*) as count, COALESCE(SUM(SETTLE_TOTAL_A_DEPOSITAR), 0) as total "
        "FROM DRIVER_SETTLEMENTS WHERE EMP_ID=? AND SETTLE_ESTATUS='PENDIENTE'",
        [emp_id]
    )

    from paises import moneda_empresa
    return jsonify({
        'success': True,
        'moneda': moneda_empresa(emp_id),
        'data': {
            'moneda': moneda_empresa(emp_id),
            'cod_hoy': total_cod_hoy[0] if total_cod_hoy else {'count': 0, 'total': 0},
            'holdings': total_holdings[0] if total_holdings else {'total': 0, 'count': 0},
            'choferes_con_cobros': choferes_con_cobros,
            'settlements_pendientes': settlements_pendientes[0] if settlements_pendientes else {'count': 0, 'total': 0},
        }
    })


@app.route('/api/tarifas', methods=['GET'])
def get_tarifas():
    emp_id = get_emp_id()
    data = query("SELECT * FROM ZONA_TARIFAS WHERE ZTA_EMP_ID = ? AND ZTA_ACTIVO = 'S' ORDER BY ZTA_SERVICIO", [emp_id])
    return jsonify({'success': True, 'data': data})


# ========================================
# MODULO: CHOFERES
# ========================================
@app.route('/api/choferes', methods=['GET'])
def get_choferes():
    """Staff: toda la flota. Chofer: solo su propio perfil. Cliente: no
    (antes leia RFC, licencia y telefono de todos los choferes)."""
    emp_id = get_emp_id()
    if g.rol in _STAFF_ROLES:
        suc = (request.args.get('sucursal') or '').strip()
        if suc.isdigit():  # multi-sucursal
            return jsonify({'success': True, 'data': query('SELECT * FROM CHOFERES WHERE EMP_ID = ? AND CHO_SUC_ID = ? '
                                                           'ORDER BY CHO_NOMBRE', [emp_id, int(suc)])})
        return jsonify({'success': True, 'data': query('SELECT * FROM CHOFERES WHERE EMP_ID = ? ORDER BY CHO_NOMBRE', [emp_id])})
    if g.rol == 'chofer':
        return jsonify({'success': True, 'data': query('SELECT * FROM CHOFERES WHERE EMP_ID = ? AND CHO_USU_ID = ?', [emp_id, g.usu_id])})
    return _forbidden()


@app.route('/api/choferes/rendimiento', methods=['GET'])
@requiere_rol('admin', 'operacion', 'chofer', 'superadmin')
def get_rendimiento_choferes():
    emp_id = get_emp_id()
    limit = min(int(request.args.get('limit', 50)), 200)
    offset = max(int(request.args.get('offset', 0)), 0)
    # Un chofer solo ve su propio rendimiento, no el de sus compañeros --
    # antes no habia ningun filtro de rol aca y cualquier chofer autenticado
    # podia leer el rendimiento de toda la flota del tenant.
    own_cho_id = None
    if g.rol == 'chofer':
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        own_cho_id = own[0]['CHO_ID'] if own else None
        if not own_cho_id:
            return jsonify({'success': True, 'data': [], 'total': 0})
    if own_cho_id:
        total_count = 1
        data = query('SELECT * FROM V_RENDIMIENTO_CHOFERES WHERE EMP_ID = ? AND CHO_ID = ?', [emp_id, own_cho_id])
    else:
        total = query('SELECT COUNT(*) as cnt FROM V_RENDIMIENTO_CHOFERES WHERE EMP_ID = ?', [emp_id])
        total_count = total[0].get('cnt', 0) if total else 0
        data = query('SELECT * FROM V_RENDIMIENTO_CHOFERES WHERE EMP_ID = ? ORDER BY TASA_EXITO DESC LIMIT ? OFFSET ?', [emp_id, limit, offset])
    # Entregas de hoy, fallidas, tiempo en minutos, km de hoy (GPS) y
    # calificacion: lo que pintan panel-operacion y panel-chofer.
    from paneles import enriquecer_rendimiento
    enriquecer_rendimiento(data, emp_id)
    resp = jsonify({'success': True, 'data': data, 'total': total_count})
    resp.headers['X-Total-Count'] = str(total_count)
    resp.headers['Link'] = f'</api/choferes/rendimiento?limit={limit}&offset={offset}>; rel="self"'
    return resp


@app.route('/api/choferes/<int:cho_id>', methods=['DELETE'])
@requiere_rol('admin', 'operacion', 'superadmin')
def delete_chofer(cho_id):
    emp_id = get_emp_id()
    try:
        execute("UPDATE CHOFERES SET CHO_ESTATUS='INACTIVO' WHERE CHO_ID = ? AND EMP_ID = ?", [cho_id, emp_id])
        log_audit('chofer_soft_deleted', f'cho_id={cho_id}')
        return jsonify({'success': True, 'message': 'Chofer desactivado'})
    except Exception as e:
        return safe_error(e, 'delete_chofer')


@app.route('/api/choferes', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def create_chofer():
    emp_id = get_emp_id()
    c = request.json
    if not c:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    nombre = (c.get('nombre') or c.get('CHO_NOMBRE') or '').strip()
    if not nombre:
        return jsonify({'success': False, 'error': 'Nombre del chofer requerido'}), 400
    if (c.get('estatus') or c.get('CHO_ESTATUS') or 'ACTIVO').upper() != 'INACTIVO':
        limite = _limite_plan('choferes')
        if limite:
            return limite
    try:
        execute(
            "INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_TELEFONO, CHO_LICENCIA, CHO_EMAIL, CHO_ESTATUS, CHO_RFC) VALUES (?,?,?,?,?,?,?,?)",
            [emp_id, nombre, c.get('apellido', c.get('CHO_APELLIDO', '')),
             _paises_mod.tel_empresa(emp_id, c.get('telefono', c.get('CHO_TELEFONO', ''))), c.get('licencia', c.get('CHO_LICENCIA', '')),
             c.get('email', c.get('CHO_EMAIL', '')), c.get('estatus', c.get('CHO_ESTATUS', 'ACTIVO')),
             c.get('rfc', c.get('CHO_RFC', ''))]
        )
        nuevo = query("SELECT MAX(CHO_ID) as M FROM CHOFERES WHERE EMP_ID=?", [emp_id])
        cho_id = nuevo[0].get('M') if nuevo else None
        from sucursales import sucursal_valida
        suc = sucursal_valida(emp_id, c.get('sucId'))
        if suc and cho_id:
            execute("UPDATE CHOFERES SET CHO_SUC_ID=? WHERE CHO_ID=? AND EMP_ID=?", [suc, cho_id, emp_id])
        if 'veh_id' in c and cho_id:
            _set_chofer_vehiculo(cho_id, emp_id, c.get('veh_id'))
        # El id sirve a las integraciones por API (llaves de API) y al panel.
        return jsonify({'success': True, 'message': 'Chofer creado', 'cho_id': cho_id})
    except Exception as e:
        return safe_error(e, 'create_chofer')


@app.route('/api/choferes/<int:cho_id>', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'superadmin')
def update_chofer(cho_id):
    emp_id = get_emp_id()
    c = request.json
    if not c:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    try:
        execute(
            "UPDATE CHOFERES SET CHO_NOMBRE=?, CHO_APELLIDO=?, CHO_TELEFONO=?, CHO_LICENCIA=?, CHO_EMAIL=?, CHO_ESTATUS=?, CHO_RFC=? WHERE CHO_ID=? AND EMP_ID=?",
            [c.get('nombre', c.get('CHO_NOMBRE', '')), c.get('apellido', c.get('CHO_APELLIDO', '')),
             _paises_mod.tel_empresa(emp_id, c.get('telefono', c.get('CHO_TELEFONO', ''))), c.get('licencia', c.get('CHO_LICENCIA', '')),
             c.get('email', c.get('CHO_EMAIL', '')), c.get('estatus', c.get('CHO_ESTATUS', 'ACTIVO')),
             c.get('rfc', c.get('CHO_RFC', '')), cho_id, emp_id]
        )
        if 'veh_id' in c:
            _set_chofer_vehiculo(cho_id, emp_id, c.get('veh_id'))
        return jsonify({'success': True, 'message': 'Chofer actualizado'})
    except Exception as e:
        return safe_error(e, 'update_chofer')


def _set_chofer_vehiculo(cho_id, emp_id, veh_id):
    """Vehiculo asignado al chofer (CHOFERES.CHO_VEH_ID), solo del mismo tenant."""
    try:
        veh_id = int(veh_id) if veh_id not in (None, '', 0, '0') else None
    except (TypeError, ValueError):
        veh_id = None
    if veh_id and not query("SELECT VEH_ID FROM VEHICULOS WHERE VEH_ID=? AND EMP_ID=?", [veh_id, emp_id]):
        veh_id = None
    try:
        execute("UPDATE CHOFERES SET CHO_VEH_ID=? WHERE CHO_ID=? AND EMP_ID=?", [veh_id, cho_id, emp_id])
    except Exception as e:
        app.logger.warning(f'CHO_VEH_ID update error: {str(e)}')


@app.route('/api/choferes/me', methods=['GET'])
@requiere_rol('chofer', 'admin', 'superadmin')
def get_chofer_me():
    """Devuelve el perfil de chofer (CHOFERES) vinculado al usuario logueado."""
    emp_id = get_emp_id()
    rows = query("SELECT * FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
    if not rows:
        return jsonify({'success': False, 'error': 'Este usuario no tiene un perfil de chofer vinculado'}), 404
    return jsonify({'success': True, 'data': rows[0]})


@app.route('/api/choferes/<int:cho_id>/link-usuario', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'superadmin')
def link_chofer_usuario(cho_id):
    """Vincula un perfil de chofer (CHOFERES) con una cuenta de login (USUARIOS, rol=chofer)."""
    emp_id = get_emp_id()
    data = request.json or {}
    usu_id = data.get('usu_id')
    if not usu_id:
        return jsonify({'success': False, 'error': 'usu_id requerido'}), 400
    usuario = query("SELECT USU_ID, USU_ROL FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?", [usu_id, emp_id])
    if not usuario:
        return jsonify({'success': False, 'error': 'Usuario no encontrado en este tenant'}), 404
    if usuario[0].get('USU_ROL') != 'chofer':
        return jsonify({'success': False, 'error': 'El usuario debe tener rol chofer'}), 400
    execute("UPDATE CHOFERES SET CHO_USU_ID=? WHERE CHO_ID=? AND EMP_ID=?", [usu_id, cho_id, emp_id])
    return jsonify({'success': True, 'message': 'Chofer vinculado a su cuenta de acceso'})


@app.route('/api/choferes/<int:cho_id>/percance', methods=['POST'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def reportar_percance(cho_id):
    """El chofer no puede continuar con su ruta (choque, descompostura, etc.).
    No reasigna nada automaticamente -- crea una incidencia por cada entrega
    pendiente y avisa a admin/operacion para que reasignen desde el panel,
    manteniendo el control de reasignacion centralizado en operaciones."""
    emp_id = get_emp_id()
    if g.rol == 'chofer':
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        own_cho_id = own[0]['CHO_ID'] if own else None
        if own_cho_id != cho_id:
            return jsonify({'success': False, 'error': 'No autorizado'}), 403

    data = request.json or {}
    motivo_chofer = (data.get('motivo') or '').strip()[:500]
    motivo = motivo_chofer or 'Percance reportado por el chofer'

    pendientes = query(
        "SELECT ENT_ID, PED_ID FROM ENTREGAS WHERE CHO_ID=? AND EMP_ID=? AND ENT_ESTADO='PENDIENTE'",
        [cho_id, emp_id]
    )
    for row in pendientes:
        try:
            execute(
                "INSERT INTO INCIDENCIAS (EMP_ID, PED_ID, CHO_ID, INC_TIPO, INC_DESCRIPCION, INC_USUARIO_REPORTA) VALUES (?, ?, ?, 'PERCANCE_CHOFER', ?, ?)",
                [emp_id, row['PED_ID'], cho_id, motivo, g.usuario or 'CHOFER']
            )
        except Exception as e:
            app.logger.warning(f'reportar_percance incidencia error: {str(e)}')

    ch = query("SELECT CHO_NOMBRE, CHO_APELLIDO FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id])
    chofer_nombre = f"{ch[0]['CHO_NOMBRE']} {ch[0].get('CHO_APELLIDO', '')}".strip() if ch else f'Chofer #{cho_id}'
    try:
        from notification_service import send_push_to_admins
        send_push_to_admins(
            emp_id, 'Percance reportado',
            f'{chofer_nombre}: {motivo}. Tiene {len(pendientes)} pedido(s) pendientes de reasignar.',
            {'cho_id': cho_id, 'tipo': 'percance', 'pedidos_afectados': len(pendientes)},
            clave='percance' if motivo_chofer else 'percance_sin_motivo',
            vars={'chofer': chofer_nombre, 'motivo': motivo_chofer, 'n': len(pendientes)}
        )
    except Exception as e:
        app.logger.warning(f'send_push_to_admins error: {str(e)}')

    return jsonify({'success': True, 'message': 'Percance reportado, operacion fue notificada', 'pedidos_afectados': len(pendientes)})


# ========================================
# MODULO: VEHICULOS
# ========================================
_VEH_DEL_CHOFER = ('(SELECT VEH_ID FROM PEDIDOS WHERE EMP_ID = ? AND CHO_ID = ? AND VEH_ID IS NOT NULL '
                   'UNION SELECT VEH_ID FROM ENTREGAS WHERE EMP_ID = ? AND CHO_ID = ? AND VEH_ID IS NOT NULL)')


def get_vehiculos_scoped(source):
    emp_id = get_emp_id()
    order = ' ORDER BY VEH_UNIDAD' if source == 'VEHICULOS' else ''
    if g.rol in _STAFF_ROLES:
        return jsonify({'success': True, 'data': query(f'SELECT * FROM {source} WHERE EMP_ID = ?{order}', [emp_id])})
    if g.rol == 'chofer':
        own = _own_cho_id(emp_id)
        if not own:
            return jsonify({'success': True, 'data': []})
        return jsonify({'success': True, 'data': query(
            f'SELECT * FROM {source} WHERE EMP_ID = ? AND VEH_ID IN {_VEH_DEL_CHOFER}{order}',
            [emp_id, emp_id, own, emp_id, own])})
    return _forbidden()


@app.route('/api/vehiculos', methods=['GET'])
def get_vehiculos():
    """Staff: toda la flota. Chofer: los vehiculos de sus pedidos/entregas."""
    return get_vehiculos_scoped('VEHICULOS')


@app.route('/api/vehiculos/flota', methods=['GET'])
def get_flota():
    return get_vehiculos_scoped('V_ESTADO_FLOTA')


@app.route('/api/vehiculos/<int:veh_id>', methods=['DELETE'])
@requiere_rol('admin', 'operacion', 'superadmin')
def delete_vehiculo(veh_id):
    emp_id = get_emp_id()
    try:
        execute("DELETE FROM VEHICULOS WHERE VEH_ID = ? AND EMP_ID = ?", [veh_id, emp_id])
        log_audit('vehiculo_deleted', f'veh_id={veh_id}')
        return jsonify({'success': True, 'message': 'Vehiculo eliminado'})
    except Exception as e:
        return safe_error(e, 'delete_vehiculo')


def _guardar_carta_porte_vehiculo(veh_id, emp_id, v):
    """Datos del SAT del autotransporte. Se validan contra el catalogo aqui para
    no descubrir el error hasta que el PAC rechace la Carta Porte."""
    import carta_porte as cp
    campos = {'VEH_CONFIG_SAT': ('configSat', 'VEH_CONFIG_SAT'),
              'VEH_PERMISO_SCT': ('permisoSct', 'VEH_PERMISO_SCT'),
              'VEH_NUM_PERMISO_SCT': ('numPermisoSct', 'VEH_NUM_PERMISO_SCT'),
              'VEH_ASEGURADORA': ('aseguradora', 'VEH_ASEGURADORA'),
              'VEH_POLIZA': ('poliza', 'VEH_POLIZA'),
              'VEH_PESO_BRUTO_T': ('pesoBrutoT', 'VEH_PESO_BRUTO_T')}
    datos = {}
    for col, llaves in campos.items():
        for k in llaves:
            if k in v:
                datos[col] = v.get(k)
                break
    if not datos:
        return None
    config = str(datos.get('VEH_CONFIG_SAT') or '').strip().upper()
    if config and config not in cp.CONFIG_AUTOTRANSPORTE:
        return 'La configuracion vehicular "%s" no esta en el catalogo del SAT' % config
    permiso = str(datos.get('VEH_PERMISO_SCT') or '').strip().upper()
    if permiso and permiso not in cp.TIPO_PERMISO_SCT:
        return 'El permiso SCT "%s" no esta en el catalogo del SAT' % permiso
    if 'VEH_CONFIG_SAT' in datos:
        datos['VEH_CONFIG_SAT'] = config or None
    if 'VEH_PERMISO_SCT' in datos:
        datos['VEH_PERMISO_SCT'] = permiso or None
    if 'VEH_PESO_BRUTO_T' in datos:
        try:
            datos['VEH_PESO_BRUTO_T'] = float(datos['VEH_PESO_BRUTO_T'] or 0) or None
        except (TypeError, ValueError):
            return 'El peso bruto vehicular tiene que ser un numero (en toneladas)'
    sets = ', '.join('%s=?' % c for c in datos)
    execute('UPDATE VEHICULOS SET %s WHERE VEH_ID=? AND EMP_ID=?' % sets,
            list(datos.values()) + [veh_id, emp_id])
    return None


@app.route('/api/vehiculos', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def create_vehiculo():
    emp_id = get_emp_id()
    v = request.json
    if not v:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    unidad = (v.get('unidad') or v.get('VEH_UNIDAD') or '').strip()
    if not unidad:
        return jsonify({'success': False, 'error': 'Nombre de unidad requerido'}), 400
    try:
        execute(
            "INSERT INTO VEHICULOS (EMP_ID, VEH_UNIDAD, VEH_MARCA, VEH_MODELO, VEH_ANIO, VEH_PLACAS, VEH_TIPO, VEH_COLOR, VEH_ESTATUS, VEH_CAPACIDAD_KG) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [emp_id, unidad, v.get('marca', v.get('VEH_MARCA', '')),
             v.get('modelo', v.get('VEH_MODELO', '')), v.get('anio', v.get('VEH_ANIO', '')),
             v.get('placas', v.get('VEH_PLACAS', '')), v.get('tipo', v.get('VEH_TIPO', 'CAMIONETA')),
             v.get('color', v.get('VEH_COLOR', '')), v.get('estatus', v.get('VEH_ESTATUS', 'DISPONIBLE')),
             v.get('capacidad_kg', v.get('VEH_CAPACIDAD_KG', 0))]
        )
        nuevo = query("SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=? ORDER BY VEH_ID DESC LIMIT 1", [emp_id])
        if nuevo:
            err = _guardar_carta_porte_vehiculo(nuevo[0]['VEH_ID'], emp_id, v)
            if err:
                return jsonify({'success': False, 'error': err}), 400
        return jsonify({'success': True, 'message': 'Vehiculo creado'})
    except Exception as e:
        return safe_error(e, 'create_vehiculo')


@app.route('/api/vehiculos/<int:veh_id>', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'superadmin')
def update_vehiculo(veh_id):
    emp_id = get_emp_id()
    v = request.json
    if not v:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    try:
        execute(
            "UPDATE VEHICULOS SET VEH_UNIDAD=?, VEH_MARCA=?, VEH_MODELO=?, VEH_ANIO=?, VEH_PLACAS=?, VEH_TIPO=?, VEH_COLOR=?, VEH_ESTATUS=?, VEH_CAPACIDAD_KG=? WHERE VEH_ID=? AND EMP_ID=?",
            [v.get('unidad', v.get('VEH_UNIDAD', '')), v.get('marca', v.get('VEH_MARCA', '')),
             v.get('modelo', v.get('VEH_MODELO', '')), v.get('anio', v.get('VEH_ANIO', '')),
             v.get('placas', v.get('VEH_PLACAS', '')), v.get('tipo', v.get('VEH_TIPO', 'CAMIONETA')),
             v.get('color', v.get('VEH_COLOR', '')), v.get('estatus', v.get('VEH_ESTATUS', 'DISPONIBLE')),
             v.get('capacidad_kg', v.get('VEH_CAPACIDAD_KG', 0)), veh_id, emp_id]
        )
        err = _guardar_carta_porte_vehiculo(veh_id, emp_id, v)
        if err:
            return jsonify({'success': False, 'error': err}), 400
        return jsonify({'success': True, 'message': 'Vehiculo actualizado'})
    except Exception as e:
        return safe_error(e, 'update_vehiculo')


# ========================================
# MODULO: CLIENTES
# ========================================
@app.route('/api/clientes', methods=['GET'])
def get_clientes():
    """Staff: todos los clientes. Cliente: solo su propia ficha (por correo).
    Chofer: no."""
    emp_id = get_emp_id()
    if g.rol in _STAFF_ROLES:
        return jsonify({'success': True, 'data': query('SELECT * FROM CLIENTES_LM WHERE EMP_ID = ? ORDER BY CLI_RAZON_SOCIAL', [emp_id])})
    if g.rol == 'cliente':
        email = _cliente_email_scope(emp_id)
        if not email:
            return jsonify({'success': True, 'data': []})
        return jsonify({'success': True, 'data': query(
            "SELECT * FROM CLIENTES_LM WHERE EMP_ID = ? AND LOWER(COALESCE(CLI_EMAIL,'')) = ?", [emp_id, email])})
    return _forbidden()


@app.route('/api/clientes/top', methods=['GET'])
@requiere_rol(*_STAFF_ROLES)
def get_top_clientes():
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT * FROM V_TOP_CLIENTES WHERE EMP_ID = ? ORDER BY TOTAL_GASTADO DESC LIMIT 10', [emp_id])})


@app.route('/api/clientes/<int:cli_id>', methods=['DELETE'])
@requiere_rol('admin', 'operacion', 'superadmin')
def delete_cliente(cli_id):
    emp_id = get_emp_id()
    try:
        execute("UPDATE CLIENTES_LM SET CLI_ESTATUS='INACTIVO' WHERE CLI_ID = ? AND EMP_ID = ?", [cli_id, emp_id])
        log_audit('cliente_soft_deleted', f'cli_id={cli_id}')
        return jsonify({'success': True, 'message': 'Cliente desactivado'})
    except Exception as e:
        return safe_error(e, 'delete_cliente')


def _datos_fiscales_cliente(c, emp_id=None):
    """Valida los datos fiscales del cliente si vienen. Devuelve (datos, error).

    Se pueden dejar vacios (no todo cliente factura), pero si traen algo tiene
    que ser del catalogo del SAT: guardar un regimen inventado solo mueve el
    rechazo al momento de timbrar, cuando el cliente ya esta esperando.
    El CP de 5 digitos es regla de Mexico; fuera ("1012 JS", "01310-100",
    "SW1A 1AA") se acepta el formato de cada pais.
    """
    from sat_catalogos import REGIMENES_FISCALES, USOS_CFDI
    cp = str(c.get('cp') or c.get('CLI_CP') or '').strip()
    regimen = str(c.get('regimen_fiscal') or c.get('CLI_REGIMEN_FISCAL') or '').strip()
    uso = str(c.get('uso_cfdi') or c.get('CLI_USO_CFDI') or '').strip().upper()
    mexico = True
    if emp_id:
        try:
            from paises import es_mexico, pais_empresa
            mexico = es_mexico(pais_empresa(emp_id))
        except Exception:
            mexico = True
    if cp and mexico and not (len(cp) == 5 and cp.isdigit()):
        return None, 'El codigo postal tiene que ser de 5 digitos'
    if cp and not mexico and not re.match(r'^[0-9A-Za-z][0-9A-Za-z \-]{1,11}$', cp):
        return None, 'Codigo postal invalido para tu pais'
    if regimen and regimen not in REGIMENES_FISCALES:
        return None, 'El regimen fiscal no esta en el catalogo del SAT'
    if uso and uso not in USOS_CFDI:
        return None, 'El uso de CFDI no esta en el catalogo del SAT'
    return {'cp': cp, 'regimen': regimen, 'uso': uso}, None


@app.route('/api/clientes', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def create_cliente():
    emp_id = get_emp_id()
    c = request.json
    if not c:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    razon = (c.get('razon_social') or c.get('nombre') or c.get('CLI_RAZON_SOCIAL') or '').strip()
    if not razon:
        return jsonify({'success': False, 'error': 'Razon social requerida'}), 400
    try:
        fiscal, err = _datos_fiscales_cliente(c, emp_id)
        if err:
            return jsonify({'success': False, 'error': err}), 400
        from idiomas import normalizar as _norm_idioma
        execute(
            "INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_RFC, CLI_CONTACTO, CLI_TELEFONO, "
            "CLI_EMAIL, CLI_ESTATUS, CLI_CP, CLI_REGIMEN_FISCAL, CLI_USO_CFDI, CLI_IDIOMA) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [emp_id, razon, c.get('rfc', c.get('CLI_RFC', '')),
             c.get('contacto', c.get('CLI_CONTACTO', '')),
             _paises_mod.tel_empresa(emp_id, c.get('telefono', c.get('CLI_TELEFONO', ''))),
             c.get('email', c.get('CLI_EMAIL', '')),
             c.get('estatus', c.get('CLI_ESTATUS', 'ACTIVO')),
             fiscal['cp'], fiscal['regimen'], fiscal['uso'],
             _norm_idioma(c.get('idioma') or c.get('CLI_IDIOMA'))]
        )
        return jsonify({'success': True, 'message': 'Cliente creado'})
    except Exception as e:
        return safe_error(e, 'create_cliente')


@app.route('/api/clientes/<int:cli_id>', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'superadmin')
def update_cliente(cli_id):
    emp_id = get_emp_id()
    c = request.json
    if not c:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    try:
        fiscal, err = _datos_fiscales_cliente(c, emp_id)
        if err:
            return jsonify({'success': False, 'error': err}), 400
        execute(
            "UPDATE CLIENTES_LM SET CLI_RAZON_SOCIAL=?, CLI_RFC=?, CLI_CONTACTO=?, CLI_TELEFONO=?, "
            "CLI_EMAIL=?, CLI_ESTATUS=?, CLI_CP=?, CLI_REGIMEN_FISCAL=?, CLI_USO_CFDI=? "
            "WHERE CLI_ID=? AND EMP_ID=?",
            [c.get('razon_social', c.get('CLI_RAZON_SOCIAL', '')),
             c.get('rfc', c.get('CLI_RFC', '')),
             c.get('contacto', c.get('CLI_CONTACTO', '')),
             _paises_mod.tel_empresa(emp_id, c.get('telefono', c.get('CLI_TELEFONO', ''))),
             c.get('email', c.get('CLI_EMAIL', '')),
             c.get('estatus', c.get('CLI_ESTATUS', 'ACTIVO')),
             fiscal['cp'], fiscal['regimen'], fiscal['uso'],
             cli_id, emp_id]
        )
        from idiomas import normalizar as _norm_idioma
        nuevo_idioma = _norm_idioma(c.get('idioma') or c.get('CLI_IDIOMA'))
        if nuevo_idioma:
            execute("UPDATE CLIENTES_LM SET CLI_IDIOMA=? WHERE CLI_ID=? AND EMP_ID=?", [nuevo_idioma, cli_id, emp_id])
        return jsonify({'success': True, 'message': 'Cliente actualizado'})
    except Exception as e:
        return safe_error(e, 'update_cliente')


# ========================================
# MODULO: RUTAS / ENTREGAS
# ========================================
@app.route('/api/rutas', methods=['GET'])
@requiere_rol(*_STAFF_ROLES)
def get_rutas():
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT * FROM V_COSTOS_RUTA WHERE EMP_ID = ? ORDER BY PED_FECHA_PEDIDO DESC', [emp_id])})


@app.route('/api/entregas', methods=['GET'])
def get_entregas():
    """Staff: todas. Chofer: las suyas. Cliente: las de sus pedidos."""
    emp_id = get_emp_id()
    try:
        limit = min(int(request.args.get('limit', 50)), 200)
        offset = max(int(request.args.get('offset', 0)), 0)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'limit/offset invalidos'}), 400
    where, params = 'EMP_ID = ?', [emp_id]
    if g.rol == 'chofer':
        where += ' AND CHO_ID = ?'
        params.append(_own_cho_id(emp_id) or -1)
    elif g.rol == 'cliente':
        where += (" AND PED_ID IN (SELECT PED_ID FROM PEDIDOS WHERE EMP_ID = ? "
                  "AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?)")
        params += [emp_id, _cliente_email_scope(emp_id) or '__sin_email__']
    elif g.rol not in _STAFF_ROLES:
        return _forbidden()
    total = query(f'SELECT COUNT(*) AS CNT FROM ENTREGAS WHERE {where}', params)
    total_count = (total[0].get('CNT') or total[0].get('cnt') or 0) if total else 0
    data = query(f'SELECT * FROM ENTREGAS WHERE {where} ORDER BY ENT_FECHA_LLEGADA DESC LIMIT ? OFFSET ?', params + [limit, offset])
    resp = jsonify({'success': True, 'data': data, 'total': total_count})
    resp.headers['X-Total-Count'] = str(total_count)
    resp.headers['Link'] = f'</api/entregas?limit={limit}&offset={offset}>; rel="self"'
    if offset + limit < total_count:
        resp.headers['Link'] += f', </api/entregas?limit={limit}&offset={offset + limit}>; rel="next"'
    if offset > 0:
        resp.headers['Link'] += f', </api/entregas?limit={limit}&offset={max(offset - limit, 0)}>; rel="prev"'
    return resp


@app.route('/api/entregas/chofer/<int:cho_id>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'chofer', 'superadmin')
def get_entregas_chofer(cho_id):
    emp_id = get_emp_id()
    if g.rol == 'chofer':
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        own_cho_id = own[0]['CHO_ID'] if own else None
        if own_cho_id != cho_id:
            return jsonify({'success': False, 'error': 'No autorizado'}), 403
    # Campos que pinta panel-chofer (colonia, bultos, costo, hora de entrega)
    # y filtro ?estado= para el historial; antes el SELECT no los traia y el
    # historial mezclaba entregas pendientes.
    sql = '''SELECT E.*, P.PED_NUMERO, P.PED_CLIENTE_NOMBRE, P.PED_DESTINO_DIR, P.PED_DESTINO_COL,
           P.PED_FORMA_PAGO, P.PED_LATITUD, P.PED_LONGITUD, P.PED_DESTINO_LAT, P.PED_DESTINO_LON,
           P.PED_PRIORIDAD, P.PED_CLIENTE_TELEFONO, P.PED_BULTOS, P.PED_PESO_KG, P.PED_COSTO_TOTAL,
           P.PED_ESTADO, P.PED_FECHA_PEDIDO, P.PED_PAGO_ESTATUS, P.PED_MONEDA,
           CASE WHEN E.ENT_ESTADO = 'ENTREGADO' THEN E.ENT_FECHA_LLEGADA ELSE NULL END AS ENT_HORA_ENTREGA
           FROM ENTREGAS E JOIN PEDIDOS P ON E.PED_ID = P.PED_ID AND P.EMP_ID = E.EMP_ID
           WHERE E.CHO_ID = ? AND E.EMP_ID = ?'''
    params = [cho_id, emp_id]
    estado = (request.args.get('estado') or '').strip().upper()
    if estado:
        sql += ' AND E.ENT_ESTADO = ?'
        params.append(estado)
    sql += ' ORDER BY E.ENT_FECHA_LLEGADA DESC, E.ENT_ID DESC'
    return jsonify({'success': True, 'data': query(sql, params)})


@app.route('/api/entregas/<int:ent_id>', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'chofer', 'superadmin')
def update_entrega(ent_id):
    """Marca una entrega como ENTREGADO o NO_ENTREGADO. Usado por el panel/app del
    chofer (Utils.api(`/api/entregas/${entId}`, {method:'PUT', ...})) -- este
    endpoint no existia, por lo que 'marcar entregado/fallido' nunca funcionaba."""
    emp_id = get_emp_id()
    entrega = query("SELECT * FROM ENTREGAS WHERE ENT_ID=? AND EMP_ID=?", [ent_id, emp_id])
    if not entrega:
        return jsonify({'success': False, 'error': 'Entrega no encontrada'}), 404
    entrega = entrega[0]

    if g.rol == 'chofer':
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        own_cho_id = own[0]['CHO_ID'] if own else None
        if not own_cho_id or entrega.get('CHO_ID') != own_cho_id:
            return jsonify({'success': False, 'error': 'No autorizado: esta entrega no esta asignada a tu perfil de chofer'}), 403

    data = request.json or {}
    estado = data.get('estado')
    if estado not in ('EN_RUTA', 'ENTREGADO', 'NO_ENTREGADO'):
        return jsonify({'success': False, 'error': "estado debe ser 'EN_RUTA', 'ENTREGADO' o 'NO_ENTREGADO'"}), 400

    ped_id = entrega.get('PED_ID')
    _now_sql = 'NOW()' if USE_POSTGRES else "datetime('now')"

    # Idempotente: la cola offline del chofer puede reenviar la misma entrega.
    if estado == 'ENTREGADO' and entrega.get('ENT_ESTADO') == 'ENTREGADO':
        return jsonify({'success': True, 'message': 'Entrega ya registrada', 'duplicada': True})
    if estado == 'EN_RUTA' and entrega.get('ENT_ESTADO') == 'EN_RUTA':
        return jsonify({'success': True, 'message': 'Entrega en ruta', 'duplicada': True})

    pedido = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id]) if ped_id else []
    pedido = pedido[0] if pedido else {}

    if estado == 'EN_RUTA':
        # El chofer sale a entregar (la PWA no tenia como marcarlo: el destinatario
        # no veia "en camino" y el pedido pasaba de asignado a entregado).
        if g.rol == 'chofer':
            err = pedido_eventos.validar_transicion_chofer(pedido.get('PED_ESTADO') or entrega.get('ENT_ESTADO'), 'EN_RUTA')
            if err:
                return jsonify({'success': False, 'error': err, 'code': 'TRANSICION_INVALIDA'}), 409
        from paneles import marcar_fechas_estado
        execute("UPDATE ENTREGAS SET ENT_ESTADO='EN_RUTA', ENT_LATITUD=COALESCE(?, ENT_LATITUD), "
                "ENT_LONGITUD=COALESCE(?, ENT_LONGITUD) WHERE ENT_ID=?",
                [data.get('latitud'), data.get('longitud'), ent_id])
        if ped_id:
            execute("UPDATE PEDIDOS SET PED_ESTADO='EN_RUTA' WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
            marcar_fechas_estado(ped_id, emp_id, 'EN_RUTA')
            execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO) VALUES (?, 'EN_RUTA', ?)",
                    [ped_id, g.usuario or 'CHOFER'])
            pedido_eventos.notificar_cambio_estado(emp_id, ped_id, 'EN_RUTA')
        return jsonify({'success': True, 'message': 'Entrega en ruta'})

    if estado == 'ENTREGADO':
        from paneles import guardar_imagen_evidencia, marcar_fechas_estado
        # Contra entrega: el efectivo se registra por la misma via validada que la
        # app nativa (monto esperado del servidor, un cobro por pedido, incidencia
        # si no cuadra). La PWA manda cod_amount; un chofer no puede cerrar un
        # pedido en efectivo sin decir cuanto cobro.
        cod_amount = data.get('cod_amount')
        requiere_cobro = (bool(pedido)
                          and pedido_eventos.es_forma_pago_efectivo(pedido.get('PED_FORMA_PAGO') or 'EFECTIVO')
                          and str(pedido.get('PED_PAGO_ESTATUS') or 'PENDIENTE').upper()
                          not in pedido_eventos.ESTATUS_PAGO_LIQUIDADO
                          and not pedido_eventos.cobro_ya_registrado(emp_id, ped_id)
                          and float(pedido.get('PED_COSTO_TOTAL') or 0) > 0)
        if requiere_cobro and cod_amount in (None, '') and g.rol == 'chofer':
            return jsonify({'success': False, 'code': 'COBRO_REQUERIDO',
                            'error': 'Este pedido es contra entrega: registra el monto cobrado (cod_amount).',
                            'monto_esperado': float(pedido.get('PED_COSTO_TOTAL') or 0)}), 400
        cobro = None
        if requiere_cobro and cod_amount not in (None, ''):
            own_cho = entrega.get('CHO_ID') if g.rol == 'chofer' else None
            try:
                cobro = pedido_eventos.registrar_cobro_contraentrega(
                    emp_id, ped_id, cod_amount, g.usuario or 'CHOFER', g.rol, cho_id_actor=own_cho,
                    notas=str(data.get('cod_notes') or 'Cobro desde la PWA del chofer'))
            except pedido_eventos.CobroError as e:
                return jsonify({'success': False, 'error': e.mensaje, 'code': e.codigo}), e.status
        evidencia = data.get('evidencia', '')
        # Si la app mando la foto/firma en base64 (evidenciaBase64/firmaBase64),
        # se sube al storage PRIVADO (referencia sb://, se sirve con URL firmada);
        # si Storage no esta configurado o falla, se guarda la imagen como data
        # URL para no perder la evidencia (antes quedaba un texto "EVID_<ts>").
        foto = guardar_imagen_evidencia(data.get('evidenciaBase64'), data.get('evidenciaTipo', 'image/jpeg'),
                                        emp_id, ent_id)
        if foto:
            evidencia = foto
        elif isinstance(evidencia, str) and evidencia.startswith('EVID_'):
            evidencia = ''
        firma = guardar_imagen_evidencia(data.get('firmaBase64'), data.get('firmaTipo', 'image/png'), emp_id, ent_id,
                                         tipo_archivo='firma')
        execute(f"UPDATE ENTREGAS SET ENT_ESTADO='ENTREGADO', ENT_FECHA_LLEGADA={_now_sql}, ENT_EVIDENCIA=?, "
                "ENT_FIRMA=COALESCE(?, ENT_FIRMA), ENT_LATITUD=COALESCE(?, ENT_LATITUD), "
                "ENT_LONGITUD=COALESCE(?, ENT_LONGITUD) WHERE ENT_ID=?",
                [evidencia or entrega.get('ENT_EVIDENCIA') or '', firma, data.get('latitud'), data.get('longitud'), ent_id])
        if ped_id:
            execute("UPDATE PEDIDOS SET PED_ESTADO='ENTREGADO' WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
            marcar_fechas_estado(ped_id, emp_id, 'ENTREGADO')
            execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO) VALUES (?, 'ENTREGADO', ?)",
                    [ped_id, g.usuario or 'CHOFER'])
            pedido_eventos.notificar_cambio_estado(emp_id, ped_id, 'ENTREGADO')
        return jsonify({'success': True, 'message': 'Entrega registrada', 'cobro': cobro})

    # NO_ENTREGADO
    motivo = data.get('motivo', 'Sin especificar')
    execute(f"UPDATE ENTREGAS SET ENT_ESTADO='NO_ENTREGADO', ENT_NOTAS=?, ENT_FECHA_LLEGADA={_now_sql} WHERE ENT_ID=?",
            [motivo, ent_id])
    if ped_id:
        execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, 'NO_ENTREGADO', ?, ?)",
                [ped_id, g.usuario or 'CHOFER', motivo])
        try:
            execute("INSERT INTO INCIDENCIAS (EMP_ID, PED_ID, CHO_ID, INC_TIPO, INC_DESCRIPCION, INC_USUARIO_REPORTA) VALUES (?, ?, ?, 'ENTREGA_FALLIDA', ?, ?)",
                    [emp_id, ped_id, entrega.get('CHO_ID'), motivo, g.usuario or 'CHOFER'])
        except Exception as e:
            app.logger.warning(f'Incidencia insert error: {str(e)}')
    return jsonify({'success': True, 'message': 'Incidencia registrada'})


# ========================================
# MODULO: KPIs
# ========================================
@app.route('/api/kpis', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_kpis():
    emp_id = get_emp_id()
    data = query('SELECT * FROM V_KPI_CONSOLIDADO WHERE EMP_ID = ?', [emp_id])
    return jsonify({'success': True, 'data': data[0] if data else {}})


@app.route('/api/kpis/diario', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_kpis_diario():
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT * FROM KPI_DIARIO WHERE EMP_ID = ? ORDER BY KPI_FECHA DESC LIMIT 30', [emp_id])})


# ========================================
# MODULO: INCIDENCIAS
# ========================================
@app.route('/api/incidencias', methods=['GET'])
def get_incidencias():
    """Staff: todas. Chofer: las suyas."""
    emp_id = get_emp_id()
    if g.rol in _STAFF_ROLES:
        return jsonify({'success': True, 'data': query('SELECT * FROM INCIDENCIAS WHERE EMP_ID = ? ORDER BY INC_FECHA DESC', [emp_id])})
    if g.rol == 'chofer':
        return jsonify({'success': True, 'data': query('SELECT * FROM INCIDENCIAS WHERE EMP_ID = ? AND CHO_ID = ? ORDER BY INC_FECHA DESC',
                                                       [emp_id, _own_cho_id(emp_id) or -1])})
    return _forbidden()


@app.route('/api/incidencias/resumen', methods=['GET'])
@requiere_rol(*_STAFF_ROLES)
def get_incidencias_resumen():
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT * FROM V_INCIDENCIAS_RESUMEN WHERE EMP_ID = ?', [emp_id])})


@app.route('/api/incidencias/<int:inc_id>', methods=['PUT'])
@requiere_rol('admin', 'operacion', 'superadmin')
def resolver_incidencia(inc_id):
    """Marca una incidencia como resuelta (o la reabre). No existia ningun
    endpoint para gestionar incidencias despues de creadas -- solo se
    podian listar."""
    emp_id = get_emp_id()
    data = request.json or {}
    resuelta = 'S' if data.get('resuelta', True) else 'N'
    _now_sql = 'NOW()' if USE_POSTGRES else "datetime('now')"
    existing = query("SELECT INC_ID FROM INCIDENCIAS WHERE INC_ID=? AND EMP_ID=?", [inc_id, emp_id])
    if not existing:
        return jsonify({'success': False, 'error': 'Incidencia no encontrada'}), 404
    if resuelta == 'S':
        execute(f"UPDATE INCIDENCIAS SET INC_RESUELTA='S', INC_FECHA_RESOLUCION={_now_sql}, INC_USUARIO_RESUELVE=? WHERE INC_ID=? AND EMP_ID=?",
                [g.usuario or 'ADMIN', inc_id, emp_id])
    else:
        execute("UPDATE INCIDENCIAS SET INC_RESUELTA='N', INC_FECHA_RESOLUCION=NULL, INC_USUARIO_RESUELVE=NULL WHERE INC_ID=? AND EMP_ID=?",
                [inc_id, emp_id])
    return jsonify({'success': True, 'message': 'Incidencia actualizada'})


@app.route('/api/incidencias/<int:inc_id>', methods=['DELETE'])
@requiere_rol('admin', 'superadmin')
def eliminar_incidencia(inc_id):
    emp_id = get_emp_id()
    existing = query("SELECT INC_ID FROM INCIDENCIAS WHERE INC_ID=? AND EMP_ID=?", [inc_id, emp_id])
    if not existing:
        return jsonify({'success': False, 'error': 'Incidencia no encontrada'}), 404
    execute("DELETE FROM INCIDENCIAS WHERE INC_ID=? AND EMP_ID=?", [inc_id, emp_id])
    return jsonify({'success': True, 'message': 'Incidencia eliminada'})


# ========================================
# MODULO: TRACKING GPS
# ========================================
@app.route('/api/tracking/<int:cho_id>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_tracking(cho_id):
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT * FROM TRACKING WHERE CHO_ID = ? AND EMP_ID = ? ORDER BY TRK_FECHA DESC LIMIT 10', [cho_id, emp_id])})


@app.route('/api/tracking/<int:cho_id>/recorrido', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_recorrido(cho_id):
    """Historial de ruta de un chofer en un dia del negocio, en orden, para
    dibujarlo y reproducirlo en el mapa (la web promete "Historial de rutas y
    reproduccion"; antes solo se veian los ultimos 10 puntos)."""
    emp_id = get_emp_id()
    if not query('SELECT CHO_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?', [cho_id, emp_id]):
        return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404
    from fechas import hoy, zona
    texto = (request.args.get('fecha') or '').strip()
    try:
        dia = datetime.strptime(texto, '%Y-%m-%d').date() if texto else hoy(emp_id)
    except ValueError:
        return jsonify({'success': False, 'error': 'Fecha invalida (AAAA-MM-DD)'}), 400
    # TRK_FECHA se guarda en UTC: el dia del negocio se traduce a su rango UTC.
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(zona(emp_id))
    except Exception:
        tz = timezone(timedelta(hours=-6))
    ini = datetime(dia.year, dia.month, dia.day, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    fin = ini + timedelta(days=1)
    filas = query('SELECT TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_FECHA FROM TRACKING '
                  'WHERE CHO_ID=? AND EMP_ID=? AND TRK_FECHA >= ? AND TRK_FECHA < ? '
                  'AND TRK_LATITUD IS NOT NULL AND TRK_LONGITUD IS NOT NULL ORDER BY TRK_FECHA, TRK_ID LIMIT 5000',
                  [cho_id, emp_id, ini.strftime('%Y-%m-%d %H:%M:%S'), fin.strftime('%Y-%m-%d %H:%M:%S')])
    puntos, km = [], 0.0
    import math
    for f in filas:
        try:
            lat, lng = float(f['TRK_LATITUD']), float(f['TRK_LONGITUD'])
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
            continue
        if puntos:
            p0 = puntos[-1]
            dlat, dlng = math.radians(lat - p0['lat']), math.radians(lng - p0['lng'])
            a = (math.sin(dlat / 2) ** 2 + math.cos(math.radians(p0['lat'])) * math.cos(math.radians(lat))
                 * math.sin(dlng / 2) ** 2)
            km += 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))
        fecha = f.get('TRK_FECHA')
        puntos.append({'lat': lat, 'lng': lng, 'velocidad': f.get('TRK_VELOCIDAD'),
                       'fecha': fecha.strftime('%Y-%m-%d %H:%M:%S') if hasattr(fecha, 'strftime') else str(fecha or '')})
    return jsonify({'success': True, 'data': {'fecha': dia.isoformat(), 'puntos': puntos, 'km': round(km, 2),
                                              'zona_horaria': zona()}})


@app.route('/api/tracking', methods=['POST'])
@limiter.limit("600 per minute")
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def post_tracking():
    emp_id = get_emp_id()
    t = request.json
    if not t:
        return jsonify({'error': 'Request body required'}), 400
    cho_id = t.get('choId')
    lat = t.get('latitud')
    lng = t.get('longitud')
    if g.rol == 'chofer':
        # El chofer solo reporta SU posicion: el choId sale de su perfil ligado
        # (antes se aceptaba cualquier choId del body y movia a otro chofer).
        own = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [g.usu_id, emp_id])
        if not own:
            return jsonify({'error': 'Tu usuario no esta ligado a un perfil de chofer; pide a tu admin que te asigne'}), 409
        if cho_id and str(cho_id) != str(own[0]['CHO_ID']):
            return jsonify({'error': 'No autorizado: choId no corresponde a tu perfil'}), 403
        cho_id = own[0]['CHO_ID']
    elif cho_id is not None:
        try:
            cho_id = int(cho_id)
        except (TypeError, ValueError):
            return jsonify({'error': 'choId debe ser el CHO_ID numerico'}), 400
        if not query("SELECT CHO_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id]):
            return jsonify({'success': False, 'error': 'Chofer no encontrado en este tenant'}), 404
    if not cho_id or lat is None or lng is None:
        return jsonify({'error': 'choId, latitud, longitud required'}), 400
    if g.rol != 'chofer':
        cho_row = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id])
        if not cho_row:
            return jsonify({'error': 'Chofer no encontrado'}), 404
        cho_id = cho_row[0]['CHO_ID']
    # Validate lat/lng are numeric and within bounds
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return jsonify({'error': 'latitud/longitud must be numeric'}), 400
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return jsonify({'error': 'latitud (-90..90) or longitud (-180..180) out of bounds'}), 400
    # Solo lo que manda el dispositivo: sin velocidad/bateria se guarda NULL
    # (antes se inventaba bateria 100 y velocidad 0).

    def _opt_num(v, lo, hi):
        try:
            return None if v is None or v == '' else max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return None
    velocidad = _opt_num(t.get('velocidad'), 0, 300)
    rumbo = _opt_num(t.get('rumbo'), 0, 1e9)
    rumbo = rumbo % 360 if rumbo is not None else None
    bateria = _opt_num(t.get('bateria'), 0, 100)
    execute(
        '''INSERT INTO TRACKING (EMP_ID, CHO_ID, VEH_ID, TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_RUMBO, TRK_BATERIA)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
        [emp_id, cho_id, t.get('vehId'), lat, lng, velocidad, rumbo, bateria]
    )
    # Sin esto, CHOFERES.CHO_LAT_ACTUAL/CHO_LNG_ACTUAL nunca se actualizaba --
    # el mapa en vivo del cliente (tracking-cliente.html) y el optimizador de
    # rutas por lote (/api/ai/batch-optimize) leen la posicion desde ahi, no
    # de la tabla TRACKING (que es solo historial).
    try:
        execute("UPDATE CHOFERES SET CHO_LAT_ACTUAL=?, CHO_LNG_ACTUAL=? WHERE CHO_ID=? AND EMP_ID=?",
                [lat, lng, cho_id, emp_id])
    except Exception as e:
        app.logger.warning(f'CHO_LAT_ACTUAL update error: {str(e)}')
    room = f'emp_{emp_id}'
    payload = {
        'choId': cho_id,
        'nombre': t.get('nombre', ''),
        'apellido': t.get('apellido', ''),
        'lat': lat, 'lng': lng,
        'speed': velocidad, 'heading': rumbo, 'battery': bateria,
        'timestamp': datetime.now().isoformat()
    }
    socketio.emit('driver_location', payload, room=room)
    # Emitir tambien a la(s) sala(s) del pedido activo del chofer: asi el
    # tracking del destinatario (tracking-cliente.html) recibe el WS sin
    # depender solo del polling de 10s.
    try:
        activos = query(
            "SELECT PED_ID FROM PEDIDOS WHERE CHO_ID=? AND EMP_ID=? AND PED_ESTADO='EN_RUTA' LIMIT 5",
            [cho_id, emp_id]
        )
        for p in activos:
            socketio.emit('driver_location', payload, room=f"order_{p['PED_ID']}")
    except Exception:
        pass
    return jsonify({'success': True, 'message': 'Tracking registrado'})


@app.route('/api/tracking/live', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_live_tracking():
    """Get latest position of all active choferes for real-time map."""
    emp_id = get_emp_id()
    try:
        data = query(
            "SELECT t.CHO_ID, t.TRK_LATITUD, t.TRK_LONGITUD, t.TRK_VELOCIDAD, t.TRK_RUMBO, t.TRK_BATERIA, t.TRK_FECHA, "
            "c.CHO_NOMBRE, c.CHO_APELLIDO, c.CHO_TELEFONO "
            "FROM TRACKING t "
            "JOIN CHOFERES c ON t.CHO_ID = c.CHO_ID "
            "WHERE t.EMP_ID = ? "
            "AND t.TRK_FECHA = (SELECT MAX(T2.TRK_FECHA) FROM TRACKING T2 WHERE T2.CHO_ID = t.CHO_ID AND T2.EMP_ID = t.EMP_ID) "
            "ORDER BY t.TRK_FECHA DESC",
            [emp_id]
        )
        return jsonify({'success': True, 'data': data or []})
    except Exception as e:
        app.logger.warning(f'Live tracking error: {str(e)}')
        return jsonify({'success': True, 'data': []})


@app.route('/api/tracking/route/<int:cho_id>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_chofer_route(cho_id):
    """Get route history for a chofer (last 24 hours)."""
    emp_id = get_emp_id()
    try:
        data = query(
            "SELECT TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_FECHA "
            "FROM TRACKING WHERE CHO_ID=? AND EMP_ID=? "
            "AND TRK_FECHA >= NOW() - INTERVAL '24 hours' "
            "ORDER BY TRK_FECHA ASC",
            [cho_id, emp_id]
        )
        return jsonify({'success': True, 'data': data})
    except Exception:
        return jsonify({'success': True, 'data': []})


# ========================================
# MODULO: AUDITORIA
# ========================================
@app.route('/api/audit', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_audit():
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT * FROM AUDIT_LOG WHERE EMP_ID = ? ORDER BY AUD_FECHA DESC LIMIT 100', [emp_id])})


# ========================================
# MODULO: CFDI 4.0 (Facturacion)
# ========================================
# Rutas /api/cfdi/* en finanzas_bp.py (timbrado FacturAPI v2, cancelacion, XML/PDF).


@app.route('/api/cfdi/catalogos-sat', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def get_catalogos_sat():
    """Catalogos del SAT (regimen fiscal, uso de CFDI, formas y metodos de pago).

    El panel los pide de aqui para que las claves no se copien a mano en el HTML
    y se desincronicen de lo que valida el servidor al timbrar.
    """
    from sat_catalogos import REGIMENES_FISCALES, USOS_CFDI, FORMAS_PAGO, METODOS_PAGO
    return jsonify({'success': True, 'data': {
        'regimenes': REGIMENES_FISCALES,
        'usos_cfdi': USOS_CFDI,
        'formas_pago': FORMAS_PAGO,
        'metodos_pago': METODOS_PAGO,
    }})


# ========================================
# MODULO: PAGOS
# ========================================
@app.route('/api/pagos/metodos', methods=['GET'])
def get_pagos_metodos():
    return jsonify({'success': True, 'data': query("SELECT * FROM PAGOS_METODOS WHERE EMP_ID = ? AND PMT_ACTIVO = 'S'", [get_emp_id()])})


@app.route('/api/pagos/transacciones', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_pagos_transacciones():
    return jsonify({'success': True, 'data': query('SELECT * FROM PAGOS_TRANSACCIONES WHERE EMP_ID = ? ORDER BY TRP_FECHA_REGISTRO DESC LIMIT 50', [get_emp_id()])})


@app.route('/api/pagos/transacciones', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def create_pago_transaccion():
    emp_id = get_emp_id()
    p = request.json
    if not p:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    execute('''INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, PED_ID, FAC_ID, TRP_NUM_REFERENCIA,
        TRP_MONTO, TRP_MONEDA, TRP_METODO, TRP_ESTATUS)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            [emp_id, p.get('pedId'), p.get('facId'), p.get('numReferencia'),
             p.get('monto'), (p.get('moneda') or _moneda_emp(get_emp_id())), p.get('metodo'),
             p.get('estatus', 'PENDIENTE')])
    return jsonify({'success': True, 'message': 'Pago registrado'})


@app.route('/api/pagos/resumen', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_pagos_resumen():
    return jsonify({'success': True, 'data': query('''SELECT TRP_METODO, COUNT(*) as TOTAL, SUM(TRP_MONTO) as MONTO_TOTAL,
        SUM(CASE WHEN TRP_ESTATUS = 'PAGADO' THEN TRP_MONTO ELSE 0 END) as COBRADO,
        SUM(CASE WHEN TRP_ESTATUS = 'PENDIENTE' THEN TRP_MONTO ELSE 0 END) as PENDIENTE
        FROM PAGOS_TRANSACCIONES WHERE EMP_ID = ? GROUP BY TRP_METODO ORDER BY MONTO_TOTAL DESC''', [get_emp_id()])})


@app.route('/api/pagos/transacciones/<int:pag_id>', methods=['DELETE'])
@requiere_rol('admin', 'superadmin')
def delete_pago(pag_id):
    try:
        emp_id = get_emp_id()
        execute("DELETE FROM PAGOS_TRANSACCIONES WHERE TRP_ID = ? AND EMP_ID = ?", [pag_id, emp_id])
        log_audit('pago_deleted', f'pag_id={pag_id}')
        return jsonify({'success': True, 'message': 'Pago eliminado'})
    except Exception as e:
        return safe_error(e, 'delete_pago')


# /api/pagos/oxxo, /api/pagos/spei, /api/pedidos/<id>/pago/<metodo> y la conciliacion
# bancaria (/api/pagos/conciliacion/*) viven en finanzas_bp.py (Stripe PaymentIntents).


@app.route('/api/pagos/mercado-pago/webhook', methods=['POST'])
@limiter.limit("100 per minute")
def mp_webhook():
    """URL heredada del webhook de Mercado Pago: misma logica (firma +
    idempotencia + extension) que /api/billing/webhook/mercadopago."""
    return _mp_billing_webhook()


# ========================================
# MODULO: USUARIOS
# ========================================
@app.route('/api/usuarios', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_usuarios():
    emp_id = get_emp_id()
    return jsonify({'success': True, 'data': query('SELECT USU_ID, USU_EMP_ID, USU_USUARIO, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, USU_ACTIVO, USU_CREATED FROM USUARIOS WHERE USU_EMP_ID = ? ORDER BY USU_NOMBRE', [emp_id])})


@app.route('/api/usuarios/<int:usu_id>', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_usuario(usu_id):
    emp_id = get_emp_id()
    data = query('SELECT USU_ID, USU_EMP_ID, USU_USUARIO, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, USU_ACTIVO, USU_CREATED FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?', [usu_id, emp_id])
    return jsonify({'success': True, 'data': data[0] if data else None})


# Roles que un admin de tenant puede asignar. 'superadmin' (operador de la
# plataforma) solo lo asigna otro superadmin; nadie cambia su propio rol.
ROLES_ASIGNABLES_ADMIN = ('admin', 'operacion', 'chofer', 'cliente')
ROLES_VALIDOS = ROLES_ASIGNABLES_ADMIN + ('superadmin',)


def _validar_rol_asignable(rol):
    """(ok, error, status) para asignar `rol` siendo quien llama get_rol()."""
    if rol not in ROLES_VALIDOS:
        return False, f'Rol invalido. Usa uno de: {", ".join(ROLES_ASIGNABLES_ADMIN)}', 400
    if rol == 'superadmin' and get_rol() != 'superadmin':
        return False, 'Solo un superadmin puede asignar el rol superadmin', 403
    return True, None, 200


def _norm_activo(valor, default='S'):
    if valor is None or valor == '':
        return default
    if isinstance(valor, bool):
        return 'S' if valor else 'N'
    return 'N' if str(valor).strip().upper() in ('N', 'NO', '0', 'FALSE', 'INACTIVO') else 'S'


@app.route('/api/usuarios/<int:usu_id>', methods=['DELETE'])
@requiere_rol('admin', 'superadmin')
def delete_usuario(usu_id):
    from auth import bump_token_version
    emp_id = get_emp_id()
    try:
        rows = query("SELECT USU_ID, USU_ROL FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?", [usu_id, emp_id])
        if not rows:
            return jsonify({'success': False, 'error': 'Usuario no encontrado'}), 404
        if rows[0].get('USU_ROL') == 'superadmin' and get_rol() != 'superadmin':
            log_audit('usuario_delete_denied', f'usu_id={usu_id} rol=superadmin', 'USUARIOS', usu_id)
            return jsonify({'success': False, 'error': 'No autorizado'}), 403
        # Antes de borrar: sus tokens dejan de valer aunque la fila desaparezca.
        bump_token_version(usu_id)
        execute("DELETE FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?", [usu_id, emp_id])
        log_audit('usuario_deleted', f'usu_id={usu_id}', 'USUARIOS', usu_id)
        return jsonify({'success': True, 'message': 'Usuario eliminado'})
    except Exception as e:
        return safe_error(e, 'delete_usuario')


@app.route('/api/usuarios', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def create_usuario():
    emp_id = get_emp_id()
    u = request.get_json(silent=True)
    if not u:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    usuario = (u.get('usuario') or u.get('USU_USUARIO') or u.get('email', '') or '').strip()
    nombre = (u.get('nombre') or u.get('USU_NOMBRE') or '').strip()
    password = u.get('password', u.get('USU_PASS', ''))
    if not usuario or not nombre:
        return jsonify({'success': False, 'error': 'Usuario y nombre requeridos'}), 400
    if not password:
        return jsonify({'success': False, 'error': 'Password requerido'}), 400
    pwd_ok, pwd_err = validate_password_strength(password)
    if not pwd_ok:
        return jsonify({'success': False, 'error': pwd_err}), 400
    rol = (u.get('rol') or u.get('USU_ROL') or 'operacion').strip()
    ok, err, status = _validar_rol_asignable(rol)
    if not ok:
        log_audit('usuario_create_denied', f'usuario={usuario} rol={rol}', 'USUARIOS')
        return jsonify({'success': False, 'error': err}), status
    # Usuarios del panel (admin/operacion activos) cuentan contra el plan.
    if rol in ('admin', 'operacion') and _norm_activo(u.get('activo', u.get('USU_ACTIVO'))) == 'S':
        limite = _limite_plan('usuarios')
        if limite:
            return limite
    pass_hash = hash_password(password)
    try:
        from idiomas import normalizar as _norm_idioma
        execute(
            "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, "
            "USU_ACTIVO, USU_IDIOMA) VALUES (?,?,?,?,?,?,?,?,?)",
            [emp_id, usuario, pass_hash, nombre,
             u.get('email', u.get('USU_EMAIL', '')),
             _paises_mod.tel_empresa(emp_id, u.get('telefono', u.get('USU_TELEFONO', ''))),
             rol,
             _norm_activo(u.get('activo', u.get('USU_ACTIVO'))),
             _norm_idioma(u.get('idioma') or u.get('USU_IDIOMA'))]
        )
        log_audit('usuario_created', f'usuario={usuario} rol={rol}', 'USUARIOS')
        return jsonify({'success': True, 'message': 'Usuario creado'})
    except Exception as e:
        return safe_error(e, 'create_usuario')


@app.route('/api/usuarios/<int:usu_id>', methods=['PUT'])
@requiere_rol('admin', 'superadmin')
def update_usuario(usu_id):
    from auth import bump_token_version
    emp_id = get_emp_id()
    u = request.get_json(silent=True)
    if not u:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    try:
        rows = query(
            "SELECT USU_ID, USU_USUARIO, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, USU_ACTIVO "
            "FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?", [usu_id, emp_id])
    except Exception as e:
        return safe_error(e, 'update_usuario')
    if not rows:
        return jsonify({'success': False, 'error': 'Usuario no encontrado'}), 404
    actual = rows[0]
    es_propio = str(usu_id) == str(getattr(g, 'usu_id', ''))

    # Un admin de tenant no toca cuentas superadmin (ni su contrasena ni su rol).
    if actual.get('USU_ROL') == 'superadmin' and get_rol() != 'superadmin':
        log_audit('usuario_update_denied', f'usu_id={usu_id} rol=superadmin', 'USUARIOS', usu_id)
        return jsonify({'success': False, 'error': 'No autorizado'}), 403

    # Campos ausentes conservan su valor (antes caian a 'operacion'/'S' en silencio).
    def campo(clave, columna):
        if clave in u:
            return u.get(clave)
        if columna in u:
            return u.get(columna)
        return actual.get(columna)

    rol = (campo('rol', 'USU_ROL') or actual.get('USU_ROL') or 'operacion').strip()
    if rol != actual.get('USU_ROL'):
        if es_propio:
            log_audit('usuario_role_self_change_denied', f'usu_id={usu_id} rol={rol}', 'USUARIOS', usu_id)
            return jsonify({'success': False, 'error': 'No puedes cambiar tu propio rol'}), 403
        ok, err, status = _validar_rol_asignable(rol)
        if not ok:
            log_audit('usuario_role_change_denied', f'usu_id={usu_id} rol={rol}', 'USUARIOS', usu_id)
            return jsonify({'success': False, 'error': err}), status
    activo = _norm_activo(campo('activo', 'USU_ACTIVO'), actual.get('USU_ACTIVO') or 'S')
    usuario = (campo('usuario', 'USU_USUARIO') or '').strip() or actual.get('USU_USUARIO')
    nombre = (campo('nombre', 'USU_NOMBRE') or '').strip() or actual.get('USU_NOMBRE')
    email = campo('email', 'USU_EMAIL') or ''
    telefono = campo('telefono', 'USU_TELEFONO') or ''

    password = u.get('password', u.get('USU_PASS', ''))
    if password:
        pwd_ok, pwd_err = validate_password_strength(password)
        if not pwd_ok:
            return jsonify({'success': False, 'error': pwd_err}), 400
    try:
        if password:
            execute(
                "UPDATE USUARIOS SET USU_USUARIO=?, USU_PASS=?, USU_NOMBRE=?, USU_EMAIL=?, USU_TELEFONO=?, USU_ROL=?, USU_ACTIVO=? WHERE USU_ID=? AND USU_EMP_ID=?",
                [usuario, hash_password(password), nombre, email, telefono, rol, activo, usu_id, emp_id]
            )
        else:
            execute(
                "UPDATE USUARIOS SET USU_USUARIO=?, USU_NOMBRE=?, USU_EMAIL=?, USU_TELEFONO=?, USU_ROL=?, USU_ACTIVO=? WHERE USU_ID=? AND USU_EMP_ID=?",
                [usuario, nombre, email, telefono, rol, activo, usu_id, emp_id]
            )
        # Idioma: solo si lo mandaron (si no, se conserva el que tenia).
        from idiomas import normalizar as _norm_idioma
        nuevo_idioma = _norm_idioma(u.get('idioma') or u.get('USU_IDIOMA'))
        if nuevo_idioma:
            execute("UPDATE USUARIOS SET USU_IDIOMA=? WHERE USU_ID=? AND USU_EMP_ID=?", [nuevo_idioma, usu_id, emp_id])
    except Exception as e:
        return safe_error(e, 'update_usuario')

    cambios = []
    if rol != actual.get('USU_ROL'):
        cambios.append(f'rol {actual.get("USU_ROL")}->{rol}')
    if activo != (actual.get('USU_ACTIVO') or 'S'):
        cambios.append(f'activo {actual.get("USU_ACTIVO")}->{activo}')
    if password:
        cambios.append('password')
    if cambios:
        # Rol, estado o contrasena cambiaron: las sesiones viejas dejan de valer.
        bump_token_version(usu_id)
    log_audit('usuario_updated', f'usu_id={usu_id} ' + (', '.join(cambios) or 'datos'), 'USUARIOS', usu_id)
    return jsonify({'success': True, 'message': 'Usuario actualizado'})


@app.route('/api/usuarios/<int:usu_id>/unlock', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def unlock_usuario(usu_id):
    """Desbloquea una cuenta bloqueada por intentos fallidos."""
    emp_id = get_emp_id()
    try:
        execute(
            "UPDATE USUARIOS SET USU_FAILED_ATTEMPTS=0, USU_LOCKED_UNTIL=NULL, USU_LAST_FAILED_AT=NULL WHERE USU_ID=? AND USU_EMP_ID=?",
            [usu_id, emp_id]
        )
        rows = query("SELECT USU_USUARIO FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?", [usu_id, emp_id])
        if rows:
            import login_throttle
            login_throttle.clear_user(rows[0].get('USU_USUARIO'), emp_id)
        log_audit('usuario_unlocked', f'usu_id={usu_id}', 'USUARIOS', usu_id)
        return jsonify({'success': True, 'message': 'Cuenta desbloqueada'})
    except Exception as e:
        return safe_error(e, 'unlock_usuario')


@app.route('/api/usuarios/lock-status', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def lock_status():
    """Lista usuarios bloqueados en el tenant."""
    emp_id = get_emp_id()
    try:
        rows = query(
            "SELECT USU_ID, USU_USUARIO, USU_NOMBRE, USU_FAILED_ATTEMPTS, USU_LOCKED_UNTIL, USU_LAST_FAILED_AT "
            "FROM USUARIOS WHERE USU_EMP_ID=? AND (USU_FAILED_ATTEMPTS > 0 OR USU_LOCKED_UNTIL IS NOT NULL) "
            "ORDER BY USU_LAST_FAILED_AT DESC",
            [emp_id]
        )
        return jsonify({'success': True, 'data': rows})
    except Exception as e:
        return safe_error(e, 'get_lock_status')


# ========================================
# MODULO: WHITELABEL
# ========================================
@app.route('/api/whitelabel/<int:emp_id>', methods=['GET'])
def get_whitelabel(emp_id):
    data = query('''SELECT E.EMP_ID, E.EMP_NOMBRE,
        COALESCE(F.FISC_RFC, '') as RFC,
        COALESCE(F.FISC_RAZON_SOCIAL, '') as RAZON_SOCIAL
        FROM EMPRESAS E LEFT JOIN CFDI_EMPRESA_FISCAL F ON E.EMP_ID = F.EMP_ID WHERE E.EMP_ID = ?''', [emp_id])
    out = dict(data[0]) if data else {}
    # Marca guardada (logo, colores, nombre comercial, dominio): los paneles
    # la leen al cargar para aplicarla. Antes este GET no la devolvia.
    from paneles import branding_for, tenant_settings
    out['branding'] = branding_for(emp_id=emp_id)
    # Destino del CNAME para el dominio propio (la pantalla Marca lo muestra).
    out['cname_target'] = os.environ.get('CUSTOM_DOMAIN_CNAME_TARGET') or request.host.split(':')[0]
    out['tracking_mostrar_telefono_chofer'] = tenant_settings(emp_id).get('tracking_mostrar_telefono_chofer') is True
    return jsonify({'success': True, 'data': out})


def _sanitize_css(css):
    """Sanitize CSS input - remove dangerous properties."""
    if not css:
        return ''
    # Max 10KB
    css = css[:10240]
    # Remove script-related patterns
    import re
    dangerous = [
        r'expression\s*\(', r'javascript\s*:', r'@import',
        r'url\s*\(\s*["\']?\s*javascript', r'behavior\s*:',
        r'-moz-binding\s*:', r'url\s*\(\s*["\']?\s*data\s*:\s*text/html'
    ]
    for pattern in dangerous:
        css = re.sub(pattern, '', css, flags=re.IGNORECASE)
    return css


def _sanitize_js(js):
    """Sanitize JS input - block if contains dangerous patterns. Returns empty string if malicious."""
    if not js:
        return ''
    # Max 20KB
    js = js[:20480]
    import re
    # Block common XSS payloads
    dangerous = [
        r'document\s*\.\s*cookie', r'localStorage\s*\.', r'sessionStorage\s*\.',
        r'eval\s*\(', r'Function\s*\(', r'fetch\s*\(\s*["\']https?://',
        r'XMLHttpRequest', r'\.src\s*=.*javascript:', r'window\s*\.\s*location',
    ]
    for pattern in dangerous:
        if re.search(pattern, js, re.IGNORECASE):
            return ''  # Block entirely
    return js


def _sanitize_whitelabel(data):
    """Sanitize all whitelabel fields. Colores solo #hex, logo solo https:// o
    data:image, dominio solo un hostname: la marca se aplica en paginas
    publicas y correos, asi que no puede llevar CSS/HTML arbitrario."""
    from paneles import color_seguro, logo_seguro, dominio_seguro
    return {
        'nombre': str(data.get('nombre', ''))[:200],
        'logo_url': logo_seguro(data.get('logo_url', '')),
        'color_primary': color_seguro(data.get('color_primary'), '#4F46E5'),
        'color_secondary': color_seguro(data.get('color_secondary'), '#7C3AED'),
        'color_bg': color_seguro(data.get('color_bg'), '#F9FAFB'),
        'dominio': dominio_seguro(data.get('dominio', '')),
        'footer_text': str(data.get('footer_text', ''))[:500],
        'custom_css': _sanitize_css(data.get('custom_css', '')),
        'custom_js': _sanitize_js(data.get('custom_js', '')),
        'features': str(data.get('features', '{}'))[:1000],
    }


_TENANT_CONFIG_COLS = """
    EMP_ID INTEGER NOT NULL UNIQUE,
    TC_NOMBRE TEXT DEFAULT '',
    TC_LOGO_URL TEXT DEFAULT '',
    TC_COLOR_PRIMARY TEXT DEFAULT '#4F46E5',
    TC_COLOR_SECONDARY TEXT DEFAULT '#7C3AED',
    TC_COLOR_BG TEXT DEFAULT '#F9FAFB',
    TC_DOMINIO TEXT DEFAULT '',
    TC_FOOTER_TEXT TEXT DEFAULT '',
    TC_CUSTOM_CSS TEXT DEFAULT '',
    TC_CUSTOM_JS TEXT DEFAULT '',
    TC_FEATURES TEXT DEFAULT '{}',"""


def ensure_tenant_config_table():
    """TENANT_CONFIG (whitelabel + politicas del tenant en TC_FEATURES) en SQLite
    y Postgres, idempotente. Antes solo se creaba al guardar el whitelabel, asi que
    en una base nueva el chat de soporte (ai_real.tenant_policies) la leia sin que
    existiera."""
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql([
            "CREATE TABLE IF NOT EXISTS TENANT_CONFIG (TC_ID SERIAL PRIMARY KEY," + _TENANT_CONFIG_COLS + """
                TC_FECHA_REGISTRO TIMESTAMP DEFAULT NOW(),
                TC_FECHA_ACTUALIZACION TIMESTAMP DEFAULT NOW())""",
        ])
        return
    execute("CREATE TABLE IF NOT EXISTS TENANT_CONFIG (TC_ID INTEGER PRIMARY KEY AUTOINCREMENT," + _TENANT_CONFIG_COLS + """
        TC_FECHA_REGISTRO TEXT DEFAULT (datetime('now')),
        TC_FECHA_ACTUALIZACION TEXT DEFAULT (datetime('now')))""")


try:
    ensure_tenant_config_table()
except Exception as _tc_err:
    print(f'[DB] TENANT_CONFIG check skipped: {_tc_err}')


@app.route('/api/whitelabel/config', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def update_whitelabel():
    try:
        emp_id = get_emp_id()
        if not emp_id:
            return jsonify({'success': False, 'error': 'No autenticado'}), 401
        data = _sanitize_whitelabel(request.json or {})
        ensure_tenant_config_table()
        if data['dominio']:
            otro = query('SELECT EMP_ID FROM TENANT_CONFIG WHERE LOWER(TC_DOMINIO) = ? AND EMP_ID <> ?',
                         [data['dominio'], emp_id])
            if otro:
                return jsonify({'success': False, 'error': 'Ese dominio ya esta registrado por otra empresa'}), 409
        existing = query('SELECT TC_ID FROM TENANT_CONFIG WHERE EMP_ID = ?', [emp_id])
        fecha_actualizacion_sql = 'NOW()' if USE_POSTGRES else "datetime('now')"
        if existing:
            execute(f'''UPDATE TENANT_CONFIG SET
                TC_NOMBRE=?, TC_LOGO_URL=?, TC_COLOR_PRIMARY=?, TC_COLOR_SECONDARY=?,
                TC_COLOR_BG=?, TC_DOMINIO=?, TC_FOOTER_TEXT=?, TC_CUSTOM_CSS=?,
                TC_CUSTOM_JS=?, TC_FEATURES=?, TC_FECHA_ACTUALIZACION={fecha_actualizacion_sql}
                WHERE EMP_ID=?''',
                    [data['nombre'], data['logo_url'],
                     data['color_primary'], data['color_secondary'],
                     data['color_bg'], data['dominio'],
                     data['footer_text'], data['custom_css'],
                     data['custom_js'], data['features'], emp_id])
        else:
            execute('''INSERT INTO TENANT_CONFIG
                (EMP_ID, TC_NOMBRE, TC_LOGO_URL, TC_COLOR_PRIMARY, TC_COLOR_SECONDARY,
                 TC_COLOR_BG, TC_DOMINIO, TC_FOOTER_TEXT, TC_CUSTOM_CSS, TC_CUSTOM_JS, TC_FEATURES)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    [emp_id, data['nombre'], data['logo_url'],
                     data['color_primary'], data['color_secondary'],
                     data['color_bg'], data['dominio'],
                     data['footer_text'], data['custom_css'],
                     data['custom_js'], data['features']])
        return jsonify({'success': True, 'message': 'Whitelabel actualizado'})
    except Exception as e:
        return safe_error(e, 'update_whitelabel')


# ========================================
# MODULO: CONFIG OPERATIVA DEL TENANT
# ========================================
@app.route('/api/tenant/config', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_tenant_config():
    """Config operativa del tenant (panel-admin seccion Config)."""
    emp_id = get_emp_id()
    try:
        rows = query("SELECT SETTINGS_JSON FROM TENANT_SETTINGS WHERE EMP_ID=?", [emp_id])
        import json as _json
        cfg = _json.loads(rows[0]['SETTINGS_JSON']) if rows and rows[0].get('SETTINGS_JSON') else {}
    except Exception:
        cfg = {}
    return jsonify({'success': True, 'data': cfg})


@app.route('/api/tenant/config', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def save_tenant_config():
    """Guarda la config operativa del tenant (JSON) de forma atomica."""
    emp_id = get_emp_id()
    data = request.json or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'JSON object requerido'}), 400
    import json as _json
    try:
        execute('''CREATE TABLE IF NOT EXISTS TENANT_SETTINGS (
            EMP_ID INTEGER PRIMARY KEY,
            SETTINGS_JSON TEXT,
            UPDATED_AT TIMESTAMP
        )''')
        # Se fusiona con lo guardado: cada pantalla (Config, Notificaciones,
        # Politica de cancelacion, Marca) guarda solo sus claves sin borrar
        # las de las demas.
        try:
            prev = query("SELECT SETTINGS_JSON FROM TENANT_SETTINGS WHERE EMP_ID=?", [emp_id])
            merged = _json.loads(prev[0]['SETTINGS_JSON']) if prev and prev[0].get('SETTINGS_JSON') else {}
        except Exception:
            merged = {}
        merged.update(data)
        payload = _json.dumps(merged)
        if query("SELECT EMP_ID FROM TENANT_SETTINGS WHERE EMP_ID=?", [emp_id]):
            execute("UPDATE TENANT_SETTINGS SET SETTINGS_JSON=?, UPDATED_AT=NOW() WHERE EMP_ID=?",
                    [payload, emp_id])
        else:
            execute("INSERT INTO TENANT_SETTINGS (EMP_ID, SETTINGS_JSON, UPDATED_AT) VALUES (?, ?, NOW())",
                    [emp_id, payload])
        return jsonify({'success': True, 'message': 'Configuracion guardada'})
    except Exception as e:
        return safe_error(e, 'save_tenant_config')


# ========================================
# MODULO: EXPORTACION CSV/PDF
# ========================================
try:
    from export_service import export_service, EXPORT_CONFIGS
except Exception as _export_err:
    export_service = None
    EXPORT_CONFIGS = {}
    print(f'[WARN] Export service disabled: {_export_err}')


_EXPORT_OPERACION = ('pedidos', 'clientes', 'choferes', 'vehiculos')


def _marca_pdf(emp_id):
    """Nombre, logo y color de la empresa para sus reportes en PDF."""
    try:
        from paneles import branding_for
        b = branding_for(emp_id=emp_id) or {}
    except Exception:
        b = {}
    if not b.get('nombre'):
        try:
            fila = query('SELECT EMP_NOMBRE FROM EMPRESAS WHERE EMP_ID=?', [emp_id])
            b['nombre'] = fila[0]['EMP_NOMBRE'] if fila else ''
        except Exception:
            pass
    return b


@app.route('/api/export/<entity>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def export_entity(entity):
    if not export_service:
        return jsonify({'success': False, 'error': 'Export service not configured'}), 503
    # Operacion exporta datos operativos de su tenant; usuarios, pagos y
    # facturas siguen siendo solo del admin.
    if getattr(g, 'rol', None) == 'operacion' and entity not in _EXPORT_OPERACION:
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    emp_id = get_emp_id()
    fmt = (request.args.get('format', 'csv') or 'csv').lower()

    config = EXPORT_CONFIGS.get(entity)
    if not config:
        return jsonify({'success': False, 'error': f'Entidad {entity} no soportada'}), 400

    # Query data (con columna de tenant correcta: USUARIOS usa USU_EMP_ID)
    table_map = {
        'pedidos': ('PEDIDOS', 'EMP_ID'), 'clientes': ('CLIENTES_LM', 'EMP_ID'),
        'choferes': ('CHOFERES', 'EMP_ID'), 'vehiculos': ('VEHICULOS', 'EMP_ID'),
        'usuarios': ('USUARIOS', 'USU_EMP_ID'),
        'pagos': ('PAGOS_TRANSACCIONES', 'EMP_ID'), 'facturas': ('CFDI_FACTURAS', 'EMP_ID'),
        'rutas': ('V_COSTOS_RUTA', 'EMP_ID'),
    }
    mapped = table_map.get(entity)
    if not mapped:
        return jsonify({'success': False, 'error': f'Entidad {entity} no soportada'}), 400
    table, tenant_col = mapped

    # Filtros del generador de reportes: rango de fechas y estado.
    date_cols = {'pedidos': 'PED_FECHA_PEDIDO', 'rutas': 'PED_FECHA_PEDIDO', 'pagos': 'TRP_FECHA_REGISTRO',
                 'facturas': 'FAC_FECHA_EMISION'}
    where, params = [f'{tenant_col}=?'], [emp_id]
    desde, hasta = request.args.get('desde', ''), request.args.get('hasta', '')
    if entity in date_cols:
        if re.match(r'^\d{4}-\d{2}-\d{2}$', desde):
            where.append(f'{date_cols[entity]} >= ?')
            params.append(desde + ' 00:00:00')
        if re.match(r'^\d{4}-\d{2}-\d{2}$', hasta):
            where.append(f'{date_cols[entity]} <= ?')
            params.append(hasta + ' 23:59:59')
    estado_f = (request.args.get('estado') or '').strip().upper()
    if estado_f and entity in ('pedidos', 'rutas') and re.match(r'^[A-Z_]{2,30}$', estado_f):
        where.append('PED_ESTADO = ?')
        params.append(estado_f)

    try:
        data = query(f"SELECT * FROM {table} WHERE {' AND '.join(where)} ORDER BY 1 DESC LIMIT 5000", params)
    except Exception:
        # Fallback jamas sin filtro de tenant: exportar todo filtraria datos
        # de los demas tenants (fuga cross-tenant).
        data = []

    stamp = datetime.now().strftime("%Y%m%d")
    if fmt in ('xlsx', 'excel'):
        # Excel real (.xlsx) sin dependencias nuevas; antes el boton "Excel"
        # solo mostraba un toast.
        from paneles import to_xlsx
        result = {'success': True, 'content': to_xlsx(data, config['columns'], sheet=config.get('title', entity)),
                  'filename': f'{entity}_{stamp}.xlsx',
                  'content_type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
    elif fmt == 'pdf':
        if not data:
            return jsonify({'success': False, 'error': 'No hay datos para exportar'}), 404
        result = export_service.to_pdf(data, config['columns'], title=config['title'], marca=_marca_pdf(emp_id))
    elif not data:
        # CSV vacio pero valido (solo encabezados) en vez de un error 400.
        result = {'success': True, 'content': ','.join(config['columns'].keys()) + '\n',
                  'filename': f'{entity}_{stamp}.csv', 'content_type': 'text/csv'}
    else:
        result = export_service.to_csv(data, list(config['columns'].keys()),
                                       filename=f'{entity}_{stamp}.csv')

    if not result.get('success'):
        return jsonify({'success': False, 'error': result.get('error')}), 400
    return Response(
        result['content'],
        mimetype=result['content_type'],
        headers={'Content-Disposition': f'attachment; filename={result["filename"]}'}
    )


@app.route('/api/export/custom', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def export_custom():
    if not export_service:
        return jsonify({'success': False, 'error': 'Export service not configured'}), 503
    data = request.json or {}
    report_type = data.get('report_type', '')
    columns = data.get('columns', {})
    title = data.get('title', 'Reporte')
    fmt = data.get('format', 'csv')
    emp_id = get_emp_id()

    ALLOWED_REPORTS = {
        'pedidos_por_estado': "SELECT PED_ESTADO, COUNT(*) as TOTAL, SUM(PED_COSTO_TOTAL) as MONTO FROM PEDIDOS WHERE EMP_ID=? GROUP BY PED_ESTADO",
        'choferes_por_empresa': "SELECT C.CHO_NOMBRE, C.CHO_TELEFONO, C.CHO_ESTATUS FROM CHOFERES C WHERE C.EMP_ID=?",
        'pagos_por_metodo': "SELECT TRP_METODO, COUNT(*) as TOTAL, SUM(TRP_MONTO) as MONTO FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? GROUP BY TRP_METODO",
        'clientes_top': "SELECT PED_CLIENTE_NOMBRE, COUNT(*) as PEDIDOS, SUM(PED_COSTO_TOTAL) as GASTO FROM PEDIDOS WHERE EMP_ID=? GROUP BY PED_CLIENTE_NOMBRE ORDER BY GASTO DESC LIMIT 10",
        'ingresos_mensuales': "SELECT strftime('%Y-%m', PED_FECHA_PEDIDO) as MES, SUM(PED_COSTO_TOTAL) as INGRESOS, COUNT(*) as PEDIDOS FROM PEDIDOS WHERE EMP_ID=? GROUP BY MES ORDER BY MES DESC LIMIT 12",
    }

    if not report_type:
        return jsonify({'success': False, 'error': 'report_type requerido', 'available': list(ALLOWED_REPORTS.keys())}), 400

    sql_template = ALLOWED_REPORTS.get(report_type)
    if not sql_template:
        return jsonify({'success': False, 'error': f'Reporte no valido. Disponibles: {list(ALLOWED_REPORTS.keys())}'}), 400

    try:
        result_data = query(sql_template, [emp_id])
    except Exception as e:
        return safe_error(e, 'export_custom')

    if fmt == 'pdf':
        result = export_service.to_pdf(result_data, columns, title=title, marca=_marca_pdf(emp_id))
    else:
        result = export_service.to_csv(result_data, list(columns.keys()) if columns else None)

    if not result.get('success'):
        return jsonify({'success': False, 'error': result.get('error')}), 400
    return Response(
        result['content'],
        mimetype=result['content_type'],
        headers={'Content-Disposition': f'attachment; filename={result["filename"]}'}
    )


# ========================================
# MODULO: SaaS ADMIN
# ========================================
@app.route('/api/saas/tenants', methods=['GET'])
@requiere_superadmin
def get_saas_tenants():
    return jsonify({'success': True, 'data': query('''SELECT E.*,
        (SELECT COUNT(*) FROM PEDIDOS P WHERE P.EMP_ID = E.EMP_ID) as TOTAL_PEDIDOS,
        (SELECT COUNT(*) FROM CHOFERES C WHERE C.EMP_ID = E.EMP_ID) as TOTAL_CHOFERES,
        (SELECT COUNT(*) FROM CLIENTES_LM CL WHERE CL.EMP_ID = E.EMP_ID) as TOTAL_CLIENTES
        FROM EMPRESAS E ORDER BY E.EMP_ID''')})


@app.route('/api/saas/plan-usage/<int:emp_id>', methods=['GET'])
def get_plan_usage(emp_id):
    data = query('''SELECT E.EMP_ID, E.EMP_NOMBRE,
        (SELECT COUNT(*) FROM PEDIDOS P WHERE P.EMP_ID = E.EMP_ID AND P.PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '30 days') as PEDIDOS_MES,
        (SELECT COUNT(*) FROM CHOFERES C WHERE C.EMP_ID = E.EMP_ID) as CHOFERES,
        (SELECT COUNT(*) FROM CLIENTES_LM CL WHERE CL.EMP_ID = E.EMP_ID) as CLIENTES,
        (SELECT COUNT(*) FROM VEHICULOS V WHERE V.EMP_ID = E.EMP_ID) as VEHICULOS
        FROM EMPRESAS E WHERE E.EMP_ID = ?''', [emp_id])
    return jsonify({'success': True, 'data': data[0] if data else {}})


@app.route('/api/saas/health', methods=['GET'])
def saas_health():
    from datos_prueba import SIN_PRUEBA
    empresas = query(f'SELECT COUNT(*) as TOTAL FROM EMPRESAS WHERE {SIN_PRUEBA}')
    pedidos = query(f'SELECT COUNT(*) as TOTAL FROM PEDIDOS WHERE {SIN_PRUEBA}')
    return jsonify({'success': True, 'empresas_activas': empresas[0]['TOTAL'] if empresas else 0, 'pedidos_total': pedidos[0]['TOTAL'] if pedidos else 0})


@app.route('/api/saas/planes', methods=['GET'])
def get_saas_planes():
    return jsonify({'success': True, 'data': query("SELECT * FROM SAAS_PLANES WHERE PLAN_ACTIVO = 'S' ORDER BY PLAN_ORDEN")})


@app.route('/api/saas/planes/<int:plan_id>', methods=['GET'])
def get_saas_plan(plan_id):
    data = query('SELECT * FROM SAAS_PLANES WHERE PLAN_ID = ?', [plan_id])
    return jsonify({'success': True, 'data': data[0] if data else None})


@app.route('/api/saas/planes/<int:plan_id>', methods=['PUT'])
@requiere_superadmin
def update_saas_plan(plan_id):
    """Edita precio y limites de un plan (fuente unica de limites).
    max_choferes / max_pedidos_mes / max_usuarios = null -> ilimitado."""
    from saas_billing import actualizar_plan, get_plan_por_id
    antes = get_plan_por_id(plan_id)
    if not antes:
        return jsonify({'success': False, 'error': 'Plan no encontrado'}), 404
    data = request.get_json(silent=True) or {}
    try:
        plan = actualizar_plan(plan_id, data)
    except (ValueError, TypeError) as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    log_audit('saas_plan_updated', f'plan_id={plan_id} antes={antes} cambios={data}',
              tabla='SAAS_PLANES', registro_id=plan_id)
    return jsonify({'success': True, 'data': plan})


@app.route('/api/saas/suscripciones', methods=['GET'])
def get_suscripciones():
    # Las empresas de prueba no son ingresos: fuera de la lista.
    return jsonify({'success': True, 'data': query('''SELECT S.*, P.PLAN_NOMBRE, P.PLAN_PRECIO_MENSUAL, E.EMP_NOMBRE
        FROM SAAS_SUSCRIPCIONES S JOIN SAAS_PLANES P ON S.PLAN_ID = P.PLAN_ID JOIN EMPRESAS E ON S.EMP_ID = E.EMP_ID
        WHERE COALESCE(E.EMP_ES_PRUEBA, 'N') <> 'S'
        ORDER BY S.SUS_FECHA_REGISTRO DESC''')})


@app.route('/api/saas/suscripciones', methods=['POST'])
def create_suscripcion_manual():
    emp_id = get_emp_id()
    s = request.json
    from fechas import hoy as _hoy_negocio
    hoy = _hoy_negocio(emp_id)
    proximo = hoy + timedelta(days=30)
    execute("INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, SUS_FECHA_FIN, SUS_FECHA_PROXIMO_COBRO) VALUES (?, ?, 'TRIAL', ?, ?, ?)",
            [emp_id, s.get('planId'), hoy.isoformat(), proximo.isoformat(), proximo.isoformat()])
    return jsonify({'success': True, 'message': 'Suscripcion creada'})


@app.route('/api/saas/cobros', methods=['GET'])
def get_cobros():
    return jsonify({'success': True, 'data': query('''SELECT C.*, P.PLAN_NOMBRE, E.EMP_NOMBRE
        FROM SAAS_COBROS C JOIN SAAS_SUSCRIPCIONES S ON C.SUS_ID = S.SUS_ID
        JOIN SAAS_PLANES P ON S.PLAN_ID = P.PLAN_ID JOIN EMPRESAS E ON C.EMP_ID = E.EMP_ID
        WHERE COALESCE(E.EMP_ES_PRUEBA, 'N') <> 'S'
        ORDER BY C.COB_FECHA_COBRO DESC LIMIT 20''')})


@app.route('/api/saas/cobros/resumen', methods=['GET'])
def get_cobros_resumen():
    from datos_prueba import SIN_PRUEBA
    _venc_sql = (
        "COALESCE(SUM(CASE WHEN COB_ESTATUS='PENDIENTE' "
        "AND COB_FECHA_COBRO < CURRENT_DATE - INTERVAL '7 days' THEN COB_MONTO ELSE 0 END), 0)"
        if USE_POSTGRES else
        "COALESCE(SUM(CASE WHEN COB_ESTATUS='PENDIENTE' "
        "AND COB_FECHA_COBRO < date('now','-7 days') THEN COB_MONTO ELSE 0 END), 0)"
    )
    data = query(f'''SELECT
        COUNT(*) as TOTAL_COBROS,
        COALESCE(SUM(COB_MONTO), 0) as MONTO_TOTAL,
        COALESCE(SUM(CASE WHEN COB_ESTATUS IN ('PAGADO','COMPLETADO') THEN COB_MONTO ELSE 0 END), 0) as COBRADO,
        COALESCE(SUM(CASE WHEN COB_ESTATUS = 'PENDIENTE' THEN COB_MONTO ELSE 0 END), 0) as PENDIENTE,
        {_venc_sql} as VENCIDO
        FROM SAAS_COBROS WHERE {SIN_PRUEBA}''')
    return jsonify({'success': True, 'data': data[0] if data else {'TOTAL_COBROS': 0, 'MONTO_TOTAL': 0, 'COBRADO': 0, 'PENDIENTE': 0, 'VENCIDO': 0}})


@app.route('/api/saas/uso/<int:emp_id>', methods=['GET'])
def get_uso_recursos(emp_id):
    return jsonify({'success': True, 'data': query('SELECT * FROM SAAS_USO_RECURSOS WHERE EMP_ID = ? ORDER BY USR_FECHA DESC LIMIT 30', [emp_id])})


@app.route('/api/saas/uso', methods=['POST'])
def registrar_uso():
    emp_id = get_emp_id()
    u = request.json
    if not u:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    execute("INSERT INTO SAAS_USO_RECURSOS (EMP_ID, USR_PEDIDOS_CREADOS, USR_PEDIDOS_ENTREGADOS, USR_ENVIOS_SMS, USR_ENVIOS_EMAIL, USR_API_CALLS) VALUES (?, ?, ?, ?, ?, ?)",
            [emp_id, u.get('pedidosCreados', 0), u.get('pedidosEntregados', 0), u.get('enviosSms', 0), u.get('enviosEmail', 0), u.get('apiCalls', 0)])
    return jsonify({'success': True, 'message': 'Uso registrado'})


@app.route('/api/saas/dashboard-billing', methods=['GET'])
def get_billing_dashboard():
    from datos_prueba import SIN_PRUEBA
    empresas = query(f'SELECT COUNT(*) as TOTAL FROM EMPRESAS WHERE {SIN_PRUEBA}')
    suscripciones = query(f'SELECT SUS_ESTADO, COUNT(*) as TOTAL FROM SAAS_SUSCRIPCIONES WHERE {SIN_PRUEBA} '
                          'GROUP BY SUS_ESTADO')
    cobros = query(f'''SELECT SUM(COB_MONTO) as TOTAL,
        SUM(CASE WHEN COB_ESTATUS = 'PAGADO' THEN COB_MONTO ELSE 0 END) as COBRADO,
        SUM(CASE WHEN COB_ESTATUS = 'PENDIENTE' THEN COB_MONTO ELSE 0 END) as PENDIENTE
        FROM SAAS_COBROS WHERE {SIN_PRUEBA}''')
    uso_hoy = query("SELECT COALESCE(SUM(USR_PEDIDOS_CREADOS), 0) as PEDIDOS, COALESCE(SUM(USR_API_CALLS), 0) as API_CALLS FROM SAAS_USO_RECURSOS WHERE USR_FECHA = CURRENT_DATE AND " + SIN_PRUEBA)

    return jsonify({
        'success': True,
        'data': {
            'empresas_activas': empresas[0]['TOTAL'] if empresas else 0,
            'suscripciones': {s['SUS_ESTADO']: s['TOTAL'] for s in suscripciones},
            'cobros': cobros[0] if cobros else {},
            'uso_hoy': uso_hoy[0] if uso_hoy else {}
        }
    })


@app.route('/api/saas/global-stats', methods=['GET'])
def saas_global_stats():
    result = {
        'empresas_total': 0, 'empresas_activas': 0, 'pedidos_hoy': 0, 'pedidos_mes': 0,
        'choferes_total': 0, 'usuarios_total': 0, 'clientes_total': 0,
        'revenue_mes': 0, 'mrr': 0, 'pagos_pendientes': 0, 'pagos_pend_monto': 0,
        'sus_activas': 0, 'sus_trial': 0, 'sus_canceladas': 0,
    }

    def _col(fila, k):
        # PostgreSQL devuelve los alias en MAYUSCULAS y SQLite como se escribieron.
        return fila.get(k, fila.get(k.lower(), 0)) or 0

    # Las empresas de prueba (datos_prueba.py) no cuentan en ninguna metrica.
    from datos_prueba import SIN_PRUEBA as _SP
    try:
        r = query(f'SELECT COUNT(*) as total, COUNT(CASE WHEN EMP_ESTATUS=\'ACTIVA\' THEN 1 END) as activas FROM EMPRESAS WHERE {_SP}')
        if r:
            result['empresas_total'] = _col(r[0], 'TOTAL')
            result['empresas_activas'] = _col(r[0], 'ACTIVAS')
    except Exception:
        pass
    try:
        r = query(f"SELECT COUNT(*) as total FROM PEDIDOS WHERE PED_FECHA_PEDIDO >= CURRENT_DATE AND {_SP}")
        if r:
            result['pedidos_hoy'] = _col(r[0], 'TOTAL')
    except Exception:
        pass
    try:
        r = query(f"SELECT COUNT(*) as total FROM PEDIDOS WHERE PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '30 days' AND {_SP}")
        if r:
            result['pedidos_mes'] = _col(r[0], 'TOTAL')
    except Exception:
        pass
    try:
        r = query(f'SELECT COUNT(*) as total FROM CHOFERES WHERE {_SP}')
        if r:
            result['choferes_total'] = _col(r[0], 'TOTAL')
    except Exception:
        pass
    try:
        r = query("SELECT COUNT(*) as total FROM USUARIOS WHERE " + _SP.replace('EMP_ID NOT IN', 'USU_EMP_ID NOT IN', 1))
        if r:
            result['usuarios_total'] = _col(r[0], 'TOTAL')
    except Exception:
        pass
    try:
        r = query(f'SELECT COUNT(*) as total FROM CLIENTES_LM WHERE {_SP}')
        if r:
            result['clientes_total'] = _col(r[0], 'TOTAL')
    except Exception:
        pass
    try:
        r = query(f"SELECT COALESCE(SUM(COB_MONTO), 0) as total FROM SAAS_COBROS WHERE COB_FECHA_COBRO >= CURRENT_DATE - INTERVAL '30 days' AND {_SP}")
        if r:
            result['revenue_mes'] = float(_col(r[0], 'TOTAL') or 0)
    except Exception:
        pass
    try:
        r = query("SELECT COALESCE(SUM(P.PLAN_PRECIO_MENSUAL), 0) as total FROM SAAS_SUSCRIPCIONES S JOIN SAAS_PLANES P ON S.PLAN_ID = P.PLAN_ID WHERE S.SUS_ESTADO = 'ACTIVA' AND S." + _SP)
        if r:
            result['mrr'] = float(_col(r[0], 'TOTAL') or 0)
    except Exception:
        pass
    try:
        r = query(f"SELECT COUNT(*) as total, COALESCE(SUM(COB_MONTO), 0) as monto FROM SAAS_COBROS WHERE COB_ESTATUS = 'PENDIENTE' AND {_SP}")
        if r:
            result['pagos_pendientes'] = _col(r[0], 'TOTAL')
            result['pagos_pend_monto'] = float(_col(r[0], 'MONTO') or 0)
    except Exception:
        pass
    try:
        sus = query(f"SELECT SUS_ESTADO, COUNT(*) as total FROM SAAS_SUSCRIPCIONES WHERE {_SP} GROUP BY SUS_ESTADO")
        for s in (sus or []):
            key = str(_col(s, 'SUS_ESTADO') or '').lower()
            if key == 'activa':
                result['sus_activas'] = _col(s, 'TOTAL')
            elif key == 'trial':
                result['sus_trial'] = _col(s, 'TOTAL')
            elif key == 'cancelada':
                result['sus_canceladas'] = _col(s, 'TOTAL')
    except Exception:
        pass

    return jsonify({'success': True, 'data': result})


@app.route('/api/saas/tenants/<int:emp_id>', methods=['GET'])
def get_saas_tenant(emp_id):
    data = query('''SELECT E.*,
        (SELECT COUNT(*) FROM PEDIDOS P WHERE P.EMP_ID = E.EMP_ID) as TOTAL_PEDIDOS,
        (SELECT COUNT(*) FROM CHOFERES C WHERE C.EMP_ID = E.EMP_ID) as TOTAL_CHOFERES,
        (SELECT COUNT(*) FROM CLIENTES_LM CL WHERE CL.EMP_ID = E.EMP_ID) as TOTAL_CLIENTES,
        (SELECT COUNT(*) FROM VEHICULOS V WHERE V.EMP_ID = E.EMP_ID) as TOTAL_VEHICULOS,
        (SELECT COUNT(*) FROM USUARIOS U WHERE U.USU_EMP_ID = E.EMP_ID) as TOTAL_USUARIOS
        FROM EMPRESAS E WHERE E.EMP_ID = ?''', [emp_id])
    if not data:
        return jsonify({'success': False, 'error': 'Tenant no encontrado'}), 404

    tenant = data[0]
    tenant['suscripcion'] = query('''SELECT S.*, P.PLAN_NOMBRE, P.PLAN_PRECIO_MENSUAL
        FROM SAAS_SUSCRIPCIONES S JOIN SAAS_PLANES P ON S.PLAN_ID = P.PLAN_ID
        WHERE S.EMP_ID = ? AND S.SUS_ESTADO = 'ACTIVA' ORDER BY S.SUS_FECHA_INICIO DESC LIMIT 1''', [emp_id])
    tenant['suscripcion'] = tenant['suscripcion'][0] if tenant['suscripcion'] else None
    tenant['pagos_recientes'] = query('''SELECT * FROM SAAS_COBROS WHERE EMP_ID = ? ORDER BY COB_FECHA_COBRO DESC LIMIT 5''', [emp_id])
    tenant['usuarios'] = query('SELECT USU_ID, USU_USUARIO, USU_NOMBRE, USU_ROL, USU_ACTIVO FROM USUARIOS WHERE USU_EMP_ID = ?', [emp_id])
    tenant['uso_reciente'] = query('SELECT * FROM SAAS_USO_RECURSOS WHERE EMP_ID = ? ORDER BY USR_FECHA DESC LIMIT 7', [emp_id])

    return jsonify({'success': True, 'data': tenant})


@app.route('/api/saas/tenants', methods=['POST'])
@requiere_superadmin
def create_saas_tenant():
    data = request.json or {}
    nombre = data.get('nombre', '').strip()
    if not nombre:
        return jsonify({'success': False, 'error': 'Nombre requerido'})
    # El admin del tenant nace con contrasena fuerte (antes default admin123).
    admin_user = data.get('admin_user', 'admin')
    admin_pass = (data.get('admin_pass') or '').strip()
    pwd_ok, pwd_err = validate_password_strength(admin_pass)
    if not pwd_ok:
        return jsonify({'success': False, 'error': f'Contrasena del admin: {pwd_err}'}), 400

    # La da de alta el superadmin a mano: el correo queda verificado (si no, su
    # admin no podia entrar: "Email no verificado" y nunca le llegaba el enlace).
    from db import execute_returning
    emp_id = execute_returning(
        "INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_TELEFONO, EMP_ESTATUS, EMP_PLAN, EMP_EMAIL_VERIFIED) "
        "VALUES (?, ?, ?, ?, 'ACTIVA', ?, 'S') RETURNING EMP_ID",
        [nombre, data.get('rfc', ''), data.get('email', ''), data.get('telefono', ''), data.get('plan', 'STARTER')])
    if not emp_id:
        emp = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_NOMBRE = ? ORDER BY EMP_ID DESC LIMIT 1", [nombre])
        emp_id = emp[0]['EMP_ID'] if emp else 0

    if emp_id:
        pass_hash = hash_password(admin_pass)
        execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL) VALUES (?, ?, ?, ?, ?, 'admin')",
                [emp_id, admin_user, pass_hash, f'Admin {nombre}', data.get('email', '')])
        log_audit('tenant_created', f'emp_id={emp_id} admin={admin_user}', 'EMPRESAS', emp_id)

    return jsonify({'success': True, 'message': f'Tenant "{nombre}" creado', 'emp_id': emp_id})


@app.route('/api/saas/tenants/<int:emp_id>', methods=['PUT'])
@requiere_superadmin
def update_saas_tenant(emp_id):
    data = request.json or {}
    actual = query("SELECT EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_TELEFONO, EMP_ESTATUS, EMP_PLAN FROM EMPRESAS "
                   "WHERE EMP_ID=?", [emp_id])
    if not actual:
        return jsonify({'success': False, 'error': 'Empresa no encontrada'}), 404
    actual = actual[0]
    # Lo que no se manda se conserva (antes un PUT parcial borraba nombre, RFC,
    # correo y telefono, y dejaba la empresa en STARTER).
    campos = {'nombre': 'EMP_NOMBRE', 'rfc': 'EMP_RFC', 'email': 'EMP_EMAIL', 'telefono': 'EMP_TELEFONO',
              'estatus': 'EMP_ESTATUS', 'plan': 'EMP_PLAN'}
    nuevo = {col: (data[k] if k in data and data[k] is not None else actual.get(col)) for k, col in campos.items()}
    from saas_billing import get_plan as _get_plan, sync_limites_empresa
    plan_nuevo = _get_plan(str(nuevo['EMP_PLAN'] or 'STARTER').upper())
    if 'plan' in data and not plan_nuevo:
        return jsonify({'success': False, 'error': 'Plan desconocido: %s' % data.get('plan')}), 400
    if plan_nuevo:
        nuevo['EMP_PLAN'] = plan_nuevo['codigo']
    execute("UPDATE EMPRESAS SET EMP_NOMBRE=?, EMP_RFC=?, EMP_EMAIL=?, EMP_TELEFONO=?, EMP_ESTATUS=?, EMP_PLAN=? WHERE EMP_ID=?",
            [nuevo['EMP_NOMBRE'] or '', nuevo['EMP_RFC'] or '', nuevo['EMP_EMAIL'] or '', nuevo['EMP_TELEFONO'] or '',
             nuevo['EMP_ESTATUS'] or 'ACTIVA', nuevo['EMP_PLAN'] or 'STARTER', emp_id])
    if plan_nuevo and str(actual.get('EMP_PLAN') or '').upper() != plan_nuevo['codigo']:
        # El plan que manda es el de la suscripcion vigente: si solo cambiaba
        # EMP_PLAN, la empresa seguia con los limites del plan anterior.
        try:
            from saas_billing import sus_actual
            sus = sus_actual(emp_id)
            if sus and plan_nuevo.get('plan_id'):
                execute("UPDATE SAAS_SUSCRIPCIONES SET PLAN_ID=? WHERE SUS_ID=?", [plan_nuevo['plan_id'], sus['SUS_ID']])
        except Exception as e:
            print(f'[SAAS] cambio de plan en la suscripcion de {emp_id}: {e}')
        sync_limites_empresa(emp_id, plan_nuevo)
    try:
        from billing_service import invalidar_cache_licencia
        invalidar_cache_licencia(emp_id)
    except Exception:
        pass
    if (nuevo['EMP_ESTATUS'] or 'ACTIVA') != 'ACTIVA':
        # Tenant suspendido/baja: todas sus sesiones dejan de valer.
        from auth import bump_tenant_token_version
        bump_tenant_token_version(emp_id)
    log_audit('tenant_updated', f'emp_id={emp_id} estatus={nuevo["EMP_ESTATUS"]} plan={nuevo["EMP_PLAN"]}',
              'EMPRESAS', emp_id)
    return jsonify({'success': True, 'message': 'Tenant actualizado'})


@app.route('/api/saas/tenants/<int:emp_id>/suspend', methods=['POST'])
@requiere_superadmin
def suspend_saas_tenant(emp_id):
    from billing_service import suspender_licencia
    suspender_licencia(emp_id, 'manual_superadmin')
    log_audit('tenant_suspended', f'emp_id={emp_id}')
    return jsonify({'success': True, 'message': 'Tenant suspendido (licencia bloqueada en apps y panel)'})


@app.route('/api/saas/tenants/<int:emp_id>/activate', methods=['POST'])
@requiere_superadmin
def activate_saas_tenant(emp_id):
    from billing_service import activar_licencia
    activar_licencia(emp_id)
    log_audit('tenant_activated', f'emp_id={emp_id}')
    return jsonify({'success': True, 'message': 'Tenant activado'})


# ========================================
# DATOS DE PRUEBA Y "ENTRAR COMO" (solo superadmin)
# ========================================
PANEL_POR_ROL = {'admin': '/panel-admin.html', 'operacion': '/panel-operacion.html',
                 'chofer': '/panel-chofer.html', 'cliente': '/panel-cliente.html'}


@app.route('/api/saas/datos-prueba', methods=['GET', 'POST', 'DELETE'])
@requiere_superadmin
def saas_datos_prueba():
    """GET: empresas de prueba y sus usuarios. POST: las crea o las deja al dia
    (idempotente) y devuelve las contrasenas UNA vez. DELETE: las borra por completo."""
    import datos_prueba
    if request.method == 'GET':
        return jsonify({'success': True, 'data': datos_prueba.resumen()})
    if request.method == 'DELETE':
        res = datos_prueba.borrar()
        log_audit('datos_prueba_borrados', f'empresas={res.get("empresas", 0)}', 'EMPRESAS')
        if not res.get('empresas'):
            return jsonify({'success': True, 'data': res, 'message': 'No hay datos de prueba que borrar'})
        return jsonify({'success': True, 'data': res,
                        'message': f'Datos de prueba borrados: {res["empresas"]} empresas'})
    try:
        data = datos_prueba.crear()
    except Exception as e:
        return safe_error(e, 'datos_prueba_crear')
    nuevas = sum(1 for d in data if d.get('nueva'))
    log_audit('datos_prueba_creados', f'empresas={len(data)} nuevas={nuevas}', 'EMPRESAS')
    resp = jsonify({'success': True, 'data': data, 'nuevas': nuevas,
                    'message': f'Datos de prueba listos: {len(data)} empresas. Copia o descarga las contraseñas '
                               'ahora: no se volverán a mostrar'})
    # Las contrasenas van una sola vez: que ningun proxy ni navegador guarde la respuesta.
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def _int_o_none(valor):
    try:
        return int(valor) if valor not in (None, '') else None
    except (TypeError, ValueError):
        return None


@app.route('/api/saas/entrar-como', methods=['POST'])
@requiere_superadmin
def saas_entrar_como():
    """Abre la sesion de un usuario (admin, operador, chofer o cliente) sin su
    contrasena, para soporte y pruebas: token de 1 hora sin refresh, banner en
    pantalla, bitacora de quien entro como quien, y sin poder cambiar su
    contrasena ni su correo ni cerrar su cuenta. Solo en empresas de prueba,
    salvo SOPORTE_ENTRAR_COMO_TODAS=1."""
    from auth import generate_support_token, SOPORTE_TTL_SECONDS
    from datos_prueba import entrar_como_permitido
    data = request.get_json(silent=True) or {}
    usu_id, emp_id = _int_o_none(data.get('usu_id')), _int_o_none(data.get('emp_id'))
    base = ("SELECT U.USU_ID, U.USU_EMP_ID, U.USU_USUARIO, U.USU_NOMBRE, U.USU_ROL, U.USU_EMAIL, U.USU_ACTIVO, "
            "E.EMP_NOMBRE FROM USUARIOS U JOIN EMPRESAS E ON E.EMP_ID = U.USU_EMP_ID ")
    if usu_id:
        rows = query(base + "WHERE U.USU_ID=?", [usu_id])
    elif emp_id:
        rows = query(base + "WHERE U.USU_EMP_ID=? AND U.USU_ROL='admin' AND U.USU_ACTIVO='S' "
                            "ORDER BY U.USU_ID LIMIT 1", [emp_id])
        if not rows:
            return jsonify({'success': False, 'error': 'Esa empresa no tiene un administrador activo'}), 404
    else:
        return jsonify({'success': False, 'error': 'Indica el usuario o la empresa'}), 400
    if not rows:
        return jsonify({'success': False, 'error': 'Usuario no encontrado'}), 404
    u = rows[0]
    if u.get('USU_ROL') == 'superadmin':
        return jsonify({'success': False, 'error': 'No se puede entrar como otro superadmin'}), 403
    if str(u.get('USU_ACTIVO') or '').upper() != 'S':
        return jsonify({'success': False, 'error': 'El usuario está inactivo'}), 400
    destino = u['USU_EMP_ID']
    if not entrar_como_permitido(destino):
        log_audit('soporte_entrar_como_denegado', f'usu_id={u["USU_ID"]} emp_id={destino}', 'USUARIOS', u['USU_ID'])
        return jsonify({'success': False, 'code': 'SOPORTE_SOLO_PRUEBA',
                        'error': '"Entrar como" solo está permitido en empresas de prueba'}), 403
    token, payload = generate_support_token(u['USU_ID'], destino, u['USU_ROL'], u['USU_USUARIO'],
                                            g.usu_id, g.usuario, g.emp_id)
    detalle = (f'superadmin={g.usuario} entro como usuario={u["USU_USUARIO"]} (usu_id={u["USU_ID"]}, '
               f'rol={u["USU_ROL"]}) de emp_id={destino} hasta {datetime.fromtimestamp(payload["exp"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}')
    log_audit('soporte_entrar_como', detalle, 'USUARIOS', u['USU_ID'])
    try:
        # Tambien en la bitacora de la empresa en la que se entro.
        execute("INSERT INTO AUDIT_LOG (EMP_ID, AUD_USUARIO, AUD_ACCION, AUD_TABLA, AUD_REGISTRO_ID, AUD_DETALLE, "
                "AUD_IP) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [destino, f'{g.usuario} (superadmin)', 'soporte_entrar_como', 'USUARIOS', u['USU_ID'], detalle[:500],
                 request.remote_addr or '-'])
    except Exception as e:
        print(f'[AUDIT] entrar como: {e}')
    import idiomas as _idiomas
    idioma = _idiomas.idioma_usuario(u['USU_ID'], destino)
    try:
        from paises import config_empresa
        reg = config_empresa(destino)
    except Exception:
        reg = {'pais': 'MX', 'moneda': 'MXN', 'unidades': 'km'}
    resp = jsonify({
        'success': True, 'token': token, 'expires_in': SOPORTE_TTL_SECONDS,
        'expira': datetime.fromtimestamp(payload["exp"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        'panel': PANEL_POR_ROL.get(u['USU_ROL'], '/panel-operacion.html'),
        'idioma': idioma, 'dir': _idiomas.direccion(idioma),
        'soporte': {'por': g.usuario, 'como': u['USU_NOMBRE'] or u['USU_USUARIO']},
        'data': {'emp_id': destino, 'usuario': u['USU_USUARIO'], 'nombre': u['USU_NOMBRE'], 'rol': u['USU_ROL'],
                 'email': u.get('USU_EMAIL') or '', 'empresa': u.get('EMP_NOMBRE') or '', 'pais': reg['pais'],
                 'moneda': reg['moneda'], 'unidades': reg['unidades']},
    })
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/api/saas/licencias/monitor', methods=['GET'])
@requiere_superadmin
def saas_licencias_monitor():
    """Monitoreo global de licencias: estado, vencimientos, morosas y bloqueos."""
    from billing_service import monitor_licencias, suspender_licencias_vencidas
    try:
        suspendidas = suspender_licencias_vencidas()
    except Exception as e:
        print(f'[ERROR] barrido licencias: {e}')
        suspendidas = []
    data = monitor_licencias()
    data['suspendidas_automaticas'] = suspendidas
    return jsonify({'success': True, 'data': data})


@app.route('/api/saas/all-users', methods=['GET'])
def get_saas_all_users():
    return jsonify({'success': True, 'data': query('''SELECT U.USU_ID, U.USU_EMP_ID, U.USU_USUARIO, U.USU_NOMBRE,
        U.USU_EMAIL, U.USU_TELEFONO, U.USU_ROL, U.USU_ACTIVO, U.USU_CREATED, U.USU_UPDATED,
        E.EMP_NOMBRE, E.EMP_ES_PRUEBA
        FROM USUARIOS U JOIN EMPRESAS E ON U.USU_EMP_ID = E.EMP_ID
        ORDER BY U.USU_ID DESC''')})


@app.route('/api/saas/all-pedidos', methods=['GET'])
def get_saas_all_pedidos():
    return jsonify({'success': True, 'data': query('''SELECT P.*, E.EMP_NOMBRE
        FROM PEDIDOS P JOIN EMPRESAS E ON P.EMP_ID = E.EMP_ID
        ORDER BY P.PED_FECHA_PEDIDO DESC LIMIT 100''')})


@app.route('/api/saas/audit', methods=['GET'])
def get_saas_audit():
    return jsonify({'success': True, 'data': query('''SELECT A.*, E.EMP_NOMBRE
        FROM AUDIT_LOG A LEFT JOIN EMPRESAS E ON A.EMP_ID = E.EMP_ID
        ORDER BY A.AUD_FECHA DESC LIMIT 100''')})


@app.route('/api/saas/audit', methods=['POST'])
def create_saas_audit():
    emp_id = get_emp_id()
    a = request.json or {}
    execute("INSERT INTO AUDIT_LOG (EMP_ID, AUD_USUARIO, AUD_ACCION, AUD_TABLA, AUD_REGISTRO_ID, AUD_DETALLE, AUD_IP) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [emp_id, a.get('usuario', 'SYSTEM'), a.get('accion', ''), a.get('tabla', ''), a.get('registro_id', 0), a.get('detalle', ''), a.get('ip', '')])
    return jsonify({'success': True})


@app.route('/api/saas/revenue-chart', methods=['GET'])
def saas_revenue_chart():
    try:
        data = query('''SELECT
            TO_CHAR(COB_FECHA_COBRO, 'YYYY-MM') as mes,
            SUM(COB_MONTO) as total,
            SUM(CASE WHEN COB_ESTATUS = 'PAGADO' THEN COB_MONTO ELSE 0 END) as cobrado
            FROM SAAS_COBROS
            WHERE COB_FECHA_COBRO >= CURRENT_DATE - INTERVAL '12 months'
            AND EMP_ID NOT IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')
            GROUP BY TO_CHAR(COB_FECHA_COBRO, 'YYYY-MM')
            ORDER BY mes''')
    except Exception:
        data = []
    # En Postgres las claves llegan en MAYUSCULAS (MES/TOTAL/COBRADO) y el
    # panel lee minusculas: se normaliza igual que /api/pedidos/estadisticas.
    data = [{str(k).lower(): v for k, v in r.items()} for r in (data or [])]
    return jsonify({'success': True, 'data': data})


@app.route('/api/saas/tenants-chart', methods=['GET'])
def saas_tenants_chart():
    try:
        data = query('''SELECT
            PLAN_ID, COUNT(*) as total
            FROM SAAS_SUSCRIPCIONES
            WHERE SUS_ESTADO IN ('ACTIVA', 'TRIAL')
            AND EMP_ID NOT IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')
            GROUP BY PLAN_ID''')
    except Exception:
        data = []
    data = [{str(k).lower(): v for k, v in r.items()} for r in (data or [])]
    return jsonify({'success': True, 'data': data})


@app.route('/api/saas/config', methods=['GET'])
def get_saas_config():
    defaults = {
        'platform_name': 'Last Mile Delivery SaaS',
        'currency': 'MXN',
        'timezone': 'America/Mexico_City',
        'trial_days': 14,
        'max_free_tenants': 3,
        'maintenance_mode': False,
        'rate_limit': 300,
    }
    try:
        rows = query('SELECT CONFIG_KEY, CONFIG_VALUE FROM SAAS_CONFIG')
        db_config = {r['CONFIG_KEY']: r['CONFIG_VALUE'] for r in rows}
        for k, v in defaults.items():
            raw = db_config.get(k)
            if raw is not None:
                if isinstance(v, bool):
                    defaults[k] = raw.lower() in ('true', '1', 'yes')
                elif isinstance(v, int):
                    try:
                        defaults[k] = int(raw)
                    except Exception:
                        pass
                else:
                    defaults[k] = raw
    except Exception as e:
        print(f'[SAAS] Config read fallback: {e}')
    return jsonify({'success': True, 'data': defaults})


@app.route('/api/saas/config', methods=['POST'])
@requiere_superadmin
def save_saas_config():
    """Save SaaS platform config (maintenance mode, limits, etc.)."""
    data = request.get_json(force=True, silent=True) or {}
    if not data:
        return jsonify({'error': 'No data provided'}), 400
    from db import run_setup_sql
    try:
        for key, value in data.items():
            run_setup_sql([
                f"""INSERT INTO SAAS_CONFIG (CONFIG_KEY, CONFIG_VALUE, UPDATED_AT)
                    VALUES ('{key}', '{str(value)}', NOW())
                    ON CONFLICT (CONFIG_KEY)
                    DO UPDATE SET CONFIG_VALUE = EXCLUDED.CONFIG_VALUE, UPDATED_AT = NOW()"""
            ])
        print(f'[SAAS] Config saved: {json.dumps(data, default=str)[:200]}')
        return jsonify({'success': True, 'message': 'Configuracion guardada'})
    except Exception as e:
        print(f'[SAAS] Config save error: {e}')
        return safe_error(e, 'save_saas_config')


# ========================================
# MODULO: NOTIFICACIONES
# ========================================
@app.route('/api/notif/push', methods=['GET'])
def get_notif_push():
    return jsonify({'success': True, 'data': query('SELECT * FROM NOTIF_PUSH WHERE EMP_ID = ? ORDER BY NPUSH_FECHA_REGISTRO DESC LIMIT 20', [get_emp_id()])})


@app.route('/api/notif/push', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def send_notif_push():
    emp_id = get_emp_id()
    n = request.json
    if not n:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    execute("INSERT INTO NOTIF_PUSH (EMP_ID, USR_ID, CHO_ID, NPUSH_TIPO, NPUSH_TITULO, NPUSH_CUERPO, NPUSH_DATA) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [emp_id, n.get('usrId'), n.get('choId'), n.get('tipo'), n.get('titulo'), n.get('cuerpo'), n.get('data', '{}')])
    return jsonify({'success': True, 'message': 'Notificacion enviada'})


@app.route('/api/notif/dispositivos', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def register_device():
    emp_id = get_emp_id()
    d = request.json
    if not d:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    execute("INSERT INTO NOTIF_DISPOSITIVOS (EMP_ID, USR_ID, CHO_ID, DISP_TOKEN, DISP_PLATAFORMA) VALUES (?, ?, ?, ?, ?)",
            [emp_id, d.get('usrId'), d.get('choId'), d.get('token'), d.get('plataforma', 'WEB')])
    return jsonify({'success': True, 'message': 'Dispositivo registrado'})


@app.route('/api/notif/stats', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_notif_stats():
    return jsonify({'success': True, 'data': query('''SELECT NPUSH_TIPO, COUNT(*) as TOTAL,
        SUM(CASE WHEN NPUSH_ENVIADO = 'S' THEN 1 ELSE 0 END) as ENVIADOS,
        SUM(CASE WHEN NPUSH_LEIDO = 'S' THEN 1 ELSE 0 END) as LEIDOS
        FROM NOTIF_PUSH WHERE EMP_ID = ? GROUP BY NPUSH_TIPO''', [get_emp_id()])})


# ========================================
# MODULO: EMAIL / SMS
# ========================================
@app.route('/api/email/enviados', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_emails():
    return jsonify({'success': True, 'data': query('SELECT * FROM EMAIL_ENVIADOS WHERE EMP_ID = ? ORDER BY EMAIL_FECHA_REGISTRO DESC LIMIT 20', [get_emp_id()])})


@app.route('/api/email/enviar', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def send_email():
    emp_id = get_emp_id()
    e = request.json
    if not e:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    execute("INSERT INTO EMAIL_ENVIADOS (EMP_ID, PED_ID, EMAIL_DESTINATARIO, EMAIL_ASUNTO, EMAIL_TIPO, EMAIL_BODY_HTML, EMAIL_ENVIADO) VALUES (?, ?, ?, ?, ?, ?, 'S')",
            [emp_id, e.get('pedId'), e.get('destinatario'), e.get('asunto'), e.get('tipo'), e.get('bodyHtml')])
    return jsonify({'success': True, 'message': 'Email enviado'})


@app.route('/api/email/stats', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_email_stats():
    return jsonify({'success': True, 'data': query('''SELECT EMAIL_TIPO, COUNT(*) as TOTAL,
        SUM(CASE WHEN EMAIL_ENVIADO = 'S' THEN 1 ELSE 0 END) as ENVIADOS
        FROM EMAIL_ENVIADOS WHERE EMP_ID = ? GROUP BY EMAIL_TIPO''', [get_emp_id()])})


@app.route('/api/sms/enviados', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_sms():
    return jsonify({'success': True, 'data': query('SELECT * FROM SMS_ENVIADOS WHERE EMP_ID = ? ORDER BY SMS_FECHA_REGISTRO DESC LIMIT 20', [get_emp_id()])})


@app.route('/api/sms/enviar', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def send_sms():
    emp_id = get_emp_id()
    s = request.json
    if not s:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    execute("INSERT INTO SMS_ENVIADOS (EMP_ID, PED_ID, SMS_TELEFONO, SMS_MENSAJE, SMS_PLATAFORMA, SMS_ENVIADO) VALUES (?, ?, ?, ?, ?, 'S')",
            [emp_id, s.get('pedId'), s.get('telefono'), s.get('mensaje'), s.get('plataforma', 'SMS')])
    return jsonify({'success': True, 'message': 'SMS enviado'})


@app.route('/api/sms/stats', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_sms_stats():
    return jsonify({'success': True, 'data': query('''SELECT SMS_PLATAFORMA, COUNT(*) as TOTAL,
        SUM(SMS_COSTO) as COSTO_TOTAL
        FROM SMS_ENVIADOS WHERE EMP_ID = ? GROUP BY SMS_PLATAFORMA''', [get_emp_id()])})


# ========================================
# MODULO: REPORTES
# ========================================
@app.route('/api/reportes', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_reportes():
    return jsonify({'success': True, 'data': query('SELECT * FROM REPORTES_GENERADOS WHERE EMP_ID = ? ORDER BY RPT_FECHA_GENERACION DESC LIMIT 20', [get_emp_id()])})


@app.route('/api/reportes/generar', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def generar_reporte():
    emp_id = get_emp_id()
    r = request.json
    tipo = r.get('tipo', 'ENTREGAS')
    execute("INSERT INTO REPORTES_GENERADOS (EMP_ID, RPT_TIPO, RPT_NOMBRE, RPT_PARAMETROS, RPT_GENERADO_POR) VALUES (?, ?, ?, ?, ?)",
            [emp_id, tipo, f'Reporte {tipo}', r.get('parametros', '{}'), r.get('usuario', 'ADMIN')])
    return jsonify({'success': True, 'message': f'Reporte {tipo} generado'})


@app.route('/api/reportes/entregas', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def reporte_entregas():
    # Rango de fechas del filtro de Reportes (antes se ignoraba y siempre
    # traia los ultimos 50 pedidos).
    where, params = ['P.EMP_ID = ?'], [get_emp_id()]
    desde, hasta = request.args.get('desde', ''), request.args.get('hasta', '')
    if re.match(r'^\d{4}-\d{2}-\d{2}$', desde):
        where.append('P.PED_FECHA_PEDIDO >= ?')
        params.append(desde + ' 00:00:00')
    if re.match(r'^\d{4}-\d{2}-\d{2}$', hasta):
        where.append('P.PED_FECHA_PEDIDO <= ?')
        params.append(hasta + ' 23:59:59')
    limite = 2000 if (desde or hasta) else 50
    return jsonify({'success': True, 'data': query(f'''SELECT P.PED_NUMERO, P.PED_CLIENTE_NOMBRE, P.PED_DESTINO_DIR, P.PED_DESTINO_COL,
        P.PED_BULTOS, P.PED_COSTO_TOTAL, P.PED_ESTADO, P.PED_FECHA_PEDIDO,
        C.CHO_NOMBRE, C.CHO_APELLIDO, V.VEH_UNIDAD
        FROM PEDIDOS P LEFT JOIN CHOFERES C ON P.CHO_ID = C.CHO_ID AND C.EMP_ID = P.EMP_ID
        LEFT JOIN VEHICULOS V ON P.VEH_ID = V.VEH_ID AND V.EMP_ID = P.EMP_ID
        WHERE {' AND '.join(where)} ORDER BY P.PED_FECHA_PEDIDO DESC LIMIT {limite}''', params)})


@app.route('/api/reportes/rendimiento-choferes', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def reporte_rendimiento():
    from paneles import enriquecer_rendimiento
    emp_id = get_emp_id()
    data = query('SELECT * FROM V_RENDIMIENTO_CHOFERES WHERE EMP_ID = ? ORDER BY TASA_EXITO DESC', [emp_id])
    return jsonify({'success': True, 'data': enriquecer_rendimiento(data, emp_id)})


@app.route('/api/reportes/costos-rutas', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def reporte_costos():
    return jsonify({'success': True, 'data': query('SELECT * FROM V_COSTOS_RUTA WHERE EMP_ID = ? ORDER BY PED_COSTO_TOTAL DESC', [get_emp_id()])})


# ========================================
# MODULO: APP CLIENTE (Tracking)
# ========================================
def _cliente_final_tracking_data(cliente_final_row):
    """Arma la respuesta rica que espera tracking-cliente.html: posicion en
    vivo del chofer (UBICACION_ACTUAL, leida de CHOFERES.CHO_LAT_ACTUAL/LNG,
    la que ahora si actualiza POST /api/tracking) y coordenadas del destino.
    Antes de este fix el endpoint solo devolvia texto/estado -- el mapa
    Leaflet de la pagina de tracking siempre quedaba con el pin por defecto
    porque estos campos nunca llegaban."""
    ped_id = cliente_final_row['PED_ID']
    emp_id = cliente_final_row['EMP_ID']
    rows = query('''SELECT P.PED_NUMERO, P.PED_ESTADO, P.PED_DESTINO_DIR, P.PED_DESTINO_COL, P.PED_DESTINO_CIUDAD,
        P.PED_BULTOS, P.PED_PESO_KG, P.PED_FECHA_PEDIDO, P.CHOFER_ASIGNADO, P.UNIDAD_ASIGNADA,
        P.PED_DESTINO_LAT, P.PED_DESTINO_LON, P.PED_REFERENCIA, P.PED_FECHA_ENTREGA_EST,
        P.PED_FECHA_ENTREGA_REAL,
        C.CHO_NOMBRE, C.CHO_APELLIDO, C.CHO_TELEFONO, C.CHO_LAT_ACTUAL, C.CHO_LNG_ACTUAL
        FROM PEDIDOS P LEFT JOIN CHOFERES C ON P.CHO_ID = C.CHO_ID AND C.EMP_ID = P.EMP_ID
        WHERE P.PED_ID = ? AND P.EMP_ID = ?''', [ped_id, emp_id])
    if not rows:
        return None
    data = dict(rows[0])
    data['PED_ID'] = ped_id
    # Solo lo que la pagina publica necesita: nada de telefono/email del
    # destinatario (la busqueda por numero de pedido es publica).
    data['CLIF_NOMBRE'] = cliente_final_row.get('CLIF_NOMBRE')
    lat, lng = data.pop('CHO_LAT_ACTUAL', None), data.pop('CHO_LNG_ACTUAL', None)
    if lat and lng:
        data['UBICACION_ACTUAL'] = f'{lat},{lng}'
    data['PED_DESTINO_LNG'] = data.get('PED_DESTINO_LON')
    data['PED_PESO'] = data.get('PED_PESO_KG')
    data['PED_REF_CLIENTE'] = data.get('PED_REFERENCIA')
    data['ETA_ENTREGA'] = data.get('PED_FECHA_ENTREGA_EST')
    # Telefono del chofer solo si el tenant lo permite (Config > tracking
    # publico); por defecto no se expone.
    from paneles import tenant_settings, branding_for
    tel = data.pop('CHO_TELEFONO', None)
    if tel and tenant_settings(emp_id).get('tracking_mostrar_telefono_chofer') is True:
        data['CHO_TELEFONO'] = tel
    data['BRANDING'] = branding_for(emp_id=emp_id)
    return data


@app.route('/api/cliente-final/<token>', methods=['GET'])
def get_cliente_tracking(token):
    from tracking_tokens import order_for_token
    found = order_for_token(token)
    if not found:
        return jsonify({'success': False, 'error': 'Token no encontrado'}), 404
    data = _cliente_final_tracking_data(found[2])
    if not data:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    return jsonify({'success': True, 'data': data})


@app.route('/api/cliente-final/buscar', methods=['GET'])
def get_cliente_tracking_por_pedido():
    """Busqueda publica por numero de pedido (tracking-cliente.html). Solo
    encuentra pedidos que YA tienen un link de tracking generado
    (CLIENTE_FINAL) -- evita exponer cualquier PED_NUMERO del sistema por
    fuerza bruta a alguien que no recibio ese numero del negocio."""
    numero = (request.args.get('pedido') or '').strip()
    if not numero:
        return jsonify({'success': False, 'error': 'pedido requerido'}), 400
    cf = query('''SELECT CF.* FROM CLIENTE_FINAL CF JOIN PEDIDOS P ON CF.PED_ID = P.PED_ID AND CF.EMP_ID = P.EMP_ID
                  WHERE P.PED_NUMERO = ? ORDER BY CF.CLIF_ID DESC LIMIT 1''', [numero])
    if not cf:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    data = _cliente_final_tracking_data(cf[0])
    if not data:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    return jsonify({'success': True, 'data': data})


@app.route('/api/cliente-final/<token>/timeline', methods=['GET'])
def get_cliente_timeline(token):
    """Linea de tiempo publica del pedido del token: por PED_ID **y** EMP_ID
    del registro (antes leia el pedido solo por PED_ID)."""
    from tracking_tokens import order_for_token
    found = order_for_token(token)
    if not found:
        return jsonify({'success': False, 'error': 'Token invalido'}), 404
    ped_id, emp_id, _ = found

    timeline = []
    p = query('SELECT PED_FECHA_PEDIDO FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [ped_id, emp_id])
    if p:
        timeline.append({'estado': 'Creado', 'fecha': str(p[0].get('PED_FECHA_PEDIDO', '')), 'icono': 'package'})
    hist = query('SELECT H.HIS_ESTADO, H.HIS_FECHA FROM PEDIDO_HISTORIAL H JOIN PEDIDOS P ON P.PED_ID = H.PED_ID '
                 'WHERE H.PED_ID = ? AND P.EMP_ID = ? ORDER BY H.HIS_FECHA DESC', [ped_id, emp_id])
    for h in hist:
        # Sin HIS_USUARIO: es el usuario interno del staff, no un dato para el publico.
        timeline.append({'estado': h.get('HIS_ESTADO', ''), 'fecha': str(h.get('HIS_FECHA', ''))})

    return jsonify({'success': True, 'data': timeline})


@app.route('/api/cliente-final', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def create_cliente_final():
    """Genera (o reutiliza) el link de seguimiento publico de un pedido DEL
    TENANT para el destinatario final (antes cualquier rol, con cualquier pedId,
    incluso de otra empresa)."""
    from tracking_tokens import ensure_tracking_token
    import secrets
    emp_id = get_emp_id()
    c = request.get_json(silent=True) or {}
    try:
        ped_id = int(c.get('pedId'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'pedId requerido'}), 400
    ped = query("SELECT PED_ID, PED_NUMERO, CLI_ID, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO, PED_CLIENTE_EMAIL "
                "FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not ped:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    ped = ped[0]
    if c.get('regenerar') or c.get('nombre') or c.get('telefono') or c.get('email'):
        token = secrets.token_hex(32)
        execute("INSERT INTO CLIENTE_FINAL (EMP_ID, PED_ID, CLIF_NOMBRE, CLIF_TELEFONO, CLIF_EMAIL, CLIF_TOKEN_TRACKING) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [emp_id, ped_id, c.get('nombre') or ped.get('PED_CLIENTE_NOMBRE'),
                 c.get('telefono') or ped.get('PED_CLIENTE_TELEFONO'),
                 c.get('email') or ped.get('PED_CLIENTE_EMAIL'), token])
    else:
        token = ensure_tracking_token(emp_id, ped_id)  # reutiliza el vigente o lo crea
    log_audit('tracking_link_created', f'ped_id={ped_id}', 'CLIENTE_FINAL', ped_id)
    base_url = os.environ.get('BASE_URL', request.host_url.rstrip('/'))
    # La pagina abre en el idioma del destinatario (el mismo de sus avisos), no
    # en el del navegador de quien abre el enlace.
    from notification_service import idioma_destinatario
    lang = idioma_destinatario(ped, ped.get('CLI_ID'), emp_id)
    url = f'{base_url}/tracking?token={token}&lang={lang}'
    return jsonify({'success': True, 'token': token, 'tracking_url': url, 'url': url, 'pedido': ped.get('PED_NUMERO'),
                    'message': 'Tracking link generado'})


# ========================================
# PEDIDOS DELETE
# ========================================
@app.route('/api/pedidos/<int:ped_id>', methods=['DELETE'])
@requiere_rol('admin', 'operacion', 'superadmin')
def delete_pedido(ped_id):
    try:
        emp_id = get_emp_id()
        execute("UPDATE PEDIDOS SET PED_ESTADO='ELIMINADO' WHERE PED_ID = ? AND EMP_ID = ?", [ped_id, emp_id])
        execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO) VALUES (?, 'ELIMINADO', 'SYSTEM')", [ped_id])
        log_audit('pedido_soft_deleted', f'ped_id={ped_id}')
        return jsonify({'success': True, 'message': 'Pedido eliminado'})
    except Exception as e:
        return safe_error(e, 'delete_pedido')


# ========================================
# MODULO: BILLING / SUSCRIPCIONES
# ========================================
from payment_service import stripe_service, mp_service, get_billing_stats


# ========================================
# MODULO: NOTIFICACIONES
# ========================================
try:
    from notification_service import notification_service
except Exception as _notif_err:
    notification_service = None
    print(f'[WARN] Notification service disabled: {_notif_err}')


try:
    from ai_endpoints import ai_bp
    app.register_blueprint(ai_bp)
except Exception as _ai_err:
    print(f'[WARN] AI endpoints disabled: {_ai_err}')


# Envios MANUALES de notificaciones (no los automaticos de cambio de estado):
# destinatarios acotados a contactos del tenant, auditoria y cupo diario.
_NOTIF_MANUAL_ACTIONS = ('notif_send', 'notif_custom', 'notif_test', 'whatsapp_send')


def _notif_daily_limit():
    try:
        return max(1, int(os.environ.get('NOTIF_DAILY_LIMIT_PER_TENANT', '500')))
    except ValueError:
        return 500


def _notif_sent_today(emp_id):
    hoy = datetime.utcnow().strftime('%Y-%m-%d')
    rows = query("SELECT COUNT(*) AS N FROM AUDIT_LOG WHERE EMP_ID = ? AND AUD_FECHA >= ? AND AUD_ACCION IN ("
                 + ','.join('?' * len(_NOTIF_MANUAL_ACTIONS)) + ")", [emp_id, hoy] + list(_NOTIF_MANUAL_ACTIONS))
    return int(rows[0].get('N') or 0) if rows else 0


def _notif_quota_error(emp_id):
    limit = _notif_daily_limit()
    if _notif_sent_today(emp_id) >= limit:
        return jsonify({'success': False, 'error': f'Cupo diario de envios manuales alcanzado ({limit}). Intenta manana.'}), 429
    return None


def _phone_key(p):
    d = re.sub(r'\D', '', str(p or ''))
    return d[-10:] if len(d) >= 10 else None


def _tenant_contact_ok(emp_id, email=None, phone=None):
    """True si el correo/telefono pertenece a un contacto del tenant: usuarios,
    choferes, clientes, destinatarios de tracking o clientes de sus pedidos."""
    if email:
        e = str(email).strip().lower()
        sources = [
            ("SELECT 1 AS X FROM USUARIOS WHERE USU_EMP_ID = ? AND LOWER(USU_EMAIL) = ? LIMIT 1"),
            ("SELECT 1 AS X FROM CHOFERES WHERE EMP_ID = ? AND LOWER(CHO_EMAIL) = ? LIMIT 1"),
            ("SELECT 1 AS X FROM CLIENTES_LM WHERE EMP_ID = ? AND LOWER(CLI_EMAIL) = ? LIMIT 1"),
            ("SELECT 1 AS X FROM CLIENTE_FINAL WHERE EMP_ID = ? AND LOWER(CLIF_EMAIL) = ? LIMIT 1"),
            ("SELECT 1 AS X FROM PEDIDOS WHERE EMP_ID = ? AND LOWER(PED_CLIENTE_EMAIL) = ? LIMIT 1"),
        ]
        if not any(query(sql, [emp_id, e]) for sql in sources):
            return False
    if phone:
        k = _phone_key(phone)
        if not k:
            return False
        found = False
        for sql in ("SELECT USU_TELEFONO AS T FROM USUARIOS WHERE USU_EMP_ID = ?",
                    "SELECT CHO_TELEFONO AS T FROM CHOFERES WHERE EMP_ID = ?",
                    "SELECT CLI_TELEFONO AS T FROM CLIENTES_LM WHERE EMP_ID = ?",
                    "SELECT CLIF_TELEFONO AS T FROM CLIENTE_FINAL WHERE EMP_ID = ?",
                    "SELECT DISTINCT PED_CLIENTE_TELEFONO AS T FROM PEDIDOS WHERE EMP_ID = ?"):
            if any(_phone_key(r.get('T')) == k for r in query(sql, [emp_id])):
                found = True
                break
        if not found:
            return False
    return True


def _mask_contact(v):
    v = str(v or '')
    if '@' in v:
        user, _, dom = v.partition('@')
        return (user[:2] + '***@' + dom) if user else v
    return ('***' + v[-4:]) if len(v) > 4 else '***'


@app.route('/api/notifications/send', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def send_notification():
    if not notification_service:
        return jsonify({'success': False, 'error': 'Notification service not configured'}), 503
    data = request.get_json(silent=True) or {}
    template = data.get('template')
    pedido_id = data.get('pedido_id')
    emp_id = get_emp_id()
    chofer_id = data.get('chofer_id')
    cli_id = data.get('cli_id')
    extra = data.get('extra') or {}
    if not isinstance(extra, dict):
        extra = {}

    if not template:
        return jsonify({'success': False, 'error': 'Template requerido'}), 400
    # Los tres IDs deben ser del tenant del token (antes se buscaban sin EMP_ID).
    try:
        if pedido_id is not None and not query("SELECT 1 AS X FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [int(pedido_id), emp_id]):
            return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
        if cli_id is not None and not query("SELECT 1 AS X FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [int(cli_id), emp_id]):
            return jsonify({'success': False, 'error': 'Cliente no encontrado'}), 404
        if chofer_id is not None and not query("SELECT 1 AS X FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [int(chofer_id), emp_id]):
            return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'IDs invalidos'}), 400
    quota = _notif_quota_error(emp_id)
    if quota:
        return quota

    result = notification_service.send(template, pedido_id, emp_id, chofer_id, cli_id, extra)
    log_audit('notif_send', f'template={template} pedido={pedido_id} cli={cli_id} chofer={chofer_id}', 'NOTIFICACIONES', pedido_id)
    return jsonify({'success': True, 'data': result})


@app.route('/api/notifications/custom', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def send_custom_notification():
    if not notification_service:
        return jsonify({'success': False, 'error': 'Notification service not configured'}), 503
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    to_email, to_phone = data.get('to_email'), data.get('to_phone')
    if not to_email and not to_phone:
        return jsonify({'success': False, 'error': 'to_email o to_phone requerido'}), 400
    if not _tenant_contact_ok(emp_id, to_email, to_phone):
        return jsonify({'success': False, 'error': 'El destinatario no es un contacto de tu empresa'}), 403
    quota = _notif_quota_error(emp_id)
    if quota:
        return quota
    result = notification_service.send_custom(
        to_email=to_email,
        to_phone=to_phone,
        subject=data.get('subject'),
        html=data.get('html'),
        sms_text=data.get('sms_text')
    )
    log_audit('notif_custom', f'email={_mask_contact(to_email)} phone={_mask_contact(to_phone)}', 'NOTIFICACIONES')
    return jsonify({'success': True, 'data': result})


@app.route('/api/notifications/test', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def test_notification():
    if not notification_service:
        return jsonify({'success': False, 'error': 'Notification service not configured'}), 503
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    test_type = data.get('type', 'email')
    to = data.get('to')
    if test_type not in ('email', 'sms'):
        return jsonify({'success': False, 'error': 'Tipo invalido'}), 400
    if not to:
        me = query("SELECT USU_EMAIL, USU_TELEFONO FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?", [g.usu_id, emp_id])
        if me:
            to = me[0].get('USU_EMAIL') if test_type == 'email' else me[0].get('USU_TELEFONO')
    if not to:
        return jsonify({'success': False, 'error': 'Destinatario requerido'}), 400
    ok = _tenant_contact_ok(emp_id, email=to) if test_type == 'email' else _tenant_contact_ok(emp_id, phone=to)
    if not ok:
        return jsonify({'success': False, 'error': 'El destinatario no es un contacto de tu empresa'}), 403
    quota = _notif_quota_error(emp_id)
    if quota:
        return quota

    if test_type == 'email':
        result = notification_service.email.send(to, 'Test - Last Mile', '<h1>Funciona!</h1><p>El sistema de email esta configurado correctamente.</p>')
    else:
        result = notification_service.sms.send(to, 'Last Mile: SMS configurado correctamente.')
    log_audit('notif_test', f'type={test_type} to={_mask_contact(to)}', 'NOTIFICACIONES')
    return jsonify({'success': True, 'data': result})


@app.route('/api/notifications/config', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_notification_config():
    if not notification_service:
        return jsonify({'success': True, 'data': {'email_enabled': False, 'sms_enabled': False, 'whatsapp_enabled': False, 'email_provider': 'None', 'sms_provider': 'None', 'whatsapp_provider': 'None'}})
    wa_status = notification_service.whatsapp.get_status() if notification_service.whatsapp else {'enabled': False}
    return jsonify({
        'success': True,
        'data': {
            'email_enabled': notification_service.email.enabled,
            'sms_enabled': notification_service.sms.enabled,
            'whatsapp_enabled': wa_status.get('enabled', False),
            'email_provider': 'Resend' if notification_service.email.enabled else 'None',
            'sms_provider': 'Twilio' if notification_service.sms.enabled else 'None',
            'whatsapp_provider': 'Twilio WhatsApp' if wa_status.get('enabled') else 'None',
        }
    })


@app.route('/api/whatsapp/send', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def send_whatsapp():
    """Send a WhatsApp message. Requires auth."""
    data = request.get_json(silent=True) or {}
    to = str(data.get('to') or '').strip()
    message = str(data.get('message') or '').strip()
    template_sid = data.get('template_sid')
    template_vars = data.get('template_vars')

    if not to:
        return jsonify({'success': False, 'error': 'Phone number required'}), 400
    if not message and not template_sid:
        return jsonify({'success': False, 'error': 'Message or template_sid required'}), 400

    if not notification_service or not notification_service.whatsapp:
        return jsonify({'success': False, 'error': 'WhatsApp service not available'}), 503
    emp_id = get_emp_id()
    if not _tenant_contact_ok(emp_id, phone=to):
        return jsonify({'success': False, 'error': 'El destinatario no es un contacto de tu empresa'}), 403
    quota = _notif_quota_error(emp_id)
    if quota:
        return quota
    log_audit('whatsapp_send', f'to={_mask_contact(to)} template={template_sid or "-"}', 'NOTIFICACIONES')

    if template_sid:
        result = notification_service.whatsapp.send_template(to, template_sid, variables=template_vars)
    else:
        result = notification_service.whatsapp.send(to, message)

    if result.get('success') and result.get('sid'):
        # Se guarda el SID para conciliar el recibo de entrega del webhook.
        try:
            execute("INSERT INTO SMS_ENVIADOS (EMP_ID, SMS_TELEFONO, SMS_MENSAJE, SMS_PLATAFORMA, SMS_ENVIADO, SMS_SID, SMS_ESTATUS) "
                    "VALUES (?, ?, ?, 'WHATSAPP', 'S', ?, ?)",
                    [emp_id, to, (message or f'template:{template_sid}')[:1000], result['sid'], result.get('status')])
        except Exception as e:
            print(f'[WHATSAPP] no se pudo registrar el envio: {e}')

    return jsonify(result), 200 if result.get('success') else 500


def ensure_sms_tracking_columns():
    """SMS_SID / SMS_ESTATUS en SMS_ENVIADOS para conciliar los recibos de Twilio."""
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(["ALTER TABLE SMS_ENVIADOS ADD COLUMN IF NOT EXISTS SMS_SID TEXT",
                       "ALTER TABLE SMS_ENVIADOS ADD COLUMN IF NOT EXISTS SMS_ESTATUS TEXT",
                       "CREATE INDEX IF NOT EXISTS idx_sms_sid ON SMS_ENVIADOS(SMS_SID)"])
        return
    cols = {r['name'].upper() for r in query("PRAGMA table_info(SMS_ENVIADOS)")}
    if not cols:
        return
    if 'SMS_SID' not in cols:
        execute("ALTER TABLE SMS_ENVIADOS ADD COLUMN SMS_SID TEXT")
    if 'SMS_ESTATUS' not in cols:
        execute("ALTER TABLE SMS_ENVIADOS ADD COLUMN SMS_ESTATUS TEXT")
    execute("CREATE INDEX IF NOT EXISTS idx_sms_sid ON SMS_ENVIADOS(SMS_SID)")


try:
    ensure_sms_tracking_columns()
except Exception as _sms_err:
    print(f'[DB] SMS tracking columns check skipped: {_sms_err}')

_TWILIO_SID_RE = re.compile(r'^(SM|MM)[0-9a-fA-F]{32}$')
_TWILIO_STATUSES = {'accepted', 'queued', 'sending', 'sent', 'delivered', 'undelivered', 'failed', 'read',
                    'receiving', 'received', 'scheduled', 'canceled'}


def _twilio_signature_ok():
    """Valida X-Twilio-Signature con TWILIO_AUTH_TOKEN (fail-closed). Se prueba
    la URL tal cual y con https (Render termina TLS en el proxy)."""
    token = os.environ.get('TWILIO_AUTH_TOKEN', '')
    sig = request.headers.get('X-Twilio-Signature', '')
    if not token or not sig:
        return False
    try:
        from twilio.request_validator import RequestValidator
    except Exception:
        return False
    validator = RequestValidator(token)
    params = request.form.to_dict(flat=True)
    urls = {request.url}
    if request.url.startswith('http://'):
        urls.add('https://' + request.url[len('http://'):])
    base = os.environ.get('BASE_URL', '').rstrip('/')
    if base:
        urls.add(base + request.full_path.rstrip('?'))
    return any(validator.validate(u, params, sig) for u in urls)


@app.route('/api/whatsapp/webhook', methods=['GET', 'POST'])
@limiter.limit('300 per minute')
def whatsapp_webhook():
    """Twilio WhatsApp webhook para recibos de entrega y mensajes entrantes.
    Solo acepta peticiones firmadas por Twilio (X-Twilio-Signature) y concilia
    por SID EXACTO (antes un LIKE con el SID del body: MessageSid='%' tocaba
    todas las filas)."""
    if request.method == 'GET':
        # Webhook verification
        return jsonify({'status': 'ok'})

    if not _twilio_signature_ok():
        return jsonify({'status': 'forbidden'}), 403
    try:
        data = request.form
        message_sid = (data.get('MessageSid') or data.get('SmsSid') or '').strip()
        message_status = (data.get('MessageStatus') or data.get('SmsStatus') or '').strip().lower()

        print(f'[WHATSAPP WEBHOOK] SID={message_sid[:6]}... Status={message_status}')

        # Mensaje ENTRANTE (trae Body y no es un acuse de estado; Twilio lo
        # manda con SmsStatus=received): abre la ventana de 24 h en la que
        # WhatsApp permite texto libre. La firma de Twilio ya se valido arriba.
        from_number = (data.get('From') or '').strip()
        if from_number and data.get('Body') is not None and message_status in ('', 'received'):
            try:
                from whatsapp_service import registrar_mensaje_entrante
                registrar_mensaje_entrante(from_number)
            except Exception as e:
                print(f'[WHATSAPP WEBHOOK] ventana 24h error: {e}')

        if message_sid and _TWILIO_SID_RE.match(message_sid) and message_status in _TWILIO_STATUSES:
            try:
                execute(
                    "UPDATE SMS_ENVIADOS SET SMS_ESTATUS=?, SMS_FECHA_ENVIO=CURRENT_TIMESTAMP WHERE SMS_SID = ?",
                    [message_status, message_sid]
                )
            except Exception as e:
                print(f'[WHATSAPP WEBHOOK] update error: {e}')

        return jsonify({'status': 'received'}), 200
    except Exception as e:
        print(f'[WHATSAPP WEBHOOK] Error: {e}')
        return jsonify({'status': 'error'}), 500


@app.route('/api/billing/planes', methods=['GET'])
def get_planes():
    """Planes publicos desde SAAS_PLANES (fuente unica). max_* = None -> ilimitado."""
    from saas_billing import get_planes as _planes, stripe_habilitado, mp_habilitado
    from paises import pais_empresa
    from precios_mundo import moneda_cobro, precio_plan, opciones_de_pago, mp_disponible
    # Ruta publica: con sesion, el precio y los metodos son los del pais de la empresa.
    emp_planes = get_emp_id()
    if not emp_planes:
        from auth import current_identity
        ident = current_identity() or {}
        emp_planes = ident.get('emp_id')
    pais = pais_empresa(emp_planes)
    moneda = moneda_cobro(pais)
    planes = []
    for plan in _planes():
        planes.append({
            # Lo que de verdad se le cobra a esta empresa (MXN en Mexico).
            'precio': plan['precio'] if moneda == 'MXN' else precio_plan(plan['codigo'], moneda),
            'moneda': moneda,
            'metodos': opciones_de_pago(pais),
            'id': plan['codigo'],
            'plan_id': plan['plan_id'],
            'name': plan['nombre'],
            'price_mxn': plan['precio'],
            'max_usuarios': plan['max_usuarios'],
            'max_choferes': plan['max_choferes'],
            'max_pedidos_mes': plan['max_pedidos_mes'],
            'ilimitado': {k: plan[k] is None for k in ('max_usuarios', 'max_choferes', 'max_pedidos_mes')},
            'features': plan['features'],
            'stripe_available': stripe_habilitado(),
            'mp_available': mp_habilitado() if pais == 'MX' else mp_disponible(pais),
        })
    return jsonify({'success': True, 'data': planes})


@app.route('/api/billing/estado', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_billing_estado():
    emp_id = get_emp_id()
    try:
        stats = get_billing_stats(emp_id)
    except Exception as e:
        return safe_error(e, 'billing_estado')
    from billing_service import evaluar_licencia
    lic = evaluar_licencia(emp_id)
    stats['stripe_enabled'] = stripe_service.enabled
    stats['mp_enabled'] = mp_service.enabled
    stats['licencia'] = {'ok': lic['ok'], 'code': lic['code'], 'mensaje': lic['mensaje'],
                         'pagable': lic.get('pagable', False), 'dias_restantes': lic.get('dias_restantes')}
    return jsonify({'success': True, 'data': stats})


def _billing_base_url():
    return (os.environ.get('APP_URL') or request.host_url).rstrip('/')


@app.route('/api/billing/checkout', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def create_checkout():
    """Inicia el pago real del plan. La suscripcion se activa SOLO cuando la
    pasarela confirma el pago por webhook (nunca desde aqui).

    provider: 'stripe' (metodo 'card' = suscripcion mensual con tarjeta,
              'oxxo' = pago unico de un mes) | 'mercadopago' (recurrente=true ->
              cobro mensual automatico; false -> pago unico de un mes).
    """
    from saas_billing import get_plan
    emp_id = get_emp_id()
    data = request.get_json() or {}
    plan_name = (data.get('plan') or 'STARTER').upper()
    provider = (data.get('provider') or 'stripe').lower()
    metodo = (data.get('metodo') or 'card').lower()
    plan = get_plan(plan_name)
    if not plan or not plan['activo']:
        return jsonify({'success': False, 'error': f'Plan no disponible: {plan_name}'}), 400

    empresa = query("SELECT * FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    if not empresa:
        return jsonify({'success': False, 'error': 'Empresa no encontrada'}), 404
    empresa = empresa[0]
    email = (empresa.get('EMP_EMAIL') or '').strip()
    if not email:
        u = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID=?", [getattr(g, 'usu_id', None)])
        email = (u[0].get('USU_EMAIL') or '').strip() if u else ''

    base_url = _billing_base_url()
    success_url = f'{base_url}/panel-admin.html?billing=success#billing'
    cancel_url = f'{base_url}/panel-admin.html?billing=cancel#billing'

    from datos_prueba import es_prueba, checkout_real_permitido
    if es_prueba(emp_id) and not checkout_real_permitido(provider):
        # Empresa de prueba con llaves reales (produccion): el flujo se recorre
        # completo pero termina en un checkout simulado. Nada llega a la pasarela.
        log_audit('billing_checkout', f'emp_id={emp_id} plan={plan_name} {provider}/{metodo} modo=simulado')
        from urllib.parse import urlencode
        qs = urlencode({'billing': 'simulado', 'plan': plan['codigo'], 'metodo': metodo if provider == 'stripe' else provider})
        return jsonify({'success': True, 'simulado': True, 'modo': 'simulado',
                        'checkout_url': f'{base_url}/panel-admin.html?{qs}#billing',
                        'message': 'Empresa de prueba: checkout simulado, no se cobró nada'})

    if provider == 'stripe':
        from saas_billing import metodo_stripe_valido
        from paises import es_mexico, pais_empresa
        if es_mexico(pais_empresa(emp_id)) and metodo not in ('card', 'oxxo'):
            return jsonify({'success': False, 'error': 'Metodo no soportado (card u oxxo)'}), 400
        if not metodo_stripe_valido(emp_id, metodo):
            return jsonify({'success': False, 'error': 'Metodo de pago no disponible en tu pais'}), 400
        result = stripe_service.create_checkout_session(emp_id, plan_name, success_url, cancel_url,
                                                        data.get('country_code', 'MX'), metodo, email)
        if 'error' in result:
            return jsonify({'success': False, 'error': result['error']}), 400
        log_audit('billing_checkout', f'emp_id={emp_id} plan={plan_name} stripe/{metodo} modo={result.get("modo")}')
        return jsonify({'success': True, 'checkout_url': result.get('url'), 'session_id': result.get('id'),
                        'modo': result.get('modo'), 'message': result.get('mensaje')})
    if provider == 'mercadopago':
        result = mp_service.create_preference(emp_id, plan_name, success_url, cancel_url, success_url,
                                              payer_email=email, base_url=base_url,
                                              recurrente=bool(data.get('recurrente')))
        if 'error' in result:
            return jsonify({'success': False, 'error': result['error']}), 400
        log_audit('billing_checkout', f'emp_id={emp_id} plan={plan_name} mercadopago modo={result.get("modo")}')
        return jsonify({'success': True, 'checkout_url': result.get('init_point'),
                        'preference_id': result.get('id'), 'modo': result.get('modo')})
    return jsonify({'success': False, 'error': f'Proveedor no soportado: {provider}'}), 400


@app.route('/api/billing/portal', methods=['POST', 'GET'])
@requiere_rol('admin', 'superadmin')
def billing_portal():
    """Portal de cliente de Stripe: cambiar tarjeta, ver facturas, cancelar."""
    if not stripe_service.enabled:
        return jsonify({'success': False, 'error': 'Stripe no configurado'}), 400
    from saas_billing import crear_portal_stripe
    try:
        url = crear_portal_stripe(get_emp_id(), f'{_billing_base_url()}/panel-admin.html#billing')
    except LookupError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return safe_error(e, 'billing_portal')
    return jsonify({'success': True, 'portal_url': url})


@app.route('/api/billing/suscripcion', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def activate_suscripcion():
    """Activacion MANUAL de una suscripcion (cortesia, convenio, transferencia
    verificada). Solo superadmin y con auditoria. El admin del tenant paga por
    /api/billing/checkout y la suscripcion se activa con el webhook del pago."""
    if get_rol() != 'superadmin':
        return jsonify({'success': False, 'code': 'USA_CHECKOUT',
                        'error': 'Para contratar o cambiar de plan usa el pago en linea (/api/billing/checkout).'}), 403
    from saas_billing import get_plan, activar_periodo, sumar_meses, hoy as _hoy
    data = request.get_json() or {}
    emp_id = data.get('emp_id') or get_emp_id()
    plan_name = (data.get('plan') or 'STARTER').upper()
    motivo = (data.get('motivo') or '').strip()
    try:
        emp_id = int(emp_id)
        meses = int(data.get('meses', 1))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'emp_id/meses invalidos'}), 400
    if not motivo:
        return jsonify({'success': False, 'error': 'motivo requerido (queda en auditoria)'}), 400
    if not get_plan(plan_name):
        return jsonify({'success': False, 'error': f'Plan no disponible: {plan_name}'}), 400
    if meses < 1 or meses > 24:
        return jsonify({'success': False, 'error': 'meses debe estar entre 1 y 24'}), 400
    if not query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ID=?", [emp_id]):
        return jsonify({'success': False, 'error': 'Empresa no encontrada'}), 404
    fin = sumar_meses(_hoy(emp_id), meses)
    activar_periodo(emp_id, plan_name, 'MANUAL', fin, notas=f'manual superadmin: {motivo[:120]}')
    log_audit('subscription_manual_activation',
              f'emp_id={emp_id} plan={plan_name} meses={meses} fin={fin.isoformat()} motivo={motivo[:200]}',
              tabla='SAAS_SUSCRIPCIONES', registro_id=emp_id)
    return jsonify({'success': True, 'message': f'Suscripcion {plan_name} activada hasta {fin.isoformat()}',
                    'fecha_fin': fin.isoformat()})


@app.route('/api/billing/cancelar', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def cancelar_suscripcion():
    """Cancela la renovacion. Surte efecto al final del periodo pagado: el acceso
    sigue hasta SUS_FECHA_FIN y la pasarela deja de cobrar (pagos.html)."""
    from saas_billing import cancelar_en_pasarela, sus_actual
    emp_id = get_emp_id()
    sus = sus_actual(emp_id)
    if not sus or (sus.get('SUS_ESTADO') or '').upper() not in ('ACTIVA', 'TRIAL', 'EN_MORA'):
        return jsonify({'success': False, 'error': 'No hay suscripcion activa'}), 400
    try:
        proveedor = cancelar_en_pasarela(emp_id, True)
    except Exception as e:
        return safe_error(e, 'billing_cancelar')
    log_audit('subscription_cancelled', f'emp_id={emp_id} proveedor={proveedor} fin={sus.get("SUS_FECHA_FIN")}')
    return jsonify({'success': True, 'proveedor': proveedor, 'acceso_hasta': sus.get('SUS_FECHA_FIN'),
                    'message': f'Renovacion cancelada. Tu plan sigue activo hasta {sus.get("SUS_FECHA_FIN")}.'})


@app.route('/api/billing/reanudar', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def reanudar_suscripcion():
    """Deshace una cancelacion programada antes de que termine el periodo."""
    from saas_billing import cancelar_en_pasarela, sus_actual
    emp_id = get_emp_id()
    sus = sus_actual(emp_id)
    if not sus or (sus.get('SUS_CANCELAR_AL_FIN') or 'N') != 'S':
        return jsonify({'success': False, 'error': 'No hay una cancelacion programada'}), 400
    try:
        proveedor = cancelar_en_pasarela(emp_id, False)
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return safe_error(e, 'billing_reanudar')
    log_audit('subscription_resumed', f'emp_id={emp_id} proveedor={proveedor}')
    return jsonify({'success': True, 'message': 'Renovacion automatica reactivada'})


@app.route('/api/billing/pagos', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_pagos():
    """Historial de cobros del plan SaaS del tenant."""
    emp_id = get_emp_id()
    pagos = query(
        "SELECT COB_ID, COB_MONTO, COB_MONEDA, COB_CONCEPTO, COB_ESTATUS, COB_METODO_PAGO, "
        "COB_REFERENCIA_PAGO, COB_FECHA_COBRO, COB_FECHA_APLICADO FROM SAAS_COBROS "
        "WHERE EMP_ID = ? ORDER BY COB_ID DESC LIMIT 50",
        [emp_id]
    )
    return jsonify({'success': True, 'data': pagos})


@app.route('/api/billing/pago', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def record_pago():
    """Registro manual de un pago recibido fuera de linea (transferencia, efectivo).
    Solo superadmin y con auditoria; con extender=true suma un mes a la suscripcion."""
    if get_rol() != 'superadmin':
        return jsonify({'success': False, 'code': 'USA_CHECKOUT',
                        'error': 'Los pagos se registran solos al pagar en linea. '
                                 'Si pagaste por transferencia, envia el comprobante a soporte.'}), 403
    from saas_billing import registrar_cobro, extender_un_mes, plan_de_empresa
    data = request.get_json() or {}
    try:
        emp_id = int(data.get('emp_id') or get_emp_id())
        monto = float(data.get('monto', 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'emp_id/monto invalidos'}), 400
    metodo = (data.get('metodo') or 'TRANSFERENCIA').upper()
    referencia = (data.get('referencia') or '').strip()
    notas = (data.get('notas') or '').strip()
    if monto <= 0:
        return jsonify({'success': False, 'error': 'Monto debe ser mayor a 0'}), 400
    if not referencia:
        return jsonify({'success': False, 'error': 'referencia requerida (folio del comprobante)'}), 400
    if not query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ID=?", [emp_id]):
        return jsonify({'success': False, 'error': 'Empresa no encontrada'}), 404
    fin = None
    if data.get('extender'):
        plan = (data.get('plan') or plan_de_empresa(emp_id)['codigo']).upper()
        fin = extender_un_mes(emp_id, plan, metodo, monto, referencia,
                              concepto=f'Pago manual registrado por superadmin. {notas}'[:200])
    else:
        registrar_cobro(emp_id, monto, metodo, referencia, 'PAGADO', notas or 'Pago manual (superadmin)')
    log_audit('billing_manual_payment',
              f'emp_id={emp_id} monto={monto} metodo={metodo} ref={referencia} extender={bool(fin)}',
              tabla='SAAS_COBROS', registro_id=emp_id)
    return jsonify({'success': True, 'message': 'Pago registrado',
                    'fecha_fin': fin.isoformat() if fin else None})


@app.route('/api/billing/webhook/stripe', methods=['POST'])
@limiter.limit("100 per minute")
def stripe_webhook():
    """Webhook de Stripe Billing: firma verificada, idempotente por event.id."""
    payload = request.get_data()
    sig_header = request.headers.get('Stripe-Signature', '')
    if not stripe_service.webhook_secret:
        print('[BILLING] STRIPE_WEBHOOK_SECRET no configurado: webhook rechazado')
        return jsonify({'error': 'Webhook no configurado'}), 503
    event = stripe_service.verify_webhook(payload, sig_header)
    if not event:
        return jsonify({'error': 'Invalid webhook'}), 400
    from saas_billing import procesar_evento_stripe, json_seguro
    # Evento ya verificado (construct_event) convertido a dict plano.
    try:
        evento = json.loads(json.dumps(event))
    except (TypeError, ValueError):
        evento = json_seguro(payload)
    if str(evento.get('type') or '').startswith('payment_intent.'):
        # Cobros de pedidos (OXXO/SPEI/tarjeta): se confirman y concilian aqui, ya
        # con firma verificada. Idempotente por PAGOS_TRANSACCIONES. Los
        # PaymentIntents que no son de pedidos (suscripciones) siguen al cobro SaaS.
        from payment_service import procesar_evento_stripe_pedido
        try:
            resultado_pedido = procesar_evento_stripe_pedido(evento)
        except Exception as e:
            print(f'[PAGOS] error procesando {evento.get("type")} {evento.get("id")}: {type(e).__name__}: {e}')
            return jsonify({'error': 'Error procesando evento'}), 500
        if resultado_pedido is not None:
            return jsonify({'received': True, 'pedido': resultado_pedido}), 200
    body, status = procesar_evento_stripe(evento)
    return jsonify(body), status


def _mp_billing_webhook():
    """Webhook de Mercado Pago para el cobro SaaS: valida x-signature con
    MP_WEBHOOK_SECRET y deja la verdad en la API de MP (re-consulta el recurso).
    Pagos, preapprovals y cobros recurrentes son idempotentes."""
    from saas_billing import verificar_firma_mp, procesar_notificacion_mp, mp_secreto_webhook
    from paises import normalizar as _pais_valido
    # Cuentas de Mercado Pago de otros paises: su notification_url trae ?pais=XX
    # y se firman con MP_WEBHOOK_SECRET_<PAIS> (sin pais: la cuenta de Mexico).
    pais_mp = _pais_valido(request.args.get('pais')) or 'MX'
    body = request.get_json(silent=True) or {}
    data_id = request.args.get('data.id') or (body.get('data') or {}).get('id') or request.args.get('id')
    body_id = (body.get('data') or {}).get('id')
    if body_id is not None and data_id is not None and str(body_id) != str(data_id):
        return jsonify({'error': 'data.id inconsistente'}), 400
    secret = mp_secreto_webhook(pais_mp)
    if not secret:
        print('[BILLING] MP_WEBHOOK_SECRET no configurado: webhook de Mercado Pago rechazado')
        return jsonify({'error': 'Webhook no configurado'}), 503
    if not verificar_firma_mp(request.headers.get('x-signature', ''), request.headers.get('x-request-id', ''),
                              data_id, secret):
        return jsonify({'error': 'Firma invalida'}), 401
    tipo = body.get('type') or request.args.get('type') or request.args.get('topic') or ''
    try:
        resultado = procesar_notificacion_mp(tipo, data_id, pais_mp)
    except Exception as e:
        print(f'[BILLING] MP webhook error ({tipo} {data_id}): {type(e).__name__}: {e}')
        return jsonify({'error': 'Error procesando notificacion'}), 500
    return jsonify({'received': True, **resultado})


@app.route('/api/billing/webhook/mercadopago', methods=['POST'])
@limiter.limit("100 per minute")
def mercadopago_webhook():
    return _mp_billing_webhook()


@app.route('/api/billing/stats-all', methods=['GET'])
@requiere_superadmin
def billing_stats_all():
    stats = query('''
        SELECT E.EMP_ID, E.EMP_NOMBRE, E.EMP_PLAN,
            (SELECT COUNT(*) FROM SAAS_SUSCRIPCIONES S WHERE S.EMP_ID = E.EMP_ID AND S.SUS_ESTADO = 'ACTIVA') as activas,
            (SELECT COALESCE(SUM(C.COB_MONTO), 0) FROM SAAS_COBROS C WHERE C.EMP_ID = E.EMP_ID AND C.COB_ESTATUS = 'COMPLETADO') as ingresos
        FROM EMPRESAS E
        WHERE COALESCE(E.EMP_ES_PRUEBA, 'N') <> 'S'
        ORDER BY E.EMP_ID
    ''')
    return jsonify({'success': True, 'data': stats})


# ========================================
# MULTI-COUNTRY FISCAL
# ========================================

@app.route('/api/fiscal/countries', methods=['GET'])
def get_fiscal_countries():
    from fiscal_providers import MultiCountryFiscalService
    service = MultiCountryFiscalService()
    return jsonify({'success': True, 'data': service.get_available_countries()})


_FISCAL_SECRET_COLS = ('TFC_API_KEY', 'TFC_API_SECRET')


def _fiscal_config_row(emp_id):
    """Config fiscal del tenant con las llaves DESCIFRADAS (uso interno: emitir,
    cancelar, probar conexion). Migra en caliente valores en claro."""
    from field_crypto import decrypt, encrypt, is_encrypted
    rows = query("SELECT * FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
    if not rows:
        return None
    cfg = dict(rows[0])
    plain_left = [c for c in _FISCAL_SECRET_COLS if cfg.get(c) and not is_encrypted(cfg.get(c))]
    if plain_left:
        try:
            execute("UPDATE TENANT_FISCAL_CONFIG SET " + ", ".join(f"{c}=?" for c in plain_left) + " WHERE EMP_ID=?",
                    [encrypt(cfg[c]) for c in plain_left] + [emp_id])
        except Exception as e:
            print(f'[FISCAL] migracion de llaves en claro fallo: {e}')
    for c in _FISCAL_SECRET_COLS:
        cfg[c] = decrypt(cfg.get(c))
    return cfg


def migrate_fiscal_keys_encryption():
    """Cifra las llaves de PAC que sigan en claro (idempotente, al arrancar)."""
    from field_crypto import encrypt, is_encrypted
    try:
        rows = query("SELECT EMP_ID, TFC_API_KEY, TFC_API_SECRET FROM TENANT_FISCAL_CONFIG")
    except Exception:
        return 0
    n = 0
    for r in rows:
        cols = [c for c in _FISCAL_SECRET_COLS if r.get(c) and not is_encrypted(r.get(c))]
        if cols:
            execute("UPDATE TENANT_FISCAL_CONFIG SET " + ", ".join(f"{c}=?" for c in cols) + " WHERE EMP_ID=?",
                    [encrypt(r[c]) for c in cols] + [r['EMP_ID']])
            n += 1
    if n:
        print(f'[FISCAL] {n} configuraciones fiscales migradas a llaves cifradas')
    return n


try:
    migrate_fiscal_keys_encryption()
except Exception as _fk_err:
    print(f'[FISCAL] migracion de llaves skipped: {_fk_err}')


def _es_llave_enmascarada(valor):
    """La llave llega como la devolvio el GET (****1234): no es una llave nueva."""
    from field_crypto import is_masked
    return is_masked(valor)


@app.route('/api/fiscal/config', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def get_fiscal_config():
    """Config fiscal del tenant. Las llaves del PAC van ENMASCARADAS (****1234):
    antes cualquier chofer o cliente leia TFC_API_KEY/TFC_API_SECRET completas."""
    from field_crypto import mask
    emp_id = g.emp_id
    cfg = _fiscal_config_row(emp_id)
    if cfg:
        for c in _FISCAL_SECRET_COLS:
            cfg[c] = mask(cfg.get(c))
        cfg['TFC_API_KEY_SET'] = bool(cfg.get('TFC_API_KEY'))
        cfg['TFC_API_SECRET_SET'] = bool(cfg.get('TFC_API_SECRET'))
    fiscal_data = query("SELECT * FROM TENANT_FISCAL_DATA WHERE EMP_ID=?", [emp_id])
    return jsonify({'success': True, 'config': cfg, 'fiscal_data': fiscal_data[0] if fiscal_data else None})


@app.route('/api/fiscal/config', methods=['PUT'])
@requiere_rol('admin', 'superadmin')
def update_fiscal_config():
    """Guarda la config fiscal. Las llaves se guardan cifradas; si llegan
    vacias o enmascaradas (****1234, lo que devuelve el GET) se conserva la
    llave guardada en lugar de pisarla."""
    from field_crypto import encrypt, is_masked
    emp_id = g.emp_id
    data = request.get_json(silent=True) or {}
    cc = data.get('country_code', 'MX')
    provider = data.get('provider', 'MEXICO')
    base_url = data.get('base_url', '')
    test_mode = data.get('test_mode', 'S')
    existing = query("SELECT * FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
    current = dict(existing[0]) if existing else {}
    secrets_in = {}
    for field, col in (('api_key', 'TFC_API_KEY'), ('api_secret', 'TFC_API_SECRET')):
        val = data.get(field)
        if val is None or val == '' or is_masked(val):
            secrets_in[col] = current.get(col)  # conservar (ya cifrada o se migra)
            if secrets_in[col]:
                secrets_in[col] = encrypt(secrets_in[col])
        else:
            secrets_in[col] = encrypt(str(val))
    if existing:
        execute("UPDATE TENANT_FISCAL_CONFIG SET TFC_COUNTRY_CODE=?, TFC_PROVIDER=?, TFC_API_KEY=?, TFC_API_SECRET=?, TFC_BASE_URL=?, "
                "TFC_TEST_MODE=?, TFC_FECHA_ACTUALIZACION=CURRENT_TIMESTAMP WHERE EMP_ID=?",
                [cc, provider, secrets_in['TFC_API_KEY'], secrets_in['TFC_API_SECRET'], base_url, test_mode, emp_id])
    else:
        execute("INSERT INTO TENANT_FISCAL_CONFIG (EMP_ID, TFC_COUNTRY_CODE, TFC_PROVIDER, TFC_API_KEY, TFC_API_SECRET, TFC_BASE_URL, TFC_TEST_MODE) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [emp_id, cc, provider, secrets_in['TFC_API_KEY'], secrets_in['TFC_API_SECRET'], base_url, test_mode])
    log_audit('FISCAL_CONFIG_UPDATED', f'country={cc} provider={provider}', 'TENANT_FISCAL_CONFIG', emp_id)
    return jsonify({'success': True})


@app.route('/api/fiscal/providers', methods=['GET'])
def get_fiscal_providers():
    from fiscal_providers import FiscalProviderRegistry
    return jsonify({'success': True, 'data': FiscalProviderRegistry.get_available_countries()})


@app.route('/api/fiscal/test-connection', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def test_fiscal_connection():
    emp_id = g.emp_id
    data = request.get_json() or {}
    country_code = data.get('country_code')
    from fiscal_providers import FiscalProviderRegistry
    # Llaves DESCIFRADAS (en la base van cifradas desde #45).
    cfg = _fiscal_config_row(emp_id) or {}
    if country_code:
        # Prueba REAL contra el proveedor: con la llave enviada o, si es el mismo pais, la guardada.
        country_code = str(country_code).upper()
        mismo_pais = (cfg.get('TFC_COUNTRY_CODE') or '').upper() == country_code
        api_key = data.get('api_key')
        if not api_key or _es_llave_enmascarada(api_key):
            api_key = cfg.get('TFC_API_KEY', '') if mismo_pais else ''
        base_url = data.get('base_url') or (cfg.get('TFC_BASE_URL', '') if mismo_pais else '')
        provider = FiscalProviderRegistry.get_provider(country_code, {'api_key': api_key or '', 'base_url': base_url or ''})
        if provider:
            return jsonify(provider.test_connection())
        return jsonify({'success': False, 'error': f'Provider {country_code} not found'})
    cfg = _fiscal_config_row(emp_id)
    if not cfg:
        return jsonify({'success': False, 'error': 'No config for this tenant'})
    provider = FiscalProviderRegistry.get_provider(cfg['TFC_COUNTRY_CODE'], {'api_key': cfg.get('TFC_API_KEY', ''), 'base_url': cfg.get('TFC_BASE_URL', '')})
    if provider:
        return jsonify(provider.test_connection())
    return jsonify({'success': False, 'error': 'Provider not found'})


@app.route('/api/fiscal/emit', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def emit_fiscal_document():
    emp_id = g.emp_id
    from fiscal_providers import MultiCountryFiscalService
    service = MultiCountryFiscalService()
    cfg = _fiscal_config_row(emp_id)
    if not cfg:
        return jsonify({'success': False, 'error': 'No config'})
    service.configure_tenant(emp_id, cfg['TFC_COUNTRY_CODE'], {'api_key': cfg.get('TFC_API_KEY', ''), 'base_url': cfg.get('TFC_BASE_URL', '')})
    result = service.emit_invoice(emp_id, request.get_json())
    if result.get('success'):
        log_audit('FISCAL_INVOICE_EMITTED')
    return jsonify(result)


@app.route('/api/fiscal/cancel', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def cancel_fiscal_document():
    emp_id = g.emp_id
    from fiscal_providers import MultiCountryFiscalService
    service = MultiCountryFiscalService()
    cfg = _fiscal_config_row(emp_id)
    if not cfg:
        return jsonify({'success': False, 'error': 'No config'})
    service.configure_tenant(emp_id, cfg['TFC_COUNTRY_CODE'], {'api_key': cfg.get('TFC_API_KEY', ''), 'base_url': cfg.get('TFC_BASE_URL', '')})
    data = request.get_json()
    result = service.cancel_invoice(emp_id, data.get('document_id', ''), data.get('reason', ''))
    return jsonify(result)


@app.route('/api/payment/countries', methods=['GET'])
def get_payment_countries():
    rows = query("SELECT DISTINCT PMC_COUNTRY_CODE FROM PAYMENT_METHODS_COUNTRY WHERE PMC_ACTIVO='S' ORDER BY PMC_COUNTRY_CODE")
    return jsonify({'success': True, 'data': [r['PMC_COUNTRY_CODE'] for r in rows]})


@app.route('/api/payment/methods/<country_code>', methods=['GET'])
def get_payment_methods(country_code):
    rows = query("SELECT * FROM PAYMENT_METHODS_COUNTRY WHERE PMC_COUNTRY_CODE=? AND PMC_ACTIVO='S'", [country_code.upper()])
    return jsonify({'success': True, 'data': rows})


@app.route('/api/system/migrate', methods=['POST'])
@requiere_superadmin
def run_migration():
    # Autenticacion/autorizacion: @requiere_superadmin (antes un check interno
    # que ademas rechazaba al propio superadmin y permitia a cualquier admin
    # de tenant ejecutar DDL global).
    stmts = [
        "CREATE TABLE IF NOT EXISTS TENANT_FISCAL_CONFIG (TFC_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL UNIQUE REFERENCES EMPRESAS(EMP_ID), TFC_COUNTRY_CODE TEXT NOT NULL DEFAULT 'MX', TFC_PROVIDER TEXT NOT NULL DEFAULT 'MEXICO', TFC_API_KEY TEXT, TFC_API_SECRET TEXT, TFC_BASE_URL TEXT, TFC_ENABLED TEXT DEFAULT 'N', TFC_TEST_MODE TEXT DEFAULT 'S', TFC_CUSTOM_CONFIG TEXT DEFAULT '{}', TFC_FECHA_REGISTRO TIMESTAMP DEFAULT CURRENT_TIMESTAMP, TFC_FECHA_ACTUALIZACION TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
        "CREATE TABLE IF NOT EXISTS TENANT_FISCAL_DATA (TFD_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL UNIQUE REFERENCES EMPRESAS(EMP_ID), TFD_RFC TEXT, TFD_RAZON_SOCIAL TEXT, TFD_REGIMEN_FISCAL TEXT, TFD_CODIGO_POSTAL TEXT, TFD_CALLE TEXT, TFD_MUNICIPIO TEXT, TFD_ESTADO TEXT, TFD_TELEFONO TEXT, TFD_EMAIL TEXT, TFD_CNPJ TEXT, TFD_IE TEXT, TFD_NIT TEXT, TFD_CUIT TEXT, TFD_CONDICION_IVA TEXT, TFD_RUT TEXT, TFD_GIRO TEXT, TFD_COMUNA TEXT, TFD_CIUDAD TEXT, TFD_REGION TEXT, TFD_TIPO_PERSONA TEXT DEFAULT 'M', TFD_FECHA_REGISTRO TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
        "CREATE TABLE IF NOT EXISTS FISCAL_DOCUMENTS (FD_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL REFERENCES EMPRESAS(EMP_ID), FD_DOCUMENT_ID TEXT, FD_DOCUMENT_TYPE TEXT DEFAULT 'FACTURA', FD_COUNTRY_CODE TEXT NOT NULL, FD_UUID TEXT, FD_SERIE TEXT, FD_NUMERO TEXT, FD_FECHA_EMISION TIMESTAMP DEFAULT CURRENT_TIMESTAMP, FD_MONEDA TEXT DEFAULT 'MXN', FD_SUBTOTAL REAL DEFAULT 0, FD_TOTAL REAL DEFAULT 0, FD_RECEPTOR_NOMBRE TEXT, FD_ESTATUS TEXT DEFAULT 'PENDIENTE', FD_FECHA_REGISTRO TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
        "CREATE TABLE IF NOT EXISTS PAYMENT_METHODS_COUNTRY (PMC_ID SERIAL PRIMARY KEY, PMC_COUNTRY_CODE TEXT NOT NULL, PMC_METHOD_CODE TEXT NOT NULL, PMC_METHOD_NAME TEXT NOT NULL, PMC_PROVIDER TEXT, PMC_ACTIVO TEXT DEFAULT 'S', UNIQUE(PMC_COUNTRY_CODE, PMC_METHOD_CODE))",
        "CREATE INDEX IF NOT EXISTS IX_TFC_EMP ON TENANT_FISCAL_CONFIG(EMP_ID)",
        "CREATE INDEX IF NOT EXISTS IX_FD_EMP ON FISCAL_DOCUMENTS(EMP_ID)",
    ]
    results = []
    for s in stmts:
        try:
            execute(s)
            results.append({'status': 'OK', 'preview': s[:50]})
        except Exception as e:
            results.append({'status': 'ERROR', 'error': str(e)[:200], 'preview': s[:50]})

    pms = [
        ('MX', 'EFECTIVO', 'Efectivo', None), ('MX', 'TARJETA', 'Tarjeta', 'stripe'), ('MX', 'OXXO', 'OXXO', 'stripe'), ('MX', 'MERCADOPAGO', 'MercadoPago', 'mercadopago'),
        ('BR', 'PIX', 'PIX', 'mercadopago'), ('BR', 'BOLETO', 'Boleto', 'mercadopago'), ('BR', 'CARTAO', 'Cartao', 'stripe'),
        ('CO', 'PSE', 'PSE', 'mercadopago'), ('CO', 'NEQUI', 'Nequi', None), ('CO', 'TARJETA', 'Tarjeta', 'stripe'),
        ('AR', 'MERCADOPAGO', 'MercadoPago', 'mercadopago'), ('AR', 'TARJETA', 'Tarjeta', 'stripe'), ('AR', 'EFECTIVO', 'Rapipago', None),
        ('CL', 'WEBPAY', 'Webpay', 'stripe'), ('CL', 'TARJETA', 'Tarjeta', 'stripe'),
        ('PE', 'YAPE', 'Yape', None), ('PE', 'PLIN', 'Plin', None), ('PE', 'TARJETA', 'Tarjeta', 'stripe'),
        ('UY', 'MERCADOPAGO', 'MercadoPago', 'mercadopago'), ('UY', 'TARJETA', 'Tarjeta', 'stripe'),
        ('EC', 'TARJETA', 'Tarjeta', 'stripe'), ('EC', 'PICHINCHA', 'Pichincha', None),
    ]
    pm_ok = 0
    for pm in pms:
        try:
            execute("INSERT INTO PAYMENT_METHODS_COUNTRY (PMC_COUNTRY_CODE, PMC_METHOD_CODE, PMC_METHOD_NAME, PMC_PROVIDER) VALUES (?, ?, ?, ?) ON CONFLICT (PMC_COUNTRY_CODE, PMC_METHOD_CODE) DO NOTHING", list(pm))
            pm_ok += 1
        except Exception:
            pass

    log_audit('MIGRATION_RUN')
    return jsonify({'success': True, 'ddl_ok': sum(1 for r in results if r['status'] == 'OK'), 'payment_methods': pm_ok, 'details': results})


# ========================================
# MANTENIMIENTO: ver mantenimiento.py (antes devolvia listas vacias fijas)
# ========================================


# ========================================
# AGENTES INTELIGENTES (AI)
# ========================================
# Todos trabajan con datos REALES del tenant del token (ai_real.py) y dejan
# registro en AI_DECISION_LOG. Los que aceptan coordenadas sueltas en el body
# lo hacen como simulacion ("que pasaria si"), marcado en la respuesta.
from ai_real import (BUSINESS_ROLES as _AI_ROLES, log_ai_decision, ensure_ai_decision_log,
                     get_pedido as _ai_get_pedido, get_drivers as _ai_get_drivers,
                     chofer_position as _ai_chofer_position, pedido_destino as _ai_destino,
                     pedido_origen as _ai_origen, tenant_speed_profile as _ai_speed,
                     tenant_tariff as _ai_tariff, current_demand_level as _ai_demand_now,
                     customer_history as _ai_customer_history, haversine_km as _ai_km,
                     DEFAULT_DEPOT as _AI_DEPOT)
from ai_endpoints import tenant_orders as _ai_tenant_orders, tenant_drivers as _ai_tenant_drivers

route_optimizer = RouteOptimizer()
smart_assignment = SmartAssignment()
eta_predictor = ETAPredictor()
support_chatbot = SupportChatbot()
demand_forecaster = DemandForecaster()
dynamic_pricing = DynamicPricing()
fraud_detector = FraudDetector()
sentiment_analyzer = SentimentAnalyzer()

try:
    ensure_ai_decision_log()
except Exception as _ai_log_err:
    print(f'[DB] AI_DECISION_LOG check skipped: {_ai_log_err}')


def _ai_point(obj):
    """{'lat','lng'} numericos y en rango, o None."""
    try:
        lat, lng = float(obj.get('lat')), float(obj.get('lng'))
    except (AttributeError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return {'lat': lat, 'lng': lng}


def _ai_chofer_of_user():
    rows = query('SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID = ? AND EMP_ID = ?', [g.usu_id, get_emp_id()])
    return int(rows[0]['CHO_ID']) if rows else None


@app.route('/api/ai/route', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_optimize_route():
    """Agente 1: ruta optima. Datos reales: {"cho_id": X} (sale de la posicion
    real del chofer y ordena SUS pedidos activos) o {"pedido_ids": [...]}.
    Simulacion: {"origin": {...}, "deliveries": [...]} con coordenadas."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    cho_id = data.get('cho_id')
    pedido_ids = data.get('pedido_ids')
    deliveries = data.get('deliveries') or []
    origin = _ai_point(data.get('origin') or {})
    constraints = dict(data.get('constraints') or {})
    speed = _ai_speed(emp_id)
    if speed['avg_kmh']:
        constraints['avg_speed_kmh'] = speed['avg_kmh']
    mode = 'simulacion'
    sin = []
    try:
        if cho_id or pedido_ids or not deliveries:
            mode = 'datos_reales'
            if cho_id:
                if not _ai_get_drivers(emp_id, ids=[int(cho_id)], only_active=False):
                    return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404
                pos = _ai_chofer_position(emp_id, int(cho_id))
                if pos and not origin:
                    origin = {'lat': pos['lat'], 'lng': pos['lng']}
            deliveries, sin = _ai_tenant_orders(pedido_ids, cho_id=int(cho_id) if (cho_id and not pedido_ids) else None)
        else:
            clean = []
            for d in deliveries:
                pt = _ai_point(d)
                if not pt:
                    return jsonify({'success': False, 'error': 'Cada entrega necesita lat/lng numericos'}), 400
                clean.append({**d, **pt})
            deliveries = clean
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Parametros invalidos'}), 400
    if not origin:
        origin = {'lat': _AI_DEPOT[0], 'lng': _AI_DEPOT[1]}
    if not deliveries:
        return jsonify({'success': False, 'error': 'No hay entregas con coordenadas para optimizar',
                        'orders_without_coordinates': sin}), 400
    result = route_optimizer.optimize_route(origin, deliveries, constraints)
    result['mode'] = mode
    result['orders_without_coordinates'] = sin
    result['speed_basis'] = 'velocidad real de tu flota' if speed['avg_kmh'] else 'velocidad urbana de referencia'
    log_ai_decision('/api/ai/route', {'mode': mode, 'cho_id': cho_id, 'stops': len(deliveries)},
                    {'total_distance_km': result.get('total_distance_km'), 'stops': result.get('stops'),
                     'order': [s.get('id') for s in result.get('route', [])]}, 'nearest-neighbor+2opt')
    return jsonify({'success': True, 'result': result, 'data': result})


@app.route('/api/ai/batch-optimize', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_batch_optimize():
    """Optimiza rutas para TODOS los pedidos activos con coordenadas y los
    choferes activos del tenant (posicion y carga reales).
    Body: {"depot_lat": 19.43, "depot_lng": -99.13} (opcional)."""
    data = request.get_json(silent=True) or {}
    try:
        depot_lat = float(data.get('depot_lat', _AI_DEPOT[0]))
        depot_lng = float(data.get('depot_lng', _AI_DEPOT[1]))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'depot invalido'}), 400
    start_location = {'lat': depot_lat, 'lng': depot_lng}
    orders, sin = _ai_tenant_orders(None, estados=('PENDIENTE', 'ASIGNADO'))
    drivers = _ai_tenant_drivers(None, start_location)

    if not orders:
        return jsonify({'success': True, 'data': {'routes': {}, 'orders_without_coordinates': sin,
                                                  'summary': {'total_orders': 0, 'message': 'No hay pedidos pendientes con coordenadas'}}})
    if not drivers:
        return jsonify({'success': True, 'data': {'routes': {}, 'summary': {'total_orders': len(orders), 'drivers_used': 0, 'message': 'No hay choferes activos'}}})

    result = optimize_routes(orders, drivers, start_location)
    result['orders_without_coordinates'] = sin

    routes = result.get('routes', {})
    for driver_id, route_data in routes.items():
        for idx, stop in enumerate(route_data.get('route', [])):
            if 'id' in stop:
                try:
                    execute(
                        "INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) "
                        "VALUES (?, 'RUTA_OPTIMIZADA', 'AI', ?)",
                        [stop['id'], f"Posición #{idx} en ruta optimizada del chofer {driver_id}"]
                    )
                except Exception:
                    pass
    log_ai_decision('/api/ai/batch-optimize', {'orders': len(orders), 'drivers': len(drivers), 'depot': start_location},
                    result.get('summary'), 'nearest-neighbor+2opt')
    return jsonify({'success': True, 'data': result})


@app.route('/api/ai/route-stats', methods=['GET'])
@requiere_rol(*_AI_ROLES)
def ai_route_stats():
    """Estadísticas de optimización de rutas del tenant (solo SUS pedidos)."""
    emp_id = get_emp_id()
    hoy = datetime.now().strftime('%Y-%m-%d')
    try:
        today_routes = query(
            "SELECT COUNT(*) AS CNT FROM PEDIDO_HISTORIAL H JOIN PEDIDOS P ON P.PED_ID = H.PED_ID "
            "WHERE P.EMP_ID = ? AND H.HIS_ESTADO='RUTA_OPTIMIZADA' AND H.HIS_FECHA >= ?",
            [emp_id, hoy]
        )
        total_optimized = int(today_routes[0].get('CNT', 0) or 0) if today_routes else 0
    except Exception:
        total_optimized = 0
    pending = query("SELECT COUNT(*) AS CNT FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO IN ('PENDIENTE','ASIGNADO')", [emp_id])
    active_drivers = query("SELECT COUNT(*) AS CNT FROM CHOFERES WHERE EMP_ID=? AND CHO_ESTATUS='ACTIVO'", [emp_id])
    return jsonify({
        'success': True,
        'data': {
            'pending_orders': int(pending[0].get('CNT', 0) or 0) if pending else 0,
            'active_drivers': int(active_drivers[0].get('CNT', 0) or 0) if active_drivers else 0,
            'optimized_today': total_optimized
        }
    })


@app.route('/api/ai/assign', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_smart_assign():
    """Agente 2: sugiere el chofer optimo entre los choferes REALES del tenant
    (posicion, carga de pedidos ASIGNADO/EN_RUTA, calificacion y colonias
    habituales). Body: {"ped_id": X} o {"order": {pickup_lat, pickup_lng, zone}};
    "drivers": [{id}, ...] opcional para limitar a esos choferes del tenant.
    No asigna: para asignar usa POST /api/pedidos/<id>/asignar."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    order = dict(data.get('order') or {})
    ped_id = data.get('ped_id') or order.get('ped_id')
    try:
        if ped_id:
            p = _ai_get_pedido(emp_id, int(ped_id))
            if not p:
                return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
            pick = _ai_origen(p) or _ai_destino(p)
            order = {'ped_id': p['PED_ID'], 'pickup_lat': pick[0] if pick else None,
                     'pickup_lng': pick[1] if pick else None, 'zone': p.get('PED_DESTINO_COL') or ''}
        elif not _ai_point({'lat': order.get('pickup_lat'), 'lng': order.get('pickup_lng')}):
            return jsonify({'success': False, 'error': 'ped_id u order con pickup_lat/pickup_lng requeridos'}), 400
        ids = [int(d['id']) for d in (data.get('drivers') or []) if isinstance(d, dict) and d.get('id') is not None]
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Parametros invalidos'}), 400
    drivers = _ai_get_drivers(emp_id, ids=ids or None)
    if not drivers:
        return jsonify({'success': False, 'error': 'No hay choferes activos en tu empresa'}), 400
    result = smart_assignment.assign_order(order, drivers)
    result['drivers_considered'] = len(drivers)
    log_ai_decision('/api/ai/assign', {'ped_id': ped_id, 'drivers': len(drivers)},
                    {k: result.get(k) for k in ('driver_id', 'score', 'distance_km', 'reason')}, 'scoring-ponderado')
    return jsonify({'success': True, 'result': result, 'data': result})


@app.route('/api/ai/eta', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin', 'chofer')
def ai_predict_eta():
    """Agente 3: ETA con distancia real (haversine desde la posicion del
    chofer en TRACKING) y la velocidad/tiempos historicos del tenant.
    Body: {"ped_id": X} o {"origin": {...}, "destination": {...}}."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    ped_id = data.get('ped_id')
    origin = _ai_point(data.get('origin') or {})
    destination = _ai_point(data.get('destination') or {})
    source = 'body'
    if ped_id:
        try:
            p = _ai_get_pedido(emp_id, int(ped_id))
        except (TypeError, ValueError):
            p = None
        if p and g.rol == 'chofer':
            mine = _ai_chofer_of_user()
            if not mine or p.get('CHO_ID') is None or int(p['CHO_ID']) != mine:
                p = None
        if not p:
            return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
        d = _ai_destino(p)
        if not d:
            return jsonify({'success': False, 'error': 'El pedido no tiene coordenadas de destino'}), 400
        destination = {'lat': d[0], 'lng': d[1]}
        if not origin and p.get('CHO_ID'):
            pos = _ai_chofer_position(emp_id, int(p['CHO_ID']))
            if pos:
                origin, source = {'lat': pos['lat'], 'lng': pos['lng']}, f"chofer ({pos['source']})"
        if not origin:
            o = _ai_origen(p)
            if o:
                origin, source = {'lat': o[0], 'lng': o[1]}, 'origen del pedido'
    if not origin or not destination:
        return jsonify({'success': False, 'error': 'origin y destination (o ped_id con chofer/origen) requeridos'}), 400
    result = eta_predictor.predict_for_tenant(emp_id, origin, destination, data.get('context') or {})
    result['origin_source'] = source
    log_ai_decision('/api/ai/eta', {'ped_id': ped_id, 'origin': origin, 'destination': destination},
                    {k: result.get(k) for k in ('eta_minutes', 'distance_km', 'confidence')}, 'historico-tenant')
    return jsonify({'success': True, 'result': result, 'data': result})


@app.route('/api/ai/demand', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_demand_forecast():
    """Agente 5: pronostico de demanda con el historico REAL de PEDIDOS del
    tenant por hora, dia de la semana y zona (id/nombre de ZONA, colonia o CP;
    vacio = todas)."""
    data = request.get_json(silent=True) or {}
    zone = str(data.get('zone') or '')
    result = demand_forecaster.forecast_for_tenant(get_emp_id(), zone)
    log_ai_decision('/api/ai/demand', {'zone': zone},
                    {'orders_analyzed': result['basis']['orders_analyzed'],
                     'current_level': result['recommendations']['current_level']}, 'historico-tenant')
    return jsonify({'success': True, 'result': result, 'data': result})


@app.route('/api/ai/pricing', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_dynamic_pricing():
    """Agente 6: precio dinamico sobre la tarifa del tenant (ZONA_TARIFAS) y
    la demanda real del momento (demand_level "auto" o ausente)."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    order = dict(data.get('order') or {})
    ped_id = data.get('ped_id') or order.get('ped_id')
    if ped_id:
        try:
            p = _ai_get_pedido(emp_id, int(ped_id))
        except (TypeError, ValueError):
            p = None
        if not p:
            return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
        o, d = _ai_origen(p), _ai_destino(p)
        if o and d:
            order['distance_km'] = round(_ai_km(o[0], o[1], d[0], d[1]) * 1.3, 2)
        order.setdefault('weight_kg', float(p.get('PED_PESO_KG') or 1))
        order.setdefault('priority', (p.get('PED_PRIORIDAD') or 'normal').lower())
        order.setdefault('zone', (p.get('PED_DESTINO_COL') or '').lower())
    if not order:
        return jsonify({'error': 'order o ped_id requerido'}), 400
    demand_level = data.get('demand_level') or 'auto'
    demand_info = None
    if demand_level == 'auto':
        demand_info = _ai_demand_now(emp_id)
        demand_level = demand_info['level']
    servicio = {'express': 'EXPRESS', 'urgent': 'EXPRESS', 'urgente': 'EXPRESS'}.get(str(order.get('priority', '')).lower(), 'ESTANDAR')
    tariff = _ai_tariff(emp_id, servicio)
    result = dynamic_pricing.calculate_price(order, demand_level, tariff=tariff)
    if demand_info:
        result['demand_basis'] = demand_info
    log_ai_decision('/api/ai/pricing', {'ped_id': ped_id, 'order': order, 'demand_level': demand_level},
                    {'price': result.get('price'), 'tariff_source': result.get('tariff_source')}, 'tarifa-tenant')
    return jsonify({'success': True, 'result': result, 'data': result})


@app.route('/api/ai/fraud', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_fraud_detect():
    """Agente 7: riesgo de fraude con el historial REAL del cliente dentro del
    tenant (pedidos ultima hora, cancelados/fallidos, incidencias) y el ticket
    promedio del tenant. Body: {"ped_id": X} o {"order": {...}}."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    order = dict(data.get('order') or {})
    ped_id = data.get('ped_id') or order.get('ped_id')
    cli_id = None
    if ped_id:
        try:
            p = _ai_get_pedido(emp_id, int(ped_id))
        except (TypeError, ValueError):
            p = None
        if not p:
            return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
        cli_id = p.get('CLI_ID')
        order = {'total': float(p.get('PED_COSTO_TOTAL') or 0),
                 'address': ' '.join(str(p.get(k) or '') for k in ('PED_DESTINO_DIR', 'PED_DESTINO_COL', 'PED_DESTINO_CIUDAD')).strip(),
                 'phone': p.get('PED_CLIENTE_TELEFONO') or '', 'email': p.get('PED_CLIENTE_EMAIL') or ''}
    if not order:
        return jsonify({'error': 'order o ped_id requerido'}), 400
    history = _ai_customer_history(emp_id, phone=order.get('phone') or None, email=order.get('email') or None,
                                   cli_id=cli_id, exclude_ped_id=ped_id)
    history_source = 'tenant'
    if not history:
        history = data.get('customer_history') or {}
        history_source = 'body (simulacion)' if history else 'sin identificadores del cliente'
    stats = query("SELECT COUNT(*) AS N, AVG(PED_COSTO_TOTAL) AS A FROM PEDIDOS WHERE EMP_ID = ? AND PED_COSTO_TOTAL > 0", [emp_id])
    tenant_stats = {'orders': int(stats[0].get('N') or 0), 'avg_order_total': float(stats[0].get('A') or 0)} if stats else None
    result = fraud_detector.analyze_order(order, history, tenant_stats)
    result['customer_history'] = history
    result['history_source'] = history_source
    log_ai_decision('/api/ai/fraud', {'ped_id': ped_id, 'history_source': history_source},
                    {k: result.get(k) for k in ('risk_score', 'risk_level', 'risk_factors')}, 'reglas+historial-tenant')
    return jsonify({'success': True, 'result': result, 'data': result})


@app.route('/api/ai/sentiment', methods=['POST'])
@requiere_rol(*_AI_ROLES)
def ai_sentiment():
    """Agente 8: sentimiento. Body: {"text": "..."}, {"ped_id": X} (comentario
    del pedido) o {} (lote con los comentarios recientes de tus clientes)."""
    emp_id = get_emp_id()
    data = request.get_json(silent=True) or {}
    text = str(data.get('text') or '').strip()
    ped_id = data.get('ped_id')
    if text:
        result = sentiment_analyzer.analyze(text[:5000])
        src = 'texto'
    else:
        try:
            if ped_id:
                rows = query("SELECT PED_COMENTARIO FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?", [int(ped_id), emp_id])
            else:
                rows = query("SELECT PED_COMENTARIO FROM PEDIDOS WHERE EMP_ID = ? AND PED_COMENTARIO IS NOT NULL "
                             "AND PED_COMENTARIO <> '' ORDER BY PED_ID DESC LIMIT 100", [emp_id])
        except Exception:
            rows = []
        comments = [str(r.get('PED_COMENTARIO')) for r in rows if r.get('PED_COMENTARIO')]
        if not comments:
            return jsonify({'error': 'text requerido (no hay comentarios de clientes para analizar)'}), 400
        result = sentiment_analyzer.analyze(comments[0]) if ped_id else sentiment_analyzer.batch_analyze(comments)
        src = 'comentario del pedido' if ped_id else 'comentarios recientes del tenant'
    result['source'] = src
    log_ai_decision('/api/ai/sentiment', {'source': src, 'ped_id': ped_id, 'chars': len(text)},
                    {k: result.get(k) for k in ('sentiment', 'score', 'average_score', 'total')}, 'lexico')
    return jsonify({'success': True, 'result': result, 'data': result})


# ========================================
# FEATURE 5: MARKETPLACE DE CHOFERES
# ========================================
@app.route('/api/marketplace/drivers', methods=['GET'])
def marketplace_list_drivers():
    """Lista choferes disponibles para el marketplace (contratación on-demand)."""
    emp_id = get_emp_id()
    tipo = request.args.get('tipo', 'all')

    sql = "SELECT c.CHO_ID, c.CHO_NOMBRE, c.CHO_APELLIDO, c.CHO_TELEFONO, " \
          "c.CHO_ESTATUS, " \
          "c.CHO_TIPO " \
          "FROM CHOFERES c " \
          "WHERE c.EMP_ID=?"
    params = [emp_id]
    if tipo == 'disponible':
        sql += " AND c.CHO_ESTATUS='ACTIVO'"
    sql += " ORDER BY c.CHO_NOMBRE"

    drivers = query(sql, params)
    return jsonify({'success': True, 'data': drivers})


@app.route('/api/marketplace/assign', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def marketplace_assign():
    """Asignación inteligente de chofer a pedido con scoring."""
    emp_id = get_emp_id()
    data = request.json or {}
    ped_id = data.get('ped_id')
    cho_id = data.get('cho_id')

    if not ped_id:
        return jsonify({'success': False, 'error': 'ped_id required'}), 400

    pedido = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not pedido:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404

    if cho_id:
        # Direct assignment: el chofer tiene que ser de esta empresa, si no se le
        # colgaba una entrega (con direccion y telefono del cliente) al chofer de otro tenant.
        if not query("SELECT CHO_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id]):
            return jsonify({'success': False, 'error': 'Chofer no encontrado'}), 404
        execute("UPDATE PEDIDOS SET CHO_ID=?, PED_ESTADO='ASIGNADO' WHERE PED_ID=? AND EMP_ID=?",
                [cho_id, ped_id, emp_id])
        _ensure_entrega_row(ped_id, emp_id, cho_id)
        return jsonify({'success': True, 'message': f'Pedido {ped_id} asignado al chofer {cho_id}'})

    # Auto-assign: find best available driver
    drivers = query(
        "SELECT CHO_ID, CHO_NOMBRE, CHO_APELLIDO, "
        "COALESCE(CHO_LAT_ACTUAL, 0) as CHO_LAT_ACTUAL, COALESCE(CHO_LNG_ACTUAL, 0) as CHO_LNG_ACTUAL "
        "FROM CHOFERES WHERE EMP_ID=? AND CHO_ESTATUS='ACTIVO'",
        [emp_id]
    )
    if not drivers:
        return jsonify({'success': False, 'error': 'No hay choferes disponibles'}), 400

    p = pedido[0]
    p_lat = float(p.get('PED_LATITUD') or 19.4326)
    p_lng = float(p.get('PED_LONGITUD') or -99.1332)

    def dist(c):
        import math
        lat1 = math.radians(float(c.get('CHO_LAT_ACTUAL') or 19.4326))
        lon1 = math.radians(float(c.get('CHO_LNG_ACTUAL') or -99.1332))
        lat2 = math.radians(p_lat)
        lon2 = math.radians(p_lng)
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2)**2
        return 6371 * 2 * math.asin(math.sqrt(a))

    best = min(drivers, key=dist)
    execute("UPDATE PEDIDOS SET CHO_ID=?, PED_ESTADO='ASIGNADO' WHERE PED_ID=?", [best['CHO_ID'], ped_id])
    _ensure_entrega_row(ped_id, emp_id, best['CHO_ID'])
    return jsonify({
        'success': True,
        'assigned_to': best['CHO_ID'],
        'driver_name': f"{best['CHO_NOMBRE']} {best['CHO_APELLIDO']}",
        'distance_km': round(dist(best), 2)
    })


# ========================================
# FEATURE 6: E-COMMERCE INTEGRATIONS
# ========================================
@app.route('/api/ecommerce/integrations', methods=['GET'])
def ecommerce_integrations():
    """Lista integraciones e-commerce disponibles."""
    integrations = [
        {'id': 'shopify', 'name': 'Shopify', 'icon': '🛒', 'status': 'available', 'description': 'Sincroniza pedidos de Shopify automáticamente'},
        {'id': 'woocommerce', 'name': 'WooCommerce', 'icon': '🟣', 'status': 'available', 'description': 'Integra con tu tienda WordPress'},
        {'id': 'mercadolibre', 'name': 'MercadoLibre', 'icon': '🟡', 'status': 'available', 'description': 'Recibe pedidos de MercadoLibre'},
        {'id': 'amazon', 'name': 'Amazon', 'icon': '📦', 'status': 'available', 'description': 'Conecta con Amazon Marketplace'},
        {'id': 'custom_api', 'name': 'API Personalizada', 'icon': '🔌', 'status': 'available', 'description': 'Webhook para cualquier plataforma'},
    ]
    return jsonify({'success': True, 'data': integrations})


@app.route('/api/ecommerce/sync', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def ecommerce_sync():
    """Sincroniza un pedido desde una plataforma e-commerce."""
    emp_id = get_emp_id()
    data = request.json or {}
    platform = data.get('platform', 'custom')
    order_data = data.get('order', {})

    if not order_data:
        return jsonify({'success': False, 'error': 'order data required'}), 400
    limite = _limite_plan('pedidos_mes')
    if limite:
        return limite

    # Create pedido from e-commerce data
    numero = f"EC-{platform.upper()[:3]}-{int(__import__('time').time()) % 100000}"
    execute(
        '''INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO,
           PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD, PED_BULTOS, PED_COSTO_TOTAL,
           PED_FORMA_PAGO, PED_ESTADO, PED_TIPO_ENVIO)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDIENTE', 'ECOMMERCE')''',
        [emp_id, numero,
         order_data.get('customer_name', ''), order_data.get('phone', ''),
         order_data.get('address', ''), order_data.get('neighborhood', ''),
         order_data.get('city', ''), order_data.get('packages', 1),
         order_data.get('total', 0), order_data.get('payment_method', 'PREPAGO')]
    )
    return jsonify({'success': True, 'message': f'Pedido {numero} creado desde {platform}', 'numero': numero})


def ensure_ecommerce_webhook_tables():
    """Secreto HMAC por tenant y registro de pedidos externos (idempotencia)."""
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql([
            """CREATE TABLE IF NOT EXISTS ECOMMERCE_WEBHOOK_SECRETS (
                EMP_ID INTEGER PRIMARY KEY, EWS_SECRET TEXT NOT NULL,
                EWS_CREATED TIMESTAMP DEFAULT NOW(), EWS_ROTATED TIMESTAMP DEFAULT NOW())""",
            """CREATE TABLE IF NOT EXISTS ECOMMERCE_ORDERS_IN (
                EOI_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL, EOI_PLATFORM TEXT NOT NULL,
                EOI_EXTERNAL_ID TEXT NOT NULL, PED_ID INTEGER, PED_NUMERO TEXT,
                EOI_CREATED TIMESTAMP DEFAULT NOW(), UNIQUE (EMP_ID, EOI_PLATFORM, EOI_EXTERNAL_ID))""",
        ])
        return
    execute("""CREATE TABLE IF NOT EXISTS ECOMMERCE_WEBHOOK_SECRETS (
        EMP_ID INTEGER PRIMARY KEY, EWS_SECRET TEXT NOT NULL,
        EWS_CREATED TIMESTAMP DEFAULT CURRENT_TIMESTAMP, EWS_ROTATED TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    execute("""CREATE TABLE IF NOT EXISTS ECOMMERCE_ORDERS_IN (
        EOI_ID INTEGER PRIMARY KEY AUTOINCREMENT, EMP_ID INTEGER NOT NULL, EOI_PLATFORM TEXT NOT NULL,
        EOI_EXTERNAL_ID TEXT NOT NULL, PED_ID INTEGER, PED_NUMERO TEXT,
        EOI_CREATED TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE (EMP_ID, EOI_PLATFORM, EOI_EXTERNAL_ID))""")


try:
    ensure_ecommerce_webhook_tables()
except Exception as _ew_err:
    print(f'[DB] ecommerce webhook tables check skipped: {_ew_err}')


def _ecommerce_webhook_url(emp_id):
    base_url = os.environ.get('BASE_URL', request.host_url.rstrip('/'))
    return f'{base_url}/api/ecommerce/webhook?tenant={emp_id}'


@app.route('/api/ecommerce/webhook/secret', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def ecommerce_webhook_rotate_secret():
    """Genera (o rota) el secreto HMAC del webhook de pedidos del tenant. El
    secreto se muestra UNA sola vez; se guarda cifrado."""
    import secrets as _sec
    from field_crypto import encrypt
    emp_id = get_emp_id()
    secret = 'whsec_' + _sec.token_hex(32)
    existing = query("SELECT EMP_ID FROM ECOMMERCE_WEBHOOK_SECRETS WHERE EMP_ID=?", [emp_id])
    if existing:
        execute("UPDATE ECOMMERCE_WEBHOOK_SECRETS SET EWS_SECRET=?, EWS_ROTATED=CURRENT_TIMESTAMP WHERE EMP_ID=?",
                [encrypt(secret), emp_id])
    else:
        execute("INSERT INTO ECOMMERCE_WEBHOOK_SECRETS (EMP_ID, EWS_SECRET) VALUES (?, ?)", [emp_id, encrypt(secret)])
    log_audit('ecommerce_webhook_secret_rotated', None, 'ECOMMERCE_WEBHOOK_SECRETS', emp_id)
    return jsonify({
        'success': True,
        'secret': secret,
        'webhook_url': _ecommerce_webhook_url(emp_id),
        'instructions': ('Firma cada POST con HMAC-SHA256 del cuerpo crudo usando este secreto y mandalo en el '
                         'header X-Webhook-Signature: sha256=<hex> (tambien se acepta X-Shopify-Hmac-Sha256 en '
                         'base64). Incluye un id unico del pedido (order.id) para evitar duplicados. '
                         'Guarda el secreto: no se vuelve a mostrar.'),
    })


@app.route('/api/ecommerce/webhook/config', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def ecommerce_webhook_config():
    emp_id = get_emp_id()
    row = query("SELECT EWS_CREATED, EWS_ROTATED FROM ECOMMERCE_WEBHOOK_SECRETS WHERE EMP_ID=?", [emp_id])
    return jsonify({'success': True, 'configured': bool(row), 'webhook_url': _ecommerce_webhook_url(emp_id),
                    'rotated_at': str(row[0].get('EWS_ROTATED')) if row else None})


def _ecommerce_signature_ok(secret, raw_body):
    import base64
    import hashlib
    mac = _hmac.new(secret.encode(), raw_body, hashlib.sha256)
    sig = (request.headers.get('X-Webhook-Signature') or '').strip()
    if sig:
        sig = sig.split('=', 1)[1] if sig.lower().startswith('sha256=') else sig
        return _hmac.compare_digest(sig.lower(), mac.hexdigest())
    shop = (request.headers.get('X-Shopify-Hmac-Sha256') or '').strip()
    if shop:
        return _hmac.compare_digest(shop, base64.b64encode(mac.digest()).decode())
    return False


def _clean_str(v, n):
    return str(v).strip()[:n] if v is not None else ''


@app.route('/api/ecommerce/webhook', methods=['POST'])
@limiter.limit('120 per minute')
def ecommerce_webhook():
    """Webhook generico para recibir pedidos de cualquier plataforma.

    Publico (sin JWT) y autenticado por firma HMAC-SHA256 del cuerpo con el
    secreto del tenant (?tenant=<emp_id> o header X-Emp-Id). Antes exigia el
    JWT de un usuario (ninguna plataforma lo tiene) y dejaba que choferes o
    clientes crearan pedidos. Idempotente por id externo del pedido."""
    from field_crypto import decrypt
    try:
        emp_id = int(request.args.get('tenant') or request.headers.get('X-Emp-Id') or 0)
    except (TypeError, ValueError):
        emp_id = 0
    row = query("SELECT EWS_SECRET FROM ECOMMERCE_WEBHOOK_SECRETS WHERE EMP_ID=?", [emp_id]) if emp_id else []
    secret = decrypt(row[0]['EWS_SECRET']) if row else None
    raw = request.get_data(cache=True) or b''
    if not secret or not _ecommerce_signature_ok(secret, raw):
        return jsonify({'success': False, 'error': 'Firma invalida'}), 401
    try:
        data = json.loads(raw.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return jsonify({'success': False, 'error': 'JSON invalido'}), 400
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'JSON invalido'}), 400
    order = data.get('order', data.get('data', data))
    if not isinstance(order, dict):
        return jsonify({'success': False, 'error': 'order debe ser un objeto'}), 400
    platform = re.sub(r'[^a-z0-9_-]', '', (request.headers.get('X-Platform') or data.get('platform') or 'webhook').lower())[:20] or 'webhook'
    external_id = _clean_str(order.get('id') or order.get('external_id') or order.get('order_id') or order.get('order_number'), 100)
    nombre = _strip_html_tags(_clean_str(order.get('customer_name', order.get('name')), 200))
    direccion = order.get('address', order.get('shipping_address', ''))
    if isinstance(direccion, dict):
        direccion = ', '.join(str(direccion.get(k)) for k in ('address1', 'address2', 'city', 'zip') if direccion.get(k))
    direccion = _strip_html_tags(_clean_str(direccion, 500))
    telefono = _clean_str(order.get('phone', order.get('phone_number')), 30)
    errores = []
    if not external_id:
        errores.append('order.id (id unico del pedido en tu plataforma) requerido')
    if not nombre:
        errores.append('customer_name requerido')
    if not direccion:
        errores.append('address requerido')
    try:
        bultos = int(order.get('packages', order.get('quantity', 1)) or 1)
        total = float(order.get('total', order.get('amount', 0)) or 0)
        if not (1 <= bultos <= 1000) or not (0 <= total <= 10_000_000):
            raise ValueError
    except (TypeError, ValueError):
        errores.append('packages (1-1000) y total (>= 0) deben ser numericos')
        bultos, total = 1, 0
    if errores:
        return jsonify({'success': False, 'error': '; '.join(errores)}), 400

    prev = query("SELECT PED_ID, PED_NUMERO FROM ECOMMERCE_ORDERS_IN WHERE EMP_ID=? AND EOI_PLATFORM=? AND EOI_EXTERNAL_ID=?",
                 [emp_id, platform, external_id])
    if prev:
        return jsonify({'success': True, 'duplicate': True, 'numero': prev[0].get('PED_NUMERO'), 'ped_id': prev[0].get('PED_ID')})

    # Un reenvio del mismo pedido (arriba) no cuenta; un pedido nuevo si cuenta contra el plan.
    limite = _limite_plan('pedidos_mes', emp_id=emp_id)
    if limite:
        return limite

    import secrets as _sec
    numero = f"WH-{platform[:5].upper()}-{_sec.token_hex(4).upper()}"
    try:
        execute("INSERT INTO ECOMMERCE_ORDERS_IN (EMP_ID, EOI_PLATFORM, EOI_EXTERNAL_ID, PED_NUMERO) VALUES (?, ?, ?, ?)",
                [emp_id, platform, external_id, numero])
    except Exception:
        # Otro envio simultaneo del mismo pedido gano la carrera.
        prev = query("SELECT PED_ID, PED_NUMERO FROM ECOMMERCE_ORDERS_IN WHERE EMP_ID=? AND EOI_PLATFORM=? AND EOI_EXTERNAL_ID=?",
                     [emp_id, platform, external_id])
        return jsonify({'success': True, 'duplicate': True, 'numero': prev[0].get('PED_NUMERO') if prev else None})
    execute(
        '''INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO, PED_CLIENTE_EMAIL,
           PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD, PED_DESTINO_CP, PED_REFERENCIA,
           PED_BULTOS, PED_COSTO_TOTAL, PED_ESTADO, PED_TIPO_ENVIO, PED_FECHA_PEDIDO)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDIENTE', 'ECOMMERCE', ?)''',
        [emp_id, numero, nombre, telefono, _clean_str(order.get('email'), 200) or None, direccion,
         _clean_str(order.get('neighborhood'), 200) or None, _clean_str(order.get('city'), 100) or None,
         _clean_str(order.get('zip', order.get('cp')), 10) or None, f'{platform}:{external_id}'[:100],
         bultos, total, datetime.now().strftime('%Y-%m-%dT%H:%M:%S')]
    )
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_NUMERO=?", [emp_id, numero])
    if ped:
        execute("UPDATE ECOMMERCE_ORDERS_IN SET PED_ID=? WHERE EMP_ID=? AND EOI_PLATFORM=? AND EOI_EXTERNAL_ID=?",
                [ped[0]['PED_ID'], emp_id, platform, external_id])
    return jsonify({'success': True, 'numero': numero, 'ped_id': ped[0]['PED_ID'] if ped else None}), 201


# ========================================
# FEATURE 7: APP CLIENTE FINAL
# ========================================
def _pedido_por_token_publico(token):
    """(PED_ID, EMP_ID) para un token de tracking: CLIENTE_FINAL.CLIF_TOKEN_TRACKING
    (el que mandan las notificaciones) o el PED_TOKEN heredado."""
    from tracking_tokens import order_for_token
    found = order_for_token(token)
    if found:
        return found[0], found[1]
    if not token or len(str(token)) < 16 or len(str(token)) > 128:
        return None
    try:
        rows = query("SELECT PED_ID, EMP_ID FROM PEDIDOS WHERE PED_TOKEN=?", [token])
    except Exception:
        rows = []
    return (int(rows[0]['PED_ID']), int(rows[0]['EMP_ID'])) if rows else None


@app.route('/api/cliente/tracking/<token>', methods=['GET'])
@limiter.limit('60 per minute')
def cliente_tracking(token):
    """Tracking publico para el cliente final por token (sin JWT: antes la
    ruta decia ser publica pero el gate exigia token de sesion)."""
    found = _pedido_por_token_publico(token)
    if not found:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    ped_id, emp_id = found
    pedidos = query(
        "SELECT PED_ID, PED_NUMERO, PED_ESTADO, PED_DESTINO_DIR, PED_DESTINO_CIUDAD, "
        "PED_FECHA_PEDIDO, PED_FECHA_ENTREGA_REAL, "
        "PED_COSTO_TOTAL "
        "FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?",
        [ped_id, emp_id]
    )
    if not pedidos:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404

    p = pedidos[0]
    chofer = None
    if p.get('PED_ESTADO') in ('EN_RUTA', 'ASIGNADO'):
        ch = query(
            "SELECT c.CHO_NOMBRE, c.CHO_APELLIDO, c.CHO_TELEFONO "
            "FROM PEDIDOS p JOIN CHOFERES c ON p.CHO_ID = c.CHO_ID AND c.EMP_ID = p.EMP_ID WHERE p.PED_ID=? AND p.EMP_ID=?",
            [ped_id, emp_id]
        )
        if ch:
            chofer = ch[0]

    tracking_history = []
    try:
        tracking_history = query(
            "SELECT HIS_ESTADO, HIS_FECHA, HIS_OBSERVACIONES "
            "FROM PEDIDO_HISTORIAL WHERE PED_ID=? ORDER BY HIS_FECHA DESC LIMIT 20",
            [ped_id]
        )
    except Exception:
        pass

    # Etiquetas en el idioma de quien abre el enlace (su navegador o ?lang=);
    # si no lo dice, el de la empresa que hace el envio.
    import idiomas as _idiomas
    lang = _idiomas.idioma_de_pantalla() or _idiomas.de_accept_language(
        request.headers.get('Accept-Language')) or _idiomas.idioma_empresa(emp_id)
    request.environ['lastmile.idioma'] = lang
    return jsonify({
        'success': True,
        'idioma': lang,
        'dir': _idiomas.direccion(lang),
        'data': {
            'pedido': p,
            'chofer': chofer,
            'history': tracking_history,
            'status_labels': _idiomas.textos('seguimiento', lang),
        }
    })


def ensure_pedido_rating_columns():
    """PED_CALIFICACION / PED_COMENTARIO en SQLite y Postgres (idempotente)."""
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(["ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_CALIFICACION INTEGER",
                       "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_COMENTARIO TEXT"])
        return
    cols = {r['name'].upper() for r in query("PRAGMA table_info(PEDIDOS)")}
    if 'PED_CALIFICACION' not in cols:
        execute("ALTER TABLE PEDIDOS ADD COLUMN PED_CALIFICACION INTEGER")
    if 'PED_COMENTARIO' not in cols:
        execute("ALTER TABLE PEDIDOS ADD COLUMN PED_COMENTARIO TEXT")


try:
    ensure_pedido_rating_columns()
except Exception as _rc_err:
    print(f'[DB] rating columns check skipped: {_rc_err}')

_RATEABLE_STATES = ('ENTREGADO', 'NO_ENTREGADO', 'FALLIDO', 'DEVUELTO')


@app.route('/api/cliente/rate', methods=['POST'])
@limiter.limit('20 per minute')
def cliente_rate():
    """El cliente final califica su entrega con su token de tracking (publico)."""
    data = request.get_json(silent=True) or {}
    token = data.get('token')
    comment = str(data.get('comment') or '')[:1000]
    try:
        rating = int(data.get('rating') or 0)
    except (TypeError, ValueError):
        rating = 0
    if not token or not (1 <= rating <= 5):
        return jsonify({'success': False, 'error': 'token y rating (1 a 5) requeridos'}), 400

    found = _pedido_por_token_publico(token)
    if not found:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    ped_id, emp_id = found
    est = query("SELECT PED_ESTADO FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not est or (est[0].get('PED_ESTADO') or '') not in _RATEABLE_STATES:
        return jsonify({'success': False, 'error': 'Podras calificar cuando el pedido termine'}), 409

    execute("UPDATE PEDIDOS SET PED_CALIFICACION=?, PED_COMENTARIO=? WHERE PED_ID=? AND EMP_ID=?",
            [rating, comment, ped_id, emp_id])
    return jsonify({'success': True, 'message': 'Gracias por tu calificación'})


# ========================================
# FEATURE 8: LOGÍSTICA INVERSA
# ========================================
@app.route('/api/reverse-logistics', methods=['GET'])
def reverse_logistics_list():
    """Lista devoluciones y logística inversa."""
    emp_id = get_emp_id()
    estado = request.args.get('estado')

    sql = "SELECT * FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO='DEVUELTO'"
    params = [emp_id]
    if estado:
        sql += " AND PED_TIPO_ENVIO=?"
        params.append(estado)
    sql += " ORDER BY PED_FECHA_PEDIDO DESC LIMIT 100"

    try:
        returns = query(sql, params)
    except Exception:
        returns = []

    return jsonify({'success': True, 'data': returns})


@app.route('/api/reverse-logistics/create', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def reverse_logistics_create():
    """Crea una solicitud de logística inversa (devolución)."""
    emp_id = get_emp_id()
    data = request.json or {}
    ped_id_original = data.get('ped_id_original')
    motivo = data.get('motivo', 'cliente_solicita')

    if not ped_id_original:
        return jsonify({'success': False, 'error': 'ped_id_original required'}), 400

    original = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id_original, emp_id])
    if not original:
        return jsonify({'success': False, 'error': 'Pedido original no encontrado'}), 404

    limite = _limite_plan('pedidos_mes')
    if limite:
        return limite
    orig = original[0]
    numero = f"INV-{int(__import__('time').time()) % 100000}"

    execute(
        '''INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO,
           PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD, PED_BULTOS, PED_COSTO_TOTAL,
           PED_ESTADO, PED_TIPO_ENVIO)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 'PENDIENTE', ?)''',
        [emp_id, numero, orig.get('PED_CLIENTE_NOMBRE', ''), orig.get('PED_CLIENTE_TELEFONO', ''),
         orig.get('PED_DESTINO_DIR', ''), orig.get('PED_DESTINO_COL', ''), orig.get('PED_DESTINO_CIUDAD', ''),
         orig.get('PED_BULTOS', 1), f"INVOLUCRA:{motivo}"]
    )

    try:
        execute(
            "UPDATE PEDIDOS SET PED_ESTADO='DEVUELTO' WHERE PED_ID=?",
            [ped_id_original]
        )
    except Exception:
        pass

    return jsonify({'success': True, 'message': f'Devolución {numero} creada', 'numero': numero})


@app.route('/api/reverse-logistics/<int:return_id>/resolve', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def reverse_logistics_resolve(return_id):
    """Resuelve una devolución."""
    emp_id = get_emp_id()
    data = request.json or {}
    resolucion = data.get('resolucion', 'REEMBOLSADO')

    execute(
        "UPDATE PEDIDOS SET PED_ESTADO='RESUELTO', PED_NOTAS=? WHERE PED_ID=? AND EMP_ID=?",
        [resolucion, return_id, emp_id]
    )
    return jsonify({'success': True, 'message': f'Devolución {return_id} resuelta como {resolucion}'})


# ========================================
# FEATURE 9: PREDICTIVE ANALYTICS
# ========================================
@app.route('/api/analytics/demand-forecast', methods=['GET'])
def analytics_demand_forecast():
    """Pronóstico de demanda basado en datos históricos."""
    emp_id = get_emp_id()

    try:
        daily = query(
            "SELECT DATE(PED_FECHA_PEDIDO) as dia, COUNT(*) as pedidos, "
            "SUM(PED_COSTO_TOTAL) as ingresos "
            "FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '90 days' "
            "GROUP BY dia ORDER BY dia",
            [emp_id]
        )
    except Exception:
        daily = []

    # Calculate trends
    if len(daily) >= 7:
        recent_7 = sum(d.get('PEDIDOS', 0) for d in daily[-7:]) / 7
        prev_7 = sum(d.get('PEDIDOS', 0) for d in daily[-14:-7]) / 7 if len(daily) >= 14 else recent_7
        trend = ((recent_7 - prev_7) / max(prev_7, 1)) * 100
    else:
        recent_7 = 0
        trend = 0

    # Day-of-week analysis
    dow_counts = {}
    for d in daily:
        if d.get('dia'):
            try:
                dt = datetime.strptime(str(d['dia']), '%Y-%m-%d')
                dow = dt.strftime('%A')
                dow_counts[dow] = dow_counts.get(dow, 0) + (d.get('PEDIDOS', 0) or 0)
            except Exception:
                pass

    peak_day = max(dow_counts, key=dow_counts.get) if dow_counts else 'N/A'

    return jsonify({
        'success': True,
        'data': {
            'daily_trend': daily[-30:],
            'avg_daily_orders': round(recent_7, 1),
            'trend_pct': round(trend, 1),
            'peak_day': peak_day,
            'forecast_next_7': round(recent_7 * (1 + trend / 100), 0),
            'revenue_forecast': round(sum(d.get('INGRESOS', 0) or 0 for d in daily[-7:]) * (1 + trend / 100), 2)
        }
    })


@app.route('/api/analytics/performance', methods=['GET'])
def analytics_performance():
    """Métricas de rendimiento del tenant."""
    emp_id = get_emp_id()

    try:
        stats = query(
            "SELECT "
            "COUNT(*) as total_pedidos, "
            "SUM(CASE WHEN PED_ESTADO='ENTREGADO' THEN 1 ELSE 0 END) as entregados, "
            "SUM(CASE WHEN PED_ESTADO='FALLIDO' THEN 1 ELSE 0 END) as fallidos, "
            "SUM(CASE WHEN PED_ESTADO='EN_RUTA' THEN 1 ELSE 0 END) as en_ruta, "
            "SUM(PED_COSTO_TOTAL) as ingresos_totales, "
            "AVG(PED_CALIFICACION) as calificacion_promedio "
            "FROM PEDIDOS WHERE EMP_ID=? AND PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '30 days'",
            [emp_id]
        )
        s = stats[0] if stats else {}
    except Exception:
        s = {}

    delivered = s.get('ENTREGADOS', 0) or 0
    total = s.get('TOTAL_PEDIDOS', 0) or 0
    success_rate = (delivered / max(total, 1)) * 100

    return jsonify({
        'success': True,
        'data': {
            'total_orders_30d': total,
            'delivered': delivered,
            'in_transit': s.get('EN_RUTA', 0) or 0,
            'failed': s.get('FALLIDOS', 0) or 0,
            'success_rate': round(success_rate, 1),
            'revenue_30d': float(s.get('INGRESOS_TOTALES', 0) or 0),
            'avg_rating': round(float(s.get('CALIFICACION_PROMEDIO', 0) or 0), 1),
            'cost_per_delivery': round(float(s.get('INGRESOS_TOTALES', 0) or 0) / max(delivered, 1), 2)
        }
    })


@app.route('/api/analytics/heatmap', methods=['GET'])
def analytics_heatmap():
    """Datos de mapa de calor de entregas."""
    emp_id = get_emp_id()
    try:
        points = query(
            "SELECT PED_LATITUD as lat, PED_LONGITUD as lng, PED_ESTADO as status "
            "FROM PEDIDOS WHERE EMP_ID=? "
            "AND PED_LATITUD IS NOT NULL AND PED_LONGITUD IS NOT NULL "
            "AND PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '30 days'",
            [emp_id]
        )
    except Exception:
        points = []

    return jsonify({'success': True, 'data': points})


# ========================================
# FEATURE 10: GAMIFICACIÓN
# ========================================
@app.route('/api/gamification/leaderboard', methods=['GET'])
def gamification_leaderboard():
    """Leaderboard de choferes con puntos, badges y ranking."""
    emp_id = get_emp_id()

    try:
        drivers = query(
            "SELECT c.CHO_ID, c.CHO_NOMBRE, c.CHO_APELLIDO, "
            "COUNT(p.PED_ID) as total_entregas, "
            "SUM(CASE WHEN p.PED_ESTADO='ENTREGADO' THEN 1 ELSE 0 END) as entregas_exitosas, "
            "AVG(p.PED_CALIFICACION) as calificacion "
            "FROM CHOFERES c "
            "LEFT JOIN PEDIDOS p ON c.CHO_ID = p.CHO_ID AND p.PED_FECHA_PEDIDO >= CURRENT_DATE - INTERVAL '30 days' "
            "WHERE c.EMP_ID=? "
            "GROUP BY c.CHO_ID, c.CHO_NOMBRE, c.CHO_APELLIDO",
            [emp_id]
        )
    except Exception:
        drivers = []

    leaderboard = []
    for d in drivers:
        entregas = d.get('ENTREGAS_EXITOSAS', 0) or 0
        cal = float(d.get('CALIFICACION', 0) or 0)
        # Points: 10 per delivery + 5 per star rating
        puntos = entregas * 10 + int(cal * 5)

        badges = []
        if entregas >= 100:
            badges.append('🏆 Century Club')
        elif entregas >= 50:
            badges.append('â­ Gold Driver')
        elif entregas >= 10:
            badges.append('silver')
        if cal >= 4.5:
            badges.append('💎 Five Star')
        elif cal >= 4.0:
            badges.append('â­ Top Rated')
        if entregas >= 10 and cal >= 4.0:
            badges.append('🎯 Precision Pro')

        tasa_exito = (entregas / max(d.get('TOTAL_ENTREGAS', 1), 1)) * 100

        leaderboard.append({
            'cho_id': d['CHO_ID'],
            'nombre': f"{d['CHO_NOMBRE']} {d['CHO_APELLIDO']}",
            'entregas': entregas,
            'tasa_exito': round(tasa_exito, 1),
            'calificacion': round(cal, 1),
            'puntos': puntos,
            'badges': badges
        })

    leaderboard.sort(key=lambda x: x['puntos'], reverse=True)
    for i, d in enumerate(leaderboard):
        d['rank'] = i + 1

    return jsonify({'success': True, 'data': leaderboard})


@app.route('/api/gamification/challenges', methods=['GET'])
def gamification_challenges():
    """Retos/challenges activos para los choferes."""

    challenges = [
        {
            'id': 1,
            'title': '🔥 Racha de 7 días',
            'description': 'Entrega al menos 1 pedido cada día por 7 días consecutivos',
            'target': 7,
            'reward': '500 puntos',
            'type': 'streak'
        },
        {
            'id': 2,
            'title': 'â­ 5 Estrellas',
            'description': 'Mantén calificación promedio de 5.0 por una semana',
            'target': 5.0,
            'reward': '1000 puntos + Badge Diamante',
            'type': 'rating'
        },
        {
            'id': 3,
            'title': '📦 50 Entregas',
            'description': 'Completa 50 entregas este mes',
            'target': 50,
            'reward': '2000 puntos + Badge Oro',
            'type': 'volume'
        },
        {
            'id': 4,
            'title': 'âš¡ Express Champion',
            'description': 'Completa 10 entregas express en un solo día',
            'target': 10,
            'reward': '750 puntos',
            'type': 'daily'
        },
        {
            'id': 5,
            'title': '🎯 100% Éxito',
            'description': 'Mantén 100% tasa de entrega exitosa por 50 pedidos',
            'target': 50,
            'reward': '1500 puntos + Badge Precision',
            'type': 'accuracy'
        }
    ]

    return jsonify({'success': True, 'data': challenges})


@app.route('/api/gamification/achievements/<int:cho_id>', methods=['GET'])
def gamification_achievements(cho_id):
    """Logro de un chofer específico."""
    emp_id = get_emp_id()

    try:
        stats = query(
            "SELECT "
            "COUNT(*) as total, "
            "SUM(CASE WHEN PED_ESTADO='ENTREGADO' THEN 1 ELSE 0 END) as entregas, "
            "AVG(PED_CALIFICACION) as cal "
            "FROM PEDIDOS WHERE CHO_ID=? AND EMP_ID=?",
            [cho_id, emp_id]
        )
        s = stats[0] if stats else {}
    except Exception:
        s = {}

    entregas = s.get('ENTREGAS', 0) or 0
    cal = float(s.get('CAL', 0) or 0)
    puntos = entregas * 10 + int(cal * 5)

    all_badges = []
    if entregas >= 10:
        all_badges.append({'id': 'rookie', 'name': '🚀 Rookie', 'desc': '10+ entregas'})
    if entregas >= 50:
        all_badges.append({'id': 'gold', 'name': 'â­ Gold Driver', 'desc': '50+ entregas'})
    if entregas >= 100:
        all_badges.append({'id': 'century', 'name': '🏆 Century Club', 'desc': '100+ entregas'})
    if entregas >= 500:
        all_badges.append({'id': 'legend', 'name': '👑 Legend', 'desc': '500+ entregas'})
    if cal >= 4.0:
        all_badges.append({'id': 'top_rated', 'name': '💎 Top Rated', 'desc': '4.0+ stars'})
    if cal >= 4.5:
        all_badges.append({'id': 'five_star', 'name': '🌟 Five Star', 'desc': '4.5+ stars'})

    return jsonify({
        'success': True,
        'data': {
            'cho_id': cho_id,
            'puntos': puntos,
            'entregas': entregas,
            'calificacion': round(cal, 1),
            'badges': all_badges,
            'next_badge': '🏆 Century Club' if entregas < 100 else '👑 Legend' if entregas < 500 else 'Max level!'
        }
    })


# ========================================
# DEBUG: DB Table Status
# ========================================
@app.route('/api/debug/db-tables', methods=['GET'])
@requiere_superadmin
def debug_db_tables():
    """Check which tables exist in the DB."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'error': 'No auth'}), 401
    results = {}
    # Check all tables the system needs
    all_tables = [
        'PEDIDOS', 'CHOFERES', 'USUARIOS', 'EMPRESAS', 'CLIENTES_LM',
        'VEHICULOS', 'TRACKING', 'PEDIDO_HISTORIAL', 'INCIDENCIAS',
        'DRIVER_CASH_HOLDINGS', 'DRIVER_SETTLEMENTS', 'SETTLEMENT_LINE_ITEMS',
        'NOTIFICACIONES', 'LEGAL_ACCEPTANCE', 'TENANT_FISCAL_CONFIG',
        'PUSH_SUBSCRIPTIONS', 'TENANT_PAYMENT_METHODS', 'FISCAL_INVOICES'
    ]
    for tbl in all_tables:
        try:
            rows = query(f"SELECT COUNT(*) as cnt FROM {tbl}", [])
            results[tbl] = {'exists': True, 'count': rows[0].get('CNT', 0) if rows else 0}
        except Exception as e:
            results[tbl] = {'exists': False, 'error': str(e)[:150]}
    # Check views
    for vw in ['V_PEDIDOS_COMPLETO', 'V_DASHBOARD_RESUMEN', 'V_RENDIMIENTO_CHOFERES',
               'V_ESTADO_FLOTA', 'V_COSTOS_RUTA', 'V_TOP_CLIENTES', 'V_KPI_CONSOLIDADO']:
        try:
            rows = query(f"SELECT COUNT(*) as cnt FROM {vw}", [])
            results[f'VIEW:{vw}'] = {'exists': True, 'count': rows[0].get('CNT', 0) if rows else 0}
        except Exception as e:
            results[f'VIEW:{vw}'] = {'exists': False, 'error': str(e)[:150]}
    # Check PEDIDOS columns
    try:
        cols = query("SELECT column_name FROM information_schema.columns WHERE table_name='pedidos' ORDER BY ordinal_position", [])
        results['PEDIDOS_COLUMNS'] = [c['column_name'] for c in cols]
    except Exception as e:
        results['PEDIDOS_COLUMNS'] = str(e)[:200]
    return jsonify({'success': True, 'tables': results})

# ========================================
# SUPPORT TICKETS (Feature: Soporte)
# ========================================


@app.route('/api/tickets', methods=['GET'])
@requiere_auth
def list_tickets():
    """List tickets for current tenant. Admin/superadmin ven todos los tickets del
    tenant; el resto de roles solo ven los tickets que ellos mismos crearon."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'No tenant'}), 400
    estado = request.args.get('estado')
    prioridad = request.args.get('prioridad')
    sql = "SELECT * FROM TICKETS WHERE EMP_ID=?"
    params = [emp_id]
    todas = g.rol == 'superadmin' and not request.args.get('emp_id')
    if todas:
        # Soporte de la plataforma (panel SaaS): los tickets de TODAS las empresas,
        # con su nombre. Antes solo veia los de su propia empresa y nunca los de
        # sus clientes.
        sql = ("SELECT T.*, E.EMP_NOMBRE FROM TICKETS T LEFT JOIN EMPRESAS E ON E.EMP_ID = T.EMP_ID "
               "WHERE 1=1")
        params = []
    elif g.rol not in ('admin', 'superadmin'):
        sql += " AND TICKET_CREADO_POR=?"
        params.append(g.usu_id)
    if estado:
        sql += " AND TICKET_ESTADO=?"
        params.append(estado)
    if prioridad:
        sql += " AND TICKET_PRIORIDAD=?"
        params.append(prioridad)
    sql += " ORDER BY TICKET_FECHA_CREACION DESC"
    if todas:
        sql += " LIMIT 500"
    tickets = query(sql, params)
    return jsonify({'success': True, 'tickets': tickets, 'total': len(tickets)})


@app.route('/api/ayuda/contacto', methods=['POST'])
@limiter.limit("8 per hour")
def ayuda_contacto():
    """Formulario y chat del centro de ayuda (ayuda-cliente.html).

    Antes decia "Mensaje enviado" y "Un agente te atendera en breve" sin enviar
    nada. Ahora el mensaje llega de verdad: si viene el token de rastreo del
    envio (o el dominio propio de la empresa) se abre un ticket en Soporte de
    esa empresa y se le avisa por correo; si no, va por correo al soporte de la
    plataforma (SOPORTE_EMAIL). Si no se puede entregar, se dice."""
    d = request.get_json(silent=True) or {}
    nombre = str(d.get('nombre') or '').strip()[:120]
    email = str(d.get('email') or '').strip()[:160]
    asunto = str(d.get('asunto') or '').strip()[:160] or 'Centro de ayuda'
    mensaje = str(d.get('mensaje') or '').strip()[:4000]
    canal = 'CHAT' if str(d.get('canal') or '').upper() == 'CHAT' else 'FORMULARIO'
    prioridad = str(d.get('prioridad') or 'MEDIA').strip().upper()
    if prioridad not in ('BAJA', 'MEDIA', 'ALTA', 'CRITICA'):
        prioridad = 'MEDIA'
    token = str(d.get('token') or '').strip()[:128]
    if not mensaje:
        return jsonify({'success': False, 'error': 'Escribe tu mensaje'}), 400
    if email and not _EMAIL_RE.match(email):
        return jsonify({'success': False, 'error': 'Email invalido'}), 400
    emp_id, ped_id = None, None
    if token:
        par = _pedido_por_token_publico(token)
        if par:
            ped_id, emp_id = par
    if emp_id is None:
        try:
            from paneles import branding_for
            b = branding_for(host=request.host.split(':')[0])
            emp_id = b.get('emp_id') if b else None
        except Exception:
            emp_id = None
    if not email and emp_id is None:
        return jsonify({'success': False, 'error': 'Deja tu email para poder responderte'}), 400
    numero = None
    if ped_id:
        fila = query('SELECT PED_NUMERO FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?', [ped_id, emp_id])
        numero = fila[0].get('PED_NUMERO') if fila else None
    detalle = '\n'.join(x for x in [
        f'Canal: {canal}', f'Nombre: {nombre}' if nombre else '', f'Email: {email}' if email else '',
        f'Envio: {numero or ped_id}' if ped_id else '', '', mensaje] if x is not None)
    from html import escape as _esc
    cuerpo_html = '<pre style="font-family:inherit;white-space:pre-wrap">' + _esc(detalle) + '</pre>'
    ticket = None
    if emp_id:
        import secrets as _sec
        ticket = f'TKT-{emp_id}-C{_sec.token_hex(3).upper()}'
        try:
            execute("INSERT INTO TICKETS (EMP_ID, TICKET_NUM, TICKET_ASUNTO, TICKET_DESCRIPCION, TICKET_PRIORIDAD, "
                    "TICKET_CATEGORIA) VALUES (?, ?, ?, ?, ?, 'CLIENTE_FINAL')",
                    [emp_id, ticket, asunto, detalle, prioridad])
        except Exception as e:
            app.logger.error(f'[AYUDA] ticket no guardado emp={emp_id}: {e}')
            ticket = None
        try:
            dest = query('SELECT EMP_EMAIL FROM EMPRESAS WHERE EMP_ID=?', [emp_id])
            dest = dest[0].get('EMP_EMAIL') if dest else ''
            if dest:
                from notification_service import email_service
                email_service.send(to=dest, subject=f'[{ticket or "Ayuda"}] {asunto}', html_body=cuerpo_html)
        except Exception as e:
            app.logger.warning(f'[AYUDA] aviso por correo a la empresa omitido: {e}')
        if ticket:
            return jsonify({'success': True, 'ticket': ticket, 'message': 'Mensaje enviado. Te responderemos pronto.'})
    destino = (os.environ.get('SOPORTE_EMAIL') or '').strip()
    enviado = False
    if destino:
        try:
            from notification_service import email_service
            r = email_service.send(to=destino, subject=f'[Centro de ayuda] {asunto}', html_body=cuerpo_html) or {}
            enviado = bool(r.get('success'))
        except Exception as e:
            app.logger.warning(f'[AYUDA] correo a soporte fallo: {e}')
    if not enviado:
        app.logger.error('[AYUDA] mensaje del centro de ayuda NO entregado (sin empresa ni SOPORTE_EMAIL que funcione)')
        return jsonify({'success': False, 'error': 'No pudimos enviar tu mensaje. Intenta mas tarde.'}), 503
    return jsonify({'success': True, 'message': 'Mensaje enviado. Te responderemos pronto.'})


@app.route('/api/tickets', methods=['POST'])
@requiere_auth
def create_ticket():
    """Create a new support ticket."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'No tenant'}), 400
    data = request.get_json(force=True, silent=True) or {}
    asunto = data.get('asunto', '').strip()
    if not asunto:
        return jsonify({'success': False, 'error': 'asunto requerido'}), 400
    desc = data.get('descripcion', '')
    prioridad = data.get('prioridad', 'MEDIA')
    categoria = data.get('categoria', 'GENERAL')
    ident = current_identity() or {}
    user_id = ident.get('usu_id')
    # Antes abria una conexion psycopg2 aparte (con sslmode=require forzado):
    # en SQLite y en un Postgres local sin SSL el ticket nunca se guardaba.
    try:
        r = query("SELECT COUNT(*) AS N FROM TICKETS WHERE EMP_ID=?", [emp_id])
        num = int((r[0].get('N', r[0].get('n', 0)) if r else 0) or 0) + 1
        ticket_num = f"TKT-{emp_id}-{num:05d}"
        while query("SELECT TICKET_ID FROM TICKETS WHERE TICKET_NUM=?", [ticket_num]):
            num += 1
            ticket_num = f"TKT-{emp_id}-{num:05d}"
        execute(
            "INSERT INTO TICKETS (EMP_ID, TICKET_NUM, TICKET_ASUNTO, TICKET_DESCRIPCION, "
            "TICKET_PRIORIDAD, TICKET_CATEGORIA, TICKET_CREADO_POR) VALUES (?,?,?,?,?,?,?)",
            [emp_id, ticket_num, asunto, desc, prioridad, categoria, user_id]
        )
    except Exception as e:
        print(f'[TICKETS] INSERT error: {e}')
        return jsonify({'success': False, 'error': 'Error creating ticket'}), 500
    return jsonify({'success': True, 'ticket_num': ticket_num, 'message': 'Ticket creado'})


@app.route('/api/tickets/<int:ticket_id>', methods=['GET'])
@requiere_auth
def get_ticket(ticket_id):
    """Get ticket detail. Admin/superadmin ven cualquier ticket del tenant;
    el resto de roles solo el suyo propio."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'No tenant'}), 400
    if g.rol == 'superadmin':
        tickets = query("SELECT * FROM TICKETS WHERE TICKET_ID=?", [ticket_id])
    else:
        tickets = query("SELECT * FROM TICKETS WHERE TICKET_ID=? AND EMP_ID=?", [ticket_id, emp_id])
    if not tickets:
        return jsonify({'success': False, 'error': 'Ticket no encontrado'}), 404
    if g.rol not in ('admin', 'superadmin') and tickets[0].get('TICKET_CREADO_POR') != g.usu_id:
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    return jsonify({'success': True, 'ticket': tickets[0]})


@app.route('/api/tickets/<int:ticket_id>', methods=['PUT'])
@requiere_rol('admin', 'superadmin')
def update_ticket(ticket_id):
    """Update ticket status, assignment, or response."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'No tenant'}), 400
    data = request.get_json(force=True, silent=True) or {}
    updates = []
    params = []
    for field, db_col in [('estado', 'TICKET_ESTADO'), ('prioridad', 'TICKET_PRIORIDAD'),
                          ('asignado_a', 'TICKET_ASIGNADO_A'), ('respuesta', 'TICKET_RESPUESTA')]:
        if field in data:
            updates.append(f"{db_col}=?")
            params.append(data[field])
    if 'estado' in data and data['estado'] in ('CERRADO', 'RESUELTO'):
        updates.append("TICKET_FECHA_CIERRE=NOW()")
    if updates:
        updates.append("TICKET_FECHA_ACTUALIZACION=NOW()")
        if g.rol == 'superadmin':
            params.append(ticket_id)
            execute(f"UPDATE TICKETS SET {', '.join(updates)} WHERE TICKET_ID=?", params)
        else:
            params.extend([ticket_id, emp_id])
            execute(f"UPDATE TICKETS SET {', '.join(updates)} WHERE TICKET_ID=? AND EMP_ID=?", params)
    return jsonify({'success': True, 'message': 'Ticket actualizado'})


@app.route('/api/tickets/stats', methods=['GET'])
@requiere_rol('admin', 'superadmin')
def ticket_stats():
    """Ticket statistics for the tenant."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'success': False, 'error': 'No tenant'}), 400
    stats = query(
        "SELECT TICKET_ESTADO, COUNT(*) as cnt FROM TICKETS WHERE EMP_ID=? GROUP BY TICKET_ESTADO",
        [emp_id]
    )
    by_priority = query(
        "SELECT TICKET_PRIORIDAD, COUNT(*) as cnt FROM TICKETS WHERE EMP_ID=? GROUP BY TICKET_PRIORIDAD",
        [emp_id]
    )
    return jsonify({'success': True, 'by_estado': stats, 'by_prioridad': by_priority})


@app.route('/api/debug/ensure-cod', methods=['POST'])
@requiere_superadmin
def debug_ensure_cod():
    """Force re-run ensure_cod_columns and report results."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'error': 'No auth'}), 401
    logs = []
    old_stdout = sys.stdout
    sys.stdout = captured = io.StringIO()
    try:
        ensure_cod_columns()
    except Exception as e:
        print(f'EXCEPTION: {e}')
    sys.stdout = old_stdout
    logs = captured.getvalue().split('\n')
    return jsonify({'success': True, 'logs': [ln for ln in logs if ln.strip()]})


@app.route('/api/debug/force-gps', methods=['POST'])
@requiere_superadmin
def debug_force_gps():
    """Force add GPS columns and report results."""
    emp_id = get_emp_id()
    if not emp_id:
        return jsonify({'error': 'No auth'}), 401
    if not USE_POSTGRES:
        return jsonify({'error': 'Not PostgreSQL'}), 400
    import psycopg2
    url = os.environ.get('DATABASE_URL', '')
    if 'sslmode' not in url:
        url += '&sslmode=require' if '?' in url else '?sslmode=require'
    results = {}
    ddl_list = [
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_LATITUD REAL",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_LONGITUD REAL",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_TOKEN TEXT",
        "ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_MONEDA TEXT DEFAULT 'MXN'",
        "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_LAT_ACTUAL REAL",
        "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_LNG_ACTUAL REAL",
        """CREATE TABLE IF NOT EXISTS TICKETS (
            TICKET_ID SERIAL PRIMARY KEY,
            EMP_ID INTEGER NOT NULL,
            TICKET_NUM TEXT UNIQUE,
            TICKET_ASUNTO TEXT NOT NULL,
            TICKET_DESCRIPCION TEXT,
            TICKET_ESTADO TEXT DEFAULT 'ABIERTO',
            TICKET_PRIORIDAD TEXT DEFAULT 'MEDIA',
            TICKET_CATEGORIA TEXT DEFAULT 'GENERAL',
            TICKET_CREADO_POR INTEGER,
            TICKET_ASIGNADO_A INTEGER,
            TICKET_FECHA_CREACION TIMESTAMP DEFAULT NOW(),
            TICKET_FECHA_ACTUALIZACION TIMESTAMP DEFAULT NOW(),
            TICKET_FECHA_CIERRE TIMESTAMP,
            TICKET_RESPUESTA TEXT)""",
    ]
    conn = None
    try:
        conn = psycopg2.connect(url, connect_timeout=10)
        conn.autocommit = True
        cur = conn.cursor()
        for ddl in ddl_list:
            try:
                cur.execute(ddl)
                tbl = ddl.split('IF NOT EXISTS')[1].split()[0].strip()
                results[tbl] = 'OK'
            except Exception as e:
                tbl = ddl.split('IF NOT EXISTS')[1].split()[0].strip()
                results[tbl] = f'ERROR: {e}'
        # Check existing columns
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='pedidos' AND column_name IN ('ped_latitud','ped_longitud','ped_token','ped_moneda') ORDER BY column_name")
        results['pedidos_has_cols'] = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name='choferes' AND column_name IN ('cho_lat_actual','cho_lng_actual') ORDER BY column_name")
        results['choferes_has_cols'] = [r[0] for r in cur.fetchall()]
    except Exception as e:
        results['_connection'] = str(e)
    finally:
        if conn and not conn.closed:
            conn.close()
    return jsonify({'success': True, 'ddl_results': results})


# ========================================
# INICIAR SERVIDOR
# ========================================
if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    env = os.environ.get('FLASK_ENV', 'development')
    ssl_enabled = os.path.exists(os.path.join(DATA_DIR, 'cert.pem')) if 'DATA_DIR' in dir() else False
    db_info = get_db_info()

    print()
    print('  ========================================')
    print('  LAST MILE DELIVERY API v3.0.0')
    print('  ========================================')
    print(f'  Puerto:     {port}')
    print(f'  Entorno:    {env}')
    print(f'  Database:   {db_info["type"]} ({db_info.get("path", db_info.get("url", ""))})')
    print(f'  HTTPS:      {"ACTIVO" if ssl_enabled else "NO (HTTP)"}')
    print('  Rate Limit: 200/min general, 10/min auth')
    print(f'  CORS:       {"Restringido" if ALLOWED_ORIGINS != ["*"] else "ABIERTO"}')
    print(f'  Logs:       {LOG_DIR}')
    print('  ========================================')
    print()

    request_logger.info(f'Server starting on port {port} (env={env}, db={db_info["type"]})')

    if ssl_enabled:
        cert_path = os.path.join(DATA_DIR, 'cert.pem')
        key_path = os.path.join(DATA_DIR, 'key.pem')
        socketio.run(app, host='0.0.0.0', port=port, debug=False, ssl_context=(cert_path, key_path))
    else:
        socketio.run(app, host='0.0.0.0', port=port, debug=False)
