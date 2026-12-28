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


@pytest.fixture
def sin_series():
    """Empresa 1 sin ninguna serie (como una empresa recien dada de alta)."""
    previas = query('SELECT * FROM CFDI_FOLIOS WHERE EMP_ID=1')
    facturas_a = [f['FAC_ID'] for f in query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=1 AND FAC_SERIE='A'")]
    execute('DELETE FROM CFDI_FOLIOS WHERE EMP_ID=1')
    yield
    execute('DELETE FROM CFDI_FOLIOS WHERE EMP_ID=1')
    for fid in [f['FAC_ID'] for f in query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID=1 AND FAC_SERIE='A'")]:
        if fid not in facturas_a:
            execute('DELETE FROM CFDI_FACTURAS WHERE FAC_ID=?', [fid])
    for f in previas:
        execute('INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) '
                'VALUES (1,?,?,?,?)',
                [f['FOL_SERIE'], f['FOL_SIGUIENTE'], f['FOL_FINAL'], f['FOL_ESTATUS']])


def _mayor_folio_a():
    mayor = 0
    for f in query("SELECT FAC_FOLIO FROM CFDI_FACTURAS WHERE EMP_ID=1 AND FAC_SERIE='A'"):
        try:
            mayor = max(mayor, int(str(f['FAC_FOLIO']).strip()))
        except (TypeError, ValueError):
            pass
    return mayor


def test_una_empresa_sin_serie_ya_puede_timbrar(client, auth_headers, serie_nueva, sin_series):
    """El callejon: el mensaje pedia dar de alta una serie y no habia donde.

    Ahora ni siquiera hace falta darla de alta: la primera factura toma la
    serie A sola. El alta manual sigue funcionando encima de ella."""
    from cfdi_service import _asignar_folio
    serie, folio, err = _asignar_folio(1)
    assert err is None and serie == 'A' and folio == _mayor_folio_a() + 1
    r = client.post('/api/cfdi/folios', headers=auth_headers,
                    json={'serie': serie_nueva, 'inicio': 10, 'final': 900})
    assert r.status_code == 200
    serie, folio, err = _asignar_folio(1)
    assert err is None and serie == serie_nueva and folio == 10
    assert len(_activas(client, auth_headers)) == 1


def test_serie_automatica_no_repite_folios_ya_emitidos(sin_series):
    """La serie A automatica empieza despues del mayor folio A ya emitido."""
    from cfdi_service import _asignar_folio
    tope = _mayor_folio_a() + 57
    execute("INSERT INTO CFDI_FACTURAS (EMP_ID, FAC_SERIE, FAC_FOLIO, FAC_TOTAL, FAC_ESTATUS) "
            "VALUES (1, 'A', ?, 100, 'TIMBRADA')", [str(tope)])
    serie, folio, err = _asignar_folio(1)
    assert (serie, folio, err) == ('A', tope + 1, None)
    serie, folio, err = _asignar_folio(1)
    assert folio == tope + 2
    assert len(query("SELECT FOL_ID FROM CFDI_FOLIOS WHERE EMP_ID=1 AND FOL_SERIE='A'")) == 1


def test_series_desactivadas_a_proposito_no_se_reactivan(sin_series):
    """Si la empresa tiene series pero ninguna activa, se respeta y se avisa."""
    from cfdi_service import _asignar_folio
    execute("INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) "
            "VALUES (1, 'B', 1, 100, 'INACTIVO')")
    serie, folio, err = _asignar_folio(1)
    assert err and 'No hay folios' in err
    assert not query("SELECT FOL_ID FROM CFDI_FOLIOS WHERE EMP_ID=1 AND FOL_SERIE='A'")


def test_al_completar_datos_fiscales_queda_la_serie_a(client, auth_headers, sin_series):
    actual = client.get('/api/cfdi/empresa-fiscal', headers=auth_headers).get_json().get('data') or {}
    cuerpo = {'rfc': actual.get('FISC_RFC') or 'EKU9003173C9',
              'razonSocial': actual.get('FISC_RAZON_SOCIAL') or 'ESCUELA KEMPER URGATE',
              'regimenFiscal': actual.get('FISC_REGIMEN_FISCAL') or '601',
              'codigoPostal': actual.get('FISC_CODIGO_POSTAL') or '42501',
              'tipoPersona': actual.get('FISC_TIPO_PERSONA') or 'M'}
    r = client.put('/api/cfdi/empresa-fiscal', headers=auth_headers, json=cuerpo)
    assert r.status_code == 200, r.get_json()
    activas = _activas(client, auth_headers)
    assert [a['FOL_SERIE'] for a in activas] == ['A']
    assert int(activas[0]['FOL_SIGUIENTE']) == _mayor_folio_a() + 1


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
