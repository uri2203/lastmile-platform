"""El alta tiene que decir la verdad sobre el correo de verificacion.

La cuenta nace PENDIENTE_VERIFICACION y el login la rechaza hasta verificar.
Si el correo no sale, callarlo deja al cliente esperando un correo que no va a
llegar, sin saber por que no puede entrar.
"""
import io
import json
import os
import uuid

import pytest

from db import query, execute


def _datos_alta():
    suf = uuid.uuid4().hex[:6].upper()
    return {
        'empresa': {'nombre': 'PRUEBA CORREO %s' % suf,
                    'rfc': 'PCO%s0A1' % suf[:6],
                    'ciudad': 'Guadalajara', 'codigoPostal': '45040'},
        'usuario': {'nombre': 'Prueba Correo', 'usuario': 'prueba%s' % suf.lower(),
                    'email': 'prueba.%s@ejemplo.mx' % suf.lower(),
                    'password': 'Abcd1234!xy', 'telefono': '3312345678'},
        'plan': 'STARTER'
    }


@pytest.fixture
def limpia():
    creados = []
    yield creados
    for rfc in creados:
        filas = query('SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC = ?', [rfc])
        for f in filas:
            eid = f['EMP_ID']
            # El alta siembra datos de ejemplo (clientes, zonas, tracking...):
            # si no se borran todos, la empresa no se puede borrar y la base de
            # pruebas se va llenando corrida tras corrida.
            for t, col in (('TRACKING', 'EMP_ID'), ('PEDIDOS', 'EMP_ID'),
                           ('CLIENTES_LM', 'EMP_ID'), ('CHOFERES', 'EMP_ID'),
                           ('VEHICULOS', 'EMP_ID'), ('ZONAS', 'ZON_EMP_ID'),
                           ('FISCAL_DOCUMENTS', 'EMP_ID'),
                           ('TENANT_FISCAL_DATA', 'EMP_ID'),
                           ('TENANT_FISCAL_CONFIG', 'EMP_ID'),
                           ('USUARIOS', 'USU_EMP_ID'),
                           ('REFERRALS', 'REFREFERRED_EMP_ID'), ('EMPRESAS', 'EMP_ID')):
                try:
                    execute('DELETE FROM %s WHERE %s = ?' % (t, col), [eid])
                except Exception:
                    pass


def _alta(client, datos):
    return client.post('/api/onboarding/register', json=datos)


def test_si_el_correo_no_sale_el_alta_lo_dice(client, limpia, monkeypatch):
    """Sin RESEND_API_KEY el envio no ocurre: hay que avisarlo, no fingir."""
    from notification_service import email_service
    monkeypatch.setattr(email_service, 'enabled', False, raising=False)
    datos = _datos_alta()
    limpia.append(datos['empresa']['rfc'].upper())

    r = _alta(client, datos)
    assert r.status_code == 200, r.data
    d = r.get_json()
    assert d['success'] is True, 'la cuenta si se crea'
    assert d['correo_enviado'] is False, 'tiene que decir que el correo no salio'
    assert 'no puedes entrar' in d['message'], d['message']
    assert d['correo_estado'] == 'NO_CONFIGURADO'


def test_si_el_correo_sale_lo_dice_y_pide_verificar(client, limpia, monkeypatch):
    from notification_service import email_service
    monkeypatch.setattr(email_service, 'enabled', True, raising=False)
    monkeypatch.setattr(email_service, 'send',
                        lambda **kw: {'success': True, 'status': 'ENVIADO'}, raising=False)
    datos = _datos_alta()
    limpia.append(datos['empresa']['rfc'].upper())

    d = _alta(client, datos).get_json()
    assert d['correo_enviado'] is True
    assert 'verifica' in d['message'].lower()
    assert d['email'] == datos['usuario']['email'], 'el aviso necesita a donde se mando'


