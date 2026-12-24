"""Quien contrata tiene que poder salirse, y encontrar por donde.

La pagina /eliminar-cuenta.html ya funcionaba, pero solo la enlazaban las dos
apps moviles; y quien dio de alta la empresa desde la web no tenia ninguna
forma de cerrarla.
"""
import io
import json
import os
import uuid

import pytest

from db import query, execute

WEB = os.path.join(os.path.dirname(__file__), '..', 'web')


def _lee(nombre):
    return io.open(os.path.join(WEB, nombre), encoding='utf-8').read()


# --- que la salida se pueda encontrar ---------------------------------------

def test_la_pagina_de_baja_se_enlaza_desde_la_web():
    """Antes solo la enlazaban las apps: en la web era una pagina huerfana."""
    # OJO: `/` sirve landing.html; index.html es el login. La portada de
    # verdad es la primera de la lista.
    for pagina in ('landing.html', 'landing-v2.html', 'index.html',
                   'panel-cliente.html', 'panel-chofer.html'):
        assert 'eliminar-cuenta.html' in _lee(pagina), \
            'desde %s no se llega a dar de baja la cuenta' % pagina


def test_el_panel_del_admin_ofrece_cerrar_la_cuenta():
    panel = _lee('panel-admin.html') + _lee('panel-admin.js')
    assert 'modalBajaEmpresa' in panel
    assert '/api/empresa/baja' in panel, 'el boton no llama a ningun lado'
    assert 'baja.titulo' in panel, 'sin texto traducible'


def test_los_textos_de_la_baja_estan_en_los_12_idiomas():
    base = os.path.join(WEB, 'i18n')
    claves = ['titulo', 'boton', 'enlace', 'explica', 'explica_modal',
              'confirma_nombre', 'password', 'confirmar']
    for idi in ('es', 'en', 'pt', 'fr', 'de', 'it', 'nl', 'zh', 'ja', 'ko', 'ar', 'hi'):
        d = json.load(io.open(os.path.join(base, '%s.json' % idi), encoding='utf-8'))
        for k in claves:
            assert d.get('baja', {}).get(k), 'falta baja.%s en %s' % (k, idi)


# --- la baja de la empresa --------------------------------------------------

@pytest.fixture
def empresa_de_prueba(client):
    """Una empresa con su admin, creada y borrada por la prueba."""
    suf = uuid.uuid4().hex[:6].upper()
    nombre = 'BAJA PRUEBA %s' % suf
    rfc = 'BAJ%s0A1' % suf[:6]
    from security import hash_password
    emp_id = None
    try:
        execute("INSERT INTO EMPRESAS (EMP_RFC, EMP_NOMBRE, EMP_EMAIL, EMP_ESTATUS, EMP_EMAIL_VERIFIED) "
                "VALUES (?, ?, ?, 'ACTIVA', 'S')", [rfc, nombre, 'baja.%s@ejemplo.mx' % suf.lower()])
        emp_id = query('SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC = ?', [rfc])[0]['EMP_ID']
        usuario = 'baja%s' % suf.lower()
        execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_NOMBRE, USU_EMAIL, USU_PASS, "
                "USU_ROL, USU_ACTIVO) VALUES (?, ?, 'Dueno', ?, ?, 'admin', 'S')",
                [emp_id, usuario, 'duenos.%s@ejemplo.mx' % suf.lower(), hash_password('Abcd1234!xy')])
        usu_id = query('SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO = ?', [usuario])[0]['USU_ID']
        r = client.post('/api/auth/login', json={'user': usuario, 'pass': 'Abcd1234!xy'})
        token = (r.get_json() or {}).get('token')
        assert token, r.data
        yield {'emp_id': emp_id, 'usu_id': usu_id, 'nombre': nombre, 'usuario': usuario,
               'headers': {'Authorization': 'Bearer %s' % token, 'X-Emp-Id': str(emp_id)}}
    finally:
        if emp_id:
            for t, col in (('TRACKING', 'EMP_ID'), ('PEDIDOS', 'EMP_ID'), ('CLIENTES_LM', 'EMP_ID'),
                           ('CHOFERES', 'EMP_ID'), ('VEHICULOS', 'EMP_ID'), ('ZONAS', 'ZON_EMP_ID'),
                           ('AUDIT_LOG', 'EMP_ID'), ('USUARIOS', 'USU_EMP_ID'), ('EMPRESAS', 'EMP_ID')):
                try:
                    execute('DELETE FROM %s WHERE %s = ?' % (t, col), [emp_id])
                except Exception:
                    pass


def test_sin_la_contrasena_no_se_cierra(client, empresa_de_prueba):
    r = client.post('/api/empresa/baja', headers=empresa_de_prueba['headers'],
                    json={'confirmacion': empresa_de_prueba['nombre'], 'password': 'otra-cosa'})
    assert r.status_code == 403
    emp = query('SELECT EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID = ?', [empresa_de_prueba['emp_id']])[0]
    assert emp['EMP_ESTATUS'] == 'ACTIVA', 'la cuenta no debia tocarse'


