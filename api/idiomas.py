# -*- coding: utf-8 -*-
"""
LAST MILE DELIVERY - Idioma de lo que ve cada persona.

El sitio promete 12 idiomas (es, en, pt, fr, de, zh, ja, ko, ar, hi, it, nl;
arabe de derecha a izquierda). El panel ya se traducia en el navegador, pero el
servidor no sabia el idioma de nadie: correos, SMS/WhatsApp, push, mensajes de
la API, etiquetas del seguimiento publico y la representacion impresa de la
factura salian siempre en espanol.

Como se elige el idioma:
- Empresa: EMPRESAS.EMP_IDIOMA. Se guarda en el alta (lo manda register.html con
  el idioma de la pantalla; si no, el del navegador) y el admin lo cambia con
  PUT /api/empresa/idioma. Sin dato: el del pais fiscal (MX -> es, BR -> pt...).
- Usuario: USUARIOS.USU_IDIOMA (el panel lo manda al cambiar de idioma con
  PUT /api/auth/idioma, y al crear usuarios). Sin dato: el de su empresa.
- Cliente del catalogo: CLIENTES_LM.CLI_IDIOMA. Sin dato: el de la empresa.
- Respuestas de la API: el idioma de la pantalla que hace la peticion
  (cabecera X-Lang que manda el panel, o ?lang=), luego el guardado del
  usuario de la sesion, luego Accept-Language del navegador, y al final el de
  la empresa.
"""
import json
import logging
import re

logger = logging.getLogger(__name__)

IDIOMAS = ('es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl')
RTL = ('ar',)
POR_DEFECTO = 'es'

# Pais fiscal -> idioma, solo como respaldo cuando la empresa no eligio.
IDIOMA_DEL_PAIS = {
    'MX': 'es', 'CO': 'es', 'AR': 'es', 'CL': 'es', 'PE': 'es', 'UY': 'es', 'EC': 'es', 'ES': 'es',
    'GT': 'es', 'CR': 'es', 'PA': 'es', 'DO': 'es', 'BO': 'es', 'PY': 'es', 'VE': 'es',
    'BR': 'pt', 'PT': 'pt',
    'US': 'en', 'CA': 'en', 'GB': 'en', 'AU': 'en',
    'FR': 'fr', 'BE': 'fr', 'DE': 'de', 'AT': 'de', 'CH': 'de', 'IT': 'it', 'NL': 'nl',
    'CN': 'zh', 'TW': 'zh', 'JP': 'ja', 'KR': 'ko', 'IN': 'hi',
    'SA': 'ar', 'AE': 'ar', 'EG': 'ar',
}

# Mensajes de la API que salieron en otro idioma sin traduccion: (idioma, texto).
# Se registran para verlos en el monitoreo (y las pruebas exigen que el ciclo
# del cliente no deje ninguno).
FALTANTES = set()


def normalizar(valor):
    """'pt-BR' -> 'pt', 'ZH_cn' -> 'zh'. None si no es uno de los 12."""
    if not valor or not isinstance(valor, str):
        return None
    base = valor.strip().replace('_', '-').split('-')[0].lower()
    return base if base in IDIOMAS else None


def de_accept_language(cabecera):
    """Primer idioma soportado de un Accept-Language, respetando q=."""
    if not cabecera:
        return None
    opciones = []
    for i, parte in enumerate(str(cabecera).split(',')):
        trozos = parte.strip().split(';')
        q = 1.0
        for p in trozos[1:]:
            p = p.strip()
            if p.startswith('q='):
                try:
                    q = float(p[2:])
                except ValueError:
                    q = 0.0
        opciones.append((-q, i, trozos[0]))
    for _q, _i, valor in sorted(opciones):
        lang = normalizar(valor)
        if lang:
            return lang
    return None


def es_rtl(lang):
    return lang in RTL


def direccion(lang):
    return 'rtl' if es_rtl(lang) else 'ltr'


