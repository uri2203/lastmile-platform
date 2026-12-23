"""Regresiones de seguridad y datos para la API movil (sin test_e2e)."""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)

MARK = 'HARDEN-TEST'


@pytest.fixture(scope='module')
def ctx():
    from server import app, limiter
    from db import execute
    app.config['TESTING'] = True
    limiter.enabled = False
    c = app.test_client()
    cli = c.post('/api/auth/login', json={'user': 'cliente1', 'pass': 'clie123'})
    adm = c.post('/api/auth/login', json={'user': 'admin', 'pass': 'admin123'})
    if cli.status_code != 200 or adm.status_code != 200:
        pytest.skip('no se pudo autenticar para los tests de hardening')
    hc = {'Authorization': 'Bearer ' + cli.get_json()['token'], 'Content-Type': 'application/json'}
    ha = {'Authorization': 'Bearer ' + adm.get_json()['token'], 'Content-Type': 'application/json'}
    state = {'pedidos': [], 'facturas': [], 'tokens': False}
    yield c, hc, ha, state
    for fac_id in state['facturas']:
        execute('DELETE FROM CFDI_FACTURAS WHERE FAC_ID=?', [fac_id])
    if state['tokens']:
        try:
            execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE push_token IN (?, ?)",
                    ['ExponentPushToken[harden-cliente]', 'ExponentPushToken[harden-admin]'])
        except Exception:
            pass
    for pid in state['pedidos']:
        execute('DELETE FROM PEDIDO_HISTORIAL WHERE PED_ID=?', [pid])
        execute('DELETE FROM ENTREGAS WHERE PED_ID=?', [pid])
        execute('DELETE FROM INCIDENCIAS WHERE PED_ID=?', [pid])
        execute('DELETE FROM PEDIDOS WHERE PED_ID=?', [pid])


def _new_pedido(state, numero, nombre, email, cho_id=None, estado='PENDIENTE'):
    from db import execute, query
    execute(
        "INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_EMAIL, "
        "PED_ESTADO, CHO_ID, PED_FECHA_PEDIDO) VALUES (1, ?, ?, ?, ?, ?, '2099-01-01 00:00:00')",
        [numero, nombre, email, estado, cho_id],
    )
    rows = query('SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=1 AND PED_NUMERO=? ORDER BY PED_ID DESC LIMIT 1',
                 [numero])
    pid = rows[0]['PED_ID']
    state['pedidos'].append(pid)
    return pid


def test_cliente_no_ve_pedidos_ajenos(ctx):
    c, hc, ha, state = ctx
    propio = f'{MARK}-OWN'
    ajeno = f'{MARK}-OTHER'
    _new_pedido(state, propio, 'Juan Perez Store', 'juan@perez.mx')
    _new_pedido(state, ajeno, 'Cliente Ajeno', f'{MARK.lower()}@other.mx')

    r = c.get('/api/shipments', headers=hc)
    assert r.status_code == 200
    nums = [s.get('tracking_number') for s in r.get_json()]
    assert propio in nums
    assert ajeno not in nums

    r2 = c.get('/api/shipments', headers=ha)
    nums_admin = [s.get('tracking_number') for s in r2.get_json()]
    assert ajeno in nums_admin


def test_invoices_cliente_filtra_por_identidad(ctx):
    from db import execute, query
    c, hc, ha, state = ctx
    folios = [f'{MARK}-INV-OWN', f'{MARK}-INV-OTHER']
    for folio, email in zip(folios, ['juan@perez.mx', f'{MARK.lower()}@other.mx']):
        execute(
            "INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_RECEPTOR_EMAIL, "
            "FAC_RECEPTOR_RAZON, FAC_TOTAL, FAC_ESTATUS, FAC_FECHA_EMISION) "
            "VALUES (1, 'H', ?, ?, 'Receptor Test', 100, 'TIMBRADA', '2099-01-01')",
            [folio, email],
        )
        f = query('SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=1 AND FAC_FOLIO=?', [folio])
        state['facturas'].append(f[0]['FAC_ID'])

    r = c.get('/api/invoices', headers=hc)
    assert r.status_code == 200
    vistos = [x['folio'] for x in r.get_json()]
    assert folios[0] in vistos
    assert folios[1] not in vistos

    r2 = c.get('/api/invoices', headers=ha)
    vistos_admin = [x['folio'] for x in r2.get_json()]
    assert all(f in vistos_admin for f in folios)


