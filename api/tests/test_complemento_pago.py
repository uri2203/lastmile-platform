# -*- coding: utf-8 -*-
"""Complemento de pagos (CFDI tipo P) de facturas PPD: lo promete la web y no
existia."""
import uuid

from db import query, execute
from tests.test_cfdi_facturapi import emisor, sin_llave, facturapi  # noqa: F401  (fixtures)


def _factura_ppd(total=116.0, metodo='PPD'):
    u = str(uuid.uuid4()).upper()
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_FORMA_PAGO, FAC_METODO_PAGO, FAC_SUBTOTAL, "
            "FAC_TOTAL_IVA, FAC_TOTAL, FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON, FAC_RECEPTOR_REGIMEN, FAC_RECEPTOR_CP, "
            "FAC_RECEPTOR_USO_CFDI, FAC_ESTATUS, FAC_UUID, FAC_TIPO) VALUES (1, 'Z', ?, '99', ?, 100, 16, ?, "
            "'EKU9003173C9', 'ESCUELA KEMPER URGATE', '601', '42501', 'G03', 'TIMBRADA', ?, 'I')",
            [uuid.uuid4().hex[:6], metodo, total, u])
    return query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE FAC_UUID=?", [u])[0]['FAC_ID'], u


def test_pago_en_parcialidades_en_modo_prueba(client, auth_headers, sin_llave):  # noqa: F811
    fid, u = _factura_ppd()
    r = client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers,
                    json={'monto': 50, 'formaPago': '03', 'fecha': '2026-12-20'})
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['prueba'] and d['parcialidad'] == 1 and d['saldo_insoluto'] == 66.0
    rep = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=?", [d['fac_id']])[0]
    assert rep['FAC_TIPO'] == 'P' and rep['FAC_ESTATUS'] == 'TIMBRADA' and rep['FAC_RECEPTOR_USO_CFDI'] == 'CP01'
    assert 'TipoDeComprobante="P"' in rep['FAC_XML_TIMBRADO'] and u in rep['FAC_XML_TIMBRADO']
    # segunda parcialidad: liquida
    d2 = client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers, json={}).get_json()
    assert d2['parcialidad'] == 2 and d2['saldo_insoluto'] == 0
    s = client.get(f'/api/cfdi/facturas/{fid}/pagos', headers=auth_headers).get_json()['data']
    assert s['saldo'] == 0 and s['pagado'] == 116.0 and len(s['pagos']) == 2
    # ya pagada
    assert client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers, json={}).status_code == 409


def test_payload_tipo_p_para_facturapi(client, auth_headers, facturapi):  # noqa: F811
    fid, u = _factura_ppd()
    r = client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers,
                    json={'monto': 116, 'formaPago': '04', 'fecha': '2026-12-21'})
    assert r.status_code == 200, r.get_json()
    enviado = [c for c in facturapi.calls if c['method'] == 'POST' and c['url'].endswith('/invoices')][-1]['json']
    assert enviado['type'] == 'P'
    pago = enviado['complements'][0]
    assert pago['type'] == 'pago'
    docto = pago['data'][0]['related_documents'][0]
    assert (docto['uuid'], docto['amount'], docto['installment'], docto['last_balance']) == (u, 116.0, 1, 116.0)
    assert pago['data'][0]['payment_form'] == '04' and enviado['customer']['tax_id'] == 'EKU9003173C9'
    assert r.get_json()['uuid'].startswith('UUID-REAL-')


def test_validaciones(client, auth_headers, sin_llave):  # noqa: F811
    fid, _ = _factura_ppd(metodo='PUE')
    assert client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers, json={}).status_code == 409
    fid, _ = _factura_ppd()
    for cuerpo in ({'monto': 0}, {'monto': 500}, {'formaPago': '99'}, {'fecha': 'ayer'}):
        assert client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers, json=cuerpo).status_code == 400
    assert client.post('/api/cfdi/facturas/999999/pago', headers=auth_headers, json={}).status_code == 404


def test_solo_admin(client, auth_headers_operador, sin_llave):  # noqa: F811
    fid, _ = _factura_ppd()
    assert client.post(f'/api/cfdi/facturas/{fid}/pago', headers=auth_headers_operador, json={}).status_code in (401, 403)
