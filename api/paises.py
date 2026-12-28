# -*- coding: utf-8 -*-
"""
LAST MILE DELIVERY - Pais de cada empresa (lanzamiento mundial).

Hasta dic-2026 todo el producto suponia Mexico: precios y cobro en MXN, OXXO y
SPEI, CFDI y Carta Porte, RFC obligatorio, la fecha del negocio con la hora del
centro de Mexico, telefonos +52 y la geocodificacion con ", Mexico" pegado.

Ahora la empresa elige su pais en el alta (EMPRESAS.EMP_PAIS) y de ahi salen:
  - moneda de operacion (cobro contra entrega, tarifas, liquidaciones, facturas),
  - moneda en la que se le cobra el plan (la local si hay precio en esa moneda;
    si no, dolares) y los metodos de pago locales de Stripe / Mercado Pago,
  - zona horaria de la empresa (su "hoy" de negocio; ver fechas.py),
  - unidades de distancia (km / mi),
  - lada para pasar telefonos a E.164, formato de codigo postal y de direccion,
  - el numero fiscal que se le pide (RFC, NIF, VAT, EIN, GSTIN, ABN...),
  - impuesto al consumo por defecto para la factura generica,
  - si la factura electronica entre empresas es obligatoria (y por cual sistema),
  - la region legal (aviso de privacidad, consentimiento de cookies).

Las empresas existentes (EMP_PAIS vacio) son de Mexico y siguen igual.

Los nombres de los paises NO se traducen aqui: el navegador los muestra en el
idioma de la pantalla con Intl.DisplayNames (fuente oficial CLDR), y el servidor
usa el codigo ISO cuando no hay pantalla.
"""
import re

POR_DEFECTO = 'MX'

# Regiones legales (ver web/legal-region.html y la tabla del reporte).
REGIONES_CONSENTIMIENTO_COOKIES = ('eu', 'uk', 'ch', 'br')


def _p(moneda, zonas, prefijo, idioma, region, fiscal, impuesto, tasa, cp=None, unidades='km',
       factura_e=None, direccion='cp_ciudad', mp=False, fiscal_re=None, aviso_fiscal=None):
    return {
        'moneda': moneda, 'zonas': list(zonas), 'prefijo': prefijo, 'idioma': idioma,
        'region_legal': region, 'fiscal': fiscal, 'fiscal_re': fiscal_re, 'impuesto': impuesto,
        'tasa': tasa, 'cp_re': cp, 'unidades': unidades, 'factura_electronica': factura_e,
        'formato_direccion': direccion, 'mercado_pago': mp, 'aviso_fiscal': aviso_fiscal,
    }


_CP5 = r'^\d{5}$'
_CP4 = r'^\d{4}$'
_EU_TZ = 'Europe/'

