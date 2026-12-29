# -*- coding: utf-8 -*-
"""Datos de prueba de la plataforma (solo superadmin).

Para probar el ciclo completo (empresa, chofer, entrega, destinatario) en los
12 idiomas sin tocar clientes reales, el superadmin crea desde el panel SaaS
una empresa de prueba por idioma/pais, lista para operar:

- con su idioma, pais, moneda, zona horaria y unidades,
- verificada (no depende del correo) y en plan de prueba activo,
- con una zona y su tarifa en la moneda local,
- en Mexico, con datos fiscales de emisor de prueba (RFC de pruebas del SAT) para
  probar el CFDI completo (sale en modo PRUEBA, sin PAC),
- con usuarios admin, operador, chofer (con vehiculo) y cliente.

Las contrasenas se generan al azar, se guardan SOLO como hash y se devuelven
una vez para mostrarlas en pantalla (y descargarlas en CSV). Volver a crear
los datos es idempotente: no duplica empresas ni usuarios, y entrega
contrasenas nuevas (las anteriores dejan de servir).

Una empresa de prueba (EMPRESAS.EMP_ES_PRUEBA = 'S'):
- no cobra: su checkout es simulado (o va al modo de prueba de la pasarela si
  la plataforma tiene llaves de prueba) y portal y cobros automaticos quedan cerrados,
- no cuenta en las metricas ni en los ingresos del panel SaaS,
- no manda correos, SMS, WhatsApp ni push a nadie: cada aviso se registra en
  la bitacora como SIMULADO (ver `simular_aviso`),
- se borra por completo con "Borrar datos de prueba".

Los correos de sus usuarios usan el dominio reservado .invalid (RFC 2606):
nunca existen, asi que un aviso que se escapara no le llega a nadie.
"""
import contextlib
import contextvars
import logging
import os
import secrets
import string
import time
from datetime import timedelta

from db import query, execute, USE_POSTGRES

logger = logging.getLogger(__name__)

DOMINIO = 'prueba.invalid'
RFC_PREFIJO = 'PRUEBA-'
ESTADO_SIMULADO = 'SIMULADO'
DIAS_PRUEBA = 365
PLAN = 'PRO'

# (pais, idioma, ciudad, cp, lat, lng, direccion)
EMPRESAS = (
    ('MX', 'es', 'Ciudad de México', '06600', 19.4326, -99.1332, 'Av. Paseo de la Reforma 222'),
    ('US', 'en', 'New York', '10001', 40.7506, -73.9972, '350 5th Ave'),
    ('BR', 'pt', 'São Paulo', '01310-100', -23.5614, -46.6559, 'Av. Paulista 1000'),
    ('FR', 'fr', 'Paris', '75001', 48.8606, 2.3376, '1 Rue de Rivoli'),
    ('DE', 'de', 'Berlin', '10117', 52.5163, 13.3777, 'Unter den Linden 1'),
    ('TW', 'zh', '臺北市', '110', 25.0330, 121.5654, '信義路五段7號'),
    ('JP', 'ja', '東京都', '100-0005', 35.6812, 139.7671, '千代田区丸の内1-1'),
    ('KR', 'ko', '서울특별시', '04524', 37.5665, 126.9780, '중구 세종대로 110'),
    ('AE', 'ar', 'دبي', '', 25.1972, 55.2744, 'شارع الشيخ محمد بن راشد'),
    ('IN', 'hi', 'नई दिल्ली', '110001', 28.6315, 77.2167, 'कनॉट प्लेस'),
    ('IT', 'it', 'Roma', '00186', 41.8986, 12.4769, 'Via del Corso 1'),
    ('NL', 'nl', 'Amsterdam', '1012 JS', 52.3731, 4.8926, 'Dam 1'),
)

ROLES = ('admin', 'operacion', 'chofer', 'cliente')