# Idiomas de la pagina de pago de Stripe Checkout. Stripe no tiene arabe ni
# hindi: con 'auto' muestra el del navegador de quien paga.
_LOCALE_STRIPE = {'es': 'es-419', 'en': 'en', 'pt': 'pt-BR', 'fr': 'fr', 'de': 'de', 'zh': 'zh',
                  'ja': 'ja', 'ko': 'ko', 'it': 'it', 'nl': 'nl', 'ar': 'auto', 'hi': 'auto'}


def locale_stripe(lang):
    return _LOCALE_STRIPE.get(normalizar(lang) or POR_DEFECTO, 'auto')


# ---------------------------------------------------------------- columnas
def ensure_columnas():
    """EMP_IDIOMA, USU_IDIOMA y CLI_IDIOMA (PostgreSQL y SQLite). Idempotente."""
    from db import USE_POSTGRES, execute
    columnas = (('EMPRESAS', 'EMP_IDIOMA'), ('USUARIOS', 'USU_IDIOMA'), ('CLIENTES_LM', 'CLI_IDIOMA'))
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(['ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s TEXT' % c for c in columnas])
        return
    for tabla, col in columnas:
        try:
            execute('ALTER TABLE %s ADD COLUMN %s TEXT' % (tabla, col))
        except Exception:
            pass


# ---------------------------------------------------------------- quien habla que
def _fila(sql, params):
    try:
        from db import query
        rows = query(sql, params)
        return rows[0] if rows else None
    except Exception:
        return None


