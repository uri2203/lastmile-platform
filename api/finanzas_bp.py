"""
LAST MILE DELIVERY - Endpoints de facturacion CFDI, cobro de pedidos (OXXO/SPEI)
y conciliacion bancaria. Blueprint propio para no amontonar mas en server.py.

Autenticacion: el before_request global de server.py exige token en /api/* y
deja g.emp_id/g.rol del TOKEN; aqui cada ruta exige ademas su rol.
"""
import io
import json
import logging
import zipfile

from flask import Blueprint, request, jsonify, g, Response

from auth import requiere_rol
from db import query, execute

finanzas_bp = Blueprint('finanzas', __name__)
logger = logging.getLogger('lastmile.finanzas')

ADMIN = ('admin', 'superadmin')


def _emp():
    return getattr(g, 'emp_id', None)


def _audit(accion, detalle=None, tabla=None, registro_id=None):
    try:
        execute("INSERT INTO AUDIT_LOG (EMP_ID, AUD_USUARIO, AUD_ACCION, AUD_TABLA, AUD_REGISTRO_ID, AUD_DETALLE, AUD_IP) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [_emp(), getattr(g, 'usuario', ''), accion, tabla, registro_id,
                 str(detalle)[:500] if detalle else None, request.remote_addr or '-'])
    except Exception as e:
        logger.warning(f'[AUDIT] {accion}: {e}')


def _cliente_email():
    """Email del usuario si es rol cliente (para ver solo lo suyo); None si no es cliente."""
    if getattr(g, 'rol', '') != 'cliente':
        return None
    rows = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_ID=? AND USU_EMP_ID=?", [getattr(g, 'usu_id', None), _emp()])
    return (rows[0].get('USU_EMAIL') or '').strip().lower() if rows else ''


