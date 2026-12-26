"""Limites de plan: una sola fuente (SAAS_PLANES), aplicados antes de cada alta
con 402 + plan sugerido, y Enterprise ilimitado de verdad (NULL = sin tope)."""
import uuid

import pytest

from db import query, execute
from tests.billing_fixtures import crear_tenant, token, headers, superadmin_headers, fijar


def _hoy():
    """El dia del negocio (Mexico), como saas_billing.hoy()."""
    from fechas import hoy
    return hoy()


@pytest.fixture
def plan_mini():
    """Plan temporal con topes chicos (barato, para que el siguiente sea Starter)."""
    codigo = 'W4MINI' + uuid.uuid4().hex[:4].upper()
    execute("INSERT INTO SAAS_PLANES (PLAN_NOMBRE, PLAN_CODIGO, PLAN_PRECIO_MENSUAL, PLAN_MAX_CHOFERES, "
            "PLAN_MAX_ENVIOS_MES, PLAN_MAX_USUARIOS, PLAN_ACTIVO, PLAN_ORDEN) VALUES (?, ?, 1, 1, 2, 1, 'S', 0)",
            ['Mini', codigo])
    pid = query("SELECT PLAN_ID FROM SAAS_PLANES WHERE PLAN_CODIGO=?", [codigo])[0]['PLAN_ID']
    yield pid
    execute("UPDATE SAAS_PLANES SET PLAN_ACTIVO='N', PLAN_CODIGO=NULL WHERE PLAN_ID=?", [pid])


def _tenant_en(plan_id):
    t = crear_tenant('STARTER')
    fijar(t['emp_id'], PLAN_ID=plan_id)
    return t


def _pedido():
    return {'clienteNombre': 'Cliente', 'destinoDir': 'Calle 1', 'destinoLat': 19.4, 'destinoLon': -99.1,
            'costoTotal': 100, 'formaPago': 'EFECTIVO'}


def test_planes_publicos_desde_la_tabla(client):
    data = {p['id']: p for p in client.get('/api/billing/planes').get_json()['data']}
    # Por defecto: el limite MAS ALTO que promete cualquier pagina publica.
    assert (data['STARTER']['max_choferes'], data['STARTER']['max_pedidos_mes'],
            data['STARTER']['max_usuarios']) == (10, 1000, 5)
    assert (data['PRO']['max_choferes'], data['PRO']['max_pedidos_mes'], data['PRO']['max_usuarios']) == (50, 10000, 20)
    ent = data['ENTERPRISE']
    assert ent['max_choferes'] is None and ent['max_pedidos_mes'] is None and ent['max_usuarios'] is None
    assert [data[k]['price_mxn'] for k in ('STARTER', 'PRO', 'ENTERPRISE')] == [999, 2499, 5999]


def test_get_plan_config_lee_de_la_tabla():
    from payment_service import get_plan_config
    assert get_plan_config('PRO')['max_choferes'] == 50
    assert get_plan_config('ENTERPRISE')['max_choferes'] is None


def test_alta_chofer_bloqueada_con_402_y_upgrade(client):
    t = crear_tenant('STARTER')
    for i in range(10):
        execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_ESTATUS) VALUES (?, ?, 'ACTIVO')",
                [t['emp_id'], f'Chofer {i}'])
    # los dados de baja no cuentan
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_ESTATUS) VALUES (?, 'Baja', 'INACTIVO')", [t['emp_id']])
    r = client.post('/api/choferes', headers=headers(token(t)), json={'nombre': 'Once'})
    assert r.status_code == 402
    body = r.get_json()
    assert body['code'] == 'LIMITE_PLAN' and body['maximo'] == 10 and body['usado'] == 10
    assert body['plan_sugerido']['codigo'] == 'PRO'
    assert 'Pro' in body['error']
    n = query("SELECT COUNT(*) AS N FROM CHOFERES WHERE EMP_ID=? AND CHO_NOMBRE='Once'", [t['emp_id']])[0]['N']
    assert n == 0


def test_alta_pedido_bloqueada_al_llegar_al_tope_del_mes(client, plan_mini):
    t = _tenant_en(plan_mini)
    h = headers(token(t))
    assert client.post('/api/pedidos', headers=h, json=_pedido()).status_code in (200, 201)
    assert client.post('/api/pedidos', headers=h, json=_pedido()).status_code in (200, 201)
    r = client.post('/api/pedidos', headers=h, json=_pedido())
    assert r.status_code == 402
    assert r.get_json()['plan_sugerido']['codigo'] == 'STARTER'
    # otros caminos de alta de pedidos tambien respetan el tope
    r = client.post('/api/ecommerce/sync', headers=h, json={'platform': 'shopify', 'order': {'customer_name': 'x'}})
    assert r.status_code == 402


def test_mobile_shipments_respeta_el_tope(client, plan_mini):
    t = _tenant_en(plan_mini)
    from security import hash_password
    usuario = 'cli' + uuid.uuid4().hex[:8]
    execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO) "
            "VALUES (?, ?, ?, 'Cliente', ?, 'cliente', 'S')",
            [t['emp_id'], usuario, hash_password('x'), f'{usuario}@w4test.mx'])
    usu_id = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", [usuario])[0]['USU_ID']
    from auth import generate_token
    h = headers(generate_token(usu_id, t['emp_id'], 'cliente', usuario))
    for _ in range(2):
        execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_ESTADO, PED_FECHA_PEDIDO) "
                "VALUES (?, 'x', 'PENDIENTE', ?)", [t['emp_id'], _hoy().isoformat() + ' 10:00:00'])
    r = client.post('/api/shipments', headers=h, json={'destination_address': 'Calle 2', 'dest_lat': 19.4,
                                                       'dest_lng': -99.1})
    assert r.status_code == 402 and r.get_json()['code'] == 'LIMITE_PLAN'