def _pais_empresa(emp_id):
    # El pais del alta (EMP_PAIS) manda; sin el, el de la configuracion fiscal.
    e = _fila("SELECT EMP_PAIS FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    if e and e.get('EMP_PAIS'):
        return str(e['EMP_PAIS']).upper()
    f = _fila("SELECT TFC_COUNTRY_CODE FROM TENANT_FISCAL_CONFIG WHERE EMP_ID=?", [emp_id])
    return str((f or {}).get('TFC_COUNTRY_CODE') or 'MX').upper()


def idioma_empresa(emp_id):
    """El que eligio la empresa; si no, el de su pais fiscal; si no, espanol."""
    if not emp_id:
        return POR_DEFECTO
    f = _fila("SELECT EMP_IDIOMA FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    lang = normalizar((f or {}).get('EMP_IDIOMA'))
    if lang:
        return lang
    return IDIOMA_DEL_PAIS.get(_pais_empresa(emp_id), POR_DEFECTO)


def idioma_usuario(usu_id, emp_id=None):
    """El que eligio el usuario; si no, el de su empresa."""
    f = _fila("SELECT USU_IDIOMA, USU_EMP_ID FROM USUARIOS WHERE USU_ID=?", [usu_id]) if usu_id else None
    lang = normalizar((f or {}).get('USU_IDIOMA'))
    if lang:
        return lang
    return idioma_empresa(emp_id or (f or {}).get('USU_EMP_ID'))


def idioma_cliente(cli_id, emp_id):
    """Cliente del catalogo: el suyo, o si no el de la empresa."""
    if cli_id and emp_id:
        f = _fila("SELECT CLI_IDIOMA FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=?", [cli_id, emp_id])
        lang = normalizar((f or {}).get('CLI_IDIOMA'))
        if lang:
            return lang
    return idioma_empresa(emp_id)


def idioma_chofer(cho_id, emp_id):
    """Chofer: el de su usuario ligado (CHO_USU_ID), o si no el de la empresa."""
    f = _fila("SELECT CHO_USU_ID FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?", [cho_id, emp_id]) if cho_id else None
    if f and f.get('CHO_USU_ID'):
        return idioma_usuario(f['CHO_USU_ID'], emp_id)
    return idioma_empresa(emp_id)


def _en_peticion():
    try:
        from flask import has_request_context
        return has_request_context()
    except Exception:
        return False


def idioma_de_pantalla():
    """El idioma que pide explicitamente la pantalla: X-Lang o ?lang=."""
    if not _en_peticion():
        return None
    from flask import request
    return normalizar(request.headers.get('X-Lang')) or normalizar(request.args.get('lang'))


def _identidad_de_la_peticion():
    """Identidad verificada del token de esta peticion, o None."""
    from flask import request
    cache = request.environ.get('lastmile.auth_ident')
    if cache:
        return cache[1] or None
    if not request.headers.get('Authorization', '').startswith('Bearer '):
        return None
    try:
        from auth import current_identity
        return current_identity() or None
    except Exception:
        return None


def idioma_respuesta(emp_id=None):
    """Idioma en el que hay que contestar esta peticion."""
    if not _en_peticion():
        return idioma_empresa(emp_id) if emp_id else POR_DEFECTO
    from flask import request
    lang = idioma_de_pantalla()
    if lang:
        return lang
    cache = request.environ.get('lastmile.idioma')
    if cache:
        return cache
    # Solo la identidad verificada de ESTA peticion (no flask.g, que puede
    # quedar de otra peticion si hay un app context externo activo).
    usu_id = None
    ident = _identidad_de_la_peticion()
    if ident:
        usu_id = ident.get('usu_id')
        emp_id = emp_id or ident.get('emp_id')
    if usu_id:
        f = _fila("SELECT USU_IDIOMA FROM USUARIOS WHERE USU_ID=?", [usu_id])
        lang = normalizar((f or {}).get('USU_IDIOMA'))
    lang = lang or de_accept_language(request.headers.get('Accept-Language'))
    if not lang:
        lang = idioma_empresa(emp_id) if emp_id else POR_DEFECTO
    request.environ['lastmile.idioma'] = lang
    return lang


# ---------------------------------------------------------------- textos
class _Faltante(dict):
    def __missing__(self, k):
        return '{' + k + '}'


def t(clave, lang=None, **vars):
    """Texto `clave` en `lang` (espanol si falta). Las {variables} se llenan con vars."""
    from textos_i18n import TEXTOS
    lang = normalizar(lang) or POR_DEFECTO
    entrada = TEXTOS.get(clave)
    if entrada is None:
        if clave.startswith('api.'):
            texto = traducir(clave[4:], lang)[0]
            return texto.format_map(_Faltante(vars)) if vars else texto
        logger.warning('[i18n] clave inexistente: %s', clave)
        return clave
    texto = entrada.get(lang) or entrada.get(POR_DEFECTO) or clave
    return texto.format_map(_Faltante(vars)) if vars else texto


def textos(prefijo, lang):
    """Todas las claves bajo `prefijo.` en `lang`, sin el prefijo."""
    from textos_i18n import TEXTOS
    n = len(prefijo) + 1
    return {k[n:]: t(k, lang) for k in TEXTOS if k.startswith(prefijo + '.')}


_PATRONES = None


def _patrones():
    """Mensajes de la API con {variables}: se comparan como expresion regular."""
    global _PATRONES
    if _PATRONES is None:
        from textos_i18n import API
        pats = []
        for es, trad in API.items():
            if '{' not in es:
                continue
            partes = re.split(r'\{(\w+)\}', es)
            rx = ''.join(re.escape(p) if i % 2 == 0 else '(?P<%s>.+?)' % p for i, p in enumerate(partes))
            pats.append((re.compile('^' + rx + '$', re.S), trad))
        _PATRONES = pats
    return _PATRONES


def traducir(texto, lang):
    """(texto en lang, True) si el mensaje esta en el catalogo; si no (texto, False)."""
    from textos_i18n import API
    if not isinstance(texto, str) or not texto:
        return texto, True
    lang = normalizar(lang) or POR_DEFECTO
    trad = API.get(texto)
    if trad is not None:
        return (trad.get(lang) or texto), True
    for rx, plantillas in _patrones():
        m = rx.match(texto)
        if m:
            dest = plantillas.get(lang)
            if not dest:
                return texto, True
            vals = {k: traducir(v, lang)[0] for k, v in m.groupdict().items()}
            return dest.format_map(_Faltante(vals)), True
    return texto, False


def marcar_localizado(texto):
    """El texto ya se armo en el idioma de la respuesta (no hay que buscarlo)."""
    if _en_peticion() and texto:
        from flask import request
        request.environ.setdefault('lastmile.i18n_ok', set()).add(texto)
    return texto


CAMPOS_TRADUCIBLES = ('error', 'message', 'mensaje', 'detail', 'conservado')
# Listas de avisos para la persona (p. ej. la vista previa del CFDI).
LISTAS_TRADUCIBLES = ('avisos', 'warnings')
_PROFUNDIDAD = 4
_ES_DESDE_INGLES = None


def _es_desde_ingles():
    """Mensajes que el servidor emite en ingles y que en espanol se muestran
    traducidos: (literales exactos, prefijos de las plantillas con {variables})."""
    global _ES_DESDE_INGLES
    if _ES_DESDE_INGLES is None:
        from textos_i18n import API
        exactos, prefijos = set(), set()
        for msg, trad in API.items():
            if trad.get(POR_DEFECTO, msg) == msg:
                continue
            if '{' in msg:
                pre = msg.split('{', 1)[0]
                if len(pre) >= 4:
                    prefijos.add(json.dumps(pre, ensure_ascii=False)[:-1])
            else:
                exactos.add(json.dumps(msg, ensure_ascii=False))
        _ES_DESDE_INGLES = (exactos, prefijos)
    return _ES_DESDE_INGLES


def _hay_que_traducir_es(texto_json):
    exactos, prefijos = _es_desde_ingles()
    return any(m in texto_json for m in exactos) or any(p in texto_json for p in prefijos)


def _traducir_campo(v, lang, ya):
    """(nuevo, cambio) para un mensaje suelto."""
    if not isinstance(v, str) or not v or v in ya:
        return v, False
    nuevo, ok = traducir(v, lang)
    if not ok:
        if lang != POR_DEFECTO:
            if (lang, v) not in FALTANTES:
                logger.info('[i18n] sin traduccion (%s): %s', lang, v[:120])
            FALTANTES.add((lang, v))
        return v, False
    return nuevo, nuevo != v


def _traducir_nodo(nodo, lang, ya, nivel=0):
    """Recorre el JSON y traduce solo los campos de mensaje (error, message,
    avisos...). Los datos (nombres, folios, montos) no se tocan."""
    cambio = False
    if nivel > _PROFUNDIDAD:
        return False
    if isinstance(nodo, dict):
        for k, v in nodo.items():
            if k in CAMPOS_TRADUCIBLES and isinstance(v, str):
                nuevo, c = _traducir_campo(v, lang, ya)
                if c:
                    nodo[k] = nuevo
                    cambio = True
            elif k in LISTAS_TRADUCIBLES and isinstance(v, list):
                for i, item in enumerate(v):
                    nuevo, c = _traducir_campo(item, lang, ya)
                    if c:
                        v[i] = nuevo
                        cambio = True
            elif isinstance(v, (dict, list)):
                cambio = _traducir_nodo(v, lang, ya, nivel + 1) or cambio
    elif isinstance(nodo, list):
        for item in nodo:
            if isinstance(item, (dict, list)):
                cambio = _traducir_nodo(item, lang, ya, nivel + 1) or cambio
    return cambio


def traducir_respuesta(response):
    """after_request: traduce los mensajes de una respuesta JSON de la API al
    idioma de quien la pidio (tambien los anidados y las listas de avisos).
    Los datos (nombres, folios, montos) no se tocan."""
    try:
        from flask import request
        if not request.path.startswith('/api/') or response.direct_passthrough:
            return response
        if response.mimetype != 'application/json':
            return response
        lang = idioma_respuesta()
        response.headers['Content-Language'] = lang
        texto = response.get_data(as_text=True) or 'null'
        # En espanol solo hay algo que hacer si viene un mensaje que el
        # servidor emite en ingles (los demas ya estan en espanol).
        if lang == POR_DEFECTO and not _hay_que_traducir_es(texto):
            return response
        cuerpo = json.loads(texto)
        if not isinstance(cuerpo, (dict, list)):
            return response
        ya = request.environ.get('lastmile.i18n_ok') or set()
        if _traducir_nodo(cuerpo, lang, ya):
            response.set_data(json.dumps(cuerpo, ensure_ascii=False, default=str))
    except Exception as e:
        logger.warning('[i18n] no se pudo traducir la respuesta: %s', e)
    return response