# Textos de los datos (son DATOS de la empresa de prueba, no de la interfaz):
# nombre de la empresa, de la zona y de cada persona, en el idioma de esa empresa.
_NOMBRES = {
    'es': ('Empresa de prueba', 'Zona de prueba', ('Admin de prueba', 'Operador de prueba', 'Chofer de prueba',
                                                   'Cliente de prueba')),
    'en': ('Test company', 'Test zone', ('Test admin', 'Test operator', 'Test driver', 'Test customer')),
    'pt': ('Empresa de teste', 'Zona de teste', ('Admin de teste', 'Operador de teste', 'Motorista de teste',
                                                 'Cliente de teste')),
    'fr': ('Entreprise de test', 'Zone de test', ('Admin de test', 'Opérateur de test', 'Chauffeur de test',
                                                  'Client de test')),
    'de': ('Testunternehmen', 'Testzone', ('Test-Admin', 'Test-Disponent', 'Test-Fahrer', 'Testkunde')),
    'zh': ('測試公司', '測試區域', ('測試管理員', '測試調度員', '測試司機', '測試客戶')),
    'ja': ('テスト会社', 'テストエリア', ('テスト管理者', 'テスト配車担当', 'テストドライバー', 'テスト顧客')),
    'ko': ('테스트 회사', '테스트 구역', ('테스트 관리자', '테스트 운영자', '테스트 기사', '테스트 고객')),
    'ar': ('شركة تجريبية', 'منطقة تجريبية', ('مدير تجريبي', 'مشغّل تجريبي', 'سائق تجريبي', 'عميل تجريبي')),
    'hi': ('परीक्षण कंपनी', 'परीक्षण क्षेत्र',
           ('परीक्षण एडमिन', 'परीक्षण ऑपरेटर', 'परीक्षण ड्राइवर', 'परीक्षण ग्राहक')),
    'it': ('Azienda di prova', 'Zona di prova', ('Admin di prova', 'Operatore di prova', 'Autista di prova',
                                                 'Cliente di prova')),
    'nl': ('Testbedrijf', 'Testzone', ('Testbeheerder', 'Testplanner', 'Testchauffeur', 'Testklant')),
}

# Tarifa ESTANDAR de la zona en la moneda local: base, por kg, por km, minimo.
_TARIFAS = {
    'MXN': (120, 10, 5, 90), 'USD': (8, 0.5, 0.4, 6), 'BRL': (35, 3, 1.5, 25), 'EUR': (7, 0.5, 0.35, 5),
    'TWD': (220, 15, 8, 150), 'JPY': (1000, 80, 40, 700), 'KRW': (9000, 700, 350, 6000),
    'AED': (25, 2, 1.2, 18), 'INR': (300, 25, 12, 200),
}


# ---------------------------------------------------------------- esquema
def ensure_columnas():
    """EMPRESAS.EMP_ES_PRUEBA (PostgreSQL y SQLite). Idempotente."""
    sql = ("ALTER TABLE EMPRESAS ADD COLUMN IF NOT EXISTS EMP_ES_PRUEBA TEXT DEFAULT 'N'" if USE_POSTGRES
           else "ALTER TABLE EMPRESAS ADD COLUMN EMP_ES_PRUEBA TEXT DEFAULT 'N'")
    try:
        execute(sql)
    except Exception:
        pass


# Filtro SQL para metricas e ingresos del panel SaaS: deja fuera a las empresas de prueba.
SIN_PRUEBA = "EMP_ID NOT IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')"


def sin_prueba(alias=''):
    """El mismo filtro para una tabla con alias (p. ej. 'S.' -> S.EMP_ID ...)."""
    return "%sEMP_ID NOT IN (SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S')" % alias


# ---------------------------------------------------------------- consultas
_cache = {}
_CACHE_TTL = 30


def invalidar(emp_id=None):
    if emp_id is None:
        _cache.clear()
    else:
        try:
            _cache.pop(int(emp_id), None)
        except (TypeError, ValueError):
            pass


def es_prueba(emp_id):
    """True si la empresa es de prueba (cache corto)."""
    try:
        key = int(emp_id)
    except (TypeError, ValueError):
        return False
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        rows = query("SELECT EMP_ES_PRUEBA FROM EMPRESAS WHERE EMP_ID=?", [key])
        valor = bool(rows) and str(rows[0].get('EMP_ES_PRUEBA') or '').upper() == 'S'
    except Exception:
        valor = False
    _cache[key] = (time.time() + _CACHE_TTL, valor)
    return valor


def ids_prueba():
    try:
        return [r['EMP_ID'] for r in query("SELECT EMP_ID FROM EMPRESAS WHERE EMP_ES_PRUEBA='S' ORDER BY EMP_ID")]
    except Exception:
        return []


