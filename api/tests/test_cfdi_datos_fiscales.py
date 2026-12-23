# -*- coding: utf-8 -*-
"""El CFDI se timbra con los datos reales, o no se timbra.

Antes del 22-dic-2026 cfdi_service.py mandaba fijos el regimen del receptor
('601'), su CP ('06600'), la forma de pago ('01 Efectivo'), el metodo ('PUE') y
el uso ('G03'), y leia EMP_REGIMEN_FISCAL / EMP_CP, dos columnas que no existen
en EMPRESAS. Resultado: a un cliente persona fisica o en RESICO, o a un pago con
tarjeta, el SAT le rechazaba la factura.
"""
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sat_catalogos import (  # noqa: E402
    DatoFiscalFaltante, datos_emisor, datos_receptor, datos_pago,
    forma_pago_sat, metodo_pago_sat, valida_regimen, valida_cp, valida_uso_cfdi,
    RFC_PUBLICO_GENERAL, REGIMEN_PUBLICO_GENERAL, USO_PUBLICO_GENERAL,
)

FISCAL_OK = {'FISC_RFC': 'LMD210101AB1', 'FISC_REGIMEN_FISCAL': '601',
             'FISC_CODIGO_POSTAL': '44100', 'FISC_RAZON_SOCIAL': 'LAST MILE SA DE CV'}


# ---------- emisor ----------

def test_emisor_usa_su_regimen_y_su_cp_no_el_de_la_colonia_juarez():
    e = datos_emisor(FISCAL_OK)
    assert e['regimen_fiscal'] == '601'
    assert e['lugar_expedicion'] == '44100'   # antes: siempre '06600'


def test_emisor_sin_datos_fiscales_avisa_en_vez_de_inventar():
    with pytest.raises(DatoFiscalFaltante) as exc:
        datos_emisor({}, {'EMP_RFC': 'LMD210101AB1'})
    assert 'datos fiscales' in str(exc.value).lower()


def test_emisor_sin_cp_no_timbra():
    with pytest.raises(DatoFiscalFaltante):
        datos_emisor(dict(FISCAL_OK, FISC_CODIGO_POSTAL=''))


def test_emisor_con_cp_invalido_no_timbra():
    with pytest.raises(DatoFiscalFaltante):
        datos_emisor(dict(FISCAL_OK, FISC_CODIGO_POSTAL='4410'))


# ---------- receptor ----------

def test_cliente_persona_fisica_conserva_su_regimen():
    """El caso que antes salia mal: RESICO persona fisica facturado como 601."""
    r = datos_receptor({'CLI_RFC': 'GOCE850101HG1', 'CLI_RAZON_SOCIAL': 'EDGAR GOMEZ',
                        'CLI_REGIMEN_FISCAL': '626', 'CLI_CP': '45040'}, '44100')
    assert r['regimen_fiscal'] == '626'
    assert r['cp'] == '45040'
    assert r['uso_cfdi'] == 'G03'


def test_regimen_de_persona_moral_con_rfc_de_persona_fisica_se_rechaza():
    with pytest.raises(DatoFiscalFaltante) as exc:
        datos_receptor({'CLI_RFC': 'GOCE850101HG1', 'CLI_RAZON_SOCIAL': 'EDGAR GOMEZ',
                        'CLI_REGIMEN_FISCAL': '601', 'CLI_CP': '45040'}, '44100')
    assert '601' in str(exc.value)


def test_cliente_con_rfc_pero_sin_regimen_no_timbra():
    with pytest.raises(DatoFiscalFaltante) as exc:
        datos_receptor({'CLI_RFC': 'ABC010101AB1', 'CLI_RAZON_SOCIAL': 'ABC SA',
                        'CLI_CP': '45040'}, '44100')
    assert 'regimen fiscal' in str(exc.value).lower()


def test_cliente_con_rfc_pero_sin_cp_no_timbra():
    with pytest.raises(DatoFiscalFaltante):
        datos_receptor({'CLI_RFC': 'ABC010101AB1', 'CLI_RAZON_SOCIAL': 'ABC SA',
                        'CLI_REGIMEN_FISCAL': '601'}, '44100')


def test_cliente_sin_razon_social_no_timbra():
    with pytest.raises(DatoFiscalFaltante) as exc:
        datos_receptor({'CLI_RFC': 'ABC010101AB1', 'CLI_REGIMEN_FISCAL': '601',
                        'CLI_CP': '45040'}, '44100')
    assert 'razon social' in str(exc.value).lower()


