"""
Mobile API layer for Last Mile Chofer and Cliente apps.
Bridges the mobile clients to the existing PEDIDOS/ENTREGAS/CHOFERES schema.
"""
from flask import Blueprint, request, jsonify, g
from db import query, execute
from auth import requiere_auth, requiere_rol
from security import hash_password, validate_password_strength
from datetime import datetime, timedelta
import math
import time

mobile_bp = Blueprint('mobile_api', __name__)


def _emp_id():
    return getattr(g, 'emp_id', None)


def _evidence_urls(row):
    """URLs reales de evidencia de un pedido, para la app del chofer.

    Fuentes: ENTREGAS.ENT_EVIDENCIA (campo que usa la PWA) y las entradas
    'Fotos: <urls>' de PEDIDO_HISTORIAL (donde el guarda base64 de la app nativa
    registra todas las fotos subidas). Solo se devuelven URLs http(s)."""
    ped_id = row.get('PED_ID') if row else None
    if not ped_id:
        return []
    emp_id = row.get('EMP_ID') or _emp_id()
    urls = []

    def add(text):
        for token in str(text or '').split():
            if token.startswith(('http://', 'https://')) and token not in urls:
                urls.append(token)

    try:
        if emp_id:
            rows = query("SELECT ENT_EVIDENCIA FROM ENTREGAS WHERE PED_ID=? AND EMP_ID=?",
                         [ped_id, emp_id])
            for r in rows:
                add(r.get('ENT_EVIDENCIA'))
        hist = query(
            "SELECT HIS_OBSERVACIONES FROM PEDIDO_HISTORIAL WHERE PED_ID=? ORDER BY HIS_ID",
            [ped_id],
        )
        for h in hist:
            obs = str(h.get('HIS_OBSERVACIONES') or '')
            if obs.startswith('Fotos:'):
                add(obs)
    except Exception:
        pass
    return urls


def _haversine_km(lat1, lon1, lat2, lon2):
    """Distancia aproximada en km entre dos puntos, o None si coords invalidas."""
    try:
        lat1, lon1, lat2, lon2 = [float(v) for v in (lat1, lon1, lat2, lon2)]
    except (TypeError, ValueError):
        return None
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1))
         * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def _calculate_shipping_cost(emp_id, service, peso_kg, valor_declarado,
                             dest_lat, dest_lon, dest_text=''):
    """Calcula el costo SOLO en el servidor; ignora estimated_cost del cliente.

    1) Si el tenant tiene ZONAS/ZONA_TARIFAS activas para el servicio, se aplica
       la tarifa de la zona del destino: base + por kg + por km + seguro, con el
       monto minimo configurado. 2) Sin tarifas configuradas, regla simple:
       max(35, 85 + 2*kg + 8.5*km), usando 5 km si no hay coordenadas."""
    distancia_km = 5.0
    zona = None
    try:
        zonas = query("SELECT * FROM ZONAS WHERE ZON_EMP_ID=? AND COALESCE(ZON_ACTIVO,'S')='S'",
                      [emp_id])
    except Exception:
        zonas = []
    if zonas:
        scored = []
        for z in zonas:
            if (dest_lat is not None and dest_lon is not None
                    and z.get('ZON_CENTRO_LAT') is not None and z.get('ZON_CENTRO_LNG') is not None):
                d = _haversine_km(dest_lat, dest_lon, z['ZON_CENTRO_LAT'], z['ZON_CENTRO_LNG'])
                if d is not None:
                    scored.append((d, z))
        if scored:
            dentro = [(d, z) for d, z in scored if d <= float(z.get('ZON_RADIO_KM') or 0)]
            zona = (dentro or scored)[0][1]
        if zona is None:
            texto = (dest_text or '').lower()
            for z in zonas:
                nombre = (z.get('ZON_NOMBRE') or '').lower()
                if nombre and nombre in texto:
                    zona = z
                    break
        if zona is None and len(zonas) == 1:
            zona = zonas[0]
    if zona is not None:
        try:
            tarifas = query(
                "SELECT * FROM ZONA_TARIFAS WHERE ZTA_ZON_ID=? AND ZTA_EMP_ID=? "
                "AND ZTA_SERVICIO=? AND COALESCE(ZTA_ACTIVO,'S')='S' ORDER BY ZTA_ID LIMIT 1",
                [zona['ZON_ID'], emp_id, service],
            )
        except Exception:
            tarifas = []
        if tarifas:
            t = tarifas[0]
            total = (float(t.get('ZTA_MONTO_BASE') or 0)
                     + peso_kg * float(t.get('ZTA_MONTO_POR_KG') or 0)
                     + distancia_km * float(t.get('ZTA_MONTO_POR_KM') or 0))
            if valor_declarado > 0:
                total += valor_declarado * float(t.get('ZTA_SEGURO_PCT') or 0) / 100.0
            return round(max(total, float(t.get('ZTA_MONTO_MINIMO') or 0)), 2)
    return round(max(35.0, 85.0 + 2.0 * peso_kg + 8.5 * distancia_km), 2)


