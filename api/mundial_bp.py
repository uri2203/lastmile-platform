# -*- coding: utf-8 -*-
"""
LAST MILE DELIVERY - Endpoints del lanzamiento mundial.

  GET  /api/paises                      (publico) paises del alta con moneda, zonas, numero fiscal...
  GET  /api/billing/precios?pais=XX     (publico) precio de cada plan en la moneda que se le cobrara
  GET  /api/legal/region?pais=XX        (publico) aviso de privacidad / terminos / cookies de la region
  GET  /api/empresa/pais                configuracion regional de la empresa (cualquier usuario)
  PUT  /api/empresa/pais                admin: zona horaria, unidades, tasa de impuesto
                                        (cambiar el pais: solo superadmin)
  GET  /api/saas/precios-moneda         superadmin: tabla de precios por moneda (con "por confirmar")
  PUT  /api/saas/precios-moneda         superadmin: confirmar o cambiar precios
  GET  /api/facturas-genericas          facturas fuera de Mexico
  POST /api/facturas-genericas          emitir
  GET  /api/facturas-genericas/<id>     detalle
  POST /api/facturas-genericas/<id>/anular
  GET  /api/facturas-genericas/<id>/html  imprimir (cualquier idioma)
  GET  /api/facturas-genericas/<id>/pdf   PDF (reportlab; ar/hi -> html para imprimir)
"""
from flask import Blueprint, request, jsonify, g, Response

from auth import requiere_rol

mundial_bp = Blueprint('mundial', __name__)

PUBLICOS = {'/api/paises', '/api/billing/precios', '/api/legal/region'}

# Region legal -> paginas. Las que no tienen texto revisado todavia apuntan a
# legal-region.html, que lo dice claro (pendiente de revision legal).
LEYES_REGION = {
    'mx': ['LFPDPPP'],
    'us': ['CCPA/CPRA', 'leyes estatales de privacidad', 'COPPA'],
    'eu': ['GDPR (RGPD)', 'ePrivacy'],
    'uk': ['UK GDPR', 'Data Protection Act 2018', 'PECR'],
    'ch': ['nFADP / nLPD'],
    'ca': ['PIPEDA', 'Ley 25 (Quebec)'],
    'br': ['LGPD'],
    'ar': ['Ley 25.326'], 'co': ['Ley 1581 de 2012'], 'cl': ['Ley 19.628 / Ley 21.719'],
    'pe': ['Ley 29733'], 'uy': ['Ley 18.331'], 'ec': ['LOPDP'], 'latam': ['ley local de datos personales'],
    'jp': ['APPI'], 'kr': ['PIPA'], 'in': ['DPDP Act 2023'], 'sg': ['PDPA'], 'hk': ['PDPO'],
    'tw': ['PDPA (Taiwan)'], 'au': ['Privacy Act 1988'], 'nz': ['Privacy Act 2020'],
    'sa': ['PDPL'], 'ae': ['PDPL (Decreto-Ley 45/2021)'], 'eg': ['Ley 151/2020'], 'qa': ['Ley 13/2016'],
    'kw': ['Regulacion de datos de CITRA'],
}
PAGINAS_REVISADAS = {
    'mx': {'privacidad': '/legal/aviso-privacidad.html', 'terminos': '/legal/terminos-condiciones.html',
           'cookies': '/legal/politica-cookies.html'},
    'us': {'privacidad': '/privacidad-eeuu.html', 'terminos': '/legal/terminos-condiciones.html',
           'cookies': '/legal/politica-cookies.html'},
}


def _emp():
    return getattr(g, 'emp_id', None)


def _err(e):
    from factura_generica import FacturaError
    if isinstance(e, FacturaError):
        body = {'success': False, 'error': e.mensaje}
        if e.code:
            body['code'] = e.code
        return jsonify(body), e.status
    raise e


# ---------------------------------------------------------------- publicos
@mundial_bp.route('/api/paises', methods=['GET'])
def paises_lista():
    from paises import PAISES, PAISES_POR_IDIOMA, resumen_publico
    from precios_mundo import moneda_cobro
    datos = []
    for cc in PAISES:
        r = resumen_publico(cc)
        r['moneda_cobro'] = moneda_cobro(cc)
        datos.append(r)
    return jsonify({'success': True, 'data': datos, 'por_idioma': PAISES_POR_IDIOMA})


