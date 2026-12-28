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
import threading
import pedido_eventos as eventos

mobile_bp = Blueprint('mobile_api', __name__)


def _emp_id():
    return getattr(g, 'emp_id', None)


def _evidence_refs(row):
    """Referencias de evidencia (fotos y firma) de un pedido.

    Fuentes: ENTREGAS.ENT_EVIDENCIA / ENT_FIRMA (campos que usa la PWA) y las
    entradas 'Fotos: ...' / 'Firma: ...' de PEDIDO_HISTORIAL (donde la app
    nativa registra lo que sube). Acepta referencias del storage privado
    (sb://...) y URLs http(s)."""
    ped_id = row.get('PED_ID') if row else None
    if not ped_id:
        return [], None
    emp_id = row.get('EMP_ID') or _emp_id()
    fotos, firma = [], None

    def add(text, destino):
        for token in str(text or '').split():
            if token.startswith(('http://', 'https://', 'sb://')) and token not in destino:
                destino.append(token)

    try:
        if emp_id:
            rows = query("SELECT ENT_EVIDENCIA, ENT_FIRMA FROM ENTREGAS WHERE PED_ID=? AND EMP_ID=?",
                         [ped_id, emp_id])
            for r in rows:
                add(r.get('ENT_EVIDENCIA'), fotos)
                f = []
                add(r.get('ENT_FIRMA'), f)
                if f:
                    firma = f[0]
        hist = query(
            "SELECT HIS_OBSERVACIONES FROM PEDIDO_HISTORIAL WHERE PED_ID=? ORDER BY HIS_ID",
            [ped_id],
        )
        for h in hist:
            obs = str(h.get('HIS_OBSERVACIONES') or '')
            for parte in obs.split(' | '):
                if parte.startswith('Fotos:'):
                    add(parte, fotos)
                elif parte.startswith('Firma:'):
                    f = []
                    add(parte, f)
                    if f:
                        firma = f[0]
    except Exception:
        pass
    return fotos, firma


def _evidence_urls(row):
    """URLs de evidencia listas para mostrar: las del storage privado se
    firman con vida corta; las http(s) externas se devuelven tal cual."""
    fotos, _firma = _evidence_refs(row)
    try:
        from storage_service import firmar_referencias
        return firmar_referencias(fotos)
    except Exception:
        return [u for u in fotos if u.startswith(('http://', 'https://'))]


def _signature_url(row):
    _fotos, firma = _evidence_refs(row)
    if not firma:
        return None
    try:
        from storage_service import firmar_referencias
        urls = firmar_referencias([firma])
        return urls[0] if urls else None
    except Exception:
        return firma if firma.startswith(('http://', 'https://')) else None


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


# Cache de geocodificacion (direccion normalizada -> (lat, lon, expira)).
_GEO_CACHE = {}
_GEO_LOCK = threading.Lock()
_GEO_TTL_OK = 7 * 24 * 3600
_GEO_TTL_FALLA = 10 * 60
_GEO_MAX = 1000