def _upload_evidence_photos(evidence, emp_id, ped_id):
    """Sube evidencia base64 (data:image/... o base64 puro) a Supabase Storage
    y devuelve las URLs publicas. Las entradas que sean URIs locales (file://)
    se ignoran (no hay binario que subir). Best-effort: si el storage no esta
    configurado, devuelve lista vacia y el caller registra solo el conteo."""
    urls = []
    try:
        from storage_service import upload_evidencia
    except Exception:
        return urls
    for item in (evidence or [])[:6]:  # tope de 6 fotos por entrega
        if not isinstance(item, str) or not item:
            continue
        content_type = 'image/jpeg'
        b64 = item
        has_data_prefix = item.startswith('data:')
        if has_data_prefix:
            try:
                header, b64 = item.split(',', 1)
                if 'image/' in header:
                    content_type = header.split(';')[0].split(':')[1] or content_type
            except ValueError:
                continue
        elif item.startswith(('http://', 'https://', 'file://')):
            # URI local o URL ya existente: conservar URLs http(s) tal cual
            if item.startswith('http'):
                urls.append(item)
            continue
        elif len(item) < 100:
            # base64 suelto demasiado corto para ser una imagen real
            continue
        if not b64:
            continue
        url = upload_evidencia(b64, content_type, emp_id, ped_id)
        if url:
            urls.append(url)
    return urls


def _chofer_profile():
    """Resolve CHOFERES row for the logged-in user (auto-link by email if needed)."""
    emp_id = _emp_id()
    usu_id = getattr(g, 'usu_id', None)
    rows = query(
        "SELECT * FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?",
        [usu_id, emp_id],
    )
    if rows:
        return rows[0]

    # Auto-link by email
    user = query("SELECT USU_EMAIL, USU_NOMBRE FROM USUARIOS WHERE USU_ID=?", [usu_id])
    email = (user[0].get('USU_EMAIL') or '').strip().lower() if user else ''
    if email:
        by_email = query(
            "SELECT * FROM CHOFERES WHERE EMP_ID=? AND LOWER(COALESCE(CHO_EMAIL,''))=?",
            [emp_id, email],
        )
        if by_email:
            execute(
                "UPDATE CHOFERES SET CHO_USU_ID=? WHERE CHO_ID=? AND EMP_ID=?",
                [usu_id, by_email[0]['CHO_ID'], emp_id],
            )
            return by_email[0]

    # Fallback: first active chofer without user link, else first active
    free = query(
        "SELECT * FROM CHOFERES WHERE EMP_ID=? AND (CHO_USU_ID IS NULL OR CHO_USU_ID=0) AND COALESCE(CHO_ESTATUS,'ACTIVO')='ACTIVO' ORDER BY CHO_ID LIMIT 1",
        [emp_id],
    )
    if not free:
        free = query(
            "SELECT * FROM CHOFERES WHERE EMP_ID=? AND COALESCE(CHO_ESTATUS,'ACTIVO')='ACTIVO' ORDER BY CHO_ID LIMIT 1",
            [emp_id],
        )
    if free:
        execute(
            "UPDATE CHOFERES SET CHO_USU_ID=? WHERE CHO_ID=? AND EMP_ID=?",
            [usu_id, free[0]['CHO_ID'], emp_id],
        )
        return free[0]

    # Create a profile for this user if none exist for the tenant
    nombre = (user[0].get('USU_NOMBRE') if user else None) or getattr(g, 'usuario', '') or 'Chofer'
    partes = str(nombre).split(' ', 1)
    try:
        execute(
            '''INSERT INTO CHOFERES (EMP_ID, CHO_USU_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_EMAIL, CHO_ESTATUS)
               VALUES (?, ?, ?, ?, ?, 'ACTIVO')''',
            [emp_id, usu_id, partes[0], partes[1] if len(partes) > 1 else '', email or ''],
        )
        created = query(
            "SELECT * FROM CHOFERES WHERE EMP_ID=? AND CHO_USU_ID=? ORDER BY CHO_ID DESC LIMIT 1",
            [emp_id, usu_id],
        )
        if created:
            return created[0]
    except Exception:
        pass
    return None


def _map_pedido(row, driver=None):
    """Map a PEDIDOS/V_PEDIDOS_COMPLETO row to the mobile delivery/shipment shape."""
    if not row:
        return None
    status = row.get('PED_ESTADO') or 'PENDIENTE'
    tracking = row.get('PED_NUMERO') or f"LM-{row.get('PED_ID')}"
    dest_dir = row.get('PED_DESTINO_DIR') or ''
    dest_col = row.get('PED_DESTINO_COL') or ''
    dest_city = row.get('PED_DESTINO_CIUDAD') or ''
    destino = ', '.join([p for p in [dest_dir, dest_col, dest_city] if p]) or '—'
    origen = row.get('PED_ORIGEN_DIR') or ''
    return {
        'id': row.get('PED_ID'),
        '_id': row.get('PED_ID'),
        'tracking_number': tracking,
        'folio': tracking,
        'status': status,
        'description': row.get('PED_DESCRIPCION') or '',
        'weight_kg': row.get('PED_PESO_KG') or 0,
        'service_type': (row.get('PED_TIPO_ENVIO') or 'estandar').lower(),
        'declared_value': row.get('PED_VALOR_DECLARADO') or 0,
        'amount': row.get('PED_COSTO_TOTAL') or 0,
        'monto': row.get('PED_COSTO_TOTAL') or 0,
        'payment_method': row.get('PED_FORMA_PAGO') or 'EFECTIVO',
        'metodo_pago': row.get('PED_FORMA_PAGO') or 'EFECTIVO',
        'origin_address': origen,
        'destination_address': destino,
        'origen': origen,
        'destino': destino,
        'direccion': destino,
        'address': destino,
        'origin_lat': row.get('PED_ORIGEN_LAT'),
        'origin_lng': row.get('PED_ORIGEN_LON'),
        'dest_lat': row.get('PED_DESTINO_LAT'),
        'dest_lng': row.get('PED_DESTINO_LON'),
        'destino_lat': row.get('PED_DESTINO_LAT'),
        'destino_lng': row.get('PED_DESTINO_LON'),
        'lat': row.get('PED_DESTINO_LAT'),
        'lng': row.get('PED_DESTINO_LON'),
        'client_name': row.get('PED_CLIENTE_NOMBRE') or '',
        'cliente_nombre': row.get('PED_CLIENTE_NOMBRE') or '',
        'client_phone': row.get('PED_CLIENTE_TELEFONO') or '',
        'phone': row.get('PED_CLIENTE_TELEFONO') or '',
        'telefono': row.get('PED_CLIENTE_TELEFONO') or '',
        'driver_name': (f"{driver.get('CHO_NOMBRE') or ''} {driver.get('CHO_APELLIDO') or ''}".strip()
                        if driver else (row.get('CHOFER_ASIGNADO') or '')),
        'driver_phone': (driver.get('CHO_TELEFONO') if driver else None),
        'driver_lat': (driver.get('CHO_LAT_ACTUAL') if driver else None),
        'driver_lng': (driver.get('CHO_LNG_ACTUAL') if driver else None),
        'created_at': str(row.get('PED_FECHA_PEDIDO') or ''),
        'fecha': str(row.get('PED_FECHA_PEDIDO') or ''),
        'priority': row.get('PED_PRIORIDAD') or 'NORMAL',
        'driver_id': row.get('CHO_ID'),
        'evidence_photos': _evidence_urls(row),
    }


