"""
LAST MILE DELIVERY - CFDI 4.0 (FacturAPI v2)

- Timbrado real contra FacturAPI v2 (POST /v2/invoices) con la llave del tenant
  (TENANT_FISCAL_CONFIG, pais MX) o, si no hay, la global FACTURAPI_API_KEY.
- Descarga y guarda XML (en la fila) y PDF (storage privado) de cada factura.
- Cancelacion con el id interno de FacturAPI y motivo SAT 01..04.
- Sin llave: modo PRUEBA. Se actualiza la MISMA fila, se marca FAC_MODO='PRUEBA'
  y todo lo que sale (respuesta, XML, PDF, panel) dice que no tiene validez fiscal.
- CFDI de la mensualidad SaaS (emisor = operadora de la plataforma,
  PLATFORM_FACTURAPI_API_KEY; receptor = datos fiscales del tenant).
- Datos fiscales REALES (#43): emisor desde CFDI_EMPRESA_FISCAL (sin regimen o
  CP del emisor no se factura), receptor desde lo capturado o CLIENTES_LM
  (CLI_REGIMEN_FISCAL, CLI_CP, CLI_USO_CFDI) y forma/metodo de pago desde el
  pedido (sat_catalogos.datos_pago: sin pagar -> PPD/99; forma desconocida ->
  se avisa, no se adivina).
"""

import os
import re
import io
import json
import uuid as uuid_mod
import logging
from datetime import datetime
from xml.sax.saxutils import quoteattr

import requests

from db import query, execute
from finanzas_schema import ensure_finanzas_schema

logger = logging.getLogger('lastmile.cfdi')

FACTURAPI_BASE = 'https://www.facturapi.io/v2'

# ClaveProdServ 78102203 = Servicios de envio, recogida o entrega de correo/paqueteria
# ClaveUnidad E48 = Unidad de servicio. Ambas configurables por tenant.
DEFAULT_PRODUCT_KEY = '78102203'
DEFAULT_UNIT_KEY = 'E48'
DEFAULT_DESCRIPCION = 'Servicio de envio y entrega de ultima milla'

# SaaS: 81112106 = Proveedores de servicios de aplicacion (software como servicio).
PLATFORM_PRODUCT_KEY_DEFAULT = '81112106'

RFC_PUBLICO_GENERAL = 'XAXX010101000'
RFC_EXTRANJERO = 'XEXX010101000'
# Variante mal escrita que usaba el codigo anterior: se normaliza a la correcta.
RFC_GENERICOS_ALIAS = {'XAXX010101010': RFC_PUBLICO_GENERAL, 'XEXX010101010': RFC_EXTRANJERO}

RFC_RE = re.compile(r'^[A-Z&\u00d1]{3,4}\d{6}[A-Z0-9]{3}$')
CP_RE = re.compile(r'^\d{5}$')
USO_RE = re.compile(r'^(G0[1-3]|I0[1-8]|D(0[1-9]|10)|S01|CP01|CN01)$')
REGIMENES = {'601', '603', '605', '606', '607', '608', '610', '611', '612', '614', '615',
             '616', '620', '621', '622', '623', '624', '625', '626'}
FORMAS_PAGO = {'01', '02', '03', '04', '05', '06', '08', '12', '13', '14', '15', '17',
               '23', '24', '25', '26', '27', '28', '29', '30', '31', '99'}
TASAS_IVA = (0.0, 0.08, 0.16)

MOTIVOS_CANCELACION = {
    '01': 'Comprobante emitido con errores con relacion',
    '02': 'Comprobante emitido con errores sin relacion',
    '03': 'No se llevo a cabo la operacion',
    '04': 'Operacion nominativa relacionada en una factura global',
}

# Forma y metodo de pago de un pedido: sat_catalogos.datos_pago (fuente unica).


class FacturapiError(Exception):
    def __init__(self, message, status=None, timeout=False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.timeout = timeout


def _ahora():
    return datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')


def _r2(x):
    return round(float(x) + 0.0, 2)


# ========================================
# CLIENTE FACTURAPI v2
# ========================================
class FacturapiClient:
    def __init__(self, api_key, base_url=None, timeout=30):
        self.api_key = api_key or ''
        self.base_url = (base_url or FACTURAPI_BASE).rstrip('/')
        self.timeout = timeout

    @property
    def mode(self):
        """sk_test_ timbra con certificados de prueba (sin validez fiscal)."""
        return 'SANDBOX' if self.api_key.startswith('sk_test') else 'PRODUCCION'

    def _request(self, method, path, **kw):
        headers = {'Authorization': f'Bearer {self.api_key}'}
        if 'json' in kw:
            headers['Content-Type'] = 'application/json'
        timeout = kw.pop('timeout', self.timeout)
        try:
            return requests.request(method, f'{self.base_url}{path}', headers=headers, timeout=timeout, **kw)
        except requests.exceptions.Timeout:
            raise FacturapiError('FacturAPI no respondio a tiempo', timeout=True)
        except requests.exceptions.RequestException as e:
            logger.error(f'[CFDI] Error de red con FacturAPI: {e}')
            raise FacturapiError('No se pudo conectar con FacturAPI')

    @staticmethod
    def _error(resp):
        msg = ''
        try:
            msg = (resp.json() or {}).get('message') or ''
        except Exception:
            msg = (getattr(resp, 'text', '') or '')[:200]
        return FacturapiError(msg or f'FacturAPI respondio HTTP {resp.status_code}', status=resp.status_code)

    def _json(self, method, path, **kw):
        resp = self._request(method, path, **kw)
        if resp.status_code not in (200, 201):
            raise self._error(resp)
        return resp.json()

    def create_invoice(self, payload):
        return self._json('POST', '/invoices', json=payload)

    def get_invoice(self, invoice_id):
        return self._json('GET', f'/invoices/{invoice_id}')

    def download_xml(self, invoice_id):
        resp = self._request('GET', f'/invoices/{invoice_id}/xml')
        if resp.status_code != 200:
            raise self._error(resp)
        content = resp.content
        return content.decode('utf-8', errors='replace') if isinstance(content, bytes) else str(content)

    def download_pdf(self, invoice_id):
        resp = self._request('GET', f'/invoices/{invoice_id}/pdf')
        if resp.status_code != 200:
            raise self._error(resp)
        return resp.content

    def cancel_invoice(self, invoice_id, motive, substitution=None):
        params = {'motive': motive}
        if substitution:
            params['substitution'] = substitution
        return self._json('DELETE', f'/invoices/{invoice_id}', params=params)

    def verify(self):
        """Llamada real de verificacion de la llave. Devuelve la verdad."""
        try:
            resp = self._request('GET', '/organizations/me', timeout=15)
            if resp.status_code in (404, 405):
                # Llaves de organizacion sin ese recurso: listar 1 factura tambien autentica.
                resp = self._request('GET', '/invoices', params={'limit': 1}, timeout=15)
        except FacturapiError as e:
            return {'success': False, 'mode': self.mode, 'message': e.message}
        if resp.status_code == 200:
            nombre = None
            try:
                data = resp.json() or {}
                legal = data.get('legal') or {}
                nombre = legal.get('legal_name') or legal.get('name') or data.get('name')
            except Exception:
                pass
            return {'success': True, 'mode': self.mode, 'organizacion': nombre,
                    'message': 'Conexion con FacturAPI verificada'}
        if resp.status_code in (401, 403):
            return {'success': False, 'mode': self.mode, 'message': 'FacturAPI rechazo la llave (no autorizada)'}
        return {'success': False, 'mode': self.mode, 'message': f'FacturAPI respondio HTTP {resp.status_code}'}


# ========================================
# CONFIGURACION POR TENANT
# ========================================
def tenant_api_key(emp_id):
    """Llave de FacturAPI del tenant (TENANT_FISCAL_CONFIG MX); si no, la global."""
    try:
        rows = query("SELECT TFC_API_KEY, TFC_COUNTRY_CODE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
        if rows and (rows[0].get('TFC_COUNTRY_CODE') or 'MX') == 'MX':
            # La llave va cifrada en la base (field_crypto, #45): se descifra aqui.
            from field_crypto import decrypt
            llave = (decrypt(rows[0].get('TFC_API_KEY')) or '').strip()
            if llave:
                return llave
    except Exception:
        pass
    return os.environ.get('FACTURAPI_API_KEY', '').strip()


def get_client(emp_id):
    # Empresa de prueba (datos_prueba.py): nunca timbra ante el SAT; sus
    # facturas salen en modo PRUEBA, sin validez fiscal y sin gastar folios.
    try:
        from datos_prueba import es_prueba
        if es_prueba(emp_id):
            return None
    except Exception:
        pass
    key = tenant_api_key(emp_id)
    return FacturapiClient(key) if key else None


def emisor_config(emp_id):
    cfg = {'rfc': '', 'razon': '', 'regimen': '', 'cp': '', 'email': '',
           'product_key': DEFAULT_PRODUCT_KEY, 'unit_key': DEFAULT_UNIT_KEY,
           'descripcion': DEFAULT_DESCRIPCION}
    try:
        rows = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])
        if rows:
            r = rows[0]
            cfg.update({
                'rfc': (r.get('FISC_RFC') or '').strip().upper(),
                'razon': r.get('FISC_RAZON_SOCIAL') or '',
                'regimen': (r.get('FISC_REGIMEN_FISCAL') or '').strip(),
                'cp': (r.get('FISC_CODIGO_POSTAL') or '').strip(),
                'email': r.get('FISC_EMAIL') or '',
                'product_key': (r.get('FISC_CLAVE_PROD_SERV') or '').strip() or DEFAULT_PRODUCT_KEY,
                'unit_key': (r.get('FISC_CLAVE_UNIDAD') or '').strip() or DEFAULT_UNIT_KEY,
                'descripcion': (r.get('FISC_DESCRIPCION_SERVICIO') or '').strip() or DEFAULT_DESCRIPCION,
            })
    except Exception:
        pass
    return cfg


# ========================================
# CALCULOS Y VALIDACIONES
# ========================================
def normalizar_rfc(rfc):
    rfc = (rfc or '').strip().upper().replace(' ', '').replace('-', '')
    if not rfc:
        return RFC_PUBLICO_GENERAL
    return RFC_GENERICOS_ALIAS.get(rfc, rfc)


def es_rfc_generico(rfc):
    return rfc in (RFC_PUBLICO_GENERAL, RFC_EXTRANJERO)


