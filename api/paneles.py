"""
LAST MILE DELIVERY - Datos reales para los paneles web.

Helpers y endpoints que alimentan panel-admin, panel-operacion, panel-chofer,
panel-cliente y tracking-cliente con datos del tenant (antes varios KPIs y
graficas eran numeros fijos o datos de demostracion). Todo el SQL es portable
SQLite/Postgres: las fechas se filtran con parametros 'YYYY-MM-DD HH:MM:SS' y
los calculos de tiempo/agrupacion se hacen en Python.
"""
import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape as _xml_escape

from flask import Blueprint, jsonify, request, g

from db import query, execute, USE_POSTGRES

paneles_bp = Blueprint('paneles', __name__)

try:
    from zoneinfo import ZoneInfo
    _TZ_MX = ZoneInfo('America/Mexico_City')
except Exception:  # pragma: no cover - imagen sin tzdata
    _TZ_MX = timezone(timedelta(hours=-6))

DB_FMT = '%Y-%m-%d %H:%M:%S'


# ========================================
# FECHAS
# ========================================
def utc_now_str():
    """Hora actual UTC en el formato TEXT que usan las columnas de fecha."""
    return datetime.now(timezone.utc).strftime(DB_FMT)


def to_dt(value):
    """Convierte lo que devuelva la BD (datetime en Postgres, texto en SQLite)
    a datetime naive en UTC. None si no se puede."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    s = str(value).strip().replace('T', ' ')
    s = re.sub(r'(\.\d+)?(Z|[+-]\d{2}(:?\d{2})?)?$', '', s)
    for fmt in (DB_FMT, '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _tz_empresa(emp_id=None):
    """Zona horaria de la empresa (su "hoy" de negocio). Sin empresa, o una
    empresa de Mexico sin zona elegida: la del negocio (centro de Mexico)."""
    if emp_id:
        try:
            from fechas import zona
            from zoneinfo import ZoneInfo as _ZI
            return _ZI(zona(emp_id))
        except Exception:
            pass
    return _TZ_MX


def _local_midnight_utc(days_ago=0, emp_id=None):
    """Medianoche local de la empresa (CDMX por defecto) de hace N dias, en UTC naive."""
    now_local = datetime.now(_tz_empresa(emp_id))
    midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return midnight.astimezone(timezone.utc).replace(tzinfo=None)


def periodo_rango(periodo, emp_id=None):
    """(inicio, fin, inicio_anterior) en UTC naive para hoy|semana|mes, con los
    dias de la zona horaria de la empresa."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if periodo == 'semana':
        inicio = _local_midnight_utc(6, emp_id)
        dur = timedelta(days=7)
    elif periodo == 'mes':
        inicio = _local_midnight_utc(29, emp_id)
        dur = timedelta(days=30)
    else:
        inicio = _local_midnight_utc(0, emp_id)
        dur = timedelta(days=1)
    return inicio, now, inicio - dur


def _in(dt, a, b):
    return dt is not None and a <= dt < b


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


# ========================================
# DASHBOARD
# ========================================
ESTADOS_FALLIDOS = ('FALLIDO', 'NO_ENTREGADO', 'DEVUELTO')


def _fecha_entrega(p):
    return to_dt(p.get('PED_FECHA_ENTREGA_REAL'))