def test_la_cuenta_nace_sin_poder_entrar(client, limpia, monkeypatch):
    """Por eso importa el aviso: el login la rechaza hasta verificar."""
    from notification_service import email_service
    monkeypatch.setattr(email_service, 'enabled', False, raising=False)
    datos = _datos_alta()
    limpia.append(datos['empresa']['rfc'].upper())
    _alta(client, datos)

    emp = query('SELECT EMP_ESTATUS, EMP_EMAIL_VERIFIED FROM EMPRESAS WHERE EMP_RFC = ?',
                [datos['empresa']['rfc'].upper()])[0]
    assert emp['EMP_ESTATUS'] == 'PENDIENTE_VERIFICACION'
    assert emp['EMP_EMAIL_VERIFIED'] == 'N'

    r = client.post('/api/auth/login', json={'user': datos['usuario']['usuario'],
                                             'pass': datos['usuario']['password']})
    d = r.get_json()
    assert d.get('success') is False, 'una cuenta sin verificar no debe poder entrar'
    assert d.get('email_verification_required') is True, d


def test_el_reenvio_avisa_cuando_no_hay_correo_sin_delatar_cuentas(client, monkeypatch):
    """La misma respuesta exista o no la cuenta: si no, el 503 diria cuales existen."""
    from notification_service import email_service
    monkeypatch.setattr(email_service, 'enabled', False, raising=False)

    r1 = client.post('/api/auth/resend-verification', json={'email': 'admin@demo.mx'})
    r2 = client.post('/api/auth/resend-verification',
                     json={'email': 'no.existe.%s@ejemplo.mx' % uuid.uuid4().hex[:8]})
    assert r1.status_code == 503 and r2.status_code == 503
    assert r1.get_json() == r2.get_json(), 'la respuesta no puede cambiar segun exista la cuenta'
    assert r1.get_json()['correo_estado'] == 'NO_CONFIGURADO'


def test_la_pantalla_de_alta_no_promete_un_login_que_no_funciona():
    """Decia "ya puedes iniciar sesion" y el login rechazaba la cuenta."""
    ruta = os.path.join(os.path.dirname(__file__), '..', 'web', 'register.html')
    html = io.open(ruta, encoding='utf-8').read()
    assert 'Ahora puedes iniciar sesión' not in html
    assert 'register.verifica' in html, 'tiene que pedir verificar antes de entrar'
    assert 'id="avisoCorreo"' in html, 'y avisar si el correo no salio'
    assert 'resend-verification' in html, 'con un boton para reintentar'


def test_los_textos_del_aviso_estan_en_los_12_idiomas():
    base = os.path.join(os.path.dirname(__file__), '..', 'web', 'i18n')
    claves = ['verifica', 'usuario_es', 'correo_fallo_titulo', 'correo_fallo',
              'reenviar', 'reenviando', 'reenviado']
    idiomas = ['es', 'en', 'pt', 'fr', 'de', 'it', 'nl', 'zh', 'ja', 'ko', 'ar', 'hi']
    for idi in idiomas:
        d = json.load(io.open(os.path.join(base, '%s.json' % idi), encoding='utf-8'))
        for k in claves:
            assert d.get('register', {}).get(k), 'falta register.%s en %s' % (k, idi)


def test_si_falla_la_consulta_principal_el_login_sigue_exigiendo_verificacion(
        client, limpia, monkeypatch):
    """La consulta de respaldo no trae la columna: antes eso apagaba la puerta."""
    import server
    from notification_service import email_service
    monkeypatch.setattr(email_service, 'enabled', False, raising=False)
    datos = _datos_alta()
    limpia.append(datos['empresa']['rfc'].upper())
    _alta(client, datos)

    original = server.query

    def falla_la_principal(sql, params=None):
        if 'EMP_EMAIL_VERIFIED' in sql and 'USUARIOS U' in sql:
            raise RuntimeError('columna inexistente (base vieja)')
        return original(sql, params)

    monkeypatch.setattr(server, 'query', falla_la_principal)
    r = client.post('/api/auth/login', json={'user': datos['usuario']['usuario'],
                                             'pass': datos['usuario']['password']})
    d = r.get_json()
    assert d.get('success') is False, 'sin la columna en la consulta, seguia dejando entrar'
    assert d.get('email_verification_required') is True, d