def test_evidence_photos_desde_fuentes_reales(ctx):
    from db import execute
    c, _hc, ha, state = ctx
    pid = _new_pedido(state, f'{MARK}-EVID', 'Cliente Evidencia', '')
    execute("INSERT INTO ENTREGAS (EMP_ID, PED_ID, ENT_ESTADO, ENT_EVIDENCIA) "
            "VALUES (1, ?, 'ENTREGADO', ?)", [pid, 'https://x/e1.jpg'])
    execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) "
            "VALUES (?, 'ENTREGADO', 'TEST', ?)",
            [pid, 'Fotos: https://x/e1.jpg https://x/e2.jpg'])

    r = c.get(f'/api/deliveries/{pid}', headers=ha)
    assert r.status_code == 200
    assert r.get_json()['evidence_photos'] == ['https://x/e1.jpg', 'https://x/e2.jpg']


def test_push_clientes_filtra_roles_y_dedupe(ctx):
    from db import USE_POSTGRES, execute
    from notification_service import send_push_to_clientes
    c, _hc, _ha, state = ctx
    pk = 'SERIAL PRIMARY KEY' if USE_POSTGRES else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    execute(
        f'CREATE TABLE IF NOT EXISTS MOBILE_PUSH_TOKENS ('
        f'id {pk}, emp_id INTEGER, usu_id INTEGER, '
        'push_token TEXT, platform TEXT, role TEXT, created_at TEXT)'
    )
    state['tokens'] = True
    token_cliente = 'ExponentPushToken[harden-cliente]'
    token_admin = 'ExponentPushToken[harden-admin]'
    execute("DELETE FROM MOBILE_PUSH_TOKENS WHERE emp_id=1 AND push_token IN (?, ?)",
            [token_cliente, token_admin])
    for usu_id, token, role in [(5, token_cliente, 'cliente'),
                                (6, token_cliente, 'cliente'),
                                (1, token_admin, 'admin')]:
        execute("INSERT INTO MOBILE_PUSH_TOKENS (emp_id, usu_id, push_token, platform, role) "
                "VALUES (1, ?, ?, 'ios', ?)", [usu_id, token, role])

    # El push va SOLO al cliente dueno del pedido (email del pedido = email del
    # usuario 5, cliente1); el token de usu 6 es el mismo dispositivo.
    pid = _new_pedido(state, f'{MARK}-PUSH', 'Cliente Push', 'juan@perez.mx', cho_id=1, estado='EN_RUTA')
    with mock.patch('requests.post') as post:
        send_push_to_clientes(1, 'hola', 'texto', pid)
        assert post.called
        sent = post.call_args.kwargs.get('json') or post.call_args[1].get('json')
        toks = [m['to'] for m in sent]
        assert toks.count(token_cliente) == 1
        assert token_admin not in toks
        assert sent[0]['data']['ped_id'] == pid
        assert sent[0]['data']['cho_id'] == 1
        assert sent[0]['data']['type'] == 'pedido_en_ruta'

    # Pedido de alguien sin cuenta en la app: no se avisa a ningun otro cliente.
    ajeno = _new_pedido(state, f'{MARK}-PUSH2', 'Otro', 'nadie@ajeno.mx', cho_id=1, estado='EN_RUTA')
    with mock.patch('requests.post') as post:
        send_push_to_clientes(1, 'hola', 'texto', ajeno)
        assert not post.called


def test_costo_no_se_toma_del_payload(ctx):
    from db import query
    from mobile_api import _calculate_shipping_cost
    c, _hc, ha, state = ctx
    destino = f'{MARK} Costo'
    r = c.post('/api/shipments', headers=ha, json={
        'destination_address': destino,
        'dest_lat': 19.4, 'dest_lng': -99.1,
        'weight_kg': 2, 'declared_value': 0,
        'service_type': 'estandar',
        'estimated_cost': 1, 'costoTotal': 2,
    })
    assert r.status_code == 200
    pid = r.get_json()['shipment']['id']
    state['pedidos'].append(pid)
    fila = query('SELECT PED_COSTO_TOTAL FROM PEDIDOS WHERE PED_ID=?', [pid])
    esperado = _calculate_shipping_cost(1, 'ESTANDAR', 2.0, 0.0, 19.4, -99.1, destino)
    assert float(fila[0]['PED_COSTO_TOTAL']) == esperado
    assert esperado != 1


def test_endpoints_readonly_solo_cliente(ctx):
    c, hc, ha, _state = ctx
    for path in ('/api/mobile/payment-methods', '/api/mobile/fiscal-profile'):
        r = c.get(path, headers=hc)
        assert r.status_code == 200
        assert r.get_json()['success'] is True
        assert c.get(path, headers=ha).status_code == 403

    perfil = c.get('/api/mobile/fiscal-profile', headers=hc).get_json()['data']
    assert perfil['email'] == 'juan@perez.mx'
    assert perfil['nombre'] == 'Juan Perez Store'
    assert 'ana@garcia.mx' not in str(perfil)
