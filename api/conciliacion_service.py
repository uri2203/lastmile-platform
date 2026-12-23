"""
LAST MILE DELIVERY - Conciliacion bancaria.

El admin sube su estado de cuenta (CSV). Cada abono se compara contra los
PAGOS_TRANSACCIONES del tenant que aun no estan conciliados:
  1) por referencia exacta (TRP_NUM_REFERENCIA == referencia del banco);
  2) si no, por monto exacto y fecha dentro de +-3 dias.
Una coincidencia unica concilia (TRP_CONCILIADO='S' y el movimiento queda
guardado); varias = DUDOSO (se concilia a mano); ninguna = SIN_COINCIDENCIA.
"""
import csv
import io
import json
import hashlib
import re
import uuid
from datetime import datetime, date

from db import query, execute
from finanzas_schema import ensure_finanzas_schema

VENTANA_DIAS = 3
MAX_FILAS = 5000

ALIAS = {
    'fecha': ('fecha', 'fecha operacion', 'fecha de operacion', 'fecha movimiento', 'date', 'dia'),
    'monto': ('monto', 'abono', 'abonos', 'importe', 'deposito', 'depositos', 'cantidad', 'amount', 'credito'),
    'referencia': ('referencia', 'ref', 'referencia numerica', 'clave de rastreo', 'rastreo', 'reference', 'folio'),
    'concepto': ('concepto', 'descripcion', 'detalle', 'description', 'movimiento'),
}
FORMATOS_FECHA = ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%Y/%m/%d', '%d.%m.%Y',
                  '%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%Y-%m-%dT%H:%M:%S')


class ConciliacionError(Exception):
    pass


def _norm(s):
    s = (s or '').strip().lower()
    for a, b in (('\u00e1', 'a'), ('\u00e9', 'e'), ('\u00ed', 'i'), ('\u00f3', 'o'), ('\u00fa', 'u'), ('\ufeff', '')):
        s = s.replace(a, b)
    return re.sub(r'\s+', ' ', s)


def _ref(s):
    return re.sub(r'\s+', '', str(s or '')).upper()


def parse_monto(txt):
    """'$1,234.56' / '1.234,56' / '(500.00)' / '-500' -> float. None si no es numero."""
    if txt is None:
        return None
    s = str(txt).strip()
    if not s:
        return None
    negativo = s.startswith('-') or (s.startswith('(') and s.endswith(')'))
    s = re.sub(r'[^\d.,]', '', s)
    if not s:
        return None
    if ',' in s and '.' in s:
        if s.rfind(',') > s.rfind('.'):
            s = s.replace('.', '').replace(',', '.')
        else:
            s = s.replace(',', '')
    elif ',' in s:
        partes = s.split(',')
        s = s.replace(',', '.') if len(partes) == 2 and len(partes[1]) in (1, 2) else s.replace(',', '')
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if negativo else v


def parse_fecha(txt, formato=None):
    s = str(txt or '').strip()
    if not s:
        return None
    formatos = (formato,) if formato else FORMATOS_FECHA
    for f in formatos:
        try:
            return datetime.strptime(s, f).date()
        except (ValueError, TypeError):
            continue
    return None


