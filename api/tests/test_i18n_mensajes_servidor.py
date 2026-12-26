"""Todo mensaje que el servidor le devuelve a una persona tiene traduccion en los
12 idiomas (textos_i18n_<idioma>.py).

La prueba lee el codigo de la API (sin ejecutarlo) y junta los mensajes que
pueden llegar a una pantalla:
- valores literales de los campos error/message/mensaje/detail/conservado de
  un dict o de un argumento con ese nombre;
- el texto de los raise (sus mensajes terminan en {'error': str(e)});
- las cadenas de los return en tupla ((None, 'mensaje'), (False, msg, 400)) y
  de las funciones validar*/valida*;
- lo que se agrega a las listas avisos/warnings;
- los fragmentos que van dentro de otros mensajes ({campo} de valida_regimen/
  valida_cp, {que}/{donde} de la Carta Porte, etiquetas de limites).
Las f-strings y los formatos con % o .format() se revisan como plantilla: el
catalogo tiene que reconocerlas con sus {variables}.

Si esta prueba falla, agrega el mensaje que reporta a textos_i18n_es.py
(MENSAJES, o DESDE_INGLES si el servidor lo emite en ingles) y su traduccion a
los otros 11 modulos.
"""
import ast
import glob
import os
import re

import pytest

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
IDIOMAS = ('es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl')
CAMPOS = {'error', 'message', 'mensaje', 'detail', 'conservado'}
LISTAS = {'avisos', 'warnings'}
# Scripts de operacion (no atienden peticiones) y los propios catalogos.
EXCLUIR = re.compile(r'^(textos_i18n.*|migrate.*|seed|create_superadmin|verify_db|stripe_setup|stripe_test|database)\.py$')
SQL = re.compile(r'\s*(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|WITH|DROP)\b', re.I)
# Llamadas cuyo argumento N es un fragmento que se inserta en otro mensaje.
FRAGMENTOS = {'_falta': (0, 1), 'valida_regimen': (2,), 'valida_cp': (1,)}
DATO = '\x00'


def _plantillas(n):
    """Posibles textos de un nodo, con DATO donde va un valor; [] si no es literal."""
    if isinstance(n, ast.Constant):
        return [n.value] if isinstance(n.value, str) else []
    if isinstance(n, ast.JoinedStr):
        out = ''
        for v in n.values:
            out += v.value if isinstance(v, ast.Constant) else DATO
        return [out]
    if isinstance(n, ast.IfExp):
        return _plantillas(n.body) + _plantillas(n.orelse)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        izq = _plantillas(n.left) or [DATO]
        der = _plantillas(n.right) or [DATO]
        if izq == [DATO] and der == [DATO]:
            return []
        return [a + b for a in izq for b in der]
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
        return [re.sub(r'%(\([a-z_]+\))?[-#0 +]*\d*(\.\d+)?[sdfr]', DATO, a) for a in _plantillas(n.left)]
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'format':
        return [re.sub(r'\{[^{}]*\}', DATO, a) for a in _plantillas(n.func.value)]
    return []


def _es_mensaje(s, con_espacio=False):
    limpio = s.replace(DATO, '').strip()
    if len(re.findall(r'[A-Za-zÁÉÍÓÚáéíóúñÑ]', limpio)) < 3 or SQL.match(limpio):
        return False
    if con_espacio and ' ' not in limpio:
        return False
    if re.fullmatch(r'[A-Za-z0-9_.:/-]+', limpio) and (
            limpio.isupper() or '_' in limpio or (limpio.islower() and len(limpio) < 25)):
        return False   # codigos (EN_RUTA, email_existe) y claves, no frases
    return True


