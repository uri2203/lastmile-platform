# -*- coding: utf-8 -*-
"""Los textos del servidor (correos, avisos, push, seguimiento, factura impresa
y mensajes de la API) estan completos en los 12 idiomas, con las mismas
{variables} que el espanol, y el servidor sabe en que idioma contestar."""
import importlib
import re

import pytest

IDIOMAS = ['es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl']
OTROS = IDIOMAS[1:]


def _vars(texto):
    return sorted(set(re.findall(r'\{(\w+)\}', texto)))


@pytest.fixture(scope='module')
def es():
    return importlib.import_module('textos_i18n_es')


@pytest.mark.parametrize('lang', OTROS)
def test_mismas_claves_y_variables_que_el_espanol(lang, es):
    mod = importlib.import_module('textos_i18n_%s' % lang)
    faltan = sorted(set(es.TEXTOS) - set(mod.TEXTOS))
    sobran = sorted(set(mod.TEXTOS) - set(es.TEXTOS))
    assert not faltan and not sobran, (lang, faltan[:5], sobran[:5])
    for k, v in es.TEXTOS.items():
        assert mod.TEXTOS[k].strip(), (lang, k)
        assert _vars(mod.TEXTOS[k]) == _vars(v), (lang, k, mod.TEXTOS[k])


@pytest.mark.parametrize('lang', OTROS)
def test_todos_los_mensajes_de_la_api_traducidos(lang, es):
    mod = importlib.import_module('textos_i18n_%s' % lang)
    faltan = [m for m in es.MENSAJES if m not in mod.API]
    sobran = [m for m in mod.API if m not in es.MENSAJES]
    assert not faltan and not sobran, (lang, faltan[:5], sobran[:5])
    for m in es.MENSAJES:
        assert mod.API[m].strip(), (lang, m)
        assert _vars(mod.API[m]) == _vars(m), (lang, m, mod.API[m])


@pytest.mark.parametrize('lang', OTROS)
def test_lo_que_ve_el_cliente_no_se_queda_en_espanol(lang, es):
    """Una traduccion identica al espanol es casi siempre un olvido. Se permiten
    las palabras que son iguales en ambos idiomas (Total, RFC, Subtotal...)."""
    mod = importlib.import_module('textos_i18n_%s' % lang)
    iguales_ok = {'push.asignado.cuerpo', 'cfdi.rfc', 'cfdi.subtotal', 'cfdi.total', 'cfdi.iva', 'cfdi.uuid',
                  'notif.l.destino', 'notif.l.cliente', 'notif.l.chofer', 'notif.chofer', 'notif.l.referencia',
                  'notif.l.fecha', 'notif.forma.CREDITO', 'notif.pedido_creado.titulo', 'cfdi.estatus.CANCELADA',
                  'notif.pedido_cancelado.titulo', 'seguimiento.CANCELADO', 'cfdi.aviso_cancelada', 'cfdi.estatus',
                  'cfdi.conceptos', 'cfdi.regimen', 'cfdi.serie_folio', 'notif.pedido_cancelado.asunto',
                  'notif.l.origen', 'cfdi.descripcion', 'cfdi.importe', 'cfdi.moneda', 'cfdi.cp', 'cfdi.fecha',
                  # Factura generica: cognados reales (Subtotal, Total).
                  'fg.subtotal', 'fg.total'}
    # Iguales al espanol solo en ese idioma (pt "Pedido cancelado", it "Costo").
    iguales_ok |= {'pt': {'push.cancelado.titulo', 'notif.l.metodo', 'fg.numero', 'fg.receptor', 'fg.num_fiscal'},
                   'it': {'notif.l.costo', 'fg.receptor'}}.get(lang, set())
    iguales = [k for k, v in es.TEXTOS.items() if mod.TEXTOS[k] == v and k not in iguales_ok]
    assert not iguales, (lang, iguales)


def test_normaliza_y_lee_accept_language():
    import idiomas
    assert idiomas.normalizar('pt-BR') == 'pt' and idiomas.normalizar('ZH_cn') == 'zh'
    assert idiomas.normalizar('xx') is None and idiomas.normalizar(None) is None
    assert idiomas.de_accept_language('ru-RU,ru;q=0.9,de;q=0.8,en;q=0.7') == 'de'
    assert idiomas.de_accept_language('en;q=0.2, ja;q=0.9') == 'ja'
    assert idiomas.direccion('ar') == 'rtl' and idiomas.direccion('he') == 'ltr'


