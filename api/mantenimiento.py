# -*- coding: utf-8 -*-
"""Mantenimiento preventivo de la flota (docs/index.html: "Control de flota
vehicular · Mantenimiento preventivo"; Configuracion > Mantenimiento).

Antes /api/mantenimiento/* devolvia listas vacias fijas y los ajustes de
Configuracion (intervalo de servicio, alerta previa, notificar, auto-asignar
revision) no los usaba nadie. Ahora cada vehiculo lleva su odometro y su
ultimo servicio; el estado (al corriente / proximo / vencido) sale del
intervalo y la alerta que la empresa configuro; registrar un servicio deja su
orden de trabajo; con "Auto-asignar revision" un vehiculo vencido abre sola su
orden pendiente.
"""
from datetime import datetime

from flask import Blueprint, jsonify, request, g

from auth import requiere_rol
from db import query, execute, USE_POSTGRES

mantenimiento_bp = Blueprint('mantenimiento', __name__)
INTERVALO_DEFAULT = 10000.0
ALERTA_DEFAULT = 1000.0


def ensure_esquema():
    if USE_POSTGRES:
        sqls = ["ALTER TABLE VEHICULOS ADD COLUMN IF NOT EXISTS VEH_KM REAL DEFAULT 0",
                "ALTER TABLE VEHICULOS ADD COLUMN IF NOT EXISTS VEH_KM_ULTIMO_SERVICIO REAL DEFAULT 0",
                "ALTER TABLE VEHICULOS ADD COLUMN IF NOT EXISTS VEH_FECHA_ULTIMO_SERVICIO TEXT",
                """CREATE TABLE IF NOT EXISTS MANTENIMIENTO_OTS (
                    OT_ID SERIAL PRIMARY KEY, EMP_ID INTEGER NOT NULL, VEH_ID INTEGER NOT NULL, OT_TIPO TEXT,
                    OT_KM REAL, OT_FECHA TEXT, OT_NOTAS TEXT, OT_COSTO REAL DEFAULT 0, OT_ESTADO TEXT DEFAULT 'ABIERTA',
                    OT_CREATED TIMESTAMP DEFAULT NOW())"""]
    else:
        sqls = ["ALTER TABLE VEHICULOS ADD COLUMN VEH_KM REAL DEFAULT 0",
                "ALTER TABLE VEHICULOS ADD COLUMN VEH_KM_ULTIMO_SERVICIO REAL DEFAULT 0",
                "ALTER TABLE VEHICULOS ADD COLUMN VEH_FECHA_ULTIMO_SERVICIO TEXT",
                """CREATE TABLE IF NOT EXISTS MANTENIMIENTO_OTS (
                    OT_ID INTEGER PRIMARY KEY AUTOINCREMENT, EMP_ID INTEGER NOT NULL, VEH_ID INTEGER NOT NULL,
                    OT_TIPO TEXT, OT_KM REAL, OT_FECHA TEXT, OT_NOTAS TEXT, OT_COSTO REAL DEFAULT 0,
                    OT_ESTADO TEXT DEFAULT 'ABIERTA', OT_CREATED TEXT DEFAULT (datetime('now')))"""]
    for sql in sqls:
        try:
            execute(sql)
        except Exception:
            pass


def _num(v, defecto):
    try:
        n = float(v)
        return n if n >= 0 else defecto
    except (TypeError, ValueError):
        return defecto


def ajustes(emp_id):
    from paneles import tenant_settings
    cfg = tenant_settings(emp_id) or {}
    intervalo = _num(cfg.get('service_interval_km'), INTERVALO_DEFAULT) or INTERVALO_DEFAULT
    return {'intervalo_km': intervalo, 'alerta_km': _num(cfg.get('pre_service_alert_km'), ALERTA_DEFAULT),
            'notificar': cfg.get('maintenance_notifications') is not False,
            'auto_revision': cfg.get('auto_assign_inspection') is True}


def estado_unidad(v, aj):
    km = _num(v.get('VEH_KM'), 0.0)
    ultimo = _num(v.get('VEH_KM_ULTIMO_SERVICIO'), 0.0)
    proximo = ultimo + aj['intervalo_km']
    faltan = round(proximo - km, 1)
    estado = 'VENCIDO' if faltan <= 0 else ('PROXIMO' if faltan <= aj['alerta_km'] else 'AL_CORRIENTE')
    return {'km': km, 'km_ultimo_servicio': ultimo, 'proximo_servicio_km': proximo, 'faltan_km': faltan,
            'estado': estado}


def _auto_revision(emp_id, v, est, aj):
    if not (aj['auto_revision'] and est['estado'] == 'VENCIDO'):
        return
    if query("SELECT OT_ID FROM MANTENIMIENTO_OTS WHERE EMP_ID=? AND VEH_ID=? AND OT_ESTADO='ABIERTA'",
             [emp_id, v['VEH_ID']]):
        return
    execute("INSERT INTO MANTENIMIENTO_OTS (EMP_ID, VEH_ID, OT_TIPO, OT_KM, OT_FECHA, OT_ESTADO) "
            "VALUES (?, ?, 'REVISION', ?, ?, 'ABIERTA')",
            [emp_id, v['VEH_ID'], est['km'], datetime.utcnow().strftime('%Y-%m-%d')])