def test_sin_rfc_es_publico_en_general_con_la_combinacion_del_sat():
    r = datos_receptor({}, '44100')
    assert r['rfc'] == RFC_PUBLICO_GENERAL
    assert r['regimen_fiscal'] == REGIMEN_PUBLICO_GENERAL   # 616
    assert r['uso_cfdi'] == USO_PUBLICO_GENERAL             # S01
    assert r['cp'] == '44100'                               # el del emisor, como pide el SAT
    assert r['publico_general'] is True


def test_publico_en_general_necesita_el_cp_del_emisor():
    with pytest.raises(DatoFiscalFaltante):
        datos_receptor({}, None)


def test_uso_s01_solo_con_regimen_616():
    with pytest.raises(DatoFiscalFaltante):
        valida_uso_cfdi('S01', '601')
    with pytest.raises(DatoFiscalFaltante):
        valida_uso_cfdi('G03', REGIMEN_PUBLICO_GENERAL)


def test_uso_fuera_del_catalogo_se_rechaza():
    with pytest.raises(DatoFiscalFaltante):
        valida_uso_cfdi('G99', '601')


def test_regimen_fuera_del_catalogo_se_rechaza():
    with pytest.raises(DatoFiscalFaltante):
        valida_regimen('999', 'ABC010101AB1')


# ---------- pago ----------

@pytest.mark.parametrize('texto,clave', [
    ('EFECTIVO', '01'), ('efectivo', '01'), ('COD', '01'), ('CONTRA_ENTREGA', '01'),
    ('TRANSFERENCIA', '03'), ('SPEI', '03'), ('MERCADOPAGO', '03'), ('OXXO', '03'),
    ('TARJETA', '04'), ('STRIPE', '04'), ('tarjeta credito', '04'),
    ('TARJETA_DEBITO', '28'), ('DEBITO', '28'),
    ('CHEQUE', '02'), ('04', '04'),
])
def test_la_forma_de_pago_sale_del_pedido(texto, clave):
    assert forma_pago_sat(texto) == clave


def test_forma_de_pago_desconocida_no_se_adivina():
    assert forma_pago_sat('bitcoin') is None
    assert forma_pago_sat('') is None


def test_pedido_pagado_con_tarjeta_no_se_factura_como_efectivo():
    pago = datos_pago({'PED_PAGO_ESTATUS': 'PAGADO', 'PED_FORMA_PAGO': 'TARJETA'})
    assert pago['forma_pago'] == '04'      # antes: siempre '01' Efectivo
    assert pago['metodo_pago'] == 'PUE'


def test_pedido_sin_pagar_es_ppd_con_forma_99():
    pago = datos_pago({'PED_PAGO_ESTATUS': 'PENDIENTE', 'PED_FORMA_PAGO': 'EFECTIVO'})
    assert pago['metodo_pago'] == 'PPD'    # antes: siempre 'PUE'
    assert pago['forma_pago'] == '99'
    assert pago['pagado'] is False


def test_pedido_pagado_con_forma_rara_avisa():
    with pytest.raises(DatoFiscalFaltante) as exc:
        datos_pago({'PED_PAGO_ESTATUS': 'PAGADO', 'PED_FORMA_PAGO': 'bitcoin'})
    assert 'forma de pago' in str(exc.value).lower()


def test_metodo_pago_segun_este_pagado():
    assert metodo_pago_sat(True) == 'PUE'
    assert metodo_pago_sat(False) == 'PPD'


def test_cp_valido():
    assert valida_cp('06600') == '06600'
    for malo in ('', None, '123', 'abcde', '066000'):
        with pytest.raises(DatoFiscalFaltante):
            valida_cp(malo)


# ---------- de punta a punta contra la base ----------