# Tasas: la estandar vigente en dic-2026. Son valores INICIALES; cada empresa
# puede ajustar la suya (EMP_TASA_IMPUESTO) y el dueno debe confirmarlas.
PAISES = {
    # ------------------------------------------------------------ espanol
    'MX': _p('MXN', ['America/Mexico_City', 'America/Tijuana', 'America/Hermosillo', 'America/Cancun',
                     'America/Chihuahua', 'America/Mazatlan', 'America/Monterrey'],
             '52', 'es', 'mx', 'RFC', 'IVA', 16, _CP5, factura_e='CFDI 4.0 (SAT)', direccion='mx', mp=True,
             fiscal_re=r'^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$'),
    'ES': _p('EUR', ['Europe/Madrid', 'Atlantic/Canary'], '34', 'es', 'eu', 'NIF', 'IVA', 21, _CP5,
             factura_e='VeriFactu / TicketBAI / factura electrónica B2B (AEAT)',
             fiscal_re=r'^(ES)?[A-Z0-9]\d{7}[A-Z0-9]$'),
    'CO': _p('COP', ['America/Bogota'], '57', 'es', 'co', 'NIT', 'IVA', 19, r'^\d{6}$',
             factura_e='Factura electrónica DIAN', mp=True, fiscal_re=r'^\d{8,10}-?\d?$'),
    'AR': _p('ARS', ['America/Argentina/Buenos_Aires', 'America/Argentina/Cordoba',
                     'America/Argentina/Mendoza'], '54', 'es', 'ar', 'CUIT', 'IVA', 21, r'^([A-Z]\d{4}[A-Z]{3}|\d{4})$',
             factura_e='Factura electrónica ARCA (ex AFIP)', mp=True, fiscal_re=r'^\d{2}-?\d{8}-?\d$'),
    'CL': _p('CLP', ['America/Santiago', 'America/Punta_Arenas', 'Pacific/Easter'], '56', 'es', 'cl', 'RUT',
             'IVA', 19, r'^\d{7}$', factura_e='DTE del SII', mp=True, fiscal_re=r'^\d{7,8}-?[\dK]$'),
    'PE': _p('PEN', ['America/Lima'], '51', 'es', 'pe', 'RUC', 'IGV', 18, r'^\d{5}$',
             factura_e='Comprobante electrónico SUNAT', mp=True, fiscal_re=r'^\d{11}$'),
    'UY': _p('UYU', ['America/Montevideo'], '598', 'es', 'uy', 'RUT', 'IVA', 22, r'^\d{5}$',
             factura_e='CFE de la DGI', mp=True, fiscal_re=r'^\d{12}$'),
    'EC': _p('USD', ['America/Guayaquil', 'Pacific/Galapagos'], '593', 'es', 'ec', 'RUC', 'IVA', 15, r'^\d{6}$',
             factura_e='Comprobante electrónico del SRI', fiscal_re=r'^\d{13}$'),
    'GT': _p('GTQ', ['America/Guatemala'], '502', 'es', 'latam', 'NIT', 'IVA', 12, r'^\d{5}$',
             factura_e='FEL de la SAT'),
    'CR': _p('CRC', ['America/Costa_Rica'], '506', 'es', 'latam', 'Cédula jurídica', 'IVA', 13, r'^\d{5}$',
             factura_e='Factura electrónica de Hacienda'),
    'PA': _p('USD', ['America/Panama'], '507', 'es', 'latam', 'RUC', 'ITBMS', 7, None,
             factura_e='Factura electrónica de la DGI'),
    'DO': _p('DOP', ['America/Santo_Domingo'], '1', 'es', 'latam', 'RNC', 'ITBIS', 18, r'^\d{5}$',
             factura_e='e-CF de la DGII'),
    'BO': _p('BOB', ['America/La_Paz'], '591', 'es', 'latam', 'NIT', 'IVA', 13, None,
             factura_e='SIAT (Impuestos Nacionales)'),
    'PY': _p('PYG', ['America/Asuncion'], '595', 'es', 'latam', 'RUC', 'IVA', 10, r'^\d{6}$',
             factura_e='SIFEN de la DNIT'),
    'SV': _p('USD', ['America/El_Salvador'], '503', 'es', 'latam', 'NIT', 'IVA', 13, None,
             factura_e='DTE del Ministerio de Hacienda'),
    'HN': _p('HNL', ['America/Tegucigalpa'], '504', 'es', 'latam', 'RTN', 'ISV', 15, r'^\d{5}$'),
    'PR': _p('USD', ['America/Puerto_Rico'], '1', 'es', 'us', 'EIN', 'IVU', 11.5, r'^\d{5}(-\d{4})?$',
             direccion='ciudad_estado_cp', fiscal_re=r'^\d{2}-?\d{7}$'),
    # ------------------------------------------------------------ ingles
    'US': _p('USD', ['America/New_York', 'America/Chicago', 'America/Denver', 'America/Phoenix',
                     'America/Los_Angeles', 'America/Anchorage', 'Pacific/Honolulu'],
             '1', 'en', 'us', 'EIN', 'Sales tax', 0, r'^\d{5}(-\d{4})?$', unidades='mi',
             direccion='ciudad_estado_cp', fiscal_re=r'^\d{2}-?\d{7}$',
             aviso_fiscal=True),
    'CA': _p('CAD', ['America/Toronto', 'America/Vancouver', 'America/Edmonton', 'America/Winnipeg',
                     'America/Regina', 'America/Halifax', 'America/St_Johns'],
             '1', 'en', 'ca', 'BN', 'GST', 5, r'^[A-Z]\d[A-Z] ?\d[A-Z]\d$', direccion='ciudad_estado_cp',
             fiscal_re=r'^\d{9}(RT\d{4})?$',
             aviso_fiscal=True),
    'GB': _p('GBP', ['Europe/London'], '44', 'en', 'uk', 'VAT', 'VAT', 20,
             r'^[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}$', unidades='mi', direccion='ciudad_cp',
             fiscal_re=r'^(GB)?(\d{9}|\d{12}|GD\d{3}|HA\d{3})$'),
    'IE': _p('EUR', ['Europe/Dublin'], '353', 'en', 'eu', 'VAT', 'VAT', 23, r'^[A-Z]\d{2} ?[A-Z\d]{4}$',
             direccion='ciudad_cp', fiscal_re=r'^(IE)?\d{7}[A-W][A-I]?$'),
    'AU': _p('AUD', ['Australia/Sydney', 'Australia/Melbourne', 'Australia/Brisbane', 'Australia/Adelaide',
                     'Australia/Perth', 'Australia/Darwin', 'Australia/Hobart'],
             '61', 'en', 'au', 'ABN', 'GST', 10, _CP4, direccion='ciudad_estado_cp',
             fiscal_re=r'^\d{11}$'),
    'NZ': _p('NZD', ['Pacific/Auckland'], '64', 'en', 'nz', 'GST', 'GST', 15, _CP4, direccion='ciudad_cp'),
    'IN': _p('INR', ['Asia/Kolkata'], '91', 'hi', 'in', 'GSTIN', 'GST', 18, r'^\d{6}$',
             factura_e='e-Invoice GST (IRP)', direccion='ciudad_cp',
             fiscal_re=r'^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$'),
    'SG': _p('SGD', ['Asia/Singapore'], '65', 'en', 'sg', 'GST/UEN', 'GST', 9, r'^\d{6}$', direccion='ciudad_cp',
             fiscal_re=r'^[0-9A-Z]{9,10}$'),
    # ------------------------------------------------------------ portugues
    'BR': _p('BRL', ['America/Sao_Paulo', 'America/Manaus', 'America/Fortaleza', 'America/Recife',
                     'America/Belem', 'America/Cuiaba', 'America/Porto_Velho', 'America/Rio_Branco',
                     'America/Noronha'],
             '55', 'pt', 'br', 'CNPJ', 'ISS', 5, r'^\d{5}-?\d{3}$', factura_e='NF-e / NFS-e / CT-e (SEFAZ)',
             mp=True, fiscal_re=r'^\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}$',
             aviso_fiscal=True),
    'PT': _p('EUR', ['Europe/Lisbon', 'Atlantic/Azores', 'Atlantic/Madeira'], '351', 'pt', 'eu', 'NIF', 'IVA',
             23, r'^\d{4}-\d{3}$', factura_e='Software de faturação certificado (AT, ATCUD/SAF-T)',
             fiscal_re=r'^(PT)?\d{9}$'),
    # ------------------------------------------------------------ frances
    'FR': _p('EUR', ['Europe/Paris'], '33', 'fr', 'eu', 'TVA', 'TVA', 20, _CP5,
             factura_e='Facturation électronique (PDP / PPF)', fiscal_re=r'^(FR)?[0-9A-Z]{2}\d{9}$'),
    'BE': _p('EUR', ['Europe/Brussels'], '32', 'fr', 'eu', 'TVA/BTW', 'TVA', 21, _CP4,
             factura_e='Peppol B2B (SPF Finances)', fiscal_re=r'^(BE)?[01]\d{9}$'),
    'CH': _p('CHF', ['Europe/Zurich'], '41', 'de', 'ch', 'UID/MWST', 'MWST', 8.1, _CP4,
             fiscal_re=r'^CHE-?\d{3}\.?\d{3}\.?\d{3}( ?(MWST|TVA|IVA))?$'),
    'LU': _p('EUR', ['Europe/Luxembourg'], '352', 'fr', 'eu', 'TVA', 'TVA', 17, r'^(L-)?\d{4}$',
             fiscal_re=r'^(LU)?\d{8}$'),
    # ------------------------------------------------------------ aleman
    'DE': _p('EUR', ['Europe/Berlin'], '49', 'de', 'eu', 'USt-IdNr.', 'MwSt.', 19, _CP5,
             fiscal_re=r'^(DE)?\d{9}$',
             aviso_fiscal=True),
    'AT': _p('EUR', ['Europe/Vienna'], '43', 'de', 'eu', 'UID', 'USt.', 20, _CP4,
             fiscal_re=r'^(ATU|U)\d{8}$'),
    # ------------------------------------------------------------ italiano / neerlandes
    'IT': _p('EUR', ['Europe/Rome'], '39', 'it', 'eu', 'Partita IVA', 'IVA', 22, _CP5,
             factura_e='Fatturazione elettronica SdI (FatturaPA)', fiscal_re=r'^(IT)?\d{11}$'),
    'NL': _p('EUR', ['Europe/Amsterdam'], '31', 'nl', 'eu', 'BTW', 'BTW', 21, r'^\d{4} ?[A-Z]{2}$',
             fiscal_re=r'^(NL)?\d{9}B\d{2}$'),
    # ------------------------------------------------------------ asia
    'JP': _p('JPY', ['Asia/Tokyo'], '81', 'ja', 'jp', '登録番号 (T)', '消費税', 10, r'^\d{3}-?\d{4}$',
             direccion='jp', fiscal_re=r'^T?\d{13}$'),
    'KR': _p('KRW', ['Asia/Seoul'], '82', 'ko', 'kr', '사업자등록번호', 'VAT', 10, r'^\d{5}$',
             factura_e='전자세금계산서 (NTS)', direccion='kr', fiscal_re=r'^\d{3}-?\d{2}-?\d{5}$'),
    'TW': _p('TWD', ['Asia/Taipei'], '886', 'zh', 'tw', '統一編號', '營業稅', 5, r'^\d{3}(\d{2,3})?$',
             factura_e='電子發票 (e-GUI)', direccion='jp', fiscal_re=r'^\d{8}$'),
    'HK': _p('HKD', ['Asia/Hong_Kong'], '852', 'zh', 'hk', 'BR', 'Tax', 0, None, direccion='ciudad_cp',
             fiscal_re=r'^\d{8}(-\d{3}-\d{2}-\d{2}-\d)?$'),
    # ------------------------------------------------------------ arabe
    'SA': _p('SAR', ['Asia/Riyadh'], '966', 'ar', 'sa', 'VAT', 'VAT', 15, r'^\d{5}(-\d{4})?$',
             factura_e='Fatoora (ZATCA)', fiscal_re=r'^3\d{13}3$'),
    'AE': _p('AED', ['Asia/Dubai'], '971', 'ar', 'ae', 'TRN', 'VAT', 5, None,
             factura_e='E-invoicing UAE (FTA, por fases desde 2026)', fiscal_re=r'^\d{15}$'),
    'EG': _p('EGP', ['Africa/Cairo'], '20', 'ar', 'eg', 'Tax ID', 'VAT', 14, r'^\d{5}$',
             factura_e='E-Invoice ETA', fiscal_re=r'^\d{9}$'),
    'QA': _p('QAR', ['Asia/Qatar'], '974', 'ar', 'qa', 'Tax ID', 'VAT', 0, None),
    'KW': _p('KWD', ['Asia/Kuwait'], '965', 'ar', 'kw', 'Tax ID', 'VAT', 0, r'^\d{5}$'),
}