def _cliente_puede_pedido(ped_id):
    email = _cliente_email()
    if email is None:
        return True
    if not email:
        return False
    rows = query("SELECT PED_CLIENTE_EMAIL FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, _emp()])
    return bool(rows) and (rows[0].get('PED_CLIENTE_EMAIL') or '').strip().lower() == email


def _rfcs_del_cliente(email):
    """RFC (no genericos) de los registros CLIENTES_LM del tenant con ese email:
    el cliente ve tambien las facturas emitidas a su RFC (misma regla que
    /api/cliente/facturas del portal)."""
    try:
        rows = query("SELECT CLI_RFC FROM CLIENTES_LM WHERE EMP_ID = ? AND LOWER(COALESCE(CLI_EMAIL,'')) = ?",
                     [_emp(), email])
    except Exception:
        return []
    rfcs = {str(r.get('CLI_RFC')).strip().upper() for r in rows if r.get('CLI_RFC')}
    return sorted(r for r in rfcs if r and r not in ('XAXX010101000', 'XEXX010101000', 'XAXX010101010'))


def _cliente_puede_factura(fac_id):
    email = _cliente_email()
    if email is None:
        return True
    if not email:
        return False
    rows = query("SELECT F.FAC_RECEPTOR_EMAIL, F.FAC_RECEPTOR_RFC, F.FAC_ESTATUS, P.PED_CLIENTE_EMAIL FROM CFDI_FACTURAS F "
                 "LEFT JOIN PEDIDOS P ON P.PED_ID = F.FAC_PED_ID AND P.EMP_ID = F.EMP_ID "
                 "WHERE F.FAC_ID=? AND F.EMP_ID=?", [fac_id, _emp()])
    if not rows:
        return False
    r = rows[0]
    if (r.get('FAC_ESTATUS') or 'PENDIENTE') == 'PENDIENTE':
        return False
    if email in ((r.get('FAC_RECEPTOR_EMAIL') or '').strip().lower(), (r.get('PED_CLIENTE_EMAIL') or '').strip().lower()):
        return True
    return (r.get('FAC_RECEPTOR_RFC') or '').strip().upper() in _rfcs_del_cliente(email)


def _archivo(data, nombre, mimetype):
    return Response(data, mimetype=mimetype,
                    headers={'Content-Disposition': f'attachment; filename="{nombre}"', 'Cache-Control': 'no-store'})


# ========================================
# CFDI 4.0
# ========================================
COLUMNAS_LISTA = ("FAC_ID, EMP_ID, FAC_UUID, FAC_SERIE, FAC_FOLIO, FAC_FECHA_EMISION, FAC_FECHA_TIMBRADO, FAC_FORMA_PAGO, "
                  "FAC_METODO_PAGO, FAC_SUBTOTAL, FAC_TOTAL_IVA, FAC_TOTAL, FAC_MONEDA, FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON, "
                  "FAC_RECEPTOR_REGIMEN, FAC_RECEPTOR_CP, FAC_RECEPTOR_USO_CFDI, FAC_RECEPTOR_EMAIL, FAC_PED_ID, FAC_ESTATUS, "
                  "FAC_MOTIVO_CANCELACION, FAC_UUID_SUSTITUCION, FAC_MODO, FAC_ESTATUS_CANCELACION, FAC_MENSAJE_PAC, "
                  "FAC_FACTURAPI_ID, FAC_CONCEPTOS, FAC_IVA_INCLUIDO, FAC_VERIFICACION_URL")


@finanzas_bp.route('/api/cfdi/facturas', methods=['GET'])
@requiere_rol('admin', 'superadmin', 'cliente')
def listar_facturas():
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    sql = f"SELECT {COLUMNAS_LISTA} FROM CFDI_FACTURAS F WHERE F.EMP_ID = ?"
    params = [_emp()]
    email = _cliente_email()
    if email is not None:
        if not email:
            return jsonify({'success': True, 'data': []})
        rfcs = _rfcs_del_cliente(email)
        por_rfc = (" OR UPPER(COALESCE(F.FAC_RECEPTOR_RFC,'')) IN (" + ','.join('?' for _ in rfcs) + ")") if rfcs else ''
        sql += (" AND (LOWER(COALESCE(F.FAC_RECEPTOR_EMAIL,'')) = ? OR F.FAC_PED_ID IN "
                "(SELECT PED_ID FROM PEDIDOS WHERE EMP_ID = ? AND LOWER(COALESCE(PED_CLIENTE_EMAIL,'')) = ?)" + por_rfc + ")")
        params += [email, _emp(), email] + rfcs
        sql += " AND F.FAC_ESTATUS <> 'PENDIENTE'"
    estatus = request.args.get('estatus')
    if estatus:
        sql += " AND F.FAC_ESTATUS = ?"
        params.append(estatus.upper())
    rows = query(sql + " ORDER BY F.FAC_ID DESC LIMIT 200", params)
    for r in rows:
        r['PRUEBA'] = r.get('FAC_MODO') in ('PRUEBA', 'SANDBOX')
        try:
            r['FAC_CONCEPTOS'] = json.loads(r.get('FAC_CONCEPTOS') or '[]')
        except Exception:
            r['FAC_CONCEPTOS'] = []
    return jsonify({'success': True, 'data': rows})


@finanzas_bp.route('/api/cfdi/facturas', methods=['POST'])
@requiere_rol(*ADMIN)
def crear_factura():
    from cfdi_service import cfdi_service
    body, status = cfdi_service.crear_factura(_emp(), request.get_json(silent=True) or {})
    if body.get('success'):
        _audit('factura_creada', f'fac_id={body.get("fac_id")} total={body.get("total")}', 'CFDI_FACTURAS', body.get('fac_id'))
    return jsonify(body), status


@finanzas_bp.route('/api/cfdi/facturas/<int:fac_id>/timbrar', methods=['POST'])
@requiere_rol(*ADMIN)
def timbrar_factura(fac_id):
    from cfdi_service import cfdi_service
    data = request.get_json(silent=True) or {}
    body, status = cfdi_service.timbrar_factura(_emp(), fac_id, forzar=bool(data.get('forzar')))
    if body.get('success'):
        _audit('factura_timbrada', f'fac_id={fac_id} uuid={body.get("uuid")} mode={body.get("mode")}', 'CFDI_FACTURAS', fac_id)
    return jsonify(body), status


@finanzas_bp.route('/api/cfdi/facturas/<int:fac_id>/cancelar', methods=['POST'])
@requiere_rol(*ADMIN)
def cancelar_factura(fac_id):
    from cfdi_service import cfdi_service
    data = request.get_json(silent=True) or {}
    body, status = cfdi_service.cancelar_factura(
        _emp(), fac_id, data.get('motivo'), sustituye_fac_id=data.get('sustituyeFacId'),
        sustitucion_id=data.get('sustitucionId'))
    if status == 200:
        _audit('factura_cancelacion', f'fac_id={fac_id} motivo={data.get("motivo")} estatus={body.get("estatus")}',
               'CFDI_FACTURAS', fac_id)
    return jsonify(body), status


@finanzas_bp.route('/api/cfdi/facturas/<int:fac_id>/estado', methods=['POST'])
@requiere_rol(*ADMIN)
def refrescar_factura(fac_id):
    from cfdi_service import cfdi_service
    body, status = cfdi_service.refrescar_estado(_emp(), fac_id)
    return jsonify(body), status


@finanzas_bp.route('/api/cfdi/facturas/<int:fac_id>/xml', methods=['GET'])
@requiere_rol('admin', 'superadmin', 'cliente')
def descargar_xml(fac_id):
    if not _cliente_puede_factura(fac_id):
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    from cfdi_service import cfdi_service
    data, nombre, err = cfdi_service.obtener_xml(_emp(), fac_id)
    if err:
        # La representacion impresa siempre sale: el panel la ofrece en su lugar (#43).
        return jsonify({'success': False, 'error': err, 'representacion': _ruta_representacion(fac_id)}), 404
    return _archivo(data, nombre, 'application/xml')


@finanzas_bp.route('/api/cfdi/facturas/<int:fac_id>/pdf', methods=['GET'])
@requiere_rol('admin', 'superadmin', 'cliente')
def descargar_pdf(fac_id):
    if not _cliente_puede_factura(fac_id):
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    from cfdi_service import cfdi_service
    data, nombre, err = cfdi_service.obtener_pdf(_emp(), fac_id)
    if err:
        # La representacion impresa siempre sale: el panel la ofrece en su lugar (#43).
        return jsonify({'success': False, 'error': err, 'representacion': _ruta_representacion(fac_id)}), 404
    return _archivo(data, nombre, 'application/pdf')


def _ruta_representacion(fac_id):
    return '/api/cfdi/facturas/%s/representacion' % int(fac_id)


@finanzas_bp.route('/api/cfdi/facturas/<int:fac_id>/representacion', methods=['GET'])
@requiere_rol('admin', 'superadmin', 'cliente')
def representacion_factura(fac_id):
    """Representacion impresa (HTML) para ver, imprimir o guardar como PDF. Sale
    tambien en modo PRUEBA y cuando el PAC no entrega PDF. Solo de la propia
    empresa; un cliente, solo de sus facturas timbradas (igual que XML/PDF)."""
    if not _cliente_puede_factura(fac_id):
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    from cfdi_service import cfdi_service
    html = cfdi_service.representacion_html(_emp(), fac_id)
    if html is None:
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    return Response(html, mimetype='text/html', headers={'Cache-Control': 'no-store'})


@finanzas_bp.route('/api/cfdi/facturas/desde-pedido', methods=['POST'])
@requiere_rol(*ADMIN)
def crear_factura_desde_pedido():
    """Factura un pedido con sus datos fiscales reales y, si se pide, la timbra
    en el mismo paso (#43). Usa el mismo alta que POST /api/cfdi/facturas con
    pedId: no duplica la factura de un pedido ni consume folio si algo falta."""
    from cfdi_service import cfdi_service
    data = request.get_json(silent=True) or {}
    ped_id = data.get('ped_id') or data.get('pedId')
    if not ped_id:
        return jsonify({'success': False, 'error': 'Falta el pedido'}), 400
    body, status = cfdi_service.crear_factura(_emp(), {'pedId': ped_id})
    if not body.get('success'):
        return jsonify(body), status
    fac_id = body.get('fac_id')
    _audit('factura_creada', f'fac_id={fac_id} ped_id={ped_id} total={body.get("total")}', 'CFDI_FACTURAS', fac_id)
    fac = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=? AND EMP_ID=?", [fac_id, _emp()])
    fac = fac[0] if fac else {}
    body['receptor'] = {
        'rfc': fac.get('FAC_RECEPTOR_RFC'), 'nombre': fac.get('FAC_RECEPTOR_RAZON'),
        'regimen_fiscal': fac.get('FAC_RECEPTOR_REGIMEN'), 'cp': fac.get('FAC_RECEPTOR_CP'),
        'uso_cfdi': fac.get('FAC_RECEPTOR_USO_CFDI'), 'email': fac.get('FAC_RECEPTOR_EMAIL') or None,
    }
    body['pago'] = {'forma_pago': fac.get('FAC_FORMA_PAGO'), 'metodo_pago': fac.get('FAC_METODO_PAGO')}
    if data.get('timbrar'):
        res, st = cfdi_service.timbrar_factura(_emp(), fac_id)
        body['timbrada'] = bool(res.get('success'))
        if res.get('success'):
            _audit('factura_timbrada', f'fac_id={fac_id} uuid={res.get("uuid")} mode={res.get("mode")}',
                   'CFDI_FACTURAS', fac_id)
            body.update({'uuid': res.get('uuid'), 'mode': res.get('mode'), 'prueba': bool(res.get('prueba')),
                         'message': res.get('message') or body.get('message')})
        else:
            body['error_timbrado'] = res.get('error', 'Error al timbrar')
    return jsonify(body), 200


@finanzas_bp.route('/api/cfdi/pedidos-facturables', methods=['GET'])
@requiere_rol(*ADMIN)
def pedidos_facturables():
    """Pedidos entregados, con importe y sin factura, con la vista previa de la
    factura que saldria (a quien, importe, forma y metodo de pago, avisos)."""
    from cfdi_service import cfdi_service
    return jsonify({'success': True, 'data': cfdi_service.pedidos_facturables(_emp())})


@finanzas_bp.route('/api/cfdi/facturas/export-xml', methods=['GET'])
@requiere_rol(*ADMIN)
def exportar_xml():
    """ZIP con el XML de todas las facturas timbradas/canceladas del tenant."""
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    rows = query("SELECT FAC_ID, FAC_SERIE, FAC_FOLIO, FAC_MODO, FAC_XML_TIMBRADO FROM CFDI_FACTURAS WHERE EMP_ID=? "
                 "AND FAC_XML_TIMBRADO IS NOT NULL ORDER BY FAC_ID", [_emp()])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            sufijo = '-PRUEBA' if r.get('FAC_MODO') == 'PRUEBA' else ''
            z.writestr(f'{r.get("FAC_SERIE") or ""}-{r.get("FAC_FOLIO") or r["FAC_ID"]}{sufijo}.xml', r['FAC_XML_TIMBRADO'])
    return _archivo(buf.getvalue(), 'facturas-cfdi.zip', 'application/zip')


@finanzas_bp.route('/api/cfdi/status', methods=['GET'])
@requiere_rol(*ADMIN)
def cfdi_status():
    from cfdi_service import cfdi_service
    try:
        return jsonify({'success': True, 'data': cfdi_service.get_status(_emp())})
    except Exception as e:
        logger.error(f'[CFDI] status emp={_emp()}: {e}')
        return jsonify({'success': False, 'error': 'No se pudo consultar el estado de facturacion'}), 500


@finanzas_bp.route('/api/cfdi/catalogo', methods=['GET'])
def get_cfdi_catalogo():
    return jsonify({'success': True, 'data': query(
        "SELECT * FROM CFDI_CONCEPTOS_CATALOGO WHERE EMP_ID = ? AND COC_ESTATUS = 'ACTIVO'", [_emp()])})


@finanzas_bp.route('/api/cfdi/empresa-fiscal', methods=['GET'])
@requiere_rol(*ADMIN)
def get_empresa_fiscal():
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    data = query('SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID = ?', [_emp()])
    return jsonify({'success': True, 'data': data[0] if data else None})


@finanzas_bp.route('/api/cfdi/empresa-fiscal', methods=['PUT'])
@requiere_rol(*ADMIN)
def update_empresa_fiscal():
    from finanzas_schema import ensure_finanzas_schema
    from cfdi_service import DEFAULT_PRODUCT_KEY, DEFAULT_UNIT_KEY
    ensure_finanzas_schema()
    emp_id = _emp()
    f = request.get_json(silent=True)
    if not f:
        return jsonify({'success': False, 'error': 'Datos requeridos'}), 400
    # RFC, regimen (acorde al tipo de persona) y CP del emisor: lo que el SAT exige (#43).
    from sat_catalogos import DatoFiscalFaltante, valida_regimen, valida_cp
    rfc = str(f.get('rfc') or '').strip().upper()
    if not rfc or not str(f.get('razonSocial') or '').strip():
        return jsonify({'success': False, 'error': 'RFC y razon social son obligatorios'}), 400
    try:
        valida_regimen(f.get('regimenFiscal'), rfc, 'regimen fiscal de tu empresa')
        valida_cp(f.get('codigoPostal'), 'codigo postal de tu empresa (lugar de expedicion)')
    except DatoFiscalFaltante as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    f['rfc'] = rfc
    clave = str(f.get('claveProdServ') or DEFAULT_PRODUCT_KEY).strip()
    unidad = str(f.get('claveUnidad') or DEFAULT_UNIT_KEY).strip().upper()
    if not clave.isdigit() or len(clave) != 8:
        return jsonify({'success': False, 'error': 'ClaveProdServ debe tener 8 digitos (catalogo SAT)'}), 400
    campos = [f.get('rfc'), f.get('razonSocial'), f.get('regimenFiscal'), f.get('codigoPostal'), f.get('colonia'),
              f.get('calle'), f.get('numeroExterior'), f.get('municipio'), f.get('estado'), f.get('telefono'),
              f.get('email'), clave, unidad, f.get('descripcionServicio')]
    if query('SELECT FISC_ID FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID = ?', [emp_id]):
        execute('''UPDATE CFDI_EMPRESA_FISCAL SET FISC_RFC=?, FISC_RAZON_SOCIAL=?, FISC_REGIMEN_FISCAL=?,
            FISC_CODIGO_POSTAL=?, FISC_COLONIA=?, FISC_CALLE=?, FISC_NUMERO_EXTERIOR=?, FISC_MUNICIPIO=?,
            FISC_ESTADO=?, FISC_TELEFONO=?, FISC_EMAIL=?, FISC_CLAVE_PROD_SERV=?, FISC_CLAVE_UNIDAD=?,
            FISC_DESCRIPCION_SERVICIO=? WHERE EMP_ID = ?''', campos + [emp_id])
    else:
        execute('''INSERT INTO CFDI_EMPRESA_FISCAL (FISC_RFC, FISC_RAZON_SOCIAL, FISC_REGIMEN_FISCAL, FISC_CODIGO_POSTAL,
            FISC_COLONIA, FISC_CALLE, FISC_NUMERO_EXTERIOR, FISC_MUNICIPIO, FISC_ESTADO, FISC_TELEFONO, FISC_EMAIL,
            FISC_CLAVE_PROD_SERV, FISC_CLAVE_UNIDAD, FISC_DESCRIPCION_SERVICIO, FISC_TIPO_PERSONA, EMP_ID)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', campos + [f.get('tipoPersona', 'M'), emp_id])
    return jsonify({'success': True, 'message': 'Datos fiscales actualizados'})


@finanzas_bp.route('/api/cfdi/folios', methods=['GET'])
@requiere_rol(*ADMIN)
def get_folios():
    return jsonify({'success': True, 'data': query('SELECT * FROM CFDI_FOLIOS WHERE EMP_ID = ?', [_emp()])})


@finanzas_bp.route('/api/cfdi/folios', methods=['POST'])
@requiere_rol(*ADMIN)
def configurar_folios():
    """Da de alta o reactiva la serie de folios activa (#43)."""
    from cfdi_service import cfdi_service
    f = request.get_json(silent=True) or {}
    body, status = cfdi_service.configurar_serie(_emp(), f.get('serie'), f.get('inicio'), f.get('final'))
    if body.get('success'):
        _audit('folios_configurados', f'serie={body.get("serie")} desde={body.get("siguiente")}', 'CFDI_FOLIOS')
    return jsonify(body), status


@finanzas_bp.route('/api/cfdi/timbrado-log', methods=['GET'])
@requiere_rol(*ADMIN)
def get_timbrado_log():
    return jsonify({'success': True, 'data': query(
        "SELECT T.TIM_ID, T.FAC_ID, T.TIM_PAC, T.TIM_CODIGO_RESPUESTA, T.TIM_MENSAJE, T.TIM_FECHA, T.TIM_EXITOSO, "
        "F.FAC_SERIE, F.FAC_FOLIO FROM CFDI_TIMBRADO_LOG T JOIN CFDI_FACTURAS F ON T.FAC_ID = F.FAC_ID "
        "WHERE F.EMP_ID = ? ORDER BY T.TIM_ID DESC LIMIT 20", [_emp()])})


# ========================================
# COBRO DE PEDIDOS: OXXO / SPEI (Stripe)
# ========================================
def _respuesta_pago(ped_id, metodo, data):
    from payment_service import crear_pago_pedido, PagoPedidoError
    try:
        out = crear_pago_pedido(_emp(), ped_id, metodo, nombre=data.get('nombre'), email=data.get('email'))
    except PagoPedidoError as e:
        return jsonify({'success': False, 'error': e.message}), e.status
    if not out.get('reutilizada'):
        _audit(f'pago_{metodo.lower()}_generado', f'ped_id={ped_id} trp_id={out.get("trp_id")} monto={out.get("monto")}',
               'PAGOS_TRANSACCIONES', out.get('trp_id'))
    out['message'] = (f'Referencia OXXO: {out.get("referencia")}' if metodo == 'OXXO'
                      else f'Transfiere por SPEI a la CLABE {out.get("clabe")}')
    return jsonify(out), 200


@finanzas_bp.route('/api/pedidos/<int:ped_id>/metodos-pago', methods=['GET'])
@requiere_rol('admin', 'superadmin', 'operacion', 'cliente')
def metodos_pago_pedido(ped_id):
    if not _cliente_puede_pedido(ped_id):
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    from payment_service import metodos_pago_pedido as _mp
    data = _mp(_emp(), ped_id)
    if data is None:
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    return jsonify({'success': True, 'data': data})


@finanzas_bp.route('/api/pedidos/<int:ped_id>/pago/<metodo>', methods=['POST'])
@requiere_rol('admin', 'superadmin', 'operacion', 'cliente')
def pagar_pedido(ped_id, metodo):
    metodo = (metodo or '').upper()
    if metodo not in ('OXXO', 'SPEI'):
        return jsonify({'success': False, 'error': 'Metodo no soportado (oxxo o spei)'}), 400
    if not _cliente_puede_pedido(ped_id):
        return jsonify({'success': False, 'error': 'Pedido no encontrado'}), 404
    return _respuesta_pago(ped_id, metodo, request.get_json(silent=True) or {})


@finanzas_bp.route('/api/pagos/oxxo', methods=['POST'])
@requiere_rol(*ADMIN)
def create_oxxo():
    """Compatibilidad: referencia OXXO real (Stripe) para un pedido. El monto sale del pedido."""
    data = request.get_json(silent=True) or {}
    try:
        ped_id = int(data.get('pedId'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'pedId requerido'}), 400
    return _respuesta_pago(ped_id, 'OXXO', data)


@finanzas_bp.route('/api/pagos/spei', methods=['POST'])
@requiere_rol(*ADMIN)
def create_spei():
    data = request.get_json(silent=True) or {}
    try:
        ped_id = int(data.get('pedId'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'pedId requerido'}), 400
    return _respuesta_pago(ped_id, 'SPEI', data)


# ========================================
# CONCILIACION BANCARIA
# ========================================
@finanzas_bp.route('/api/pagos/conciliacion/estado-cuenta', methods=['POST'])
@requiere_rol(*ADMIN)
def subir_estado_cuenta():
    from conciliacion_service import conciliar_estado_cuenta, ConciliacionError
    columnas, formato = {}, None
    if request.files.get('archivo'):
        contenido = request.files['archivo'].read(5 * 1024 * 1024 + 1)
        try:
            columnas = json.loads(request.form.get('columnas') or '{}')
        except ValueError:
            return jsonify({'success': False, 'error': 'columnas debe ser JSON'}), 400
        formato = request.form.get('formato_fecha') or None
    else:
        data = request.get_json(silent=True) or {}
        contenido = data.get('csv') or ''
        columnas = data.get('columnas') or {}
        formato = data.get('formato_fecha') or None
    if len(contenido or '') > 5 * 1024 * 1024:
        return jsonify({'success': False, 'error': 'El archivo excede 5 MB'}), 400
    if not isinstance(columnas, dict):
        return jsonify({'success': False, 'error': 'columnas debe ser un objeto {fecha, monto, referencia, concepto}'}), 400
    try:
        res = conciliar_estado_cuenta(_emp(), contenido, columnas, formato, getattr(g, 'usu_id', None))
    except ConciliacionError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    _audit('conciliacion_estado_cuenta', f'lote={res["lote"]} conciliados={len(res["conciliados"])} '
           f'dudosos={len(res["dudosos"])} sin={len(res["sin_coincidencia"])}', 'CONCILIACION_MOVIMIENTOS')
    return jsonify({'success': True, 'data': res})


@finanzas_bp.route('/api/pagos/conciliacion', methods=['GET'])
@requiere_rol(*ADMIN)
def listar_conciliacion():
    from conciliacion_service import listar_movimientos
    return jsonify({'success': True, 'data': listar_movimientos(_emp(), request.args.get('estado'))})


@finanzas_bp.route('/api/pagos/conciliacion/<int:mov_id>/conciliar', methods=['POST'])
@requiere_rol(*ADMIN)
def conciliar_a_mano(mov_id):
    from conciliacion_service import conciliar_manual
    data = request.get_json(silent=True) or {}
    try:
        trp_id = int(data.get('trp_id') or data.get('trpId'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'trp_id requerido'}), 400
    body, status = conciliar_manual(_emp(), mov_id, trp_id, getattr(g, 'usuario', ''))
    if body.get('success'):
        _audit('conciliacion_manual', f'mov_id={mov_id} trp_id={trp_id}', 'PAGOS_TRANSACCIONES', trp_id)
    return jsonify(body), status


# ========================================
# CFDI DE MENSUALIDADES SaaS (plataforma -> tenant)
# ========================================
@finanzas_bp.route('/api/saas/cfdi', methods=['GET'])
@requiere_rol('superadmin')
def saas_cfdi_lista():
    from cfdi_service import listar_cfdi_saas, platform_client
    return jsonify({'success': True, 'configurado': platform_client() is not None, 'data': listar_cfdi_saas()})


@finanzas_bp.route('/api/saas/cfdi/<int:cob_id>/emitir', methods=['POST'])
@requiere_rol('superadmin')
def saas_cfdi_emitir(cob_id):
    from cfdi_service import emitir_cfdi_mensualidad
    out = emitir_cfdi_mensualidad(cob_id)
    return jsonify(out), (200 if out.get('success') or out.get('scf_id') else 400)


@finanzas_bp.route('/api/saas/cfdi/emitir-pendientes', methods=['POST'])
@requiere_rol('superadmin')
def saas_cfdi_emitir_pendientes():
    from cfdi_service import emitir_cfdi_mensualidades_pendientes
    return jsonify({'success': True, 'data': emitir_cfdi_mensualidades_pendientes()})


@finanzas_bp.route('/api/saas/cfdi/<int:scf_id>/<fmt>', methods=['GET'])
@requiere_rol('superadmin')
def saas_cfdi_archivo(scf_id, fmt):
    from cfdi_service import obtener_archivo_saas
    if fmt not in ('xml', 'pdf'):
        return jsonify({'success': False, 'error': 'Formato xml o pdf'}), 400
    data, nombre, err = obtener_archivo_saas(scf_id, fmt)
    if err:
        return jsonify({'success': False, 'error': err}), 404
    return _archivo(data, nombre, 'application/xml' if fmt == 'xml' else 'application/pdf')


@finanzas_bp.route('/api/billing/facturas-plataforma', methods=['GET'])
@requiere_rol(*ADMIN)
def facturas_plataforma():
    """El admin del tenant ve los CFDI que la plataforma le emitio por su mensualidad."""
    from cfdi_service import listar_cfdi_saas
    return jsonify({'success': True, 'data': listar_cfdi_saas(emp_id=_emp())})


@finanzas_bp.route('/api/billing/facturas-plataforma/<int:scf_id>/<fmt>', methods=['GET'])
@requiere_rol(*ADMIN)
def factura_plataforma_archivo(scf_id, fmt):
    from cfdi_service import obtener_archivo_saas
    if fmt not in ('xml', 'pdf'):
        return jsonify({'success': False, 'error': 'Formato xml o pdf'}), 400
    data, nombre, err = obtener_archivo_saas(scf_id, fmt, emp_id=_emp())
    if err:
        return jsonify({'success': False, 'error': err}), 404
    return _archivo(data, nombre, 'application/xml' if fmt == 'xml' else 'application/pdf')
