"""
LAST MILE DELIVERY - Migraciones idempotentes de facturacion, cobros y conciliacion.

Corre en PostgreSQL (produccion) y en SQLite (local/pruebas). Se invoca al
arrancar (server.py) y, por si el arranque no llego a correrla, la primera vez
que un servicio de facturacion/pagos la necesita (ensure_finanzas_schema()).
"""
import logging
import threading

from db import USE_POSTGRES, query, execute

logger = logging.getLogger('lastmile.finanzas')

_lock = threading.Lock()
_done = False

# (tabla, columna, tipo_pg, tipo_sqlite)
COLUMNAS = [
    # CFDI_FACTURAS: id interno de FacturAPI, modo (PRODUCCION/SANDBOX/PRUEBA),
    # conceptos capturados (JSON), estado de cancelacion devuelto por el PAC.
    ('CFDI_FACTURAS', 'FAC_FACTURAPI_ID', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_MODO', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_CONCEPTOS', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_IVA_INCLUIDO', "TEXT DEFAULT 'S'", "TEXT DEFAULT 'S'"),
    ('CFDI_FACTURAS', 'FAC_ESTATUS_CANCELACION', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_MENSAJE_PAC', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_VERIFICACION_URL', 'TEXT', 'TEXT'),
    # Claves SAT por defecto del tenant (configurables en empresa-fiscal).
    ('CFDI_EMPRESA_FISCAL', 'FISC_CLAVE_PROD_SERV', "TEXT DEFAULT '78102203'", "TEXT DEFAULT '78102203'"),
    ('CFDI_EMPRESA_FISCAL', 'FISC_CLAVE_UNIDAD', "TEXT DEFAULT 'E48'", "TEXT DEFAULT 'E48'"),
    ('CFDI_EMPRESA_FISCAL', 'FISC_DESCRIPCION_SERVICIO', 'TEXT', 'TEXT'),
    # PAGOS_TRANSACCIONES: proveedor + id del proveedor (pi_..., id MP),
    # datos para el cliente (voucher OXXO / CLABE SPEI) y conciliacion.
    ('PAGOS_TRANSACCIONES', 'TRP_PROVEEDOR', 'TEXT', 'TEXT'),
    ('PAGOS_TRANSACCIONES', 'TRP_PROVEEDOR_ID', 'TEXT', 'TEXT'),
    ('PAGOS_TRANSACCIONES', 'TRP_DATOS', 'TEXT', 'TEXT'),
    ('PAGOS_TRANSACCIONES', 'TRP_FECHA_PAGO', 'TEXT', 'TEXT'),
    ('PAGOS_TRANSACCIONES', 'TRP_MOVIMIENTO_ID', 'INTEGER', 'INTEGER'),
    ('PAGOS_TRANSACCIONES', 'TRP_CONCILIADO_POR', 'TEXT', 'TEXT'),
    # Carta Porte 3.1: datos del SAT que no pedia el alta normal.
    # Del vehiculo: configuracion, permiso SCT y seguro de responsabilidad civil.
    ('VEHICULOS', 'VEH_CONFIG_SAT', 'TEXT', 'TEXT'),
    ('VEHICULOS', 'VEH_PERMISO_SCT', 'TEXT', 'TEXT'),
    ('VEHICULOS', 'VEH_NUM_PERMISO_SCT', 'TEXT', 'TEXT'),
    ('VEHICULOS', 'VEH_ASEGURADORA', 'TEXT', 'TEXT'),
    ('VEHICULOS', 'VEH_POLIZA', 'TEXT', 'TEXT'),
    ('VEHICULOS', 'VEH_PESO_BRUTO_T', 'REAL', 'REAL'),
    # Del pedido: de donde sale, cuanto se recorre y que se transporta.
    ('PEDIDOS', 'PED_CP_ORIGEN', 'TEXT', 'TEXT'),
    ('PEDIDOS', 'PED_ORIGEN_ESTADO', 'TEXT', 'TEXT'),
    ('PEDIDOS', 'PED_DISTANCIA_KM', 'REAL', 'REAL'),
    ('PEDIDOS', 'PED_CLAVE_PROD_SAT', 'TEXT', 'TEXT'),
    ('PEDIDOS', 'PED_CLAVE_UNIDAD', 'TEXT', 'TEXT'),
    ('PEDIDOS', 'PED_DESTINATARIO_RFC', 'TEXT', 'TEXT'),
    # De la factura: si lleva complemento y el folio del complemento.
    ('CFDI_FACTURAS', 'FAC_CARTA_PORTE', "TEXT DEFAULT 'N'", "TEXT DEFAULT 'N'"),
    ('CFDI_FACTURAS', 'FAC_IDCCP', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_COMPLEMENTO', 'TEXT', 'TEXT'),
    ('CFDI_FACTURAS', 'FAC_TIPO', "TEXT DEFAULT 'I'", "TEXT DEFAULT 'I'"),
    # Clave por defecto del producto transportado (catalogo de Carta Porte).
    ('CFDI_EMPRESA_FISCAL', 'FISC_CLAVE_PROD_CP', 'TEXT', 'TEXT'),
    # PEDIDOS: estado del cobro (en PG tambien lo agrega ensure_cod_columns).
    ('PEDIDOS', 'PED_PAGO_ESTATUS', "TEXT DEFAULT 'PENDIENTE'", "TEXT DEFAULT 'PENDIENTE'"),
    ('PEDIDOS', 'PED_PAGO_FECHA', 'TIMESTAMP', 'TEXT'),
]

TABLA_MOVIMIENTOS_PG = """CREATE TABLE IF NOT EXISTS CONCILIACION_MOVIMIENTOS (
    MOV_ID SERIAL PRIMARY KEY,
    EMP_ID INTEGER NOT NULL REFERENCES EMPRESAS(EMP_ID),
    MOV_LOTE TEXT,
    MOV_FECHA TEXT,
    MOV_MONTO REAL DEFAULT 0,
    MOV_REFERENCIA TEXT,
    MOV_CONCEPTO TEXT,
    MOV_ESTADO TEXT DEFAULT 'SIN_COINCIDENCIA',
    MOV_CRITERIO TEXT,
    MOV_TRP_ID INTEGER,
    MOV_CANDIDATOS TEXT,
    MOV_HASH TEXT,
    MOV_USU_ID INTEGER,
    MOV_FECHA_CARGA TIMESTAMP DEFAULT NOW(),
    MOV_FECHA_CONCILIACION TEXT
)"""

TABLA_MOVIMIENTOS_SQLITE = """CREATE TABLE IF NOT EXISTS CONCILIACION_MOVIMIENTOS (
    MOV_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    EMP_ID INTEGER NOT NULL,
    MOV_LOTE TEXT, MOV_FECHA TEXT, MOV_MONTO REAL DEFAULT 0,
    MOV_REFERENCIA TEXT, MOV_CONCEPTO TEXT,
    MOV_ESTADO TEXT DEFAULT 'SIN_COINCIDENCIA', MOV_CRITERIO TEXT,
    MOV_TRP_ID INTEGER, MOV_CANDIDATOS TEXT, MOV_HASH TEXT, MOV_USU_ID INTEGER,
    MOV_FECHA_CARGA TEXT DEFAULT (datetime('now')), MOV_FECHA_CONCILIACION TEXT
)"""

TABLA_SAAS_CFDI_PG = """CREATE TABLE IF NOT EXISTS SAAS_CFDI (
    SCF_ID SERIAL PRIMARY KEY,
    COB_ID INTEGER NOT NULL UNIQUE,
    EMP_ID INTEGER NOT NULL REFERENCES EMPRESAS(EMP_ID),
    SCF_ESTATUS TEXT DEFAULT 'PENDIENTE',
    SCF_MOTIVO TEXT,
    SCF_MODO TEXT,
    SCF_TOTAL REAL DEFAULT 0,
    SCF_FACTURAPI_ID TEXT,
    SCF_UUID TEXT,
    SCF_SERIE TEXT,
    SCF_FOLIO TEXT,
    SCF_XML TEXT,
    SCF_PDF_URL TEXT,
    SCF_INTENTOS INTEGER DEFAULT 0,
    SCF_FECHA_REGISTRO TIMESTAMP DEFAULT NOW(),
    SCF_FECHA_TIMBRADO TEXT
)"""

TABLA_SAAS_CFDI_SQLITE = """CREATE TABLE IF NOT EXISTS SAAS_CFDI (
    SCF_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    COB_ID INTEGER NOT NULL UNIQUE, EMP_ID INTEGER NOT NULL,
    SCF_ESTATUS TEXT DEFAULT 'PENDIENTE', SCF_MOTIVO TEXT, SCF_MODO TEXT,
    SCF_TOTAL REAL DEFAULT 0, SCF_FACTURAPI_ID TEXT, SCF_UUID TEXT,
    SCF_SERIE TEXT, SCF_FOLIO TEXT, SCF_XML TEXT, SCF_PDF_URL TEXT,
    SCF_INTENTOS INTEGER DEFAULT 0,
    SCF_FECHA_REGISTRO TEXT DEFAULT (datetime('now')), SCF_FECHA_TIMBRADO TEXT
)"""

INDICES = [
    "CREATE INDEX IF NOT EXISTS idx_mov_emp ON CONCILIACION_MOVIMIENTOS(EMP_ID)",
    "CREATE INDEX IF NOT EXISTS idx_mov_hash ON CONCILIACION_MOVIMIENTOS(EMP_ID, MOV_HASH)",
    "CREATE INDEX IF NOT EXISTS idx_trp_prov ON PAGOS_TRANSACCIONES(TRP_PROVEEDOR_ID)",
    "CREATE INDEX IF NOT EXISTS idx_saas_cfdi_emp ON SAAS_CFDI(EMP_ID)",
]


def _sqlite_columnas(tabla):
    try:
        return {r['name'].upper() for r in query(f"PRAGMA table_info({tabla})")}
    except Exception:
        return set()


def ensure_finanzas_schema(force=False):
    """Crea columnas/tablas que faltan. Idempotente y segura de llamar seguido."""
    global _done
    if _done and not force:
        return
    with _lock:
        if _done and not force:
            return
        if USE_POSTGRES:
            from db import run_setup_sql
            stmts = [f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c} {tpg}" for t, c, tpg, _ in COLUMNAS]
            stmts += [TABLA_MOVIMIENTOS_PG, TABLA_SAAS_CFDI_PG] + INDICES
            run_setup_sql(stmts)
        else:
            cache = {}
            for tabla, col, _, tsq in COLUMNAS:
                if tabla not in cache:
                    cache[tabla] = _sqlite_columnas(tabla)
                if not cache[tabla] or col in cache[tabla]:
                    continue  # tabla inexistente (se crea en otro lado) o ya esta
                try:
                    execute(f"ALTER TABLE {tabla} ADD COLUMN {col} {tsq}")
                    cache[tabla].add(col)
                except Exception as e:
                    logger.warning(f'[FINANZAS] no se pudo agregar {tabla}.{col}: {e}')
            for ddl in [TABLA_MOVIMIENTOS_SQLITE, TABLA_SAAS_CFDI_SQLITE] + INDICES:
                try:
                    execute(ddl)
                except Exception as e:
                    logger.warning(f'[FINANZAS] DDL omitido: {e}')
        _done = True
