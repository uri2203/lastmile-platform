# -*- coding: utf-8 -*-
"""Las dos apps Expo (mobile/chofer y mobile/cliente) en los 12 idiomas.

Hasta el 25-dic-2026 las apps estaban fijas en espanol aunque el producto
promete 12 idiomas. Ahora todo texto visible pasa por src/shared/i18n y sus
traducciones viven en src/shared/locales/<idioma>.json. Esta prueba rompe el
CI si:
  - a un idioma le falta una clave del espanol (o le sobra una),
  - un idioma repite el espanol (frases copiadas o el archivo casi igual),
  - un idioma de otra escritura (zh, ja, ko, ar, hi) deja texto en latin,
  - una traduccion pierde o inventa variables {x},
  - el codigo usa t('clave') que no existe,
  - faltan los textos de permisos de iOS (camara/ubicacion/fotos) por idioma.
"""
import io
import json
import os
import re

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MOBILE = os.path.join(RAIZ, 'mobile')
APPS = ['chofer', 'cliente']
IDIOMAS = ['es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl']
OTROS = [i for i in IDIOMAS if i != 'es']
NO_LATINOS = {
    'zh': r'[\u4e00-\u9fff]',
    'ja': r'[\u3040-\u30ff\u4e00-\u9fff]',
    'ko': r'[\uac00-\ud7af]',
    'ar': r'[\u0600-\u06ff]',
    'hi': r'[\u0900-\u097f]',
}
# Marcas, siglas y unidades que se escriben igual en cualquier idioma.
UNIVERSALES = ['Last Mile Platform', 'Last Mile Chofer', 'Last Mile', 'Mercado Pago', 'Stripe', 'OXXO', 'SPEI',
               'RFC', 'GPS', 'COD', 'PDF', 'Maps', 'MXN', 'OK', 'kg', 'km', 'v', 'email@example.com', 'ID']
VARIABLE = re.compile(r'\{\w+\}')


def _cargar(ruta):
    with io.open(ruta, encoding='utf-8-sig') as fh:
        return json.load(fh)


def _locales(app):
    base = os.path.join(MOBILE, app, 'src', 'shared', 'locales')
    return {lang: _cargar(os.path.join(base, lang + '.json')) for lang in IDIOMAS}


def _fuente(app):
    textos = []
    for raiz, dirs, archivos in os.walk(os.path.join(MOBILE, app)):
        dirs[:] = [d for d in dirs if d not in ('node_modules', 'locales', 'assets')]
        for nombre in archivos:
            if nombre.endswith('.js') and nombre != 'babel.config.js':
                with io.open(os.path.join(raiz, nombre), encoding='utf-8') as fh:
                    textos.append(fh.read())
    return '\n'.join(textos)


def _sin_universales(texto):
    texto = VARIABLE.sub('', texto)
    for palabra in UNIVERSALES:
        texto = texto.replace(palabra, '')
    return texto


@pytest.fixture(scope='module', params=APPS)
def app_movil(request):
    return request.param


def test_existen_los_12_idiomas(app_movil):
    app = app_movil
    base = os.path.join(MOBILE, app, 'src', 'shared', 'locales')
    faltan = [lang for lang in IDIOMAS if not os.path.exists(os.path.join(base, lang + '.json'))]
    assert not faltan, '%s: faltan los idiomas %s' % (app, faltan)
    locs = _locales(app)
    assert len(locs['es']) > 150, '%s: es.json se quedo en %d claves' % (app, len(locs['es']))


@pytest.mark.parametrize('lang', OTROS)
def test_no_faltan_ni_sobran_claves(app_movil, lang):
    app = app_movil
    locs = _locales(app)
    faltan = sorted(set(locs['es']) - set(locs[lang]))
    sobran = sorted(set(locs[lang]) - set(locs['es']))
    assert not faltan, '%s/%s.json no traduce %d claves: %s' % (app, lang, len(faltan), faltan[:10])
    assert not sobran, '%s/%s.json tiene claves que no estan en es.json: %s' % (app, lang, sobran[:10])


