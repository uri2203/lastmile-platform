# -*- coding: utf-8 -*-
"""Complemento de pagos (CFDI tipo P, "REP") de las facturas PPD.

La web (docs/index.html) promete "Complemento de pagos". Una factura emitida
con metodo PPD (por ejemplo un contra entrega facturado antes de cobrarse)
obliga, cuando se cobra, a emitir el CFDI de pago. No existia. Ahora:
POST /api/cfdi/facturas/<id>/pago registra el cobro (total o en parcialidades)
y timbra su CFDI tipo P relacionado al UUID de la factura, con saldo anterior,
importe pagado y saldo insoluto. Sin llave de FacturAPI queda en modo PRUEBA
(como las demas facturas).
"""
import json
import re
import uuid as uuid_mod
from datetime import datetime
from xml.sax.saxutils import quoteattr

from db import query, execute

MARCA = 'PAGO_DE:'


def _f(v):
    try:
        return round(float(v or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def pagos_de(emp_id, fac_id):
    filas = query("SELECT * FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_TIPO='P' AND FAC_NOTAS=? "
                  "AND FAC_ESTATUS IN ('TIMBRADA','PENDIENTE','POR_CONFIRMAR') ORDER BY FAC_ID", [emp_id, MARCA + str(fac_id)])
    for f in filas:
        try:
            f['pago'] = json.loads(f.get('FAC_COMPLEMENTO') or '{}').get('pago_local') or {}
        except Exception:
            f['pago'] = {}
    return filas


def resumen(emp_id, fac):
    pagos = pagos_de(emp_id, fac['FAC_ID'])
    pagado = round(sum(_f(p['pago'].get('monto')) for p in pagos), 2)
    total = _f(fac.get('FAC_TOTAL'))
    return {'total': total, 'pagado': pagado, 'saldo': round(max(0.0, total - pagado), 2),
            'parcialidades': len(pagos),
            'pagos': [{'fac_id': p['FAC_ID'], 'serie': p.get('FAC_SERIE'), 'folio': p.get('FAC_FOLIO'),
                       'uuid': p.get('FAC_UUID'), 'estatus': p.get('FAC_ESTATUS'), **p['pago']} for p in pagos]}


def construir_payload_pago(fac, emisor):
    """CFDI tipo P para FacturAPI v2 (complemento 'pago')."""
    from cfdi_service import construir_customer
    p = json.loads(fac.get('FAC_COMPLEMENTO') or '{}').get('pago_local') or {}
    customer, _uso = construir_customer(fac, emisor)
    monto = _f(p.get('monto'))
    base = round(monto / 1.16, 2) if p.get('tasa_iva', 0.16) else monto
    payload = {
        'type': 'P',
        'customer': customer,
        'complements': [{'type': 'pago', 'data': [{
            'payment_form': p.get('forma_pago') or '03',
            'date': p.get('fecha'),
            'related_documents': [{
                'uuid': p.get('uuid_relacionado'),
                'amount': monto,
                'installment': int(p.get('parcialidad') or 1),
                'last_balance': _f(p.get('saldo_anterior')),
                'taxes': [{'base': base, 'type': 'IVA', 'rate': 0.16}] if p.get('tasa_iva', 0.16) else [],
            }],
        }]}],
    }
    try:
        payload['folio_number'] = int(fac.get('FAC_FOLIO'))
    except (TypeError, ValueError):
        pass
    if fac.get('FAC_SERIE'):
        payload['series'] = fac['FAC_SERIE']
    return payload


def xml_prueba_pago(fac):
    p = json.loads(fac.get('FAC_COMPLEMENTO') or '{}').get('pago_local') or {}
    return '\n'.join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!-- CFDI DE PAGO DE PRUEBA: generado sin PAC, NO fue timbrado ante el SAT. SIN VALIDEZ FISCAL. -->',
        '<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:pago20="http://www.sat.gob.mx/Pagos20"'
        f' Version="4.0" TipoDeComprobante="P" Serie={quoteattr(str(fac.get("FAC_SERIE") or ""))}'
        f' Folio={quoteattr(str(fac.get("FAC_FOLIO") or ""))} SubTotal="0" Total="0" Moneda="XXX">',
        f'  <cfdi:Receptor Rfc={quoteattr(str(fac.get("FAC_RECEPTOR_RFC") or ""))} UsoCFDI="CP01"/>',
        '  <cfdi:Complemento><pago20:Pagos Version="2.0">',
        f'    <pago20:Pago FechaPago={quoteattr(str(p.get("fecha") or ""))}'
        f' FormaDePagoP={quoteattr(str(p.get("forma_pago") or ""))} MonedaP="MXN" Monto="{_f(p.get("monto")):.2f}">',
        f'      <pago20:DoctoRelacionado IdDocumento={quoteattr(str(p.get("uuid_relacionado") or ""))}'
        f' NumParcialidad="{int(p.get("parcialidad") or 1)}" ImpSaldoAnt="{_f(p.get("saldo_anterior")):.2f}"'
        f' ImpPagado="{_f(p.get("monto")):.2f}" ImpSaldoInsoluto="{_f(p.get("saldo_insoluto")):.2f}"/>',
        '    </pago20:Pago>', '  </pago20:Pagos></cfdi:Complemento>',
        f'  <!-- UUID SIMULADO (PRUEBA): {fac.get("FAC_UUID") or ""} -->', '</cfdi:Comprobante>', ''])