def dashboard_periodo(emp_id, periodo='hoy'):
    """Metricas reales del periodo (y del periodo anterior, para comparar)."""
    periodo = periodo if periodo in ('hoy', 'semana', 'mes') else 'hoy'
    inicio, fin, inicio_ant = periodo_rango(periodo, emp_id)
    desde = inicio_ant.strftime(DB_FMT)
    try:
        pedidos = query(
            "SELECT PED_ID, PED_ESTADO, PED_COSTO_TOTAL, PED_FECHA_PEDIDO, PED_FECHA_RECOLECTA, "
            "PED_FECHA_ENTREGA_REAL FROM PEDIDOS WHERE EMP_ID = ? AND "
            "(PED_FECHA_PEDIDO >= ? OR PED_FECHA_ENTREGA_REAL >= ?)",
            [emp_id, desde, desde])
    except Exception:
        pedidos = []
    try:
        entregas = query(
            "SELECT ENT_ESTADO, ENT_FECHA_LLEGADA, PED_ID FROM ENTREGAS WHERE EMP_ID = ? "
            "AND ENT_FECHA_LLEGADA >= ?", [emp_id, desde])
    except Exception:
        entregas = []

    def calc(a, b):
        creados = [p for p in pedidos if _in(to_dt(p.get('PED_FECHA_PEDIDO')), a, b)]
        entregados = [p for p in pedidos if p.get('PED_ESTADO') == 'ENTREGADO' and _in(_fecha_entrega(p), a, b)]
        # Pedidos entregados por flujos que aun no registraban fecha de entrega
        # real: se toma la ENTREGAS.ENT_FECHA_LLEGADA.
        ids = {p.get('PED_ID') for p in entregados}
        for e in entregas:
            if e.get('ENT_ESTADO') == 'ENTREGADO' and _in(to_dt(e.get('ENT_FECHA_LLEGADA')), a, b) \
                    and e.get('PED_ID') not in ids:
                ids.add(e.get('PED_ID'))
        fallidos = sum(1 for e in entregas if e.get('ENT_ESTADO') == 'NO_ENTREGADO'
                       and _in(to_dt(e.get('ENT_FECHA_LLEGADA')), a, b))
        fallidos += sum(1 for p in creados if p.get('PED_ESTADO') in ESTADOS_FALLIDOS)
        ingresos = sum(_num(p.get('PED_COSTO_TOTAL')) for p in entregados)
        tiempos = []
        for p in entregados:
            fin_p = _fecha_entrega(p)
            ini_p = to_dt(p.get('PED_FECHA_RECOLECTA')) or to_dt(p.get('PED_FECHA_PEDIDO'))
            if fin_p and ini_p and fin_p >= ini_p:
                tiempos.append((fin_p - ini_p).total_seconds() / 60.0)
        return {
            'pedidos': len(creados),
            'entregas': len(ids),
            'fallidos': fallidos,
            'ingresos': round(ingresos, 2),
            'tiempo': round(sum(tiempos) / len(tiempos)) if tiempos else None,
        }

    act = calc(inicio, fin)
    ant = calc(inicio_ant, inicio)
    total_intentos = act['entregas'] + act['fallidos']
    out = {
        'PERIODO': periodo,
        'PEDIDOS_PERIODO': act['pedidos'],
        'PEDIDOS_PERIODO_ANTERIOR': ant['pedidos'],
        'ENTREGAS_PERIODO': act['entregas'],
        'ENTREGAS_PERIODO_ANTERIOR': ant['entregas'],
        'FALLIDOS_PERIODO': act['fallidos'],
        'INGRESOS_PERIODO': act['ingresos'],
        'INGRESOS_PERIODO_ANTERIOR': ant['ingresos'],
        'TIEMPO_PROMEDIO_MIN': act['tiempo'],
        'TIEMPO_PROMEDIO_MIN_ANTERIOR': ant['tiempo'],
        'TASA_EXITO_PERIODO': round(act['entregas'] * 100.0 / total_intentos, 1) if total_intentos else None,
    }
    if periodo == 'hoy':
        out.update({
            'PEDIDOS_HOY': act['pedidos'], 'ENTREGAS_HOY': act['entregas'],
            'FALLIDOS_HOY': act['fallidos'], 'INGRESOS_HOY': act['ingresos'],
            'TIEMPO_PROMEDIO_MIN_HOY': act['tiempo'],
        })
    try:
        tot = query("SELECT COUNT(*) as TOTAL FROM CHOFERES WHERE EMP_ID = ? AND "
                    "COALESCE(CHO_ESTATUS,'ACTIVO') <> 'ELIMINADO'", [emp_id])
        out['CHOFERES_TOTAL'] = int((tot[0].get('TOTAL') if tot else 0) or 0)
    except Exception:
        out['CHOFERES_TOTAL'] = 0
    return out


