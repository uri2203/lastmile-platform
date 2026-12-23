"""
LAST MILE DELIVERY - CFDI 4.0 Service
Integration with FacturAPI for Mexican electronic invoicing.
Falls back to mock mode when no API key is configured.
"""

import os
import logging

logger = logging.getLogger('lastmile.cfdi')


class CFDIService:
    def __init__(self):
        self.api_key = os.environ.get('FACTURAPI_API_KEY', '')
        self.enabled = bool(self.api_key)
        self.base_url = 'https://www.facturapi.io/v2'
        self.empresa_data = {}
        self.fiscal_data = {}

        if self.enabled:
            logger.info('[CFDI] FacturAPI configured')
        else:
            logger.info('[CFDI] No FACTURAPI_API_KEY - mock mode')

    def _headers(self):
        return {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json'
        }

    def configure_empresa(self, emp_id):
        """Carga los datos fiscales del emisor.

        Con SELECT *: si la migracion 008 (EMP_REGIMEN_FISCAL, EMP_CP) todavia no
        corrio, el dato llega vacio y se avisa, en vez de reventar el SELECT.
        """
        from db import query
        self.empresa_data = {}
        self.fiscal_data = {}
        try:
            empresa = query("SELECT * FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
            if empresa:
                self.empresa_data = empresa[0]
        except Exception as e:
            logger.warning('[CFDI] No se pudo leer la empresa %s: %s', emp_id, e)
        try:
            fiscal = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id])
            if fiscal:
                self.fiscal_data = fiscal[0]
        except Exception as e:
            logger.warning('[CFDI] No se pudieron leer los datos fiscales de %s: %s', emp_id, e)
        return self.empresa_data

    def _cliente_del_pedido(self, pedido, emp_id):
        """Datos fiscales del receptor. Sin cliente ligado -> publico en general."""
        from db import query
        cli_id = pedido.get('CLI_ID')
        if not cli_id:
            return {}
        try:
            filas = query("SELECT * FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [cli_id, emp_id])
            return filas[0] if filas else {}
        except Exception as e:
            logger.warning('[CFDI] No se pudo leer el cliente %s: %s', cli_id, e)
            return {}

    def _datos_fiscales(self, pedido, emp_id):
        """Emisor, receptor y pago reales. Lanza DatoFiscalFaltante si falta algo."""
        from sat_catalogos import datos_emisor, datos_receptor, datos_pago
        emisor = datos_emisor(getattr(self, 'fiscal_data', {}), self.empresa_data)
        receptor = datos_receptor(self._cliente_del_pedido(pedido, emp_id),
                                  emisor['lugar_expedicion'])
        pago = datos_pago(pedido)
        return emisor, receptor, pago

    def create_customer(self, rfc, nombre, email=None, direccion=None, cp=None,
                        regimen_fiscal=None, uso_cfdi=None):
        """Da de alta al receptor en FacturAPI.

        El regimen y el CP vienen del cliente: antes iban fijos a 601 y 06600 y
        el SAT rechaza el CFDI si no coinciden con su constancia.
        """
        if not self.enabled:
            return {'success': True, 'id': 'mock_customer', 'mode': 'mock'}

        from sat_catalogos import DatoFiscalFaltante, valida_regimen, valida_cp, valida_uso_cfdi
        try:
            regimen = valida_regimen(regimen_fiscal, rfc, 'regimen fiscal del cliente')
            cp = valida_cp(cp, 'codigo postal del cliente')
            uso = valida_uso_cfdi(uso_cfdi or 'G03', regimen) if uso_cfdi else None
        except DatoFiscalFaltante as e:
            return {'success': False, 'error': str(e)}

        try:
            import requests
            payload = {
                'rfc': rfc,
                'nombre': nombre,
                'email': email,
                'regimen_fiscal': regimen,
                'domicilio': {
                    'pais': 'MEX',
                    'cp': cp
                }
            }
            if uso:
                payload['uso_cfdi'] = uso
            if direccion:
                payload['domicilio']['calle'] = direccion

            resp = requests.post(
                f'{self.base_url}/customers',
                headers=self._headers(),
                json=payload,
                timeout=15
            )
            if resp.status_code in (200, 201):
                data = resp.json()
                return {'success': True, 'id': data.get('id')}
            else:
                logger.error(f'[CFDI] Customer create error {resp.status_code}: {resp.text[:200]}')
                return {'success': False, 'error': resp.text[:200]}
        except Exception:
            return {'success': False, 'error': 'Error de facturacion'}

    def create_product(self, nombre, clave=None, precio=0, unidad='H87'):
        """Create a product/service in FacturAPI."""
        if not self.enabled:
            return {'success': True, 'id': 'mock_product', 'mode': 'mock'}

        try:
            import requests
            payload = {
                'clave': clave or 'SERV001',
                'nombre': nombre,
                'unidad': unidad,
                'precio': precio
            }
            resp = requests.post(
                f'{self.base_url}/products',
                headers=self._headers(),
                json=payload,
                timeout=15
            )
            if resp.status_code in (200, 201):
                data = resp.json()
                return {'success': True, 'id': data.get('id')}
            else:
                return {'success': False, 'error': resp.text[:200]}
        except Exception:
            return {'success': False, 'error': 'Error de facturacion'}

    def create_invoice(self, pedido_id, emp_id, fac_id=None):
        """Timbra el CFDI de un pedido.

        fac_id: la factura que ya existe en CFDI_FACTURAS. Sin el se insertaba
        SIEMPRE una fila nueva, asi que timbrar desde el panel dejaba la factura
        duplicada (la original en PENDIENTE y otra TIMBRADA) y los totales de la
        pantalla contaban doble.
        """
        self.configure_empresa(emp_id)

        if not self.enabled:
            return self._mock_invoice(pedido_id, emp_id, fac_id)

        from db import query
        try:
            pedido = query(
                "SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [pedido_id, emp_id]
            )
            if not pedido:
                return {'success': False, 'error': 'Pedido no encontrado'}

            p = pedido[0]

            # Receptor, emisor y pago reales. Si falta un dato que el SAT exige,
            # se avisa y NO se timbra: una factura rechazada le cuesta mas al
            # cliente que no poder emitirla todavia.
            from sat_catalogos import DatoFiscalFaltante
            try:
                emisor, receptor, pago = self._datos_fiscales(p, emp_id)
            except DatoFiscalFaltante as e:
                logger.info('[CFDI] Pedido %s sin datos fiscales completos: %s', pedido_id, e)
                return {'success': False, 'error': str(e), 'dato_faltante': True}

            # Build invoice items
            items = [{
                'quantity': p.get('PED_BULTOS', 1),
                'product': {
                    'clave': 'SERV001',
                    'nombre': 'Servicio de envio/delivery',
                    'unidad': 'H87',
                    'precio': float(p.get('PED_COSTO_TOTAL', 0) or 0) / max(p.get('PED_BULTOS', 1), 1)
                }
            }]

            payload = {
                'customer': {
                    'rfc': receptor['rfc'],
                    'nombre': receptor['nombre'],
                    'email': receptor['email'] or p.get('PED_CLIENTE_EMAIL'),
                    'regimen_fiscal': receptor['regimen_fiscal'],
                    'domicilio': {'pais': 'MEX', 'cp': receptor['cp']}
                },
                'items': items,
                'forma_pago': pago['forma_pago'],
                'metodo_pago': pago['metodo_pago'],
                'regimen_fiscal': emisor['regimen_fiscal'],
                'lugar_expedicion': emisor['lugar_expedicion'],
                'uso_cfdi': receptor['uso_cfdi'],
            }

            import requests
            resp = requests.post(
                f'{self.base_url}/invoices',
                headers=self._headers(),
                json=payload,
                timeout=30
            )

            if resp.status_code in (200, 201):
                data = resp.json()
                # Save to DB
                self._save_cfdi(pedido_id, emp_id, data, p, receptor, pago, fac_id)
                return {
                    'success': True,
                    'uuid': data.get('uuid'),
                    'folio': data.get('folio'),
                    'serie': data.get('serie'),
                    'xml': data.get('xml'),
                    'pdf_url': data.get('pdf_url'),
                    'provider_id': data.get('id'),
                    'tipo': 'TIMBRADA'
                }
            else:
                logger.error(f'[CFDI] Invoice error {resp.status_code}: {resp.text[:300]}')
                return {'success': False, 'error': resp.text[:200]}

        except Exception as e:
            logger.error(f'[CFDI] Exception: {str(e)}')
            return {'success': False, 'error': 'Error de facturacion'}

    def cancel_invoice(self, cfdi_id, emp_id, motivo='Cancelacion'):
        """Cancel a stamped CFDI."""
        if not self.enabled:
            return {'success': True, 'tipo': 'CANCELADA', 'mode': 'mock'}

        from db import query
        try:
            cfdi = query(
                "SELECT FAC_UUID, FAC_SERIE, FAC_FOLIO FROM CFDI_FACTURAS WHERE FAC_ID=? AND EMP_ID=?",
                [cfdi_id, emp_id]
            )
            if not cfdi:
                return {'success': False, 'error': 'CFDI no encontrado'}

            uuid = cfdi[0].get('FAC_UUID')
            if not uuid:
                return {'success': False, 'error': 'UUID no disponible'}

            import requests
            resp = requests.delete(
                f'{self.base_url}/invoices/{uuid}',
                headers=self._headers(),
                json={'motivo': motivo},
                timeout=15
            )

            if resp.status_code in (200, 204):
                from db import execute
                execute(
                    "UPDATE CFDI_FACTURAS SET FAC_ESTATUS='CANCELADA', FAC_MOTIVO_CANCELACION=? WHERE FAC_ID=? AND EMP_ID=?",
                    [motivo, cfdi_id, emp_id]
                )
                return {'success': True, 'tipo': 'CANCELADA'}
            else:
                return {'success': False, 'error': resp.text[:200]}

        except Exception:
            return {'success': False, 'error': 'Error de facturacion'}

    def get_status(self):
        """Check if FacturAPI is configured and responding."""
        if not self.enabled:
            return {'configured': False, 'mode': 'mock', 'message': 'No API key configured'}

        try:
            import requests
            resp = requests.get(
                f'{self.base_url}/company',
                headers=self._headers(),
                timeout=10
            )
            if resp.status_code == 200:
                data = resp.json()
                return {
                    'configured': True,
                    'mode': 'production',
                    'empresa': data.get('name', 'Unknown'),
                    'rfc': data.get('rfc')
                }
            else:
                return {'configured': True, 'mode': 'error', 'message': f'API error {resp.status_code}'}
        except Exception as e:
            return {'configured': True, 'mode': 'error', 'message': str(e)}

    def _mock_invoice(self, pedido_id, emp_id, fac_id=None):
        """Factura simulada (sin FACTURAPI_API_KEY).

        Valida los mismos datos que el timbrado real: si aqui dejara pasar lo que
        el SAT rechaza, en desarrollo "funcionaria" y reventaria en produccion,
        delante del cliente.
        """
        from db import query, execute
        from sat_catalogos import DatoFiscalFaltante
        try:
            pedido = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [pedido_id, emp_id])
            if not pedido:
                return {'success': False, 'error': 'Pedido no encontrado'}

            p = pedido[0]
            try:
                emisor, receptor, pago = self._datos_fiscales(p, emp_id)
            except DatoFiscalFaltante as e:
                logger.info('[CFDI mock] Pedido %s sin datos fiscales completos: %s', pedido_id, e)
                return {'success': False, 'error': str(e), 'dato_faltante': True}

            import uuid as uuid_mod
            mock_uuid = str(uuid_mod.uuid4())
            mock_folio = f'FAC-{emp_id}-{pedido_id}'

            if fac_id:
                execute(
                    "UPDATE CFDI_FACTURAS SET FAC_UUID=?, FAC_ESTATUS='TIMBRADA', "
                    "FAC_RECEPTOR_RAZON=?, FAC_RECEPTOR_RFC=?, FAC_RECEPTOR_REGIMEN=?, "
                    "FAC_RECEPTOR_CP=?, FAC_RECEPTOR_USO_CFDI=?, FAC_FORMA_PAGO=?, FAC_METODO_PAGO=? "
                    "WHERE FAC_ID=? AND EMP_ID=?",
                    [mock_uuid, receptor['nombre'], receptor['rfc'], receptor['regimen_fiscal'],
                     receptor['cp'], receptor['uso_cfdi'], pago['forma_pago'], pago['metodo_pago'],
                     fac_id, emp_id]
                )
                return {'success': True, 'uuid': mock_uuid, 'fac_id': fac_id, 'tipo': 'TIMBRADA',
                        'mode': 'mock', 'receptor': receptor, 'pago': pago,
                        'lugar_expedicion': emisor['lugar_expedicion']}

            execute(
                "INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_PED_ID, FAC_UUID, FAC_FOLIO, FAC_SERIE, "
                "FAC_RECEPTOR_RAZON, FAC_RECEPTOR_RFC, FAC_RECEPTOR_REGIMEN, FAC_RECEPTOR_CP, "
                "FAC_RECEPTOR_USO_CFDI, FAC_FORMA_PAGO, FAC_METODO_PAGO, "
                "FAC_TOTAL, FAC_ESTATUS, FAC_FECHA_EMISION) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'TIMBRADA', NOW())",
                [emp_id, pedido_id, mock_uuid, mock_folio, 'A',
                 receptor['nombre'], receptor['rfc'], receptor['regimen_fiscal'],
                 receptor['cp'], receptor['uso_cfdi'],
                 pago['forma_pago'], pago['metodo_pago'],
                 p.get('PED_COSTO_TOTAL', 0)]
            )

            return {
                'success': True,
                'uuid': mock_uuid,
                'folio': mock_folio,
                'serie': 'A',
                'tipo': 'TIMBRADA',
                'mode': 'mock',
                'receptor': receptor,
                'pago': pago,
                'lugar_expedicion': emisor['lugar_expedicion']
            }
        except Exception:
            return {'success': False, 'error': 'Error de facturacion'}

    def descargar(self, provider_id, formato):
        """Baja el PDF o el XML timbrado del PAC.

        Devuelve (contenido_bytes, error). El id del PAC se guarda desde el
        timbrado (FAC_PROVIDER_ID): el UUID del SAT no sirve para pedirselo.
        """
        if formato not in ('pdf', 'xml'):
            return None, 'Formato no soportado'
        if not self.enabled:
            return None, ('El timbrado esta en modo simulado (sin FACTURAPI_API_KEY), '
                          'asi que no hay archivo del PAC que descargar.')
        if not provider_id:
            return None, ('Esta factura no tiene identificador del PAC: se timbro antes de que se '
                          'guardara, o no se timbro con el proveedor.')
        try:
            import requests
            resp = requests.get(
                f'{self.base_url}/invoices/{provider_id}/{formato}',
                headers={'Authorization': f'Bearer {self.api_key}'},
                timeout=30
            )
            if resp.status_code == 200:
                return resp.content, None
            logger.error('[CFDI] Descarga %s fallo: %s', formato, resp.status_code)
            return None, 'El proveedor no entrego el archivo (codigo %s)' % resp.status_code
        except Exception as e:
            logger.error('[CFDI] Descarga %s error: %s', formato, e)
            return None, 'No se pudo contactar al proveedor de timbrado'

    def _save_cfdi(self, pedido_id, emp_id, data, pedido, receptor=None, pago=None, fac_id=None):
        """Guarda el CFDI con el receptor y el pago que de verdad se timbraron."""
        from db import execute
        from sat_catalogos import RFC_PUBLICO_GENERAL, RAZON_PUBLICO_GENERAL
        receptor = receptor or {}
        pago = pago or {}
        if fac_id:
            try:
                execute(
                    "UPDATE CFDI_FACTURAS SET FAC_UUID=?, FAC_FECHA_TIMBRADO=?, FAC_ESTATUS='TIMBRADA', "
                    "FAC_FORMA_PAGO=?, FAC_METODO_PAGO=?, FAC_XML_TIMBRADO=?, FAC_PROVIDER_ID=?, "
                    "FAC_PDF_URL=? WHERE FAC_ID=? AND EMP_ID=?",
                    [data.get('uuid'), data.get('fecha') or '',
                     pago.get('forma_pago'), pago.get('metodo_pago'),
                     data.get('xml', ''), data.get('id'), data.get('pdf_url') or '',
                     fac_id, emp_id]
                )
            except Exception as e:
                logger.error(f'[CFDI] Save error: {str(e)}')
            return
        try:
            execute(
                "INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_PED_ID, FAC_UUID, FAC_FOLIO, FAC_SERIE, "
                "FAC_RECEPTOR_RAZON, FAC_RECEPTOR_RFC, FAC_FORMA_PAGO, FAC_METODO_PAGO, "
                "FAC_TOTAL, FAC_ESTATUS, FAC_FECHA_EMISION, FAC_XML_TIMBRADO, FAC_PROVIDER_ID) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'TIMBRADA', NOW(), ?, ?)",
                [emp_id, pedido_id,
                 data.get('uuid'),
                 data.get('folio'),
                 data.get('serie'),
                 receptor.get('nombre') or pedido.get('PED_CLIENTE_NOMBRE') or RAZON_PUBLICO_GENERAL,
                 receptor.get('rfc') or RFC_PUBLICO_GENERAL,
                 pago.get('forma_pago'),
                 pago.get('metodo_pago'),
                 float(pedido.get('PED_COSTO_TOTAL', 0) or 0),
                 data.get('xml', ''),
                 data.get('id')]
            )
        except Exception as e:
            logger.error(f'[CFDI] Save error: {str(e)}')


# Singleton
cfdi_service = CFDIService()