@pytest.fixture(scope='module')
def entorno():
    """Base de pruebas + un pedido con cliente persona fisica."""
    from server import app
    from db import init_schema, check_empty, query, execute
    app.config['TESTING'] = True
    app.config['DATABASE_URL'] = ''
    try:
        init_schema()
        if check_empty():
            from seed import seed
            seed()
    except Exception:
        pass

    emp_id = query('SELECT EMP_ID FROM EMPRESAS ORDER BY EMP_ID LIMIT 1')[0]['EMP_ID']
    execute('DELETE FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [emp_id])
    execute(
        'INSERT INTO CFDI_EMPRESA_FISCAL (EMP_ID, FISC_RFC, FISC_RAZON_SOCIAL, '
        'FISC_REGIMEN_FISCAL, FISC_CODIGO_POSTAL) VALUES (?, ?, ?, ?, ?)',
        [emp_id, 'LMD210101AB1', 'LAST MILE SA DE CV', '601', '44100'])

    execute(
        'INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_RFC, CLI_CP, '
        'CLI_REGIMEN_FISCAL, CLI_USO_CFDI, CLI_EMAIL) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [emp_id, 'EDGAR GOMEZ', 'GOCE850101HG1', '45040', '626', 'G03', 'cliente@example.com'])
    cli_id = query('SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? ORDER BY CLI_ID DESC LIMIT 1',
                   [emp_id])[0]['CLI_ID']

    # Numero unico por corrida: con FacturAPI v2 (#48) un pedido ya facturado no
    # se vuelve a timbrar, y la BD SQLite local persiste entre corridas.
    numero = 'PED-CFDI-TEST-' + uuid.uuid4().hex[:8].upper()
    execute(
        'INSERT INTO PEDIDOS (EMP_ID, CLI_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_COSTO_TOTAL, '
        'PED_FORMA_PAGO, PED_PAGO_ESTATUS, PED_ESTADO) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [emp_id, cli_id, numero, 'EDGAR GOMEZ', 250.0, 'TARJETA', 'PAGADO', 'ENTREGADO'])
    ped_id = query('SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_NUMERO=?',
                   [emp_id, numero])[0]['PED_ID']
    return {'emp_id': emp_id, 'cli_id': cli_id, 'ped_id': ped_id}


def test_factura_de_punta_a_punta_lleva_los_datos_del_cliente(entorno):
    """El pedido es de un RESICO persona fisica pagado con tarjeta."""
    from cfdi_service import CFDIService
    r = CFDIService().create_invoice(entorno['ped_id'], entorno['emp_id'])
    assert r.get('success'), r
    assert r['receptor']['rfc'] == 'GOCE850101HG1'
    assert r['receptor']['regimen_fiscal'] == '626'   # no '601'
    assert r['receptor']['cp'] == '45040'             # no '06600'
    assert r['pago']['forma_pago'] == '04'            # tarjeta, no '01' efectivo
    assert r['pago']['metodo_pago'] == 'PUE'
    assert r['lugar_expedicion'] == '44100'           # el CP real del emisor


def test_lo_timbrado_queda_guardado_en_la_factura(entorno):
    from db import query
    fila = query(
        'SELECT FAC_RECEPTOR_RFC, FAC_RECEPTOR_REGIMEN, FAC_RECEPTOR_CP, FAC_FORMA_PAGO, '
        'FAC_METODO_PAGO FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=? '
        'ORDER BY FAC_ID DESC LIMIT 1', [entorno['emp_id'], entorno['ped_id']])
    assert fila, 'no se guardo la factura'
    f = fila[0]
    assert f['FAC_RECEPTOR_REGIMEN'] == '626'
    assert f['FAC_RECEPTOR_CP'] == '45040'
    assert f['FAC_FORMA_PAGO'] == '04'
    assert f['FAC_METODO_PAGO'] == 'PUE'


def test_sin_datos_fiscales_de_la_empresa_no_se_timbra(entorno):
    """Antes esto salia con regimen 601 y CP 06600 inventados."""
    from cfdi_service import CFDIService
    from db import execute, query
    guardado = query('SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [entorno['emp_id']])[0]
    execute('DELETE FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [entorno['emp_id']])
    try:
        r = CFDIService().create_invoice(entorno['ped_id'], entorno['emp_id'])
        assert r.get('success') is False
        assert r.get('dato_faltante') is True
        assert 'datos fiscales' in r['error'].lower()
    finally:
        execute('INSERT INTO CFDI_EMPRESA_FISCAL (EMP_ID, FISC_RFC, FISC_RAZON_SOCIAL, '
                'FISC_REGIMEN_FISCAL, FISC_CODIGO_POSTAL) VALUES (?, ?, ?, ?, ?)',
                [entorno['emp_id'], guardado['FISC_RFC'], guardado['FISC_RAZON_SOCIAL'],
                 guardado['FISC_REGIMEN_FISCAL'], guardado['FISC_CODIGO_POSTAL']])


def test_pedido_sin_cliente_ligado_sale_como_publico_en_general(entorno):
    from cfdi_service import CFDIService
    from db import execute, query
    numero = 'PED-CFDI-PG-' + uuid.uuid4().hex[:8].upper()
    execute('INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_COSTO_TOTAL, '
            'PED_FORMA_PAGO, PED_PAGO_ESTATUS, PED_ESTADO) VALUES (?, ?, ?, ?, ?, ?, ?)',
            [entorno['emp_id'], numero, 'Mostrador', 120.0, 'EFECTIVO', 'PAGADO', 'ENTREGADO'])
    ped_id = query('SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_NUMERO=?',
                   [entorno['emp_id'], numero])[0]['PED_ID']
    r = CFDIService().create_invoice(ped_id, entorno['emp_id'])
    assert r.get('success'), r
    assert r['receptor']['rfc'] == RFC_PUBLICO_GENERAL
    assert r['receptor']['regimen_fiscal'] == REGIMEN_PUBLICO_GENERAL
    assert r['receptor']['uso_cfdi'] == USO_PUBLICO_GENERAL
    assert r['pago']['forma_pago'] == '01'


# ---------- API: captura de los datos fiscales ----------

@pytest.fixture(scope='module')
def cliente_http():
    from server import app
    from db import init_schema, check_empty
    app.config['TESTING'] = True
    app.config['DATABASE_URL'] = ''
    with app.test_client() as c:
        try:
            init_schema()
            if check_empty():
                from seed import seed
                seed()
        except Exception:
            pass
        yield c


_TOKEN = {}


def _token(c):
    """Un solo login por modulo: con uno por prueba, al correr toda la suite el
    limitador de peticiones devolvia 429 y el token salia vacio (#43)."""
    if not _TOKEN.get('v'):
        r = c.post('/api/auth/login', json={'user': 'admin', 'pass': 'admin123'})
        _TOKEN['v'] = (r.get_json() or {}).get('token', '')
    return _TOKEN['v']


def _hdr(t):
    return {'Authorization': 'Bearer %s' % t, 'Content-Type': 'application/json'}


def test_el_panel_puede_pedir_los_catalogos_del_sat(cliente_http):
    """Sin esto el HTML tendria las claves copiadas a mano."""
    t = _token(cliente_http)
    r = cliente_http.get('/api/cfdi/catalogos-sat', headers=_hdr(t))
    assert r.status_code == 200
    d = r.get_json()['data']
    assert d['regimenes']['626'].startswith('Regimen Simplificado')
    assert d['formas_pago']['04'] == 'Tarjeta de credito'
    assert set(d['metodos_pago']) == {'PUE', 'PPD'}


def test_el_alta_de_cliente_guarda_regimen_cp_y_uso(cliente_http):
    """Antes ni el codigo postal se guardaba, aunque el CFDI lo exige."""
    t = _token(cliente_http)
    r = cliente_http.post('/api/clientes', headers=_hdr(t), json={
        'razon_social': 'CLIENTE FISCAL SA DE CV', 'rfc': 'CFI010101AB1',
        'cp': '45040', 'regimen_fiscal': '601', 'uso_cfdi': 'G03'})
    assert r.status_code == 200 and r.get_json()['success']
    r = cliente_http.get('/api/clientes', headers=_hdr(t))
    fila = [c for c in r.get_json()['data'] if c.get('CLI_RFC') == 'CFI010101AB1'][0]
    assert fila['CLI_CP'] == '45040'
    assert fila['CLI_REGIMEN_FISCAL'] == '601'
    assert fila['CLI_USO_CFDI'] == 'G03'


def test_el_alta_rechaza_un_regimen_inventado(cliente_http):
    t = _token(cliente_http)
    r = cliente_http.post('/api/clientes', headers=_hdr(t), json={
        'razon_social': 'X SA', 'rfc': 'XSA010101AB1', 'cp': '45040',
        'regimen_fiscal': '999'})
    assert r.status_code == 400
    assert 'catalogo del SAT' in r.get_json()['error']


def test_el_alta_rechaza_un_cp_de_tres_digitos(cliente_http):
    t = _token(cliente_http)
    r = cliente_http.post('/api/clientes', headers=_hdr(t), json={
        'razon_social': 'Y SA', 'cp': '450'})
    assert r.status_code == 400


def test_la_factura_manual_ya_no_se_guarda_con_cp_00000(cliente_http):
    """POST /api/cfdi/facturas ponia receptorRegimen '601' y receptorCp '00000'."""
    t = _token(cliente_http)
    r = cliente_http.post('/api/cfdi/facturas', headers=_hdr(t), json={
        'receptorRfc': 'CFI010101AB1', 'receptorRazon': 'CLIENTE FISCAL SA DE CV',
        'total': 100})
    assert r.status_code == 400
    assert 'regimen fiscal' in r.get_json()['error'].lower()


# ---------- facturar un pedido desde el panel (#43, sobre FacturAPI v2 de #48) ----------

def _num_unico(prefijo):
    return '%s-%s' % (prefijo, uuid.uuid4().hex[:8].upper())


def _emp1():
    from db import query
    return query('SELECT EMP_ID FROM EMPRESAS ORDER BY EMP_ID LIMIT 1')[0]['EMP_ID']


def _asegura_emisor(emp_id):
    from db import query, execute
    if not query('SELECT FISC_ID FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [emp_id]):
        execute('INSERT INTO CFDI_EMPRESA_FISCAL (EMP_ID, FISC_RFC, FISC_RAZON_SOCIAL, '
                'FISC_REGIMEN_FISCAL, FISC_CODIGO_POSTAL) VALUES (?,?,?,?,?)',
                [emp_id, 'LMD210101AB1', 'LAST MILE SA DE CV', '601', '44100'])


def _pedido(emp_id, total, forma='EFECTIVO', pago='PAGADO', estado='ENTREGADO', cli_id=None, nombre='Mostrador'):
    from db import query, execute
    numero = _num_unico('PED-TEST')
    execute('INSERT INTO PEDIDOS (EMP_ID, CLI_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_COSTO_TOTAL, '
            'PED_FORMA_PAGO, PED_PAGO_ESTATUS, PED_ESTADO) VALUES (?,?,?,?,?,?,?,?)',
            [emp_id, cli_id, numero, nombre, total, forma, pago, estado])
    return query('SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_NUMERO=? '
                 'ORDER BY PED_ID DESC LIMIT 1', [emp_id, numero])[0]['PED_ID']


@pytest.fixture
def folios_intactos():
    """Las pruebas de series cambian la serie activa de la empresa 1: al terminar
    se deja como estaba, sin bajar un consecutivo por debajo de lo ya emitido."""
    from db import query, execute
    emp_id = _emp1()
    previas = query('SELECT * FROM CFDI_FOLIOS WHERE EMP_ID=? ORDER BY FOL_ID', [emp_id])
    yield emp_id
    from cfdi_service import _max_folio_usado
    execute('DELETE FROM CFDI_FOLIOS WHERE EMP_ID=?', [emp_id])
    for f in previas:
        siguiente = max(int(f['FOL_SIGUIENTE'] or 1), _max_folio_usado(emp_id, f['FOL_SERIE']) + 1)
        execute('INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) '
                'VALUES (?,?,?,?,?)', [emp_id, f['FOL_SERIE'], siguiente, f['FOL_FINAL'], f['FOL_ESTATUS']])


def test_se_puede_facturar_un_pedido_entregado(cliente_http):
    """El hueco del flujo: no habia forma de crear la factura de un pedido desde el panel."""
    from db import query, execute
    t = _token(cliente_http)
    emp_id = _emp1()
    execute('DELETE FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [emp_id])
    _asegura_emisor(emp_id)
    execute('INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_RFC, CLI_CP, '
            'CLI_REGIMEN_FISCAL, CLI_USO_CFDI) VALUES (?,?,?,?,?,?)',
            [emp_id, 'FACTURABLE SA DE CV', 'FAC010101AB1', '45040', '601', 'G03'])
    cli_id = query('SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? ORDER BY CLI_ID DESC LIMIT 1',
                   [emp_id])[0]['CLI_ID']
    ped_id = _pedido(emp_id, 232.0, 'TRANSFERENCIA', cli_id=cli_id, nombre='FACTURABLE SA DE CV')

    r = cliente_http.get('/api/cfdi/pedidos-facturables', headers=_hdr(t))
    assert r.status_code == 200
    fila = [p for p in r.get_json()['data'] if p['PED_ID'] == ped_id]
    assert fila, 'el pedido entregado no aparece como facturable'
    vista = fila[0]['VISTA']
    assert vista['receptor']['rfc'] == 'FAC010101AB1'
    assert vista['forma_pago'] == '03' and vista['metodo_pago'] == 'PUE'
    assert vista['total'] == 232.0 and round(vista['subtotal'] + vista['iva'], 2) == 232.0
    assert vista['avisos'] == []

    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t),
                          json={'ped_id': ped_id, 'timbrar': True})
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['success'] and d['timbrada'] is True and d['uuid']
    assert d['receptor']['rfc'] == 'FAC010101AB1'
    assert d['pago']['forma_pago'] == '03'   # transferencia, no efectivo
    assert d['pago']['metodo_pago'] == 'PUE'

    filas = query('SELECT * FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=?', [emp_id, ped_id])
    assert len(filas) == 1, 'el timbrado dejaba la factura duplicada'
    f = filas[0]
    assert f['FAC_ESTATUS'] == 'TIMBRADA'
    assert f['FAC_ID'] == d['fac_id']
    assert round(float(f['FAC_SUBTOTAL']) + float(f['FAC_TOTAL_IVA']), 2) == 232.0

    # ya facturado: no se factura dos veces (409 de FacturAPI v2, #48)
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t), json={'ped_id': ped_id})
    assert r.status_code == 409 and 'ya tiene la factura' in r.get_json()['error']
    assert len(query('SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=?', [emp_id, ped_id])) == 1
    # y deja de aparecer en la lista de facturables
    r = cliente_http.get('/api/cfdi/pedidos-facturables', headers=_hdr(t))
    assert not any(p['PED_ID'] == ped_id for p in r.get_json()['data'])


def test_la_vista_previa_avisa_sin_rfc_y_sin_pagar(cliente_http):
    """Sin cliente con RFC sale como publico en general, y sin pagar es PPD con
    forma 99: el panel lo dice ANTES de crear la factura."""
    t = _token(cliente_http)
    emp_id = _emp1()
    _asegura_emisor(emp_id)
    ped_id = _pedido(emp_id, 90.0, 'EFECTIVO', pago='PENDIENTE')
    r = cliente_http.get('/api/cfdi/pedidos-facturables', headers=_hdr(t))
    vista = [p for p in r.get_json()['data'] if p['PED_ID'] == ped_id][0]['VISTA']
    assert vista['receptor']['publico_general'] is True
    assert vista['receptor']['rfc'] == RFC_PUBLICO_GENERAL
    assert vista['metodo_pago'] == 'PPD' and vista['forma_pago'] == '99'
    assert any('publico en general' in a for a in vista['avisos'])


def test_facturables_solo_entregados_con_importe_y_de_la_propia_empresa(cliente_http):
    from db import query, execute
    t = _token(cliente_http)
    emp_id = _emp1()
    en_ruta = _pedido(emp_id, 100.0, estado='EN_RUTA')
    sin_importe = _pedido(emp_id, 0)
    otra = query('SELECT EMP_ID FROM EMPRESAS WHERE EMP_ID <> ? ORDER BY EMP_ID LIMIT 1', [emp_id])
    if not otra:
        execute("INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC) VALUES ('OTRA SA', 'OTR010101AB1')")
        otra = query('SELECT EMP_ID FROM EMPRESAS ORDER BY EMP_ID DESC LIMIT 1')
    ajeno = _pedido(otra[0]['EMP_ID'], 100.0)
    ids = {p['PED_ID'] for p in cliente_http.get('/api/cfdi/pedidos-facturables', headers=_hdr(t)).get_json()['data']}
    assert en_ruta not in ids and sin_importe not in ids and ajeno not in ids
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t), json={'ped_id': ajeno})
    assert r.status_code == 404


def test_un_pedido_sin_importe_no_se_factura(cliente_http):
    from db import query
    t = _token(cliente_http)
    emp_id = _emp1()
    _asegura_emisor(emp_id)
    ped_id = _pedido(emp_id, 0)
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t), json={'ped_id': ped_id})
    assert r.status_code == 400
    assert 'no tiene importe' in r.get_json()['error']
    assert not query('SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=?', [emp_id, ped_id])
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t), json={})
    assert r.status_code == 400