@pytest.mark.parametrize('lang', IDIOMAS)
def test_sin_textos_vacios_y_variables_iguales(app_movil, lang):
    app = app_movil
    locs = _locales(app)
    vacias = [k for k, v in locs[lang].items() if not isinstance(v, str) or not v.strip()]
    assert not vacias, '%s/%s.json tiene textos vacios: %s' % (app, lang, vacias[:10])
    malas = []
    for clave, texto_es in locs['es'].items():
        if clave.endswith('_one') or clave not in locs[lang]:
            continue  # en singular el espanol escribe "1" en lugar de {count}
        if sorted(VARIABLE.findall(texto_es)) != sorted(VARIABLE.findall(locs[lang][clave])):
            malas.append(clave)
    assert not malas, '%s/%s.json cambia las variables {x} de: %s' % (app, lang, malas[:10])


@pytest.mark.parametrize('lang', OTROS)
def test_no_repite_el_espanol(app_movil, lang):
    app = app_movil
    locs = _locales(app)
    iguales = [k for k, v in locs['es'].items()
               if locs[lang].get(k) == v and re.search(r'[A-Za-z]{2,}', _sin_universales(v))]
    frases = [k for k in iguales if len(_sin_universales(locs['es'][k]).split()) >= 4]
    assert not frases, '%s/%s.json copia frases del espanol: %s' % (app, lang, frases[:10])
    proporcion = len(iguales) / float(len(locs['es']))
    # Palabras sueltas pueden coincidir (pt/it: "Cancelar", "Cliente"), pero no un archivo casi igual.
    assert proporcion < 0.20, '%s/%s.json repite el espanol en %d de %d textos: %s' % (
        app, lang, len(iguales), len(locs['es']), iguales[:15])


@pytest.mark.parametrize('lang', sorted(NO_LATINOS))
def test_idiomas_de_otra_escritura_sin_texto_en_latin(app_movil, lang):
    app = app_movil
    locs = _locales(app)
    escritura = re.compile(NO_LATINOS[lang])
    latin = [k for k, v in locs[lang].items()
             if re.search(r'[A-Za-z]{2,}', _sin_universales(v)) and not escritura.search(v)]
    assert not latin, '%s/%s.json deja textos sin traducir (solo latin): %s' % (app, lang, latin[:10])


def test_claves_usadas_en_el_codigo_existen(app_movil):
    app = app_movil
    locs = _locales(app)
    fuente = _fuente(app)
    usadas = set(re.findall(r"""\b(?:t|translate)\(\s*['"]([A-Za-z][\w.]*)['"]""", fuente))
    assert len(usadas) > 100, '%s: se esperaban mas de 100 claves en uso, hay %d' % (app, len(usadas))
    faltan = sorted(k for k in usadas if k not in locs['es'] and k + '_other' not in locs['es'])
    assert not faltan, '%s usa claves que no existen en es.json: %s' % (app, faltan[:10])
    prefijos = set(re.findall(r"""\b(?:t|translate)\(\s*`([A-Za-z][\w.]*\.)\$\{""", fuente))
    vacios = sorted(p for p in prefijos if not any(k.startswith(p) for k in locs['es']))
    assert not vacios, '%s arma claves con prefijos sin textos: %s' % (app, vacios)


def test_estados_de_pedido_del_backend_tienen_nombre(app_movil):
    """Cada estado que guarda el backend se ve traducido en la app."""
    app = app_movil
    import sys
    sys.path.insert(0, os.path.join(RAIZ, 'api'))
    from pedido_eventos import ESTADOS_PEDIDO
    locs = _locales(app)
    for lang in IDIOMAS:
        faltan = [e for e in ESTADOS_PEDIDO if 'status.' + e not in locs[lang]]
        assert not faltan, '%s/%s.json no nombra los estados %s' % (app, lang, faltan)