@mundial_bp.route('/api/billing/precios', methods=['GET'])
def precios_por_pais():
    from paises import normalizar, POR_DEFECTO
    from precios_mundo import precios_publicos, moneda_cobro, opciones_de_pago, stripe_tax_activo
    pais = normalizar(request.args.get('pais'))
    if not pais:
        from auth import current_identity
        emp = _emp() or (current_identity() or {}).get('emp_id')
        if emp:
            from paises import pais_empresa
            pais = pais_empresa(emp)
    pais = pais or POR_DEFECTO
    return jsonify({'success': True, 'pais': pais, 'moneda': moneda_cobro(pais),
                    'impuestos_incluidos': pais == 'MX',
                    'impuestos_se_suman': pais != 'MX' and stripe_tax_activo(),
                    'planes': precios_publicos(pais), 'metodos': opciones_de_pago(pais)})


def region_legal(pais):
    from paises import datos
    return info_region(datos(pais)['region_legal'])


def info_region(region):
    from paises import REGIONES_CONSENTIMIENTO_COOKIES
    paginas = PAGINAS_REVISADAS.get(region)
    pendiente = paginas is None
    if pendiente:
        base = '/legal-region.html?r=' + region
        paginas = {'privacidad': base + '&doc=privacidad', 'terminos': base + '&doc=terminos',
                   'cookies': base + '&doc=cookies'}
    return {'region': region, 'leyes': LEYES_REGION.get(region, []), 'paginas': paginas,
            'pendiente_revision_legal': pendiente,
            'consentimiento_cookies': region in REGIONES_CONSENTIMIENTO_COOKIES}


@mundial_bp.route('/api/legal/region', methods=['GET'])
def legal_region():
    from paises import normalizar, POR_DEFECTO
    region = str(request.args.get('region') or '').strip().lower()
    if region in LEYES_REGION and not request.args.get('pais'):
        return jsonify({'success': True, 'pais': None, **info_region(region)})
    pais = normalizar(request.args.get('pais')) or POR_DEFECTO
    return jsonify({'success': True, 'pais': pais, **region_legal(pais)})


# ---------------------------------------------------------------- empresa
@mundial_bp.route('/api/empresa/pais', methods=['GET'])
def empresa_pais():
    from paises import config_empresa, resumen_publico
    from precios_mundo import moneda_cobro
    emp_id = _emp()
    if not emp_id:
        return jsonify({'success': False, 'error': 'No autorizado'}), 401
    cfg = config_empresa(emp_id)
    out = dict(cfg)
    out['moneda_cobro'] = moneda_cobro(cfg['pais'])
    out['pais_detalle'] = resumen_publico(cfg['pais'])
    out['legal'] = region_legal(cfg['pais'])
    return jsonify({'success': True, 'data': out})


@mundial_bp.route('/api/empresa/pais', methods=['PUT'])
@requiere_rol('admin', 'superadmin')
def empresa_pais_guardar():
    import paises
    from db import execute
    emp_id = _emp()
    data = request.get_json(silent=True) or {}
    if getattr(g, 'rol', '') == 'superadmin' and data.get('emp_id'):
        try:
            emp_id = int(data['emp_id'])
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'emp_id invalido'}), 400
    cfg = paises.config_empresa(emp_id)
    pais = cfg['pais']
    cambios = {}
    if data.get('pais') and paises.normalizar(data['pais']) != pais:
        if getattr(g, 'rol', '') != 'superadmin':
            return jsonify({'success': False, 'error': 'Solo el superadmin cambia el pais de una empresa'}), 403
        nuevo = paises.normalizar(data['pais'])
        if not nuevo:
            return jsonify({'success': False, 'error': 'Pais no disponible'}), 400
        pais = nuevo
        cambios['EMP_PAIS'] = pais
        cambios['EMP_MONEDA'] = paises.PAISES[pais]['moneda']
        cambios['EMP_ZONA_HORARIA'] = paises.PAISES[pais]['zonas'][0]
        cambios['EMP_UNIDADES'] = paises.PAISES[pais]['unidades']
        cambios['EMP_TASA_IMPUESTO'] = None
    if 'zona_horaria' in data:
        if data['zona_horaria'] not in paises.PAISES[pais]['zonas']:
            return jsonify({'success': False, 'error': 'Zona horaria no valida para tu pais'}), 400
        cambios['EMP_ZONA_HORARIA'] = data['zona_horaria']
    if 'unidades' in data:
        if data['unidades'] not in ('km', 'mi'):
            return jsonify({'success': False, 'error': 'Unidades no validas (km o mi)'}), 400
        cambios['EMP_UNIDADES'] = data['unidades']
    if 'tasa_impuesto' in data:
        if data['tasa_impuesto'] in (None, ''):
            cambios['EMP_TASA_IMPUESTO'] = None
        else:
            try:
                tasa = float(data['tasa_impuesto'])
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'Tasa de impuesto invalida'}), 400
            if tasa < 0 or tasa > 50:
                return jsonify({'success': False, 'error': 'Tasa de impuesto invalida'}), 400
            cambios['EMP_TASA_IMPUESTO'] = tasa
    if cambios:
        execute("UPDATE EMPRESAS SET " + ', '.join('%s=?' % c for c in cambios) + " WHERE EMP_ID=?",
                list(cambios.values()) + [emp_id])
        paises.invalidar(emp_id)
    return jsonify({'success': True, 'data': paises.config_empresa(emp_id)})