def test_facturar_sin_datos_fiscales_de_la_empresa_avisa(cliente_http):
    from db import query, execute
    t = _token(cliente_http)
    emp_id = _emp1()
    _asegura_emisor(emp_id)
    guardado = query('SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [emp_id])[0]
    ped_id = _pedido(emp_id, 100.0)
    execute('DELETE FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?', [emp_id])
    try:
        r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t),
                              json={'ped_id': ped_id, 'timbrar': True})
        assert r.status_code == 400
        assert r.get_json()['dato_faltante'] is True
        assert not query('SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? AND FAC_PED_ID=?',
                         [emp_id, ped_id]), 'no debe dejar factura a medias'
    finally:
        execute('INSERT INTO CFDI_EMPRESA_FISCAL (EMP_ID, FISC_RFC, FISC_RAZON_SOCIAL, '
                'FISC_REGIMEN_FISCAL, FISC_CODIGO_POSTAL) VALUES (?,?,?,?,?)',
                [emp_id, guardado['FISC_RFC'], guardado['FISC_RAZON_SOCIAL'],
                 guardado['FISC_REGIMEN_FISCAL'], guardado['FISC_CODIGO_POSTAL']])


def test_una_empresa_nueva_recibe_serie_de_folios(cliente_http, folios_intactos):
    """Antes las series solo salian del seed: una empresa dada de alta por la
    aplicacion recibia 'No hay folios disponibles' para siempre. La serie 'A'
    nueva arranca despues de lo ya emitido en 'A' (no repite folios)."""
    from db import execute
    from cfdi_service import _max_folio_usado
    t = _token(cliente_http)
    emp_id = folios_intactos
    _asegura_emisor(emp_id)
    usado = _max_folio_usado(emp_id, 'A')
    execute('DELETE FROM CFDI_FOLIOS WHERE EMP_ID=?', [emp_id])
    ped_id = _pedido(emp_id, 58.0)
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t), json={'ped_id': ped_id})
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['serie'] == 'A'
    assert int(d['folio']) == usado + 1


