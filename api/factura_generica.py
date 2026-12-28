# -*- coding: utf-8 -*-
"""
LAST MILE DELIVERY - Factura (o recibo) generica para empresas fuera de Mexico.

En Mexico la empresa factura a sus clientes con CFDI 4.0 (cfdi_service.py) y
eso no cambia. Fuera de Mexico, mientras no haya integracion con el sistema de
facturacion electronica de cada pais, la empresa emite aqui una factura con:
  - numeracion consecutiva propia por serie (sin huecos: una factura anulada
    conserva su numero),
  - numero fiscal del emisor y del receptor (VAT, NIF, EIN, GSTIN, ABN...),
  - el impuesto del pais (tabla de paises.py; cada empresa puede ajustar su tasa,
    por ejemplo el sales tax de su estado en EE.UU.),
  - moneda de la empresa y fecha en su zona horaria,
  - representacion para imprimir / PDF en el idioma que se pida.

Donde la factura electronica entre empresas es OBLIGATORIA (Italia SdI, Brasil
NF-e, India e-invoice, Arabia Saudita ZATCA, Corea, Espana, Francia, Belgica,
Portugal, Latinoamerica...), el documento se emite marcado como "comprobante
interno, no valido como factura fiscal" y con el aviso de que la factura de ese
pais debe emitirse con su sistema local por ahora. No se finge validez fiscal.
"""
import html as _html
import json
from datetime import datetime, timezone

from db import query, execute, USE_POSTGRES

SERIE_POR_DEFECTO = 'F'


class FacturaError(Exception):
    def __init__(self, mensaje, status=400, code=None):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status = status
        self.code = code


def ensure_tabla():
    serial = 'SERIAL' if USE_POSTGRES else 'INTEGER'
    auto = '' if USE_POSTGRES else ' AUTOINCREMENT'
    execute("CREATE TABLE IF NOT EXISTS FACTURAS_GENERICAS ("
            "FG_ID %s PRIMARY KEY%s, EMP_ID INTEGER NOT NULL, FG_PAIS TEXT NOT NULL, "
            "FG_SERIE TEXT NOT NULL, FG_NUMERO INTEGER NOT NULL, FG_FOLIO TEXT NOT NULL, FG_FECHA TEXT NOT NULL, "
            "FG_MONEDA TEXT NOT NULL, FG_IDIOMA TEXT, FG_EMISOR TEXT, FG_RECEPTOR_NOMBRE TEXT NOT NULL, "
            "FG_RECEPTOR_FISCAL TEXT, FG_RECEPTOR_DIRECCION TEXT, FG_RECEPTOR_EMAIL TEXT, FG_CONCEPTOS TEXT, "
            "FG_SUBTOTAL REAL DEFAULT 0, FG_IMPUESTO_NOMBRE TEXT, FG_TASA REAL DEFAULT 0, FG_IMPUESTO REAL DEFAULT 0, "
            "FG_TOTAL REAL DEFAULT 0, FG_VALIDA_FISCAL TEXT DEFAULT 'S', FG_SISTEMA_LOCAL TEXT, FG_PED_ID INTEGER, "
            "FG_ESTATUS TEXT DEFAULT 'EMITIDA', FG_MOTIVO_ANULACION TEXT, FG_USUARIO TEXT, FG_CREADA TEXT, "
            "UNIQUE (EMP_ID, FG_SERIE, FG_NUMERO))" % (serial, auto))


def _redondear(v, moneda):
    from money import redondear
    return float(redondear(v, moneda.lower()))