def checkout_real_permitido(provider):
    """Una empresa de prueba solo llega a la pasarela si esta esta en SU modo de
    prueba (Stripe sk_test_, Mercado Pago TEST-): ahi no se cobra dinero real.
    Con llaves de produccion su checkout es simulado."""
    provider = (provider or 'stripe').lower()
    if provider == 'stripe':
        return os.environ.get('STRIPE_SECRET_KEY', '').strip().startswith('sk_test_')
    if provider == 'mercadopago':
        tok = (os.environ.get('MP_ACCESS_TOKEN') or os.environ.get('MERCADOPAGO_ACCESS_TOKEN') or '').strip()
        return tok.startswith('TEST-')
    return False


def entrar_como_permitido(emp_id):
    """"Entrar como" solo en empresas de prueba, salvo SOPORTE_ENTRAR_COMO_TODAS=1."""
    if os.environ.get('SOPORTE_ENTRAR_COMO_TODAS', '').strip() == '1':
        return True
    return es_prueba(emp_id)


# ---------------------------------------------------------------- avisos simulados
_empresa_aviso = contextvars.ContextVar('lastmile_empresa_aviso', default=None)


@contextlib.contextmanager
def empresa_en_curso(emp_id):
    """Marca la empresa a la que pertenece lo que se envie dentro del bloque."""
    tok = _empresa_aviso.set(emp_id)
    try:
        yield
    finally:
        _empresa_aviso.reset(tok)


def _empresa_actual():
    emp = _empresa_aviso.get()
    if emp:
        return emp
    try:
        from flask import g, has_request_context
        if has_request_context():
            return getattr(g, 'emp_id', None)
    except Exception:
        pass
    return None


def _ocultar(destino):
    """Destino para la bitacora sin dejar el dato completo."""
    d = str(destino or '')
    if '@' in d:
        usuario, _, dominio = d.partition('@')
        return (usuario[:2] + '***@' + dominio) if usuario else '***@' + dominio
    if len(d) > 4:
        return '***' + d[-4:]
    return '***'


def _es_destino_de_prueba(destino):
    d = str(destino or '').strip().lower()
    return d.endswith('.invalid') or d.endswith('@' + DOMINIO)


def simular_aviso(canal, destino, detalle='', emp_id=None):
    """Si el aviso es de una empresa de prueba (o va a un correo .invalid), NO
    se envia: se registra en la bitacora como SIMULADO y se devuelve el
    resultado para la bitacora del envio. Si no, devuelve None y el envio sigue."""
    emp = emp_id or _empresa_actual()
    if isinstance(destino, (list, tuple)):
        destinos = list(destino)
    else:
        destinos = [destino]
    de_prueba = bool(emp) and es_prueba(emp)
    if not de_prueba and not (destinos and all(_es_destino_de_prueba(d) for d in destinos)):
        return None
    a_quien = ', '.join(_ocultar(d) for d in destinos[:5])
    texto = '%s a %s%s' % (canal, a_quien, (': ' + str(detalle)[:160]) if detalle else '')
    logger.info('[PRUEBA] aviso simulado (emp %s) %s', emp, texto)
    if emp:
        try:
            execute("INSERT INTO AUDIT_LOG (EMP_ID, AUD_USUARIO, AUD_ACCION, AUD_TABLA, AUD_DETALLE, AUD_IP) "
                    "VALUES (?, ?, ?, ?, ?, ?)", [emp, 'sistema', 'aviso_simulado', canal.upper(), texto[:500], '-'])
        except Exception:
            pass
    return {'success': True, 'status': ESTADO_SIMULADO, 'simulado': True, 'canal': canal}


# ---------------------------------------------------------------- crear
def _contrasena():
    """Contrasena fuerte al azar: 20 caracteres con mayuscula, minuscula, digito y simbolo."""
    alfabeto = string.ascii_letters + string.digits + '-_.!@#%'
    while True:
        pw = ''.join(secrets.choice(alfabeto) for _ in range(20))
        if (any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw)
                and any(c in '-_.!@#%' for c in pw)):
            return pw


def _uno(sql, params):
    rows = query(sql, params)
    return rows[0] if rows else None