def test_la_serie_de_folios_se_puede_configurar(cliente_http, folios_intactos):
    # serie nueva en cada corrida: la base de pruebas sobrevive y una serie ya
    # usada la rechaza (a proposito) la guardia de folios repetidos
    serie = 'S' + uuid.uuid4().hex[:4].upper()
    t = _token(cliente_http)
    r = cliente_http.post('/api/cfdi/folios', headers=_hdr(t),
                          json={'serie': serie.lower(), 'inicio': 500, 'final': 9000})
    assert r.status_code == 200 and serie in r.get_json()['message']
    r = cliente_http.get('/api/cfdi/folios', headers=_hdr(t))
    activas = [f for f in r.get_json()['data'] if f['FOL_ESTATUS'] == 'ACTIVO']
    assert len(activas) == 1 and activas[0]['FOL_SERIE'] == serie
    assert int(activas[0]['FOL_SIGUIENTE']) == 500
    # la siguiente factura sale con esa serie y ese folio
    emp_id = folios_intactos
    _asegura_emisor(emp_id)
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t),
                          json={'ped_id': _pedido(emp_id, 75.0)})
    assert r.status_code == 200 and r.get_json()['serie'] == serie and int(r.get_json()['folio']) == 500
    for malo in ({'serie': 'C', 'inicio': 9, 'final': 5}, {'serie': 'A-1', 'inicio': 1},
                 {'serie': '', 'inicio': 1}, {'serie': 'B', 'inicio': 'x'}):
        r = cliente_http.post('/api/cfdi/folios', headers=_hdr(t), json=malo)
        assert r.status_code == 400, malo


