"""
Last Mile - capa de datos REALES para los agentes de IA.

Antes los agentes de api/agents/* trabajaban con datos inventados (demanda =
curva fija x 100, ETA con trafico solo lunes/domingo, previa de ruta con
coordenadas al azar). Este modulo les da los datos del tenant que pide:

- historico de PEDIDOS (hora, dia, zona, tiempos de entrega),
- posicion real de cada chofer (ultimo punto en TRACKING o CHO_LAT_ACTUAL),
- carga real de cada chofer (pedidos ASIGNADO/EN_RUTA),
- tarifas del tenant (ZONA_TARIFAS), metodos de pago (PAGOS_METODOS),
- y una bitacora AI_DECISION_LOG de cada decision de IA (regulaciones-ia.html).

Todo filtra por EMP_ID. Funciona en SQLite (pruebas) y PostgreSQL.
"""
import json
import math
from datetime import datetime, timedelta

from db import query, execute, USE_POSTGRES

BUSINESS_ROLES = ('admin', 'operacion', 'superadmin')
ACTIVE_STATES = ('PENDIENTE', 'ASIGNADO', 'EN_RUTA')
DEFAULT_SPEED_KMH = 25.0
DEFAULT_DEPOT = (19.4326, -99.1332)


# ============================================================
# BITACORA DE DECISIONES DE IA
# ============================================================
_log_ready = False