def calcular_conceptos(conceptos, iva_incluido, defaults):
    """Normaliza conceptos y calcula subtotal/IVA/total EN EL SERVIDOR.
    Devuelve (conceptos, subtotal, iva, total). Lanza ValueError si algo no cuadra."""
    if not conceptos or not isinstance(conceptos, list):
        raise ValueError('La factura necesita al menos un concepto')
    salida = []
    subtotal = iva = 0.0
    for i, c in enumerate(conceptos, 1):
        if not isinstance(c, dict):
            raise ValueError(f'Concepto {i} invalido')
        desc = str(c.get('descripcion') or c.get('description') or '').strip()
        if not desc:
            raise ValueError(f'Concepto {i}: falta la descripcion')
        try:
            cantidad = float(c.get('cantidad', 1) or 0)
            precio = float(c.get('precioUnitario', c.get('precio_unitario', c.get('precio', 0))) or 0)
            tasa = float(c.get('tasaIva', c.get('tasa_iva', 0.16)))
        except (TypeError, ValueError):
            raise ValueError(f'Concepto {i}: cantidad, precio o tasa no numericos')
        if cantidad <= 0:
            raise ValueError(f'Concepto {i}: la cantidad debe ser mayor a 0')
        if precio <= 0:
            raise ValueError(f'Concepto {i}: el precio debe ser mayor a 0')
        if tasa > 1:
            tasa = tasa / 100.0
        tasa = round(tasa, 2)
        if tasa not in TASAS_IVA:
            raise ValueError(f'Concepto {i}: tasa de IVA no permitida ({tasa})')
        importe = cantidad * precio
        if iva_incluido:
            base = importe / (1 + tasa)
            imp_iva = importe - base
        else:
            base = importe
            imp_iva = importe * tasa
        subtotal += base
        iva += imp_iva
        salida.append({
            'descripcion': desc[:1000],
            'cantidad': cantidad,
            'precio_unitario': round(precio, 6),
            'clave_prod_serv': str(c.get('claveProdServ') or c.get('clave_prod_serv') or defaults['product_key']).strip(),
            'clave_unidad': str(c.get('claveUnidad') or c.get('clave_unidad') or defaults['unit_key']).strip().upper(),
            'tasa_iva': tasa,
            'importe': _r2(base + imp_iva),
        })
    subtotal, iva = _r2(subtotal), _r2(iva)
    return salida, subtotal, iva, _r2(subtotal + iva)


def construir_customer(fac, emisor):
    """Receptor del CFDI con las llaves que pide FacturAPI v2."""
    rfc = normalizar_rfc(fac.get('FAC_RECEPTOR_RFC'))
    nombre = (fac.get('FAC_RECEPTOR_RAZON') or '').strip()
    email = (fac.get('FAC_RECEPTOR_EMAIL') or '').strip() or None
    if es_rfc_generico(rfc):
        # Publico en general / extranjero: regimen 616, uso S01 y el CP del emisor.
        cp = emisor.get('cp') or (fac.get('FAC_RECEPTOR_CP') or '').strip()
        customer = {'legal_name': nombre or 'PUBLICO EN GENERAL', 'tax_id': rfc, 'tax_system': '616',
                    'address': {'zip': cp}}
        uso = 'S01'
    else:
        customer = {'legal_name': nombre, 'tax_id': rfc,
                    'tax_system': (fac.get('FAC_RECEPTOR_REGIMEN') or '').strip(),
                    'address': {'zip': (fac.get('FAC_RECEPTOR_CP') or '').strip()}}
        uso = (fac.get('FAC_RECEPTOR_USO_CFDI') or 'G03').strip().upper()
    if email:
        customer['email'] = email
    return customer, uso


def validar_receptor(rfc, nombre, regimen, cp, uso, emisor_cp=''):
    rfc = normalizar_rfc(rfc)
    if es_rfc_generico(rfc):
        if not CP_RE.match(emisor_cp or cp or ''):
            return 'Para publico en general se usa el CP del emisor: captura tu codigo postal fiscal en Datos fiscales'
        return None
    if not RFC_RE.match(rfc):
        return 'RFC del receptor invalido'
    if not (nombre or '').strip():
        return 'Falta la razon social del receptor (tal como aparece en su constancia)'
    if regimen not in REGIMENES:
        return 'Regimen fiscal del receptor invalido'
    if regimen == '616':
        return 'El regimen 616 solo aplica a RFC generico (publico en general)'
    if not CP_RE.match(cp or ''):
        return 'Codigo postal fiscal del receptor invalido (5 digitos)'
    if not USO_RE.match(uso or ''):
        return 'Uso de CFDI invalido'
    # Regimen acorde al tipo de persona del RFC y uso de CFDI permitido (sat_catalogos, #43).
    from sat_catalogos import DatoFiscalFaltante, valida_regimen, valida_uso_cfdi
    try:
        valida_regimen(regimen, rfc, 'regimen fiscal del receptor')
        valida_uso_cfdi(uso, regimen)
    except DatoFiscalFaltante as e:
        return str(e)
    return None


def validar_emisor(emp_id):
    """Datos fiscales del emisor que el SAT exige (RFC, regimen y CP de
    CFDI_EMPRESA_FISCAL). Devuelve el mensaje de lo que falta o None.
    Antes se timbraba con regimen 601 y CP 06600 inventados."""
    from sat_catalogos import DatoFiscalFaltante, datos_emisor
    try:
        fiscal = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])
        empresa = query("SELECT * FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    except Exception:
        fiscal, empresa = [], []
    try:
        datos_emisor(fiscal[0] if fiscal else {}, empresa[0] if empresa else {})
    except DatoFiscalFaltante as e:
        return str(e)
    return None


def construir_payload_traslado(fac, emisor):
    """CFDI de Traslado (tipo T) con el complemento Carta Porte.

    Va en ceros a proposito: lo que ampara es la posesion legal de la mercancia
    durante el viaje, no un cobro. Por eso no lleva forma ni metodo de pago ni
    uso de CFDI, y los conceptos van con precio 0 y sin impuestos.
    """
    customer, _ = construir_customer(fac, emisor)
    conceptos = json.loads(fac.get('FAC_CONCEPTOS') or '[]')
    items = [{
        'quantity': c.get('cantidad') or 1,
        'product': {
            'description': c['descripcion'],
            'product_key': c.get('clave_prod_serv') or emisor['product_key'],
            'unit_key': c.get('clave_unidad') or emisor['unit_key'],
            'price': 0,
            'taxes': [],
        }
    } for c in conceptos]
    payload = {'type': 'T', 'customer': customer, 'items': items}
    try:
        payload['folio_number'] = int(fac.get('FAC_FOLIO'))
    except (TypeError, ValueError):
        pass
    if fac.get('FAC_SERIE'):
        payload['series'] = fac['FAC_SERIE']
    complemento = fac.get('FAC_COMPLEMENTO')
    if complemento:
        payload['complements'] = [json.loads(complemento) if isinstance(complemento, str) else complemento]
    return payload


def construir_payload(fac, emisor):
    if (fac.get('FAC_TIPO') or 'I') == 'T':
        return construir_payload_traslado(fac, emisor)
    if (fac.get('FAC_TIPO') or 'I') == 'P':
        # CFDI de pago (reintento de un complemento que quedo pendiente).
        from complemento_pago import construir_payload_pago
        return construir_payload_pago(fac, emisor)
    customer, uso = construir_customer(fac, emisor)
    conceptos = json.loads(fac.get('FAC_CONCEPTOS') or '[]')
    iva_incluido = (fac.get('FAC_IVA_INCLUIDO') or 'S') == 'S'
    items = []
    for c in conceptos:
        items.append({
            'quantity': c['cantidad'],
            'product': {
                'description': c['descripcion'],
                'product_key': c.get('clave_prod_serv') or emisor['product_key'],
                'unit_key': c.get('clave_unidad') or emisor['unit_key'],
                'price': c['precio_unitario'],
                'tax_included': iva_incluido,
                'taxes': [{'type': 'IVA', 'rate': c.get('tasa_iva', 0.16)}],
            }
        })
    payload = {
        'customer': customer,
        'items': items,
        'payment_form': fac.get('FAC_FORMA_PAGO') or '01',
        'payment_method': fac.get('FAC_METODO_PAGO') or 'PUE',
        'use': uso,
    }
    try:
        payload['folio_number'] = int(fac.get('FAC_FOLIO'))
    except (TypeError, ValueError):
        pass
    if fac.get('FAC_SERIE'):
        payload['series'] = fac['FAC_SERIE']
    if customer['tax_id'] == RFC_PUBLICO_GENERAL and customer['legal_name'].upper() == 'PUBLICO EN GENERAL':
        hoy = datetime.utcnow()
        payload['global'] = {'periodicity': 'month', 'months': f'{hoy.month:02d}', 'year': hoy.year}
    return payload


# ========================================
# ARTEFACTOS DE PRUEBA (sin PAC)
# ========================================
def xml_prueba(fac):
    if (fac.get('FAC_TIPO') or 'I') == 'P':
        from complemento_pago import xml_prueba_pago
        return xml_prueba_pago(fac)
    conceptos = json.loads(fac.get('FAC_CONCEPTOS') or '[]')
    partes = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!-- FACTURA DE PRUEBA: generada sin PAC, NO fue timbrada ante el SAT. SIN VALIDEZ FISCAL. -->',
        '<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Version="4.0" TipoDeComprobante="I"'
        f' Serie={quoteattr(str(fac.get("FAC_SERIE") or ""))} Folio={quoteattr(str(fac.get("FAC_FOLIO") or ""))}'
        f' SubTotal="{float(fac.get("FAC_SUBTOTAL") or 0):.2f}" Total="{float(fac.get("FAC_TOTAL") or 0):.2f}"'
        f' Moneda="MXN" FormaPago={quoteattr(str(fac.get("FAC_FORMA_PAGO") or ""))}'
        f' MetodoPago={quoteattr(str(fac.get("FAC_METODO_PAGO") or ""))}>',
        f'  <cfdi:Receptor Rfc={quoteattr(str(fac.get("FAC_RECEPTOR_RFC") or ""))}'
        f' Nombre={quoteattr(str(fac.get("FAC_RECEPTOR_RAZON") or ""))}/>',
        '  <cfdi:Conceptos>',
    ]
    for c in conceptos:
        partes.append(f'    <cfdi:Concepto ClaveProdServ={quoteattr(str(c.get("clave_prod_serv", "")))}'
                      f' ClaveUnidad={quoteattr(str(c.get("clave_unidad", "")))} Cantidad="{c["cantidad"]}"'
                      f' Descripcion={quoteattr(c["descripcion"])} ValorUnitario="{c["precio_unitario"]}"'
                      f' Importe="{float(c["importe"]):.2f}"/>')
    partes += ['  </cfdi:Conceptos>',
               f'  <!-- UUID SIMULADO (PRUEBA): {fac.get("FAC_UUID") or ""} -->',
               '</cfdi:Comprobante>', '']
    return '\n'.join(partes)


def pdf_prueba(fac, titulo='FACTURA DE PRUEBA'):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    w, h = letter
    c.setFont('Helvetica-Bold', 18)
    c.setFillColorRGB(0.8, 0.1, 0.1)
    c.drawString(40, h - 60, f'{titulo} - SIN VALIDEZ FISCAL')
    c.setFont('Helvetica', 10)
    c.drawString(40, h - 78, 'Generada en modo prueba: no fue timbrada ante el SAT por un PAC.')
    c.setFillColorRGB(0, 0, 0)
    y = h - 110
    lineas = [
        f'Serie-Folio: {fac.get("FAC_SERIE") or ""}-{fac.get("FAC_FOLIO") or ""}',
        f'UUID simulado: {fac.get("FAC_UUID") or ""}',
        f'Receptor: {fac.get("FAC_RECEPTOR_RAZON") or ""}  RFC: {fac.get("FAC_RECEPTOR_RFC") or ""}',
        f'Forma de pago: {fac.get("FAC_FORMA_PAGO") or ""}  Metodo: {fac.get("FAC_METODO_PAGO") or ""}',
    ]
    for ln in lineas:
        c.drawString(40, y, ln[:110])
        y -= 16
    y -= 8
    for con in json.loads(fac.get('FAC_CONCEPTOS') or '[]'):
        c.drawString(40, y, f'{con["cantidad"]} x {con["descripcion"][:70]}  ${float(con["importe"]):,.2f}')
        y -= 14
    y -= 10
    c.drawString(40, y, f'Subtotal: ${float(fac.get("FAC_SUBTOTAL") or 0):,.2f}   '
                        f'IVA: ${float(fac.get("FAC_TOTAL_IVA") or 0):,.2f}   '
                        f'Total: ${float(fac.get("FAC_TOTAL") or 0):,.2f} MXN')
    c.saveState()
    c.setFont('Helvetica-Bold', 60)
    c.setFillColorRGB(0.85, 0.85, 0.85)
    c.translate(w / 2, h / 2)
    c.rotate(35)
    c.drawCentredString(0, 0, 'PRUEBA')
    c.restoreState()
    c.showPage()
    c.save()
    return buf.getvalue()


