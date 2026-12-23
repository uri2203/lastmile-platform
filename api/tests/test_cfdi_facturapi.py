"""CFDI 4.0 con FacturAPI v2 (requests mockeado, sin red).

Cubre: payload v2 correcto, publico en general 616/S01, XML/PDF guardados en la
misma fila, cancelacion con id interno + motivo SAT, modo PRUEBA honesto (misma
fila, marcada), totales calculados en el servidor, /api/cfdi/status solo admin,
llave fiscal enmascarada y CFDI de la mensualidad SaaS.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from db import query, execute  # noqa: E402

RFC_CLIENTE = 'EKU9003173C9'


class _Resp:
    def __init__(self, status, data=None, content=None):
        self.status_code = status
        self._data = data if data is not None else {}
        self.content = content if content is not None else json.dumps(self._data).encode()
        self.text = self.content.decode('utf-8', 'replace') if isinstance(self.content, bytes) else str(self.content)

    def json(self):
        return self._data


class FakeFacturapi:
    """Router minimo de FacturAPI v2 para requests.request."""

    def __init__(self):
        self.calls = []
        self.n = 0
        self.create_status = 200
        self.create_error = None
        self.cancel_response = {'status': 'canceled', 'cancellation_status': 'accepted'}
        self.get_response = {'status': 'canceled', 'cancellation_status': 'accepted'}

    def __call__(self, method, url, headers=None, json=None, params=None, timeout=None, **kw):
        self.calls.append({'method': method, 'url': url, 'json': json, 'params': params, 'headers': headers or {}})
        path = url.replace('https://www.facturapi.io/v2', '')
        if method == 'POST' and path == '/invoices':
            if self.create_error:
                return _Resp(self.create_status, {'message': self.create_error})
            self.n += 1
            return _Resp(200, {'id': f'inv_{self.n}', 'uuid': f'UUID-REAL-{self.n}', 'status': 'valid',
                               'cancellation_status': 'none', 'total': 116.0,
                               'folio_number': json.get('folio_number'), 'series': json.get('series'),
                               'stamp': {'date': '2026-12-23T10:00:00'},
                               'verification_url': 'https://verificacfdi.facturaelectronica.sat.gob.mx/x'})
        if method == 'GET' and path.endswith('/xml'):
            return _Resp(200, content=b'<?xml version="1.0"?><cfdi:Comprobante Version="4.0"/>')
        if method == 'GET' and path.endswith('/pdf'):
            return _Resp(200, content=b'%PDF-1.4 factura real')
        if method == 'DELETE' and path.startswith('/invoices/'):
            return _Resp(200, dict(self.cancel_response, id=path.split('/')[-1]))
        if method == 'GET' and path.startswith('/invoices/'):
            return _Resp(200, dict(self.get_response, id=path.split('/')[-1]))
        if method == 'GET' and path in ('/organizations/me', '/invoices'):
            return _Resp(200, {'legal': {'legal_name': 'TRANSPORTES DEMO'}})
        return _Resp(404, {'message': 'not found'})


def _login(client, user, pw):
    r = client.post('/api/auth/login', json={'user': user, 'pass': pw})
    return {'Authorization': 'Bearer ' + r.get_json()['token'], 'Content-Type': 'application/json'}


@pytest.fixture
def emisor(client, auth_headers):
    """Datos fiscales del tenant 1 + folios + sin llave de tenant (cada prueba elige)."""
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    prev_cfg = query("SELECT * FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=1")
    execute("DELETE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=1")
    r = client.put('/api/cfdi/empresa-fiscal', headers=auth_headers, json={
        'rfc': 'TDE200101AB1', 'razonSocial': 'TRANSPORTES DEMO', 'regimenFiscal': '601', 'codigoPostal': '06600',
        'email': 'facturas@demo.mx'})
    assert r.status_code == 200
    if not query("SELECT 1 FROM CFDI_FOLIOS WHERE EMP_ID=1 AND FOL_ESTATUS='ACTIVO'"):
        execute("INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) VALUES (1,'A',1,100000,'ACTIVO')")
    execute("UPDATE CFDI_FOLIOS SET FOL_FINAL=100000 WHERE EMP_ID=1")
    yield
    execute("DELETE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=1")
    for c in prev_cfg:
        execute("INSERT INTO TENANT_FISCAL_CONFIG (EMP_ID, TFC_COUNTRY_CODE, TFC_PROVIDER, TFC_API_KEY, TFC_BASE_URL, TFC_TEST_MODE) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [1, c.get('TFC_COUNTRY_CODE'), c.get('TFC_PROVIDER'), c.get('TFC_API_KEY'), c.get('TFC_BASE_URL'),
                 c.get('TFC_TEST_MODE')])


@pytest.fixture
def sin_llave(emisor, monkeypatch):
    monkeypatch.delenv('FACTURAPI_API_KEY', raising=False)
    import requests

    def no_red(*a, **k):
        raise AssertionError('en modo prueba no se debe llamar a FacturAPI')
    monkeypatch.setattr(requests, 'request', no_red)


@pytest.fixture
def facturapi(emisor, monkeypatch):
    monkeypatch.setenv('FACTURAPI_API_KEY', 'sk_live_TEST_NO_REAL')
    import requests
    fake = FakeFacturapi()
    monkeypatch.setattr(requests, 'request', fake)
    return fake


def _pedido(total=116.0, email='cliente.cfdi@demo.mx'):
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 ORDER BY PED_ID LIMIT 1")[0]['PED_ID']
    # Pedido PAGADO con tarjeta: con los datos fiscales reales de #43 un pedido sin
    # pagar se factura PPD con forma 99, y estas pruebas esperan PUE / 04.
    execute("UPDATE PEDIDOS SET PED_COSTO_TOTAL=?, PED_CLIENTE_EMAIL=?, PED_FORMA_PAGO='TARJETA', PED_PAGO_ESTATUS='PAGADO', "
            "CLI_ID=NULL WHERE PED_ID=?", [total, email, ped])
    execute("UPDATE CFDI_FACTURAS SET FAC_ESTATUS='CANCELADA' WHERE EMP_ID=1 AND FAC_PED_ID=?", [ped])
    return ped


def _factura_manual(client, h, **extra):
    body = {'receptorRfc': RFC_CLIENTE, 'receptorRazon': 'ESCUELA KEMPER URGATE', 'receptorRegimen': '601',
            'receptorCp': '26015', 'receptorUsoCfdi': 'G03', 'receptorEmail': 'pagos@kemper.mx', 'formaPago': '03',
            'conceptos': [{'descripcion': 'Envio express', 'cantidad': 2, 'precioUnitario': 100}]}
    body.update(extra)
    r = client.post('/api/cfdi/facturas', headers=h, json=body)
    assert r.status_code == 200, r.get_json()
    return r.get_json()['fac_id']


def _fac(fac_id):
    return query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=?", [fac_id])[0]


# ---------------------------------------------------------------- alta
class TestAltaFactura:
    def test_totales_se_calculan_en_servidor(self, client, auth_headers, sin_llave):
        fac_id = _factura_manual(client, auth_headers, subtotal=1, iva=0, total=1)
        f = _fac(fac_id)
        assert (f['FAC_SUBTOTAL'], f['FAC_TOTAL_IVA'], f['FAC_TOTAL']) == (200.0, 32.0, 232.0)
        assert f['FAC_ESTATUS'] == 'PENDIENTE'

    def test_desde_pedido_iva_incluido(self, client, auth_headers, sin_llave):
        ped = _pedido(116.0)
        r = client.post('/api/cfdi/facturas', headers=auth_headers, json={'pedId': ped, 'total': 1})
        assert r.status_code == 200, r.get_json()
        f = _fac(r.get_json()['fac_id'])
        assert (f['FAC_SUBTOTAL'], f['FAC_TOTAL_IVA'], f['FAC_TOTAL']) == (100.0, 16.0, 116.0)
        assert f['FAC_PED_ID'] == ped
        assert f['FAC_FORMA_PAGO'] == '04'  # pedido pagado con tarjeta
        # publico en general (sin RFC capturado): 616 / S01 / CP del emisor
        assert (f['FAC_RECEPTOR_RFC'], f['FAC_RECEPTOR_REGIMEN'], f['FAC_RECEPTOR_USO_CFDI'], f['FAC_RECEPTOR_CP']) == \
            ('XAXX010101000', '616', 'S01', '06600')
        dup = client.post('/api/cfdi/facturas', headers=auth_headers, json={'pedId': ped})
        assert dup.status_code == 409

    def test_validaciones(self, client, auth_headers, sin_llave):
        r = client.post('/api/cfdi/facturas', headers=auth_headers, json={
            'receptorRfc': RFC_CLIENTE, 'receptorRazon': 'X', 'receptorRegimen': '999', 'receptorCp': '26015',
            'conceptos': [{'descripcion': 'a', 'cantidad': 1, 'precioUnitario': 10}]})
        assert r.status_code == 400 and 'Regimen' in r.get_json()['error']
        r = client.post('/api/cfdi/facturas', headers=auth_headers, json={'receptorRfc': RFC_CLIENTE, 'conceptos': []})
        assert r.status_code == 400

    def test_solo_admin_crea(self, client, auth_headers_operador, sin_llave):
        r = client.post('/api/cfdi/facturas', headers=auth_headers_operador, json={})
        assert r.status_code == 403


# ---------------------------------------------------------------- timbrado real
class TestTimbradoFacturapi:
    def test_payload_v2_y_xml_pdf_en_la_misma_fila(self, client, auth_headers, facturapi):
        fac_id = _factura_manual(client, auth_headers)
        n0 = query("SELECT COUNT(*) AS N FROM CFDI_FACTURAS WHERE EMP_ID=1")[0]['N']
        r = client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        assert r.status_code == 200, r.get_json()
        body = r.get_json()
        assert body['success'] and body['uuid'] == 'UUID-REAL-1' and body['mode'] == 'production'
        post = [c for c in facturapi.calls if c['method'] == 'POST'][0]
        assert post['url'] == 'https://www.facturapi.io/v2/invoices'
        assert post['headers']['Authorization'] == 'Bearer sk_live_TEST_NO_REAL'
        p = post['json']
        assert p['customer'] == {'legal_name': 'ESCUELA KEMPER URGATE', 'tax_id': RFC_CLIENTE, 'tax_system': '601',
                                 'address': {'zip': '26015'}, 'email': 'pagos@kemper.mx'}
        item = p['items'][0]
        assert item['quantity'] == 2
        assert item['product']['product_key'] == '78102203'
        assert item['product']['unit_key'] == 'E48'
        assert item['product']['price'] == 100
        assert item['product']['tax_included'] is False
        assert item['product']['taxes'] == [{'type': 'IVA', 'rate': 0.16}]
        assert (p['payment_form'], p['payment_method'], p['use']) == ('03', 'PUE', 'G03')
        f = _fac(fac_id)
        assert isinstance(p['folio_number'], int) and p['folio_number'] == int(f['FAC_FOLIO'])
        assert p['series'] == f['FAC_SERIE']
        # descargas de XML y PDF
        urls = [c['url'] for c in facturapi.calls if c['method'] == 'GET']
        assert 'https://www.facturapi.io/v2/invoices/inv_1/xml' in urls
        assert 'https://www.facturapi.io/v2/invoices/inv_1/pdf' in urls
        # misma fila, sin duplicados
        assert query("SELECT COUNT(*) AS N FROM CFDI_FACTURAS WHERE EMP_ID=1")[0]['N'] == n0
        assert f['FAC_ESTATUS'] == 'TIMBRADA'
        assert f['FAC_UUID'] == 'UUID-REAL-1'
        assert f['FAC_FACTURAPI_ID'] == 'inv_1'
        assert f['FAC_MODO'] == 'PRODUCCION'
        assert 'Comprobante' in f['FAC_XML_TIMBRADO']
        assert f['FAC_PDF_URL'] == 'facturapi:inv_1'  # sin storage configurado: se sirve desde FacturAPI
        # el boton PDF tiene destino
        pdf = client.get(f'/api/cfdi/facturas/{fac_id}/pdf', headers=auth_headers)
        assert pdf.status_code == 200 and pdf.data.startswith(b'%PDF')
        xml = client.get(f'/api/cfdi/facturas/{fac_id}/xml', headers=auth_headers)
        assert xml.status_code == 200 and b'Comprobante' in xml.data
        # no se vuelve a timbrar
        again = client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        assert again.status_code == 409

    def test_publico_en_general_616_s01(self, client, auth_headers, facturapi):
        fac_id = _factura_manual(client, auth_headers, receptorRfc='XAXX010101010', receptorRazon='PUBLICO EN GENERAL',
                                 receptorRegimen='601', receptorUsoCfdi='G03', receptorCp='99999')
        r = client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        assert r.status_code == 200, r.get_json()
        p = [c for c in facturapi.calls if c['method'] == 'POST'][0]['json']
        assert p['customer']['tax_id'] == 'XAXX010101000'
        assert p['customer']['tax_system'] == '616'
        assert p['use'] == 'S01'
        assert p['customer']['address']['zip'] == '06600'  # CP del emisor
        assert p['global']['periodicity'] == 'month'

    def test_rechazo_del_pac_no_marca_timbrada(self, client, auth_headers, facturapi):
        facturapi.create_status, facturapi.create_error = 400, 'El RFC del receptor no esta en la lista del SAT'
        fac_id = _factura_manual(client, auth_headers)
        r = client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        assert r.status_code == 400
        assert 'lista del SAT' in r.get_json()['error']
        f = _fac(fac_id)
        assert f['FAC_ESTATUS'] == 'PENDIENTE' and not f['FAC_UUID']

    def test_timbrado_de_pedido_usa_datos_de_la_factura(self, client, auth_headers, facturapi):
        ped = _pedido(500.0)
        r = client.post('/api/cfdi/facturas', headers=auth_headers, json={
            'pedId': ped, 'receptorRfc': RFC_CLIENTE, 'receptorRazon': 'ESCUELA KEMPER URGATE', 'receptorRegimen': '601',
            'receptorCp': '26015', 'conceptos': [{'descripcion': 'Concepto capturado', 'cantidad': 1, 'precioUnitario': 58}],
            'ivaIncluido': True})
        fac_id = r.get_json()['fac_id']
        client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        item = [c for c in facturapi.calls if c['method'] == 'POST'][0]['json']['items'][0]
        assert item['product']['description'] == 'Concepto capturado'
        assert item['product']['price'] == 58 and item['product']['tax_included'] is True


# ---------------------------------------------------------------- cancelacion
class TestCancelacion:
    def _timbrada(self, client, h):
        fac_id = _factura_manual(client, h)
        assert client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=h, json={}).status_code == 200
        return fac_id

    def test_cancela_con_id_interno_y_motivo_sat(self, client, auth_headers, facturapi):
        fac_id = self._timbrada(client, auth_headers)
        facturapi.cancel_response = {'status': 'valid', 'cancellation_status': 'pending'}
        r = client.post(f'/api/cfdi/facturas/{fac_id}/cancelar', headers=auth_headers, json={'motivo': '02'})
        assert r.status_code == 200
        assert r.get_json()['estatus'] == 'CANCELACION_PENDIENTE'
        d = [c for c in facturapi.calls if c['method'] == 'DELETE'][0]
        assert d['url'] == 'https://www.facturapi.io/v2/invoices/inv_1'
        assert d['params'] == {'motive': '02'}
        assert _fac(fac_id)['FAC_ESTATUS'] == 'CANCELACION_PENDIENTE'
        # el receptor acepta: refrescar refleja el estado real
        r = client.post(f'/api/cfdi/facturas/{fac_id}/estado', headers=auth_headers, json={})
        assert r.get_json()['estatus'] == 'CANCELADA'
        assert _fac(fac_id)['FAC_ESTATUS'] == 'CANCELADA'

    def test_motivo_01_lleva_sustitucion(self, client, auth_headers, facturapi):
        fac_id = self._timbrada(client, auth_headers)
        r = client.post(f'/api/cfdi/facturas/{fac_id}/cancelar', headers=auth_headers, json={'motivo': '01'})
        assert r.status_code == 400
        nueva = self._timbrada(client, auth_headers)
        r = client.post(f'/api/cfdi/facturas/{fac_id}/cancelar', headers=auth_headers,
                        json={'motivo': '01', 'sustituyeFacId': nueva})
        assert r.status_code == 200 and r.get_json()['estatus'] == 'CANCELADA'
        d = [c for c in facturapi.calls if c['method'] == 'DELETE'][-1]
        assert d['params'] == {'motive': '01', 'substitution': 'inv_2'}
        assert _fac(fac_id)['FAC_UUID_SUSTITUCION'] == 'UUID-REAL-2'

    def test_motivo_libre_rechazado(self, client, auth_headers, facturapi):
        fac_id = self._timbrada(client, auth_headers)
        r = client.post(f'/api/cfdi/facturas/{fac_id}/cancelar', headers=auth_headers, json={'motivo': 'me equivoque'})
        assert r.status_code == 400
        assert not [c for c in facturapi.calls if c['method'] == 'DELETE']


# ---------------------------------------------------------------- modo prueba
class TestModoPrueba:
    def test_misma_fila_marcada_prueba_y_cancelar_actualiza(self, client, auth_headers, sin_llave):
        fac_id = _factura_manual(client, auth_headers)
        n0 = query("SELECT COUNT(*) AS N FROM CFDI_FACTURAS WHERE EMP_ID=1")[0]['N']
        r = client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        body = r.get_json()
        assert r.status_code == 200 and body['mode'] == 'mock' and body['prueba'] is True
        assert 'validez fiscal' in body['message']
        assert query("SELECT COUNT(*) AS N FROM CFDI_FACTURAS WHERE EMP_ID=1")[0]['N'] == n0
        f = _fac(fac_id)
        assert f['FAC_ESTATUS'] == 'TIMBRADA' and f['FAC_MODO'] == 'PRUEBA' and f['FAC_UUID'] == body['uuid']
        assert f['FAC_TOTAL'] == 232.0  # los datos de la factura capturada, no los del pedido
        lista = client.get('/api/cfdi/facturas', headers=auth_headers).get_json()['data']
        assert [x for x in lista if x['FAC_ID'] == fac_id][0]['PRUEBA'] is True
        xml = client.get(f'/api/cfdi/facturas/{fac_id}/xml', headers=auth_headers)
        assert b'SIN VALIDEZ FISCAL' in xml.data
        pdf = client.get(f'/api/cfdi/facturas/{fac_id}/pdf', headers=auth_headers)
        assert pdf.data.startswith(b'%PDF') and 'PRUEBA' in pdf.headers['Content-Disposition']
        r = client.post(f'/api/cfdi/facturas/{fac_id}/cancelar', headers=auth_headers, json={'motivo': '02'})
        assert r.status_code == 200 and r.get_json()['mode'] == 'mock'
        assert _fac(fac_id)['FAC_ESTATUS'] == 'CANCELADA'

    def test_export_xml_zip(self, client, auth_headers, sin_llave):
        fac_id = _factura_manual(client, auth_headers)
        client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        r = client.get('/api/cfdi/facturas/export-xml', headers=auth_headers)
        assert r.status_code == 200 and r.data[:2] == b'PK'


# ---------------------------------------------------------------- status / roles / llave
class TestStatusYConfig:
    def test_status_solo_admin_y_sin_detalle_interno(self, client, auth_headers, emisor, monkeypatch):
        chofer = _login(client, 'chofer1', 'chof123')
        assert client.get('/api/cfdi/status', headers=chofer).status_code == 403
        monkeypatch.delenv('FACTURAPI_API_KEY', raising=False)
        d = client.get('/api/cfdi/status', headers=auth_headers).get_json()['data']
        assert d['mode'] == 'mock' and d['configured'] is False
        monkeypatch.setenv('FACTURAPI_API_KEY', 'sk_test_x')
        import cfdi_service

        def boom(*a, **k):
            raise RuntimeError('psycopg2 detalle interno /var/secret')
        monkeypatch.setattr(cfdi_service.CFDIService, 'get_status', boom)
        r = client.get('/api/cfdi/status', headers=auth_headers)
        assert r.status_code == 500 and 'secret' not in r.get_data(as_text=True)

    def test_status_verifica_llave_real(self, client, auth_headers, facturapi):
        d = client.get('/api/cfdi/status', headers=auth_headers).get_json()['data']
        assert d['configured'] is True and d['ok'] is True and d['mode'] == 'production'

    def test_llave_fiscal_enmascarada_y_solo_admin(self, client, auth_headers, emisor):
        chofer = _login(client, 'chofer1', 'chof123')
        client.put('/api/fiscal/config', headers=auth_headers, json={'country_code': 'MX', 'api_key': 'sk_live_SECRETO1234'})
        assert client.get('/api/fiscal/config', headers=chofer).status_code == 403
        cfg = client.get('/api/fiscal/config', headers=auth_headers).get_json()['config']
        assert 'SECRETO' not in cfg['TFC_API_KEY'] and cfg['TFC_API_KEY'].endswith('1234')
        # reenviar la mascara no borra la llave
        client.put('/api/fiscal/config', headers=auth_headers, json={'country_code': 'MX', 'api_key': cfg['TFC_API_KEY']})
        # Desde #45 la llave se guarda CIFRADA: se compara ya descifrada.
        from field_crypto import decrypt, is_encrypted
        guardada = query("SELECT TFC_API_KEY FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=1")[0]['TFC_API_KEY']
        assert is_encrypted(guardada) and decrypt(guardada) == 'sk_live_SECRETO1234'

    def test_llave_del_tenant_tiene_prioridad(self, client, auth_headers, facturapi):
        execute("INSERT INTO TENANT_FISCAL_CONFIG (EMP_ID, TFC_COUNTRY_CODE, TFC_PROVIDER, TFC_API_KEY) "
                "VALUES (1, 'MX', 'MEXICO', 'sk_test_DEL_TENANT')")
        fac_id = _factura_manual(client, auth_headers)
        r = client.post(f'/api/cfdi/facturas/{fac_id}/timbrar', headers=auth_headers, json={})
        assert r.get_json()['mode'] == 'test'
        post = [c for c in facturapi.calls if c['method'] == 'POST'][0]
        assert post['headers']['Authorization'] == 'Bearer sk_test_DEL_TENANT'
        assert _fac(fac_id)['FAC_MODO'] == 'SANDBOX'


# ---------------------------------------------------------------- mensualidad SaaS
class TestCfdiMensualidadSaaS:
    def _suscripcion(self):
        # SAAS_COBROS.SUS_ID tiene FK a SAAS_SUSCRIPCIONES: el cobro debe colgar de una suscripcion real.
        sus = query("SELECT MIN(SUS_ID) AS ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=1")
        if sus and sus[0]['ID']:
            return sus[0]['ID']
        plan = query("SELECT MIN(PLAN_ID) AS ID FROM SAAS_PLANES")
        assert plan and plan[0]['ID'], 'no hay planes SaaS sembrados'
        execute("INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO) "
                "VALUES (1, ?, 'ACTIVA', '2026-01-01')", [plan[0]['ID']])
        return query("SELECT MAX(SUS_ID) AS ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=1")[0]['ID']

    def _cobro(self, monto=2499.0):
        sus_id = self._suscripcion()
        execute("INSERT INTO SAAS_COBROS (SUS_ID, EMP_ID, COB_MONTO, COB_CONCEPTO, COB_ESTATUS, COB_METODO_PAGO, "
                "COB_REFERENCIA_PAGO) VALUES (?, 1, ?, 'Pago SaaS', 'PAGADO', 'STRIPE', 'pi_saas_test')",
                [sus_id, monto])
        return query("SELECT MAX(COB_ID) AS ID FROM SAAS_COBROS WHERE EMP_ID=1")[0]['ID']

    def test_sin_llave_queda_pendiente_y_visible(self, client, emisor, monkeypatch):
        monkeypatch.delenv('PLATFORM_FACTURAPI_API_KEY', raising=False)
        from cfdi_service import emitir_cfdi_mensualidad
        cob = self._cobro()
        out = emitir_cfdi_mensualidad(cob)
        assert out['success'] is False and out['pendiente'] is True
        row = query("SELECT * FROM SAAS_CFDI WHERE COB_ID=?", [cob])[0]
        assert row['SCF_ESTATUS'] == 'PENDIENTE' and 'PLATFORM_FACTURAPI_API_KEY' in row['SCF_MOTIVO']
        from create_superadmin import create_or_update_superadmin
        create_or_update_superadmin('superadmin', 'super123')
        sa = _login(client, 'superadmin', 'super123')
        lista = client.get('/api/saas/cfdi', headers=sa).get_json()
        assert lista['configurado'] is False
        assert any(x['COB_ID'] == cob and x['SCF_ESTATUS'] == 'PENDIENTE' for x in lista['data'])
        admin = _login(client, 'admin', 'admin123')
        assert client.get('/api/saas/cfdi', headers=admin).status_code == 403

    def test_con_llave_timbra_al_tenant(self, client, emisor, monkeypatch):
        monkeypatch.setenv('PLATFORM_FACTURAPI_API_KEY', 'sk_live_PLATAFORMA')
        import requests
        fake = FakeFacturapi()
        monkeypatch.setattr(requests, 'request', fake)
        from cfdi_service import emitir_cfdi_mensualidad
        cob = self._cobro(2499.0)
        out = emitir_cfdi_mensualidad(cob)
        assert out['success'] is True and out['estatus'] == 'TIMBRADA'
        post = [c for c in fake.calls if c['method'] == 'POST'][0]
        assert post['headers']['Authorization'] == 'Bearer sk_live_PLATAFORMA'
        p = post['json']
        assert p['customer']['tax_id'] == 'TDE200101AB1' and p['customer']['tax_system'] == '601'
        assert p['customer']['address']['zip'] == '06600'
        prod = p['items'][0]['product']
        assert prod['price'] == 2499.0 and prod['tax_included'] is True and prod['product_key'] == '81112106'
        assert p['payment_form'] == '04'
        # idempotente: no vuelve a timbrar
        out2 = emitir_cfdi_mensualidad(cob)
        assert out2['ya_existia'] is True
        assert len([c for c in fake.calls if c['method'] == 'POST']) == 1
        admin = _login(client, 'admin', 'admin123')
        mias = client.get('/api/billing/facturas-plataforma', headers=admin).get_json()['data']
        assert any(x['COB_ID'] == cob and x['SCF_ESTATUS'] == 'TIMBRADA' for x in mias)
