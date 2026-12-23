"""Conciliacion bancaria: estado de cuenta CSV contra PAGOS_TRANSACCIONES.

Antes TRP_CONCILIADO nunca se escribia. Ahora: referencia exacta, luego
monto+fecha (+-3 dias); dudosos y sin coincidencia; conciliacion manual.
"""
import io
import json
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from db import query, execute  # noqa: E402


def _pago(emp, ref, monto, fecha, metodo='SPEI', estatus='PENDIENTE', ped=None):
    execute("INSERT INTO PAGOS_TRANSACCIONES (EMP_ID, PED_ID, TRP_NUM_REFERENCIA, TRP_MONTO, TRP_METODO, TRP_ESTATUS, "
            "TRP_FECHA_REGISTRO) VALUES (?, ?, ?, ?, ?, ?, ?)", [emp, ped, ref, monto, metodo, estatus, fecha])
    return query("SELECT MAX(TRP_ID) AS ID FROM PAGOS_TRANSACCIONES WHERE EMP_ID=?", [emp])[0]['ID']


def _trp(trp_id):
    return query("SELECT * FROM PAGOS_TRANSACCIONES WHERE TRP_ID=?", [trp_id])[0]


@pytest.fixture
def escenario():
    from finanzas_schema import ensure_finanzas_schema
    ensure_finanzas_schema()
    u = uuid.uuid4().hex[:6].upper()
    # montos "raros" por corrida para no chocar con otros datos de la BD de pruebas
    base = 10000 + (int(u, 16) % 50000) + 0.37
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 ORDER BY PED_ID DESC LIMIT 1")[0]['PED_ID']
    execute("UPDATE PEDIDOS SET PED_PAGO_ESTATUS='PENDIENTE', PED_PAGO_FECHA=NULL WHERE PED_ID=?", [ped])
    s = {
        'u': u, 'base': base, 'ped': ped,
        'por_ref': _pago(1, f'REF{u}A', base, '2026-11-10 09:00:00', ped=ped),
        'por_monto': _pago(1, f'OTRA{u}', base + 1, '2026-11-12 18:00:00'),
        'dudoso1': _pago(1, f'D1{u}', base + 2, '2026-11-15 10:00:00'),
        'dudoso2': _pago(1, f'D2{u}', base + 2, '2026-11-16 10:00:00'),
        'fuera_ventana': _pago(1, f'FV{u}', base + 3, '2026-10-01 10:00:00'),
        'otro_tenant': _pago(2, f'REF{u}A', base, '2026-11-10 09:00:00'),
    }
    return s


def _csv(s):
    b, u = s['base'], s['u']
    return '\n'.join([
        'Fecha,Concepto,Referencia,Abono',
        f'10/11/2026,SPEI RECIBIDO,REF{u}A,"${b:,.2f}"',
        f'14/11/2026,DEPOSITO,,{b + 1:.2f}',
        f'16/11/2026,DEPOSITO,,{b + 2:.2f}',
        f'20/11/2026,DEPOSITO,,{b + 3:.2f}',
        '21/11/2026,COMISION,,-35.00',
        '',
    ])