def _geocode_cached(direccion, pais='MX'):
    """Geocodifica con el mismo geocodificador del backend (server._geocode_address,
    Nominatim con timeout de 5 s), con cache en memoria. Las fallas tambien se
    cachean un rato para no castigar cada alta con otro timeout."""
    clave = ' '.join(str(direccion or '').lower().split())
    if not clave:
        return None, None
    pais = (pais or 'MX').upper()
    if pais != 'MX':
        clave = pais + '|' + clave
    ahora = time.time()
    with _GEO_LOCK:
        hit = _GEO_CACHE.get(clave)
        if hit and hit[2] > ahora:
            return hit[0], hit[1]
    lat = lon = None
    try:
        from server import _geocode_address
        lat, lon = _geocode_address(direccion, pais=pais)
    except Exception:
        lat = lon = None
    with _GEO_LOCK:
        if len(_GEO_CACHE) >= _GEO_MAX:
            for k in sorted(_GEO_CACHE, key=lambda k: _GEO_CACHE[k][2])[:_GEO_MAX // 10]:
                _GEO_CACHE.pop(k, None)
        _GEO_CACHE[clave] = (lat, lon, ahora + (_GEO_TTL_OK if lat is not None else _GEO_TTL_FALLA))
    return lat, lon


def _cotizar_envio(emp_id, service, peso_kg, valor_declarado,
                   dest_lat, dest_lon, dest_text='', origin_lat=None, origin_lon=None,
                   prioridad=None):
    """Costo del envio calculado SOLO en el servidor (ignora estimated_cost del
    cliente) y su desglose.

    Distancia: la real origen->destino (haversine) cuando hay coordenadas de
    ambos puntos. Sin distancia no se inventa un kilometraje: se cobra la
    tarifa de la zona del tenant sin el componente por km (o la base de la
    regla general) y el desglose lo dice.

    1) Si el tenant tiene ZONAS/ZONA_TARIFAS activas para el servicio, se aplica
       la tarifa de la zona del destino: base + por kg + por km + seguro, con el
       monto minimo configurado. 2) Sin tarifas configuradas, regla general:
       max(35, 85 + 2*kg + 8.5*km).

    Prioridad URGENTE: se suma el recargo de la tarifa (Zonas y tarifas; $50
    si no hay tarifa), encima del minimo, como promete la web."""
    from tarifas import es_urgente, recargo_urgente_de_tarifa, RECARGO_URGENTE_DEFAULT
    urgente = es_urgente(prioridad)
    distancia_km = _haversine_km(origin_lat, origin_lon, dest_lat, dest_lon)
    if distancia_km is not None:
        distancia_km = round(distancia_km, 2)
    desglose = {
        'servicio': service,
        'peso_kg': peso_kg,
        'distancia_km': distancia_km,
        'distancia_fuente': 'coordenadas' if distancia_km is not None else 'no_disponible',
    }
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
            scored.sort(key=lambda t: t[0])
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
            base = float(t.get('ZTA_MONTO_BASE') or 0)
            por_kg = float(t.get('ZTA_MONTO_POR_KG') or 0)
            por_km = float(t.get('ZTA_MONTO_POR_KM') or 0)
            cargo_peso = peso_kg * por_kg
            cargo_dist = (distancia_km or 0) * por_km
            seguro = (valor_declarado * float(t.get('ZTA_SEGURO_PCT') or 0) / 100.0) if valor_declarado > 0 else 0
            minimo = float(t.get('ZTA_MONTO_MINIMO') or 0)
            subtotal = base + cargo_peso + cargo_dist + seguro
            recargo = recargo_urgente_de_tarifa(t) if urgente else 0.0
            total = round(max(subtotal, minimo) + recargo, 2)
            desglose.update({
                'metodo': 'tarifa_zona', 'zona': zona.get('ZON_NOMBRE'),
                'base': round(base, 2), 'por_kg': por_kg, 'cargo_peso': round(cargo_peso, 2),
                'por_km': por_km, 'cargo_distancia': round(cargo_dist, 2),
                'seguro': round(seguro, 2), 'minimo': minimo,
                'se_aplico_minimo': subtotal < minimo,
                'urgente': urgente, 'recargo_urgente': round(recargo, 2), 'total': total,
            })
            if distancia_km is None:
                desglose['nota'] = ('No se pudo calcular la distancia origen-destino: se aplico la tarifa '
                                    'de la zona sin cargo por kilometro.')
                desglose['nota_codigo'] = 'SIN_DISTANCIA_ZONA'  # las apps la traducen (12 idiomas)
            return desglose
    base, por_kg, por_km, minimo = 85.0, 2.0, 8.5, 35.0
    cargo_peso = por_kg * peso_kg
    cargo_dist = por_km * (distancia_km or 0)
    subtotal = base + cargo_peso + cargo_dist
    recargo = RECARGO_URGENTE_DEFAULT if urgente else 0.0
    total = round(max(minimo, subtotal) + recargo, 2)
    desglose.update({
        'metodo': 'regla_general', 'zona': None,
        'base': base, 'por_kg': por_kg, 'cargo_peso': round(cargo_peso, 2),
        'por_km': por_km, 'cargo_distancia': round(cargo_dist, 2),
        'seguro': 0.0, 'minimo': minimo, 'se_aplico_minimo': subtotal < minimo,
        'urgente': urgente, 'recargo_urgente': round(recargo, 2), 'total': total,
    })
    if distancia_km is None:
        desglose['nota'] = ('No se pudo calcular la distancia origen-destino: se cobro la base y el peso, '
                            'sin cargo por kilometro.')
        desglose['nota_codigo'] = 'SIN_DISTANCIA_GENERAL'  # las apps la traducen (12 idiomas)
    return desglose


def _calculate_shipping_cost(emp_id, service, peso_kg, valor_declarado,
                             dest_lat, dest_lon, dest_text='', origin_lat=None, origin_lon=None):
    """Total del envio (ver _cotizar_envio para el desglose)."""
    return _cotizar_envio(emp_id, service, peso_kg, valor_declarado, dest_lat, dest_lon,
                          dest_text, origin_lat, origin_lon)['total']


def _split_data_uri(item, default_type='image/jpeg'):
    """(content_type, base64) de un data URI o base64 puro; None si no aplica."""
    if not isinstance(item, str) or not item:
        return None
    if item.startswith('data:'):
        try:
            header, b64 = item.split(',', 1)
        except ValueError:
            return None
        ct = default_type
        if 'image/' in header:
            ct = header.split(';')[0].split(':')[1] or default_type
        return (ct, b64) if b64 else None
    if item.startswith(('http://', 'https://', 'file://', 'sb://')):
        return None
    if len(item) < 100:
        return None
    return default_type, item


def _upload_evidence_photos(evidence, emp_id, ped_id):
    """Sube evidencia base64 (data:image/... o base64 puro) al storage privado
    y devuelve sus referencias. Las URIs locales (file://) se ignoran (no hay
    binario que subir); las URLs/referencias ya subidas se conservan. Solo
    JPEG/PNG y con tope de tamano (lo valida storage_service). Best-effort: si
    el storage no esta configurado devuelve lista vacia y el caller registra
    solo el conteo."""
    urls = []
    try:
        from storage_service import upload_evidencia
    except Exception:
        return urls
    for item in (evidence or [])[:6]:  # tope de 6 fotos por entrega
        if not isinstance(item, str) or not item:
            continue
        if item.startswith(('http://', 'https://', 'sb://')):
            # Una foto ya subida vuelve como URL firmada (caduca): se guarda
            # su referencia estable del storage privado.
            try:
                from storage_service import referencia_estable
                item = referencia_estable(item)
            except Exception:
                pass
            if item not in urls:
                urls.append(item)
            continue
        partes = _split_data_uri(item)
        if not partes:
            continue
        content_type, b64 = partes
        url = upload_evidencia(b64, content_type, emp_id, ped_id)
        if url:
            urls.append(url)
    return urls


def _upload_signature(signature, emp_id, ped_id):
    """Sube la firma digital del destinatario (PNG base64) igual que las fotos."""
    partes = _split_data_uri(signature, 'image/png')
    if not partes:
        return None
    try:
        from storage_service import upload_evidencia
    except Exception:
        return None
    return upload_evidencia(partes[1], partes[0], emp_id, ped_id, tipo='firma')


CHOFER_SIN_PERFIL = ('Tu usuario no esta ligado a un perfil de chofer. '
                     'Pide a tu admin que te asigne desde el panel (Choferes > Vincular usuario).')


def _chofer_profile():
    """Perfil CHOFERES del usuario chofer autenticado.

    Solo se liga por CHO_USU_ID o por email EXACTO de un perfil que no tenga
    otro usuario. Nunca se toma "el primer chofer libre" ni el de otro usuario
    (eso dejaba a admin/operacion o a un chofer nuevo quedarse con el perfil,
    pedidos y GPS de otro). La vinculacion manual es
    PUT /api/choferes/<id>/link-usuario."""
    if getattr(g, 'rol', None) != 'chofer':
        return None
    emp_id = _emp_id()
    usu_id = getattr(g, 'usu_id', None)
    if not usu_id or not emp_id:
        return None
    rows = query(
        "SELECT * FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=? ORDER BY CHO_ID",
        [usu_id, emp_id],
    )
    if rows:
        return rows[0]

    user = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?", [usu_id, emp_id])
    email = (user[0].get('USU_EMAIL') or '').strip().lower() if user else ''
    if not email or '@' not in email:
        return None
    by_email = query(
        "SELECT * FROM CHOFERES WHERE EMP_ID=? AND LOWER(TRIM(COALESCE(CHO_EMAIL,'')))=? "
        "AND (CHO_USU_ID IS NULL OR CHO_USU_ID=0) ORDER BY CHO_ID",
        [emp_id, email],
    )
    if len(by_email) != 1:
        # Ninguno o ambiguo (dos perfiles con el mismo email): lo decide el admin.
        return None
    n = execute(
        "UPDATE CHOFERES SET CHO_USU_ID=? WHERE CHO_ID=? AND EMP_ID=? AND (CHO_USU_ID IS NULL OR CHO_USU_ID=0)",
        [usu_id, by_email[0]['CHO_ID'], emp_id],
    )
    if not n:
        return None
    by_email[0]['CHO_USU_ID'] = usu_id
    return by_email[0]


def _sin_perfil_chofer():
    return jsonify({'success': False, 'error': CHOFER_SIN_PERFIL, 'code': 'CHOFER_SIN_PERFIL'}), 409


def _chofer_puede_ver(row, chofer):
    """Un chofer ve sus pedidos y los pendientes sin asignar de su tenant."""
    if not chofer or not row:
        return False
    cho = row.get('CHO_ID')
    return cho == chofer['CHO_ID'] or (not cho and (row.get('PED_ESTADO') or 'PENDIENTE') == 'PENDIENTE')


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
        'moneda': row.get('PED_MONEDA') or 'MXN',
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
        'signature_url': _signature_url(row),
        'payment_status': row.get('PED_PAGO_ESTATUS') or 'PENDIENTE',
        'cod_required': (eventos.es_forma_pago_efectivo(row.get('PED_FORMA_PAGO') or 'EFECTIVO')
                         and str(row.get('PED_PAGO_ESTATUS') or 'PENDIENTE').upper()
                         not in eventos.ESTATUS_PAGO_LIQUIDADO),
        'amount_collected': row.get('PED_CANTIDAD_COBRADA'),
        'distance_km': row.get('PED_DISTANCIA_KM'),
    }