# ISO 3166 alfa-3 (el CFDI de exportacion pide ResidenciaFiscal en alfa-3).
ISO3 = {
    'MX': 'MEX', 'ES': 'ESP', 'CO': 'COL', 'AR': 'ARG', 'CL': 'CHL', 'PE': 'PER', 'UY': 'URY', 'EC': 'ECU',
    'GT': 'GTM', 'CR': 'CRI', 'PA': 'PAN', 'DO': 'DOM', 'BO': 'BOL', 'PY': 'PRY', 'SV': 'SLV', 'HN': 'HND',
    'PR': 'PRI', 'US': 'USA', 'CA': 'CAN', 'GB': 'GBR', 'IE': 'IRL', 'AU': 'AUS', 'NZ': 'NZL', 'IN': 'IND',
    'SG': 'SGP', 'BR': 'BRA', 'PT': 'PRT', 'FR': 'FRA', 'BE': 'BEL', 'CH': 'CHE', 'LU': 'LUX', 'DE': 'DEU',
    'AT': 'AUT', 'IT': 'ITA', 'NL': 'NLD', 'JP': 'JPN', 'KR': 'KOR', 'TW': 'TWN', 'HK': 'HKG', 'SA': 'SAU',
    'AE': 'ARE', 'EG': 'EGY', 'QA': 'QAT', 'KW': 'KWT',
}

