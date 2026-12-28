# -*- coding: utf-8 -*-
"""Textos del servidor en los 12 idiomas.

TEXTOS[clave][idioma]: correos, avisos (correo/SMS/WhatsApp), push, seguimiento
publico y representacion impresa de la factura.
API[mensaje en espanol][idioma]: mensajes de la API que ve el cliente. Un
mensaje con {variables} se reconoce como patron.

Cada idioma vive en su propio modulo (textos_<idioma>.py) para que se puedan
revisar por separado; la prueba test_i18n_servidor exige que todos tengan las
mismas claves que el espanol.
"""
import importlib

IDIOMAS = ('es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl')


def _cargar():
    textos, api = {}, {}
    for lang in IDIOMAS:
        mod = importlib.import_module('textos_i18n_%s' % lang)
        for clave, valor in mod.TEXTOS.items():
            textos.setdefault(clave, {})[lang] = valor
        for es, valor in getattr(mod, 'API', {}).items():
            api.setdefault(es, {})[lang] = valor
    for es in list(api):
        api[es].setdefault('es', es)
    return textos, api


TEXTOS, API = _cargar()