def dashboard_charts(emp_id):
    """Series reales de los ultimos 7 dias (dias locales de la empresa; CDMX
    por defecto), cancelaciones por mes (ultimos 7 meses) y actividad reciente."""
    inicio = _local_midnight_utc(6, emp_id)
    tz = _tz_empresa(emp_id)
    dias = [inicio + timedelta(days=i) for i in range(7)]
    labels_dias = [(d.replace(tzinfo=timezone.utc).astimezone(tz)).strftime('%Y-%m-%d') for d in dias]
    pedidos_cnt = [0] * 7
    ingresos = [0.0] * 7
    try:
        rows = query("SELECT PED_ESTADO, PED_COSTO_TOTAL, PED_FECHA_PEDIDO, PED_FECHA_ENTREGA_REAL "
                     "FROM PEDIDOS WHERE EMP_ID = ? AND (PED_FECHA_PEDIDO >= ? OR PED_FECHA_ENTREGA_REAL >= ?)",
                     [emp_id, inicio.strftime(DB_FMT), inicio.strftime(DB_FMT)])
    except Exception:
        rows = []
    for r in rows:
        fp = to_dt(r.get('PED_FECHA_PEDIDO'))
        if fp and fp >= inicio:
            idx = int((fp - inicio).total_seconds() // 86400)
            if 0 <= idx < 7:
                pedidos_cnt[idx] += 1
        if r.get('PED_ESTADO') == 'ENTREGADO':
            fe = to_dt(r.get('PED_FECHA_ENTREGA_REAL')) or fp
            if fe and fe >= inicio:
                idx = int((fe - inicio).total_seconds() // 86400)
                if 0 <= idx < 7:
                    ingresos[idx] += _num(r.get('PED_COSTO_TOTAL'))

    # Cancelaciones por mes (ultimos 7 meses, incluido el actual)
    hoy_local = datetime.now(tz)
    meses = []
    y, m = hoy_local.year, hoy_local.month
    for _ in range(7):
        meses.insert(0, (y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    desde_mes = datetime(meses[0][0], meses[0][1], 1).strftime(DB_FMT)
    cancel = {k: 0 for k in meses}
    try:
        crow = query("SELECT h.HIS_FECHA FROM PEDIDO_HISTORIAL h JOIN PEDIDOS p ON p.PED_ID = h.PED_ID "
                     "WHERE p.EMP_ID = ? AND h.HIS_ESTADO = 'CANCELADO' AND h.HIS_FECHA >= ?",
                     [emp_id, desde_mes])
    except Exception:
        crow = []
    for r in crow:
        d = to_dt(r.get('HIS_FECHA'))
        if d and (d.year, d.month) in cancel:
            cancel[(d.year, d.month)] += 1

    # Resumen del mes actual con la politica de cancelacion del tenant.
    pol = politica_cancelacion(emp_id)
    ini_mes = datetime(hoy_local.year, hoy_local.month, 1).strftime(DB_FMT)
    resumen = {'mes': 0, 'penalizaciones': 0.0, 'ventana_horas': pol['ventana_horas'],
               'penalizacion_pct': pol['penalizacion_pct']}
    try:
        for r in query("SELECT h.HIS_FECHA, p.PED_FECHA_PEDIDO, p.PED_COSTO_TOTAL FROM PEDIDO_HISTORIAL h "
                       "JOIN PEDIDOS p ON p.PED_ID = h.PED_ID WHERE p.EMP_ID = ? AND h.HIS_ESTADO = 'CANCELADO' "
                       "AND h.HIS_FECHA >= ?", [emp_id, ini_mes]):
            resumen['mes'] += 1
            resumen['penalizaciones'] += penalizacion(pol, r.get('PED_FECHA_PEDIDO'), r.get('PED_COSTO_TOTAL'),
                                                      to_dt(r.get('HIS_FECHA')))
    except Exception:
        pass
    resumen['penalizaciones'] = round(resumen['penalizaciones'], 2)

    try:
        act = query("SELECT h.HIS_ESTADO, h.HIS_FECHA, h.HIS_USUARIO, p.PED_NUMERO, p.PED_ID, p.CHOFER_ASIGNADO "
                    "FROM PEDIDO_HISTORIAL h JOIN PEDIDOS p ON p.PED_ID = h.PED_ID "
                    "WHERE p.EMP_ID = ? ORDER BY h.HIS_FECHA DESC LIMIT 10", [emp_id])
    except Exception:
        act = []
    actividad = [{
        'estado': r.get('HIS_ESTADO') or '',
        'fecha': str(r.get('HIS_FECHA') or ''),
        'usuario': r.get('HIS_USUARIO') or '',
        'pedido': r.get('PED_NUMERO') or (f"#{r.get('PED_ID')}" if r.get('PED_ID') else ''),
        'chofer': r.get('CHOFER_ASIGNADO') or '',
    } for r in act]

    return {
        'labels': labels_dias,
        'pedidos': pedidos_cnt,
        'revenue': [round(v, 2) for v in ingresos],
        'pedidos_semana': [{'dia': labels_dias[i], 'total': pedidos_cnt[i]} for i in range(7)],
        'ingresos_semana': [{'dia': labels_dias[i], 'total': round(ingresos[i], 2)} for i in range(7)],
        'cancelaciones_mes': [{'mes': f'{yy:04d}-{mm:02d}', 'total': cancel[(yy, mm)]} for yy, mm in meses],
        'cancelaciones_resumen': resumen,
        'actividad': actividad,
    }


DEFAULT_MOTIVOS = ['Cliente no disponible', 'Direccion incorrecta', 'Chofer en ruta', 'Solicitud del cliente',
                   'Clima adverso', 'Direccion no encontrada', 'Otro']


def politica_cancelacion(emp_id):
    """Politica de cancelacion del tenant (Config > Politica de cancelacion)."""
    pol = tenant_settings(emp_id).get('cancel_policy') or {}
    try:
        ventana = max(0.0, float(pol.get('ventana_horas', 2)))
    except (TypeError, ValueError):
        ventana = 2.0
    try:
        pct = min(100.0, max(0.0, float(pol.get('penalizacion_pct', 15))))
    except (TypeError, ValueError):
        pct = 15.0
    motivos = [str(m).strip()[:120] for m in (pol.get('motivos') or DEFAULT_MOTIVOS) if str(m).strip()]
    return {'ventana_horas': ventana, 'penalizacion_pct': pct, 'motivos': motivos or DEFAULT_MOTIVOS}


def penalizacion(pol, fecha_pedido, costo, cuando=None):
    """Penalizacion si se cancela dentro de la ventana (horas desde que se
    creo el pedido), tal como lo describe la pantalla de la politica."""
    fp = to_dt(fecha_pedido)
    cuando = cuando or datetime.now(timezone.utc).replace(tzinfo=None)
    if not fp or pol['penalizacion_pct'] <= 0:
        return 0.0
    if (cuando - fp).total_seconds() <= pol['ventana_horas'] * 3600:
        return round(_num(costo) * pol['penalizacion_pct'] / 100.0, 2)
    return 0.0


# ========================================
# PEDIDOS: fechas del timeline
# ========================================
def enrich_fechas(rows):
    """Agrega PED_FECHA_ASIGNACION / PED_FECHA_SALIDA / PED_FECHA_ENTREGA a
    cada pedido, tomadas del historial real (y de las columnas de fecha)."""
    if not rows:
        return rows
    ids = [r.get('PED_ID') for r in rows if r.get('PED_ID') is not None]
    hist = {}
    if ids:
        marks = ','.join('?' for _ in ids)
        try:
            for h in query(f"SELECT PED_ID, HIS_ESTADO, HIS_FECHA FROM PEDIDO_HISTORIAL WHERE PED_ID IN ({marks}) "
                           "ORDER BY HIS_FECHA ASC", ids):
                hist.setdefault(h.get('PED_ID'), {}).setdefault(h.get('HIS_ESTADO'), h.get('HIS_FECHA'))
        except Exception:
            pass
    for r in rows:
        h = hist.get(r.get('PED_ID'), {})
        r['PED_FECHA_ASIGNACION'] = _s(h.get('ASIGNADO'))
        r['PED_FECHA_SALIDA'] = _s(r.get('PED_FECHA_RECOLECTA') or h.get('EN_RUTA') or h.get('RECOGIDO'))
        r['PED_FECHA_ENTREGA'] = _s(r.get('PED_FECHA_ENTREGA_REAL') or h.get('ENTREGADO'))
    return rows


def _s(v):
    return str(v) if v not in (None, '') else None


ESTADO_RE = re.compile(r'^[A-Z][A-Z_]{1,29}$')


def estado_valido(estado):
    """Estados de pedido: solo MAYUSCULAS_Y_GUION_BAJO (evita guardar HTML
    que luego se pinta en los paneles)."""
    return bool(estado) and bool(ESTADO_RE.match(str(estado)))


def marcar_fechas_estado(ped_id, emp_id, estado):
    """Registra la fecha real de salida/entrega del pedido."""
    ahora = utc_now_str()
    try:
        if estado in ('EN_RUTA', 'RECOGIDO'):
            execute("UPDATE PEDIDOS SET PED_FECHA_RECOLECTA = ? WHERE PED_ID = ? AND EMP_ID = ? "
                    "AND (PED_FECHA_RECOLECTA IS NULL OR PED_FECHA_RECOLECTA = '')", [ahora, ped_id, emp_id])
        elif estado == 'ENTREGADO':
            execute("UPDATE PEDIDOS SET PED_FECHA_ENTREGA_REAL = ? WHERE PED_ID = ? AND EMP_ID = ?",
                    [ahora, ped_id, emp_id])
    except Exception:
        pass


# ========================================
# EVIDENCIA (foto / firma)
# ========================================
MAX_EVIDENCIA_B64 = 1_500_000  # ~1.1 MB de imagen ya comprimida


def guardar_imagen_evidencia(b64, tipo, emp_id, ent_id, tipo_archivo='foto'):
    """Sube la imagen a Storage; si Storage no esta configurado o falla, la
    guarda como data URL para no perder la evidencia. None si no hay imagen
    o es invalida."""
    if not b64 or not isinstance(b64, str):
        return None
    if b64.startswith('data:'):
        m = re.match(r'^data:(image/(?:jpeg|png|webp));base64,(.*)$', b64, re.S)
        if not m:
            return None
        tipo, b64 = m.group(1), m.group(2)
    tipo = tipo if tipo in ('image/jpeg', 'image/png', 'image/webp') else 'image/jpeg'
    if len(b64) > MAX_EVIDENCIA_B64 or not re.match(r'^[A-Za-z0-9+/=\s]+$', b64):
        return None
    try:
        from storage_service import upload_evidencia
        url = upload_evidencia(b64, tipo, emp_id, ent_id, tipo=tipo_archivo)
        if url:
            return url
    except Exception:
        pass
    return f'data:{tipo};base64,{b64.strip()}'


# ========================================
# EXPORT XLSX (sin dependencias)
# ========================================
def _col_letter(i):
    s = ''
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def to_xlsx(rows, columns, sheet='Datos'):
    """Genera un .xlsx valido (SpreadsheetML) con encabezados + filas.
    columns: dict {clave: titulo}."""
    keys = list(columns.keys())

    def cell(ref, v):
        if isinstance(v, bool) or v is None or v == '':
            v = '' if v is None else str(v)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return f'<c r="{ref}"><v>{v}</v></c>'
        txt = _xml_escape(str(v))
        return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{txt}</t></is></c>'

    lines = []
    lines.append('<row r="1">' + ''.join(cell(f'{_col_letter(i)}1', columns[k]) for i, k in enumerate(keys)) + '</row>')
    for n, row in enumerate(rows or [], start=2):
        vals = []
        for i, k in enumerate(keys):
            v = row.get(k)
            if hasattr(v, 'isoformat'):
                v = str(v)
            elif v is not None and not isinstance(v, (int, float, str)):
                v = str(v)
            vals.append(cell(f'{_col_letter(i)}{n}', v))
        lines.append(f'<row r="{n}">' + ''.join(vals) + '</row>')
    sheet_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 '<sheetData>' + ''.join(lines) + '</sheetData></worksheet>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                   '</Types>')
        z.writestr('_rels/.rels',
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" '
                   'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                   'Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml',
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   f'<sheets><sheet name="{_xml_escape(sheet[:31])}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" '
                   'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                   'Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml', sheet_xml)
    return buf.getvalue()


# ========================================
# MARCA DEL TENANT (whitelabel)
# ========================================
HEX_RE = re.compile(r'^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?([0-9a-fA-F]{2})?$')
DOMINIO_RE = re.compile(r'^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


def color_seguro(v, default):
    v = str(v or '').strip()
    return v if HEX_RE.match(v) else default


def logo_seguro(v):
    v = str(v or '').strip()
    if not v:
        return ''
    if re.match(r'^https://[^\s"\'<>()]+$', v):
        return v[:500]
    if re.match(r'^data:image/(png|jpeg|webp|svg\+xml);base64,[A-Za-z0-9+/=]+$', v) and len(v) <= 300_000:
        return v
    return ''


def dominio_seguro(v):
    v = str(v or '').strip().lower()
    v = re.sub(r'^https?://', '', v).split('/')[0].split(':')[0]
    return v if DOMINIO_RE.match(v) else ''


def branding_for(emp_id=None, host=None):
    """Marca publica del tenant (solo lo visual: nombre, logo, colores, pie).
    Nunca devuelve CSS/JS personalizado ni datos fiscales."""
    rows = []
    try:
        if emp_id is not None:
            rows = query("SELECT T.*, E.EMP_NOMBRE FROM TENANT_CONFIG T JOIN EMPRESAS E ON E.EMP_ID = T.EMP_ID "
                         "WHERE T.EMP_ID = ?", [emp_id])
        elif host:
            h = dominio_seguro(host)
            if h:
                rows = query("SELECT T.*, E.EMP_NOMBRE FROM TENANT_CONFIG T JOIN EMPRESAS E ON E.EMP_ID = T.EMP_ID "
                             "WHERE LOWER(T.TC_DOMINIO) = ?", [h])
    except Exception:
        rows = []
    if not rows:
        return None
    r = rows[0]
    return {
        'emp_id': r.get('EMP_ID'),
        'nombre': r.get('TC_NOMBRE') or r.get('EMP_NOMBRE') or '',
        'logo_url': logo_seguro(r.get('TC_LOGO_URL')),
        'color_primary': color_seguro(r.get('TC_COLOR_PRIMARY'), '#4F46E5'),
        'color_secondary': color_seguro(r.get('TC_COLOR_SECONDARY'), '#7C3AED'),
        'color_bg': color_seguro(r.get('TC_COLOR_BG'), '#F9FAFB'),
        'footer_text': str(r.get('TC_FOOTER_TEXT') or '')[:500],
        'dominio': r.get('TC_DOMINIO') or '',
    }


@paneles_bp.route('/api/branding', methods=['GET'])
def public_branding():
    """Marca por dominio propio (index.html la pide antes del login)."""
    host = request.args.get('host') or request.host or ''
    b = branding_for(host=host)
    if not b:
        return jsonify({'success': True, 'data': None})
    b.pop('dominio', None)
    return jsonify({'success': True, 'data': b})


def tenant_settings(emp_id):
    try:
        rows = query("SELECT SETTINGS_JSON FROM TENANT_SETTINGS WHERE EMP_ID = ?", [emp_id])
        return json.loads(rows[0]['SETTINGS_JSON']) if rows and rows[0].get('SETTINGS_JSON') else {}
    except Exception:
        return {}


# ========================================
# FACTURAS DEL CLIENTE (rol cliente)
# ========================================
@paneles_bp.route('/api/cliente/facturas', methods=['GET'])
def cliente_facturas():
    """Facturas del propio cliente: las emitidas a su email, a los RFC de sus
    registros de cliente (CLIENTES_LM con su email) o ligadas a sus pedidos."""
    # El gate de token de before_request ya corrio: g.rol/g.emp_id vienen del JWT.
    rol = getattr(g, 'rol', None)
    emp_id = getattr(g, 'emp_id', None)
    if rol not in ('cliente', 'admin', 'superadmin'):
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    cols = ("FAC_ID, FAC_SERIE, FAC_FOLIO, FAC_UUID, FAC_FECHA_EMISION, FAC_FECHA_TIMBRADO, FAC_SUBTOTAL, FAC_TOTAL_IVA, "
            "FAC_TOTAL, FAC_MONEDA, FAC_ESTATUS, FAC_MODO, FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON, FAC_PED_ID")
    if rol != 'cliente':
        data = query(f"SELECT {cols} FROM CFDI_FACTURAS WHERE EMP_ID = ? ORDER BY FAC_FECHA_EMISION DESC LIMIT 100",
                     [emp_id])
        return jsonify({'success': True, 'data': data})
    u = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID = ? AND USU_EMP_ID = ?",
              [getattr(g, 'usu_id', None), emp_id])
    email = (u[0].get('USU_EMAIL') or '').strip().lower() if u else ''
    if not email:
        return jsonify({'success': True, 'data': []})
    conds = ["LOWER(COALESCE(FAC_RECEPTOR_EMAIL,'')) = ?",
             "FAC_PED_ID IN (SELECT PED_ID FROM PEDIDOS WHERE EMP_ID = ? AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?)"]
    params = [emp_id, email, emp_id, email]
    try:
        rfcs = [str(r.get('CLI_RFC')).strip().upper() for r in
                query("SELECT CLI_RFC FROM CLIENTES_LM WHERE EMP_ID = ? AND LOWER(COALESCE(CLI_EMAIL,'')) = ?",
                      [emp_id, email]) if r.get('CLI_RFC')]
    except Exception:
        rfcs = []
    rfcs = [r for r in rfcs if r and r not in ('XAXX010101000', 'XEXX010101000')]
    if rfcs:
        conds.append('UPPER(COALESCE(FAC_RECEPTOR_RFC,\'\')) IN (' + ','.join('?' for _ in rfcs) + ')')
        params.extend(rfcs)
    # Una factura PENDIENTE (sin timbrar) no es un comprobante: el cliente no la ve (igual que /api/cfdi/facturas).
    sql = (f"SELECT {cols} FROM CFDI_FACTURAS WHERE EMP_ID = ? AND (" + ' OR '.join(conds) + ") "
           "AND COALESCE(FAC_ESTATUS, 'PENDIENTE') <> 'PENDIENTE' ORDER BY FAC_FECHA_EMISION DESC LIMIT 100")
    try:
        data = query(sql, params)
    except Exception:
        data = []
    for r in data:
        r['PRUEBA'] = r.get('FAC_MODO') in ('PRUEBA', 'SANDBOX')
    return jsonify({'success': True, 'data': data})


def ensure_panel_columns():
    """Migraciones idempotentes de los paneles (arranque)."""
    stmts_pg = [
        "ALTER TABLE LEGAL_ACCEPTANCE ADD COLUMN IF NOT EXISTS LA_IA TEXT DEFAULT 'N'",
        "ALTER TABLE LEGAL_ACCEPTANCE ADD COLUMN IF NOT EXISTS LA_FECHA_NACIMIENTO TEXT",
        "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_VEH_ID INTEGER",
        # Recargo por prioridad URGENTE de cada tarifa (Zonas y tarifas).
        "ALTER TABLE ZONA_TARIFAS ADD COLUMN IF NOT EXISTS ZTA_RECARGO_URGENTE REAL DEFAULT 50",
        # Cargo de la persona (Mi cuenta > Mi perfil).
        "ALTER TABLE USUARIOS ADD COLUMN IF NOT EXISTS USU_CARGO TEXT",
    ]
    try:
        from datos_muestra import ensure_columnas as _muestra
        _muestra()
    except Exception:
        pass
    try:
        from api_keys import ensure_tabla as _api_keys
        _api_keys()
    except Exception:
        pass
    try:
        from referidos import ensure_tabla as _referidos
        _referidos()
    except Exception:
        pass
    try:
        from sucursales import ensure_esquema as _sucursales
        _sucursales()
    except Exception:
        pass
    try:
        from mantenimiento import ensure_esquema as _mantto
        _mantto()
    except Exception:
        pass
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(stmts_pg)
        return
    try:
        execute('''CREATE TABLE IF NOT EXISTS LEGAL_ACCEPTANCE (
            ID INTEGER PRIMARY KEY AUTOINCREMENT, EMP_ID INTEGER NOT NULL, USR_ID INTEGER,
            LA_IP TEXT, LA_USER_AGENT TEXT, LA_TERMINOS TEXT DEFAULT 'N', LA_PRIVACIDAD TEXT DEFAULT 'N',
            LA_PAGOS TEXT DEFAULT 'N', LA_DESLINDE TEXT DEFAULT 'N', LA_SLA TEXT DEFAULT 'N',
            LA_COOKIES TEXT DEFAULT 'N', LA_MAYOR_EDAD TEXT DEFAULT 'N',
            LA_FECHA TEXT DEFAULT (datetime('now')), LA_ACCEPTED_ALL TEXT DEFAULT 'N')''')
    except Exception:
        pass
    for tabla, col in (('LEGAL_ACCEPTANCE', "LA_IA TEXT DEFAULT 'N'"),
                       ('LEGAL_ACCEPTANCE', 'LA_FECHA_NACIMIENTO TEXT'),
                       ('CHOFERES', 'CHO_VEH_ID INTEGER'),
                       ('ZONA_TARIFAS', 'ZTA_RECARGO_URGENTE REAL DEFAULT 50'),
                       ('USUARIOS', 'USU_CARGO TEXT')):
        try:
            execute(f'ALTER TABLE {tabla} ADD COLUMN {col}')
        except Exception:
            pass


# ========================================
# REGISTRO DE TENANT (onboarding.html / register.html)
# ========================================
USUARIO_RE = re.compile(r'^[A-Za-z0-9._@+-]{3,80}$')


def _edad(fecha):
    nac = datetime.strptime(fecha, '%Y-%m-%d').date()
    hoy = datetime.now(_TZ_MX).date()
    return hoy.year - nac.year - ((hoy.month, hoy.day) < (nac.month, nac.day))


def datos_registro(emp, usr, pais='MX'):
    """Normaliza/valida lo que mandan los formularios de alta. Devuelve
    (datos, error). Fuera de Mexico no aplican el CP de 5 digitos ni el regimen
    del SAT (el alta ya valido el CP con el formato del pais) y el telefono se
    guarda en E.164 con la lada del pais."""
    mx = (pais or 'MX').upper() == 'MX'
    email = str(usr.get('email') or '').strip()
    usuario = str(usr.get('usuario') or '').strip() or email
    if not USUARIO_RE.match(usuario):
        return None, 'Usuario invalido: 3 a 80 caracteres (letras, numeros, . _ - @ +)'
    try:
        if query("SELECT USU_ID FROM USUARIOS WHERE UPPER(USU_USUARIO) = UPPER(?)", [usuario]):
            return None, 'Ese nombre de usuario ya esta en uso; elige otro o usa tu email'
    except Exception:
        pass
    fnac = str(usr.get('fecha_nacimiento') or '').strip()
    if fnac:
        try:
            if _edad(fnac) < 18:
                return None, 'Debes ser mayor de 18 anos'
        except ValueError:
            return None, 'Fecha de nacimiento invalida (AAAA-MM-DD)'
    rfc = str(emp.get('rfc') or '').strip().upper()
    cp = str(emp.get('codigo_postal') or emp.get('cp') or '').strip()
    if mx and cp and not re.match(r'^\d{5}$', cp):
        return None, 'Codigo postal invalido (5 digitos)'
    regimen = str(emp.get('regimen_fiscal') or emp.get('regimen') or '').strip() if mx else ''
    if regimen and not re.match(r'^\d{3}$', regimen):
        return None, 'Regimen fiscal invalido (clave SAT de 3 digitos)'
    telefono = str(emp.get('telefono') or usr.get('telefono') or '').strip()[:30]
    if not mx and telefono:
        from paises import telefono_e164
        telefono = telefono_e164(telefono, pais) or telefono
    return {
        'usuario': usuario,
        'email': email,
        'rfc': rfc,
        'razon_social': str(emp.get('razon_social') or '').strip()[:250] or str(emp.get('nombre') or '').strip(),
        'regimen': regimen,
        'cp': cp,
        'ciudad': str(emp.get('ciudad') or '').strip()[:120],
        'telefono': telefono,
        'contacto': str(usr.get('nombre') or '').strip()[:200],
        'fecha_nacimiento': fnac or None,
        'tipo_persona': ('F' if len(rfc) == 13 else 'M') if mx else None,
    }, None


def guardar_datos_registro(emp_id, usr_id, reg, legal):
    """Guarda en EMPRESAS / CFDI_EMPRESA_FISCAL / LEGAL_ACCEPTANCE lo que el
    alta capturo. Best-effort por bloque: un fallo no tumba el registro."""
    try:
        execute("UPDATE EMPRESAS SET EMP_TELEFONO = ?, EMP_CONTACTO = ?, EMP_DIRECCION = COALESCE(?, EMP_DIRECCION) "
                "WHERE EMP_ID = ?", [reg['telefono'], reg['contacto'], reg['ciudad'] or None, emp_id])
    except Exception as e:
        print(f'[ONBOARDING] datos empresa: {e}')
    try:
        if not query("SELECT FISC_ID FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID = ?", [emp_id]):
            execute("INSERT INTO CFDI_EMPRESA_FISCAL (EMP_ID, FISC_RFC, FISC_RAZON_SOCIAL, FISC_REGIMEN_FISCAL, "
                    "FISC_CODIGO_POSTAL, FISC_MUNICIPIO, FISC_TELEFONO, FISC_EMAIL, FISC_TIPO_PERSONA) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [emp_id, reg['rfc'], reg['razon_social'], reg['regimen'] or None, reg['cp'] or None,
                     reg['ciudad'] or None, reg['telefono'] or None, reg['email'], reg['tipo_persona']])
    except Exception as e:
        print(f'[ONBOARDING] datos fiscales: {e}')
    try:
        legal = legal or {}
        execute("UPDATE LEGAL_ACCEPTANCE SET LA_IA = ?, LA_FECHA_NACIMIENTO = ?, "
                "LA_MAYOR_EDAD = CASE WHEN ? = 'S' THEN 'S' ELSE LA_MAYOR_EDAD END "
                "WHERE EMP_ID = ? AND USR_ID = ?",
                ['S' if legal.get('ia') else 'N', reg['fecha_nacimiento'],
                 'S' if (legal.get('mayor_edad') or reg['fecha_nacimiento']) else 'N', emp_id, usr_id])
    except Exception as e:
        print(f'[ONBOARDING] consentimiento IA: {e}')


# ========================================
# PREFERENCIAS DE NOTIFICACION DEL TENANT
# ========================================
EVENTO_DE_PLANTILLA = {
    'pedido_asignado_chofer': 'pedido_asignado',
    'pedido_en_ruta': 'pedido_asignado',
    'pedido_entregado': 'pedido_entregado',
    'pedido_cancelado': 'pedido_cancelado',
}


def canal_activo(emp_id, canal):
    """Config > Notificaciones > Canales (email, sms, push, whatsapp).
    Por defecto activos (mismo comportamiento que antes de la pantalla)."""
    canales = (tenant_settings(emp_id).get('notif_canales') or {}) if emp_id else {}
    if canal in canales:
        return bool(canales[canal])
    return True


def evento_activo(emp_id, plantilla_o_evento):
    """Config > Notificaciones > Eventos. Por defecto activos."""
    if not emp_id:
        return True
    ev = EVENTO_DE_PLANTILLA.get(plantilla_o_evento, plantilla_o_evento)
    eventos = tenant_settings(emp_id).get('notif_eventos') or {}
    if ev in eventos:
        return bool(eventos[ev])
    return True


# ========================================
# RENDIMIENTO DE CHOFERES (operacion / chofer)
# ========================================
def _haversine_km(a, b):
    import math
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(d)))


def enriquecer_rendimiento(rows, emp_id):
    """Agrega a V_RENDIMIENTO_CHOFERES lo que pintan los paneles: entregas de
    hoy, fallidas, tiempo promedio en minutos, km recorridos hoy (GPS real),
    calificacion promedio de clientes y estatus del chofer."""
    if not rows:
        return rows
    ids = [r.get('CHO_ID') for r in rows if r.get('CHO_ID') is not None]
    if not ids:
        return rows
    marks = ','.join('?' for _ in ids)
    hoy = _local_midnight_utc(0, emp_id)
    hoy_s = hoy.strftime(DB_FMT)
    hoy_cnt, fallidas = {}, {}
    try:
        for e in query(f"SELECT CHO_ID, ENT_ESTADO, ENT_FECHA_LLEGADA FROM ENTREGAS WHERE EMP_ID = ? AND CHO_ID IN ({marks})",
                       [emp_id] + ids):
            cid = e.get('CHO_ID')
            if e.get('ENT_ESTADO') == 'NO_ENTREGADO':
                fallidas[cid] = fallidas.get(cid, 0) + 1
            if e.get('ENT_ESTADO') == 'ENTREGADO':
                f = to_dt(e.get('ENT_FECHA_LLEGADA'))
                if f and f >= hoy:
                    hoy_cnt[cid] = hoy_cnt.get(cid, 0) + 1
    except Exception:
        pass
    km = {}
    try:
        pts = query(f"SELECT CHO_ID, TRK_LATITUD, TRK_LONGITUD, TRK_FECHA FROM TRACKING WHERE EMP_ID = ? "
                    f"AND CHO_ID IN ({marks}) AND TRK_FECHA >= ? ORDER BY TRK_FECHA ASC", [emp_id] + ids + [hoy_s])
        last = {}
        for p in pts:
            try:
                cid = int(p.get('CHO_ID'))
                cur = (float(p.get('TRK_LATITUD')), float(p.get('TRK_LONGITUD')))
            except (TypeError, ValueError):
                continue
            if cid in last:
                d = _haversine_km(last[cid], cur)
                if d < 50:  # descarta saltos de GPS imposibles entre dos lecturas
                    km[cid] = km.get(cid, 0.0) + d
            last[cid] = cur
    except Exception:
        pass
    calif = {}
    try:
        for c in query(f"SELECT CHO_ID, AVG(PED_CALIFICACION) as PROM, COUNT(PED_CALIFICACION) as N FROM PEDIDOS "
                       f"WHERE EMP_ID = ? AND CHO_ID IN ({marks}) AND PED_CALIFICACION IS NOT NULL GROUP BY CHO_ID",
                       [emp_id] + ids):
            calif[c.get('CHO_ID')] = (c.get('PROM'), c.get('N'))
    except Exception:
        pass
    est = {}
    try:
        for c in query(f"SELECT CHO_ID, CHO_ESTATUS, CHO_TELEFONO, CHO_LAT_ACTUAL, CHO_LNG_ACTUAL FROM CHOFERES "
                       f"WHERE EMP_ID = ? AND CHO_ID IN ({marks})", [emp_id] + ids):
            est[c.get('CHO_ID')] = c
    except Exception:
        pass
    for r in rows:
        cid = r.get('CHO_ID')
        horas = r.get('PROMEDIO_HORAS')
        r['ENTREGAS_HOY'] = hoy_cnt.get(cid, 0)
        r['ENTREGAS_FALLIDAS'] = fallidas.get(cid, 0)
        r['TIEMPO_PROM_MIN'] = round(float(horas) * 60) if horas not in (None, '') else None
        r['KM_HOY'] = round(km.get(int(cid), 0.0), 1) if cid is not None else 0.0
        prom, n = calif.get(cid, (None, 0))
        r['CALIFICACION_PROMEDIO'] = round(float(prom), 1) if prom is not None else None
        r['CALIFICACIONES'] = int(n or 0)
        c = est.get(cid) or {}
        r['CHO_ESTATUS'] = c.get('CHO_ESTATUS') or 'ACTIVO'
        r['CHO_TELEFONO'] = c.get('CHO_TELEFONO')
        r['CHO_LAT_ACTUAL'] = c.get('CHO_LAT_ACTUAL')
        r['CHO_LNG_ACTUAL'] = c.get('CHO_LNG_ACTUAL')
    return rows