# ========================================
# SERVICIO DE FACTURACION DEL TENANT
# ========================================
def _factura(emp_id, fac_id):
    rows = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=? AND EMP_ID=?", [fac_id, emp_id])
    return rows[0] if rows else None


def _log_timbrado(fac_id, pac, request_obj, response_obj, codigo, mensaje, exitoso):
    try:
        execute("INSERT INTO CFDI_TIMBRADO_LOG (FAC_ID, TIM_PAC, TIM_REQUEST, TIM_RESPONSE, TIM_CODIGO_RESPUESTA, "
                "TIM_MENSAJE, TIM_EXITOSO) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [fac_id, pac, json.dumps(request_obj, ensure_ascii=False)[:4000] if request_obj is not None else None,
                 json.dumps(response_obj, ensure_ascii=False, default=str)[:4000] if response_obj is not None else None,
                 str(codigo) if codigo is not None else None, (mensaje or '')[:500], 'S' if exitoso else 'N'])
    except Exception as e:
        logger.warning(f'[CFDI] log de timbrado omitido: {e}')


SERIE_INICIAL = 'A'


def asegurar_serie_inicial(emp_id):
    """Deja a la empresa lista para facturar sin pasos extra.

    Una empresa nueva no tenia ninguna serie y su primera factura respondia
    "No hay folios disponibles" hasta que alguien la daba de alta a mano. Si la
    empresa no tiene NINGUNA serie (ni activa ni inactiva) se crea la serie A,
    activa, desde el folio siguiente al mayor ya emitido en esa serie (1 si no
    hay ninguno), con la misma proteccion del alta manual: nunca por debajo de
    un folio ya usado. Si la empresa desactivo sus series a proposito, no se
    toca nada. Devuelve True si creo la serie.
    """
    try:
        if query("SELECT FOL_ID FROM CFDI_FOLIOS WHERE EMP_ID=? LIMIT 1", [emp_id]):
            return False
        mayor = 0
        for fila in query("SELECT FAC_FOLIO FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_SERIE=?",
                          [emp_id, SERIE_INICIAL]):
            try:
                mayor = max(mayor, int(str(fila.get('FAC_FOLIO') or '').strip()))
            except (TypeError, ValueError):
                continue
        execute("INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) "
                "VALUES (?,?,?,?,'ACTIVO')", [emp_id, SERIE_INICIAL, mayor + 1, 100000 + mayor])
        # Dos timbrados simultaneos de una empresa nueva podrian crear dos
        # series A: se queda la primera y la otra se borra.
        filas = query("SELECT FOL_ID FROM CFDI_FOLIOS WHERE EMP_ID=? AND FOL_SERIE=? ORDER BY FOL_ID",
                      [emp_id, SERIE_INICIAL])
        for extra in filas[1:]:
            execute("DELETE FROM CFDI_FOLIOS WHERE FOL_ID=?", [extra['FOL_ID']])
        logger.info(f'[CFDI] serie {SERIE_INICIAL} creada para emp {emp_id} desde el folio {mayor + 1}')
        return True
    except Exception as e:
        logger.warning(f'[CFDI] no se pudo crear la serie inicial de emp {emp_id}: {e}')
        return False


def _asignar_folio(emp_id):
    asegurar_serie_inicial(emp_id)
    for _ in range(5):
        rows = query("SELECT FOL_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL FROM CFDI_FOLIOS "
                     "WHERE EMP_ID=? AND FOL_ESTATUS='ACTIVO' ORDER BY FOL_ID LIMIT 1", [emp_id])
        if not rows:
            return None, None, 'No hay folios disponibles: da de alta una serie activa'
        r = rows[0]
        sig = int(r.get('FOL_SIGUIENTE') or 1)
        fin = r.get('FOL_FINAL')
        if fin and sig > int(fin):
            return None, None, f'La serie {r["FOL_SERIE"]} llego a su folio final ({fin})'
        if execute("UPDATE CFDI_FOLIOS SET FOL_SIGUIENTE=? WHERE FOL_ID=? AND FOL_SIGUIENTE=?",
                   [sig + 1, r['FOL_ID'], sig]) == 1:
            return r['FOL_SERIE'], sig, None
    return None, None, 'No se pudo reservar folio, intenta de nuevo'