def test_patrones_con_variables_anidadas():
    import idiomas
    msg = ('Tu plan Starter incluye hasta 1,000 pedidos este mes y ya usas 1,000. '
           'Sube a Pro ($2,499 MXN/mes, sin limite) para seguir.')
    assert idiomas.traducir(msg, 'en') == (
        'Your Starter plan includes up to 1,000 orders this month and you already use 1,000. '
        'Upgrade to Pro ($2,499 MXN/month, unlimited) to continue.', True)
    assert idiomas.traducir('Estado actualizado a EN_RUTA', 'de')[0] == 'Status aktualisiert auf Unterwegs'
    assert idiomas.traducir('algo que nadie tradujo', 'fr') == ('algo que nadie tradujo', False)


@pytest.mark.parametrize('lang', IDIOMAS)
def test_las_plantillas_de_aviso_existen_en_los_12_idiomas(lang):
    from notification_service import TEMPLATES_I18N
    for evento, langs in TEMPLATES_I18N.items():
        tpl = langs[lang]
        assert 'lang="%s"' % lang in tpl['email_html']
        assert ('dir="rtl"' in tpl['email_html']) == (lang == 'ar')
        datos = dict(pedido_id='LM-1', destino='Calle 1', origen='Bodega', costo='$1.00', pago='Efectivo',
                     cliente='Ana', chofer='Luis', bultos=1, fecha_entrega='hoy', razon='x', monto='$5',
                     metodo='OXXO', referencia='R1', fecha='hoy', tracking_url='https://x/t')
        tpl['email_subject'].format(**datos)
        tpl['email_html'].format(**datos)
        tpl['sms'].format(**datos)


def test_cada_destinatario_recibe_el_aviso_en_su_idioma(client, monkeypatch):
    """La empresa en espanol, su cliente en japones y su chofer en arabe: cada
    quien recibe el correo y el SMS en el suyo; WhatsApp elige la plantilla
    aprobada de su idioma."""
    import uuid
    from db import execute, query
    import notification_service as ns
    from tests.billing_fixtures import crear_tenant
    t = crear_tenant('PRO')
    emp = t['emp_id']
    tag = uuid.uuid4().hex[:6]
    execute("UPDATE EMPRESAS SET EMP_IDIOMA='es' WHERE EMP_ID=?", [emp])
    execute("UPDATE USUARIOS SET USU_IDIOMA='de' WHERE USU_ID=?", [t['usu_id']])
    execute("INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_EMAIL, CLI_TELEFONO, CLI_IDIOMA) "
            "VALUES (?, 'Cliente JA', ?, '5511112222', 'ja')", [emp, 'ja.%s@x.mx' % tag])
    cli = query("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_EMAIL=?", [emp, 'ja.%s@x.mx' % tag])[0]['CLI_ID']
    execute("INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_ROL, USU_ACTIVO, "
            "USU_IDIOMA) VALUES (?, ?, 'x', 'Chofer AR', ?, 'chofer', 'S', 'ar')", [emp, 'ar%s' % tag, 'ar.%s@x.mx' % tag])
    usu = query("SELECT USU_ID FROM USUARIOS WHERE USU_USUARIO=?", ['ar%s' % tag])[0]['USU_ID']
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_EMAIL, CHO_TELEFONO, CHO_USU_ID) VALUES (?, 'Ali', ?, "
            "'5533334444', ?)", [emp, 'ar.%s@x.mx' % tag, usu])
    cho = query("SELECT CHO_ID FROM CHOFERES WHERE CHO_USU_ID=?", [usu])[0]['CHO_ID']
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, CLI_ID, CHO_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, "
            "PED_COSTO_TOTAL, PED_FORMA_PAGO, PED_ESTADO) VALUES (?, ?, ?, ?, 'Cliente JA', 'Calle 1', 100, "
            "'EFECTIVO', 'EN_RUTA')", [emp, 'I18N-%s' % tag, cli, cho])
    ped = query("SELECT PED_ID FROM PEDIDOS WHERE PED_NUMERO=?", ['I18N-%s' % tag])[0]['PED_ID']

    correos, sms, wa = [], [], []
    svc = ns.notification_service
    monkeypatch.setattr(svc.email, 'enabled', True, raising=False)
    monkeypatch.setattr(svc.email, 'send', lambda to, subject, html_body, text_body=None:
                        correos.append((to, subject, html_body)) or {'success': True, 'status': 'ENVIADO'})
    monkeypatch.setattr(svc.sms, 'send', lambda to, message, pais='MX':
                        sms.append((to, message)) or {'success': True, 'status': 'ENVIADO'})
    monkeypatch.setenv('TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA_JA', 'HX_ja')
    monkeypatch.setenv('TWILIO_WA_TEMPLATE_PEDIDO_EN_RUTA', 'HX_general')
    if svc.whatsapp is not None:
        monkeypatch.setattr(svc.whatsapp, 'enabled', True, raising=False)
        monkeypatch.setattr(svc.whatsapp, 'send', lambda to, message, template_sid=None, template_vars=None, pais='MX':
                            wa.append((to, template_sid)) or {'success': True, 'status': 'ENVIADO'})

    svc.send('pedido_en_ruta', ped, emp, cli_id=cli, extra={'chofer': 'Ali'})
    svc.send('pedido_asignado_chofer', ped, emp, chofer_id=cho, extra={'cliente': 'Cliente JA'})
    svc.send('pedido_entregado', ped, emp, cli_id=cli, extra={'fecha_entrega': 'hoy'})

    al_cliente = [c for c in correos if c[0] == 'ja.%s@x.mx' % tag]
    al_chofer = [c for c in correos if c[0] == 'ar.%s@x.mx' % tag]
    al_admin = [c for c in correos if c[0] == t['email']]
    assert al_cliente[0][1] == 'ご注文 #I18N-%s は配送中です' % tag and 'lang="ja"' in al_cliente[0][2]
    assert 'lang="ar"' in al_chofer[0][2] and 'dir="rtl"' in al_chofer[0][2]
    assert al_admin and 'lang="de"' in al_admin[0][2], 'la copia al admin va en el idioma del admin'
    assert any(m == '5511112222' and 'I18N-%s' % tag in txt and '配送中' in txt for m, txt in sms)
    if svc.whatsapp is not None:
        assert ('5511112222', 'HX_ja') in wa, 'WhatsApp usa la plantilla aprobada en japones'


