# -*- coding: utf-8 -*-
"""Todo idioma tiene que cubrir todas las claves del espanol.

El 22-dic-2026 faltaban ~450 de 1320 claves en cada uno de los 11 idiomas no
espanoles: la pantalla se veia mitad en el idioma del cliente y mitad en
espanol, y algunas claves salian crudas ("tenant.status_activo"). Esta prueba
hace que una clave nueva en es.json sin su traduccion rompa el CI.
"""
import io
import json
import os

import pytest

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web', 'i18n')
IDIOMAS = ['en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl']


def _aplanar(d, prefijo=''):
    salida = {}
    for clave, valor in d.items():
        if isinstance(valor, dict):
            salida.update(_aplanar(valor, prefijo + clave + '.'))
        else:
            salida[prefijo + clave] = valor
    return salida


def _cargar(lang):
    with io.open(os.path.join(WEB, lang + '.json'), encoding='utf-8') as fh:
        return _aplanar(json.load(fh))


@pytest.fixture(scope='module')
def espanol():
    return _cargar('es')


@pytest.mark.parametrize('lang', IDIOMAS)
def test_no_faltan_claves(lang, espanol):
    faltan = sorted(k for k in espanol if k not in _cargar(lang))
    assert not faltan, (
        '%s.json no traduce %d claves; las primeras: %s'
        % (lang, len(faltan), faltan[:10])
    )


@pytest.mark.parametrize('lang', IDIOMAS)
def test_no_sobran_claves(lang, espanol):
    """Una clave que ya no existe en espanol es texto muerto."""
    sobran = sorted(k for k in _cargar(lang) if k not in espanol)
    assert not sobran, '%s.json tiene %d claves que ya no estan en es.json: %s' % (
        lang, len(sobran), sobran[:10])


@pytest.mark.parametrize('lang', IDIOMAS)
def test_los_json_son_validos_y_no_estan_vacios(lang):
    datos = _cargar(lang)
    assert len(datos) > 1000, '%s.json se quedo en %d claves' % (lang, len(datos))
    vacias = sorted(k for k, v in datos.items() if isinstance(v, str) and not v.strip())
    assert not vacias, '%s.json tiene textos vacios: %s' % (lang, vacias[:10])