# Agrupados para la lista del alta (cada idioma ve primero los suyos).
PAISES_POR_IDIOMA = {
    'es': ['MX', 'ES', 'CO', 'AR', 'CL', 'PE', 'UY', 'EC', 'GT', 'CR', 'PA', 'DO', 'BO', 'PY', 'SV', 'HN', 'PR'],
    'en': ['US', 'CA', 'GB', 'IE', 'AU', 'NZ', 'IN', 'SG'],
    'pt': ['BR', 'PT'],
    'fr': ['FR', 'BE', 'CH', 'LU', 'CA'],
    'de': ['DE', 'AT', 'CH'],
    'it': ['IT', 'CH'],
    'nl': ['NL', 'BE'],
    'ja': ['JP'],
    'ko': ['KR'],
    'zh': ['TW', 'SG', 'HK'],
    'ar': ['SA', 'AE', 'EG', 'QA', 'KW'],
    'hi': ['IN'],
}


def normalizar(codigo):
    """'mx' -> 'MX'. None si no es un pais soportado."""
    c = str(codigo or '').strip().upper()
    return c if c in PAISES else None


def datos(codigo):
    return PAISES.get(normalizar(codigo) or POR_DEFECTO)


def es_mexico(codigo):
    return (normalizar(codigo) or POR_DEFECTO) == 'MX'