@mantenimiento_bp.route('/api/mantenimiento/unidades', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def unidades():
    emp = g.emp_id
    aj = ajustes(emp)
    out = []
    for v in query("SELECT * FROM VEHICULOS WHERE EMP_ID=? ORDER BY VEH_UNIDAD, VEH_ID", [emp]):
        est = estado_unidad(v, aj)
        _auto_revision(emp, v, est, aj)
        out.append({'VEH_ID': v['VEH_ID'], 'VEH_UNIDAD': v.get('VEH_UNIDAD'), 'VEH_PLACAS': v.get('VEH_PLACAS'),
                    'VEH_FECHA_ULTIMO_SERVICIO': v.get('VEH_FECHA_ULTIMO_SERVICIO'), **est})
    alertas = [u for u in out if u['estado'] != 'AL_CORRIENTE'] if aj['notificar'] else []
    return jsonify({'success': True, 'data': out, 'ajustes': aj, 'alertas': alertas})


def _vehiculo(emp, veh_id):
    filas = query("SELECT * FROM VEHICULOS WHERE VEH_ID=? AND EMP_ID=?", [veh_id, emp])
    return filas[0] if filas else None


@mantenimiento_bp.route('/api/mantenimiento/unidades/<int:veh_id>/km', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def actualizar_km(veh_id):
    emp = g.emp_id
    v = _vehiculo(emp, veh_id)
    if not v:
        return jsonify({'success': False, 'error': 'Vehiculo no encontrado'}), 404
    km = _num((request.get_json(silent=True) or {}).get('km'), None)
    if km is None:
        return jsonify({'success': False, 'error': 'Kilometraje invalido'}), 400
    if km < _num(v.get('VEH_KM'), 0.0):
        return jsonify({'success': False, 'error': 'El odometro no puede bajar'}), 400
    execute("UPDATE VEHICULOS SET VEH_KM=? WHERE VEH_ID=? AND EMP_ID=?", [km, veh_id, emp])
    v['VEH_KM'] = km
    aj = ajustes(emp)
    est = estado_unidad(v, aj)
    _auto_revision(emp, v, est, aj)
    return jsonify({'success': True, 'data': est, 'message': 'Kilometraje actualizado'})


@mantenimiento_bp.route('/api/mantenimiento/unidades/<int:veh_id>/servicio', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def registrar_servicio(veh_id):
    emp = g.emp_id
    v = _vehiculo(emp, veh_id)
    if not v:
        return jsonify({'success': False, 'error': 'Vehiculo no encontrado'}), 404
    d = request.get_json(silent=True) or {}
    km = _num(d.get('km'), None)
    if km is None:
        km = _num(v.get('VEH_KM'), 0.0)
    fecha = str(d.get('fecha') or datetime.utcnow().strftime('%Y-%m-%d'))[:10]
    notas = str(d.get('notas') or '').strip()[:500]
    costo = _num(d.get('costo'), 0.0)
    execute("UPDATE VEHICULOS SET VEH_KM=?, VEH_KM_ULTIMO_SERVICIO=?, VEH_FECHA_ULTIMO_SERVICIO=? "
            "WHERE VEH_ID=? AND EMP_ID=?", [max(km, _num(v.get('VEH_KM'), 0.0)), km, fecha, veh_id, emp])
    # La revision pendiente (si la habia) queda cerrada con este servicio.
    execute("UPDATE MANTENIMIENTO_OTS SET OT_ESTADO='CERRADA', OT_KM=?, OT_FECHA=?, OT_NOTAS=?, OT_COSTO=? "
            "WHERE EMP_ID=? AND VEH_ID=? AND OT_ESTADO='ABIERTA'", [km, fecha, notas, costo, emp, veh_id])
    execute("INSERT INTO MANTENIMIENTO_OTS (EMP_ID, VEH_ID, OT_TIPO, OT_KM, OT_FECHA, OT_NOTAS, OT_COSTO, OT_ESTADO) "
            "VALUES (?, ?, 'SERVICIO', ?, ?, ?, ?, 'CERRADA')", [emp, veh_id, km, fecha, notas, costo])
    return jsonify({'success': True, 'message': 'Servicio registrado'})


@mantenimiento_bp.route('/api/mantenimiento/ots', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def ordenes():
    filas = query("SELECT O.*, V.VEH_UNIDAD, V.VEH_PLACAS FROM MANTENIMIENTO_OTS O LEFT JOIN VEHICULOS V "
                  "ON V.VEH_ID=O.VEH_ID AND V.EMP_ID=O.EMP_ID WHERE O.EMP_ID=? ORDER BY O.OT_ID DESC LIMIT 200",
                  [g.emp_id])
    return jsonify({'success': True, 'data': filas})