def ensure_ai_decision_log():
    """Crea AI_DECISION_LOG si no existe (idempotente, SQLite y Postgres)."""
    global _log_ready
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql([
            """CREATE TABLE IF NOT EXISTS AI_DECISION_LOG (
                AIL_ID SERIAL PRIMARY KEY,
                EMP_ID INTEGER NOT NULL,
                USU_ID INTEGER,
                AIL_USUARIO TEXT,
                AIL_ROL TEXT,
                AIL_ENDPOINT TEXT NOT NULL,
                AIL_ENTRADA TEXT,
                AIL_SALIDA TEXT,
                AIL_MODELO TEXT,
                AIL_FECHA TIMESTAMP DEFAULT NOW())""",
            "CREATE INDEX IF NOT EXISTS idx_ai_log_emp_fecha ON AI_DECISION_LOG(EMP_ID, AIL_FECHA)",
        ])
    else:
        execute("""CREATE TABLE IF NOT EXISTS AI_DECISION_LOG (
            AIL_ID INTEGER PRIMARY KEY AUTOINCREMENT,
            EMP_ID INTEGER NOT NULL,
            USU_ID INTEGER,
            AIL_USUARIO TEXT,
            AIL_ROL TEXT,
            AIL_ENDPOINT TEXT NOT NULL,
            AIL_ENTRADA TEXT,
            AIL_SALIDA TEXT,
            AIL_MODELO TEXT,
            AIL_FECHA TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        execute("CREATE INDEX IF NOT EXISTS idx_ai_log_emp_fecha ON AI_DECISION_LOG(EMP_ID, AIL_FECHA)")
    _log_ready = True


def _resumen(obj, limit=1000):
    try:
        txt = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        txt = str(obj)
    return txt if len(txt) <= limit else txt[:limit - 3] + '...'


def log_ai_decision(endpoint, entrada, salida, modelo='reglas'):
    """Registra una decision de IA del tenant de la request (best-effort)."""
    try:
        from flask import g
        emp_id = getattr(g, 'emp_id', None)
        if not emp_id:
            return
        if not _log_ready:
            ensure_ai_decision_log()
        execute(
            "INSERT INTO AI_DECISION_LOG (EMP_ID, USU_ID, AIL_USUARIO, AIL_ROL, AIL_ENDPOINT, AIL_ENTRADA, AIL_SALIDA, AIL_MODELO, AIL_FECHA) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [int(emp_id), getattr(g, 'usu_id', None), getattr(g, 'usuario', None), getattr(g, 'rol', None),
             endpoint, _resumen(entrada), _resumen(salida), modelo or 'reglas',
             datetime.now().strftime('%Y-%m-%d %H:%M:%S')]
        )
    except Exception as e:
        print(f'[AI_LOG] no se pudo registrar la decision: {e}')


def list_ai_decisions(emp_id, page=1, per_page=50, endpoint=None):
    if not _log_ready:
        ensure_ai_decision_log()
    page = max(1, int(page or 1))
    per_page = max(1, min(int(per_page or 50), 200))
    where = 'EMP_ID = ?'
    params = [int(emp_id)]
    if endpoint:
        where += ' AND AIL_ENDPOINT = ?'
        params.append(endpoint)
    total_rows = query(f'SELECT COUNT(*) AS TOTAL FROM AI_DECISION_LOG WHERE {where}', params)
    total = int(_get(total_rows[0], 'TOTAL') or 0) if total_rows else 0
    rows = query(
        f'SELECT AIL_ID, EMP_ID, USU_ID, AIL_USUARIO, AIL_ROL, AIL_ENDPOINT, AIL_ENTRADA, AIL_SALIDA, AIL_MODELO, AIL_FECHA '
        f'FROM AI_DECISION_LOG WHERE {where} ORDER BY AIL_ID DESC LIMIT {per_page} OFFSET {(page - 1) * per_page}',
        params)
    return {'items': rows, 'total': total, 'page': page, 'per_page': per_page,
            'pages': (total + per_page - 1) // per_page}


# ============================================================
# UTILIDADES
# ============================================================
def _get(row, key, default=None):
    """Lee una columna sin importar mayusculas (SQLite respeta el alias, PG lo sube)."""
    if row is None:
        return default
    if key in row:
        return row[key]
    up, low = key.upper(), key.lower()
    if up in row:
        return row[up]
    if low in row:
        return row[low]
    return default


def to_dt(value):
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    s = str(value).strip().replace('Z', '')
    if '+' in s[10:]:
        s = s[:10] + s[10:].split('+')[0]
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S',
                '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _f(value):
    try:
        if value is None or value == '':
            return None
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def haversine_km(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlng / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def _valid_coord(lat, lng):
    return lat is not None and lng is not None and -90 <= lat <= 90 and -180 <= lng <= 180 and not (lat == 0 and lng == 0)


def pedido_destino(p):
    """Coordenadas de destino de un pedido (PED_DESTINO_LAT/LON o PED_LATITUD/LONGITUD)."""
    for la, lo in (('PED_DESTINO_LAT', 'PED_DESTINO_LON'), ('PED_LATITUD', 'PED_LONGITUD')):
        lat, lng = _f(_get(p, la)), _f(_get(p, lo))
        if _valid_coord(lat, lng):
            return lat, lng
    return None


def pedido_origen(p):
    lat, lng = _f(_get(p, 'PED_ORIGEN_LAT')), _f(_get(p, 'PED_ORIGEN_LON'))
    return (lat, lng) if _valid_coord(lat, lng) else None


def _cutoff(days):
    return (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')


# ============================================================
# PEDIDOS / CHOFERES DEL TENANT
# ============================================================
_PED_COLS = ('PED_ID, EMP_ID, PED_NUMERO, CLI_ID, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO, PED_CLIENTE_EMAIL, '
             'PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD, PED_DESTINO_CP, PED_DESTINO_LAT, PED_DESTINO_LON, '
             'PED_ORIGEN_LAT, PED_ORIGEN_LON, PED_PESO_KG, PED_BULTOS, PED_COSTO_TOTAL, PED_VALOR_DECLARADO, '
             'PED_FORMA_PAGO, PED_ESTADO, PED_PRIORIDAD, PED_TIPO_ENVIO, PED_FECHA_PEDIDO, PED_FECHA_RECOLECTA, '
             'PED_FECHA_ENTREGA_REAL, CHO_ID, VEH_ID, PED_LATITUD, PED_LONGITUD')


def get_pedido(emp_id, ped_id):
    rows = query(f'SELECT {_PED_COLS} FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [int(ped_id), int(emp_id)])
    return rows[0] if rows else None


def get_pedidos(emp_id, ids=None, estados=None, days=None, cho_id=None, limit=2000):
    sql = f'SELECT {_PED_COLS} FROM PEDIDOS WHERE EMP_ID = ?'
    params = [int(emp_id)]
    if ids:
        ids = [int(i) for i in ids][:500]
        sql += ' AND PED_ID IN (' + ','.join('?' * len(ids)) + ')'
        params += ids
    if estados:
        sql += ' AND PED_ESTADO IN (' + ','.join('?' * len(estados)) + ')'
        params += list(estados)
    if days:
        sql += ' AND PED_FECHA_PEDIDO >= ?'
        params.append(_cutoff(days))
    if cho_id is not None:
        sql += ' AND CHO_ID = ?'
        params.append(int(cho_id))
    sql += f' ORDER BY PED_ID LIMIT {int(limit)}'
    return query(sql, params)


def chofer_position(emp_id, cho_id, cho_row=None):
    """Ultima posicion conocida del chofer: TRACKING (mas reciente) o CHO_LAT_ACTUAL."""
    rows = query('SELECT TRK_LATITUD, TRK_LONGITUD, TRK_FECHA FROM TRACKING WHERE EMP_ID = ? AND CHO_ID = ? '
                 'ORDER BY TRK_ID DESC LIMIT 1', [int(emp_id), int(cho_id)])
    if rows:
        lat, lng = _f(_get(rows[0], 'TRK_LATITUD')), _f(_get(rows[0], 'TRK_LONGITUD'))
        if _valid_coord(lat, lng):
            return {'lat': lat, 'lng': lng, 'source': 'tracking', 'at': str(_get(rows[0], 'TRK_FECHA') or '')}
    if cho_row is None:
        r = query('SELECT CHO_LAT_ACTUAL, CHO_LNG_ACTUAL FROM CHOFERES WHERE CHO_ID = ? AND EMP_ID = ?',
                  [int(cho_id), int(emp_id)])
        cho_row = r[0] if r else None
    if cho_row:
        lat, lng = _f(_get(cho_row, 'CHO_LAT_ACTUAL')), _f(_get(cho_row, 'CHO_LNG_ACTUAL'))
        if _valid_coord(lat, lng):
            return {'lat': lat, 'lng': lng, 'source': 'chofer', 'at': None}
    return None


def get_drivers(emp_id, ids=None, only_active=True):
    """Choferes reales del tenant con posicion, carga, rating y zonas habituales."""
    sql = ('SELECT CHO_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_ESTATUS, CHO_LAT_ACTUAL, CHO_LNG_ACTUAL '
           'FROM CHOFERES WHERE EMP_ID = ?')
    params = [int(emp_id)]
    if only_active:
        sql += " AND CHO_ESTATUS = 'ACTIVO'"
    if ids:
        ids = [int(i) for i in ids][:200]
        sql += ' AND CHO_ID IN (' + ','.join('?' * len(ids)) + ')'
        params += ids
    choferes = query(sql, params)
    if not choferes:
        return []
    load_rows = query("SELECT CHO_ID, COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID = ? AND CHO_ID IS NOT NULL "
                      "AND PED_ESTADO IN ('ASIGNADO','EN_RUTA') GROUP BY CHO_ID", [int(emp_id)])
    load = {int(_get(r, 'CHO_ID')): int(_get(r, 'N') or 0) for r in load_rows}
    rating = {}
    try:
        for r in query("SELECT CHO_ID, AVG(PED_CALIFICACION) AS R, COUNT(PED_CALIFICACION) AS N FROM PEDIDOS "
                       "WHERE EMP_ID = ? AND CHO_ID IS NOT NULL AND PED_CALIFICACION IS NOT NULL GROUP BY CHO_ID",
                       [int(emp_id)]):
            if int(_get(r, 'N') or 0) > 0:
                rating[int(_get(r, 'CHO_ID'))] = float(_get(r, 'R'))
    except Exception:
        pass
    zones = {}
    for r in query("SELECT CHO_ID, PED_DESTINO_COL FROM PEDIDOS WHERE EMP_ID = ? AND CHO_ID IS NOT NULL "
                   "AND PED_ESTADO = 'ENTREGADO' AND PED_FECHA_PEDIDO >= ?", [int(emp_id), _cutoff(180)]):
        col = (_get(r, 'PED_DESTINO_COL') or '').strip().lower()
        if col:
            zones.setdefault(int(_get(r, 'CHO_ID')), {}).setdefault(col, 0)
            zones[int(_get(r, 'CHO_ID'))][col] += 1
    out = []
    for c in choferes:
        cid = int(_get(c, 'CHO_ID'))
        pos = chofer_position(emp_id, cid, c)
        active = load.get(cid, 0)
        out.append({
            'id': cid,
            'name': f"{_get(c, 'CHO_NOMBRE') or ''} {_get(c, 'CHO_APELLIDO') or ''}".strip(),
            'lat': pos['lat'] if pos else None,
            'lng': pos['lng'] if pos else None,
            'position_source': pos['source'] if pos else None,
            'active_orders': active,
            'max_orders': 10,
            'rating': round(rating[cid], 2) if cid in rating else None,
            'zones': sorted(zones.get(cid, {}), key=lambda z: -zones[cid][z])[:5],
            'status': 'available' if (_get(c, 'CHO_ESTATUS') == 'ACTIVO' and active < 10) else 'busy',
        })
    return out


# ============================================================
# HISTORICO: VELOCIDAD Y TIEMPOS DE ENTREGA DEL TENANT
# ============================================================
def tenant_speed_profile(emp_id, days=60):
    """Velocidad real de la flota del tenant (TRACKING, km/h en movimiento),
    global y por hora del dia."""
    rows = query('SELECT TRK_VELOCIDAD, TRK_FECHA FROM TRACKING WHERE EMP_ID = ? AND TRK_FECHA >= ? '
                 'AND TRK_VELOCIDAD > 3 AND TRK_VELOCIDAD < 150 ORDER BY TRK_ID DESC LIMIT 20000',
                 [int(emp_id), _cutoff(days)])
    speeds, by_hour = [], {}
    for r in rows:
        v = _f(_get(r, 'TRK_VELOCIDAD'))
        if v is None:
            continue
        speeds.append(v)
        dt = to_dt(_get(r, 'TRK_FECHA'))
        if dt:
            by_hour.setdefault(dt.hour, []).append(v)
    if len(speeds) < 5:
        return {'avg_kmh': None, 'by_hour': {}, 'samples': len(speeds)}
    return {
        'avg_kmh': round(sum(speeds) / len(speeds), 1),
        'by_hour': {h: round(sum(v) / len(v), 1) for h, v in by_hour.items() if len(v) >= 3},
        'samples': len(speeds),
    }


def tenant_delivery_stats(emp_id, days=90):
    """Tiempos reales de entrega del tenant: recoleccion (o creacion) -> entrega,
    y minutos por km cuando el pedido tiene coordenadas de origen y destino."""
    rows = query("SELECT PED_FECHA_PEDIDO, PED_FECHA_RECOLECTA, PED_FECHA_ENTREGA_REAL, PED_ORIGEN_LAT, PED_ORIGEN_LON, "
                 "PED_DESTINO_LAT, PED_DESTINO_LON, PED_LATITUD, PED_LONGITUD FROM PEDIDOS WHERE EMP_ID = ? "
                 "AND PED_ESTADO = 'ENTREGADO' AND PED_FECHA_ENTREGA_REAL IS NOT NULL AND PED_FECHA_PEDIDO >= ?",
                 [int(emp_id), _cutoff(days)])
    minutes, min_per_km = [], []
    for r in rows:
        end = to_dt(_get(r, 'PED_FECHA_ENTREGA_REAL'))
        start = to_dt(_get(r, 'PED_FECHA_RECOLECTA')) or to_dt(_get(r, 'PED_FECHA_PEDIDO'))
        if not end or not start or end <= start:
            continue
        m = (end - start).total_seconds() / 60.0
        if m > 24 * 60 * 3:  # descarta pedidos que se quedaron dias en bodega
            continue
        minutes.append(m)
        o, d = pedido_origen(r), pedido_destino(r)
        if o and d:
            km = haversine_km(o[0], o[1], d[0], d[1])
            if km >= 0.5:
                min_per_km.append(m / km)
    minutes.sort()
    min_per_km.sort()
    med = minutes[len(minutes) // 2] if minutes else None
    return {
        'delivered_samples': len(minutes),
        'median_delivery_minutes': round(med, 1) if med is not None else None,
        'avg_delivery_minutes': round(sum(minutes) / len(minutes), 1) if minutes else None,
        'median_min_per_km': round(min_per_km[len(min_per_km) // 2], 2) if len(min_per_km) >= 3 else None,
        'distance_samples': len(min_per_km),
    }


# Trafico por hora para TODOS los dias (antes solo existian claves para lunes
# y domingo: martes a sabado siempre daban factor 1.0).
_WEEKDAY_TRAFFIC = {6: 1.0, 7: 1.3, 8: 1.5, 9: 1.4, 10: 1.2, 11: 1.1, 12: 1.15, 13: 1.2, 14: 1.2,
                    15: 1.1, 16: 1.25, 17: 1.4, 18: 1.5, 19: 1.35, 20: 1.15, 21: 1.0}
_SATURDAY_TRAFFIC = {9: 1.05, 10: 1.15, 11: 1.2, 12: 1.2, 13: 1.2, 14: 1.15, 15: 1.1, 16: 1.1, 17: 1.1, 18: 1.05}
_SUNDAY_TRAFFIC = {11: 1.05, 12: 1.1, 13: 1.1, 14: 1.05, 18: 1.05}


def traffic_factor(hour, weekday):
    if weekday <= 4:
        table = _WEEKDAY_TRAFFIC
    elif weekday == 5:
        table = _SATURDAY_TRAFFIC
    else:
        table = _SUNDAY_TRAFFIC
    if hour >= 22 or hour <= 5:
        return 0.85
    return table.get(hour, 1.0)


def predict_eta(emp_id, origin, destination, when=None, extra_context=None):
    """ETA con distancia real (haversine x factor de ciudad) y velocidad del
    tenant: TRACKING por hora si hay historia, si no su promedio, si no 25 km/h
    con factor de trafico por hora y dia de la semana."""
    when = when or datetime.now()
    straight = haversine_km(origin['lat'], origin['lng'], destination['lat'], destination['lng'])
    road_km = straight * 1.3  # factor de sinuosidad urbana (calles vs linea recta)
    speed = tenant_speed_profile(emp_id)
    stats = tenant_delivery_stats(emp_id)
    tfactor = traffic_factor(when.hour, when.weekday())
    if speed['by_hour'].get(when.hour):
        kmh, basis = speed['by_hour'][when.hour], 'velocidad historica de tu flota a esta hora'
    elif speed['avg_kmh']:
        kmh, basis = speed['avg_kmh'] / tfactor, 'velocidad promedio de tu flota ajustada por trafico'
    else:
        kmh, basis = DEFAULT_SPEED_KMH / tfactor, 'velocidad urbana de referencia (sin historial GPS suficiente)'
    minutes = road_km / max(kmh, 3.0) * 60.0
    # Si el tenant tiene minutos/km reales de entregas pasadas, se mezclan.
    if stats['median_min_per_km']:
        minutes = 0.5 * minutes + 0.5 * road_km * stats['median_min_per_km']
        basis += ' + tiempos reales de entrega del tenant'
    zone_factor = 1.0
    ctx = extra_context or {}
    if ctx.get('weather') == 'rain':
        zone_factor *= 1.2
    elif ctx.get('weather') == 'storm':
        zone_factor *= 1.5
    minutes = minutes * zone_factor + 3  # ~3 min de estacionarse y entregar
    samples = speed['samples'] + stats['distance_samples']
    confidence = 0.55 + min(samples, 200) / 200 * 0.35
    eta_min = int(round(minutes))
    return {
        'eta_minutes': eta_min,
        'eta_arrival': (when + timedelta(minutes=eta_min)).strftime('%H:%M'),
        'distance_km': round(road_km, 2),
        'straight_line_km': round(straight, 2),
        'confidence': round(confidence, 2),
        'traffic_level': 'high' if tfactor > 1.3 else 'medium' if tfactor > 1.1 else 'low',
        'factors': {
            'speed_kmh': round(kmh, 1),
            'traffic_factor': tfactor,
            'weather_factor': zone_factor,
            'basis': basis,
            'gps_samples': speed['samples'],
            'delivery_samples': stats['delivered_samples'],
        },
    }


# ============================================================
# DEMANDA
# ============================================================
_DAYS = ['Lunes', 'Martes', 'Miercoles', 'Jueves', 'Viernes', 'Sabado', 'Domingo']


def _zone_filter(emp_id, zone):
    """Devuelve una funcion pedido -> bool para la zona pedida. Acepta el id o
    nombre de una ZONA del tenant (radio sobre coordenadas o colonia), o texto
    libre que se compara con colonia/ciudad/CP."""
    z = (str(zone or '')).strip()
    if not z or z.lower() in ('todas', 'all', '*'):
        return (lambda p: True), {'type': 'all', 'label': 'Todas las zonas'}
    zrow = None
    try:
        if z.isdigit():
            r = query('SELECT * FROM ZONAS WHERE ZON_ID = ? AND ZON_EMP_ID = ?', [int(z), int(emp_id)])
        else:
            r = query('SELECT * FROM ZONAS WHERE ZON_EMP_ID = ? AND LOWER(ZON_NOMBRE) = ?', [int(emp_id), z.lower()])
        zrow = r[0] if r else None
    except Exception:
        zrow = None
    needle = z.lower().replace('_', ' ')
    if zrow:
        clat, clng = _f(_get(zrow, 'ZON_CENTRO_LAT')), _f(_get(zrow, 'ZON_CENTRO_LNG'))
        radio = _f(_get(zrow, 'ZON_RADIO_KM')) or 5.0
        name = (_get(zrow, 'ZON_NOMBRE') or '').lower()

        def in_zone(p):
            d = pedido_destino(p)
            if d and _valid_coord(clat, clng):
                return haversine_km(clat, clng, d[0], d[1]) <= radio
            col = (_get(p, 'PED_DESTINO_COL') or '').lower()
            return bool(col) and (col in name or name in col)
        return in_zone, {'type': 'zona', 'label': _get(zrow, 'ZON_NOMBRE'), 'radio_km': radio}

    def by_text(p):
        hay = ' '.join(str(_get(p, k) or '') for k in ('PED_DESTINO_COL', 'PED_DESTINO_CIUDAD', 'PED_DESTINO_CP')).lower()
        return needle in hay
    return by_text, {'type': 'texto', 'label': z}


def demand_forecast(emp_id, zone=None, days=90, now=None):
    """Pronostico por hora y dia de la semana con el historico REAL de PEDIDOS
    del tenant: promedio de pedidos por hora para el dia de hoy y por dia de la
    semana, en la zona pedida."""
    now = now or datetime.now()
    rows = get_pedidos(emp_id, days=days, limit=20000)
    flt, zinfo = _zone_filter(emp_id, zone)
    selected = [p for p in rows if flt(p)]
    dts = [to_dt(_get(p, 'PED_FECHA_PEDIDO')) for p in selected]
    dts = [d for d in dts if d]
    if dts:
        first = min(dts)
        span_days = max(1, (now.date() - first.date()).days + 1)
    else:
        span_days = days
    weeks = max(1.0, span_days / 7.0)
    by_wd_hour, by_wd = {}, {}
    for d in dts:
        by_wd_hour[(d.weekday(), d.hour)] = by_wd_hour.get((d.weekday(), d.hour), 0) + 1
        by_wd[d.weekday()] = by_wd.get(d.weekday(), 0) + 1
    wd = now.weekday()
    hourly = []
    peak_val = max([by_wd_hour.get((wd, h), 0) for h in range(24)] or [0]) / weeks
    for h in range(24):
        avg = by_wd_hour.get((wd, h), 0) / weeks
        level = _level(avg, peak_val)
        hourly.append({'hour': h, 'time_label': f'{h:02d}:00', 'predicted_orders': round(avg, 2),
                       'demand_level': level, 'recommended_drivers': max(1, math.ceil(avg / 4)) if avg else 0})
    weekly = []
    for d in range(7):
        avg = by_wd.get(d, 0) / weeks
        hours = [by_wd_hour.get((d, h), 0) for h in range(24)]
        weekly.append({'day': d, 'day_name': _DAYS[d], 'predicted_orders': round(avg, 2),
                       'peak_hour': hours.index(max(hours)) if any(hours) else None,
                       'recommended_drivers': max(1, math.ceil(avg / 25)) if avg else 0})
    current = hourly[now.hour]
    next_peak = None
    for h in range(now.hour + 1, 24):
        if hourly[h]['demand_level'] == 'high':
            next_peak = h
            break
    recs = {
        'high': ('Activar todos los choferes disponibles', 'Hora fuerte segun tu historial en esta zona.', True),
        'medium': ('Mantener operacion normal', 'Demanda moderada segun tu historial.', False),
        'low': ('Reducir choferes activos', 'Tu historial marca poca demanda a esta hora.', False),
        'minimal': ('Solo esenciales', 'Sin pedidos historicos a esta hora en esta zona.', False),
    }
    a, m, surge = recs[current['demand_level']]
    return {
        'zone': zinfo,
        'basis': {'source': 'PEDIDOS del tenant', 'days_analyzed': span_days, 'orders_analyzed': len(dts)},
        'hourly_forecast': hourly,
        'weekly_forecast': weekly,
        'recommendations': {'zone': zinfo.get('label'), 'current_level': current['demand_level'],
                            'recommendations': {'action': a, 'message': m, 'surge_pricing': surge},
                            'next_peak_hour': next_peak},
        'insufficient_data': len(dts) < 10,
    }


def _level(value, peak):
    if not value or not peak:
        return 'minimal'
    r = value / peak
    if r >= 0.75:
        return 'high'
    if r >= 0.4:
        return 'medium'
    return 'low'


def current_demand_level(emp_id, now=None):
    """Nivel de demanda ahora: pedidos de la ultima hora contra el promedio
    historico del tenant para esta hora y dia."""
    now = now or datetime.now()
    f = demand_forecast(emp_id, None, now=now)
    expected = f['hourly_forecast'][now.hour]['predicted_orders']
    since = (now - timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%S')
    rows = query('SELECT PED_FECHA_PEDIDO FROM PEDIDOS WHERE EMP_ID = ? AND PED_FECHA_PEDIDO >= ?',
                 [int(emp_id), _cutoff(1)])
    last_hour = sum(1 for r in rows if (to_dt(_get(r, 'PED_FECHA_PEDIDO')) or datetime.min).strftime('%Y-%m-%dT%H:%M:%S') >= since)
    if not expected:
        level = 'high' if last_hour >= 5 else 'medium' if last_hour >= 1 else 'low'
    else:
        ratio = last_hour / expected
        level = 'high' if ratio >= 1.5 else 'medium' if ratio >= 0.7 else 'low'
    return {'level': level, 'orders_last_hour': last_hour, 'expected_this_hour': expected}


# ============================================================
# TARIFAS, FRAUDE, POLITICAS
# ============================================================
def tenant_tariff(emp_id, servicio=None):
    """Tarifa vigente del tenant (ZONA_TARIFAS) para el servicio pedido."""
    try:
        rows = query("SELECT * FROM ZONA_TARIFAS WHERE ZTA_EMP_ID = ? AND ZTA_ACTIVO = 'S' ORDER BY ZTA_ID", [int(emp_id)])
    except Exception:
        rows = []
    if not rows:
        return None
    if servicio:
        for r in rows:
            if (_get(r, 'ZTA_SERVICIO') or '').upper() == str(servicio).upper():
                return r
    for r in rows:
        if (_get(r, 'ZTA_SERVICIO') or '').upper() == 'ESTANDAR':
            return r
    return rows[0]


def customer_history(emp_id, phone=None, email=None, cli_id=None, exclude_ped_id=None):
    """Historial real del cliente dentro del tenant para el detector de fraude."""
    conds, params = [], []
    if cli_id:
        conds.append('CLI_ID = ?')
        params.append(int(cli_id))
    if phone:
        conds.append('PED_CLIENTE_TELEFONO = ?')
        params.append(str(phone))
    if email:
        conds.append("LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?")
        params.append(str(email).strip().lower())
    if not conds:
        return {}
    rows = query('SELECT PED_ID, PED_ESTADO, PED_FECHA_PEDIDO, PED_COSTO_TOTAL FROM PEDIDOS WHERE EMP_ID = ? AND ('
                 + ' OR '.join(conds) + ')', [int(emp_id)] + params)
    rows = [r for r in rows if not exclude_ped_id or int(_get(r, 'PED_ID')) != int(exclude_ped_id)]
    now = datetime.now()
    last_hour = sum(1 for r in rows if (to_dt(_get(r, 'PED_FECHA_PEDIDO')) or datetime.min) >= now - timedelta(hours=1))
    cancel = sum(1 for r in rows if _get(r, 'PED_ESTADO') in ('CANCELADO', 'FALLIDO', 'NO_ENTREGADO'))
    ped_ids = [int(_get(r, 'PED_ID')) for r in rows][:500]
    incid = 0
    if ped_ids:
        try:
            ir = query('SELECT COUNT(*) AS N FROM INCIDENCIAS WHERE EMP_ID = ? AND PED_ID IN ('
                       + ','.join('?' * len(ped_ids)) + ')', [int(emp_id)] + ped_ids)
            incid = int(_get(ir[0], 'N') or 0) if ir else 0
        except Exception:
            incid = 0
    totals = [_f(_get(r, 'PED_COSTO_TOTAL')) or 0 for r in rows]
    return {
        'total_orders': len(rows),
        'orders_last_hour': last_hour,
        'cancelled_or_failed': cancel,
        'incidents': incid,
        'fraud_flags': incid,
        'avg_order_total': round(sum(totals) / len(totals), 2) if totals else 0,
    }


def tenant_payment_methods(emp_id):
    try:
        rows = query("SELECT PMT_TIPO, PMT_NOMBRE FROM PAGOS_METODOS WHERE EMP_ID = ? AND PMT_ACTIVO = 'S'", [int(emp_id)])
    except Exception:
        rows = []
    return [(_get(r, 'PMT_NOMBRE') or _get(r, 'PMT_TIPO') or '').strip() for r in rows if (_get(r, 'PMT_NOMBRE') or _get(r, 'PMT_TIPO'))]


def tenant_policies(emp_id):
    """Politicas que el tenant haya escrito en su configuracion (TENANT_CONFIG.
    TC_FEATURES, JSON). Claves reconocidas: politica_cancelacion,
    politica_reembolso, horario_soporte, email_facturacion, tiempos_entrega."""
    try:
        rows = query('SELECT TC_FEATURES FROM TENANT_CONFIG WHERE EMP_ID = ? ORDER BY TC_ID DESC LIMIT 1', [int(emp_id)])
    except Exception:
        rows = []
    if not rows:
        return {}
    raw = _get(rows[0], 'TC_FEATURES')
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    keys = ('politica_cancelacion', 'politica_reembolso', 'horario_soporte', 'email_facturacion', 'tiempos_entrega')
    pol = data.get('politicas') if isinstance(data.get('politicas'), dict) else data
    return {k: str(pol[k])[:500] for k in keys if pol.get(k)}


def order_status_for_user(emp_id, numero, rol, usu_id):
    """Estado de un pedido por numero, respetando el alcance del rol:
    admin/operacion cualquiera del tenant, cliente solo los suyos (por email),
    chofer solo los que tiene asignados."""
    rows = query('SELECT PED_ID, PED_NUMERO, PED_ESTADO, PED_FECHA_ENTREGA_EST, PED_FECHA_ENTREGA_REAL, '
                 'PED_CLIENTE_EMAIL, CHO_ID FROM PEDIDOS WHERE EMP_ID = ? AND UPPER(PED_NUMERO) = ?',
                 [int(emp_id), str(numero).upper()])
    if not rows:
        return None
    p = rows[0]
    if rol == 'cliente':
        u = query('SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?', [usu_id, int(emp_id)])
        email = (_get(u[0], 'USU_EMAIL') or '').strip().lower() if u else ''
        if not email or (_get(p, 'PED_CLIENTE_EMAIL') or '').strip().lower() != email:
            return None
    elif rol == 'chofer':
        c = query('SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID = ? AND EMP_ID = ?', [usu_id, int(emp_id)])
        if not c or _get(p, 'CHO_ID') is None or int(_get(p, 'CHO_ID')) != int(_get(c[0], 'CHO_ID')):
            return None
    elif rol not in BUSINESS_ROLES:
        return None
    return p