def _insertar(sql, params, buscar_sql, buscar_params, col):
    from db import execute_returning
    nuevo = execute_returning(sql + ' RETURNING ' + col, params)
    if nuevo:
        return nuevo
    fila = _uno(buscar_sql, buscar_params)
    return fila[col] if fila else None


def _usuario_login(lang, rol):
    return 'prueba.%s.%s' % (lang, {'operacion': 'operador'}.get(rol, rol))


def _correo(lang, rol):
    return '%s.%s@%s' % ({'operacion': 'operador'}.get(rol, rol), lang, DOMINIO)


def _telefono(idx, rol_idx):
    # Numeros de ficcion: los avisos de una empresa de prueba nunca salen.
    return '5550%02d%02d' % (idx, rol_idx)


def _empresa(idx, pais, lang, ciudad, cp, direccion):
    import paises
    from saas_billing import get_plan
    datos = paises.PAISES[pais]
    rfc = RFC_PREFIJO + pais
    nombre_base = _NOMBRES[lang][0]
    nombre = '%s · Last-Mile (%s)' % (nombre_base, pais)
    plan = get_plan(PLAN) or get_plan('STARTER')
    zona = datos['zonas'][0]
    email = _correo(lang, 'admin')
    dir_txt = ', '.join(x for x in (direccion, cp, ciudad) if x)
    fila = _uno("SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC=? AND EMP_ES_PRUEBA='S'", [rfc])
    valores = [nombre, email, plan['codigo'], plan['max_usuarios'], plan['max_choferes'], plan['max_pedidos_mes'],
               lang, pais, zona, datos['moneda'], datos['unidades'], dir_txt]
    if fila:
        emp_id = fila['EMP_ID']
        execute("UPDATE EMPRESAS SET EMP_NOMBRE=?, EMP_EMAIL=?, EMP_PLAN=?, EMP_MAX_USUARIOS=?, EMP_MAX_CHOFERES=?, "
                "EMP_MAX_PEDIDOS_MES=?, EMP_IDIOMA=?, EMP_PAIS=?, EMP_ZONA_HORARIA=?, EMP_MONEDA=?, EMP_UNIDADES=?, "
                "EMP_DIRECCION=?, EMP_ESTATUS='ACTIVA', EMP_EMAIL_VERIFIED='S', EMP_SUSPENSION_MOTIVO=NULL, "
                "EMP_ES_PRUEBA='S' WHERE EMP_ID=?", valores + [emp_id])
        return emp_id, False
    codigo = 'PRB' + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(7))
    emp_id = _insertar(
        "INSERT INTO EMPRESAS (EMP_NOMBRE, EMP_EMAIL, EMP_PLAN, EMP_MAX_USUARIOS, EMP_MAX_CHOFERES, "
        "EMP_MAX_PEDIDOS_MES, EMP_IDIOMA, EMP_PAIS, EMP_ZONA_HORARIA, EMP_MONEDA, EMP_UNIDADES, EMP_DIRECCION, "
        "EMP_RFC, EMP_ESTATUS, EMP_EMAIL_VERIFIED, EMP_ES_PRUEBA, EMP_REFERRAL_CODE) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVA', 'S', 'S', ?)",
        valores + [rfc, codigo],
        "SELECT EMP_ID FROM EMPRESAS WHERE EMP_RFC=? AND EMP_ES_PRUEBA='S'", [rfc], 'EMP_ID')
    return emp_id, True


def _suscripcion(emp_id):
    """Plan de prueba (TRIAL) vigente un ano; nunca pasa por una pasarela."""
    from saas_billing import get_plan
    from fechas import hoy
    plan = get_plan(PLAN) or get_plan('STARTER')
    hoy_ = hoy(emp_id)
    fin = (hoy_ + timedelta(days=DIAS_PRUEBA)).isoformat()
    sus = _uno("SELECT SUS_ID FROM SAAS_SUSCRIPCIONES WHERE EMP_ID=? ORDER BY SUS_ID DESC LIMIT 1", [emp_id])
    if sus:
        execute("UPDATE SAAS_SUSCRIPCIONES SET PLAN_ID=?, SUS_ESTADO='TRIAL', SUS_FECHA_FIN=?, "
                "SUS_FECHA_PROXIMO_COBRO=?, SUS_METODO_PAGO=NULL, SUS_STRIPE_SUBSCRIPTION_ID=NULL, "
                "SUS_MP_SUBSCRIPTION_ID=NULL WHERE SUS_ID=?", [plan.get('plan_id') or 1, fin, fin, sus['SUS_ID']])
    else:
        execute("INSERT INTO SAAS_SUSCRIPCIONES (EMP_ID, PLAN_ID, SUS_ESTADO, SUS_FECHA_INICIO, SUS_FECHA_FIN, "
                "SUS_FECHA_PROXIMO_COBRO) VALUES (?, ?, 'TRIAL', ?, ?, ?)",
                [emp_id, plan.get('plan_id') or 1, hoy_.isoformat(), fin, fin])