def registrar_pago(emp_id, fac_id, data):
    from cfdi_service import (FORMAS_PAGO, FacturapiError, _asignar_folio, _factura, _log_timbrado, emisor_config,
                              get_client, validar_emisor)
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    data = data or {}
    fac = _factura(emp_id, fac_id)
    if not fac:
        return {'success': False, 'error': 'Factura no encontrada'}, 404
    if (fac.get('FAC_TIPO') or 'I') != 'I' or (fac.get('FAC_ESTATUS') or '') != 'TIMBRADA' or not fac.get('FAC_UUID'):
        return {'success': False, 'error': 'Solo se registra el pago de una factura de ingreso timbrada'}, 409
    if (fac.get('FAC_METODO_PAGO') or '').upper() != 'PPD':
        return {'success': False, 'error': 'La factura es PUE (pagada en una exhibicion): no lleva complemento de pago'}, 409
    err = validar_emisor(emp_id)
    if err:
        return {'success': False, 'error': err, 'dato_faltante': True}, 400
    res = resumen(emp_id, fac)
    saldo = res['saldo']
    if saldo <= 0:
        return {'success': False, 'error': 'La factura ya esta pagada por completo'}, 409
    monto = _f(data.get('monto')) if data.get('monto') not in (None, '') else saldo
    if monto <= 0 or monto > saldo + 0.01:
        return {'success': False, 'error': 'El monto del pago tiene que ser mayor a 0 y no pasar del saldo de %.2f' % saldo}, 400
    forma = str(data.get('formaPago') or data.get('forma_pago') or '03').strip()
    if forma not in FORMAS_PAGO or forma == '99':
        return {'success': False, 'error': 'Forma de pago invalida (catalogo c_FormaPago del SAT, distinta de 99)'}, 400
    fecha = str(data.get('fecha') or '').strip()
    if not fecha:
        fecha = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S')
    elif re.match(r'^\d{4}-\d{2}-\d{2}$', fecha):
        fecha += 'T12:00:00'
    elif not re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$', fecha):
        return {'success': False, 'error': 'Fecha de pago invalida (AAAA-MM-DD)'}, 400
    serie, folio, ferr = _asignar_folio(emp_id)
    if ferr:
        return {'success': False, 'error': ferr}, 400
    pago = {'uuid_relacionado': fac['FAC_UUID'], 'factura': '%s-%s' % (fac.get('FAC_SERIE') or '', fac.get('FAC_FOLIO') or ''),
            'monto': monto, 'forma_pago': forma, 'fecha': fecha, 'parcialidad': res['parcialidades'] + 1,
            'saldo_anterior': saldo, 'saldo_insoluto': round(saldo - monto, 2), 'tasa_iva': 0.16}
    execute("""INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_FORMA_PAGO, FAC_METODO_PAGO, FAC_SUBTOTAL,
        FAC_TOTAL_IVA, FAC_TOTAL, FAC_RECEPTOR_RFC, FAC_RECEPTOR_RAZON, FAC_RECEPTOR_REGIMEN, FAC_RECEPTOR_CP,
        FAC_RECEPTOR_USO_CFDI, FAC_RECEPTOR_EMAIL, FAC_PED_ID, FAC_ESTATUS, FAC_CONCEPTOS, FAC_IVA_INCLUIDO, FAC_TIPO,
        FAC_COMPLEMENTO, FAC_NOTAS)
        VALUES (?, ?, ?, ?, NULL, 0, 0, 0, ?, ?, ?, ?, 'CP01', ?, ?, 'PENDIENTE', '[]', 'S', 'P', ?, ?)""",
            [emp_id, serie, str(folio), forma, fac.get('FAC_RECEPTOR_RFC'), fac.get('FAC_RECEPTOR_RAZON'),
             fac.get('FAC_RECEPTOR_REGIMEN'), fac.get('FAC_RECEPTOR_CP'), fac.get('FAC_RECEPTOR_EMAIL'),
             fac.get('FAC_PED_ID'), json.dumps({'pago_local': pago}, ensure_ascii=False), MARCA + str(fac_id)])
    fila = query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_SERIE=? AND FAC_FOLIO=? AND FAC_TIPO='P' "
                 "ORDER BY FAC_ID DESC LIMIT 1", [emp_id, serie, str(folio)])
    rep_id = fila[0]['FAC_ID'] if fila else None
    rep = _factura(emp_id, rep_id)
    base = {'fac_id': rep_id, 'serie': serie, 'folio': folio, 'parcialidad': pago['parcialidad'],
            'saldo_insoluto': pago['saldo_insoluto']}
    client = get_client(emp_id)
    if not client:
        falso = str(uuid_mod.uuid4())
        xml = xml_prueba_pago(dict(rep, FAC_UUID=falso))
        execute("""UPDATE CFDI_FACTURAS SET FAC_ESTATUS='TIMBRADA', FAC_UUID=?, FAC_MODO='PRUEBA', FAC_FECHA_TIMBRADO=?,
                FAC_XML_TIMBRADO=?, FAC_PDF_URL='prueba',
                FAC_MENSAJE_PAC='PRUEBA: sin llave de FacturAPI, no se timbro ante el SAT' WHERE FAC_ID=? AND EMP_ID=?""",
                [falso, datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'), xml, rep_id, emp_id])
        _log_timbrado(rep_id, 'PRUEBA', None, {'uuid': falso}, None, 'CFDI de pago simulado (sin PAC)', True)
        return dict(base, success=True, prueba=True, uuid=falso,
                    message='Pago registrado. CFDI de pago de PRUEBA: sin llave de FacturAPI no tiene validez fiscal'), 200
    payload = construir_payload_pago(rep, emisor_config(emp_id))
    try:
        inv = client.create_invoice(payload)
    except FacturapiError as e:
        _log_timbrado(rep_id, 'FACTURAPI', payload, None, e.status, e.message, False)
        estado = 'POR_CONFIRMAR' if e.timeout else 'PENDIENTE'
        execute("UPDATE CFDI_FACTURAS SET FAC_ESTATUS=?, FAC_MENSAJE_PAC=? WHERE FAC_ID=? AND EMP_ID=?",
                [estado, e.message[:500], rep_id, emp_id])
        return dict(base, success=False, error=f'El PAC rechazo el CFDI de pago: {e.message}'[:300]), 400
    _log_timbrado(rep_id, 'FACTURAPI', payload, inv, 200, 'CFDI de pago timbrado', True)
    execute("""UPDATE CFDI_FACTURAS SET FAC_ESTATUS='TIMBRADA', FAC_UUID=?, FAC_FACTURAPI_ID=?, FAC_MODO=?,
            FAC_FECHA_TIMBRADO=?, FAC_MENSAJE_PAC=NULL WHERE FAC_ID=? AND EMP_ID=?""",
            [inv.get('uuid'), inv.get('id'), client.mode,
             str((inv.get('stamp') or {}).get('date') or datetime.utcnow()), rep_id, emp_id])
    try:
        execute("UPDATE CFDI_FACTURAS SET FAC_XML_TIMBRADO=? WHERE FAC_ID=? AND EMP_ID=?",
                [client.download_xml(inv.get('id')), rep_id, emp_id])
    except FacturapiError:
        pass
    return dict(base, success=True, uuid=inv.get('uuid'), message='Pago registrado y CFDI de pago timbrado'), 200
