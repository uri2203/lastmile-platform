"""Utilidades compartidas por las pruebas de apps moviles / COD / avisos / baja."""
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop('ALLOW_SETUP', None)


def registrar_pedido(pid):
    _CREADOS['pedidos'].append(pid)


def app_client():
    from server import app, limiter
    from db import check_empty, execute
    app.config['TESTING'] = True
    limiter.enabled = False
    if check_empty():
        from seed import seed
        seed()
    try:
        execute("UPDATE USUARIOS SET USU_FAILED_ATTEMPTS=0, USU_LOCKED_UNTIL=NULL")
    except Exception:
        pass
    return app.test_client()


_CREADOS = {'pedidos': [], 'usuarios': [], 'choferes': []}


def limpiar():
    """Borra lo que crearon las pruebas (la BD de pruebas persiste entre corridas)."""
    from db import execute
    for pid in _CREADOS['pedidos']:
        for sql in ("DELETE FROM DRIVER_CASH_HOLDINGS WHERE PED_ID=?", "DELETE FROM SETTLEMENT_LINE_ITEMS WHERE PED_ID=?",
                    "DELETE FROM PEDIDO_HISTORIAL WHERE PED_ID=?", "DELETE FROM ENTREGAS WHERE PED_ID=?",
                    "DELETE FROM INCIDENCIAS WHERE PED_ID=?", "DELETE FROM NOTIFICACIONES WHERE PED_ID=?",
                    "DELETE FROM PEDIDOS WHERE PED_ID=?"):
            try:
                execute(sql, [pid])
            except Exception:
                pass
    for cho in _CREADOS['choferes']:
        for sql in ("DELETE FROM DRIVER_SETTLEMENTS WHERE CHO_ID=?", "DELETE FROM TRACKING WHERE CHO_ID=?",
                    "DELETE FROM CHOFERES WHERE CHO_ID=?"):
            try:
                execute(sql, [cho])
            except Exception:
                pass
    for usu in _CREADOS['usuarios']:
        for sql in ("DELETE FROM MOBILE_PUSH_TOKENS WHERE usu_id=?", "DELETE FROM PUSH_SUBSCRIPTIONS WHERE user_id=?",
                    "UPDATE CHOFERES SET CHO_USU_ID=NULL WHERE CHO_USU_ID=?", "DELETE FROM USUARIOS WHERE USU_ID=?"):
            try:
                execute(sql, [str(usu) if 'PUSH_SUBSCRIPTIONS' in sql else usu])
            except Exception:
                pass
    for k in _CREADOS:
        _CREADOS[k].clear()


def uid():
    return uuid.uuid4().hex[:8]


def crear_usuario(rol, emp_id=1, email=None, password='Prueba123!', nombre=None):
    from db import execute, query
    from security import hash_password
    tag = uid()
    usuario = f't_{rol}_{tag}'
    email = email or f'{usuario}@pruebas.mx'
    execute(
        "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, USU_ACTIVO) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'S')",
        [emp_id, usuario, hash_password(password), nombre or f'Prueba {tag}', email, '5512345678', rol])
    row = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", [usuario])[0]
    _CREADOS['usuarios'].append(row['USU_ID'])
    return {'usu_id': row['USU_ID'], 'usuario': usuario, 'email': email, 'password': password, 'emp_id': emp_id}


def crear_chofer(emp_id=1, usu_id=None, email=''):
    from db import execute, query
    tag = uid()
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_EMAIL, CHO_ESTATUS, CHO_USU_ID) "
            "VALUES (?, ?, 'Prueba', ?, 'ACTIVO', ?)", [emp_id, f'Chofer{tag}', email, usu_id])
    cho_id = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_NOMBRE=?", [f'Chofer{tag}'])[0]['CHO_ID']
    _CREADOS['choferes'].append(cho_id)
    return cho_id


def chofer_ligado(emp_id=1):
    """Usuario chofer + perfil CHOFERES ligado por CHO_USU_ID."""
    u = crear_usuario('chofer', emp_id)
    u['cho_id'] = crear_chofer(emp_id, u['usu_id'])
    return u


def crear_pedido(emp_id=1, email='', cho_id=None, estado='PENDIENTE', forma_pago='EFECTIVO',
                 pago='PENDIENTE', costo=250.0, cli_id=None, telefono=''):
    from db import execute, query
    numero = f'TST-{uid()}'
    execute(
        "INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_CLIENTE_EMAIL, PED_CLIENTE_TELEFONO, "
        "PED_ESTADO, CHO_ID, PED_FORMA_PAGO, PED_PAGO_ESTATUS, PED_COSTO_TOTAL, CLI_ID, PED_DESTINO_DIR, "
        "PED_FECHA_PEDIDO) VALUES (?, ?, 'Cliente Prueba', ?, ?, ?, ?, ?, ?, ?, ?, 'Calle 1', '2020-01-01 00:00:00')",
        [emp_id, numero, email, telefono, estado, cho_id, forma_pago, pago, costo, cli_id])
    pid = query("SELECT PED_ID FROM PEDIDOS WHERE PED_NUMERO=?", [numero])[0]['PED_ID']
    _CREADOS['pedidos'].append(pid)
    return pid


def login(c, usuario, password):
    r = c.post('/api/auth/login', json={'user': usuario, 'pass': password})
    assert r.status_code == 200, r.get_data(as_text=True)
    d = r.get_json()
    return {'Authorization': 'Bearer ' + d['token'], 'Content-Type': 'application/json'}, d


def h(c, user):
    return login(c, user['usuario'], user['password'])[0]