def _fecha_trp(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return parse_fecha(str(v or '')[:19]) or parse_fecha(str(v or '')[:10])


def _columna(headers, nombre, configurada):
    """Indice de la columna: la configurada (nombre o numero 1-based) o por alias."""
    normal = [_norm(h) for h in headers]
    if configurada not in (None, ''):
        c = str(configurada).strip()
        if c.isdigit():
            i = int(c) - 1
            if 0 <= i < len(headers):
                return i
            raise ConciliacionError(f'La columna {c} para "{nombre}" no existe en el archivo')
        if _norm(c) in normal:
            return normal.index(_norm(c))
        raise ConciliacionError(f'No encontre la columna "{c}" para "{nombre}" en el archivo')
    for alias in ALIAS[nombre]:
        if alias in normal:
            return normal.index(alias)
    return None


def leer_estado_cuenta(contenido, columnas=None, formato_fecha=None):
    """CSV -> lista de movimientos de abono {fecha, monto, referencia, concepto, fila}."""
    columnas = columnas or {}
    if isinstance(contenido, bytes):
        for enc in ('utf-8-sig', 'latin-1'):
            try:
                contenido = contenido.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    texto = (contenido or '').strip()
    if not texto:
        raise ConciliacionError('El archivo esta vacio')
    try:
        dialect = csv.Sniffer().sniff(texto[:4096], delimiters=',;\t|')
    except csv.Error:
        dialect = csv.excel
    filas = list(csv.reader(io.StringIO(texto), dialect))
    if len(filas) < 2:
        raise ConciliacionError('El archivo no tiene movimientos')
    if len(filas) > MAX_FILAS + 1:
        raise ConciliacionError(f'Maximo {MAX_FILAS} movimientos por archivo')
    headers = filas[0]
    i_fecha = _columna(headers, 'fecha', columnas.get('fecha'))
    i_monto = _columna(headers, 'monto', columnas.get('monto'))
    i_ref = _columna(headers, 'referencia', columnas.get('referencia'))
    i_con = _columna(headers, 'concepto', columnas.get('concepto'))
    if i_fecha is None or i_monto is None:
        raise ConciliacionError('No identifique las columnas de fecha y monto: indicalas en "columnas"')
    movs, errores = [], []
    for n, fila in enumerate(filas[1:], start=2):
        if not any((c or '').strip() for c in fila):
            continue
        get = (lambda i: fila[i].strip() if i is not None and i < len(fila) else '')
        monto = parse_monto(get(i_monto))
        fecha = parse_fecha(get(i_fecha), formato_fecha)
        if monto is None or fecha is None:
            errores.append({'fila': n, 'error': 'fecha o monto ilegible'})
            continue
        if monto <= 0:
            continue  # cargos/retiros no se concilian contra cobros
        movs.append({'fila': n, 'fecha': fecha, 'monto': round(monto, 2), 'referencia': get(i_ref), 'concepto': get(i_con)})
    return movs, errores


def _pendientes(emp_id):
    return query("SELECT TRP_ID, PED_ID, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_METODO, TRP_ESTATUS, TRP_FECHA_REGISTRO, "
                 "TRP_FECHA_PAGO FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? AND COALESCE(TRP_CONCILIADO,'N') <> 'S' "
                 "AND COALESCE(TRP_ESTATUS,'') NOT IN ('CANCELADO','FALLIDO','REEMBOLSADO')", [emp_id])


def _resumen_trp(t):
    return {'trp_id': t['TRP_ID'], 'ped_id': t.get('PED_ID'), 'referencia': t.get('TRP_NUM_REFERENCIA'),
            'monto': float(t.get('TRP_MONTO') or 0), 'metodo': t.get('TRP_METODO'), 'estatus': t.get('TRP_ESTATUS'),
            'fecha': str(t.get('TRP_FECHA_PAGO') or t.get('TRP_FECHA_REGISTRO') or '')[:19]}


def _marcar_conciliado(emp_id, trp, mov_id, por):
    ahora = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    execute("UPDATE PAGOS_TRANSACCIONES SET TRP_CONCILIADO='S', TRP_FECHA_CONCILIACION=?, TRP_MOVIMIENTO_ID=?, "
            "TRP_CONCILIADO_POR=?, TRP_ESTATUS=CASE WHEN TRP_ESTATUS IN ('PENDIENTE','PARCIAL') OR TRP_ESTATUS IS NULL "
            "THEN 'PAGADO' ELSE TRP_ESTATUS END, TRP_FECHA_PAGO=COALESCE(TRP_FECHA_PAGO, ?) "
            "WHERE TRP_ID=? AND EMP_ID=?", [ahora, mov_id, por, ahora, trp['TRP_ID'], emp_id])
    if trp.get('PED_ID'):
        # El dinero llego al banco: el pedido queda pagado.
        execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='PAGADO', PED_PAGO_FECHA=COALESCE(PED_PAGO_FECHA, NOW()) "
                "WHERE PED_ID=? AND EMP_ID=? AND COALESCE(PED_PAGO_ESTATUS,'') NOT IN ('PAGADO','COBRADO')",
                [trp['PED_ID'], emp_id])
    execute("UPDATE CONCILIACION_MOVIMIENTOS SET MOV_FECHA_CONCILIACION=? WHERE MOV_ID=? AND EMP_ID=?", [ahora, mov_id, emp_id])


