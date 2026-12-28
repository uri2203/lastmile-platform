# -*- coding: utf-8 -*-
"""robots.txt y sitemap.xml de la parte publica (portada, alta, legales).

La portada existe en los 12 idiomas con la misma URL y ?lang=xx (js/i18n.js
lee ?lang= antes que lo guardado y que el idioma del navegador): el sitemap
declara cada version con hreflang y "/" como x-default, igual que los
<link rel="alternate"> de landing.html.

Los paneles, el login y la API no se indexan.
"""
import os
from xml.sax.saxutils import escape, quoteattr

IDIOMAS = ['es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl']

# Paginas publicas, con la ruta con la que las enlaza la portada.
PAGINAS_PUBLICAS = [
    '/register.html',
    '/onboarding.html',
    '/tracking',
    '/legal/terminos-condiciones.html',
    '/legal/aviso-privacidad.html',
    '/legal/politica-cookies.html',
    '/legal/politica-cobros-reembolsos.html',
    '/legal/deslinde-responsabilidades.html',
    '/legal/politica-ia.html',
    '/sla.html',
    '/privacidad-eeuu.html',
    '/proteccion-datos.html',
]

NO_INDEXAR = ['/api/', '/panel-', '/saas', '/login', '/index.html', '/fiscal-', '/swagger']


def base_url(host_url=''):
    """URL publica del sitio: BASE_URL / APP_URL si estan, si no la del request."""
    base = os.environ.get('BASE_URL') or os.environ.get('APP_URL') or host_url or ''
    return base.strip().rstrip('/')


def robots_txt(base):
    lineas = ['User-agent: *', 'Allow: /']
    lineas += ['Disallow: %s' % ruta for ruta in NO_INDEXAR]
    lineas += ['', 'Sitemap: %s/sitemap.xml' % base, '']
    return '\n'.join(lineas)


def _url(loc, alternos=None):
    partes = ['  <url>', '    <loc>%s</loc>' % escape(loc)]
    for hreflang, href in (alternos or []):
        partes.append('    <xhtml:link rel="alternate" hreflang=%s href=%s/>' % (quoteattr(hreflang), quoteattr(href)))
    partes.append('  </url>')
    return '\n'.join(partes)


def alternos_portada(base):
    alt = [(lang, '%s/?lang=%s' % (base, lang)) for lang in IDIOMAS]
    alt.append(('x-default', '%s/' % base))
    return alt


def sitemap_xml(base):
    alt = alternos_portada(base)
    urls = [_url('%s/' % base, alt)]
    # Cada version de idioma de la portada es una URL propia con los mismos alternos.
    urls += [_url(href, alt) for lang, href in alt if lang != 'x-default']
    urls += [_url(base + ruta) for ruta in PAGINAS_PUBLICAS]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + '\n'.join(urls) + '\n</urlset>\n')


def registrar(app):
    """/robots.txt y /sitemap.xml (rutas fijas: ganan a /<path:filename>)."""
    from flask import Response, request

    @app.route('/robots.txt')
    def robots():
        return Response(robots_txt(base_url(request.host_url)), mimetype='text/plain')

    @app.route('/sitemap.xml')
    def sitemap():
        return Response(sitemap_xml(base_url(request.host_url)), mimetype='application/xml')