@mobile_bp.route('/api/deliveries', methods=['GET'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_deliveries():
    emp_id = _emp_id()
    status = request.args.get('status')
    chofer = _chofer_profile()
    if not chofer:
        # Still return tenant pendings so the app is not empty
        rows = query(
            "SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO IN ('PENDIENTE','ASIGNADO','EN_RUTA') ORDER BY PED_FECHA_PEDIDO DESC LIMIT 50",
            [emp_id],
        )
        return jsonify([_map_pedido(r) for r in rows])

    sql = (
        'SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND (CHO_ID = ? OR CHO_ID IS NULL) '
        "AND PED_ESTADO NOT IN ('ELIMINADO','CANCELADO')"
    )
    params = [emp_id, chofer['CHO_ID']]
    if status:
        sql += ' AND PED_ESTADO = ?'
        params.append(status)
    elif not status:
        # Active work queue: assigned to me + unassigned pendings
        sql += " AND PED_ESTADO IN ('PENDIENTE','ASIGNADO','EN_RUTA')"
    sql += ' ORDER BY PED_FECHA_PEDIDO DESC LIMIT 200'
    rows = query(sql, params)
    out = []
    for r in rows:
        d = chofer if r.get('CHO_ID') == chofer['CHO_ID'] else None
        out.append(_map_pedido(r, d))
    return jsonify(out)


@mobile_bp.route('/api/deliveries/history', methods=['GET'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_deliveries_history():
    emp_id = _emp_id()
    period = request.args.get('period', 'all')
    chofer = _chofer_profile()
    if not chofer:
        return jsonify([])

    sql = (
        "SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND (CHO_ID = ? OR CHO_ID IS NULL) "
        "AND PED_ESTADO IN ('ENTREGADO','CANCELADO','FALLIDO','NO_ENTREGADO')"
    )
    params = [emp_id, chofer['CHO_ID']]
    sql += ' ORDER BY PED_FECHA_PEDIDO DESC LIMIT 300'
    rows = query(sql, params)
    # Keep only rows linked to this chofer or unassigned (already filtered)
    rows = [r for r in rows if not r.get('CHO_ID') or r.get('CHO_ID') == chofer['CHO_ID']]

    if period in ('today', 'week', 'month'):
        now = datetime.utcnow()
        if period == 'today':
            cutoff = str(now.date())
            rows = [r for r in rows if str(r.get('PED_FECHA_PEDIDO') or '')[:10] == cutoff]
        elif period == 'week':
            cutoff = (now - timedelta(days=7)).date().isoformat()
            rows = [r for r in rows if str(r.get('PED_FECHA_PEDIDO') or '')[:10] >= cutoff]
        elif period == 'month':
            cutoff = (now - timedelta(days=30)).date().isoformat()
            rows = [r for r in rows if str(r.get('PED_FECHA_PEDIDO') or '')[:10] >= cutoff]

    return jsonify([_map_pedido(r, chofer) for r in rows])


@mobile_bp.route('/api/deliveries/<int:delivery_id>', methods=['GET'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin', 'cliente')
def mobile_delivery_detail(delivery_id):
    emp_id = _emp_id()
    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    if not rows:
        return jsonify({'error': 'Entrega no encontrada'}), 404
    driver = None
    if rows[0].get('CHO_ID'):
        d = query('SELECT * FROM CHOFERES WHERE CHO_ID = ? AND EMP_ID = ?', [rows[0]['CHO_ID'], emp_id])
        driver = d[0] if d else None
    return jsonify(_map_pedido(rows[0], driver))


@mobile_bp.route('/api/deliveries/<int:delivery_id>/status', methods=['PUT', 'POST'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_delivery_status(delivery_id):
    emp_id = _emp_id()
    data = request.json or {}
    status = data.get('status') or data.get('estado')
    if not status:
        return jsonify({'error': 'status requerido'}), 400

    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    if not rows:
        return jsonify({'error': 'Entrega no encontrada'}), 404

    if getattr(g, 'rol', None) == 'chofer':
        chofer = _chofer_profile()
        if not chofer or rows[0].get('CHO_ID') != chofer['CHO_ID']:
            # Allow if unassigned but this chofer is taking it
            if rows[0].get('CHO_ID') not in (None, 0, chofer['CHO_ID'] if chofer else None):
                return jsonify({'error': 'No autorizado'}), 403
            if chofer and not rows[0].get('CHO_ID'):
                execute('UPDATE PEDIDOS SET CHO_ID = ? WHERE PED_ID = ? AND EMP_ID = ?',
                        [chofer['CHO_ID'], delivery_id, emp_id])

    historial_obs = ''
    evidence = data.get('evidence_photos') or []
    if evidence:
        urls = _upload_evidence_photos(evidence, emp_id, delivery_id)
        if urls:
            historial_obs = f"Fotos: {' '.join(urls)}"
        else:
            historial_obs = f"Fotos: {len(evidence)}"
    if data.get('cod_amount'):
        historial_obs = (historial_obs + ' | ' if historial_obs else '') + f"COD: {data['cod_amount']}"

    if status == 'ENTREGADO':
        execute(
            """UPDATE PEDIDOS SET PED_ESTADO = ?,
               PED_FECHA_ENTREGA_REAL = COALESCE(CAST(NOW() AS TEXT), PED_FECHA_ENTREGA_REAL),
               PED_CANTIDAD_COBRADA = COALESCE(?, PED_CANTIDAD_COBRADA)
               WHERE PED_ID = ? AND EMP_ID = ?""",
            [status, data.get('cod_amount'), delivery_id, emp_id],
        )
    else:
        execute('UPDATE PEDIDOS SET PED_ESTADO = ? WHERE PED_ID = ? AND EMP_ID = ?',
                [status, delivery_id, emp_id])

    try:
        execute(
            'INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, ?, ?, ?)',
            [delivery_id, status, getattr(g, 'usuario', 'MOBILE'), historial_obs],
        )
    except Exception:
        pass

    # Si hay evidencia subida y existe fila ENTREGAS, guardar la URL principal
    # (mismo campo que usa la PWA: ENT_EVIDENCIA).
    if evidence and urls and status == 'ENTREGADO':
        try:
            execute(
                'UPDATE ENTREGAS SET ENT_EVIDENCIA=? WHERE PED_ID=? AND EMP_ID=?',
                [urls[0], delivery_id, emp_id],
            )
        except Exception:
            pass

    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    return jsonify({'success': True, 'message': f'Estado actualizado a {status}',
                    'delivery': _map_pedido(rows[0] if rows else None)})


@mobile_bp.route('/api/deliveries/<int:delivery_id>/report', methods=['POST'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_delivery_report(delivery_id):
    emp_id = _emp_id()
    data = request.json or {}
    notes = (data.get('notes') or data.get('nota') or '').strip()
    status = data.get('status') or 'FALLIDO'
    if not notes:
        return jsonify({'error': 'notes requerido'}), 400

    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    if not rows:
        return jsonify({'error': 'Entrega no encontrada'}), 404

    execute('UPDATE PEDIDOS SET PED_ESTADO = ? WHERE PED_ID = ? AND EMP_ID = ?',
            [status, delivery_id, emp_id])
    try:
        execute(
            'INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, ?, ?, ?)',
            [delivery_id, status, getattr(g, 'usuario', 'MOBILE'), notes],
        )
    except Exception:
        pass

    try:
        execute(
            '''INSERT INTO INCIDENCIAS (EMP_ID, PED_ID, INC_TIPO, INC_DESCRIPCION, INC_RESUELTA)
               VALUES (?, ?, 'PROBLEMA_ENTREGA', ?, 'N')''',
            [emp_id, delivery_id, notes],
        )
    except Exception:
        pass

    return jsonify({'success': True, 'message': 'Reporte enviado'})


@mobile_bp.route('/api/chofer/stats', methods=['GET'])
@requiere_rol('chofer', 'admin', 'superadmin')
def mobile_chofer_stats():
    emp_id = _emp_id()
    chofer = _chofer_profile()
    if not chofer:
        return jsonify({'today': 0, 'week': 0, 'month': 0, 'rating': 0})

    cho_id = chofer['CHO_ID']
    all_rows = query(
        "SELECT PED_ESTADO, PED_FECHA_PEDIDO FROM PEDIDOS WHERE EMP_ID = ? AND CHO_ID = ?",
        [emp_id, cho_id],
    )
    now = datetime.utcnow()
    today = str(now.date())
    week_cut = (now - timedelta(days=7)).date().isoformat()
    month_cut = (now - timedelta(days=30)).date().isoformat()

    def is_delivered(r):
        return (r.get('PED_ESTADO') or '') == 'ENTREGADO'

    def day_of(r):
        return str(r.get('PED_FECHA_PEDIDO') or '')[:10]

    today_n = sum(1 for r in all_rows if is_delivered(r) and day_of(r) == today)
    week_n = sum(1 for r in all_rows if is_delivered(r) and day_of(r) >= week_cut)
    month_n = sum(1 for r in all_rows if is_delivered(r) and day_of(r) >= month_cut)

    delivered = sum(1 for r in all_rows if is_delivered(r))
    failed = sum(1 for r in all_rows if (r.get('PED_ESTADO') or '') in ('FALLIDO', 'NO_ENTREGADO', 'CANCELADO'))
    total_done = delivered + failed
    rating = round(min(5.0, 4.0 + (delivered / total_done if total_done else 0)), 1) if total_done else 5.0

    return jsonify({'today': today_n, 'week': week_n, 'month': month_n, 'rating': rating})


@mobile_bp.route('/api/gps/update', methods=['POST'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_gps_update():
    emp_id = _emp_id()
    data = request.json or {}
    lat = data.get('latitude', data.get('latitud', data.get('lat')))
    lng = data.get('longitude', data.get('longitud', data.get('lng')))
    if lat is None or lng is None:
        return jsonify({'error': 'latitude/longitude required'}), 400
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return jsonify({'error': 'invalid coordinates'}), 400

    chofer = _chofer_profile()
    if not chofer:
        return jsonify({'success': True, 'message': 'GPS recibido (sin perfil chofer)'})

    cho_id = chofer['CHO_ID']
    try:
        speed = data.get('speed')
        if speed is None:
            speed = data.get('velocidad') or 0
        battery = data.get('battery') or data.get('bateria') or 100
        heading = data.get('heading') or data.get('rumbo') or 0
        execute(
            '''INSERT INTO TRACKING (EMP_ID, CHO_ID, TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_RUMBO, TRK_BATERIA)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            [emp_id, cho_id, lat, lng, float(speed), float(heading), float(battery)],
        )
        execute(
            "UPDATE CHOFERES SET CHO_LAT_ACTUAL=?, CHO_LNG_ACTUAL=? WHERE CHO_ID=? AND EMP_ID=?",
            [lat, lng, cho_id, emp_id],
        )
    except Exception:
        pass

    try:
        from server import socketio
        socketio.emit('driver_location', {
            'choId': cho_id,
            'nombre': chofer.get('CHO_NOMBRE', ''),
            'apellido': chofer.get('CHO_APELLIDO', ''),
            'lat': lat, 'lng': lng,
            'timestamp': datetime.now().isoformat(),
        }, room=f'emp_{emp_id}')
    except Exception:
        pass

    return jsonify({'success': True})


@mobile_bp.route('/api/push/register', methods=['POST'])
@requiere_auth
def mobile_push_register():
    emp_id = _emp_id()
    data = request.json or {}
    token = data.get('push_token') or data.get('token')
    platform = data.get('platform') or 'android'
    role = data.get('role') or getattr(g, 'rol', '')
    if not token:
        return jsonify({'error': 'push_token required'}), 400
    try:
        execute(
            '''CREATE TABLE IF NOT EXISTS MOBILE_PUSH_TOKENS (
                id SERIAL PRIMARY KEY, emp_id INTEGER, usu_id INTEGER,
                push_token TEXT, platform TEXT, role TEXT, created_at TIMESTAMP DEFAULT NOW()
            )''',
            [],
        )
    except Exception:
        try:
            execute(
                '''CREATE TABLE IF NOT EXISTS MOBILE_PUSH_TOKENS (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, emp_id INTEGER, usu_id INTEGER,
                    push_token TEXT, platform TEXT, role TEXT, created_at TEXT
                )''',
                [],
            )
        except Exception:
            pass
    try:
        execute(
            '''INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role)
               VALUES (?, ?, ?, ?, ?)''',
            [emp_id, getattr(g, 'usu_id', None), token, platform, role],
        )
    except Exception:
        pass
    return jsonify({'success': True})


@mobile_bp.route('/api/push/unregister', methods=['POST'])
@requiere_auth
def mobile_push_unregister():
    emp_id = _emp_id()
    data = request.json or {}
    token = data.get('push_token') or data.get('token')
    if not token:
        return jsonify({'error': 'push_token required'}), 400
    try:
        execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE push_token=? AND emp_id=?", [token, emp_id])
    except Exception:
        pass
    return jsonify({'success': True})


@mobile_bp.route('/api/mobile/client/register', methods=['POST'])
def mobile_client_register():
    """Alta directa de cliente: crea un tenant activo y un usuario rol cliente.

    No permite unirse a un tenant existente por RFC: eso requeriria invitacion
    de un admin y seria un vector de escalado. El login es inmediato porque la
    empresa nueva nace verificada y sin suscripcion (licencia legacy)."""
    data = request.json or {}
    nombre = str(data.get('nombre') or '').strip()
    email = str(data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    rfc = str(data.get('rfc') or '').strip().upper()
    if not nombre or '@' not in email or len(password) < 8 or not rfc:
        return jsonify({'success': False,
                        'error': 'Nombre, RFC, email y contrasena de al menos 8 caracteres son requeridos'}), 400
    # Misma politica que el onboarding y que valida la app (mayuscula, minuscula, digito).
    pwd_ok, pwd_err = validate_password_strength(password)
    if not pwd_ok:
        return jsonify({'success': False, 'error': pwd_err}), 400
    if query("SELECT USU_ID FROM USUARIOS WHERE LOWER(USU_EMAIL)=?", [email]):
        return jsonify({'success': False, 'error': 'Ya existe una cuenta con ese email'}), 400
    if query("SELECT EMP_ID FROM EMPRESAS WHERE UPPER(EMP_RFC)=?", [rfc]):
        return jsonify({'success': False, 'error': 'Ya existe una empresa con ese RFC'}), 400
    if not _registra_alta(request.remote_addr or '-'):
        return jsonify({'success': False,
                        'error': 'Demasiadas altas desde esta conexion. Intenta mas tarde.'}), 429
    try:
        execute(
            'INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_ESTATUS, EMP_PLAN, '
            'EMP_EMAIL_VERIFIED, EMP_MAX_USUARIOS, EMP_MAX_CHOFERES, EMP_MAX_PEDIDOS_MES) '
            "VALUES (?, ?, ?, 'ACTIVA', 'STARTER', 'S', 5, 5, 100)",
            [nombre, rfc, email],
        )
        emp = query('SELECT EMP_ID FROM EMPRESAS WHERE UPPER(EMP_RFC)=?', [rfc])
        emp_id = emp[0].get('EMP_ID') if emp else None
        if not emp_id:
            return jsonify({'success': False, 'error': 'No se pudo crear la empresa'}), 500
        execute(
            'INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, '
            "USU_ROL, USU_ACTIVO) VALUES (?, ?, ?, ?, ?, 'cliente', 'S')",
            [emp_id, email, hash_password(password), nombre, email],
        )
    except Exception as e:
        return jsonify({'success': False, 'error': f'Error al crear la cuenta: {str(e)[:100]}'}), 500
    return jsonify({'success': True, 'login': email, 'emp_id': emp_id})


# ========================================
# CLIENTE (shipments)
# ========================================

# ========================================
# FRENO DEL ALTA PUBLICA DE TENANTS
# ========================================
# /api/mobile/client/register es publico y crea una EMPRESA entera. El limiter de
# Flask vive en server.py y se construye DESPUES de importar este modulo, asi que
# no se puede decorar la vista desde aqui (decorarla ya registrada no surte
# efecto, probado): se lleva la cuenta en memoria, igual que el storage del
# limiter, y con un solo worker de gunicorn es coherente.
_ALTAS_POR_IP = {}
_ALTAS_MAX_POR_IP = 3
_ALTAS_VENTANA_SEG = 3600


def _registra_alta(ip):
    """False si esa IP ya agoto su cupo de altas en la ventana."""
    ahora = time.time()
    recientes = [t for t in _ALTAS_POR_IP.get(ip, []) if ahora - t < _ALTAS_VENTANA_SEG]
    if len(recientes) >= _ALTAS_MAX_POR_IP:
        _ALTAS_POR_IP[ip] = recientes
        return False
    recientes.append(ahora)
    _ALTAS_POR_IP[ip] = recientes
    if len(_ALTAS_POR_IP) > 5000:  # poda: que el dict no crezca sin limite
        for k, v in list(_ALTAS_POR_IP.items()):
            if not any(ahora - t < _ALTAS_VENTANA_SEG for t in v):
                _ALTAS_POR_IP.pop(k, None)
    return True


def _cliente_email():
    """Identidad del cliente autenticado, siempre dentro de su tenant."""
    usu_id = getattr(g, 'usu_id', None)
    rows = query('SELECT USU_EMAIL, USU_NOMBRE FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?',
                 [usu_id, _emp_id()])
    if not rows:
        return '', ''
    return (rows[0].get('USU_EMAIL') or '').strip().lower(), (rows[0].get('USU_NOMBRE') or '')


def _map_shipment(row, driver=None):
    m = _map_pedido(row, driver)
    if m:
        m['tracking'] = m['tracking_number']
        m['destination'] = m['destination_address']
        m['origin'] = m['origin_address']
        m['date'] = m['created_at']
    return m


@mobile_bp.route('/api/shipments', methods=['GET'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_shipments_list():
    emp_id = _emp_id()
    rol = getattr(g, 'rol', '')
    limit = request.args.get('limit', 50)
    try:
        limit = min(int(limit), 200)
    except (TypeError, ValueError):
        limit = 50

    if rol == 'cliente':
        email, _nombre = _cliente_email()
        sql = 'SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO != ?'
        params = [emp_id, 'ELIMINADO']
        if email:
            sql += " AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?"
            params.append(email)
        else:
            return jsonify([])
        sql += ' ORDER BY PED_FECHA_PEDIDO DESC LIMIT ?'
        params.append(limit)
        rows = query(sql, params)
    else:
        rows = query(
            'SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO != ? ORDER BY PED_FECHA_PEDIDO DESC LIMIT ?',
            [emp_id, 'ELIMINADO', limit],
        )

    out = []
    for r in rows:
        driver = None
        if r.get('CHO_ID'):
            d = query('SELECT * FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?', [r['CHO_ID'], emp_id])
            driver = d[0] if d else None
        out.append(_map_shipment(r, driver))
    return jsonify(out)


@mobile_bp.route('/api/shipments/stats', methods=['GET'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_shipments_stats():
    emp_id = _emp_id()
    sql = "SELECT PED_ESTADO, PED_COSTO_TOTAL FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO != 'ELIMINADO'"
    params = [emp_id]
    if getattr(g, 'rol', '') == 'cliente':
        email, _nombre = _cliente_email()
        if not email:
            return jsonify({'total': 0, 'pendientes': 0, 'entregados': 0, 'total_spent': 0})
        sql += " AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?"
        params.append(email)
    rows = query(sql, params)
    total = len(rows)
    pending = sum(1 for r in rows if (r.get('PED_ESTADO') or '') in ('PENDIENTE', 'ASIGNADO', 'EN_RUTA'))
    delivered = sum(1 for r in rows if (r.get('PED_ESTADO') or '') == 'ENTREGADO')
    total_spent = sum(float(r.get('PED_COSTO_TOTAL') or 0) for r in rows)
    return jsonify({
        'total': total,
        'totalShipments': total,
        'pending': pending,
        'pendientes': pending,
        'delivered': delivered,
        'entregados': delivered,
        'totalSpent': total_spent,
        'thisMonth': total,
    })


@mobile_bp.route('/api/shipments/<int:shipment_id>', methods=['GET'])
@requiere_rol('cliente', 'chofer', 'admin', 'operacion', 'superadmin')
def mobile_shipment_detail(shipment_id):
    emp_id = _emp_id()
    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [shipment_id, emp_id])
    if not rows:
        return jsonify({'error': 'Envío no encontrado'}), 404
    driver = None
    if rows[0].get('CHO_ID'):
        d = query('SELECT * FROM CHOFERES WHERE CHO_ID = ? AND EMP_ID = ?', [rows[0]['CHO_ID'], emp_id])
        driver = d[0] if d else None
    return jsonify(_map_shipment(rows[0], driver))


@mobile_bp.route('/api/shipments', methods=['POST'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_shipment_create():
    emp_id = _emp_id()
    p = request.json or {}
    dest_dir = p.get('destination_address') or p.get('destinoDir') or p.get('destino') or ''
    if not dest_dir:
        return jsonify({'error': 'destination_address requerido'}), 400

    destino_lat = p.get('dest_lat')
    destino_lon = p.get('dest_lng')
    origen_dir = p.get('origin_address') or p.get('origen') or ''
    email, nombre_default = _cliente_email()
    cliente_nombre = p.get('destination_contact') or p.get('clienteNombre') or nombre_default
    cliente_tel = p.get('destination_phone') or p.get('clienteTelefono') or ''

    if destino_lat is None and destino_lon is None:
        try:
            from server import _geocode_address
            destino_lat, destino_lon = _geocode_address(dest_dir)
        except Exception:
            pass

    try:
        numero = f"LM-{int(datetime.utcnow().timestamp())}"
    except Exception:
        numero = 'LM-MOBILE'

    service = (p.get('service_type') or 'estandar').upper()
    if service == 'EXPRESS':
        service = 'EXPRESS'
    elif service == 'ECONOMICO':
        service = 'ECONOMICO'
    else:
        service = 'ESTANDAR'

    peso_kg = float(p.get('weight_kg') or 0)
    valor_declarado = float(p.get('declared_value') or 0)
    # El costo lo fija el servidor con las tarifas del tenant; el valor que
    # envió la app (estimated_cost/costoTotal) se ignora por completo.
    costo_total = _calculate_shipping_cost(
        emp_id, service, peso_kg, valor_declarado, destino_lat, destino_lon, dest_dir,
    )

    execute(
        '''INSERT INTO PEDIDOS (
            EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO, PED_CLIENTE_EMAIL,
            PED_ORIGEN_DIR, PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD,
            PED_PESO_KG, PED_BULTOS, PED_DESCRIPCION, PED_VALOR_DECLARADO, PED_COSTO_TOTAL,
            PED_FORMA_PAGO, PED_MONEDA, PED_TIPO_ENVIO, PED_PAGO_ESTATUS, PED_ESTADO,
            PED_PRIORIDAD, PED_DESTINO_LAT, PED_DESTINO_LON
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            emp_id, numero, cliente_nombre, cliente_tel, email or p.get('origin_contact_email') or '',
            origen_dir, dest_dir, p.get('dest_colonia') or '', p.get('dest_city') or '',
            peso_kg, 1, p.get('description') or '',
            valor_declarado, costo_total,
            (p.get('payment_method') or 'EFECTIVO').upper(), 'MXN', service,
            'PENDIENTE', 'PENDIENTE', 'NORMAL', destino_lat, destino_lon,
        ],
    )

    created = query(
        'SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND PED_NUMERO = ? ORDER BY PED_ID DESC LIMIT 1',
        [emp_id, numero],
    )
    return jsonify({'success': True, 'shipment': _map_shipment(created[0] if created else None),
                    'message': 'Envío creado'})


@mobile_bp.route('/api/shipments/<int:shipment_id>', methods=['DELETE'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_shipment_delete(shipment_id):
    emp_id = _emp_id()
    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [shipment_id, emp_id])
    if not rows:
        return jsonify({'error': 'Envío no encontrado'}), 404
    execute("UPDATE PEDIDOS SET PED_ESTADO = 'CANCELADO' WHERE PED_ID = ? AND EMP_ID = ?",
            [shipment_id, emp_id])
    try:
        execute(
            'INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO) VALUES (?, ?, ?)',
            [shipment_id, 'CANCELADO', getattr(g, 'usuario', 'MOBILE')],
        )
    except Exception:
        pass
    return jsonify({'success': True, 'message': 'Envío cancelado'})


@mobile_bp.route('/api/invoices', methods=['GET'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_invoices():
    emp_id = _emp_id()
    rol = getattr(g, 'rol', '')
    sql = '''SELECT FAC_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_SUBTOTAL, FAC_TOTAL_IVA,
                    FAC_ESTATUS, FAC_FECHA_EMISION, FAC_RECEPTOR_RAZON, FAC_RECEPTOR_EMAIL
             FROM CFDI_FACTURAS WHERE EMP_ID = ?'''
    params = [emp_id]
    if rol == 'cliente':
        email, nombre = _cliente_email()
        conditions = []
        if email:
            conditions.append("LOWER(COALESCE(FAC_RECEPTOR_EMAIL,'')) = ?")
            params.append(email)
        if nombre:
            conditions.append("LOWER(COALESCE(FAC_RECEPTOR_RAZON,'')) = ?")
            params.append(nombre.lower())
        if not conditions:
            return jsonify([])
        sql += ' AND (' + ' OR '.join(conditions) + ')'
    sql += ' ORDER BY FAC_FECHA_EMISION DESC LIMIT 100'
    try:
        rows = query(sql, params)
    except Exception:
        rows = []

    out = []
    for r in rows:
        try:
            estatus = str(r.get('FAC_ESTATUS') or 'PENDIENTE').upper()
            if estatus in ('PAGADA', 'TIMBRADA', 'PAGADO', 'PAID'):
                status = 'PAID'
            elif estatus in ('CANCELADA', 'CANCELLED'):
                status = 'CANCELLED'
            else:
                status = 'PENDING'
            out.append({
                'id': r.get('FAC_ID'),
                'serie': r.get('FAC_SERIE'),
                'folio': r.get('FAC_FOLIO'),
                'number': f"{r.get('FAC_SERIE') or ''}-{r.get('FAC_FOLIO') or ''}",
                'total': r.get('FAC_TOTAL') or 0,
                'amount': r.get('FAC_TOTAL') or 0,
                'subtotal': r.get('FAC_SUBTOTAL') or 0,
                'iva': r.get('FAC_TOTAL_IVA') or 0,
                'status': status,
                'estado': estatus,
                'created_at': str(r.get('FAC_FECHA_EMISION') or ''),
                'date': str(r.get('FAC_FECHA_EMISION') or ''),
                'receiver': r.get('FAC_RECEPTOR_RAZON') or '',
            })
        except Exception:
            continue
    return jsonify(out)


@mobile_bp.route('/api/location/report', methods=['POST'])
@requiere_auth
def mobile_location_report():
    data = request.json or {}
    if data.get('latitude') is not None and data.get('longitude') is not None:
        return mobile_gps_update()
    return jsonify({'success': True})


@mobile_bp.route('/api/mobile/payment-methods', methods=['GET'])
@requiere_rol('cliente')
def mobile_payment_methods():
    """Metodos de pago habilitados para el pais del tenant del cliente autenticado."""
    emp_id = _emp_id()
    country = 'MX'
    try:
        cfg = query("SELECT TFC_COUNTRY_CODE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
        if cfg and cfg[0].get('TFC_COUNTRY_CODE'):
            country = str(cfg[0]['TFC_COUNTRY_CODE']).upper()
    except Exception:
        pass

    methods = []
    try:
        rows = query(
            "SELECT PMC_METHOD_CODE, PMC_METHOD_NAME, PMC_PROVIDER FROM PAYMENT_METHODS_COUNTRY "
            "WHERE PMC_COUNTRY_CODE=? AND COALESCE(PMC_ACTIVO,'S')='S' ORDER BY PMC_ID",
            [country],
        )
        for r in rows:
            methods.append({
                'id': r.get('PMC_METHOD_CODE'),
                'code': r.get('PMC_METHOD_CODE'),
                'name': r.get('PMC_METHOD_NAME'),
                'brand': r.get('PMC_METHOD_NAME'),
                'type': r.get('PMC_METHOD_CODE'),
                'metodo': r.get('PMC_METHOD_NAME'),
                'provider': r.get('PMC_PROVIDER') or '',
            })
    except Exception:
        pass
    if not methods:
        methods = [
            {'id': 'EFECTIVO', 'code': 'EFECTIVO', 'name': 'Efectivo', 'brand': 'Efectivo',
             'type': 'EFECTIVO', 'metodo': 'Efectivo', 'provider': ''},
            {'id': 'TARJETA', 'code': 'TARJETA', 'name': 'Tarjeta', 'brand': 'Tarjeta',
             'type': 'TARJETA', 'metodo': 'Tarjeta', 'provider': ''},
        ]
    return jsonify({'success': True, 'country': country, 'data': methods, 'methods': methods})


@mobile_bp.route('/api/mobile/fiscal-profile', methods=['GET'])
@requiere_rol('cliente')
def mobile_fiscal_profile():
    """Datos fiscales del cliente autenticado: solo su tenant y su identidad de token."""
    emp_id = _emp_id()
    usu_id = getattr(g, 'usu_id', None)
    email, nombre = _cliente_email()
    perfil = {
        'id': usu_id,
        'usuario': getattr(g, 'usuario', ''),
        'nombre': nombre,
        'razon_social': nombre,
        'email': email,
        'telefono': '',
        'rfc': '',
        'regimen_fiscal': '',
        'codigo_postal': '',
        'direccion': '',
    }
    try:
        u = query("SELECT USU_TELEFONO FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?",
                  [usu_id, emp_id])
        if u:
            perfil['telefono'] = u[0].get('USU_TELEFONO') or ''
    except Exception:
        pass

    conditions = []
    params = [emp_id]
    if email:
        conditions.append("LOWER(COALESCE(CLI_EMAIL,'')) = ?")
        params.append(email)
    if nombre:
        conditions.append("LOWER(COALESCE(CLI_CONTACTO,'')) = ?")
        params.append(nombre.lower())
    if conditions:
        try:
            cli = query(
                "SELECT CLI_RAZON_SOCIAL, CLI_RFC, CLI_TELEFONO, CLI_DIRECCION, CLI_CP "
                "FROM CLIENTES_LM WHERE EMP_ID=? AND (" + ' OR '.join(conditions) + ") "
                "ORDER BY CLI_ID DESC LIMIT 1",
                params,
            )
            if cli:
                perfil.update({
                    'razon_social': cli[0].get('CLI_RAZON_SOCIAL') or perfil['razon_social'],
                    'rfc': cli[0].get('CLI_RFC') or '',
                    'telefono': cli[0].get('CLI_TELEFONO') or perfil['telefono'],
                    'direccion': cli[0].get('CLI_DIRECCION') or '',
                    'codigo_postal': cli[0].get('CLI_CP') or '',
                })
        except Exception:
            pass

    conditions = []
    params = [emp_id]
    if email:
        conditions.append("LOWER(COALESCE(FAC_RECEPTOR_EMAIL,'')) = ?")
        params.append(email)
    if nombre:
        conditions.append("LOWER(COALESCE(FAC_RECEPTOR_RAZON,'')) = ?")
        params.append(nombre.lower())
    if conditions:
        try:
            fac = query(
                "SELECT FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON, FAC_RECEPTOR_CP "
                "FROM CFDI_FACTURAS WHERE EMP_ID=? AND (" + ' OR '.join(conditions) + ") "
                "ORDER BY FAC_FECHA_EMISION DESC LIMIT 1",
                params,
            )
            if fac:
                perfil['rfc'] = perfil['rfc'] or fac[0].get('FAC_RECEPTOR_RFC') or ''
                perfil['razon_social'] = perfil['razon_social'] or fac[0].get('FAC_RECEPTOR_RAZON') or ''
                perfil['codigo_postal'] = perfil['codigo_postal'] or fac[0].get('FAC_RECEPTOR_CP') or ''
        except Exception:
            pass

    return jsonify({'success': True, 'data': perfil, 'fiscal_profile': perfil})