class CFDIService:
    """Facturacion CFDI 4.0 de los tenants (sus clientes finales)."""

    # ---------- estado ----------
    def get_status(self, emp_id):
        client = get_client(emp_id)
        if not client:
            return {'configured': False, 'mode': 'mock',
                    'message': 'Sin llave de FacturAPI: las facturas se generan en modo PRUEBA, sin validez fiscal'}
        v = client.verify()
        return {'configured': True, 'mode': 'test' if client.mode == 'SANDBOX' else 'production',
                'ok': v['success'], 'organizacion': v.get('organizacion'), 'message': v['message']}

    # ---------- alta ----------
    def crear_factura(self, emp_id, data):
        """Captura una factura PENDIENTE con totales calculados en el servidor.
        Devuelve (respuesta, http_status)."""
        ensure_finanzas_schema()
        data = data or {}
        emisor = emisor_config(emp_id)
        ped = None
        ped_id = data.get('pedId') or data.get('ped_id')
        if ped_id:
            try:
                ped_id = int(ped_id)
            except (TypeError, ValueError):
                return {'success': False, 'error': 'pedId invalido'}, 400
            rows = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
            if not rows:
                return {'success': False, 'error': 'Pedido no encontrado'}, 404
            ped = rows[0]
            if not data.get('permitirDuplicado'):
                dup = query("SELECT FAC_ID, FAC_SERIE, FAC_FOLIO, FAC_ESTATUS FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=? "
                            "AND FAC_ESTATUS IN ('PENDIENTE','TIMBRADA','CANCELACION_PENDIENTE','POR_CONFIRMAR')", [emp_id, ped_id])
                if dup:
                    d = dup[0]
                    return {'success': False, 'fac_id': d['FAC_ID'],
                            'error': f'El pedido ya tiene la factura {d["FAC_SERIE"]}-{d["FAC_FOLIO"]} ({d["FAC_ESTATUS"]})'}, 409
            try:
                importe = float(ped.get('PED_COSTO_TOTAL') or 0)
            except (TypeError, ValueError):
                importe = 0.0
            if importe <= 0 and not data.get('conceptos'):
                return {'success': False, 'error': 'El pedido no tiene importe que facturar'}, 400

        # Receptor: lo capturado manda; si viene de pedido, se completa con el cliente del catalogo.
        cli = {}
        if ped and ped.get('CLI_ID'):
            r = query("SELECT * FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [ped['CLI_ID'], emp_id])
            cli = r[0] if r else {}
        rfc = normalizar_rfc(data.get('receptorRfc') or cli.get('CLI_RFC'))
        nombre = (data.get('receptorRazon') or cli.get('CLI_RAZON_SOCIAL')
                  or (ped or {}).get('PED_CLIENTE_NOMBRE') or '').strip()
        email = (data.get('receptorEmail') or cli.get('CLI_EMAIL') or (ped or {}).get('PED_CLIENTE_EMAIL') or '').strip()
        if es_rfc_generico(rfc):
            regimen, uso, cp = '616', 'S01', emisor['cp'] or str(data.get('receptorCp') or '').strip()
            nombre = nombre or 'PUBLICO EN GENERAL'
        else:
            regimen = str(data.get('receptorRegimen') or cli.get('CLI_REGIMEN_FISCAL') or '').strip()
            uso = str(data.get('receptorUsoCfdi') or cli.get('CLI_USO_CFDI') or 'G03').strip().upper()
            cp = str(data.get('receptorCp') or cli.get('CLI_CP') or '').strip()
        err = validar_receptor(rfc, nombre, regimen, cp, uso, emisor['cp'])
        if err:
            return {'success': False, 'error': err, 'dato_faltante': True}, 400
        err = validar_emisor(emp_id)
        if err:
            return {'success': False, 'error': err, 'dato_faltante': True}, 400

        metodo = str(data.get('metodoPago') or '').strip().upper()
        forma = str(data.get('formaPago') or '').strip()
        if ped and not forma and not metodo:
            # Factura de un pedido: forma y metodo REALES del pedido (#43). Sin pagar
            # -> PPD con forma 99; pagado -> PUE con su forma; forma desconocida -> se avisa.
            from sat_catalogos import DatoFiscalFaltante, datos_pago
            try:
                pago = datos_pago(ped)
            except DatoFiscalFaltante as e:
                return {'success': False, 'error': str(e), 'dato_faltante': True}, 400
            forma, metodo = pago['forma_pago'], pago['metodo_pago']
        elif ped and not metodo:
            # Forma elegida a mano pero metodo "segun el pedido": un pedido sin
            # pagar es PPD (y la forma pasa a 99 abajo), no PUE por defecto.
            from sat_catalogos import DatoFiscalFaltante, datos_pago
            try:
                metodo = datos_pago(ped)['metodo_pago']
            except DatoFiscalFaltante:
                metodo = 'PUE'   # datos_pago solo se queja de pedidos ya pagados
        metodo = metodo or 'PUE'
        if metodo not in ('PUE', 'PPD'):
            return {'success': False, 'error': 'Metodo de pago invalido (PUE o PPD)'}, 400
        if not forma:
            if ped:
                from sat_catalogos import forma_pago_sat
                forma = forma_pago_sat(ped.get('PED_FORMA_PAGO')) or ''
                if not forma and metodo == 'PUE':
                    return {'success': False, 'dato_faltante': True,
                            'error': 'No se reconoce la forma de pago "%s" del pedido; elige una del catalogo del SAT.'
                            % (ped.get('PED_FORMA_PAGO') or 'vacia')}, 400
            else:
                forma = '03'
        if metodo == 'PPD':
            forma = '99'  # SAT: con PPD la forma de pago es "Por definir"
        elif forma == '99':
            return {'success': False, 'error': 'La forma de pago 99 (Por definir) solo se puede usar en facturas PPD'}, 400
        if forma not in FORMAS_PAGO:
            return {'success': False, 'error': 'Forma de pago invalida (catalogo SAT c_FormaPago)'}, 400

        conceptos = data.get('conceptos')
        if ped and not conceptos:
            num = ped.get('PED_NUMERO') or ped.get('PED_ID')
            conceptos = [{'descripcion': f'{emisor["descripcion"]} - pedido {num}', 'cantidad': 1,
                          'precioUnitario': float(ped.get('PED_COSTO_TOTAL') or 0)}]
            iva_incluido = data.get('ivaIncluido', True)
        else:
            iva_incluido = data.get('ivaIncluido', False)
        iva_incluido = iva_incluido in (True, 'S', 's', 'true', 1, '1')
        try:
            conceptos, subtotal, iva, total = calcular_conceptos(conceptos, iva_incluido, emisor)
        except ValueError as e:
            return {'success': False, 'error': str(e)}, 400

        serie, folio, ferr = _asignar_folio(emp_id)
        if ferr:
            return {'success': False, 'error': ferr}, 400
        execute('''INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_FORMA_PAGO, FAC_METODO_PAGO,
            FAC_SUBTOTAL, FAC_TOTAL_IVA, FAC_TOTAL, FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON,
            FAC_RECEPTOR_REGIMEN, FAC_RECEPTOR_CP, FAC_RECEPTOR_USO_CFDI, FAC_RECEPTOR_EMAIL, FAC_PED_ID,
            FAC_ESTATUS, FAC_CONCEPTOS, FAC_IVA_INCLUIDO, FAC_NOTAS)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDIENTE', ?, ?, ?)''',
                [emp_id, serie, str(folio), forma, metodo, subtotal, iva, total, rfc, nombre,
                 regimen, cp, uso, email, ped_id or None, json.dumps(conceptos, ensure_ascii=False),
                 'S' if iva_incluido else 'N', (data.get('notas') or '')[:500] or None])
        row = query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_SERIE=? AND FAC_FOLIO=? ORDER BY FAC_ID DESC LIMIT 1",
                    [emp_id, serie, str(folio)])
        return {'success': True, 'message': f'Factura {serie}-{folio} creada', 'fac_id': row[0]['FAC_ID'] if row else None,
                'serie': serie, 'folio': folio, 'subtotal': subtotal, 'iva': iva, 'total': total}, 200

    # ---------- traslado con Carta Porte ----------
    def crear_traslado(self, emp_id, data):
        """CFDI de Traslado con complemento Carta Porte 3.1, a partir de un pedido.

        Valida TODO antes de guardar: si falta un dato del SAT se devuelve el
        texto que dice donde capturarlo, en vez de dejar que el PAC lo rechace.
        """
        from carta_porte import DatoCartaPorteFaltante, construir, resumen
        ensure_finanzas_schema()
        data = data or {}
        err = validar_emisor(emp_id)
        if err:
            return {'success': False, 'error': err, 'dato_faltante': True}, 400

        try:
            ped_id = int(data.get('pedId') or data.get('ped_id') or 0)
        except (TypeError, ValueError):
            ped_id = 0
        if not ped_id:
            return {'success': False, 'error': 'Elige el pedido que se va a trasladar'}, 400
        peds = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        if not peds:
            return {'success': False, 'error': 'Pedido no encontrado'}, 404
        ped = peds[0]

        if not data.get('permitirDuplicado'):
            dup = query("SELECT FAC_ID, FAC_SERIE, FAC_FOLIO, FAC_ESTATUS FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=? "
                        "AND FAC_CARTA_PORTE='S' AND FAC_ESTATUS IN ('PENDIENTE','TIMBRADA','POR_CONFIRMAR')",
                        [emp_id, ped_id])
            if dup:
                d = dup[0]
                return {'success': False, 'fac_id': d['FAC_ID'],
                        'error': 'El pedido ya tiene la Carta Porte %s-%s (%s)'
                                 % (d['FAC_SERIE'], d['FAC_FOLIO'], d['FAC_ESTATUS'])}, 409

        veh_id = data.get('vehId') or ped.get('VEH_ID')
        cho_id = data.get('choId') or ped.get('CHO_ID')
        veh = query("SELECT * FROM VEHICULOS WHERE VEH_ID=? AND EMP_ID=?", [veh_id, emp_id]) if veh_id else []
        cho = query("SELECT * FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id]) if cho_id else []
        fisc = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])

        emisor = emisor_config(emp_id)
        try:
            complemento = construir(ped, veh[0] if veh else None, cho[0] if cho else None, emisor,
                                    fisc[0] if fisc else None, data.get('distanciaKm'))
        except DatoCartaPorteFaltante as e:
            return {'success': False, 'error': str(e), 'dato_faltante': True}, 400

        # Receptor del traslado: el propio emisor (traslada mercancia ajena) con uso S01.
        serie, folio, ferr = _asignar_folio(emp_id)
        if ferr:
            return {'success': False, 'error': ferr}, 400
        descripcion = (ped.get('PED_DESCRIPCION') or 'Mercancia en traslado')[:300]
        conceptos = [{'descripcion': descripcion, 'cantidad': int(float(ped.get('PED_BULTOS') or 1)) or 1,
                      'precio_unitario': 0, 'importe': 0,
                      'clave_prod_serv': complemento['data']['Mercancias']['Mercancia'][0]['BienesTransp'],
                      'clave_unidad': complemento['data']['Mercancias']['Mercancia'][0]['ClaveUnidad'],
                      'tasa_iva': 0}]
        execute("""INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_FORMA_PAGO, FAC_METODO_PAGO,
            FAC_SUBTOTAL, FAC_TOTAL_IVA, FAC_TOTAL, FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON, FAC_RECEPTOR_REGIMEN,
            FAC_RECEPTOR_CP, FAC_RECEPTOR_USO_CFDI, FAC_PED_ID, FAC_ESTATUS, FAC_CONCEPTOS, FAC_IVA_INCLUIDO,
            FAC_TIPO, FAC_CARTA_PORTE, FAC_IDCCP, FAC_COMPLEMENTO)
            VALUES (?, ?, ?, NULL, NULL, 0, 0, 0, ?, ?, ?, ?, 'S01', ?, 'PENDIENTE', ?, 'N', 'T', 'S', ?, ?)""",
                [emp_id, serie, str(folio), emisor['rfc'], emisor['razon'], emisor['regimen'], emisor['cp'],
                 ped_id, json.dumps(conceptos, ensure_ascii=False),
                 complemento['data']['IdCCP'], json.dumps(complemento, ensure_ascii=False)])
        row = query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_SERIE=? AND FAC_FOLIO=? "
                    "ORDER BY FAC_ID DESC LIMIT 1", [emp_id, serie, str(folio)])
        fac_id = row[0]['FAC_ID'] if row else None
        # La distancia capturada se queda en el pedido: la siguiente Carta Porte
        # del mismo viaje no la vuelve a pedir.
        if data.get('distanciaKm'):
            try:
                execute('UPDATE PEDIDOS SET PED_DISTANCIA_KM=? WHERE PED_ID=? AND EMP_ID=?',
                        [float(data['distanciaKm']), ped_id, emp_id])
            except (TypeError, ValueError):
                pass
        resp = {'success': True, 'message': 'Carta Porte %s-%s lista para timbrar' % (serie, folio),
                'fac_id': fac_id, 'serie': serie, 'folio': folio, 'carta_porte': resumen(complemento)}
        if data.get('timbrar'):
            tr, status = self.timbrar_factura(emp_id, fac_id)
            tr['fac_id'] = fac_id
            tr['carta_porte'] = resp['carta_porte']
            if not tr.get('success'):
                tr['message'] = 'La Carta Porte %s-%s quedo pendiente: %s' % (serie, folio, tr.get('error'))
            return tr, status
        return resp, 200

    def previsualizar_traslado(self, emp_id, data):
        """Valida y devuelve el resumen SIN guardar nada ni gastar folio."""
        from carta_porte import DatoCartaPorteFaltante, construir, resumen
        ensure_finanzas_schema()
        data = dict(data or {})
        try:
            ped_id = int(data.get('pedId') or 0)
        except (TypeError, ValueError):
            ped_id = 0
        peds = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id]) if ped_id else []
        if not peds:
            return {'success': False, 'error': 'Pedido no encontrado'}, 404
        ped = peds[0]
        veh_id = data.get('vehId') or ped.get('VEH_ID')
        cho_id = data.get('choId') or ped.get('CHO_ID')
        veh = query("SELECT * FROM VEHICULOS WHERE VEH_ID=? AND EMP_ID=?", [veh_id, emp_id]) if veh_id else []
        cho = query("SELECT * FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id]) if cho_id else []
        fisc = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])
        try:
            complemento = construir(ped, veh[0] if veh else None, cho[0] if cho else None,
                                    emisor_config(emp_id), fisc[0] if fisc else None, data.get('distanciaKm'))
        except DatoCartaPorteFaltante as e:
            return {'success': False, 'error': str(e), 'dato_faltante': True}, 400
        return {'success': True, 'carta_porte': resumen(complemento), 'complemento': complemento}, 200

    # ---------- timbrado ----------
    def timbrar_factura(self, emp_id, fac_id, forzar=False):
        ensure_finanzas_schema()
        fac = _factura(emp_id, fac_id)
        if not fac:
            return {'success': False, 'error': 'Factura no encontrada'}, 404
        estatus = fac.get('FAC_ESTATUS') or 'PENDIENTE'
        if estatus == 'POR_CONFIRMAR' and not forzar:
            return {'success': False, 'error': 'El PAC no confirmo el timbrado anterior. Revisa en FacturAPI que no exista '
                    'antes de reintentar (reenvia con forzar=true).'}, 409
        if estatus not in ('PENDIENTE', 'POR_CONFIRMAR'):
            return {'success': False, 'error': f'La factura esta {estatus}; solo se timbran facturas pendientes'}, 409
        err = validar_emisor(emp_id)
        if err:
            return {'success': False, 'error': err, 'dato_faltante': True}, 400
        emisor = emisor_config(emp_id)
        if not fac.get('FAC_CONCEPTOS'):
            # Facturas capturadas antes de este cambio: concepto unico con sus propios totales.
            total = float(fac.get('FAC_TOTAL') or 0)
            fac['FAC_CONCEPTOS'] = json.dumps([{
                'descripcion': emisor['descripcion'], 'cantidad': 1, 'precio_unitario': total,
                'clave_prod_serv': emisor['product_key'], 'clave_unidad': emisor['unit_key'],
                'tasa_iva': 0.16, 'importe': total}])
            fac['FAC_IVA_INCLUIDO'] = 'S'
            execute("UPDATE CFDI_FACTURAS SET FAC_CONCEPTOS=?, FAC_IVA_INCLUIDO='S' WHERE FAC_ID=? AND EMP_ID=?",
                    [fac['FAC_CONCEPTOS'], fac_id, emp_id])
        client = get_client(emp_id)
        if not client:
            return self._timbrar_prueba(emp_id, fac)

        payload = construir_payload(fac, emisor)
        try:
            inv = client.create_invoice(payload)
        except FacturapiError as e:
            _log_timbrado(fac_id, 'FACTURAPI', payload, None, e.status, e.message, False)
            if e.timeout:
                execute("UPDATE CFDI_FACTURAS SET FAC_ESTATUS='POR_CONFIRMAR', FAC_MENSAJE_PAC=? WHERE FAC_ID=? AND EMP_ID=?",
                        [e.message, fac_id, emp_id])
                return {'success': False, 'error': 'FacturAPI no respondio a tiempo. Revisa en FacturAPI si se timbro '
                        'antes de reintentar.'}, 504
            execute("UPDATE CFDI_FACTURAS SET FAC_MENSAJE_PAC=? WHERE FAC_ID=? AND EMP_ID=?", [e.message[:500], fac_id, emp_id])
            return {'success': False, 'error': f'El PAC rechazo la factura: {e.message}'[:300]}, 400

        _log_timbrado(fac_id, 'FACTURAPI', payload, inv, 200, 'Timbrada', True)
        inv_id = inv.get('id')
        stamp = inv.get('stamp') or {}
        execute("""UPDATE CFDI_FACTURAS SET FAC_ESTATUS='TIMBRADA', FAC_UUID=?, FAC_FACTURAPI_ID=?, FAC_MODO=?,
                FAC_FECHA_TIMBRADO=?, FAC_TOTAL=COALESCE(?, FAC_TOTAL), FAC_VERIFICACION_URL=?, FAC_MENSAJE_PAC=NULL,
                FAC_ESTATUS_CANCELACION=? WHERE FAC_ID=? AND EMP_ID=?""",
                [inv.get('uuid'), inv_id, client.mode, str(stamp.get('date') or _ahora()), inv.get('total'),
                 inv.get('verification_url'), inv.get('cancellation_status') or 'none', fac_id, emp_id])
        # XML y PDF: la factura YA esta timbrada; si la descarga falla se reintenta al pedirlos.
        xml_ok = pdf_ok = False
        try:
            xml = client.download_xml(inv_id)
            execute("UPDATE CFDI_FACTURAS SET FAC_XML_TIMBRADO=? WHERE FAC_ID=? AND EMP_ID=?", [xml, fac_id, emp_id])
            xml_ok = True
        except FacturapiError as e:
            logger.warning(f'[CFDI] XML de {inv_id} no descargado: {e.message}')
        try:
            pdf = client.download_pdf(inv_id)
            ref = self._guardar_pdf(emp_id, fac_id, inv.get('uuid') or inv_id, pdf)
            execute("UPDATE CFDI_FACTURAS SET FAC_PDF_URL=? WHERE FAC_ID=? AND EMP_ID=?",
                    [ref or f'facturapi:{inv_id}', fac_id, emp_id])
            pdf_ok = True
        except FacturapiError as e:
            execute("UPDATE CFDI_FACTURAS SET FAC_PDF_URL=? WHERE FAC_ID=? AND EMP_ID=?", [f'facturapi:{inv_id}', fac_id, emp_id])
            logger.warning(f'[CFDI] PDF de {inv_id} no descargado: {e.message}')
        resp = {'success': True, 'message': 'Factura timbrada ante el SAT', 'uuid': inv.get('uuid'),
                'facturapi_id': inv_id, 'mode': 'test' if client.mode == 'SANDBOX' else 'production',
                'xml_guardado': xml_ok, 'pdf_guardado': pdf_ok}
        if client.mode == 'SANDBOX':
            resp['message'] = 'Factura timbrada con llave de PRUEBA de FacturAPI (sin validez fiscal)'
        return resp, 200

    def create_invoice(self, pedido_id, emp_id):
        """Factura y timbra un pedido completo con sus datos fiscales reales (#43)
        sobre el flujo FacturAPI v2: captura la factura (receptor del cliente del
        pedido o publico en general, forma/metodo de pago del pedido) y la timbra
        en la MISMA fila. Si el pedido ya tiene una factura PENDIENTE, timbra esa.
        Devuelve dict con success, uuid, fac_id, receptor, pago y lugar_expedicion."""
        err = validar_emisor(emp_id)
        if err:
            return {'success': False, 'error': err, 'dato_faltante': True, 'status': 400}
        body, status = self.crear_factura(emp_id, {'pedId': pedido_id})
        fac_id = body.get('fac_id')
        if not body.get('success'):
            pendiente = status == 409 and fac_id and (_factura(emp_id, fac_id) or {}).get('FAC_ESTATUS') == 'PENDIENTE'
            if not pendiente:
                return dict(body, status=status)
        res, status = self.timbrar_factura(emp_id, fac_id)
        fac = _factura(emp_id, fac_id) or {}
        res = dict(res, status=status, fac_id=fac_id)
        res['receptor'] = {
            'rfc': fac.get('FAC_RECEPTOR_RFC'), 'nombre': fac.get('FAC_RECEPTOR_RAZON'),
            'regimen_fiscal': fac.get('FAC_RECEPTOR_REGIMEN'), 'cp': fac.get('FAC_RECEPTOR_CP'),
            'uso_cfdi': fac.get('FAC_RECEPTOR_USO_CFDI'), 'email': fac.get('FAC_RECEPTOR_EMAIL') or None,
        }
        res['pago'] = {'forma_pago': fac.get('FAC_FORMA_PAGO'), 'metodo_pago': fac.get('FAC_METODO_PAGO')}
        res['lugar_expedicion'] = emisor_config(emp_id).get('cp')
        return res

    def _timbrar_prueba(self, emp_id, fac):
        fac_id = fac['FAC_ID']
        fake = str(uuid_mod.uuid4())
        fac = dict(fac, FAC_UUID=fake)
        xml = xml_prueba(fac)
        execute("""UPDATE CFDI_FACTURAS SET FAC_ESTATUS='TIMBRADA', FAC_UUID=?, FAC_MODO='PRUEBA', FAC_FECHA_TIMBRADO=?,
                FAC_XML_TIMBRADO=?, FAC_PDF_URL='prueba', FAC_FACTURAPI_ID=NULL,
                FAC_MENSAJE_PAC='PRUEBA: sin llave de FacturAPI, no se timbro ante el SAT'
                WHERE FAC_ID=? AND EMP_ID=?""", [fake, _ahora(), xml, fac_id, emp_id])
        _log_timbrado(fac_id, 'PRUEBA', None, {'uuid': fake}, None, 'Timbrado simulado (sin PAC)', True)
        return {'success': True, 'mode': 'mock', 'prueba': True, 'uuid': fake,
                'message': 'Factura de PRUEBA generada: sin llave de FacturAPI no se timbro ante el SAT y no tiene validez fiscal'}, 200

    def _guardar_pdf(self, emp_id, fac_id, nombre, pdf):
        try:
            from storage_service import upload_privado
            return upload_privado(pdf, 'application/pdf', f'emp{emp_id}/fac{fac_id}_{nombre}.pdf')
        except Exception as e:
            logger.warning(f'[CFDI] PDF no subido a storage: {e}')
            return None

    # ---------- cancelacion ----------
    def cancelar_factura(self, emp_id, fac_id, motivo, sustituye_fac_id=None, sustitucion_id=None):
        ensure_finanzas_schema()
        fac = _factura(emp_id, fac_id)
        if not fac:
            return {'success': False, 'error': 'Factura no encontrada'}, 404
        motivo = str(motivo or '').strip()
        if motivo.isdigit():
            motivo = motivo.zfill(2)
        if motivo not in MOTIVOS_CANCELACION:
            return {'success': False, 'error': 'Motivo de cancelacion invalido: usa 01, 02, 03 o 04 (catalogo SAT)'}, 400
        if (fac.get('FAC_ESTATUS') or '') != 'TIMBRADA':
            return {'success': False, 'error': f'Solo se cancelan facturas timbradas (esta: {fac.get("FAC_ESTATUS")})'}, 409

        sustituta = None
        if motivo == '01':
            if sustituye_fac_id:
                sustituta = _factura(emp_id, sustituye_fac_id)
                if not sustituta or (sustituta.get('FAC_ESTATUS') or '') != 'TIMBRADA' or int(sustituye_fac_id) == int(fac_id):
                    return {'success': False, 'error': 'La factura que sustituye debe existir, ser otra y estar timbrada'}, 400
                sustitucion_id = sustituta.get('FAC_FACTURAPI_ID')
            if not sustitucion_id and (fac.get('FAC_MODO') or '') != 'PRUEBA':
                return {'success': False, 'error': 'El motivo 01 requiere la factura que la sustituye'}, 400

        if (fac.get('FAC_MODO') or '') == 'PRUEBA':
            execute("UPDATE CFDI_FACTURAS SET FAC_ESTATUS='CANCELADA', FAC_MOTIVO_CANCELACION=?, FAC_ESTATUS_CANCELACION='accepted', "
                    "FAC_UUID_SUSTITUCION=? WHERE FAC_ID=? AND EMP_ID=?",
                    [motivo, (sustituta or {}).get('FAC_UUID'), fac_id, emp_id])
            return {'success': True, 'mode': 'mock', 'prueba': True, 'estatus': 'CANCELADA',
                    'message': 'Factura de PRUEBA cancelada (no existia ante el SAT)'}, 200

        inv_id = fac.get('FAC_FACTURAPI_ID')
        if not inv_id:
            return {'success': False, 'error': 'La factura no tiene id de FacturAPI; no se puede cancelar ante el SAT'}, 400
        client = get_client(emp_id)
        if not client:
            return {'success': False, 'error': 'No hay llave de FacturAPI configurada para cancelar'}, 400
        try:
            inv = client.cancel_invoice(inv_id, motivo, sustitucion_id)
        except FacturapiError as e:
            return {'success': False, 'error': f'FacturAPI no cancelo: {e.message}'[:300]}, 400
        estatus, canc = self._aplicar_estado_pac(emp_id, fac_id, inv, motivo, (sustituta or {}).get('FAC_UUID'))
        mensajes = {
            'CANCELADA': 'Factura cancelada ante el SAT',
            'CANCELACION_PENDIENTE': 'Cancelacion solicitada: el receptor debe aceptarla (hasta 72 horas)',
            'TIMBRADA': 'El SAT no cancelo la factura (rechazada o vencida)',
        }
        return {'success': estatus != 'TIMBRADA', 'estatus': estatus, 'cancellation_status': canc,
                'message': mensajes.get(estatus, estatus)}, 200

    def _aplicar_estado_pac(self, emp_id, fac_id, inv, motivo=None, uuid_sust=None):
        status = (inv.get('status') or '').lower()
        canc = (inv.get('cancellation_status') or 'none').lower()
        if status == 'canceled' or canc == 'accepted':
            estatus = 'CANCELADA'
        elif canc == 'pending':
            estatus = 'CANCELACION_PENDIENTE'
        else:
            estatus = 'TIMBRADA'
        sets = ["FAC_ESTATUS=?", "FAC_ESTATUS_CANCELACION=?"]
        params = [estatus, canc]
        if motivo:
            sets.append("FAC_MOTIVO_CANCELACION=?")
            params.append(motivo)
        if uuid_sust:
            sets.append("FAC_UUID_SUSTITUCION=?")
            params.append(uuid_sust)
        execute(f"UPDATE CFDI_FACTURAS SET {', '.join(sets)} WHERE FAC_ID=? AND EMP_ID=?", params + [fac_id, emp_id])
        return estatus, canc

    def refrescar_estado(self, emp_id, fac_id):
        fac = _factura(emp_id, fac_id)
        if not fac:
            return {'success': False, 'error': 'Factura no encontrada'}, 404
        if not fac.get('FAC_FACTURAPI_ID'):
            return {'success': True, 'estatus': fac.get('FAC_ESTATUS'),
                    'mode': 'mock' if fac.get('FAC_MODO') == 'PRUEBA' else None}, 200
        client = get_client(emp_id)
        if not client:
            return {'success': False, 'error': 'No hay llave de FacturAPI configurada'}, 400
        try:
            inv = client.get_invoice(fac['FAC_FACTURAPI_ID'])
        except FacturapiError as e:
            return {'success': False, 'error': e.message[:300]}, 400
        estatus, canc = self._aplicar_estado_pac(emp_id, fac_id, inv)
        return {'success': True, 'estatus': estatus, 'cancellation_status': canc}, 200

    # ---------- descargas ----------
    def obtener_xml(self, emp_id, fac_id):
        """Devuelve (bytes, nombre_archivo, error)."""
        fac = _factura(emp_id, fac_id)
        if not fac:
            return None, None, 'Factura no encontrada'
        nombre = f'{fac.get("FAC_SERIE") or ""}-{fac.get("FAC_FOLIO") or fac_id}'
        if fac.get('FAC_MODO') == 'PRUEBA':
            nombre += '-PRUEBA'
        xml = fac.get('FAC_XML_TIMBRADO')
        if not xml and fac.get('FAC_FACTURAPI_ID'):
            client = get_client(emp_id)
            if client:
                try:
                    xml = client.download_xml(fac['FAC_FACTURAPI_ID'])
                    execute("UPDATE CFDI_FACTURAS SET FAC_XML_TIMBRADO=? WHERE FAC_ID=? AND EMP_ID=?", [xml, fac_id, emp_id])
                except FacturapiError as e:
                    return None, None, f'No se pudo descargar el XML de FacturAPI: {e.message}'[:200]
        if not xml:
            return None, None, self._sin_archivo(fac, 'XML')
        return xml.encode('utf-8') if isinstance(xml, str) else xml, nombre + '.xml', None

    def obtener_pdf(self, emp_id, fac_id):
        fac = _factura(emp_id, fac_id)
        if not fac:
            return None, None, 'Factura no encontrada'
        nombre = f'{fac.get("FAC_SERIE") or ""}-{fac.get("FAC_FOLIO") or fac_id}'
        if fac.get('FAC_MODO') == 'PRUEBA':
            return pdf_prueba(fac), nombre + '-PRUEBA.pdf', None
        ref = fac.get('FAC_PDF_URL') or ''
        if ref.startswith('supabase:'):
            from storage_service import download_privado
            data = download_privado(ref)
            if data:
                return data, nombre + '.pdf', None
        if fac.get('FAC_FACTURAPI_ID'):
            client = get_client(emp_id)
            if client:
                try:
                    pdf = client.download_pdf(fac['FAC_FACTURAPI_ID'])
                    if not ref.startswith('supabase:'):
                        nuevo = self._guardar_pdf(emp_id, fac_id, fac.get('FAC_UUID') or fac['FAC_FACTURAPI_ID'], pdf)
                        if nuevo:
                            execute("UPDATE CFDI_FACTURAS SET FAC_PDF_URL=? WHERE FAC_ID=? AND EMP_ID=?", [nuevo, fac_id, emp_id])
                    return pdf, nombre + '.pdf', None
                except FacturapiError as e:
                    return None, None, f'No se pudo descargar el PDF de FacturAPI: {e.message}'[:200]
        return None, None, self._sin_archivo(fac, 'PDF')

    @staticmethod
    def _sin_archivo(fac, formato):
        """Por que no hay archivo, dicho tal cual: no se finge uno. El panel
        ofrece en su lugar la representacion impresa."""
        estatus = (fac.get('FAC_ESTATUS') or 'PENDIENTE').upper()
        if estatus in ('PENDIENTE', 'POR_CONFIRMAR'):
            return 'La factura aun no esta timbrada'
        if not fac.get('FAC_FACTURAPI_ID'):
            return ('Esta factura no tiene identificador de FacturAPI (se timbro sin el proveedor), asi que no hay '
                    '%s del PAC que descargar. Usa la representacion impresa.' % formato)
        return ('No hay llave de FacturAPI configurada para pedir el %s de esta factura. '
                'Usa la representacion impresa.' % formato)

    # ---------- pedidos por facturar, con vista previa ----------
    def pedidos_facturables(self, emp_id, limite=100):
        """Pedidos ENTREGADOS del tenant, con importe y sin factura viva, cada uno
        con la vista previa de lo que saldria en la factura: a quien, importe con
        IVA, forma y metodo de pago (las mismas reglas que crear_factura) y avisos.
        Es una vista: no reserva folio ni guarda nada."""
        ensure_finanzas_schema()
        from sat_catalogos import DatoFiscalFaltante, datos_pago, FORMAS_PAGO as FORMAS_DESC
        filas = query(
            "SELECT P.PED_ID, P.PED_NUMERO, P.PED_CLIENTE_NOMBRE, P.PED_CLIENTE_EMAIL, P.PED_COSTO_TOTAL, "
            "P.PED_FORMA_PAGO, P.PED_PAGO_ESTATUS, P.PED_CANTIDAD_COBRADA, P.PED_FECHA_PEDIDO, P.CLI_ID, "
            "C.CLI_RAZON_SOCIAL, C.CLI_RFC, "
            "C.CLI_REGIMEN_FISCAL, C.CLI_CP, C.CLI_USO_CFDI, C.CLI_EMAIL "
            "FROM PEDIDOS P LEFT JOIN CLIENTES_LM C ON C.CLI_ID = P.CLI_ID AND C.EMP_ID = P.EMP_ID "
            "WHERE P.EMP_ID = ? AND UPPER(COALESCE(P.PED_ESTADO, '')) = 'ENTREGADO' "
            "AND COALESCE(P.PED_COSTO_TOTAL, 0) > 0 "
            "AND NOT EXISTS (SELECT 1 FROM CFDI_FACTURAS F WHERE F.EMP_ID = P.EMP_ID AND F.FAC_PED_ID = P.PED_ID "
            "AND F.FAC_ESTATUS IN ('PENDIENTE','TIMBRADA','CANCELACION_PENDIENTE','POR_CONFIRMAR')) "
            "ORDER BY P.PED_ID DESC LIMIT ?", [emp_id, int(limite)])
        cp_emisor = emisor_config(emp_id).get('cp') or ''
        for r in filas:
            avisos = []
            rfc = normalizar_rfc(r.get('CLI_RFC'))
            email = (r.get('CLI_EMAIL') or r.get('PED_CLIENTE_EMAIL') or '').strip()
            if es_rfc_generico(rfc):
                receptor = {'rfc': RFC_PUBLICO_GENERAL, 'nombre': 'PUBLICO EN GENERAL', 'publico_general': True,
                            'regimen': '616', 'uso_cfdi': 'S01', 'cp': cp_emisor, 'email': email}
                avisos.append('Este pedido no tiene cliente con RFC: saldra como publico en general.')
            else:
                nombre = (r.get('CLI_RAZON_SOCIAL') or r.get('PED_CLIENTE_NOMBRE') or '').strip()
                regimen = str(r.get('CLI_REGIMEN_FISCAL') or '').strip()
                uso_cli = str(r.get('CLI_USO_CFDI') or '').strip().upper()
                uso = uso_cli or 'G03'   # el mismo respaldo que usa crear_factura
                cp = str(r.get('CLI_CP') or '').strip()
                receptor = {'rfc': rfc, 'nombre': nombre, 'publico_general': False,
                            'regimen': regimen, 'uso_cfdi': uso, 'cp': cp, 'email': email}
                err = validar_receptor(rfc, nombre, regimen, cp, uso, cp_emisor)
                if err:
                    avisos.append('Faltan datos fiscales del cliente: ' + err)
                elif not uso_cli:
                    avisos.append('El cliente no tiene uso de CFDI capturado: se usara G03 (Gastos en general).')
            try:
                pago = datos_pago(r)
            except DatoFiscalFaltante as e:
                pago = {'forma_pago': None, 'metodo_pago': None, 'pagado': True}
                avisos.append(str(e))
            total = _r2(float(r.get('PED_COSTO_TOTAL') or 0))
            subtotal = _r2(total / 1.16)
            r['VISTA'] = {
                'receptor': receptor,
                'total': total, 'subtotal': subtotal, 'iva': _r2(total - subtotal),
                'forma_pago': pago['forma_pago'],
                'forma_pago_desc': FORMAS_DESC.get(pago['forma_pago'] or '', ''),
                'metodo_pago': pago['metodo_pago'],
                'pagado': pago['pagado'],
                'avisos': avisos,
            }
        return filas

    # ---------- representacion impresa ----------
    def representacion_html(self, emp_id, fac_id, lang=None):
        """Representacion impresa de la factura para ver, imprimir o guardar como
        PDF. Sale tambien en modo PRUEBA (y lo dice en grande). Todo va escapado:
        son datos capturados por usuarios. None si la factura no es del tenant.

        Idioma: las etiquetas salen en el idioma del emisor (EMP_IDIOMA) o en el
        `lang` que se pida; las claves y descripciones de los catalogos del SAT
        (regimen, forma y metodo de pago, uso de CFDI) se quedan como las publica
        el SAT, y el pie legal va siempre tambien en espanol: el comprobante
        fiscal valido es el XML timbrado ante el SAT, que es en espanol."""
        import html as _html
        import idiomas as _idiomas
        from sat_catalogos import REGIMENES_FISCALES, FORMAS_PAGO as FORMAS, USOS_CFDI, METODOS_PAGO
        fac = _factura(emp_id, fac_id)
        if not fac:
            return None
        lang = _idiomas.normalizar(lang) or _idiomas.idioma_empresa(emp_id)

        def L(clave, **kw):
            return _html.escape(_idiomas.t('cfdi.' + clave, lang, **kw))
        fis = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])
        fis = fis[0] if fis else {}
        emp = query("SELECT EMP_NOMBRE FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        emp = emp[0] if emp else {}

        def e(v):
            return _html.escape(str(v if v not in (None, '') else '-'))

        def clave(cat, k):
            k = str(k or '').strip()
            return e('%s - %s' % (k, cat[k])) if k in cat else e(k)

        def dinero(v):
            try:
                return '$%s' % format(float(v or 0), ',.2f')
            except (TypeError, ValueError):
                return '$0.00'

        estatus = (fac.get('FAC_ESTATUS') or 'PENDIENTE').upper()
        modo = (fac.get('FAC_MODO') or '').upper()
        aviso = ''
        if modo == 'PRUEBA':
            aviso = 'aviso_prueba'
        elif modo == 'SANDBOX':
            aviso = 'aviso_sandbox'
        elif estatus in ('PENDIENTE', 'POR_CONFIRMAR'):
            aviso = 'aviso_sin_timbrar'
        elif estatus == 'CANCELADA':
            aviso = 'aviso_cancelada'
        elif estatus == 'CANCELACION_PENDIENTE':
            aviso = 'aviso_cancelacion'
        if aviso:
            # El aviso de validez fiscal va en el idioma y, si no es espanol, tambien en espanol.
            aviso_txt = _idiomas.t('cfdi.' + aviso, lang)
            if lang != 'es':
                aviso_txt += ' / ' + _idiomas.t('cfdi.' + aviso, 'es')
            aviso = aviso_txt
        tipo = (fac.get('FAC_TIPO') or 'I').upper()
        folio = '%s-%s' % (fac.get('FAC_SERIE') or '', fac.get('FAC_FOLIO') or '')
        estatus_txt = _idiomas.t('cfdi.estatus.' + estatus, lang)
        if estatus_txt.startswith('cfdi.estatus.'):
            estatus_txt = estatus
        filas = [
            (L('uuid'), e(fac.get('FAC_UUID'))),
            (L('serie_folio'), e(folio)),
            (L('tipo'), e(_idiomas.t('cfdi.tipo_' + tipo, lang) if tipo in ('I', 'T') else tipo)),
            (L('fecha'), e(str(fac.get('FAC_FECHA_TIMBRADO') or fac.get('FAC_FECHA_EMISION') or '')[:19])),
            (L('estatus'), e(estatus_txt)),
            (L('forma_pago'), clave(FORMAS, fac.get('FAC_FORMA_PAGO'))),
            (L('metodo_pago'), clave(METODOS_PAGO, fac.get('FAC_METODO_PAGO'))),
            (L('uso_cfdi'), clave(USOS_CFDI, fac.get('FAC_RECEPTOR_USO_CFDI'))),
            (L('moneda'), e(fac.get('FAC_MONEDA') or 'MXN')),
        ]
        verif = str(fac.get('FAC_VERIFICACION_URL') or '')
        if verif.startswith('https://'):
            filas.append((L('verificacion'), '<a href="%s">%s</a>' % (_html.escape(verif, quote=True), e(verif))))
        detalle = ''.join('<tr><th>%s</th><td>%s</td></tr>' % (k, v) for k, v in filas)
        try:
            conceptos = json.loads(fac.get('FAC_CONCEPTOS') or '[]')
        except Exception:
            conceptos = []
        lineas = ''.join(
            '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                e(c.get('clave_prod_serv')), e(c.get('cantidad')), e(c.get('descripcion')),
                dinero(c.get('precio_unitario')), dinero(c.get('importe')))
            for c in (conceptos if isinstance(conceptos, list) else []) if isinstance(c, dict))
        tabla_conceptos = ('<h2>%s</h2><table class="con"><tr><th>%s</th><th>%s</th><th>%s</th>'
                           '<th>%s</th><th>%s</th></tr>%s</table>'
                           % (L('conceptos'), L('clave'), L('cantidad'), L('descripcion'), L('precio'),
                              L('importe'), lineas)) if lineas else ''
        pie = L('pie')
        if lang != 'es':
            pie += '<br>' + _html.escape(_idiomas.t('cfdi.pie', 'es'))
        return """<!DOCTYPE html><html lang="%(lang)s" dir="%(dir)s"><head><meta charset="utf-8">
<title>%(titulo)s</title>
<style>
 body{font-family:Arial,Helvetica,sans-serif;color:#111;margin:32px;font-size:13px}
 h1{font-size:18px;margin:0 0 4px} h2{font-size:13px;margin:22px 0 8px;color:#444;text-transform:uppercase;letter-spacing:.5px}
 table{border-collapse:collapse;width:100%%} th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #e5e5e5;vertical-align:top}
 th{width:38%%;font-weight:600;color:#444} table.con th{width:auto}
 .aviso{border:3px solid #c0392b;color:#c0392b;font-weight:700;font-size:22px;line-height:1.3;padding:14px 16px;margin:0 0 20px;text-align:center}
 .tot{font-size:15px;font-weight:700} .pie{margin-top:28px;color:#777;font-size:11px}
 @media print{body{margin:0}}
</style></head><body>
%(aviso)s<h1>%(emisor)s</h1>
<div>%(l_rfc)s %(emisor_rfc)s &middot; %(l_regimen)s %(emisor_reg)s &middot; %(l_lugar)s %(emisor_cp)s</div>
<h2>%(l_receptor)s</h2>
<table><tr><th>%(l_razon)s</th><td>%(rec_razon)s</td></tr>
<tr><th>%(l_rfc)s</th><td>%(rec_rfc)s</td></tr>
<tr><th>%(l_regimen_fiscal)s</th><td>%(rec_reg)s</td></tr>
<tr><th>%(l_cp)s</th><td>%(rec_cp)s</td></tr></table>
<h2>%(l_comprobante)s</h2>
<table>%(detalle)s</table>
%(conceptos)s
<h2>%(l_importes)s</h2>
<table><tr><th>%(l_subtotal)s</th><td>%(subtotal)s</td></tr>
<tr><th>%(l_iva)s</th><td>%(iva)s</td></tr>
<tr><th class="tot">%(l_total)s</th><td class="tot">%(total)s</td></tr></table>
<div class="pie">%(pie)s</div>
</body></html>""" % {
            'lang': lang, 'dir': _idiomas.direccion(lang), 'titulo': L('titulo', folio=folio), 'pie': pie,
            'l_rfc': L('rfc'), 'l_regimen': L('regimen'), 'l_lugar': L('lugar'), 'l_receptor': L('receptor'),
            'l_razon': L('razon_social'), 'l_regimen_fiscal': L('regimen_fiscal'), 'l_cp': L('cp'),
            'l_comprobante': L('comprobante'), 'l_importes': L('importes'), 'l_subtotal': L('subtotal'),
            'l_iva': L('iva'), 'l_total': L('total'),
            'aviso': '<div class="aviso">%s</div>' % e(aviso) if aviso else '',
            'emisor': e(fis.get('FISC_RAZON_SOCIAL') or emp.get('EMP_NOMBRE')),
            'emisor_rfc': e(fis.get('FISC_RFC')),
            'emisor_reg': clave(REGIMENES_FISCALES, fis.get('FISC_REGIMEN_FISCAL')),
            'emisor_cp': e(fis.get('FISC_CODIGO_POSTAL')),
            'rec_razon': e(fac.get('FAC_RECEPTOR_RAZON')),
            'rec_rfc': e(fac.get('FAC_RECEPTOR_RFC')),
            'rec_reg': clave(REGIMENES_FISCALES, fac.get('FAC_RECEPTOR_REGIMEN')),
            'rec_cp': e(fac.get('FAC_RECEPTOR_CP')),
            'detalle': detalle,
            'conceptos': tabla_conceptos,
            'subtotal': dinero(fac.get('FAC_SUBTOTAL')),
            'iva': dinero(fac.get('FAC_TOTAL_IVA')),
            'total': dinero(fac.get('FAC_TOTAL')),
        }