class TestConciliacion:
    def test_automatica(self, client, auth_headers, escenario):
        s = escenario
        r = client.post('/api/pagos/conciliacion/estado-cuenta', headers=auth_headers,
                        json={'csv': _csv(s), 'formato_fecha': '%d/%m/%Y'})
        assert r.status_code == 200, r.get_json()
        d = r.get_json()['data']
        crit = {c['pago']['trp_id']: c['criterio'] for c in d['conciliados']}
        assert crit == {s['por_ref']: 'REFERENCIA', s['por_monto']: 'MONTO_FECHA'}
        assert len(d['dudosos']) == 1
        assert {c['trp_id'] for c in d['dudosos'][0]['candidatos']} == {s['dudoso1'], s['dudoso2']}
        assert len(d['sin_coincidencia']) == 1 and d['sin_coincidencia'][0]['monto'] == round(s['base'] + 3, 2)
        assert d['total_movimientos'] == 4  # el cargo negativo no cuenta
        t = _trp(s['por_ref'])
        assert t['TRP_CONCILIADO'] == 'S' and t['TRP_MOVIMIENTO_ID'] and t['TRP_FECHA_CONCILIACION']
        assert t['TRP_ESTATUS'] == 'PAGADO' and t['TRP_CONCILIADO_POR'] == 'ESTADO_CUENTA:REFERENCIA'
        assert query("SELECT PED_PAGO_ESTATUS FROM PEDIDOS WHERE PED_ID=?", [s['ped']])[0]['PED_PAGO_ESTATUS'] == 'PAGADO'
        mov = query("SELECT * FROM CONCILIACION_MOVIMIENTOS WHERE MOV_ID=?", [t['TRP_MOVIMIENTO_ID']])[0]
        assert mov['MOV_ESTADO'] == 'CONCILIADO' and mov['MOV_TRP_ID'] == s['por_ref'] and mov['EMP_ID'] == 1
        for k in ('dudoso1', 'dudoso2', 'fuera_ventana', 'otro_tenant'):
            assert (_trp(s[k])['TRP_CONCILIADO'] or 'N') == 'N', k

        # mismo archivo otra vez: nada se duplica
        r2 = client.post('/api/pagos/conciliacion/estado-cuenta', headers=auth_headers,
                         json={'csv': _csv(s), 'formato_fecha': '%d/%m/%Y'}).get_json()['data']
        assert r2['duplicados'] == 4 and not r2['conciliados']

        # conciliar a mano el dudoso
        mov_id = d['dudosos'][0]['mov_id']
        lista = client.get('/api/pagos/conciliacion?estado=DUDOSO', headers=auth_headers).get_json()['data']
        assert any(x['MOV_ID'] == mov_id and len(x['CANDIDATOS']) == 2 for x in lista)
        r3 = client.post(f'/api/pagos/conciliacion/{mov_id}/conciliar', headers=auth_headers, json={'trp_id': s['dudoso2']})
        assert r3.status_code == 200
        assert _trp(s['dudoso2'])['TRP_CONCILIADO'] == 'S' and (_trp(s['dudoso1'])['TRP_CONCILIADO'] or 'N') == 'N'
        assert client.post(f'/api/pagos/conciliacion/{mov_id}/conciliar', headers=auth_headers,
                           json={'trp_id': s['dudoso1']}).status_code == 409

    def test_no_concilia_pago_de_otro_tenant_a_mano(self, client, auth_headers, escenario):
        s = escenario
        d = client.post('/api/pagos/conciliacion/estado-cuenta', headers=auth_headers,
                        json={'csv': _csv(s), 'formato_fecha': '%d/%m/%Y'}).get_json()['data']
        mov_id = d['sin_coincidencia'][0]['mov_id']
        r = client.post(f'/api/pagos/conciliacion/{mov_id}/conciliar', headers=auth_headers, json={'trp_id': s['otro_tenant']})
        assert r.status_code == 404

    def test_columnas_configurables_multipart(self, client, auth_headers, escenario):
        s = escenario
        b = s['base'] + 1
        monto_mx = f'{b:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')  # 7.123,37
        csv_txt = f'Dia;Importe Deposito;Leyenda;Clave\n13-11-2026;{monto_mx};pago cliente;\n'
        h = {'Authorization': auth_headers['Authorization']}
        r = client.post('/api/pagos/conciliacion/estado-cuenta', headers=h, content_type='multipart/form-data', data={
            'archivo': (io.BytesIO(csv_txt.encode('latin-1')), 'estado.csv'),
            'columnas': json.dumps({'fecha': 'Dia', 'monto': 2, 'referencia': 'Clave', 'concepto': 'Leyenda'}),
            'formato_fecha': '%d-%m-%Y'})
        assert r.status_code == 200, r.get_json()
        d = r.get_json()['data']
        assert [c['pago']['trp_id'] for c in d['conciliados']] == [s['por_monto']]

    def test_columna_inexistente_y_rol(self, client, auth_headers, auth_headers_operador, escenario):
        r = client.post('/api/pagos/conciliacion/estado-cuenta', headers=auth_headers,
                        json={'csv': 'a,b\n1,2\n', 'columnas': {'fecha': 'Fecha', 'monto': 'Monto'}})
        assert r.status_code == 400
        r = client.post('/api/pagos/conciliacion/estado-cuenta', headers=auth_headers_operador, json={'csv': _csv(escenario)})
        assert r.status_code == 403

    def test_pago_confirmado_por_proveedor_ya_no_se_reusa(self, client, auth_headers, escenario):
        s = escenario
        from payment_service import marcar_pago_confirmado_proveedor
        out = marcar_pago_confirmado_proveedor('MERCADOPAGO', f'REF{s["u"]}A', emp_id=1)
        assert out['success'] and _trp(s['por_ref'])['TRP_CONCILIADO_POR'] == f'MERCADOPAGO:REF{s["u"]}A'
        d = client.post('/api/pagos/conciliacion/estado-cuenta', headers=auth_headers,
                        json={'csv': _csv(s), 'formato_fecha': '%d/%m/%Y'}).get_json()['data']
        assert s['por_ref'] not in [c['pago']['trp_id'] for c in d['conciliados']]


class TestParseo:
    def test_montos(self):
        from conciliacion_service import parse_monto
        assert parse_monto('$1,234.56') == 1234.56
        assert parse_monto('1.234,56') == 1234.56
        assert parse_monto('1234,5') == 1234.5
        assert parse_monto('(500.00)') == -500.0
        assert parse_monto('-35') == -35.0
        assert parse_monto('abc') is None