def test_no_se_puede_reiniciar_el_consecutivo_sobre_folios_ya_usados(cliente_http, folios_intactos):
    """Dos facturas con el mismo folio en la misma serie: el SAT las rechaza."""
    from db import execute
    t = _token(cliente_http)
    serie = 'Z' + uuid.uuid4().hex[:4].upper()   # serie limpia: la base sobrevive entre corridas
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_ESTATUS) "
            "VALUES (?, ?, '40', 100, 'TIMBRADA')", [folios_intactos, serie])
    r = cliente_http.post('/api/cfdi/folios', headers=_hdr(t),
                          json={'serie': serie, 'inicio': 40, 'final': 900})
    assert r.status_code == 400 and 'ya uso el folio 40' in r.get_json()['error']
    r = cliente_http.post('/api/cfdi/folios', headers=_hdr(t),
                          json={'serie': serie, 'inicio': 41, 'final': 900})
    assert r.status_code == 200


# ---------- ver, imprimir y descargar la factura (#43) ----------

def _factura_timbrada(cliente_http):
    """Crea y timbra (modo PRUEBA, sin llave de FacturAPI) una factura de pedido."""
    t = _token(cliente_http)
    emp_id = _emp1()
    _asegura_emisor(emp_id)
    ped_id = _pedido(emp_id, 116.0)
    r = cliente_http.post('/api/cfdi/facturas/desde-pedido', headers=_hdr(t),
                          json={'ped_id': ped_id, 'timbrar': True})
    assert r.status_code == 200 and r.get_json()['timbrada'] is True, r.get_json()
    return r.get_json()['fac_id'], emp_id


