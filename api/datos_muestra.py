# -*- coding: utf-8 -*-
"""Datos de muestra de una empresa nueva.

Al darse de alta, cada empresa recibe 3 clientes, 3 choferes y 5 pedidos de
ejemplo para ver la plataforma funcionando. Antes contaban contra el limite
del plan (un Starter nacia con 3 de sus choferes ocupados) y no habia forma
de quitarlos. Ahora:
- quedan marcados (CLI_MUESTRA / CHO_MUESTRA / PED_MUESTRA = 'S'),
- saas_billing.uso_actual no los cuenta,
- la empresa los borra de un clic (DELETE /api/empresa/datos-muestra).

Si la empresa ya USO un dato de muestra (un pedido facturado o cobrado, un
chofer con pedidos reales o ligado a una cuenta, un cliente con pedidos
reales) ese dato se conserva y pasa a ser dato normal: borrarlo romperia lo
real que depende de el.
"""
import logging
import random
from datetime import datetime, timedelta

from db import query, execute, USE_POSTGRES

logger = logging.getLogger(__name__)

CLIENTES = [
    ('Distribuidora Norte', 'DNO230303AB1', 'Pedro Hernandez', 'pedidos@distnorte.mx', '5551111113', 'CDMX'),
    ('Tienda Express', 'TEX230303AB2', 'Laura Sanchez', 'contacto@tienda.mx', '5551111114', 'CDMX'),
    ('Comercializadora Sur', 'CSU230303AB3', 'Roberto Diaz', 'ventas@sur.mx', '5551111115', 'CDMX'),
]
CHOFERES = [
    ('Carlos', 'Rodriguez', '5551001001', 'carlos@delivery.mx', 'LIC-001'),
    ('Maria', 'Lopez', '5551001002', 'maria@delivery.mx', 'LIC-002'),
    ('Ana', 'Martinez', '5551001003', 'ana@delivery.mx', 'LIC-003'),
]
N_PEDIDOS = 5

# Textos de los datos de muestra en el idioma de la empresa (antes una empresa
# de Japon o de Emiratos veia "Cliente Demo 1 / Direccion 1, Col. Centro").
# Mexico (es) conserva los de siempre.
DEMO = {
    'es': ('Cliente Demo {n}', 'Direccion {n}, Col. Centro',
           ('Distribuidora Norte', 'Tienda Express', 'Comercializadora Sur')),
    'en': ('Demo customer {n}', '{n} Sample Street', ('North Distributors', 'Express Store', 'South Trading Co.')),
    'pt': ('Cliente de exemplo {n}', 'Rua Exemplo, {n}', ('Distribuidora Norte Ltda.', 'Loja Expressa', 'Comercial Sul')),
    'fr': ('Client démo {n}', '{n} rue de l\'Exemple', ('Distribution Nord', 'Boutique Express', 'Négoce Sud')),
    'de': ('Demokunde {n}', 'Beispielstraße {n}', ('Vertrieb Nord', 'Express-Laden', 'Handel Süd')),
    'zh': ('示例客户 {n}', '示例路 {n} 号', ('北方经销', '快捷商店', '南方贸易')),
    'ja': ('サンプル顧客 {n}', 'サンプル町 {n}-1', ('北部流通', 'エクスプレス商店', '南部商事')),
    'ko': ('샘플 고객 {n}', '샘플로 {n}', ('북부 유통', '익스프레스 상점', '남부 상사')),
    'ar': ('عميل تجريبي {n}', 'شارع المثال {n}', ('توزيع الشمال', 'متجر إكسبرس', 'تجارة الجنوب')),
    'hi': ('डेमो ग्राहक {n}', 'नमूना मार्ग {n}', ('नॉर्थ डिस्ट्रीब्यूटर्स', 'एक्सप्रेस स्टोर', 'साउथ ट्रेडिंग')),
    'it': ('Cliente demo {n}', 'Via Esempio {n}', ('Distribuzione Nord', 'Negozio Express', 'Commerciale Sud')),
    'nl': ('Demoklant {n}', 'Voorbeeldstraat {n}', ('Distributie Noord', 'Express Winkel', 'Handel Zuid')),
}
# Importes de ejemplo en la moneda de la empresa (el rango base es en pesos).
_FACTOR_MONEDA = {'MXN': 1, 'USD': 0.055, 'CAD': 0.075, 'EUR': 0.05, 'GBP': 0.043, 'CHF': 0.049, 'BRL': 0.3,
                  'ARS': 55, 'CLP': 52, 'COP': 220, 'PEN': 0.2, 'UYU': 2.2, 'JPY': 8.5, 'KRW': 75, 'TWD': 1.8,
                  'HKD': 0.43, 'SGD': 0.074, 'INR': 4.6, 'AED': 0.2, 'SAR': 0.21, 'QAR': 0.2, 'KWD': 0.017,
                  'EGP': 2.7, 'AUD': 0.085, 'NZD': 0.092}