def test_sin_escribir_el_nombre_no_se_cierra_y_se_dice_cual_es(client, empresa_de_prueba):
    r = client.post('/api/empresa/baja', headers=empresa_de_prueba['headers'],
                    json={'confirmacion': 'otra empresa', 'password': 'Abcd1234!xy'})
    assert r.status_code == 400
    d = r.get_json()
    assert d['code'] == 'CONFIRMACION'
    assert empresa_de_prueba['nombre'] in d['error'], 'tiene que decir que escribir'


def test_con_envios_en_camino_no_se_cierra(client, empresa_de_prueba):
    emp_id = empresa_de_prueba['emp_id']
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO) "
            "VALUES (?, 'Quien sea', 'Calle 1', 'EN_RUTA')", [emp_id])
    try:
        r = client.post('/api/empresa/baja', headers=empresa_de_prueba['headers'],
                        json={'confirmacion': empresa_de_prueba['nombre'], 'password': 'Abcd1234!xy'})
        assert r.status_code == 409
        d = r.get_json()
        assert d['code'] == 'ENVIOS_EN_CURSO'
        assert '1 envio' in d['error'], d['error']
    finally:
        execute("DELETE FROM PEDIDOS WHERE EMP_ID = ?", [emp_id])


def test_la_baja_cierra_la_cuenta_cancela_pendientes_y_conserva_lo_fiscal(client, empresa_de_prueba):
    emp_id = empresa_de_prueba['emp_id']
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO, PED_COSTO_TOTAL) "
            "VALUES (?, 'Quien sea', 'Calle 1', 'PENDIENTE', 250)", [emp_id])
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_ESTADO, PED_COSTO_TOTAL) "
            "VALUES (?, 'Quien sea', 'Calle 2', 'ENTREGADO', 400)", [emp_id])

    r = client.post('/api/empresa/baja', headers=empresa_de_prueba['headers'],
                    json={'confirmacion': empresa_de_prueba['nombre'].lower(),
                          'password': 'Abcd1234!xy'})
    assert r.status_code == 200, r.data
    d = r.get_json()
    assert d['success'] is True
    assert d['envios_cancelados'] == 1
    assert 'CFF art. 30' in d['conservado'], 'hay que decir que se conserva y por que'

    emp = query('SELECT EMP_ESTATUS FROM EMPRESAS WHERE EMP_ID = ?', [emp_id])[0]
    assert emp['EMP_ESTATUS'] == 'CANCELADA'
    usuarios = query('SELECT USU_ACTIVO, USU_NOMBRE, USU_EMAIL FROM USUARIOS WHERE USU_EMP_ID = ?', [emp_id])
    assert usuarios and all(u['USU_ACTIVO'] == 'N' for u in usuarios), 'alguien sigue pudiendo entrar'
    assert all('baja.invalid' in (u['USU_EMAIL'] or '') for u in usuarios), 'el correo no se anonimizo'
    entregado = query("SELECT PED_COSTO_TOTAL FROM PEDIDOS WHERE EMP_ID=? AND PED_ESTADO='ENTREGADO'", [emp_id])
    assert entregado and float(entregado[0]['PED_COSTO_TOTAL']) == 400, 'lo entregado no se borra: es fiscal'


def test_despues_de_la_baja_ya_no_se_puede_entrar(client, empresa_de_prueba):
    client.post('/api/empresa/baja', headers=empresa_de_prueba['headers'],
                json={'confirmacion': empresa_de_prueba['nombre'], 'password': 'Abcd1234!xy'})
    r = client.post('/api/auth/login', json={'user': empresa_de_prueba['usuario'],
                                             'pass': 'Abcd1234!xy'})
    d = r.get_json() or {}
    assert d.get('success') is not True, 'la cuenta cerrada sigue dejando entrar'
    assert not d.get('token')


def test_la_sesion_abierta_deja_de_servir_tras_la_baja(client, empresa_de_prueba):
    """Desactivar al usuario cierra el login, pero el token ya emitido seguia valido."""
    headers = empresa_de_prueba['headers']
    client.post('/api/empresa/baja', headers=headers,
                json={'confirmacion': empresa_de_prueba['nombre'], 'password': 'Abcd1234!xy'})
    r = client.get('/api/pedidos', headers=headers)
    assert r.status_code in (401, 403), 'el token de antes de la baja sigue trabajando'


def test_no_se_puede_cerrar_dos_veces(client, empresa_de_prueba):
    headers = empresa_de_prueba['headers']
    cuerpo = {'confirmacion': empresa_de_prueba['nombre'], 'password': 'Abcd1234!xy'}
    assert client.post('/api/empresa/baja', headers=headers, json=cuerpo).status_code == 200
    r = client.post('/api/empresa/baja', headers=headers, json=cuerpo)
    assert r.status_code in (401, 403, 409), r.data