def test_usuarios_del_panel_cuentan_choferes_no(client, plan_mini):
    t = _tenant_en(plan_mini)  # tope 1 usuario y ya tiene al admin
    h = headers(token(t))
    r = client.post('/api/usuarios', headers=h, json={'usuario': 'op' + uuid.uuid4().hex[:6], 'nombre': 'Op',
                                                      'password': 'Clave-123!', 'rol': 'operacion'})
    assert r.status_code == 402
    r = client.post('/api/usuarios', headers=h, json={'usuario': 'ch' + uuid.uuid4().hex[:6], 'nombre': 'Ch',
                                                      'password': 'Clave-123!', 'rol': 'chofer'})
    assert r.status_code == 200, r.get_json()


def test_enterprise_ilimitado_de_verdad(client):
    from saas_billing import verificar_limite, activar_periodo, sumar_meses
    t = crear_tenant('STARTER')
    activar_periodo(t['emp_id'], 'ENTERPRISE', 'MANUAL', sumar_meses(_hoy(), 1))
    emp = query("SELECT EMP_PLAN, EMP_MAX_CHOFERES, EMP_MAX_PEDIDOS_MES, EMP_MAX_USUARIOS FROM EMPRESAS "
                "WHERE EMP_ID=?", [t['emp_id']])[0]
    assert emp['EMP_PLAN'] == 'ENTERPRISE'
    assert emp['EMP_MAX_CHOFERES'] is None and emp['EMP_MAX_PEDIDOS_MES'] is None  # antes 100/10,000
    for recurso in ('choferes', 'pedidos_mes', 'usuarios'):
        assert verificar_limite(t['emp_id'], recurso, incremento=1_000_000) is None
    lim = client.get('/api/billing/limits', headers=headers(token(t))).get_json()['data']
    assert lim['allowed'] is True and lim['limits']['choferes']['max'] is None


def test_superadmin_edita_limites_y_admin_no(client, plan_mini):
    t = _tenant_en(plan_mini)
    r = client.put(f'/api/saas/planes/{plan_mini}', headers=headers(token(t)), json={'max_choferes': 999})
    assert r.status_code == 403
    sa = superadmin_headers(t['emp_id'])
    r = client.put(f'/api/saas/planes/{plan_mini}', headers=sa, json={'max_choferes': None, 'precio': 5})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['data']['max_choferes'] is None
    from saas_billing import verificar_limite
    assert verificar_limite(t['emp_id'], 'choferes', incremento=500) is None
    r = client.put(f'/api/saas/planes/{plan_mini}', headers=sa, json={'max_choferes': -3})
    assert r.status_code == 400
    audit = query("SELECT 1 FROM AUDIT_LOG WHERE AUD_ACCION='saas_plan_updated' AND AUD_REGISTRO_ID=?",
                  [plan_mini])
    assert audit


def test_onboarding_toma_limites_de_la_tabla(client, monkeypatch):
    # En produccion (Postgres) estas columnas las crea el esquema; el SQLite de
    # pruebas no las trae y sin ellas el alta truena antes de llegar al plan.
    for col in ('EMP_REFERRAL_CODE TEXT', 'EMP_REFERRED_BY INTEGER', 'EMP_VERIFICATION_TOKEN TEXT',
                'EMP_VERIFICATION_EXPIRES TEXT', "EMP_EMAIL_VERIFIED TEXT DEFAULT 'S'"):
        try:
            execute('ALTER TABLE EMPRESAS ADD COLUMN ' + col)
        except Exception:
            pass
    # SQLite no consume el RETURNING via execute(); se emula como en db.execute_returning sin PG.
    import re
    import server

    def _sin_returning(sql, params=None):
        m = re.search(r'RETURNING\s+(\w+)\s*$', sql)
        execute(re.sub(r'\s+RETURNING\s+\w+\s*$', '', sql), params)
        tabla = re.search(r'INSERT INTO (\w+)', sql).group(1)
        return query(f'SELECT MAX({m.group(1)}) AS ID FROM {tabla}')[0]['ID']
    monkeypatch.setattr(server, 'execute_returning', _sin_returning)
    tag = uuid.uuid4().hex[:8]
    r = client.post('/api/onboarding/register', json={
        'empresa': {'nombre': f'Onb {tag}', 'rfc': f'ONB{tag}'.upper()},
        'usuario': {'email': f'onb-{tag}@w4test.mx', 'password': 'Clave-Segura-123', 'usuario': f'onb{tag}',
                    'nombre': 'Onb'},
        'plan': 'PRO',
        'legal': {'terminos': True, 'privacidad': True}})
    assert r.status_code == 200, r.get_json()
    emp_id = r.get_json()['emp_id']
    emp = query("SELECT EMP_PLAN, EMP_MAX_CHOFERES, EMP_MAX_PEDIDOS_MES, EMP_MAX_USUARIOS FROM EMPRESAS "
                "WHERE EMP_ID=?", [emp_id])[0]
    assert (emp['EMP_PLAN'], emp['EMP_MAX_CHOFERES'], emp['EMP_MAX_PEDIDOS_MES'], emp['EMP_MAX_USUARIOS']) == \
        ('PRO', 50, 10000, 20)
    s = query("SELECT S.SUS_ESTADO, P.PLAN_CODIGO FROM SAAS_SUSCRIPCIONES S JOIN SAAS_PLANES P "
              "ON P.PLAN_ID=S.PLAN_ID WHERE S.EMP_ID=?", [emp_id])[0]
    assert s['SUS_ESTADO'] == 'TRIAL' and s['PLAN_CODIGO'] == 'PRO'