@mobile_bp.route('/api/deliveries', methods=['GET'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_deliveries():
    emp_id = _emp_id()
    status = request.args.get('status')
    if getattr(g, 'rol', None) != 'chofer':
        # Admin/operacion: cola activa del tenant (sin tomar ningun perfil de chofer).
        sql = "SELECT * FROM PEDIDOS WHERE EMP_ID = ?"
        params = [emp_id]
        if status:
            sql += ' AND PED_ESTADO = ?'
            params.append(status)
        else:
            sql += " AND PED_ESTADO IN ('PENDIENTE','ASIGNADO','EN_RUTA')"
        sql += ' ORDER BY PED_FECHA_PEDIDO DESC LIMIT 200'
        return jsonify([_map_pedido(r) for r in query(sql, params)])

    chofer = _chofer_profile()
    if not chofer:
        return _sin_perfil_chofer()

    sql = (
        'SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND (CHO_ID = ? OR CHO_ID IS NULL) '
        "AND PED_ESTADO NOT IN ('ELIMINADO','CANCELADO')"
    )
    params = [emp_id, chofer['CHO_ID']]
    if status:
        sql += ' AND PED_ESTADO = ?'
        params.append(status)
    else:
        # Active work queue: assigned to me + unassigned pendings
        sql += " AND PED_ESTADO IN ('PENDIENTE','ASIGNADO','EN_RUTA')"
    sql += ' ORDER BY PED_FECHA_PEDIDO DESC LIMIT 200'
    rows = query(sql, params)
    out = []
    for r in rows:
        if r.get('CHO_ID') is None and (r.get('PED_ESTADO') or 'PENDIENTE') != 'PENDIENTE':
            continue
        d = chofer if r.get('CHO_ID') == chofer['CHO_ID'] else None
        out.append(_map_pedido(r, d))
    return jsonify(out)


@mobile_bp.route('/api/deliveries/history', methods=['GET'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_deliveries_history():
    emp_id = _emp_id()
    period = request.args.get('period', 'all')
    estados = "('ENTREGADO','CANCELADO','FALLIDO','NO_ENTREGADO','DEVUELTO')"
    chofer = None
    if getattr(g, 'rol', None) == 'chofer':
        chofer = _chofer_profile()
        if not chofer:
            return _sin_perfil_chofer()
        rows = query(
            f"SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND CHO_ID = ? AND PED_ESTADO IN {estados} "
            "ORDER BY PED_FECHA_PEDIDO DESC LIMIT 300",
            [emp_id, chofer['CHO_ID']],
        )
    else:
        rows = query(
            f"SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND PED_ESTADO IN {estados} "
            "ORDER BY PED_FECHA_PEDIDO DESC LIMIT 300",
            [emp_id],
        )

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


def _cargar_pedido_visible(ped_id):
    """Pedido del tenant que el usuario puede ver, o (None, respuesta_error).

    - cliente: solo si PED_CLIENTE_EMAIL es su email (mismo criterio que
      _cliente_email_scope del panel web);
    - chofer: los suyos y los pendientes sin asignar;
    - admin/operacion/superadmin: todo su tenant."""
    emp_id = _emp_id()
    rol = getattr(g, 'rol', None)
    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [ped_id, emp_id])
    if not rows:
        return None, (jsonify({'error': 'Envío no encontrado'}), 404)
    row = rows[0]
    if rol == 'cliente':
        email, _nombre = _cliente_email()
        if not email or (row.get('PED_CLIENTE_EMAIL') or '').strip().lower() != email:
            return None, (jsonify({'error': 'Envío no encontrado'}), 404)
    elif rol == 'chofer':
        chofer = _chofer_profile()
        if not chofer:
            return None, _sin_perfil_chofer()
        if not _chofer_puede_ver(row, chofer):
            return None, (jsonify({'error': 'Entrega no encontrada'}), 404)
    return row, None


def _driver_de(row):
    if not row or not row.get('CHO_ID'):
        return None
    d = query('SELECT * FROM CHOFERES WHERE CHO_ID = ? AND EMP_ID = ?', [row['CHO_ID'], row.get('EMP_ID') or _emp_id()])
    return d[0] if d else None


@mobile_bp.route('/api/deliveries/<int:delivery_id>', methods=['GET'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin', 'cliente')
def mobile_delivery_detail(delivery_id):
    row, err = _cargar_pedido_visible(delivery_id)
    if err:
        return err
    return jsonify(_map_pedido(row, _driver_de(row)))


def _historial(ped_id, estado, obs=''):
    try:
        execute(
            'INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) VALUES (?, ?, ?, ?)',
            [ped_id, estado, getattr(g, 'usuario', None) or 'MOBILE', obs],
        )
    except Exception:
        pass


def _autorizar_cambio_chofer(row, nuevo):
    """Valida que un chofer pueda mover este pedido a `nuevo`.
    Devuelve (chofer, respuesta_error)."""
    chofer = _chofer_profile()
    if not chofer:
        return None, _sin_perfil_chofer()
    actual_cho = row.get('CHO_ID')
    if actual_cho and actual_cho != chofer['CHO_ID']:
        return None, (jsonify({'success': False, 'error': 'No autorizado: este pedido no esta asignado a tu perfil'}), 403)
    if not actual_cho and (row.get('PED_ESTADO') or 'PENDIENTE') != 'PENDIENTE':
        return None, (jsonify({'success': False, 'error': 'No autorizado: el pedido no esta disponible'}), 403)
    err = eventos.validar_transicion_chofer(row.get('PED_ESTADO'), nuevo)
    if err:
        return None, (jsonify({'success': False, 'error': err, 'code': 'TRANSICION_INVALIDA'}), 409)
    return chofer, None


@mobile_bp.route('/api/deliveries/<int:delivery_id>/status', methods=['PUT', 'POST'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_delivery_status(delivery_id):
    emp_id = _emp_id()
    rol = getattr(g, 'rol', None)
    data = request.json or {}
    status = eventos.normalizar_estado(data.get('status') or data.get('estado'))
    if not status:
        return jsonify({'error': 'status requerido'}), 400
    err = eventos.validar_estado(status)
    if err:
        return jsonify({'success': False, 'error': err}), 400

    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    if not rows:
        return jsonify({'error': 'Entrega no encontrada'}), 404
    row = rows[0]

    chofer = None
    if rol == 'chofer':
        chofer, resp = _autorizar_cambio_chofer(row, status)
        if resp:
            return resp

    # Contra entrega: el cobro se registra por la misma via validada que
    # /api/pedidos/<id>/collect-cash (monto esperado del servidor, un solo
    # cobro por pedido, incidencia si no cuadra). Antes cod_amount solo
    # pisaba PED_CANTIDAD_COBRADA y nunca creaba el DRIVER_CASH_HOLDINGS.
    cobro = None
    cod_amount = data.get('cod_amount')
    requiere_cobro = (status == 'ENTREGADO'
                      and eventos.es_forma_pago_efectivo(row.get('PED_FORMA_PAGO') or 'EFECTIVO')
                      and str(row.get('PED_PAGO_ESTATUS') or 'PENDIENTE').upper() not in eventos.ESTATUS_PAGO_LIQUIDADO
                      and not eventos.cobro_ya_registrado(emp_id, delivery_id))
    if requiere_cobro and cod_amount in (None, '') and rol == 'chofer':
        return jsonify({'success': False, 'code': 'COBRO_REQUERIDO',
                        'error': 'Este pedido es contra entrega: registra el monto cobrado (cod_amount).',
                        'monto_esperado': float(row.get('PED_COSTO_TOTAL') or 0)}), 400

    if chofer and not row.get('CHO_ID'):
        # El chofer toma un pendiente sin asignar
        execute('UPDATE PEDIDOS SET CHO_ID = ? WHERE PED_ID = ? AND EMP_ID = ? AND CHO_ID IS NULL',
                [chofer['CHO_ID'], delivery_id, emp_id])
        row['CHO_ID'] = chofer['CHO_ID']

    if requiere_cobro and cod_amount not in (None, ''):
        try:
            cobro = eventos.registrar_cobro_contraentrega(
                emp_id, delivery_id, cod_amount, getattr(g, 'usuario', '') or 'MOBILE', rol,
                cho_id_actor=chofer['CHO_ID'] if chofer else None,
                notas=str(data.get('cod_notes') or 'Cobro desde app chofer'))
        except eventos.CobroError as e:
            return jsonify({'success': False, 'error': e.mensaje, 'code': e.codigo}), e.status

    historial_obs = []
    evidence = data.get('evidence_photos') or []
    urls = []
    if evidence:
        urls = _upload_evidence_photos(evidence, emp_id, delivery_id)
        historial_obs.append(f"Fotos: {' '.join(urls)}" if urls else f"Fotos: {len(evidence)}")
    firma_ref = None
    if data.get('signature'):
        firma_ref = _upload_signature(data.get('signature'), emp_id, delivery_id)
        historial_obs.append(f'Firma: {firma_ref}' if firma_ref else 'Firma: no se pudo subir')
    if cobro:
        historial_obs.append(f"COD: {cobro['monto']:.2f}")

    if status == 'ENTREGADO':
        execute(
            """UPDATE PEDIDOS SET PED_ESTADO = ?,
               PED_FECHA_ENTREGA_REAL = COALESCE(CAST(NOW() AS TEXT), PED_FECHA_ENTREGA_REAL)
               WHERE PED_ID = ? AND EMP_ID = ?""",
            [status, delivery_id, emp_id],
        )
    else:
        execute('UPDATE PEDIDOS SET PED_ESTADO = ? WHERE PED_ID = ? AND EMP_ID = ?',
                [status, delivery_id, emp_id])
    _historial(delivery_id, status, ' | '.join(historial_obs))

    # Mismo flujo que el panel web: ENTREGAS + correo/SMS/WhatsApp + push.
    eventos.sincronizar_entrega(emp_id, delivery_id, status, evidencia=urls[0] if urls else None,
                                notas=data.get('notes'), cho_id=row.get('CHO_ID'))
    if firma_ref:
        try:
            execute('UPDATE ENTREGAS SET ENT_FIRMA=? WHERE PED_ID=? AND EMP_ID=?', [firma_ref, delivery_id, emp_id])
        except Exception:
            pass
    eventos.notificar_cambio_estado(emp_id, delivery_id, status, razon=data.get('notes') or data.get('razon'))

    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    return jsonify({'success': True, 'message': f'Estado actualizado a {status}',
                    'cobro': cobro,
                    'delivery': _map_pedido(rows[0] if rows else None, chofer)})


@mobile_bp.route('/api/deliveries/<int:delivery_id>/report', methods=['POST'])
@requiere_rol('chofer', 'admin', 'operacion', 'superadmin')
def mobile_delivery_report(delivery_id):
    emp_id = _emp_id()
    data = request.json or {}
    notes = (data.get('notes') or data.get('nota') or '').strip()
    status = eventos.normalizar_estado(data.get('status') or 'FALLIDO')
    if not notes:
        return jsonify({'error': 'notes requerido'}), 400
    if status not in eventos.ESTADOS_REPORTE_CHOFER:
        return jsonify({'success': False,
                        'error': f"status de reporte invalido. Validos: {', '.join(eventos.ESTADOS_REPORTE_CHOFER)}"}), 400

    rows = query('SELECT * FROM PEDIDOS WHERE PED_ID = ? AND EMP_ID = ?', [delivery_id, emp_id])
    if not rows:
        return jsonify({'error': 'Entrega no encontrada'}), 404
    row = rows[0]

    cho_id = row.get('CHO_ID')
    if getattr(g, 'rol', None) == 'chofer':
        chofer, resp = _autorizar_cambio_chofer(row, status)
        if resp:
            return resp
        if not cho_id:
            execute('UPDATE PEDIDOS SET CHO_ID = ? WHERE PED_ID = ? AND EMP_ID = ? AND CHO_ID IS NULL',
                    [chofer['CHO_ID'], delivery_id, emp_id])
            cho_id = chofer['CHO_ID']

    execute('UPDATE PEDIDOS SET PED_ESTADO = ? WHERE PED_ID = ? AND EMP_ID = ?',
            [status, delivery_id, emp_id])
    _historial(delivery_id, status, notes)

    try:
        execute(
            '''INSERT INTO INCIDENCIAS (EMP_ID, PED_ID, CHO_ID, INC_TIPO, INC_DESCRIPCION, INC_RESUELTA, INC_USUARIO_REPORTA)
               VALUES (?, ?, ?, 'PROBLEMA_ENTREGA', ?, 'N', ?)''',
            [emp_id, delivery_id, cho_id, notes, getattr(g, 'usuario', None) or 'MOBILE'],
        )
    except Exception:
        pass

    eventos.sincronizar_entrega(emp_id, delivery_id, status, notas=notes, cho_id=cho_id)
    eventos.notificar_cambio_estado(emp_id, delivery_id, status, razon=notes)
    return jsonify({'success': True, 'message': 'Reporte enviado'})


def _rating_chofer(emp_id, cho_id=None):
    """Promedio REAL de las calificaciones del cliente (PEDIDOS.PED_CALIFICACION).
    Sin calificaciones devuelve None (antes se inventaba 4.0 + tasa)."""
    sql = "SELECT AVG(PED_CALIFICACION) AS PROM, COUNT(PED_CALIFICACION) AS N FROM PEDIDOS WHERE EMP_ID = ? AND PED_CALIFICACION IS NOT NULL"
    params = [emp_id]
    if cho_id:
        sql += ' AND CHO_ID = ?'
        params.append(cho_id)
    try:
        r = query(sql, params)
    except Exception:
        return None, 0
    if not r:
        return None, 0
    n = int(r[0].get('N') or r[0].get('n') or 0)
    prom = r[0].get('PROM') if 'PROM' in r[0] else r[0].get('prom')
    if not n or prom is None:
        return None, 0
    return round(float(prom), 1), n


@mobile_bp.route('/api/chofer/stats', methods=['GET'])
@requiere_rol('chofer', 'admin', 'superadmin')
def mobile_chofer_stats():
    emp_id = _emp_id()
    cho_id = None
    if getattr(g, 'rol', None) == 'chofer':
        chofer = _chofer_profile()
        if not chofer:
            return _sin_perfil_chofer()
        cho_id = chofer['CHO_ID']
        all_rows = query(
            "SELECT PED_ESTADO, PED_FECHA_PEDIDO FROM PEDIDOS WHERE EMP_ID = ? AND CHO_ID = ?",
            [emp_id, cho_id],
        )
    else:
        all_rows = query("SELECT PED_ESTADO, PED_FECHA_PEDIDO FROM PEDIDOS WHERE EMP_ID = ?", [emp_id])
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
    rating, n_ratings = _rating_chofer(emp_id, cho_id)

    return jsonify({'today': today_n, 'week': week_n, 'month': month_n,
                    'rating': rating, 'ratings_count': n_ratings})


def _parse_ts(valor):
    if not valor:
        return None
    try:
        txt = str(valor).replace('Z', '+00:00')
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is not None:
            from datetime import timezone
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime('%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        return None


def _num(valor, lo=None, hi=None):
    """float o None (nunca un valor inventado)."""
    if valor is None or valor == '':
        return None
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    if lo is not None and v < lo:
        return None
    if hi is not None:
        v = min(v, hi)
    return v


def _punto_gps(p):
    """Normaliza un punto GPS de la app. Velocidad en km/h: acepta
    'velocidad' (km/h), 'speed_mps' (m/s, como lo da expo-location) o 'speed'
    (legado, tal cual). Bateria solo si la app la manda; si no, NULL."""
    lat = _num(p.get('latitude', p.get('latitud', p.get('lat'))))
    lng = _num(p.get('longitude', p.get('longitud', p.get('lng'))))
    if lat is None or lng is None or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return None
    if p.get('velocidad') is not None:
        speed = _num(p.get('velocidad'), 0, 300)
    elif p.get('speed_mps') is not None:
        mps = _num(p.get('speed_mps'), 0)
        speed = round(mps * 3.6, 2) if mps is not None else None
        speed = min(speed, 300) if speed is not None else None
    else:
        speed = _num(p.get('speed'), 0, 300)
    heading = _num(p.get('heading', p.get('rumbo')), 0)
    if heading is not None:
        heading = heading % 360
    battery = _num(p.get('battery', p.get('bateria')), 0, 100)
    return {'lat': lat, 'lng': lng, 'speed': speed, 'heading': heading, 'battery': battery,
            'ts': _parse_ts(p.get('timestamp'))}


MAX_PUNTOS_LOTE = 100


@mobile_bp.route('/api/gps/update', methods=['POST'])
@requiere_rol('chofer')
def mobile_gps_update():
    """Posicion del chofer autenticado. Acepta un punto o un lote
    (`locations: [...]`, como lo entrega la tarea de segundo plano).
    Solo rol chofer: admin/operacion ya no pueden reportar (ni ligarse a un
    perfil ajeno al hacerlo)."""
    emp_id = _emp_id()
    data = request.json or {}
    lote = data.get('locations')
    if isinstance(lote, list) and lote:
        puntos = [x for x in (_punto_gps(p) for p in lote[:MAX_PUNTOS_LOTE] if isinstance(p, dict)) if x]
        if not puntos:
            return jsonify({'error': 'invalid coordinates'}), 400
    else:
        lat = data.get('latitude', data.get('latitud', data.get('lat')))
        lng = data.get('longitude', data.get('longitud', data.get('lng')))
        if lat is None or lng is None:
            return jsonify({'error': 'latitude/longitude required'}), 400
        punto = _punto_gps(data)
        if not punto:
            return jsonify({'error': 'invalid coordinates'}), 400
        puntos = [punto]

    chofer = _chofer_profile()
    if not chofer:
        return _sin_perfil_chofer()

    cho_id = chofer['CHO_ID']
    guardados = 0
    for pt in puntos:
        try:
            if pt['ts']:
                execute(
                    '''INSERT INTO TRACKING (EMP_ID, CHO_ID, TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_RUMBO,
                       TRK_BATERIA, TRK_FECHA) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                    [emp_id, cho_id, pt['lat'], pt['lng'], pt['speed'], pt['heading'], pt['battery'], pt['ts']],
                )
            else:
                execute(
                    '''INSERT INTO TRACKING (EMP_ID, CHO_ID, TRK_LATITUD, TRK_LONGITUD, TRK_VELOCIDAD, TRK_RUMBO,
                       TRK_BATERIA) VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    [emp_id, cho_id, pt['lat'], pt['lng'], pt['speed'], pt['heading'], pt['battery']],
                )
            guardados += 1
        except Exception:
            pass
    # La posicion actual es la mas reciente del lote.
    ultimo = max(puntos, key=lambda x: x['ts'] or '')
    try:
        execute(
            "UPDATE CHOFERES SET CHO_LAT_ACTUAL=?, CHO_LNG_ACTUAL=? WHERE CHO_ID=? AND EMP_ID=?",
            [ultimo['lat'], ultimo['lng'], cho_id, emp_id],
        )
    except Exception:
        pass

    try:
        from server import socketio
        socketio.emit('driver_location', {
            'choId': cho_id,
            'nombre': chofer.get('CHO_NOMBRE', ''),
            'apellido': chofer.get('CHO_APELLIDO', ''),
            'lat': ultimo['lat'], 'lng': ultimo['lng'],
            'speed': ultimo['speed'], 'heading': ultimo['heading'], 'battery': ultimo['battery'],
            'timestamp': datetime.now().isoformat(),
        }, room=f'emp_{emp_id}')
    except Exception:
        pass

    return jsonify({'success': True, 'guardados': guardados})


@mobile_bp.route('/api/push/register', methods=['POST'])
@requiere_auth
def mobile_push_register():
    emp_id = _emp_id()
    data = request.json or {}
    token = data.get('push_token') or data.get('token')
    platform = str(data.get('platform') or 'android')[:20]
    # El rol SIEMPRE sale del token: antes se aceptaba `role` del body y un
    # chofer se registraba como 'cliente' para recibir los avisos de todos.
    role = getattr(g, 'rol', '') or ''
    if not token or not isinstance(token, str) or len(token) > 300:
        return jsonify({'error': 'push_token required'}), 400
    try:
        # Un dispositivo pertenece a una sola sesion: si el token estaba
        # registrado por otro usuario (cambio de cuenta), se reasigna.
        execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE push_token=?", [token])
        execute(
            '''INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role)
               VALUES (?, ?, ?, ?, ?)''',
            [emp_id, getattr(g, 'usu_id', None), token, platform, role],
        )
    except Exception:
        return jsonify({'success': False, 'error': 'No se pudo registrar el dispositivo'}), 500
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
        execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE push_token=? AND emp_id=? AND usu_id=?",
                [token, emp_id, getattr(g, 'usu_id', None)])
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
        return jsonify({'success': False, 'error': 'Ya existe una cuenta con ese email', 'code': 'EMAIL_EXISTE'}), 400
    if query("SELECT EMP_ID FROM EMPRESAS WHERE UPPER(EMP_RFC)=?", [rfc]):
        return jsonify({'success': False, 'error': 'Ya existe una empresa con ese RFC', 'code': 'RFC_EXISTE'}), 400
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
    row, err = _cargar_pedido_visible(shipment_id)
    if err:
        return err
    return jsonify(_map_shipment(row, _driver_de(row)))


def _pais_emp(emp_id):
    try:
        from paises import pais_empresa
        return pais_empresa(emp_id)
    except Exception:
        return 'MX'


def _moneda_empresa(emp_id):
    try:
        from paises import moneda_empresa
        return moneda_empresa(emp_id)
    except Exception:
        return 'MXN'


def _metodos_pago_tenant(emp_id):
    """Codigos de forma de pago habilitados para el pais del tenant (los
    mismos que lista /api/mobile/payment-methods)."""
    country = 'MX'
    try:
        emp = query("SELECT EMP_PAIS FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        cfg = ([{'TFC_COUNTRY_CODE': emp[0]['EMP_PAIS']}] if emp and emp[0].get('EMP_PAIS') else
               query("SELECT TFC_COUNTRY_CODE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id]))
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
            {'id': 'EFECTIVO', 'code': 'EFECTIVO', 'name': 'Efectivo (contra entrega)', 'brand': 'Efectivo',
             'type': 'EFECTIVO', 'metodo': 'Efectivo', 'provider': ''},
            {'id': 'TARJETA', 'code': 'TARJETA', 'name': 'Tarjeta', 'brand': 'Tarjeta',
             'type': 'TARJETA', 'metodo': 'Tarjeta', 'provider': ''},
        ]
    return country, methods


def _normalizar_forma_pago(valor, emp_id):
    """Forma de pago valida para el tenant (o None). 'COD'/'CONTRA_ENTREGA'
    se guardan como EFECTIVO, que es lo que el resto del backend entiende."""
    codigo = str(valor or 'EFECTIVO').strip().upper().replace(' ', '_')
    if eventos.es_forma_pago_efectivo(codigo):
        codigo = 'EFECTIVO'
    _country, methods = _metodos_pago_tenant(emp_id)
    validos = {str(m.get('code') or '').upper() for m in methods}
    validos.add('EFECTIVO')  # el cobro contra entrega siempre esta disponible
    return codigo if codigo in validos else None


def _coord(valor):
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


@mobile_bp.route('/api/shipments', methods=['POST'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_shipment_create():
    emp_id = _emp_id()
    p = request.json or {}
    dest_dir = p.get('destination_address') or p.get('destinoDir') or p.get('destino') or ''
    if not dest_dir:
        return jsonify({'error': 'destination_address requerido'}), 400
    try:
        from saas_billing import verificar_limite
        limite = verificar_limite(emp_id, 'pedidos_mes')
    except Exception:
        limite = None
    if limite:
        return jsonify(limite), 402

    destino_lat = _coord(p.get('dest_lat'))
    destino_lon = _coord(p.get('dest_lng'))
    origen_lat = _coord(p.get('origin_lat'))
    origen_lon = _coord(p.get('origin_lng'))
    origen_dir = p.get('origin_address') or p.get('origen') or ''
    email, nombre_default = _cliente_email()
    cliente_nombre = p.get('destination_contact') or p.get('clienteNombre') or nombre_default
    from paises import tel_empresa
    cliente_tel = tel_empresa(emp_id, p.get('destination_phone') or p.get('clienteTelefono') or '')

    forma_pago = _normalizar_forma_pago(p.get('payment_method') or p.get('formaPago'), emp_id)
    if not forma_pago:
        _c, methods = _metodos_pago_tenant(emp_id)
        return jsonify({'success': False, 'error': 'Forma de pago no disponible',
                        'methods': [m['code'] for m in methods]}), 400

    if destino_lat is None or destino_lon is None:
        destino_lat, destino_lon = _geocode_cached(dest_dir, _pais_emp(emp_id))
    if (origen_lat is None or origen_lon is None) and origen_dir:
        origen_lat, origen_lon = _geocode_cached(origen_dir, _pais_emp(emp_id))

    try:
        numero = f"LM-{int(datetime.utcnow().timestamp() * 1000)}"
    except Exception:
        numero = 'LM-MOBILE'

    service = (p.get('service_type') or 'estandar').upper()
    if service == 'EXPRESS':
        service = 'EXPRESS'
    elif service == 'ECONOMICO':
        service = 'ECONOMICO'
    else:
        service = 'ESTANDAR'

    # Prioridad y bultos capturados (portal web / apps): antes se forzaban a
    # 'NORMAL' y 1, y el portal mandaba la prioridad como tipo de servicio.
    prioridad = str(p.get('priority') or p.get('prioridad') or 'NORMAL').strip().upper()
    if prioridad not in ('BAJA', 'NORMAL', 'ALTA', 'URGENTE'):
        prioridad = 'NORMAL'
    try:
        bultos = max(1, min(999, int(p.get('packages') or p.get('bultos') or 1)))
    except (TypeError, ValueError):
        bultos = 1

    try:
        peso_kg = max(0.0, float(p.get('weight_kg') or 0))
        valor_declarado = max(0.0, float(p.get('declared_value') or 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Peso o valor declarado invalido'}), 400
    # El costo lo fija el servidor con las tarifas del tenant y la distancia
    # real origen->destino; el valor que envio la app se ignora por completo.
    cotizacion = _cotizar_envio(
        emp_id, service, peso_kg, valor_declarado, destino_lat, destino_lon, dest_dir,
        origen_lat, origen_lon, prioridad=prioridad,
    )
    costo_total = cotizacion['total']

    execute(
        '''INSERT INTO PEDIDOS (
            EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO, PED_CLIENTE_EMAIL,
            PED_ORIGEN_DIR, PED_DESTINO_DIR, PED_DESTINO_COL, PED_DESTINO_CIUDAD,
            PED_PESO_KG, PED_BULTOS, PED_DESCRIPCION, PED_VALOR_DECLARADO, PED_COSTO_TOTAL,
            PED_FORMA_PAGO, PED_MONEDA, PED_TIPO_ENVIO, PED_PAGO_ESTATUS, PED_ESTADO,
            PED_PRIORIDAD, PED_DESTINO_LAT, PED_DESTINO_LON, PED_ORIGEN_LAT, PED_ORIGEN_LON,
            PED_LATITUD, PED_LONGITUD, PED_DISTANCIA_KM
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [
            emp_id, numero, cliente_nombre, cliente_tel, email or p.get('origin_contact_email') or '',
            origen_dir, dest_dir, p.get('dest_colonia') or '', p.get('dest_city') or '',
            peso_kg, bultos, p.get('description') or '',
            valor_declarado, costo_total,
            forma_pago, _moneda_empresa(emp_id), service,
            'PENDIENTE', 'PENDIENTE', prioridad, destino_lat, destino_lon, origen_lat, origen_lon,
            destino_lat, destino_lon, cotizacion.get('distancia_km'),
        ],
    )

    created = query(
        'SELECT * FROM PEDIDOS WHERE EMP_ID = ? AND PED_NUMERO = ? ORDER BY PED_ID DESC LIMIT 1',
        [emp_id, numero],
    )
    return jsonify({'success': True, 'shipment': _map_shipment(created[0] if created else None),
                    'cost_breakdown': cotizacion,
                    'message': 'Envío creado'})


@mobile_bp.route('/api/shipments/<int:shipment_id>', methods=['DELETE'])
@requiere_rol('cliente', 'admin', 'operacion', 'superadmin')
def mobile_shipment_delete(shipment_id):
    emp_id = _emp_id()
    row, err = _cargar_pedido_visible(shipment_id)
    if err:
        return err
    estado = (row.get('PED_ESTADO') or 'PENDIENTE').upper()
    if getattr(g, 'rol', None) == 'cliente':
        if estado not in ('PENDIENTE', 'ASIGNADO'):
            return jsonify({'success': False,
                            'error': 'El envío ya está en ruta o terminado; contacta a la empresa para cancelarlo.'}), 409
    elif estado in eventos.ESTADOS_FINALES:
        return jsonify({'success': False, 'error': f'El envío ya está {estado}'}), 409
    execute("UPDATE PEDIDOS SET PED_ESTADO = 'CANCELADO' WHERE PED_ID = ? AND EMP_ID = ?",
            [shipment_id, emp_id])
    _historial(shipment_id, 'CANCELADO', 'Cancelado desde la app')
    eventos.sincronizar_entrega(emp_id, shipment_id, 'CANCELADO')
    eventos.notificar_cambio_estado(emp_id, shipment_id, 'CANCELADO', razon='Cancelado por el cliente'
                                    if getattr(g, 'rol', None) == 'cliente' else 'Cancelado por la empresa')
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
    country, methods = _metodos_pago_tenant(_emp_id())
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


# ========================================
# BAJA DE CUENTA (obligatorio en Google Play)
# ========================================

def _auditar(accion, detalle, tabla='USUARIOS', registro_id=None):
    try:
        from server import log_audit
        log_audit(accion, detalle, tabla=tabla, registro_id=registro_id)
    except Exception:
        pass


@mobile_bp.route('/api/mobile/account', methods=['DELETE', 'POST'])
@requiere_rol('cliente', 'chofer')
def mobile_account_delete():
    """Elimina la cuenta del usuario autenticado (app cliente o chofer, y la
    pagina publica /eliminar-cuenta.html). Exige la contrasena actual.

    Cliente: se anonimiza el usuario (nombre, email, telefono, contrasena) y se
    desliga de sus envios; los envios PENDIENTES se cancelan. Se CONSERVAN las
    facturas CFDI y los importes de los envios porque la ley fiscal obliga a
    guardarlos (CFF art. 30: 5 anos); solo pierden el vinculo con la persona.
    Si tiene envios asignados o en ruta se pide esperar a que terminen.

    Chofer: su cuenta de acceso se desactiva y anonimiza y se desliga de su
    perfil; el perfil CHOFERES (historial laboral/operativo de la empresa) se
    conserva y se avisa a admin/operacion.

    Siempre: se borran sus tokens push y suscripciones web, se invalida la
    sesion y queda registro en AUDIT_LOG (sin datos personales)."""
    from security import verify_password
    from auth import current_token, blacklist_token
    emp_id = _emp_id()
    usu_id = getattr(g, 'usu_id', None)
    rol = getattr(g, 'rol', None)
    data = request.get_json(silent=True) or {}
    password = data.get('password') or ''
    if request.method == 'POST' and not data.get('confirm'):
        return jsonify({'success': False, 'error': 'Confirma la eliminacion (confirm: true)'}), 400

    rows = query("SELECT USU_ID, USU_PASS, USU_EMAIL, USU_NOMBRE FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?",
                 [usu_id, emp_id])
    if not rows:
        return jsonify({'success': False, 'error': 'Cuenta no encontrada'}), 404
    user = rows[0]
    if not password or not verify_password(password, user.get('USU_PASS') or ''):
        # code: las apps lo traducen a los 12 idiomas (el texto viene en espanol).
        return jsonify({'success': False, 'error': 'Contrasena incorrecta', 'code': 'CONTRASENA_INCORRECTA'}), 403

    email = (user.get('USU_EMAIL') or '').strip().lower()
    nombre = user.get('USU_NOMBRE') or ''
    anon_email = f'eliminado+{usu_id}@baja.invalid'
    detalle = {'rol': rol}

    if rol == 'cliente' and email:
        activos = query(
            "SELECT COUNT(*) AS N FROM PEDIDOS WHERE EMP_ID=? AND LOWER(COALESCE(PED_CLIENTE_EMAIL,''))=? "
            "AND PED_ESTADO IN ('ASIGNADO','RECOLECTADO','EN_RUTA')", [emp_id, email])
        n_activos = int((activos[0].get('N') if activos else 0) or 0)
        if n_activos:
            return jsonify({'success': False, 'code': 'ENVIOS_EN_CURSO',
                            'error': f'Tienes {n_activos} envio(s) en camino. Podras eliminar tu cuenta cuando se entreguen.'}), 409
        pendientes = query(
            "SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND LOWER(COALESCE(PED_CLIENTE_EMAIL,''))=? "
            "AND PED_ESTADO='PENDIENTE'", [emp_id, email])
        for pr in pendientes:
            execute("UPDATE PEDIDOS SET PED_ESTADO='CANCELADO' WHERE PED_ID=? AND EMP_ID=?", [pr['PED_ID'], emp_id])
            _historial(pr['PED_ID'], 'CANCELADO', 'Cancelado por baja de cuenta del cliente')
            eventos.sincronizar_entrega(emp_id, pr['PED_ID'], 'CANCELADO')
        # Desligar a la persona de sus envios; el importe y el destino (datos de la
        # operacion de la empresa) se conservan.
        n = execute(
            "UPDATE PEDIDOS SET PED_CLIENTE_EMAIL=? WHERE EMP_ID=? AND LOWER(COALESCE(PED_CLIENTE_EMAIL,''))=?",
            [anon_email, emp_id, email])
        if nombre:
            execute("UPDATE PEDIDOS SET PED_CLIENTE_NOMBRE='Cliente eliminado' WHERE EMP_ID=? "
                    "AND PED_CLIENTE_EMAIL=? AND PED_CLIENTE_NOMBRE=?", [emp_id, anon_email, nombre])
        detalle.update({'envios_desligados': n, 'envios_cancelados': len(pendientes)})
    elif rol == 'chofer':
        cho = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=? AND EMP_ID=?", [usu_id, emp_id])
        execute("UPDATE CHOFERES SET CHO_USU_ID=NULL WHERE CHO_USU_ID=? AND EMP_ID=?", [usu_id, emp_id])
        detalle['perfil_chofer'] = cho[0]['CHO_ID'] if cho else None
        try:
            from notification_service import send_push_to_admins
            send_push_to_admins(emp_id, 'Baja de cuenta de chofer',
                                'Un chofer elimino su cuenta de acceso; su perfil quedo sin usuario vinculado.',
                                {'tipo': 'baja_chofer', 'cho_id': detalle['perfil_chofer']},
                                clave='baja_chofer')
        except Exception:
            pass

    for sql in ("DELETE FROM MOBILE_PUSH_TOKENS WHERE usu_id=? AND emp_id=?",
                "DELETE FROM PUSH_SUBSCRIPTIONS WHERE user_id=? AND emp_id=?",
                "UPDATE NOTIF_DISPOSITIVOS SET DISP_ACTIVO='N' WHERE USR_ID=? AND EMP_ID=?"):
        try:
            execute(sql, [str(usu_id) if 'PUSH_SUBSCRIPTIONS' in sql else usu_id, emp_id])
        except Exception:
            pass

    import secrets
    execute(
        "UPDATE USUARIOS SET USU_ACTIVO='N', USU_EMAIL=?, USU_USUARIO=?, USU_NOMBRE='Usuario eliminado', "
        "USU_TELEFONO=NULL, USU_PASS=?, USU_FECHA_BAJA=? WHERE USU_ID=? AND USU_EMP_ID=?",
        [anon_email, f'eliminado_{usu_id}', hash_password(secrets.token_urlsafe(32)),
         datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'), usu_id, emp_id])

    tok = current_token()
    if tok:
        blacklist_token(tok)
    if data.get('refresh_token'):
        blacklist_token(data.get('refresh_token'))
    _auditar('cuenta_eliminada', detalle, registro_id=usu_id)
    return jsonify({'success': True,
                    'message': 'Tu cuenta fue eliminada. Conservamos solo lo que la ley fiscal obliga a guardar.'})
