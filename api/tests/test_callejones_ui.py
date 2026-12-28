# -*- coding: utf-8 -*-
"""Callejones sin salida: el sistema le pide algo a la persona y no hay donde hacerlo.

Clase de falla ya vista tres veces (series de folios, reenvio de verificacion,
llave del PAC). Estas pruebas no miran "si truena", sino si el cliente puede
llegar a donde el propio mensaje lo manda.
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

WEB = os.path.join(os.path.dirname(__file__), '..', 'web')


def _lee(nombre):
    with open(os.path.join(WEB, nombre), encoding='utf-8') as fh:
        return fh.read()


def test_el_correo_sin_verificar_tiene_donde_pedir_otro_enlace():
    """El login responde "solicita un nuevo enlace": tiene que haber donde pedirlo."""
    index = _lee('index.html')
    assert '/api/auth/resend-verification' in index, 'el login no ofrece reenviar el correo'
    assert 'email_verification_required' in index, 'el login ignora el aviso del servidor'


def test_la_pantalla_de_la_llave_del_pac_se_alcanza_desde_el_panel():
    """Sin la llave del PAC todo se timbra en modo PRUEBA (sin validez fiscal)."""
    assert os.path.exists(os.path.join(WEB, 'fiscal-onboarding.html'))
    panel = _lee('panel-admin.html') + _lee('panel-admin.js')
    assert 'fiscal-onboarding.html' in panel, 'la pantalla de la llave fiscal quedo huerfana'
    # El aviso se traduce (clave ajs.modo_prueba en i18n/*.json): basta con que el
    # panel lo muestre por su clave o con el texto en espanol.
    with open(os.path.join(WEB, 'i18n', 'es.json'), encoding='utf-8') as fh:
        aviso = json.load(fh)['ajs']['modo_prueba']
    assert 'PRUEBA' in aviso.upper()
    assert ('Modo PRUEBA' in panel or "_t('ajs.modo_prueba')" in panel) and 'fiscal-onboarding.html' in panel, (
        'el aviso de modo PRUEBA no lleva a ningun lado')


@pytest.mark.parametrize('pagina', ['panel-admin.html', 'panel-operacion.html', 'panel-cliente.html',
                                    'panel-chofer.html', 'index.html'])
def test_ningun_enlace_del_menu_apunta_a_una_pagina_que_no_existe(pagina):
    html = _lee(pagina)
    for destino in set(re.findall(r'href="([a-zA-Z0-9_-]+\.html)"', html)):
        assert os.path.exists(os.path.join(WEB, destino)), \
            '%s enlaza a %s y ese archivo no existe' % (pagina, destino)


@pytest.mark.parametrize('ruta', ['/fiscal-onboarding.html', '/fiscal-settings.html'])
def test_el_servidor_sirve_la_pantalla_de_la_llave_fiscal(client, ruta):
    r = client.get(ruta)
    assert r.status_code == 200
    assert b'fiscal/config' in r.data


def test_una_direccion_mal_escrita_no_deja_al_cliente_en_un_error_pelon(client):
    r = client.get('/pagina-que-no-existe')
    assert r.status_code == 404
    assert b'Last Mile' in r.data, 'el 404 no muestra la pagina del sistema'


def test_el_asistente_fiscal_renueva_la_sesion(client):
    """Sin auth.js, un token vencido hacia fallar el guardado sin explicacion."""
    assert 'js/auth.js' in _lee('fiscal-onboarding.html')


def test_reenviar_verificacion_responde_sin_delatar_quien_tiene_cuenta(client):
    r = client.get('/api/auth/resend-verification')
    assert r.status_code in (404, 405)
    # La respuesta tiene que ser la MISMA exista o no la cuenta. Con el correo
    # configurado es el mensaje vago; sin configurar, el aviso de que no se
    # puede enviar: lo que nunca cambia es segun exista la cuenta.
    r1 = client.post('/api/auth/resend-verification', json={'email': 'no.existe.xyz@ejemplo.mx'})
    r2 = client.post('/api/auth/resend-verification', json={'email': 'admin@demo.mx'})
    assert r1.status_code == r2.status_code
    assert r1.get_json() == r2.get_json()
    assert r1.status_code in (200, 503)
    r = client.post('/api/auth/resend-verification', json={})
    assert r.status_code == 400


def test_los_avisos_no_pintan_html_del_servidor():
    """data.error entra al toast: va como texto, no como HTML."""
    theme = _lee(os.path.join('js', 'theme.js'))
    assert 'textContent = message' in theme
    assert '<span>${message}</span>' not in theme