def zona_valida(pais, zona):
    """La zona pedida si pertenece al pais; si no, la principal del pais."""
    d = datos(pais)
    z = str(zona or '').strip()
    return z if z in d['zonas'] else d['zonas'][0]


def unidades_validas(pais, unidades):
    u = str(unidades or '').strip().lower()
    return u if u in ('km', 'mi') else datos(pais)['unidades']


# ---------------------------------------------------------------- columnas
COLUMNAS = (
    ('EMPRESAS', 'EMP_PAIS', 'TEXT'),
    ('EMPRESAS', 'EMP_ZONA_HORARIA', 'TEXT'),
    ('EMPRESAS', 'EMP_MONEDA', 'TEXT'),
    ('EMPRESAS', 'EMP_UNIDADES', 'TEXT'),
    ('EMPRESAS', 'EMP_TASA_IMPUESTO', 'REAL'),
    # Liquidaciones de efectivo en la moneda de la empresa.
    ('DRIVER_SETTLEMENTS', 'SETTLE_MONEDA', 'TEXT'),
)


def ensure_columnas():
    """Columnas de pais en EMPRESAS (PostgreSQL y SQLite). Idempotente.
    Las filas existentes quedan con EMP_PAIS vacio = Mexico."""
    from db import USE_POSTGRES, execute
    if USE_POSTGRES:
        from db import run_setup_sql
        run_setup_sql(['ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s %s' % c for c in COLUMNAS])
        return
    for tabla, col, tipo in COLUMNAS:
        try:
            execute('ALTER TABLE %s ADD COLUMN %s %s' % (tabla, col, tipo))
        except Exception:
            pass


# ---------------------------------------------------------------- empresa
_cache = {}


def invalidar(emp_id=None):
    if emp_id is None:
        _cache.clear()
    else:
        _cache.pop(int(emp_id), None)