def test_permisos_ios_traducidos_en_los_12_idiomas():
    app_json = _cargar(os.path.join(MOBILE, 'chofer', 'app.json'))['expo']
    declarados = app_json.get('locales') or {}
    assert sorted(declarados) == sorted(IDIOMAS), 'app.json (chofer) declara locales %s' % sorted(declarados)
    claves = ['NSCameraUsageDescription', 'NSPhotoLibraryUsageDescription', 'NSLocationWhenInUseUsageDescription',
              'NSLocationAlwaysAndWhenInUseUsageDescription', 'NSLocationAlwaysUsageDescription']
    es = _cargar(os.path.join(MOBILE, 'chofer', declarados['es']))
    for lang, ruta in declarados.items():
        datos = _cargar(os.path.join(MOBILE, 'chofer', ruta))
        faltan = [c for c in claves if not (datos.get(c) or '').strip()]
        assert not faltan, 'permisos iOS en %s sin texto: %s' % (lang, faltan)
        if lang != 'es':
            iguales = [c for c in claves if datos[c] == es[c]]
            assert not iguales, 'permisos iOS en %s repiten el espanol: %s' % (lang, iguales)
    # El texto base (sin traduccion) coincide con el espanol de locales/es.json.
    plist = app_json['ios']['infoPlist']
    for c in ('NSCameraUsageDescription', 'NSLocationWhenInUseUsageDescription'):
        assert plist[c] == es[c], 'infoPlist.%s no coincide con locales/es.json' % c


# ----------------------------------------------------------------------------
# Codigos que el backend manda para que las apps traduzcan su error (el texto
# "error" sigue en espanol para el panel y las integraciones existentes).
# ----------------------------------------------------------------------------
from unittest import mock  # noqa: E402

from .movil_util import limpiar, app_client, crear_usuario, h  # noqa: E402


@pytest.fixture(scope='module')
def cli():
    yield app_client()
    limpiar()


def test_baja_con_contrasena_mala_manda_codigo(cli):
    u = crear_usuario('cliente')
    with mock.patch('notification_service._send_expo_messages'):
        r = cli.delete('/api/mobile/account', headers=h(cli, u), json={'password': 'mala'})
    assert r.status_code == 403
    assert r.get_json()['code'] == 'CONTRASENA_INCORRECTA'
    for lang in IDIOMAS:
        for app in APPS:
            assert 'apiError.CONTRASENA_INCORRECTA' in _locales(app)[lang]


def test_alta_repetida_manda_codigo(cli):
    import mobile_api
    from db import query
    mobile_api._ALTAS_POR_IP.clear()
    u = crear_usuario('cliente')
    r = cli.post('/api/mobile/client/register', json={
        'nombre': 'Repetida', 'email': u['email'], 'password': 'Contrasena-Larga-123', 'rfc': 'RPT010101AA1'})
    assert r.status_code == 400 and r.get_json()['code'] == 'EMAIL_EXISTE', r.get_data(as_text=True)
    rfc = (query("SELECT EMP_RFC FROM EMPRESAS WHERE EMP_RFC IS NOT NULL AND EMP_RFC <> '' LIMIT 1") or [{}])[0].get('EMP_RFC')
    if rfc:
        r = cli.post('/api/mobile/client/register', json={
            'nombre': 'Repetida', 'email': 'nuevo.%s@ejemplo.test' % u['usuario'], 'password': 'Contrasena-Larga-123', 'rfc': rfc})
        assert r.status_code == 400 and r.get_json()['code'] == 'RFC_EXISTE', r.get_data(as_text=True)
    mobile_api._ALTAS_POR_IP.clear()
    cliente = _locales('cliente')
    for lang in IDIOMAS:
        assert 'apiError.EMAIL_EXISTE' in cliente[lang] and 'apiError.RFC_EXISTE' in cliente[lang]


def test_desglose_sin_distancia_manda_codigo_de_nota(cli):
    from mobile_api import _cotizar_envio
    desglose = _cotizar_envio(1, 'estandar', 2.5, 0, None, None)
    assert desglose.get('nota') and desglose.get('nota_codigo') in ('SIN_DISTANCIA_ZONA', 'SIN_DISTANCIA_GENERAL')
    cliente = _locales('cliente')
    for lang in IDIOMAS:
        assert 'create.breakdown.note.' + desglose['nota_codigo'] in cliente[lang]
