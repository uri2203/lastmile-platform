# -*- coding: utf-8 -*-
"""Alta de la serie de folios desde el panel.

Sin una serie activa, timbrar responde "No hay folios disponibles: da de alta
una serie activa" (cfdi_service._asignar_folio), y hasta ahora las series solo
salian del seed: una empresa dada de alta por la aplicacion chocaba contra ese
mensaje sin tener donde darla de alta.
"""
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from db import query, execute  # noqa: E402


@pytest.fixture
def serie_nueva():
    """Una serie que no existe: la base de pruebas sobrevive entre corridas."""
    return 'S' + uuid.uuid4().hex[:5].upper()


def _activas(client, headers):
    r = client.get('/api/cfdi/folios', headers=headers)
    assert r.status_code == 200
    return [f for f in r.get_json()['data'] if str(f.get('FOL_ESTATUS', '')).upper() == 'ACTIVO']


def test_se_puede_dar_de_alta_una_serie(client, auth_headers, serie_nueva):
    r = client.post('/api/cfdi/folios', headers=auth_headers,
                    json={'serie': serie_nueva, 'inicio': 1, 'final': 5000})
    assert r.status_code == 200, r.get_json()
    assert serie_nueva in r.get_json()['message']
    activas = _activas(client, auth_headers)
    assert len(activas) == 1, 'solo puede haber una serie activa'
    assert activas[0]['FOL_SERIE'] == serie_nueva
    assert int(activas[0]['FOL_SIGUIENTE']) == 1


def test_una_empresa_sin_serie_ya_puede_timbrar(client, auth_headers, serie_nueva):
    """El callejon: el mensaje pedia dar de alta una serie y no habia donde."""
    from cfdi_service import _asignar_folio
    previas = query('SELECT * FROM CFDI_FOLIOS WHERE EMP_ID=1')
    execute('DELETE FROM CFDI_FOLIOS WHERE EMP_ID=1')
    try:
        serie, folio, err = _asignar_folio(1)
        assert err and 'No hay folios' in err
        r = client.post('/api/cfdi/folios', headers=auth_headers,
                        json={'serie': serie_nueva, 'inicio': 10, 'final': 900})
        assert r.status_code == 200
        serie, folio, err = _asignar_folio(1)
        assert err is None and serie == serie_nueva and folio == 10
    finally:
        execute('DELETE FROM CFDI_FOLIOS WHERE EMP_ID=1')
        for f in previas:
            execute('INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) '
                    'VALUES (1,?,?,?,?)',
                    [f['FOL_SERIE'], f['FOL_SIGUIENTE'], f['FOL_FINAL'], f['FOL_ESTATUS']])


def test_no_se_reinicia_el_consecutivo_sobre_folios_ya_usados(client, auth_headers, serie_nueva):
    """Dos facturas con el mismo folio en la misma serie: el SAT las rechaza."""
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_ESTATUS) "
            "VALUES (1, ?, '40', 100, 'TIMBRADA')", [serie_nueva])
    r = client.post('/api/cfdi/folios', headers=auth_headers,
                    json={'serie': serie_nueva, 'inicio': 40, 'final': 900})
    assert r.status_code == 400
    assert 'ya uso el folio 40' in r.get_json()['error']
    r = client.post('/api/cfdi/folios', headers=auth_headers,
                    json={'serie': serie_nueva, 'inicio': 41, 'final': 900})
    assert r.status_code == 200


@pytest.mark.parametrize('cuerpo', [
    {'serie': '', 'inicio': 1},
    {'serie': 'A-1', 'inicio': 1},
    {'serie': 'DEMASIADOLARGA12', 'inicio': 1},
    {'serie': 'A', 'inicio': 0},
    {'serie': 'A', 'inicio': 900, 'final': 100},
    {'serie': 'A', 'inicio': 'x'},
])
def test_series_invalidas_se_rechazan(client, auth_headers, cuerpo):
    r = client.post('/api/cfdi/folios', headers=auth_headers, json=cuerpo)
    assert r.status_code == 400
    assert r.get_json()['error']


def test_la_serie_es_de_cada_empresa(client, auth_headers, auth_headers_operador, serie_nueva):
    """Un operador no configura folios, y lo que se guarda es del tenant del token."""
    r = client.post('/api/cfdi/folios', headers=auth_headers_operador,
                    json={'serie': serie_nueva, 'inicio': 1})
    assert r.status_code in (401, 403)
    r = client.post('/api/cfdi/folios', headers=auth_headers,
                    json={'serie': serie_nueva, 'inicio': 1})
    assert r.status_code == 200
    assert all(f['EMP_ID'] == 1 for f in query('SELECT EMP_ID FROM CFDI_FOLIOS WHERE FOL_SERIE=?',
                                               [serie_nueva]))
