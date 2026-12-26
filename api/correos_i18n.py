# -*- coding: utf-8 -*-
"""Correos de cuenta (verificacion, recuperacion, cobro del plan) y la pagina
de confirmacion del correo, en el idioma de quien los recibe."""
from html import escape

from idiomas import t, direccion, normalizar, POR_DEFECTO


def _envoltura(lang, cuerpo):
    return ('<div lang="%s" dir="%s" style="font-family: Arial, sans-serif; max-width: 500px; margin: 0 auto;">'
            '%s<hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">'
            '<p style="color: #999; font-size: 12px;">Last Mile Delivery Platform</p></div>'
            % (lang, direccion(lang), cuerpo))


def correo_verificacion(lang, nombre, empresa, url):
    """(asunto, html) del correo con el enlace para activar la cuenta.
    `empresa` None = reenvio (no repite el agradecimiento del alta)."""
    lang = normalizar(lang) or POR_DEFECTO
    u = escape(url, quote=True)
    partes = ['<h2 style="color: #1a1a2e;">%s</h2>' % t('correo.verificacion.titulo', lang),
              '<p>%s</p>' % t('correo.verificacion.hola', lang, nombre='<strong>%s</strong>' % escape(nombre or ''))]
    if empresa is not None:
        partes.append('<p>%s</p>' % t('correo.verificacion.gracias', lang,
                                      empresa='<strong>%s</strong>' % escape(empresa or '')))
    partes += [
        '<p>%s</p>' % t('correo.verificacion.instruccion', lang),
        '<div style="text-align: center; margin: 30px 0;"><a href="%s" style="background: #4F46E5; color: white; '
        'padding: 14px 28px; text-decoration: none; border-radius: 8px; font-weight: bold;">%s</a></div>'
        % (u, t('correo.verificacion.boton', lang)),
        '<p style="color: #666; font-size: 14px;">%s</p>' % t('correo.verificacion.copia', lang),
        '<p style="color: #4F46E5; font-size: 12px; word-break: break-all;">%s</p>' % u,
        '<p style="color: #999; font-size: 12px;">%s</p>' % t('correo.verificacion.expira', lang),
        '<p style="color: #666; font-size: 14px;">%s</p>' % t('correo.verificacion.ignora', lang),
    ]
    return t('correo.verificacion.asunto', lang), _envoltura(lang, ''.join(partes))


def correo_recuperacion(lang, nombre, codigo):
    """(asunto, html) del correo con el codigo para cambiar la contrasena."""
    lang = normalizar(lang) or POR_DEFECTO
    cuerpo = (
        '<h2 style="color: #1a1a2e;">%s</h2>' % t('correo.recuperacion.titulo', lang)
        + '<p>%s</p>' % t('correo.verificacion.hola', lang, nombre='<strong>%s</strong>' % escape(nombre or ''))
        + '<p>%s</p>' % t('correo.recuperacion.solicitud', lang)
        + '<div style="background: #f8f9fa; padding: 20px; border-radius: 8px; text-align: center; margin: 20px 0;">'
        + '<p style="margin: 0; color: #666;">%s</p>' % t('correo.recuperacion.tu_codigo', lang)
        + '<h1 style="margin: 10px 0; color: #1a1a2e; letter-spacing: 5px;" dir="ltr">%s</h1>' % escape(str(codigo))
        + '<p style="margin: 0; color: #999; font-size: 12px;">%s</p></div>' % t('correo.recuperacion.expira', lang)
        + '<p style="color: #666; font-size: 14px;">%s</p>' % t('correo.recuperacion.ignora', lang)
    )
    return t('correo.recuperacion.asunto', lang), _envoltura(lang, cuerpo)


def correo_cobro(lang, tipo, nombre, datos):
    """(asunto, html) de los avisos del cobro del plan."""
    lang = normalizar(lang) or POR_DEFECTO
    seguros = {k: escape(str(v)) for k, v in (datos or {}).items()}
    cuerpo = ('<div lang="%s" dir="%s" style="font-family:Arial,sans-serif;max-width:520px;margin:0 auto;">'
              '<h2>%s</h2><p>%s</p><p style="color:#999;font-size:12px;">Last Mile Delivery Platform</p></div>'
              % (lang, direccion(lang), t('cobro.hola', lang, nombre=escape(nombre or '')),
                 t('cobro.%s.cuerpo' % tipo, lang, **seguros)))
    return t('cobro.%s.asunto' % tipo, lang), cuerpo


def pagina_verificacion(lang, ok, empresa=''):
    """Pagina que ve quien abre el enlace del correo (en su navegador)."""
    lang = normalizar(lang) or POR_DEFECTO
    clave = 'ok' if ok else 'error'
    titulo = t('correo.pagina.titulo_' + clave, lang)
    texto = t('correo.pagina.texto_' + clave, lang, empresa=escape(empresa or ''))
    return ('<!DOCTYPE html><html lang="%s" dir="%s"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title>'
            '<style>body{font-family:Arial,Helvetica,sans-serif;background:#f8f9fc;color:#111;display:flex;'
            'align-items:center;justify-content:center;min-height:100vh;margin:0}'
            '.c{background:#fff;border-radius:12px;padding:32px;max-width:440px;text-align:center;'
            'box-shadow:0 4px 24px rgba(0,0,0,.08)}a{display:inline-block;margin-top:16px;background:#4F46E5;'
            'color:#fff;padding:12px 24px;border-radius:8px;text-decoration:none;font-weight:600}</style></head>'
            '<body><div class="c"><h1>%s</h1><p>%s</p><a href="/login?lang=%s">%s</a></div></body></html>'
            % (lang, direccion(lang), escape(titulo), escape(titulo), texto, lang,
               t('correo.pagina.boton', lang)))