@pytest.fixture
def sin_llave_facturapi(monkeypatch):
    monkeypatch.delenv('FACTURAPI_API_KEY', raising=False)
    import cfdi_service
    monkeypatch.setattr(cfdi_service, 'get_client', lambda emp_id: None)


def test_la_representacion_impresa_trae_los_datos_fiscales(cliente_http, sin_llave_facturapi):
    """Sirve siempre, tambien en modo PRUEBA, y lo dice."""
    fac_id, _ = _factura_timbrada(cliente_http)
    t = _token(cliente_http)
    r = cliente_http.get('/api/cfdi/facturas/%s/representacion' % fac_id, headers=_hdr(t))
    assert r.status_code == 200
    assert 'text/html' in r.headers['Content-Type']
    cuerpo = r.get_data(as_text=True)
    assert 'LAST MILE SA DE CV' in cuerpo           # emisor
    assert RFC_PUBLICO_GENERAL in cuerpo            # receptor publico en general
    assert '616 - Sin obligaciones fiscales' in cuerpo
    assert '01 - Efectivo' in cuerpo                # la forma real, no un codigo pelado
    assert 'PUE - Pago en una sola exhibicion' in cuerpo
    assert '$116.00' in cuerpo
    assert 'SIN VALIDEZ FISCAL' in cuerpo           # modo PRUEBA honesto (#48)