def _usuario(emp_id, lang, rol, nombre, telefono):
    from security import hash_password
    from auth import bump_token_version
    login = _usuario_login(lang, rol)
    email = _correo(lang, rol)
    clave = _contrasena()
    hash_ = hash_password(clave)
    fila = _uno("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=? AND USU_USUARIO=?", [emp_id, login])
    if fila:
        usu_id = fila['USU_ID']
        execute("UPDATE USUARIOS SET USU_PASS=?, USU_NOMBRE=?, USU_EMAIL=?, USU_TELEFONO=?, USU_ROL=?, "
                "USU_ACTIVO='S', USU_IDIOMA=?, USU_FAILED_ATTEMPTS=0, USU_LOCKED_UNTIL=NULL WHERE USU_ID=?",
                [hash_, nombre, email, telefono, rol, lang, usu_id])
        bump_token_version(usu_id)  # la contrasena cambio: las sesiones viejas se cierran
    else:
        usu_id = _insertar(
            "INSERT INTO USUARIOS (USU_EMP_ID, USU_USUARIO, USU_PASS, USU_NOMBRE, USU_EMAIL, USU_TELEFONO, USU_ROL, "
            "USU_ACTIVO, USU_IDIOMA) VALUES (?, ?, ?, ?, ?, ?, ?, 'S', ?)",
            [emp_id, login, hash_, nombre, email, telefono, rol, lang],
            "SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID=? AND USU_USUARIO=?", [emp_id, login], 'USU_ID')
    return {'usu_id': usu_id, 'usuario': login, 'email': email, 'rol': rol, 'nombre': nombre, 'contrasena': clave}


def _chofer(emp_id, usu, telefono, pais, idx):
    placas = 'PRUEBA-%s' % pais
    veh = _uno("SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=? AND VEH_PLACAS=?", [emp_id, placas])
    if veh:
        veh_id = veh['VEH_ID']
    else:
        veh_id = _insertar(
            "INSERT INTO VEHICULOS (EMP_ID, VEH_UNIDAD, VEH_MARCA, VEH_MODELO, VEH_ANIO, VEH_PLACAS, VEH_COLOR, "
            "VEH_TIPO, VEH_CAPACIDAD_KG, VEH_ESTATUS) VALUES (?, ?, ?, ?, ?, ?, ?, 'CAMIONETA', 800, 'DISPONIBLE')",
            [emp_id, 'U-%02d' % idx, 'Nissan', 'NV350', '2024', placas, 'Blanco'],
            "SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=? AND VEH_PLACAS=?", [emp_id, placas], 'VEH_ID')
    nombre, _, apellido = usu['nombre'].partition(' ')
    cho = _uno("SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=? AND CHO_USU_ID=?", [emp_id, usu['usu_id']])
    if cho:
        execute("UPDATE CHOFERES SET CHO_VEH_ID=?, CHO_ESTATUS='ACTIVO', CHO_EMAIL=?, CHO_TELEFONO=? WHERE CHO_ID=?",
                [veh_id, usu['email'], telefono, cho['CHO_ID']])
        return cho['CHO_ID'], veh_id
    cho_id = _insertar(
        "INSERT INTO CHOFERES (EMP_ID, CHO_USU_ID, CHO_VEH_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_LICENCIA, CHO_TELEFONO, "
        "CHO_EMAIL, CHO_ESTATUS) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVO')",
        [emp_id, usu['usu_id'], veh_id, nombre, apellido or '-', 'LIC-PRUEBA-%s' % pais, telefono, usu['email']],
        "SELECT CHO_ID FROM CHOFERES WHERE EMP_ID=? AND CHO_USU_ID=?", [emp_id, usu['usu_id']], 'CHO_ID')
    return cho_id, veh_id