_SIN_DECIMALES = {'JPY', 'KRW', 'CLP', 'COP', 'TWD', 'ARS'}


def _textos(idioma):
    return DEMO.get(str(idioma or 'es')[:2].lower(), DEMO['es'])


def _monto(moneda):
    m = str(moneda or 'MXN').upper()
    v = random.uniform(150, 800) * _FACTOR_MONEDA.get(m, 1)
    return float(round(v)) if m in _SIN_DECIMALES else round(v, 2)


COLUMNAS = (('CLIENTES_LM', 'CLI_MUESTRA'), ('CHOFERES', 'CHO_MUESTRA'), ('PEDIDOS', 'PED_MUESTRA'))
# Tablas hijas de un pedido de muestra que se borran con el.
_HIJAS_PEDIDO = ('PEDIDO_HISTORIAL', 'CLIENTE_FINAL', 'NOTIFICACIONES', 'EMAIL_ENVIADOS', 'SMS_ENVIADOS',
                 'ENTREGAS', 'INCIDENCIAS', 'TRACKING')
_HIJAS_CHOFER = ('TRACKING', 'NOTIF_DISPOSITIVOS', 'NOTIF_PUSH')


def ensure_columnas():
    """Migracion idempotente (PG y SQLite) + marca de las empresas que ya
    tenian estos datos antes de existir la columna (firma exacta del alta)."""
    for tabla, col in COLUMNAS:
        sql = (f"ALTER TABLE {tabla} ADD COLUMN IF NOT EXISTS {col} TEXT DEFAULT 'N'" if USE_POSTGRES
               else f"ALTER TABLE {tabla} ADD COLUMN {col} TEXT DEFAULT 'N'")
        try:
            execute(sql)
        except Exception:
            pass
    try:
        for _n, _a, tel, email, lic in CHOFERES:
            execute("UPDATE CHOFERES SET CHO_MUESTRA='S' WHERE CHO_TELEFONO=? AND CHO_EMAIL=? AND CHO_LICENCIA=? "
                    "AND COALESCE(CHO_MUESTRA,'N')='N' AND CHO_USU_ID IS NULL", [tel, email, lic])
        for nombre, rfc, _c, email, tel, _ciudad in CLIENTES:
            # El alta vieja guardaba la razon social y el RFC cruzados: se corrigen.
            execute("UPDATE CLIENTES_LM SET CLI_MUESTRA='S', CLI_RAZON_SOCIAL=?, CLI_RFC=? "
                    "WHERE CLI_EMAIL=? AND CLI_TELEFONO=? AND COALESCE(CLI_MUESTRA,'N')='N' "
                    "AND CLI_RFC=?", [nombre, rfc, email, tel, nombre])
        for i in range(N_PEDIDOS):
            execute("UPDATE PEDIDOS SET PED_MUESTRA='S' WHERE PED_CLIENTE_NOMBRE=? AND PED_DESTINO_DIR=? "
                    "AND PED_NUMERO IS NULL AND COALESCE(PED_MUESTRA,'N')='N'",
                    [f'Cliente Demo {i + 1}', f'Direccion {i + 1}, Col. Centro'])
    except Exception as e:
        logger.warning(f'[MUESTRA] marca de datos previos omitida: {e}')