def test_la_representacion_escapa_lo_que_capturo_el_usuario(cliente_http, sin_llave_facturapi):
    from db import execute
    fac_id, emp_id = _factura_timbrada(cliente_http)
    execute("UPDATE CFDI_FACTURAS SET FAC_RECEPTOR_RAZON=?, FAC_CONCEPTOS=? WHERE FAC_ID=? AND EMP_ID=?",
            ['<script>alert(1)</script>',
             '[{"descripcion": "<img src=x onerror=alert(2)>", "cantidad": 1, "precio_unitario": 1, "importe": 1}]',
             fac_id, emp_id])
    t = _token(cliente_http)
    cuerpo = cliente_http.get('/api/cfdi/facturas/%s/representacion' % fac_id,
                              headers=_hdr(t)).get_data(as_text=True)
    assert '<script>alert(1)</script>' not in cuerpo
    assert '&lt;script&gt;' in cuerpo
    assert '<img src=x' not in cuerpo and '&lt;img src=x' in cuerpo


def test_el_xml_se_descarga_como_archivo(cliente_http, sin_llave_facturapi):
    from db import execute
    fac_id, emp_id = _factura_timbrada(cliente_http)
    execute("UPDATE CFDI_FACTURAS SET FAC_XML_TIMBRADO=? WHERE FAC_ID=? AND EMP_ID=?",
            ['<cfdi:Comprobante Version="4.0"/>', fac_id, emp_id])
    t = _token(cliente_http)
    r = cliente_http.get('/api/cfdi/facturas/%s/xml' % fac_id, headers=_hdr(t))
    assert r.status_code == 200
    assert r.headers['Content-Type'].startswith('application/xml')
    assert 'attachment' in r.headers['Content-Disposition']
    assert '.xml' in r.headers['Content-Disposition']
    assert 'Version="4.0"' in r.get_data(as_text=True)


def test_sin_pac_el_pdf_no_finge_y_ofrece_la_representacion(cliente_http, sin_llave_facturapi):
    """En modo PRUEBA el PDF sale marcado como PRUEBA (#48); una factura que se
    dice timbrada pero no tiene id de FacturAPI no inventa un PDF: dice por que
    y ofrece la representacion impresa."""
    from db import execute
    fac_id, emp_id = _factura_timbrada(cliente_http)
    t = _token(cliente_http)
    r = cliente_http.get('/api/cfdi/facturas/%s/pdf' % fac_id, headers=_hdr(t))
    assert r.status_code == 200
    assert r.data.startswith(b'%PDF')
    assert '-PRUEBA.pdf' in r.headers['Content-Disposition']

    execute("UPDATE CFDI_FACTURAS SET FAC_MODO=NULL, FAC_FACTURAPI_ID=NULL, FAC_PDF_URL=NULL "
            "WHERE FAC_ID=? AND EMP_ID=?", [fac_id, emp_id])
    r = cliente_http.get('/api/cfdi/facturas/%s/pdf' % fac_id, headers=_hdr(t))
    assert r.status_code == 404
    d = r.get_json()
    assert 'identificador de FacturAPI' in d['error']
    assert d['representacion'] == '/api/cfdi/facturas/%s/representacion' % fac_id
    r = cliente_http.get(d['representacion'], headers=_hdr(t))
    assert r.status_code == 200


def test_una_factura_de_otra_empresa_no_se_descarga(cliente_http):
    from db import query, execute
    t = _token(cliente_http)
    otra = query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ID <> ? ORDER BY EMP_ID LIMIT 1", [_emp1()])
    if not otra:
        execute("INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_RFC) VALUES ('OTRA SA', 'OTR010101AB1')")
        otra = query("SELECT EMP_ID FROM EMPRESAS ORDER BY EMP_ID DESC LIMIT 1")
    emp_otra = otra[0]['EMP_ID']
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_ESTATUS, "
            "FAC_XML_TIMBRADO) VALUES (?, 'X', '1', 50, 'TIMBRADA', '<xml/>')", [emp_otra])
    ajena = query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=? ORDER BY FAC_ID DESC LIMIT 1",
                  [emp_otra])[0]['FAC_ID']
    for ruta in ('xml', 'pdf', 'representacion'):
        r = cliente_http.get('/api/cfdi/facturas/%s/%s' % (ajena, ruta), headers=_hdr(t))
        assert r.status_code == 404, ruta
        assert '<xml/>' not in r.get_data(as_text=True)