def _cliente(emp_id, usu, telefono, pais, lang, ciudad, cp, direccion):
    fila = _uno("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_EMAIL=?", [emp_id, usu['email']])
    if fila:
        return fila['CLI_ID']
    rfc = 'XAXX010101000' if pais == 'MX' else ''
    return _insertar(
        "INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_RFC, CLI_CONTACTO, CLI_TELEFONO, CLI_EMAIL, "
        "CLI_DIRECCION, CLI_CIUDAD, CLI_CP, CLI_ESTATUS, CLI_IDIOMA) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVO', ?)",
        [emp_id, usu['nombre'], rfc, usu['nombre'], telefono, usu['email'], direccion, ciudad, cp, lang],
        "SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_EMAIL=?", [emp_id, usu['email']], 'CLI_ID')


def _zona(emp_id, lang, moneda, lat, lng):
    nombre = _NOMBRES[lang][1]
    fila = _uno("SELECT ZON_ID FROM ZONAS WHERE ZON_EMP_ID=? AND ZON_NOMBRE=?", [emp_id, nombre])
    if fila:
        zon_id = fila['ZON_ID']
    else:
        zon_id = _insertar(
            "INSERT INTO ZONAS (ZON_EMP_ID, ZON_NOMBRE, ZON_DESCRIPCION, ZON_COLOR, ZON_RADIO_KM, ZON_CENTRO_LAT, "
            "ZON_CENTRO_LNG, ZON_ACTIVO) VALUES (?, ?, ?, '#6366f1', 25, ?, ?, 'S')",
            [emp_id, nombre, nombre, lat, lng],
            "SELECT ZON_ID FROM ZONAS WHERE ZON_EMP_ID=? AND ZON_NOMBRE=?", [emp_id, nombre], 'ZON_ID')
    if not _uno("SELECT ZTA_ID FROM ZONA_TARIFAS WHERE ZTA_ZON_ID=? AND ZTA_EMP_ID=?", [zon_id, emp_id]):
        base, kg, km, minimo = _TARIFAS.get(moneda, _TARIFAS['USD'])
        execute("INSERT INTO ZONA_TARIFAS (ZTA_ZON_ID, ZTA_EMP_ID, ZTA_SERVICIO, ZTA_MONTO_BASE, ZTA_MONTO_POR_KG, "
                "ZTA_MONTO_POR_KM, ZTA_PESO_MIN_KG, ZTA_PESO_MAX_KG, ZTA_DISTANCIA_MAX_KM, ZTA_MONTO_MINIMO, "
                "ZTA_ACTIVO) VALUES (?, ?, 'ESTANDAR', ?, ?, ?, 0.5, 30, 50, ?, 'S')",
                [zon_id, emp_id, base, kg, km, minimo])
    return zon_id


# Emisor de la empresa de prueba de Mexico: el RFC de pruebas que el SAT publica
# para sus ambientes de prueba. Sus facturas salen en modo PRUEBA (sin PAC).
RFC_EMISOR_MX = 'EKU9003173C9'
REGIMEN_EMISOR_MX = '601'


def _fiscal_mx(emp_id, nombre, cp, email):
    """Datos fiscales del emisor para que el CFDI (simulado) se pueda probar
    completo: sin CP fiscal ni el publico en general se puede facturar."""
    if _uno("SELECT EMP_ID FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=?", [emp_id]):
        execute("UPDATE CFDI_EMPRESA_FISCAL SET FISC_RFC=?, FISC_RAZON_SOCIAL=?, FISC_REGIMEN_FISCAL=?, "
                "FISC_CODIGO_POSTAL=?, FISC_EMAIL=? WHERE EMP_ID=?",
                [RFC_EMISOR_MX, nombre, REGIMEN_EMISOR_MX, cp, email, emp_id])
    else:
        execute("INSERT INTO CFDI_EMPRESA_FISCAL (EMP_ID, FISC_RFC, FISC_RAZON_SOCIAL, FISC_REGIMEN_FISCAL, "
                "FISC_CODIGO_POSTAL, FISC_EMAIL) VALUES (?, ?, ?, ?, ?, ?)",
                [emp_id, RFC_EMISOR_MX, nombre, REGIMEN_EMISOR_MX, cp, email])


