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


# ---------------------------------------------------------------------------
# Ciclo por idioma de las paginas (26-dic-2026). Lo que el navegador muestra
# tiene que salir de los JSON: una clave usada que falte en un idioma, o texto
# fijo en espanol en una pantalla de cliente, rompe el CI.
# ---------------------------------------------------------------------------
import glob  # noqa: E402
import re  # noqa: E402
from html.parser import HTMLParser  # noqa: E402

WEB_DIR = os.path.dirname(WEB)
TODOS = ['es'] + IDIOMAS

# Pantallas que ve un cliente (las legales van aparte: su texto es el espanol
# vinculante y solo la navegacion se traduce).
PAGINAS_CLIENTE = [
    'landing.html', 'register.html', 'onboarding.html', 'index.html', 'panel-admin.html',
    'panel-operacion.html', 'panel-tenant.html', 'panel-chofer.html', 'panel-cliente.html',
    'panel-saas.html', 'panel-ai.html', 'fiscal-onboarding.html', 'fiscal-settings.html',
    'tracking-cliente.html', 'ayuda-cliente.html', 'eliminar-cuenta.html', '404.html', 'legal-region.html',
    'soporte.html', 'recuperar.html',
]
JS_CLIENTE = ['panel-admin.js', 'panel-saas.js', 'js/app.js', 'js/ai-chat.js', 'js/pwa-install.js',
              'js/cookie-consent.js', 'js/auth.js', 'js/branding.js', 'js/soporte.js']
PAGINAS_LEGALES = [
    'terminos.html', 'privacidad.html', 'deslinde.html', 'sla.html', 'cookies.html',
    'proteccion-datos.html', 'regulaciones-ia.html', 'privacidad-eeuu.html', 'pagos.html',
    'legal/aviso-privacidad.html', 'legal/deslinde-responsabilidades.html',
    'legal/politica-cobros-reembolsos.html', 'legal/politica-cookies.html',
    'legal/politica-ia.html', 'legal/terminos-condiciones.html',
]

# Texto que se queda igual en cualquier idioma: marcas, siglas, catalogos
# oficiales del SAT (la descripcion va tal cual en el CFDI), datos de ejemplo.
NO_TRADUCIBLE = re.compile(
    r'^(Last ?Mile( Delivery)?|LastMile|OXXO|SPEI|Stripe|MercadoPago|Mercado Pago|CFDI( 4\.0)?|SAT|RFC|'
    r'WhatsApp|PWA|API|GPS|SLA|SaaS|PDF|CSV|XML|UUID|IVA|ISR|MXN|USD|FacturAPI|Facturama|Bringg|Onfleet|'
    r'Tookan|Google|Apple|Android|iOS|Excel|IdCCP|CURP|INE|SCT)$'
    r'|^(\d{2,3}|[A-Z]\d{2}|CP01|CN01|S01)\s*-?\s+[A-ZÁÉÍÓÚ]'  # catalogos SAT
    r'|^[\w.+-]+@[\w.-]+$|^https?://|^[\w-]+\.(com|mx|app|io)(/\S*)?$|^v\d'
    r'|^(\W{1,4}\s*)?(Español|English|Português|Français|Deutsch|中文|日本語|한국어|العربية|हिन्दी|Italiano|Nederlands)$'
)
PALABRAS_ES = set(
    'de la el los las para con por una del al que se su sus tu tus no en es esta estan pedido pedidos '
    'chofer choferes cliente clientes entrega entregas guardar cancelar cerrar buscar nuevo nueva crear '
    'editar eliminar ver todos todas estado fecha pago pagos factura facturas cuenta usuario usuarios '
    'correo empresa cargando sin datos ayuda inicio salir volver siguiente anterior aceptar enviar '
    'listo hoy ayer semana mes dirección teléfono nombre más envío envíos aún tiene ruta rutas'.split())


def _norm(t):
    import unicodedata
    t = unicodedata.normalize('NFD', t.lower())
    return ' '.join(re.sub(r'[\u0300-\u036f]', '', t).strip(' .:!?*¿¡…').split())


def _es_conocido():
    es, en = _cargar('es'), _cargar('en')
    return {_norm(v) for k, v in es.items()
            if isinstance(v, str) and en.get(k) != v and len(v) > 3 and not k.startswith('srv.')}


ES_CONOCIDO = _es_conocido()
PALABRAS_ES.update('generado generada generando actualizado actualizada guardado guardada eliminado eliminada '
                   'enviado enviada copiado copiada revocada redirigiendo informacion perfil tarifas reporte '
                   'contrasena contraseña vehiculo vehículo invitacion invitación nueva'.split())