def _region(emp_id):
    """(es_mexico, ciudad de la empresa). Fuera de Mexico los datos de muestra
    no llevan RFC ni telefonos de Mexico (un aviso por SMS/WhatsApp a un numero
    inventado con la lada de otro pais podria llegarle a un desconocido)."""
    try:
        r = query("SELECT EMP_PAIS, EMP_DIRECCION FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    except Exception:
        r = []
    pais = str((r[0].get('EMP_PAIS') if r else '') or 'MX').upper()
    ciudad = str((r[0].get("EMP_DIRECCION") if r else "") or "").strip()[:120]
    return pais == 'MX', ciudad


def _idioma_moneda(emp_id):
    try:
        r = query("SELECT EMP_IDIOMA, EMP_MONEDA FROM EMPRESAS WHERE EMP_ID=?", [emp_id])
    except Exception:
        r = []
    return ((r[0].get('EMP_IDIOMA') if r else None) or 'es'), ((r[0].get('EMP_MONEDA') if r else None) or 'MXN')


def sembrar(emp_id):
    """Crea los datos de muestra de una empresa nueva, ya marcados."""
    mx, ciudad_emp = _region(emp_id)
    idioma, moneda = _idioma_moneda(emp_id)
    txt_cliente, txt_dir, nombres = _textos(idioma)
    for (nombre, rfc, contacto, email, tel, ciudad), nombre_local in zip(CLIENTES, nombres):
        nombre = nombre_local
        if not mx:
            rfc, tel, ciudad = '', '', ciudad_emp
        try:
            execute("INSERT INTO CLIENTES_LM (EMP_ID, CLI_RAZON_SOCIAL, CLI_RFC, CLI_CONTACTO, CLI_EMAIL, "
                    "CLI_TELEFONO, CLI_CIUDAD, CLI_ESTATUS, CLI_MUESTRA) VALUES (?, ?, ?, ?, ?, ?, ?, 'ACTIVO', 'S')",
                    [emp_id, nombre, rfc, contacto, email, tel, ciudad])
        except Exception as e:
            logger.warning(f'[MUESTRA] cliente omitido: {e}')
    for nombre, apellido, tel, email, lic in CHOFERES:
        if not mx:
            tel = ''
        try:
            execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_TELEFONO, CHO_EMAIL, CHO_LICENCIA, "
                    "CHO_ESTATUS, CHO_MUESTRA) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVO', 'S')",
                    [emp_id, nombre, apellido, tel, email, lic])
        except Exception as e:
            logger.warning(f'[MUESTRA] chofer omitido: {e}')
    ahora = datetime.utcnow()
    for i in range(N_PEDIDOS):
        # La fecha se calcula aqui: el INTERVAL de antes solo existia en
        # Postgres y en SQLite los pedidos de muestra nunca se creaban.
        fecha = (ahora - timedelta(days=i)).strftime('%Y-%m-%d %H:%M:%S')
        try:
            execute("INSERT INTO PEDIDOS (EMP_ID, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR, PED_DESTINO_CIUDAD, PED_BULTOS, "
                    "PED_COSTO_TOTAL, PED_FORMA_PAGO, PED_ESTADO, PED_FECHA_PEDIDO, PED_MUESTRA) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'EFECTIVO', 'PENDIENTE', ?, 'S')",
                    [emp_id, txt_cliente.format(n=i + 1), txt_dir.format(n=i + 1),
                     'CDMX' if mx else ciudad_emp,
                     random.randint(1, 3), _monto(moneda), fecha])
        except Exception as e:
            logger.warning(f'[MUESTRA] pedido omitido: {e}')


def _ids(sql, params, col):
    return [r[col] for r in query(sql, params)]


def _en(ids):
    return ','.join('?' * len(ids))


def contar(emp_id):
    out = {}
    for clave, tabla, col, emp in (('clientes', 'CLIENTES_LM', 'CLI_MUESTRA', 'EMP_ID'),
                                   ('choferes', 'CHOFERES', 'CHO_MUESTRA', 'EMP_ID'),
                                   ('pedidos', 'PEDIDOS', 'PED_MUESTRA', 'EMP_ID')):
        try:
            r = query(f"SELECT COUNT(*) AS N FROM {tabla} WHERE {emp}=? AND {col}='S'", [emp_id])
            out[clave] = int((r[0].get('N', r[0].get('n', 0)) if r else 0) or 0)
        except Exception:
            out[clave] = 0
    out['total'] = out['clientes'] + out['choferes'] + out['pedidos']
    return out