def crear():
    """Crea (o deja al dia) las 12 empresas de prueba. Devuelve la lista de
    empresas con sus usuarios y las contrasenas EN CLARO (solo para mostrarlas
    una vez: en la base solo queda el hash)."""
    import paises
    from billing_service import invalidar_cache_licencia
    ensure_columnas()
    resultado = []
    for idx, (pais, lang, ciudad, cp, lat, lng, direccion) in enumerate(EMPRESAS, start=1):
        emp_id, nueva = _empresa(idx, pais, lang, ciudad, cp, direccion)
        invalidar(emp_id)
        paises.invalidar(emp_id)
        _suscripcion(emp_id)
        invalidar_cache_licencia(emp_id)
        nombres = _NOMBRES[lang][2]
        usuarios = []
        for r_idx, rol in enumerate(ROLES):
            tel = _telefono(idx, r_idx)
            usu = _usuario(emp_id, lang, rol, nombres[r_idx], tel)
            if rol == 'chofer':
                usu['cho_id'], usu['veh_id'] = _chofer(emp_id, usu, tel, pais, idx)
            elif rol == 'cliente':
                usu['cli_id'] = _cliente(emp_id, usu, tel, pais, lang, ciudad, cp, direccion)
            usuarios.append(usu)
        zon_id = _zona(emp_id, lang, paises.PAISES[pais]['moneda'], lat, lng)
        if pais == 'MX':
            _fiscal_mx(emp_id, _NOMBRES[lang][0], cp, _correo(lang, 'admin'))
        resultado.append({
            'emp_id': emp_id, 'nombre': _uno("SELECT EMP_NOMBRE FROM EMPRESAS WHERE EMP_ID=?", [emp_id])['EMP_NOMBRE'],
            'pais': pais, 'idioma': lang, 'moneda': paises.PAISES[pais]['moneda'],
            'zona_horaria': paises.PAISES[pais]['zonas'][0], 'nueva': nueva, 'zon_id': zon_id, 'usuarios': usuarios,
        })
    return resultado


def resumen():
    """Empresas de prueba existentes con sus usuarios (sin contrasenas)."""
    salida = []
    for emp_id in ids_prueba():
        emp = _uno("SELECT EMP_ID, EMP_NOMBRE, EMP_PAIS, EMP_IDIOMA, EMP_MONEDA, EMP_ZONA_HORARIA FROM EMPRESAS "
                   "WHERE EMP_ID=?", [emp_id])
        if not emp:
            continue
        usuarios = query("SELECT USU_ID, USU_USUARIO, USU_NOMBRE, USU_EMAIL, USU_ROL FROM USUARIOS "
                         "WHERE USU_EMP_ID=? AND USU_ACTIVO='S' ORDER BY USU_ID", [emp_id])
        salida.append({'emp_id': emp['EMP_ID'], 'nombre': emp['EMP_NOMBRE'], 'pais': emp.get('EMP_PAIS'),
                       'idioma': emp.get('EMP_IDIOMA'), 'moneda': emp.get('EMP_MONEDA'),
                       'zona_horaria': emp.get('EMP_ZONA_HORARIA'),
                       'usuarios': [{'usu_id': u['USU_ID'], 'usuario': u['USU_USUARIO'], 'nombre': u['USU_NOMBRE'],
                                     'email': u['USU_EMAIL'], 'rol': u['USU_ROL']} for u in usuarios]})
    return salida