def mensajes_del_servidor():
    """{plantilla: ['archivo:linea', ...]} de todo api/*.py."""
    res = {}

    def agregar(nodo, archivo, con_espacio=False):
        for s in _plantillas(nodo):
            if _es_mensaje(s, con_espacio):
                res.setdefault(s, []).append('%s:%d' % (archivo, nodo.lineno))

    for ruta in sorted(glob.glob(os.path.join(API_DIR, '*.py'))):
        archivo = os.path.basename(ruta)
        if EXCLUIR.match(archivo):
            continue
        arbol = ast.parse(open(ruta, encoding='utf-8').read())
        validadoras = set()
        for fn in ast.walk(arbol):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if fn.name.lstrip('_').startswith(('validar', 'valida_', 'validate')):
                    validadoras.update(id(x) for x in ast.walk(fn))
                defaults = fn.args.defaults
                params = fn.args.args[len(fn.args.args) - len(defaults):]
                for p, d in zip(params, defaults):
                    if p.arg == 'campo':
                        agregar(d, archivo)
        for n in ast.walk(arbol):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value in CAMPOS:
                        agregar(v, archivo)
            elif isinstance(n, ast.Call):
                for kw in n.keywords:
                    if kw.arg in CAMPOS:
                        agregar(kw.value, archivo)
                f = n.func
                nombre = getattr(f, 'id', None) or getattr(f, 'attr', None)
                if nombre in FRAGMENTOS:
                    for i in FRAGMENTOS[nombre]:
                        if len(n.args) > i:
                            agregar(n.args[i], archivo)
                if isinstance(f, ast.Attribute) and f.attr == 'append' and n.args:
                    lista = f.value
                    clave = getattr(lista, 'id', None)
                    if isinstance(lista, ast.Subscript) and isinstance(lista.slice, ast.Constant):
                        clave = lista.slice.value
                    if clave in LISTAS:
                        agregar(n.args[0], archivo)
            elif isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call) and n.exc.args:
                agregar(n.exc.args[0], archivo)
            elif isinstance(n, ast.Return) and n.value is not None:
                if isinstance(n.value, ast.Tuple):
                    for e in n.value.elts:
                        agregar(e, archivo, con_espacio=True)
                elif id(n) in validadoras:
                    agregar(n.value, archivo)
            elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict):
                if any(getattr(t, 'id', None) == 'etiquetas' for t in n.targets):
                    for v in n.value.values:
                        agregar(v, archivo)
    return res


def _entrada_del_catalogo(plantilla):
    """Las traducciones que el servidor usaria para este mensaje, o None."""
    import idiomas
    from textos_i18n import API
    if DATO not in plantilla:
        return API.get(plantilla)
    muestra = plantilla.replace(DATO, 'Q7')
    for rx, trad in idiomas._patrones():
        if rx.match(muestra):
            return trad
    return None


MENSAJES = mensajes_del_servidor()


def test_el_escaner_encuentra_los_mensajes():
    """Si el escaner dejara de ver mensajes, la prueba de abajo pasaria sin revisar nada."""
    assert len(MENSAJES) > 450, len(MENSAJES)
    for esperado in ('Pedido no encontrado', 'Plan no disponible', 'Falta el ' + DATO + '.',
                     'Para la Carta Porte falta ' + DATO + '. Capturalo en ' + DATO + '.',
                     'Este pedido no tiene cliente con RFC: saldra como publico en general.',
                     'Deposito registrado', 'Deposito registrado; faltan $' + DATO,
                     'el codigo postal de la entrega', 'Choferes'):
        assert esperado in MENSAJES, esperado


def test_cada_mensaje_del_servidor_esta_en_los_12_idiomas():
    faltan = []
    for plantilla, donde in sorted(MENSAJES.items(), key=lambda x: x[1][0]):
        entrada = _entrada_del_catalogo(plantilla)
        sin = [lg for lg in IDIOMAS if not (entrada or {}).get(lg)]
        if sin:
            faltan.append('%s  %r  (falta: %s)' % (donde[0], plantilla.replace(DATO, '{x}'), ','.join(sin)))
    assert not faltan, 'Mensajes del servidor sin traduccion (%d):\n%s' % (len(faltan), '\n'.join(faltan))


def test_variables_iguales_en_cada_traduccion():
    """Una traduccion que pierde o cambia una {variable} mostraria el hueco o tronaria."""
    from textos_i18n import API
    malos = []
    for es, trad in API.items():
        vars_es = sorted(re.findall(r'\{(\w+)\}', es))
        for lg in IDIOMAS:
            if sorted(re.findall(r'\{(\w+)\}', trad.get(lg, ''))) != vars_es:
                malos.append('%s %r -> %r' % (lg, es, trad.get(lg)))
    assert not malos, '\n'.join(malos[:40])