def test_el_idioma_se_elige_y_se_cambia_desde_el_panel(client):
    """PUT /api/auth/idioma (usuario) y PUT /api/empresa/idioma (admin); el login
    lo devuelve y las respuestas de la API salen en ese idioma."""
    from tests.billing_fixtures import crear_tenant, token, headers
    t = crear_tenant('PRO')
    h = headers(token(t))
    r = client.put('/api/auth/idioma', headers=h, json={'idioma': 'xx'})
    assert r.status_code == 400
    r = client.put('/api/auth/idioma', headers=h, json={'idioma': 'fr'})
    assert r.status_code == 200 and r.get_json()['idioma'] == 'fr'
    assert r.get_json()['message'] == 'Langue mise à jour'
    # Sin X-Lang, la API contesta en el idioma guardado del usuario.
    r = client.get('/api/pedidos/999999999/no-existe', headers=h)
    assert r.get_json()['error'] == 'Endpoint introuvable'
    r = client.put('/api/empresa/idioma', headers=h, json={'idioma': 'ko'})
    assert r.status_code == 200
    from idiomas import idioma_empresa
    assert idioma_empresa(t['emp_id']) == 'ko'
    # X-Lang manda sobre lo guardado (la pantalla que hace la peticion).
    r = client.get('/api/pedidos/999999999/no-existe', headers=dict(h, **{'X-Lang': 'nl'}))
    assert r.get_json()['error'] == 'Endpoint niet gevonden'
    assert r.headers['Content-Language'] == 'nl'
    r = client.get('/api/idiomas', headers={'Accept-Language': 'ar-SA,ar;q=0.9'})
    assert r.get_json()['idioma'] == 'ar' and r.get_json()['dir'] == 'rtl' and len(r.get_json()['idiomas']) == 12


def test_pedido_contra_entrega_cobrado_completo_se_factura_pue_efectivo():
    """El chofer cobro todo en efectivo: la factura es PUE con forma 01 (antes
    salia PPD/99 como si no se hubiera pagado)."""
    from sat_catalogos import datos_pago
    pedido = {'PED_PAGO_ESTATUS': 'COBRADO', 'PED_FORMA_PAGO': 'EFECTIVO', 'PED_COSTO_TOTAL': 200,
              'PED_CANTIDAD_COBRADA': 200}
    assert datos_pago(pedido) == {'forma_pago': '01', 'metodo_pago': 'PUE', 'pagado': True}
    pedido['PED_CANTIDAD_COBRADA'] = 180
    assert datos_pago(pedido)['metodo_pago'] == 'PPD', 'cobro de menos: queda saldo'


def test_la_pagina_de_verificacion_sale_en_el_idioma_del_enlace(client):
    # En el navegador el enlace lleva al login con el aviso (verificado=0/1) y
    # en el idioma del enlace (lang=xx); el login lo muestra traducido.
    r = client.get('/api/auth/verify-email?token=no-existe&lang=ko', headers={'Accept': 'text/html'})
    assert r.status_code == 302
    destino = r.headers['Location']
    assert '/login?' in destino and 'verificado=0' in destino and 'lang=ko' in destino
    r = client.get('/api/auth/verify-email?token=no-existe&lang=ko')
    assert r.get_json()['error'] == '유효하지 않거나 만료되었거나 이미 사용된 토큰입니다'