def _parece_espanol(texto):
    t = texto.strip()
    if t and re.search(r'[a-záéíóúñ]{3}', t) and _norm(t) in ES_CONOCIDO and not NO_TRADUCIBLE.search(t):
        return True
    if len(t) < 3 or not re.search(r'[A-Za-zÁ-ú]{3}', t) or NO_TRADUCIBLE.search(t):
        return False
    if re.search(r'[ñ¿¡]', t, re.I):
        return True
    palabras = re.findall(r'[a-záéíóúñ]+', t.lower())
    hits = sum(1 for p in palabras if p in PALABRAS_ES)
    if re.search(r'[áéíóú]', t, re.I) and hits:
        return True
    return hits >= (1 if len(palabras) <= 2 else 2)


def _leer(rel):
    with io.open(os.path.join(WEB_DIR, rel), encoding='utf-8') as fh:
        return fh.read()


ATTR_CLAVE = re.compile(r'data-i18n(?:-(?:placeholder|title|aria-label|alt|value|html))?=["\']([^"\'$]+)["\']')
LLAMADA_CLAVE = re.compile(
    r'(?<![\w.])(?:_t|window\.i18n\.t|i18n\.t)\(\s*["\']([A-Za-z_][\w]*(?:\.[\w]+)+)["\']')


@pytest.fixture(scope='module')
def todos_los_idiomas():
    return {lang: _cargar(lang) for lang in TODOS}


def _archivos_web():
    archivos = glob.glob(os.path.join(WEB_DIR, '*.html')) + glob.glob(os.path.join(WEB_DIR, 'legal', '*.html'))
    archivos += glob.glob(os.path.join(WEB_DIR, '*.js')) + glob.glob(os.path.join(WEB_DIR, 'js', '*.js'))
    return sorted(a for a in archivos if not a.endswith(os.path.join('js', 'i18n.js')))


def test_toda_clave_usada_existe_en_los_12_idiomas(todos_los_idiomas):
    faltan = []
    for ruta in _archivos_web():
        src = io.open(ruta, encoding='utf-8').read()
        claves = set(ATTR_CLAVE.findall(src)) | set(LLAMADA_CLAVE.findall(src))
        for clave in sorted(claves):
            sin = [lang for lang in TODOS if clave not in todos_los_idiomas[lang]]
            if sin:
                faltan.append('%s: %s (falta en %s)' % (os.path.relpath(ruta, WEB_DIR), clave, ','.join(sin)))
    assert not faltan, 'claves usadas sin traduccion:\n' + '\n'.join(faltan[:40])


class _TextoFijo(HTMLParser):
    """Texto visible y atributos que NO pasan por i18n."""
    VACIAS = {'br', 'img', 'input', 'meta', 'link', 'hr', 'source', 'area', 'wbr', 'col', 'base'}
    OMITIR = {'script', 'style', 'noscript', 'template', 'code', 'pre', 'svg'}

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.pila = []
        self.hallazgos = []

    def _omitido(self):
        return any(x for _, x in self.pila)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        clase = a.get('class') or ''
        omitir = (tag in self.OMITIR or 'data-i18n' in a or 'data-i18n-html' in a or a.get('translate') == 'no'
                  or 'no-i18n' in clase.split() or 'data-legal-es' in a)
        if not self._omitido() and not omitir:
            for at in ('placeholder', 'title', 'aria-label', 'alt'):
                v = a.get(at)
                if v and _parece_espanol(v) and ('data-i18n-' + at) not in a:
                    self.hallazgos.append('%s="%s" (linea %d)' % (at, v, self.getpos()[0]))
        if tag not in self.VACIAS:
            self.pila.append((tag, omitir))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VACIAS and self.pila:
            self.pila.pop()

    def handle_endtag(self, tag):
        for i in range(len(self.pila) - 1, -1, -1):
            if self.pila[i][0] == tag:
                del self.pila[i:]
                break

    def handle_data(self, data):
        t = ' '.join(data.split())
        if t and not self._omitido() and _parece_espanol(t):
            self.hallazgos.append('"%s" (linea %d)' % (t[:80], self.getpos()[0]))


# Lo que un mensaje al usuario muestra tal cual, escrito en espanol dentro del JS.
JS_FIJO = re.compile(
    r'(?:toast|showToast|alert|confirm|prompt)\(\s*([\'"`])((?:(?!\1).){3,}?)\1'
    r'|\.(?:textContent|innerText|innerHTML|placeholder|title)\s*=\s*([\'"`])((?:(?!\3).){3,}?)\3')


def _js_fijo(src):
    hallazgos = []
    for n, linea in enumerate(src.split('\n'), 1):
        if 'console.' in linea or linea.strip().startswith('//'):
            continue
        for m in JS_FIJO.finditer(linea):
            texto = re.sub(r'<[^>]+>|\$\{[^}]*\}', ' ', m.group(2) or m.group(4) or '')
            if _parece_espanol(texto):
                hallazgos.append('"%s" (linea %d)' % (texto.strip()[:80], n))
    return hallazgos