cfdi_service = CFDIService()


# ========================================
# CFDI DE LA MENSUALIDAD SaaS (la plataforma factura al tenant)
# ========================================
FORMA_PAGO_SAAS = {'STRIPE': '04', 'TARJETA': '04', 'CARD': '04', 'MERCADOPAGO': '04',
                   'OXXO': '01', 'EFECTIVO': '01', 'TRANSFERENCIA': '03', 'SPEI': '03'}


def platform_client():
    key = os.environ.get('PLATFORM_FACTURAPI_API_KEY', '').strip()
    return FacturapiClient(key) if key else None


def _receptor_tenant(emp_id):
    """Datos fiscales del tenant como receptor del CFDI de su mensualidad."""
    r = {}
    try:
        rows = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])
        if rows:
            x = rows[0]
            r = {'rfc': x.get('FISC_RFC'), 'razon': x.get('FISC_RAZON_SOCIAL'), 'regimen': x.get('FISC_REGIMEN_FISCAL'),
                 'cp': x.get('FISC_CODIGO_POSTAL'), 'email': x.get('FISC_EMAIL')}
    except Exception:
        pass
    if not r.get('rfc'):
        try:
            rows = query("SELECT * FROM TENANT_FISCAL_DATA WHERE EMP_ID=?", [emp_id])
            if rows:
                x = rows[0]
                r = {'rfc': x.get('TFD_RFC'), 'razon': x.get('TFD_RAZON_SOCIAL'), 'regimen': x.get('TFD_REGIMEN_FISCAL'),
                     'cp': x.get('TFD_CODIGO_POSTAL'), 'email': x.get('TFD_EMAIL')}
        except Exception:
            pass
    try:
        emp = query("SELECT EMP_NOMBRE, EMP_RFC, EMP_EMAIL, EMP_PLAN FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
        emp = emp[0] if emp else {}
    except Exception:
        emp = {}
    r['rfc'] = (r.get('rfc') or emp.get('EMP_RFC') or '').strip().upper()
    r['razon'] = (r.get('razon') or '').strip()
    r['regimen'] = (r.get('regimen') or '').strip()
    r['cp'] = (r.get('cp') or '').strip()
    r['email'] = (r.get('email') or emp.get('EMP_EMAIL') or '').strip()
    r['plan'] = emp.get('EMP_PLAN') or ''
    return r


def _scf(cob_id):
    rows = query("SELECT * FROM SAAS_CFDI WHERE COB_ID=?", [cob_id])
    return rows[0] if rows else None


def emitir_cfdi_mensualidad(cob_id, tipo_cambio=None):
    """Emite (o reintenta) el CFDI de un cobro SaaS PAGADO. Idempotente: si ya
    esta timbrado devuelve el existente. Sin PLATFORM_FACTURAPI_API_KEY o sin
    datos fiscales del tenant queda PENDIENTE con el motivo (visible en panel-saas).
    Pensada para llamarse al registrar un cobro pagado (billing) y desde el barrido."""
    ensure_finanzas_schema()
    rows = query("SELECT * FROM SAAS_COBROS WHERE COB_ID=?", [cob_id])
    if not rows:
        return {'success': False, 'error': 'Cobro no encontrado'}
    cob = rows[0]
    if (cob.get('COB_ESTATUS') or '').upper() not in ('PAGADO', 'COMPLETADO'):
        return {'success': False, 'error': 'El cobro no esta pagado'}
    emp_id = cob['EMP_ID']
    monto = float(cob.get('COB_MONTO') or 0)
    scf = _scf(cob_id)
    if scf and scf.get('SCF_ESTATUS') == 'TIMBRADA':
        return {'success': True, 'scf_id': scf['SCF_ID'], 'uuid': scf.get('SCF_UUID'), 'estatus': 'TIMBRADA', 'ya_existia': True}
    if not scf:
        execute("INSERT INTO SAAS_CFDI (COB_ID, EMP_ID, SCF_ESTATUS, SCF_TOTAL) VALUES (?, ?, 'PENDIENTE', ?)", [cob_id, emp_id, monto])
        scf = _scf(cob_id)
    scf_id = scf['SCF_ID']

    def pendiente(motivo, estatus='PENDIENTE'):
        execute("UPDATE SAAS_CFDI SET SCF_ESTATUS=?, SCF_MOTIVO=?, SCF_INTENTOS=COALESCE(SCF_INTENTOS,0)+1 WHERE SCF_ID=?",
                [estatus, motivo[:500], scf_id])
        return {'success': False, 'pendiente': estatus == 'PENDIENTE', 'scf_id': scf_id, 'estatus': estatus, 'error': motivo}

    if monto <= 0:
        return pendiente('El cobro no tiene monto')
    client = platform_client()
    if not client:
        return pendiente('Falta PLATFORM_FACTURAPI_API_KEY: el CFDI de la mensualidad queda pendiente')
    rec = _receptor_tenant(emp_id)
    from paises import pais_empresa
    pais_tenant = pais_empresa(emp_id)
    if pais_tenant != 'MX':
        # Cliente extranjero (lanzamiento mundial): CFDI de exportacion de servicios.
        return _cfdi_mensualidad_extranjero(cob, scf_id, rec, pais_tenant, client, pendiente, tipo_cambio)
    rfc = normalizar_rfc(rec['rfc'])
    if es_rfc_generico(rfc):
        return pendiente('El tenant no tiene RFC capturado en sus datos fiscales')
    err = validar_receptor(rfc, rec['razon'], rec['regimen'], rec['cp'], 'G03')
    if err:
        return pendiente(f'Datos fiscales del tenant incompletos: {err}')

    fecha = str(cob.get('COB_FECHA_COBRO') or '')[:7]
    plan = rec['plan'] or 'SaaS'
    customer = {'legal_name': rec['razon'], 'tax_id': rfc, 'tax_system': rec['regimen'], 'address': {'zip': rec['cp']}}
    if rec['email']:
        customer['email'] = rec['email']
    payload = {
        'customer': customer,
        'items': [{'quantity': 1, 'product': {
            'description': f'Suscripcion LastMile Platform plan {plan}' + (f' periodo {fecha}' if fecha else ''),
            'product_key': os.environ.get('PLATFORM_CFDI_PRODUCT_KEY', PLATFORM_PRODUCT_KEY_DEFAULT),
            'unit_key': 'E48', 'price': monto, 'tax_included': True,  # precios publicados con IVA incluido
            'taxes': [{'type': 'IVA', 'rate': 0.16}]}}],
        'payment_form': FORMA_PAGO_SAAS.get((cob.get('COB_METODO_PAGO') or '').upper(), '03'),
        'payment_method': 'PUE',
        'use': 'G03',
        'series': os.environ.get('PLATFORM_CFDI_SERIE', 'SAAS'),
        'folio_number': int(scf_id),
    }
    try:
        inv = client.create_invoice(payload)
    except FacturapiError as e:
        return pendiente(f'FacturAPI: {e.message}', 'ERROR')
    inv_id = inv.get('id')
    xml = None
    pdf_ref = f'facturapi:{inv_id}'
    try:
        xml = client.download_xml(inv_id)
    except FacturapiError:
        pass
    try:
        pdf = client.download_pdf(inv_id)
        from storage_service import upload_privado
        pdf_ref = upload_privado(pdf, 'application/pdf', f'saas/emp{emp_id}/cob{cob_id}_{inv.get("uuid") or inv_id}.pdf') or pdf_ref
    except Exception:
        pass
    execute("""UPDATE SAAS_CFDI SET SCF_ESTATUS='TIMBRADA', SCF_MOTIVO=NULL, SCF_MODO=?, SCF_FACTURAPI_ID=?, SCF_UUID=?,
            SCF_SERIE=?, SCF_FOLIO=?, SCF_XML=?, SCF_PDF_URL=?, SCF_FECHA_TIMBRADO=?, SCF_TOTAL=?,
            SCF_INTENTOS=COALESCE(SCF_INTENTOS,0)+1 WHERE SCF_ID=?""",
            [client.mode, inv_id, inv.get('uuid'), inv.get('series') or payload['series'],
             str(inv.get('folio_number') or scf_id), xml, pdf_ref, _ahora(), float(inv.get('total') or monto), scf_id])
    try:
        execute("UPDATE SAAS_COBROS SET COB_FACTURA_ID=? WHERE COB_ID=?", [scf_id, cob_id])
    except Exception:
        pass
    return {'success': True, 'scf_id': scf_id, 'uuid': inv.get('uuid'), 'estatus': 'TIMBRADA', 'mode': client.mode}


def _cfdi_mensualidad_extranjero(cob, scf_id, rec, pais, client, pendiente, tipo_cambio=None):
    """CFDI de la mensualidad a un cliente en el extranjero. El dueno de la
    plataforma es contribuyente mexicano: todo ingreso lleva CFDI, y al cliente
    extranjero se le emite con RFC generico XEXX010101000 (FacturAPI lo pone al
    mandar el pais del cliente), su numero fiscal como NumRegIdTrib, uso S01 y
    regimen 616. IVA: tasa 0% por exportacion de servicios (art. 29 LIVA) salvo
    que PLATFORM_CFDI_IVA_EXTRANJERO diga otra cosa (lo confirma el contador).
    Un cobro en otra moneda necesita el tipo de cambio del dia del pago."""
    from paises import ISO3
    cob_id, emp_id = cob['COB_ID'], cob['EMP_ID']
    monto = float(cob.get('COB_MONTO') or 0)
    moneda = (cob.get('COB_MONEDA') or 'MXN').upper()
    if not rec.get('razon'):
        try:
            emp = query("SELECT EMP_NOMBRE FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
            rec['razon'] = (emp[0].get('EMP_NOMBRE') or '') if emp else ''
        except Exception:
            pass
    if not rec.get('razon'):
        return pendiente('El cliente extranjero no tiene nombre o razon social')
    cambio = None
    if moneda != 'MXN':
        try:
            cambio = float(tipo_cambio) if tipo_cambio not in (None, '') else None
        except (TypeError, ValueError):
            cambio = None
        if not cambio or cambio <= 0:
            return pendiente(f'Cobro en {moneda}: captura el tipo de cambio del dia del pago para timbrar el CFDI')
    try:
        iva = float(os.environ.get('PLATFORM_CFDI_IVA_EXTRANJERO', '0') or 0)
    except ValueError:
        iva = 0.0
    customer = {'legal_name': rec['razon'], 'tax_system': '616', 'address': {'country': ISO3.get(pais, pais)}}
    if rec.get('rfc'):
        customer['tax_id'] = rec['rfc']
    if rec.get('email'):
        customer['email'] = rec['email']
    fecha = str(cob.get('COB_FECHA_COBRO') or '')[:7]
    plan = rec.get('plan') or 'SaaS'
    payload = {
        'customer': customer,
        'items': [{'quantity': 1, 'product': {
            'description': f'Suscripcion LastMile Platform plan {plan}' + (f' periodo {fecha}' if fecha else ''),
            'product_key': os.environ.get('PLATFORM_CFDI_PRODUCT_KEY', PLATFORM_PRODUCT_KEY_DEFAULT),
            'unit_key': 'E48', 'price': monto, 'tax_included': iva > 0,
            'taxes': [{'type': 'IVA', 'rate': iva}]}}],
        'payment_form': FORMA_PAGO_SAAS.get((cob.get('COB_METODO_PAGO') or '').upper(), '03'),
        'payment_method': 'PUE', 'use': 'S01',
        'series': os.environ.get('PLATFORM_CFDI_SERIE', 'SAAS'), 'folio_number': int(scf_id),
    }
    if moneda != 'MXN':
        payload['currency'] = moneda
        payload['exchange'] = cambio
    try:
        inv = client.create_invoice(payload)
    except FacturapiError as e:
        return pendiente(f'FacturAPI: {e.message}', 'ERROR')
    inv_id = inv.get('id')
    xml = None
    try:
        xml = client.download_xml(inv_id)
    except FacturapiError:
        pass
    execute("""UPDATE SAAS_CFDI SET SCF_ESTATUS='TIMBRADA', SCF_MOTIVO=NULL, SCF_MODO=?, SCF_FACTURAPI_ID=?, SCF_UUID=?,
            SCF_SERIE=?, SCF_FOLIO=?, SCF_XML=?, SCF_PDF_URL=?, SCF_FECHA_TIMBRADO=?, SCF_TOTAL=?,
            SCF_INTENTOS=COALESCE(SCF_INTENTOS,0)+1 WHERE SCF_ID=?""",
            [client.mode, inv_id, inv.get('uuid'), inv.get('series') or payload['series'],
             str(inv.get('folio_number') or scf_id), xml, f'facturapi:{inv_id}', _ahora(),
             float(inv.get('total') or monto), scf_id])
    try:
        execute("UPDATE SAAS_COBROS SET COB_FACTURA_ID=? WHERE COB_ID=?", [scf_id, cob_id])
    except Exception:
        pass
    return {'success': True, 'scf_id': scf_id, 'uuid': inv.get('uuid'), 'estatus': 'TIMBRADA', 'mode': client.mode,
            'extranjero': True}


def emitir_cfdi_mensualidades_pendientes(limite=50):
    """Barrido: todo cobro SaaS pagado sin CFDI timbrado se intenta emitir."""
    ensure_finanzas_schema()
    rows = query("""SELECT C.COB_ID FROM SAAS_COBROS C LEFT JOIN SAAS_CFDI S ON S.COB_ID = C.COB_ID
                    WHERE C.COB_ESTATUS IN ('PAGADO','COMPLETADO') AND C.COB_MONTO > 0
                    AND (S.SCF_ID IS NULL OR S.SCF_ESTATUS <> 'TIMBRADA')
                    ORDER BY C.COB_ID LIMIT ?""", [int(limite)])
    res = {'procesados': 0, 'timbrados': 0, 'pendientes': 0, 'errores': 0, 'detalle': []}
    for r in rows:
        out = emitir_cfdi_mensualidad(r['COB_ID'])
        res['procesados'] += 1
        if out.get('success'):
            res['timbrados'] += 1
        elif out.get('estatus') == 'ERROR':
            res['errores'] += 1
        else:
            res['pendientes'] += 1
        res['detalle'].append({'cob_id': r['COB_ID'], 'estatus': out.get('estatus'), 'motivo': out.get('error')})
    return res


def listar_cfdi_saas(limite=200, emp_id=None):
    """Cobros SaaS pagados con su CFDI (o sin emitir) para el panel saas."""
    ensure_finanzas_schema()
    sql = """SELECT C.COB_ID, C.EMP_ID, E.EMP_NOMBRE, C.COB_MONTO, C.COB_METODO_PAGO, C.COB_FECHA_COBRO,
                    COALESCE(S.SCF_ESTATUS, 'SIN_EMITIR') AS SCF_ESTATUS, S.SCF_ID, S.SCF_MOTIVO, S.SCF_UUID,
                    S.SCF_MODO, S.SCF_SERIE, S.SCF_FOLIO, S.SCF_FECHA_TIMBRADO
             FROM SAAS_COBROS C
             LEFT JOIN SAAS_CFDI S ON S.COB_ID = C.COB_ID
             LEFT JOIN EMPRESAS E ON E.EMP_ID = C.EMP_ID
             WHERE C.COB_ESTATUS IN ('PAGADO','COMPLETADO')"""
    params = []
    if emp_id is not None:
        sql += " AND C.EMP_ID = ?"
        params.append(emp_id)
    sql += " ORDER BY C.COB_ID DESC LIMIT ?"
    return query(sql, params + [int(limite)])


def obtener_archivo_saas(scf_id, formato, emp_id=None):
    """XML/PDF del CFDI de una mensualidad. emp_id limita al tenant (admin del tenant)."""
    rows = query("SELECT * FROM SAAS_CFDI WHERE SCF_ID=?", [scf_id])
    if not rows or (emp_id is not None and int(rows[0]['EMP_ID']) != int(emp_id)):
        return None, None, 'CFDI no encontrado'
    s = rows[0]
    if s.get('SCF_ESTATUS') != 'TIMBRADA':
        return None, None, 'El CFDI de esta mensualidad aun no se emite'
    nombre = f'{s.get("SCF_SERIE") or "SAAS"}-{s.get("SCF_FOLIO") or scf_id}'
    client = platform_client()
    if formato == 'xml':
        xml = s.get('SCF_XML')
        if not xml and client and s.get('SCF_FACTURAPI_ID'):
            try:
                xml = client.download_xml(s['SCF_FACTURAPI_ID'])
                execute("UPDATE SAAS_CFDI SET SCF_XML=? WHERE SCF_ID=?", [xml, scf_id])
            except FacturapiError as e:
                return None, None, e.message[:200]
        return (xml.encode('utf-8'), nombre + '.xml', None) if xml else (None, None, 'XML no disponible')
    ref = s.get('SCF_PDF_URL') or ''
    if ref.startswith('supabase:'):
        from storage_service import download_privado
        data = download_privado(ref)
        if data:
            return data, nombre + '.pdf', None
    if client and s.get('SCF_FACTURAPI_ID'):
        try:
            return client.download_pdf(s['SCF_FACTURAPI_ID']), nombre + '.pdf', None
        except FacturapiError as e:
            return None, None, e.message[:200]
    return None, None, 'PDF no disponible'