# ---------------------------------------------------------------- borrar
def _tablas():
    """{TABLA: [COLUMNAS]} de la base (en mayusculas)."""
    out = {}
    if USE_POSTGRES:
        # Solo tablas de verdad: un DELETE sobre una vista truena o borra por debajo.
        rows = query("SELECT c.table_name AS t, c.column_name AS c FROM information_schema.columns c "
                     "JOIN information_schema.tables t ON t.table_schema = c.table_schema "
                     "AND t.table_name = c.table_name AND t.table_type = 'BASE TABLE' "
                     "WHERE c.table_schema = current_schema() ORDER BY c.table_name, c.ordinal_position")
        for r in rows:
            t = str(r.get('T') or r.get('t') or '')
            out.setdefault(t.upper(), []).append(str(r.get('C') or r.get('c') or '').upper())
        return out
    for r in query("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        t = r.get('name') or r.get('NAME')
        cols = query('PRAGMA table_info(%s)' % t)
        out[str(t).upper()] = [str(c.get('name') or c.get('NAME')).upper() for c in cols]
    return out


def _es_col_empresa(col):
    return col == 'EMP_ID' or col.endswith('_EMP_ID')


def _borrar_en(tabla, col, ids):
    """DELETE ... WHERE col IN ids (con ids como numero y, si la columna es texto, como texto)."""
    if not ids:
        return 0
    marcas = ','.join('?' * len(ids))
    sql = 'DELETE FROM %s WHERE %s IN (%s)' % (tabla, col, marcas)
    try:
        return execute(sql, [int(i) for i in ids]) or 0
    except Exception:
        return execute(sql, [str(i) for i in ids]) or 0


def borrar():
    """Borra POR COMPLETO las empresas de prueba y todo lo que cuelga de ellas.
    Devuelve cuantas empresas borro."""
    from auth import invalidate_user_cache
    from billing_service import invalidar_cache_licencia
    import paises
    emp_ids = ids_prueba()
    if not emp_ids:
        return {'empresas': 0}
    marcas = ','.join('?' * len(emp_ids))

    def _ids(sql, col):
        try:
            return [r[col] for r in query(sql % marcas, emp_ids)]
        except Exception:
            return []

    usus = _ids("SELECT USU_ID FROM USUARIOS WHERE USU_EMP_ID IN (%s)", 'USU_ID')
    peds = _ids("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID IN (%s)", 'PED_ID')
    facs = _ids("SELECT FAC_ID FROM CFDI_FACTURAS WHERE EMP_ID IN (%s)", 'FAC_ID')
    tablas = _tablas()
    # Lo que se borra, en el orden en que lo permitan las llaves foraneas:
    # 1) tablas sin columna de empresa que cuelgan de un pedido, factura o usuario,
    # 2) tablas con columna de empresa, 3) USUARIOS, 4) EMPRESAS.
    pendientes = []
    for tabla, cols in tablas.items():
        if tabla in ('EMPRESAS', 'USUARIOS'):
            continue
        cols_emp = [c for c in cols if _es_col_empresa(c)]
        if cols_emp:
            pendientes += [(tabla, c, emp_ids) for c in cols_emp]
            continue
        for c in cols[1:]:  # la primera columna es la llave propia
            if c == 'PED_ID':
                pendientes.append((tabla, c, peds))
            elif c == 'FAC_ID':
                pendientes.append((tabla, c, facs))
            elif c == 'USU_ID' or c.endswith('_USU_ID'):
                pendientes.append((tabla, c, usus))
    pendientes = [p for p in pendientes if p[2]]
    pendientes.sort(key=lambda p: 0 if not _es_col_empresa(p[1]) else 1)
    for paso in range(12):
        if paso:
            # Los usuarios despues de lo que los referencia (CHOFERES, MOBILE_PUSH_TOKENS...).
            try:
                _borrar_en('USUARIOS', 'USU_EMP_ID', emp_ids)
            except Exception:
                pass
        if not pendientes:
            break
        quedan = []
        for tabla, col, ids in pendientes:
            try:
                _borrar_en(tabla, col, ids)
            except Exception as e:
                quedan.append((tabla, col, ids))
                if paso == 11:
                    logger.warning('[PRUEBA] no se pudo borrar %s.%s: %s', tabla, col, e)
        pendientes = quedan
    _borrar_en('USUARIOS', 'USU_EMP_ID', emp_ids)
    try:
        execute("UPDATE EMPRESAS SET EMP_REFERRED_BY=NULL WHERE EMP_REFERRED_BY IN (%s)" % marcas, emp_ids)
    except Exception:
        pass
    borradas = execute("DELETE FROM EMPRESAS WHERE EMP_ES_PRUEBA='S' AND EMP_ID IN (%s)" % marcas, emp_ids) or 0
    for e in emp_ids:
        invalidar(e)
        paises.invalidar(e)
        invalidar_cache_licencia(e)
    invalidate_user_cache()
    return {'empresas': borradas, 'usuarios': len(usus), 'pedidos': len(peds)}