def _emisor(emp_id, cfg):
    emp = query("SELECT EMP_NOMBRE, EMP_RFC, EMP_DIRECCION, EMP_TELEFONO, EMP_EMAIL FROM EMPRESAS WHERE EMP_ID=?",
                [emp_id])
    emp = emp[0] if emp else {}
    razon = None
    try:
        fis = query("SELECT FISC_RAZON_SOCIAL, FISC_CODIGO_POSTAL, FISC_MUNICIPIO FROM CFDI_EMPRESA_FISCAL "
                    "WHERE EMP_ID=?", [emp_id])
        if fis:
            razon = fis[0].get('FISC_RAZON_SOCIAL')
    except Exception:
        pass
    return {'nombre': razon or emp.get('EMP_NOMBRE') or '', 'numero_fiscal': emp.get('EMP_RFC') or '',
            'etiqueta_fiscal': cfg['etiqueta_fiscal'], 'direccion': emp.get('EMP_DIRECCION') or '',
            'telefono': emp.get('EMP_TELEFONO') or '', 'email': emp.get('EMP_EMAIL') or '', 'pais': cfg['pais']}


def _conceptos(datos, emp_id, moneda):
    conceptos = []
    ped_id = datos.get('ped_id')
    if ped_id:
        ped = query("SELECT PED_ID, PED_NUMERO, PED_COSTO_TOTAL, PED_CLIENTE_NOMBRE, PED_CLIENTE_EMAIL, "
                    "PED_DESTINO_DIR FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        if not ped:
            raise FacturaError('Pedido no encontrado', 404)
        p = ped[0]
        # Un envio se factura una sola vez (salvo que su factura se anule).
        previa = query("SELECT FG_FOLIO FROM FACTURAS_GENERICAS WHERE EMP_ID=? AND FG_PED_ID=? "
                       "AND COALESCE(FG_ESTATUS,'EMITIDA') <> 'ANULADA'", [emp_id, p['PED_ID']])
        if previa:
            raise FacturaError('Este envio ya tiene una factura: {folio}'.format(folio=previa[0]['FG_FOLIO']), 409)
        conceptos.append({'descripcion': {'clave': 'fg.envio', 'numero': p.get('PED_NUMERO') or p['PED_ID']},
                          'cantidad': 1, 'precio_unitario': float(p.get('PED_COSTO_TOTAL') or 0)})
        rec = datos.setdefault('receptor', {})
        # El formulario manda los campos vacios: se llenan con los del pedido.
        for campo, col in (('nombre', 'PED_CLIENTE_NOMBRE'), ('email', 'PED_CLIENTE_EMAIL'),
                           ('direccion', 'PED_DESTINO_DIR')):
            if not str(rec.get(campo) or '').strip():
                rec[campo] = p.get(col) or ''
    for c in datos.get('conceptos') or []:
        desc = str((c or {}).get('descripcion') or '').strip()[:300]
        try:
            cant = float(c.get('cantidad', 1))
            precio = float(c.get('precio_unitario', c.get('precio', 0)))
        except (TypeError, ValueError):
            raise FacturaError('Cantidad o precio invalido en un concepto')
        if not desc or cant <= 0 or precio < 0:
            raise FacturaError('Cada concepto necesita descripcion, cantidad mayor a cero y precio')
        conceptos.append({'descripcion': desc, 'cantidad': cant, 'precio_unitario': precio})
    if not conceptos:
        raise FacturaError('Agrega al menos un concepto')
    for c in conceptos:
        c['importe'] = _redondear(c['cantidad'] * c['precio_unitario'], moneda)
    return conceptos


def pedidos_facturables(emp_id, limite=200):
    """Envios entregados de la empresa que aun no tienen factura generica vigente."""
    filas = query(
        "SELECT p.PED_ID, p.PED_NUMERO, p.PED_CLIENTE_NOMBRE, p.PED_CLIENTE_EMAIL, p.PED_DESTINO_DIR, "
        "p.PED_COSTO_TOTAL, p.PED_FECHA_ENTREGA_REAL FROM PEDIDOS p WHERE p.EMP_ID=? AND p.PED_ESTADO='ENTREGADO' "
        "AND NOT EXISTS (SELECT 1 FROM FACTURAS_GENERICAS f WHERE f.EMP_ID=p.EMP_ID AND f.FG_PED_ID=p.PED_ID "
        "AND COALESCE(f.FG_ESTATUS,'EMITIDA') <> 'ANULADA') ORDER BY p.PED_ID DESC LIMIT %d" % int(limite), [emp_id])
    return [{'id': f['PED_ID'], 'numero': f.get('PED_NUMERO') or f['PED_ID'], 'cliente': f.get('PED_CLIENTE_NOMBRE') or '',
             'email': f.get('PED_CLIENTE_EMAIL') or '', 'direccion': f.get('PED_DESTINO_DIR') or '',
             'total': float(f.get('PED_COSTO_TOTAL') or 0)} for f in filas]


def _siguiente_numero(emp_id, serie):
    r = query("SELECT MAX(FG_NUMERO) AS N FROM FACTURAS_GENERICAS WHERE EMP_ID=? AND FG_SERIE=?", [emp_id, serie])
    return int((r[0].get('N') or r[0].get('n') or 0) if r else 0) + 1


def emitir(emp_id, datos, usuario=''):
    """Emite una factura generica. Devuelve la fila guardada."""
    from paises import config_empresa, normalizar_fiscal, validar_fiscal
    from fechas import hoy
    import idiomas
    datos = dict(datos or {})
    cfg = config_empresa(emp_id)
    if cfg['mexico']:
        raise FacturaError('En Mexico la factura es CFDI 4.0: usa Facturacion CFDI', 409, 'USA_CFDI')
    moneda = cfg['moneda']
    conceptos = _conceptos(datos, emp_id, moneda)
    receptor = datos.get('receptor') or {}
    nombre = str(receptor.get('nombre') or '').strip()[:250]
    if not nombre:
        raise FacturaError('El nombre del cliente es obligatorio')
    fiscal_rec = normalizar_fiscal(receptor.get('numero_fiscal'))
    pais_rec = str(receptor.get('pais') or cfg['pais']).upper()
    if fiscal_rec and pais_rec == cfg['pais'] and not validar_fiscal(cfg['pais'], fiscal_rec):
        raise FacturaError('Numero fiscal del cliente invalido para tu pais')
    tasa = datos.get('tasa', cfg['tasa_impuesto'])
    try:
        tasa = float(tasa)
    except (TypeError, ValueError):
        raise FacturaError('Tasa de impuesto invalida')
    if tasa < 0 or tasa > 50:
        raise FacturaError('Tasa de impuesto invalida')
    bruto = sum(c['importe'] for c in conceptos)
    if datos.get('precios_con_impuesto'):
        subtotal = _redondear(bruto / (1 + tasa / 100.0), moneda)
        impuesto = _redondear(bruto - subtotal, moneda)
    else:
        subtotal = _redondear(bruto, moneda)
        impuesto = _redondear(subtotal * tasa / 100.0, moneda)
    total = _redondear(subtotal + impuesto, moneda)
    serie = (str(datos.get('serie') or SERIE_POR_DEFECTO).strip().upper() or SERIE_POR_DEFECTO)[:10]
    sistema = cfg['factura_electronica']
    valida = 'N' if sistema else 'S'
    idioma = idiomas.normalizar(datos.get('idioma')) or idiomas.idioma_empresa(emp_id)
    emisor = _emisor(emp_id, cfg)
    ahora = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    fecha = hoy(emp_id).isoformat()
    ultimo_error = None
    for _ in range(5):
        numero = _siguiente_numero(emp_id, serie)
        folio = '%s-%06d' % (serie, numero)
        try:
            execute("INSERT INTO FACTURAS_GENERICAS (EMP_ID, FG_PAIS, FG_SERIE, FG_NUMERO, FG_FOLIO, FG_FECHA, "
                    "FG_MONEDA, FG_IDIOMA, FG_EMISOR, FG_RECEPTOR_NOMBRE, FG_RECEPTOR_FISCAL, FG_RECEPTOR_DIRECCION, "
                    "FG_RECEPTOR_EMAIL, FG_CONCEPTOS, FG_SUBTOTAL, FG_IMPUESTO_NOMBRE, FG_TASA, FG_IMPUESTO, FG_TOTAL, "
                    "FG_VALIDA_FISCAL, FG_SISTEMA_LOCAL, FG_PED_ID, FG_ESTATUS, FG_USUARIO, FG_CREADA) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'EMITIDA', ?, ?)",
                    [emp_id, cfg['pais'], serie, numero, folio, fecha, moneda, idioma,
                     json.dumps(emisor, ensure_ascii=False), nombre, fiscal_rec or None,
                     str(receptor.get('direccion') or '').strip()[:500] or None,
                     str(receptor.get('email') or '').strip()[:200] or None,
                     json.dumps(conceptos, ensure_ascii=False), subtotal, cfg['impuesto'], tasa, impuesto, total,
                     valida, sistema, datos.get('ped_id'), str(usuario or '')[:80], ahora])
            break
        except Exception as e:  # otra factura tomo el mismo numero: se reintenta con el siguiente
            ultimo_error = e
    else:
        raise FacturaError('No se pudo asignar el folio de la factura; intenta de nuevo', 500) from ultimo_error
    return obtener(emp_id, folio=folio)


def _fila(f):
    if not f:
        return None
    d = {k.upper(): v for k, v in dict(f).items()}
    out = {
        'id': d['FG_ID'], 'folio': d['FG_FOLIO'], 'serie': d['FG_SERIE'], 'numero': d['FG_NUMERO'],
        'fecha': str(d['FG_FECHA'])[:10], 'pais': d['FG_PAIS'], 'moneda': d['FG_MONEDA'], 'idioma': d['FG_IDIOMA'],
        'receptor': {'nombre': d['FG_RECEPTOR_NOMBRE'], 'numero_fiscal': d.get('FG_RECEPTOR_FISCAL'),
                     'direccion': d.get('FG_RECEPTOR_DIRECCION'), 'email': d.get('FG_RECEPTOR_EMAIL')},
        'subtotal': float(d['FG_SUBTOTAL'] or 0), 'impuesto_nombre': d['FG_IMPUESTO_NOMBRE'],
        'tasa': float(d['FG_TASA'] or 0), 'impuesto': float(d['FG_IMPUESTO'] or 0), 'total': float(d['FG_TOTAL'] or 0),
        'valida_fiscal': d.get('FG_VALIDA_FISCAL') == 'S', 'sistema_local': d.get('FG_SISTEMA_LOCAL'),
        'ped_id': d.get('FG_PED_ID'), 'estatus': d.get('FG_ESTATUS'), 'motivo_anulacion': d.get('FG_MOTIVO_ANULACION'),
    }
    try:
        out['emisor'] = json.loads(d.get('FG_EMISOR') or '{}')
    except ValueError:
        out['emisor'] = {}
    try:
        out['conceptos'] = json.loads(d.get('FG_CONCEPTOS') or '[]')
    except ValueError:
        out['conceptos'] = []
    return out


def obtener(emp_id, fg_id=None, folio=None):
    if folio:
        rows = query("SELECT * FROM FACTURAS_GENERICAS WHERE EMP_ID=? AND FG_FOLIO=?", [emp_id, folio])
    else:
        rows = query("SELECT * FROM FACTURAS_GENERICAS WHERE EMP_ID=? AND FG_ID=?", [emp_id, fg_id])
    return _fila(rows[0]) if rows else None


def listar(emp_id, limite=200):
    rows = query("SELECT * FROM FACTURAS_GENERICAS WHERE EMP_ID=? ORDER BY FG_ID DESC LIMIT ?",
                 [emp_id, int(limite)])
    return [_fila(r) for r in rows]


def anular(emp_id, fg_id, motivo):
    fac = obtener(emp_id, fg_id)
    if not fac:
        raise FacturaError('Factura no encontrada', 404)
    if fac['estatus'] == 'ANULADA':
        raise FacturaError('La factura ya estaba anulada', 409)
    motivo = str(motivo or '').strip()[:300]
    if not motivo:
        raise FacturaError('Indica el motivo de la anulacion')
    execute("UPDATE FACTURAS_GENERICAS SET FG_ESTATUS='ANULADA', FG_MOTIVO_ANULACION=? WHERE EMP_ID=? AND FG_ID=?",
            [motivo, emp_id, fg_id])
    return obtener(emp_id, fg_id)


# ---------------------------------------------------------------- impresion
def _textos(fac, lang):
    import idiomas

    def L(clave, **kw):
        return idiomas.t('fg.' + clave, lang, **kw)
    return L


def _desc(c, L):
    d = c.get('descripcion')
    if isinstance(d, dict) and d.get('clave') == 'fg.envio':
        return L('envio', numero=d.get('numero'))
    return str(d or '')


# Separadores de miles y decimales con que se leen los importes en cada idioma
# (el codigo ISO de la moneda va siempre: no es ambiguo en un documento fiscal).
_SEP_COMA_DECIMAL = ('de', 'pt', 'it', 'nl', 'fr')
_PAISES_COMA_DECIMAL = ('ES', 'AR', 'CL', 'CO', 'UY', 'PY', 'BO', 'EC', 'CR', 'BR', 'PT', 'DE', 'AT', 'FR', 'BE',
                        'IT', 'NL', 'LU')


def _monto(v, moneda, lang=None, pais=None):
    from money import decimales_moneda
    dec = decimales_moneda(moneda)
    txt = format(float(v or 0), ',.%df' % dec)
    pais = (pais or '').upper()
    if pais == 'CH':
        # Suiza: 1'234.50 en aleman, frances e italiano.
        return "%s %s" % (txt.replace(',', "'"), moneda)
    coma = lang in _SEP_COMA_DECIMAL or (lang == 'es' and pais in _PAISES_COMA_DECIMAL)
    if coma:
        mil = ' ' if lang == 'fr' else '.'
        txt = txt.replace(',', '\x00').replace('.', ',').replace('\x00', mil)
    return '%s %s' % (txt, moneda)


def html(fac, lang=None):
    """Representacion para imprimir o guardar como PDF (todos los idiomas, RTL en arabe)."""
    import idiomas
    lang = idiomas.normalizar(lang) or fac.get('idioma') or 'es'
    L = _textos(fac, lang)

    def e(v):
        return _html.escape(str(v if v not in (None, '') else '-'))
    em = fac.get('emisor') or {}
    titulo = L('factura') if fac['valida_fiscal'] else L('comprobante_no_fiscal')
    aviso = ''
    if not fac['valida_fiscal']:
        texto = L('aviso_e_obligatoria', pais=fac['pais'], sistema=fac.get('sistema_local') or '')
        aviso = '<div class="aviso">%s</div>' % e(texto)
    anulada = '<div class="anulada">%s</div>' % e(L('anulada')) if fac['estatus'] == 'ANULADA' else ''
    filas = ''.join('<tr><td>%s</td><td class="n">%s</td><td class="n">%s</td><td class="n">%s</td></tr>' % (
        e(_desc(c, L)), e(format(float(c['cantidad']), 'g')), e(_monto(c['precio_unitario'], fac['moneda'], lang, fac['pais'])),
        e(_monto(c['importe'], fac['moneda'], lang, fac['pais']))) for c in fac['conceptos'])
    imp = (L('impuesto', nombre=fac.get('impuesto_nombre') or '', tasa=format(fac['tasa'], 'g'))
           if fac['tasa'] else L('sin_impuesto'))
    return ('<!DOCTYPE html><html lang="%(lang)s" dir="%(dir)s"><head><meta charset="utf-8">'
            '<title>%(titulo)s %(folio)s</title><style>'
            'body{font-family:system-ui,"Noto Sans","Noto Sans Arabic","Noto Sans Devanagari","Noto Sans CJK JP",'
            'sans-serif;color:#111;max-width:820px;margin:24px auto;padding:0 16px}'
            'h1{font-size:22px;margin:0}table{width:100%%;border-collapse:collapse;margin:16px 0}'
            'th,td{border-bottom:1px solid #ddd;padding:6px;text-align:start}td.n,th.n{text-align:end}'
            '.cab{display:flex;justify-content:space-between;gap:24px;flex-wrap:wrap}.box{flex:1;min-width:240px}'
            '.aviso{border:2px solid #b45309;background:#fffbeb;padding:10px;margin:12px 0}'
            '.anulada{color:#b91c1c;font-size:28px;font-weight:700;border:3px solid #b91c1c;display:inline-block;'
            'padding:4px 12px;margin:8px 0}.tot td{font-weight:700}'
            '@media print{.noprint{display:none}}</style></head><body>'
            '<button class="noprint" onclick="window.print()">%(imprimir)s</button>'
            '<div class="cab"><div><h1>%(titulo)s</h1><div>%(l_numero)s: <b>%(folio)s</b></div>'
            '<div>%(l_fecha)s: %(fecha)s</div><div>%(l_moneda)s: %(moneda)s</div></div></div>%(anulada)s%(aviso)s'
            '<div class="cab"><div class="box"><h3>%(l_emisor)s</h3><div><b>%(em_nombre)s</b></div>'
            '<div>%(em_etq)s: %(em_fiscal)s</div><div style="white-space:pre-line">%(em_dir)s</div>'
            '<div>%(em_pais)s</div></div>'
            '<div class="box"><h3>%(l_receptor)s</h3><div><b>%(rc_nombre)s</b></div>'
            '<div>%(l_num_fiscal)s: %(rc_fiscal)s</div><div style="white-space:pre-line">%(rc_dir)s</div>'
            '<div>%(rc_email)s</div></div></div>'
            '<table><thead><tr><th>%(l_desc)s</th><th class="n">%(l_cant)s</th><th class="n">%(l_precio)s</th>'
            '<th class="n">%(l_importe)s</th></tr></thead><tbody>%(filas)s</tbody></table>'
            '<table><tr><td>%(l_subtotal)s</td><td class="n">%(subtotal)s</td></tr>'
            '<tr><td>%(imp)s</td><td class="n">%(impuesto)s</td></tr>'
            '<tr class="tot"><td>%(l_total)s</td><td class="n">%(total)s</td></tr></table>'
            '</body></html>') % {
        'lang': e(lang), 'dir': idiomas.direccion(lang), 'titulo': e(titulo), 'folio': e(fac['folio']),
        'imprimir': e(L('imprimir')), 'l_numero': e(L('numero')), 'l_fecha': e(L('fecha')),
        'fecha': e(fac['fecha']), 'l_moneda': e(L('moneda')), 'moneda': e(fac['moneda']), 'anulada': anulada,
        'aviso': aviso, 'l_emisor': e(L('emisor')), 'em_nombre': e(em.get('nombre')),
        'em_etq': e(em.get('etiqueta_fiscal') or L('num_fiscal')), 'em_fiscal': e(em.get('numero_fiscal')),
        'em_dir': e(em.get('direccion')), 'em_pais': e(fac['pais']), 'l_receptor': e(L('receptor')),
        'rc_nombre': e(fac['receptor']['nombre']), 'l_num_fiscal': e(L('num_fiscal')),
        'rc_fiscal': e(fac['receptor'].get('numero_fiscal')), 'rc_dir': e(fac['receptor'].get('direccion')),
        'rc_email': e(fac['receptor'].get('email')), 'l_desc': e(L('descripcion')), 'l_cant': e(L('cantidad')),
        'l_precio': e(L('precio')), 'l_importe': e(L('importe')), 'filas': filas, 'l_subtotal': e(L('subtotal')),
        'subtotal': e(_monto(fac['subtotal'], fac['moneda'], lang, fac['pais'])), 'imp': e(imp),
        'impuesto': e(_monto(fac['impuesto'], fac['moneda'], lang, fac['pais'])), 'l_total': e(L('total')),
        'total': e(_monto(fac['total'], fac['moneda'], lang, fac['pais'])),
    }


# Fuentes CID que trae reportlab para chino, japones y coreano. Arabe e hindi
# necesitan dar forma a las letras (shaping), que reportlab no hace: para esos
# dos idiomas el PDF se obtiene imprimiendo la representacion HTML.
_CID = {'ja': 'HeiseiKakuGo-W5', 'zh': 'MSung-Light', 'ko': 'HYGothic-Medium'}
PDF_SIN_SOPORTE = ('ar', 'hi')


def pdf(fac, lang=None):
    """PDF de la factura (reportlab). None para arabe/hindi (usar html())."""
    import io
    import idiomas
    lang = idiomas.normalizar(lang) or fac.get('idioma') or 'es'
    if lang in PDF_SIN_SOPORTE:
        return None
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    fuente, negrita = 'Helvetica', 'Helvetica-Bold'
    if lang in _CID:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        pdfmetrics.registerFont(UnicodeCIDFont(_CID[lang]))
        fuente = negrita = _CID[lang]
    L = _textos(fac, lang)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ancho, alto = A4
    y = alto - 50

    def linea(txt, x=40, tam=10, bold=False):
        nonlocal y
        c.setFont(negrita if bold else fuente, tam)
        c.drawString(x, y, str(txt)[:110])
        y -= tam + 5
    em = fac.get('emisor') or {}
    linea(L('factura') if fac['valida_fiscal'] else L('comprobante_no_fiscal'), tam=16, bold=True)
    linea('%s: %s    %s: %s    %s: %s' % (L('numero'), fac['folio'], L('fecha'), fac['fecha'], L('moneda'),
                                          fac['moneda']))
    if fac['estatus'] == 'ANULADA':
        linea(L('anulada'), tam=14, bold=True)
    if not fac['valida_fiscal']:
        aviso = L('aviso_e_obligatoria', pais=fac['pais'], sistema=fac.get('sistema_local') or '')
        for i in range(0, len(aviso), 100):
            linea(aviso[i:i + 100], tam=8)
    y -= 6
    linea(L('emisor'), bold=True)
    linea(em.get('nombre') or '-')
    linea('%s: %s' % (em.get('etiqueta_fiscal') or L('num_fiscal'), em.get('numero_fiscal') or '-'))
    for parte in str(em.get('direccion') or '').split('\n'):
        if parte.strip():
            linea(parte)
    y -= 6
    linea(L('receptor'), bold=True)
    linea(fac['receptor']['nombre'])
    linea('%s: %s' % (L('num_fiscal'), fac['receptor'].get('numero_fiscal') or '-'))
    for parte in str(fac['receptor'].get('direccion') or '').split('\n'):
        if parte.strip():
            linea(parte)
    y -= 10
    c.setFont(negrita, 9)
    c.drawString(40, y, L('descripcion'))
    c.drawRightString(360, y, L('cantidad'))
    c.drawRightString(460, y, L('precio'))
    c.drawRightString(555, y, L('importe'))
    y -= 16
    c.setFont(fuente, 9)
    for con in fac['conceptos']:
        c.drawString(40, y, _desc(con, L)[:55])
        c.drawRightString(360, y, format(float(con['cantidad']), 'g'))
        c.drawRightString(460, y, _monto(con['precio_unitario'], fac['moneda'], lang, fac['pais']))
        c.drawRightString(555, y, _monto(con['importe'], fac['moneda'], lang, fac['pais']))
        y -= 14
        if y < 80:
            c.showPage()
            y = alto - 50
            c.setFont(fuente, 9)
    y -= 8
    imp = (L('impuesto', nombre=fac.get('impuesto_nombre') or '', tasa=format(fac['tasa'], 'g'))
           if fac['tasa'] else L('sin_impuesto'))
    for etq, val, bold in ((L('subtotal'), fac['subtotal'], False), (imp, fac['impuesto'], False),
                           (L('total'), fac['total'], True)):
        c.setFont(negrita if bold else fuente, 10)
        c.drawString(360, y, etq)
        c.drawRightString(555, y, _monto(val, fac['moneda'], lang, fac['pais']))
        y -= 15
    c.showPage()
    c.save()
    return buf.getvalue()