# ---------------------------------------------------------------- precios (superadmin)
@mundial_bp.route('/api/saas/precios-moneda', methods=['GET'])
@requiere_rol('superadmin')
def precios_moneda():
    from precios_mundo import tabla_precios, stripe_tax_activo
    return jsonify({'success': True, 'data': tabla_precios(), 'stripe_tax': stripe_tax_activo()})


@mundial_bp.route('/api/saas/precios-moneda', methods=['PUT'])
@requiere_rol('superadmin')
def precios_moneda_guardar():
    from precios_mundo import guardar_precio, tabla_precios
    data = request.get_json(silent=True) or {}
    filas = data.get('precios') if isinstance(data.get('precios'), list) else [data]
    try:
        for f in filas:
            guardar_precio(f.get('moneda'), f.get('plan'), f.get('precio'), f.get('confirmado', True) is not False)
    except (ValueError, TypeError) as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    return jsonify({'success': True, 'data': tabla_precios()})


# ---------------------------------------------------------------- factura generica
@mundial_bp.route('/api/facturas-genericas', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def facturas_genericas():
    from factura_generica import listar
    from paises import config_empresa, PAISES
    cfg = config_empresa(_emp())
    return jsonify({'success': True, 'data': listar(_emp()), 'pais': cfg['pais'],
                    'factura_electronica': cfg['factura_electronica'], 'impuesto': cfg['impuesto'],
                    'tasa': cfg['tasa_impuesto'], 'moneda': cfg['moneda'],
                    'aviso_fiscal': bool(PAISES[cfg['pais']].get('aviso_fiscal'))})


@mundial_bp.route('/api/facturas-genericas/pedidos', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def facturas_genericas_pedidos():
    """Envios entregados que se pueden facturar (el formulario los ofrece)."""
    from factura_generica import pedidos_facturables
    return jsonify({'success': True, 'data': pedidos_facturables(_emp())})


@mundial_bp.route('/api/facturas-genericas', methods=['POST'])
@requiere_rol('admin', 'operacion', 'superadmin')
def factura_generica_emitir():
    from factura_generica import emitir, FacturaError
    try:
        fac = emitir(_emp(), request.get_json(silent=True) or {}, getattr(g, 'usuario', ''))
    except FacturaError as e:
        return _err(e)
    out = {'success': True, 'data': fac}
    if not fac['valida_fiscal']:
        out['message'] = ('Este pais exige factura electronica: el documento es un comprobante interno; '
                          'emite la factura fiscal con tu sistema local')
    return jsonify(out), 201


@mundial_bp.route('/api/facturas-genericas/<int:fg_id>', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def factura_generica_ver(fg_id):
    from factura_generica import obtener
    fac = obtener(_emp(), fg_id)
    if not fac:
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    return jsonify({'success': True, 'data': fac})


@mundial_bp.route('/api/facturas-genericas/<int:fg_id>/anular', methods=['POST'])
@requiere_rol('admin', 'superadmin')
def factura_generica_anular(fg_id):
    from factura_generica import anular, FacturaError
    try:
        fac = anular(_emp(), fg_id, (request.get_json(silent=True) or {}).get('motivo'))
    except FacturaError as e:
        return _err(e)
    return jsonify({'success': True, 'data': fac, 'message': 'Factura anulada'})


@mundial_bp.route('/api/facturas-genericas/<int:fg_id>/html', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def factura_generica_html(fg_id):
    from factura_generica import obtener, html
    fac = obtener(_emp(), fg_id)
    if not fac:
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    return Response(html(fac, request.args.get('lang')), mimetype='text/html')


@mundial_bp.route('/api/facturas-genericas/<int:fg_id>/pdf', methods=['GET'])
@requiere_rol('admin', 'operacion', 'superadmin')
def factura_generica_pdf(fg_id):
    from factura_generica import obtener, html, pdf
    fac = obtener(_emp(), fg_id)
    if not fac:
        return jsonify({'success': False, 'error': 'Factura no encontrada'}), 404
    contenido = pdf(fac, request.args.get('lang'))
    if contenido is None:
        # Arabe e hindi: el navegador arma el PDF desde la version para imprimir.
        return Response(html(fac, request.args.get('lang')), mimetype='text/html')
    return Response(contenido, mimetype='application/pdf',
                    headers={'Content-Disposition': 'inline; filename="%s.pdf"' % fac['folio']})