def _existe(sql, params):
    try:
        return bool(query(sql, params))
    except Exception:
        return False


def borrar(emp_id):
    """Borra los datos de muestra de la empresa. Devuelve cuantos borro y
    cuantos conservo por estar en uso."""
    borrados = {'clientes': 0, 'choferes': 0, 'pedidos': 0}
    conservados = {'clientes': 0, 'choferes': 0, 'pedidos': 0}

    for ped in _ids("SELECT PED_ID FROM PEDIDOS WHERE EMP_ID=? AND PED_MUESTRA='S'", [emp_id], 'PED_ID'):
        en_uso = (_existe("SELECT FAC_ID FROM CFDI_FACTURAS WHERE FAC_PED_ID=? LIMIT 1", [ped])
                  or _existe("SELECT 1 AS X FROM PAGOS_TRANSACCIONES WHERE PED_ID=? LIMIT 1", [ped])
                  or _existe("SELECT 1 AS X FROM DRIVER_CASH_HOLDINGS WHERE PED_ID=? LIMIT 1", [ped]))
        if en_uso:
            execute("UPDATE PEDIDOS SET PED_MUESTRA='N' WHERE PED_ID=? AND EMP_ID=?", [ped, emp_id])
            conservados['pedidos'] += 1
            continue
        for hija in _HIJAS_PEDIDO:
            try:
                execute(f"DELETE FROM {hija} WHERE PED_ID=?", [ped])
            except Exception:
                pass
        borrados['pedidos'] += execute("DELETE FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=? AND PED_MUESTRA='S'",
                                       [ped, emp_id]) or 0

    for cho in query("SELECT CHO_ID, CHO_USU_ID FROM CHOFERES WHERE EMP_ID=? AND CHO_MUESTRA='S'", [emp_id]):
        cid = cho['CHO_ID']
        en_uso = (cho.get('CHO_USU_ID') is not None
                  or _existe("SELECT PED_ID FROM PEDIDOS WHERE CHO_ID=? AND EMP_ID=? LIMIT 1", [cid, emp_id])
                  or _existe("SELECT 1 AS X FROM DRIVER_CASH_HOLDINGS WHERE CHO_ID=? LIMIT 1", [cid])
                  or _existe("SELECT 1 AS X FROM DRIVER_SETTLEMENTS WHERE CHO_ID=? LIMIT 1", [cid]))
        if en_uso:
            execute("UPDATE CHOFERES SET CHO_MUESTRA='N' WHERE CHO_ID=? AND EMP_ID=?", [cid, emp_id])
            conservados['choferes'] += 1
            continue
        for hija in _HIJAS_CHOFER:
            try:
                execute(f"DELETE FROM {hija} WHERE CHO_ID=?", [cid])
            except Exception:
                pass
        borrados['choferes'] += execute("DELETE FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=? AND CHO_MUESTRA='S'",
                                        [cid, emp_id]) or 0

    for cli in _ids("SELECT CLI_ID FROM CLIENTES_LM WHERE EMP_ID=? AND CLI_MUESTRA='S'", [emp_id], 'CLI_ID'):
        if _existe("SELECT PED_ID FROM PEDIDOS WHERE CLI_ID=? AND EMP_ID=? LIMIT 1", [cli, emp_id]):
            execute("UPDATE CLIENTES_LM SET CLI_MUESTRA='N' WHERE CLI_ID=? AND EMP_ID=?", [cli, emp_id])
            conservados['clientes'] += 1
            continue
        borrados['clientes'] += execute("DELETE FROM CLIENTES_LM WHERE CLI_ID=? AND EMP_ID=? AND CLI_MUESTRA='S'",
                                        [cli, emp_id]) or 0
    return {'borrados': borrados, 'conservados': conservados}