def conciliar_estado_cuenta(emp_id, contenido, columnas=None, formato_fecha=None, usu_id=None):
    ensure_finanzas_schema()
    movs, errores = leer_estado_cuenta(contenido, columnas, formato_fecha)
    lote = uuid.uuid4().hex[:12]
    pendientes = _pendientes(emp_id)
    usados = set()
    res = {'lote': lote, 'conciliados': [], 'dudosos': [], 'sin_coincidencia': [], 'duplicados': 0,
           'filas_con_error': errores, 'total_movimientos': len(movs)}
    vistos = {}
    for m in movs:
        # Huella del movimiento; la ocurrencia distingue dos abonos identicos del mismo dia
        # y hace que volver a subir el mismo archivo (o uno traslapado) no duplique.
        base = f'{emp_id}|{m["fecha"]}|{m["monto"]:.2f}|{_ref(m["referencia"])}|{_norm(m["concepto"])}'
        vistos[base] = vistos.get(base, 0) + 1
        h = hashlib.sha256(f'{base}|{vistos[base]}'.encode()).hexdigest()[:40]
        if query("SELECT MOV_ID FROM CONCILIACION_MOVIMIENTOS WHERE EMP_ID=? AND MOV_HASH=?", [emp_id, h]):
            res['duplicados'] += 1
            continue
        libres = [t for t in pendientes if t['TRP_ID'] not in usados]
        criterio, cands = None, []
        ref = _ref(m['referencia'])
        if ref:
            cands = [t for t in libres if _ref(t.get('TRP_NUM_REFERENCIA')) == ref]
            criterio = 'REFERENCIA' if cands else None
        if not cands:
            for t in libres:
                if abs(float(t.get('TRP_MONTO') or 0) - m['monto']) >= 0.005:
                    continue
                f = _fecha_trp(t.get('TRP_FECHA_PAGO') or t.get('TRP_FECHA_REGISTRO'))
                if f and abs((f - m['fecha']).days) <= VENTANA_DIAS:
                    cands.append(t)
            criterio = 'MONTO_FECHA' if cands else None
        if len(cands) == 1 and criterio == 'REFERENCIA' and abs(float(cands[0].get('TRP_MONTO') or 0) - m['monto']) >= 0.005:
            estado = 'DUDOSO'  # misma referencia pero otro monto: que lo revise una persona
        elif len(cands) == 1:
            estado = 'CONCILIADO'
        elif cands:
            estado = 'DUDOSO'
        else:
            estado = 'SIN_COINCIDENCIA'
        execute("INSERT INTO CONCILIACION_MOVIMIENTOS (EMP_ID, MOV_LOTE, MOV_FECHA, MOV_MONTO, MOV_REFERENCIA, MOV_CONCEPTO, "
                "MOV_ESTADO, MOV_CRITERIO, MOV_TRP_ID, MOV_CANDIDATOS, MOV_HASH, MOV_USU_ID) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [emp_id, lote, m['fecha'].isoformat(), m['monto'], m['referencia'][:200], m['concepto'][:500], estado,
                 criterio, cands[0]['TRP_ID'] if estado == 'CONCILIADO' else None,
                 json.dumps([t['TRP_ID'] for t in cands]) if cands else None, h, usu_id])
        mov_id = query("SELECT MOV_ID FROM CONCILIACION_MOVIMIENTOS WHERE EMP_ID=? AND MOV_HASH=?", [emp_id, h])[0]['MOV_ID']
        salida = {'mov_id': mov_id, 'fila': m['fila'], 'fecha': m['fecha'].isoformat(), 'monto': m['monto'],
                  'referencia': m['referencia'], 'concepto': m['concepto']}
        if estado == 'CONCILIADO':
            usados.add(cands[0]['TRP_ID'])
            _marcar_conciliado(emp_id, cands[0], mov_id, f'ESTADO_CUENTA:{criterio}')
            res['conciliados'].append(dict(salida, criterio=criterio, pago=_resumen_trp(cands[0])))
        elif estado == 'DUDOSO':
            res['dudosos'].append(dict(salida, criterio=criterio, candidatos=[_resumen_trp(t) for t in cands]))
        else:
            res['sin_coincidencia'].append(salida)
    return res


def conciliar_manual(emp_id, mov_id, trp_id, usu=None):
    ensure_finanzas_schema()
    mov = query("SELECT * FROM CONCILIACION_MOVIMIENTOS WHERE MOV_ID=? AND EMP_ID=?", [mov_id, emp_id])
    if not mov:
        return {'success': False, 'error': 'Movimiento no encontrado'}, 404
    if mov[0].get('MOV_ESTADO') == 'CONCILIADO':
        return {'success': False, 'error': 'El movimiento ya esta conciliado'}, 409
    trp = query("SELECT * FROM PAGOS_TRANSACCIONES WHERE TRP_ID=? AND EMP_ID=?", [trp_id, emp_id])
    if not trp:
        return {'success': False, 'error': 'Pago no encontrado'}, 404
    if (trp[0].get('TRP_CONCILIADO') or 'N') == 'S':
        return {'success': False, 'error': 'Ese pago ya esta conciliado con otro movimiento'}, 409
    execute("UPDATE CONCILIACION_MOVIMIENTOS SET MOV_ESTADO='CONCILIADO', MOV_CRITERIO='MANUAL', MOV_TRP_ID=? "
            "WHERE MOV_ID=? AND EMP_ID=?", [trp_id, mov_id, emp_id])
    _marcar_conciliado(emp_id, trp[0], mov_id, f'MANUAL:{usu or ""}'[:100])
    return {'success': True, 'message': 'Movimiento conciliado', 'mov_id': mov_id, 'trp_id': trp_id}, 200


def listar_movimientos(emp_id, estado=None, limite=200):
    ensure_finanzas_schema()
    sql = "SELECT * FROM CONCILIACION_MOVIMIENTOS WHERE EMP_ID=?"
    params = [emp_id]
    if estado:
        sql += " AND MOV_ESTADO=?"
        params.append(estado.upper())
    rows = query(sql + " ORDER BY MOV_ID DESC LIMIT ?", params + [int(limite)])
    for r in rows:
        try:
            ids = json.loads(r.get('MOV_CANDIDATOS') or '[]')
        except Exception:
            ids = []
        r['CANDIDATOS'] = []
        if ids and r.get('MOV_ESTADO') != 'CONCILIADO':
            marks = ','.join('?' * len(ids))
            r['CANDIDATOS'] = [_resumen_trp(t) for t in query(
                f"SELECT * FROM PAGOS_TRANSACCIONES WHERE EMP_ID=? AND TRP_ID IN ({marks})", [emp_id] + ids)]
    return rows
