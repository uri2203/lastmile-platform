# -*- coding: utf-8 -*-
"""Multi-sucursal (plan Enterprise en la web: "Multi-sucursal").

No existia: ni tabla ni forma de separar pedidos y choferes por sucursal.
Ahora cada empresa da de alta sus sucursales, asigna a cada pedido y chofer la
suya, y el panel filtra pedidos y choferes por sucursal.
"""
from flask import Blueprint, jsonify, request, g

from auth import requiere_rol
from db import query, execute, USE_POSTGRES

sucursales_bp = Blueprint('sucursales', __name__)


def ensure_esquema():
    if USE_POSTGRES:
        tabla = """CREATE TABLE IF NOT EXISTS SUCURSALES (
            SUC_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL, SUC_NOMBRE TEXT NOT NULL, SUC_DIRECCION TEXT,
            SUC_TELEFONO TEXT, SUC_LAT REAL, SUC_LNG REAL, SUC_ACTIVO TEXT DEFAULT 'S', SUC_CREATED TIMESTAMP DEFAULT NOW())"""
        cols = ["ALTER TABLE PEDIDOS ADD COLUMN IF NOT EXISTS PED_SUC_ID INTEGER",
                "ALTER TABLE CHOFERES ADD COLUMN IF NOT EXISTS CHO_SUC_ID INTEGER"]
    else:
        tabla = """CREATE TABLE IF NOT EXISTS SUCURSALES (
            SUC_ID INTEGER PRIMARY KEY AUTOINCREMENT, EMP_ID INTEGER NOT NULL, SUC_NOMBRE TEXT NOT NULL,
            SUC_DIRECCION TEXT, SUC_TELEFONO TEXT, SUC_LAT REAL, SUC_LNG REAL, SUC_ACTIVO TEXT DEFAULT 'S',
            SUC_CREATED TEXT DEFAULT (datetime('now')))"""
        cols = ["ALTER TABLE PEDIDOS ADD COLUMN PED_SUC_ID INTEGER",
                "ALTER TABLE CHOFERES ADD COLUMN CHO_SUC_ID INTEGER"]
    for sql in [tabla] + cols:
        try:
            execute(sql)
        except Exception:
            pass


def _emp():
    return getattr(g, 'emp_id', None)


def sucursal_valida(emp_id, suc_id):
    """None (sin sucursal), el id si es de la empresa, o False si no lo es."""
    if suc_id in (None, '', 0, '0'):
        return None
    try:
        suc_id = int(suc_id)
    except (TypeError, ValueError):
        return False
    filas = query("SELECT SUC_ID FROM SUCURSALES WHERE SUC_ID=? AND EMP_ID=? AND COALESCE(SUC_ACTIVO,'S')='S'",
                  [suc_id, emp_id])
    return suc_id if filas else False


def permitida(emp_id):
    """Enterprise (o a prueba) puede dar de alta sucursales."""
    try:
        from saas_billing import plan_de_empresa, sus_actual
        if str((sus_actual(emp_id) or {}).get('SUS_ESTADO') or '').upper() == 'TRIAL':
            return True
        plan = plan_de_empresa(emp_id) or {}
        return str(plan.get('codigo') or '').upper() == 'ENTERPRISE' or 'todo' in (plan.get('features') or [])
    except Exception:
        return False


def _datos(d):
    nombre = str(d.get('nombre') or '').strip()[:120]
    out = {'SUC_NOMBRE': nombre, 'SUC_DIRECCION': str(d.get('direccion') or '').strip()[:300],
           'SUC_TELEFONO': str(d.get('telefono') or '').strip()[:30]}
    for k, col in (('lat', 'SUC_LAT'), ('lng', 'SUC_LNG')):
        try:
            out[col] = float(d[k]) if d.get(k) not in (None, '') else None
        except (TypeError, ValueError):
            out[col] = None
    return out