@pytest.mark.parametrize('pagina', PAGINAS_CLIENTE)
def test_pagina_de_cliente_sin_texto_fijo_en_espanol(pagina):
    src = _leer(pagina)
    p = _TextoFijo()
    p.feed(src)
    hallazgos = p.hallazgos
    # <script> en linea y manejadores onclick="showToast('...')".
    hallazgos += _js_fijo(src)
    assert not hallazgos, '%s muestra texto fijo en espanol (usa data-i18n / _t()):\n%s' % (
        pagina, '\n'.join(hallazgos[:30]))


@pytest.mark.parametrize('archivo', JS_CLIENTE)
def test_js_de_cliente_sin_mensajes_fijos_en_espanol(archivo):
    hallazgos = _js_fijo(_leer(archivo))
    assert not hallazgos, '%s muestra mensajes fijos en espanol:\n%s' % (archivo, '\n'.join(hallazgos[:30]))


@pytest.mark.parametrize('pagina', PAGINAS_CLIENTE + PAGINAS_LEGALES)
def test_pagina_carga_i18n_y_tiene_selector_de_idioma(pagina):
    src = _leer(pagina)
    # Un documento por archivo: una edicion masiva que duplique la pagina carga
    # todo el JS dos veces ("Identifier ... has already been declared").
    assert src.count('<html') == 1 and src.count('</html>') == 1, '%s tiene el documento duplicado' % pagina
    assert 'js/i18n.js' in src, '%s no carga js/i18n.js' % pagina
    # Cargar i18n.js sin init() deja la pantalla en espanol (paso en fiscal-settings).
    assert re.search(r'i18n\.init\(\)|i18n\.ready\(\)', src), '%s carga i18n.js pero nunca llama a init()' % pagina
    assert re.search(r'id="lang-select"|data-lang-mount|data-lang-select|lang-dropdown|setLanguage\(', src), (
        '%s no tiene selector de idioma' % pagina)


@pytest.mark.parametrize('pagina', PAGINAS_LEGALES)
def test_legal_en_espanol_con_navegacion_traducida(pagina):
    """El texto legal se publica en espanol (version vinculante, ley mexicana):
    se marca lang=es y se avisa, traducido, en los otros 11 idiomas."""
    src = _leer(pagina)
    assert re.search(r'data-legal-es lang="es"', src), '%s sin contenedor data-legal-es lang="es"' % pagina
    assert 'data-i18n="legal.aviso_idioma"' in src and 'data-legal-notice' in src, '%s sin aviso de idioma' % pagina
    assert re.search(r'<h1 data-i18n="[\w.]+"', src), '%s: el titulo no se traduce' % pagina


def test_arabe_rtl_y_lang_del_documento():
    src = _leer('js/i18n.js')
    assert re.search(r"rtlLanguages\s*=\s*\[\s*'ar'\s*\]", src)
    assert "document.documentElement.dir = this.isRTL() ? 'rtl' : 'ltr'" in src
    assert 'document.documentElement.lang = this.lang' in src


def test_el_alta_puede_mandar_el_idioma_activo():
    """register/onboarding mandan el idioma de la pantalla para guardarlo en la cuenta."""
    assert re.search(r'getLanguage\(\)\s*\{\s*return this\.lang;', _leer('js/i18n.js'))


# Valores iguales al espanol revisados a mano: nombres propios, siglas y cognados
# reales ("Plataforma" en portugues). Una clave nueva copiada del espanol sin
# traducir no esta en la lista y rompe la prueba.
with io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'i18n_iguales_permitidos.json'),
             encoding='utf-8') as _fh:
    IGUALES_PERMITIDOS = json.load(_fh)


@pytest.mark.parametrize('lang', IDIOMAS)
def test_ningun_idioma_repite_el_espanol_salvo_nombres_propios(lang, espanol):
    datos = _cargar(lang)
    permitidos = set(IGUALES_PERMITIDOS.get(lang, []))
    iguales = sorted(k for k, v in espanol.items()
                     if datos.get(k) == v and re.search(r'[A-Za-zÁ-ú]{3}', str(v)) and k not in permitidos)
    assert not iguales, '%s.json deja %d textos en espanol: %s' % (
        lang, len(iguales), ['%s=%s' % (k, espanol[k]) for k in iguales[:15]])


@pytest.mark.parametrize('archivo', PAGINAS_CLIENTE + JS_CLIENTE)
def test_sin_ayudantes_duplicados_por_ediciones_masivas(archivo):
    """'escHtmlescHtml(' (de un reemplazo masivo) tiraba la lista de empresas del
    panel SaaS con ReferenceError; el ciclo en jsdom lo encontro el 26-dic-2026."""
    src = _leer(archivo)
    dobles = re.findall(r'\b(escHtml|_esc|_t|_srv|_estado|escapeHtml)\1\(', src)
    assert not dobles, '%s llama a %s' % (archivo, ['%s%s(' % (d, d) for d in dobles])