def config_empresa(emp_id):
    """Configuracion regional de una empresa. Sin empresa o sin dato: Mexico."""
    try:
        emp_id = int(emp_id) if emp_id else None
    except (TypeError, ValueError):
        emp_id = None
    if emp_id and emp_id in _cache:
        return dict(_cache[emp_id])
    fila = {}
    if emp_id:
        try:
            from db import query
            rows = query("SELECT EMP_PAIS, EMP_ZONA_HORARIA, EMP_MONEDA, EMP_UNIDADES, EMP_TASA_IMPUESTO "
                         "FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
            fila = rows[0] if rows else {}
        except Exception:
            fila = {}
    pais = normalizar(fila.get('EMP_PAIS')) or POR_DEFECTO
    d = PAISES[pais]
    tasa = fila.get('EMP_TASA_IMPUESTO')
    try:
        tasa = float(tasa) if tasa is not None and str(tasa) != '' else float(d['tasa'])
    except (TypeError, ValueError):
        tasa = float(d['tasa'])
    cfg = {
        'pais': pais,
        'moneda': (str(fila.get('EMP_MONEDA') or '').upper() or d['moneda']),
        'zona_horaria': zona_valida(pais, fila.get('EMP_ZONA_HORARIA')),
        # Sin zona guardada, una empresa de Mexico sigue con la zona global del
        # negocio (TZ_NEGOCIO o la del centro), exactamente como antes.
        'zona_explicita': str(fila.get('EMP_ZONA_HORARIA') or '').strip() in d['zonas'],
        'unidades': unidades_validas(pais, fila.get('EMP_UNIDADES')),
        'prefijo': d['prefijo'],
        'idioma_sugerido': d['idioma'],
        'region_legal': d['region_legal'],
        'etiqueta_fiscal': d['fiscal'],
        'impuesto': d['impuesto'],
        'tasa_impuesto': tasa,
        'factura_electronica': d['factura_electronica'],
        'mexico': pais == 'MX',
    }
    if emp_id:
        _cache[emp_id] = dict(cfg)
    return cfg


def pais_empresa(emp_id):
    return config_empresa(emp_id)['pais']


def moneda_empresa(emp_id):
    return config_empresa(emp_id)['moneda']


def zona_empresa(emp_id):
    return config_empresa(emp_id)['zona_horaria']


# ---------------------------------------------------------------- validaciones
def normalizar_fiscal(valor):
    return re.sub(r'[\s.]', '', str(valor or '')).upper() if valor else ''


def validar_fiscal(pais, valor):
    """True si el numero fiscal tiene la forma del pais (o si el pais no tiene
    patron conocido). El RFC de Mexico se valida como antes (solo obligatorio)."""
    d = datos(pais)
    v = str(valor or '').strip().upper()
    if not v or not d.get('fiscal_re') or es_mexico(pais):
        return True
    return bool(re.match(d['fiscal_re'], v.replace(' ', '').replace('.', '')))


def validar_cp(pais, cp):
    d = datos(pais)
    c = str(cp or '').strip().upper()
    if not c:
        return True
    if d.get('cp_re'):
        return bool(re.match(d['cp_re'], c))
    return len(c) <= 12


def telefono_e164(tel, pais='MX'):
    """Telefono en E.164 con la lada del pais de la empresa (o None)."""
    from notification_service import normalizar_telefono
    return normalizar_telefono(tel, normalizar(pais) or POR_DEFECTO)


def formato_direccion(pais, calle='', ciudad='', estado='', cp='', colonia=''):
    """Direccion en el orden que se usa en cada pais (factura, etiquetas)."""
    fmt = datos(pais)['formato_direccion']
    partes = {
        'mx': [calle, colonia, ' '.join(x for x in (cp, ciudad) if x), estado],
        'ciudad_estado_cp': [calle, ' '.join(x for x in (ciudad + (',' if ciudad and estado else ''), estado, cp) if x)],
        'ciudad_cp': [calle, ciudad, estado, cp],
        'jp': [' '.join(x for x in ('〒' + cp if cp else '', estado, ciudad) if x), calle],
        'kr': [' '.join(x for x in (estado, ciudad, calle) if x), cp],
        'cp_ciudad': [calle, ' '.join(x for x in (cp, ciudad) if x), estado],
    }.get(fmt) or [calle, ciudad, estado, cp]
    return '\n'.join(p.strip() for p in partes if p and p.strip())


def resumen_publico(codigo):
    """Lo que el alta y la landing necesitan saber de un pais (sin precios)."""
    c = normalizar(codigo) or POR_DEFECTO
    d = PAISES[c]
    return {
        'codigo': c, 'moneda': d['moneda'], 'zonas': d['zonas'], 'prefijo': d['prefijo'],
        'idioma': d['idioma'], 'unidades': d['unidades'], 'etiqueta_fiscal': d['fiscal'],
        'fiscal_obligatorio': c == 'MX', 'impuesto': d['impuesto'], 'tasa_impuesto': d['tasa'],
        'cp_patron': d['cp_re'], 'region_legal': d['region_legal'],
        'consentimiento_cookies': d['region_legal'] in REGIONES_CONSENTIMIENTO_COOKIES,
        'factura_electronica': d['factura_electronica'], 'mercado_pago': d['mercado_pago'],
        'aviso_fiscal': bool(d['aviso_fiscal']), 'mexico': c == 'MX',
    }


def tel_empresa(emp_id, tel):
    """Telefono capturado en el panel o la app para la empresa emp_id.

    En Mexico se guarda tal cual (como siempre). Fuera de Mexico se guarda en
    E.164 con la lada del pais de la empresa: asi WhatsApp/SMS y los enlaces
    wa.me no suponen +52 para un numero nacional de otro pais."""
    if not tel:
        return tel
    try:
        pais = pais_empresa(emp_id)
    except Exception:
        return tel
    if pais == 'MX':
        return tel
    return telefono_e164(tel, pais) or tel