@pytest.mark.parametrize('lang', [lg for lg in IDIOMAS if lg != 'es'])
def test_respuesta_anidada_y_avisos_salen_traducidos(client, lang):
    """El after_request traduce tambien mensajes anidados y las listas de avisos."""
    import json
    from flask import Flask
    import idiomas
    app = Flask('prueba_i18n')
    cuerpo = {'success': False, 'error': 'Plan no disponible',
              'data': [{'VISTA': {'avisos': ['El cliente no tiene uso de CFDI capturado: se usara G03 (Gastos en general).',
                                             'Faltan datos fiscales del cliente: Falta el regimen fiscal del cliente XEXX010101000.']}}],
              'conservado': 'Las facturas (CFDI) y los importes se conservan 5 anos por obligacion fiscal '
                            '(CFF art. 30), sin vinculo con ninguna persona.',
              'nombre': 'Plan no disponible'}
    with app.test_request_context('/api/x', headers={'X-Lang': lang}):
        resp = app.response_class(json.dumps(cuerpo), mimetype='application/json')
        out = json.loads(idiomas.traducir_respuesta(resp).get_data(as_text=True))
    assert out['error'] == idiomas.t('api.Plan no disponible', lang)
    avisos = out['data'][0]['VISTA']['avisos']
    assert avisos[0] == idiomas.traducir(cuerpo['data'][0]['VISTA']['avisos'][0], lang)[0] != cuerpo['data'][0]['VISTA']['avisos'][0]
    assert 'Faltan datos' not in avisos[1] and 'regimen fiscal del cliente' not in avisos[1] and 'XEXX010101000' in avisos[1]
    assert out['conservado'] != cuerpo['conservado']
    assert out['nombre'] == 'Plan no disponible', 'los datos no se traducen'


def test_mensaje_en_ingles_sale_en_espanol(client):
    """Los pocos mensajes que el servidor emite en ingles se ven en espanol."""
    import json
    from flask import Flask
    import idiomas
    app = Flask('prueba_i18n_es')
    with app.test_request_context('/api/x', headers={'X-Lang': 'es'}):
        resp = app.response_class(json.dumps({'error': 'Unauthorized', 'nombre': 'Unauthorized'}),
                                  mimetype='application/json')
        out = json.loads(idiomas.traducir_respuesta(resp).get_data(as_text=True))
    assert out == {'error': 'No autorizado', 'nombre': 'Unauthorized'}
    with app.test_request_context('/api/x', headers={'X-Lang': 'es'}):
        resp = app.response_class(json.dumps({'error': 'Pedido no encontrado'}), mimetype='application/json')
        assert json.loads(idiomas.traducir_respuesta(resp).get_data(as_text=True)) == {'error': 'Pedido no encontrado'}


def test_la_web_no_tiene_un_segundo_catalogo_de_mensajes_del_servidor():
    """Los mensajes del servidor se traducen solo en el backend. En los JSON de
    la web, srv.* guarda unicamente los avisos propios de una pantalla que el
    codigo usa por su clave (p. ej. el aviso de verificacion del login)."""
    import json
    web = os.path.join(API_DIR, 'web')
    codigo = ''
    for ruta in glob.glob(os.path.join(web, '**', '*.html'), recursive=True) + \
            glob.glob(os.path.join(web, '**', '*.js'), recursive=True):
        codigo += open(ruta, encoding='utf-8').read()
    usadas = set(re.findall(r"['\"]srv\.([a-z0-9_]+)['\"]", codigo))
    for lg in IDIOMAS:
        srv = json.load(open(os.path.join(web, 'i18n', lg + '.json'), encoding='utf-8')).get('srv', {})
        assert set(srv) == usadas, (lg, sorted(set(srv) ^ usadas))
    i18n_js = open(os.path.join(web, 'js', 'i18n.js'), encoding='utf-8').read()
    assert 'X-Lang' in i18n_js and 'translations.es.srv' not in i18n_js