@sucursales_bp.route('/api/sucursales', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def listar():
    emp = _emp()
    filas = query("SELECT S.*, (SELECT COUNT(*) FROM CHOFERES C WHERE C.EMP_ID=S.EMP_ID AND C.CHO_SUC_ID=S.SUC_ID) "
                  "AS CHOFERES, (SELECT COUNT(*) FROM PEDIDOS P WHERE P.EMP_ID=S.EMP_ID AND P.PED_SUC_ID=S.SUC_ID) "
                  "AS PEDIDOS FROM SUCURSALES S WHERE S.EMP_ID=? AND COALESCE(S.SUC_ACTIVO,'S')='S' "
                  "ORDER BY S.SUC_NOMBRE", [emp])
    return jsonify({'success': True, 'data': filas, 'permitida': permitida(emp)})


@sucursales_bp.route('/api/sucursales', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def crear():
    emp = _emp()
    if not permitida(emp):
        return jsonify({'success': False, 'code': 'PLAN_SIN_SUCURSALES', 'upgrade_url': '/panel-admin.html#billing',
                        'error': 'Multi-sucursal es del plan Enterprise: sube de plan para dar de alta sucursales'}), 402
    d = _datos(request.get_json(silent=True) or {})
    if not d['SUC_NOMBRE']:
        return jsonify({'success': False, 'error': 'El nombre de la sucursal es obligatorio'}), 400
    if query("SELECT SUC_ID FROM SUCURSALES WHERE EMP_ID=? AND UPPER(SUC_NOMBRE)=UPPER(?) AND COALESCE(SUC_ACTIVO,'S')='S'",
             [emp, d['SUC_NOMBRE']]):
        return jsonify({'success': False, 'error': 'Ya tienes una sucursal con ese nombre'}), 400
    execute("INSERT INTO SUCURSALES (EMP_ID, SUC_NOMBRE, SUC_DIRECCION, SUC_TELEFONO, SUC_LAT, SUC_LNG) "
            "VALUES (?, ?, ?, ?, ?, ?)", [emp, d['SUC_NOMBRE'], d['SUC_DIRECCION'], d['SUC_TELEFONO'],
                                          d['SUC_LAT'], d['SUC_LNG']])
    fila = query("SELECT MAX(SUC_ID) AS M FROM SUCURSALES WHERE EMP_ID=?", [emp])
    return jsonify({'success': True, 'suc_id': fila[0]['M'] if fila else None, 'message': 'Sucursal creada'})


@sucursales_bp.route('/api/sucursales/<int:suc_id>', methods=['PUT'])
@requiere_rol('admin', 'superadmin')
def editar(suc_id):
    emp = _emp()
    d = _datos(request.get_json(silent=True) or {})
    if not d['SUC_NOMBRE']:
        return jsonify({'success': False, 'error': 'El nombre de la sucursal es obligatorio'}), 400
    valores = [d['SUC_NOMBRE'], d['SUC_DIRECCION'], d['SUC_TELEFONO'], d['SUC_LAT'], d['SUC_LNG'], suc_id, emp]
    n = execute("UPDATE SUCURSALES SET SUC_NOMBRE=?, SUC_DIRECCION=?, SUC_TELEFONO=?, SUC_LAT=?, SUC_LNG=? "
                "WHERE SUC_ID=? AND EMP_ID=?", valores)
    if not n:
        return jsonify({'success': False, 'error': 'Sucursal no encontrada'}), 404
    return jsonify({'success': True, 'message': 'Sucursal actualizada'})


@sucursales_bp.route('/api/sucursales/<int:suc_id>', methods=['DELETE'])
@requiere_rol('admin', 'superadmin')
def baja(suc_id):
    """Baja logica: los pedidos y choferes conservan su historial y quedan sin sucursal."""
    emp = _emp()
    if not execute("UPDATE SUCURSALES SET SUC_ACTIVO='N' WHERE SUC_ID=? AND EMP_ID=?", [suc_id, emp]):
        return jsonify({'success': False, 'error': 'Sucursal no encontrada'}), 404
    execute("UPDATE CHOFERES SET CHO_SUC_ID=NULL WHERE CHO_SUC_ID=? AND EMP_ID=?", [suc_id, emp])
    return jsonify({'success': True, 'message': 'Sucursal dada de baja'})


@sucursales_bp.route('/api/sucursales/asignar', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def asignar():
    """Asigna (o quita, con suc_id vacio) la sucursal de un pedido o chofer."""
    emp = _emp()
    d = request.get_json(silent=True) or {}
    suc = sucursal_valida(emp, d.get('suc_id'))
    if suc is False:
        return jsonify({'success': False, 'error': 'Sucursal no encontrada'}), 404
    if d.get('ped_id'):
        n = execute("UPDATE PEDIDOS SET PED_SUC_ID=? WHERE PED_ID=? AND EMP_ID=?", [suc, d['ped_id'], emp])
    elif d.get('cho_id'):
        n = execute("UPDATE CHOFERES SET CHO_SUC_ID=? WHERE CHO_ID=? AND EMP_ID=?", [suc, d['cho_id'], emp])
    else:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    if not n:
        return jsonify({'success': False, 'error': 'No encontrado'}), 404
    return jsonify({'success': True, 'message': 'Sucursal asignada'})
