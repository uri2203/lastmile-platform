"""
Migraciones idempotentes de apps moviles, contra entrega, avisos y baja de
cuenta. Corren al arrancar en SQLite (dev/pruebas) y en PostgreSQL
(produccion). Cada sentencia es independiente: si una falla (p. ej. la
columna ya existe) las demas siguen.
"""
from db import USE_POSTGRES, execute, run_setup_sql


def _columnas_sqlite(tabla):
    from db import query
    try:
        return {str(r.get('name') or r.get('NAME') or '').upper() for r in query(f'PRAGMA table_info({tabla})')}
    except Exception:
        return set()


_COLUMNAS = [
    ('DRIVER_CASH_HOLDINGS', 'CASH_MONTO_ESPERADO', 'REAL'),
    ('DRIVER_CASH_HOLDINGS', 'CASH_DIFERENCIA', 'REAL DEFAULT 0'),
    ('DRIVER_CASH_HOLDINGS', 'CASH_USUARIO', 'TEXT'),
    ('DRIVER_CASH_HOLDINGS', 'CASH_SETTLE_ID', 'INTEGER'),
    ('DRIVER_SETTLEMENTS', 'SETTLE_DIFERENCIA', 'REAL DEFAULT 0'),
    ('PEDIDOS', 'PED_DISTANCIA_KM', 'REAL'),
    ('USUARIOS', 'USU_FECHA_BAJA', 'TEXT'),
]

# Cobros repetidos que dejo el bug (mismo pedido cobrado varias veces y aun
# sin depositar): se marcan DUPLICADO para que no se sumen dos veces; no se
# borran para conservar la evidencia.
_MARCAR_DUPLICADOS = (
    "UPDATE DRIVER_CASH_HOLDINGS SET CASH_ESTADO='DUPLICADO' "
    "WHERE COALESCE(CASH_ESTADO,'HOLDING')='HOLDING' AND HOLDING_ID NOT IN "
    "(SELECT MIN(HOLDING_ID) FROM DRIVER_CASH_HOLDINGS GROUP BY PED_ID)"
)
# Un cobro activo por pedido.
_UNIQUE_COBRO = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_cash_holdings_ped ON DRIVER_CASH_HOLDINGS(PED_ID) "
    "WHERE CASH_ESTADO <> 'DUPLICADO'"
)


def _tablas(pg):
    pk = 'SERIAL PRIMARY KEY' if pg else 'INTEGER PRIMARY KEY AUTOINCREMENT'
    ts = 'TIMESTAMP DEFAULT NOW()' if pg else "TEXT DEFAULT (datetime('now'))"
    return [
        f"""CREATE TABLE IF NOT EXISTS WHATSAPP_VENTANA (
            WAV_TELEFONO TEXT PRIMARY KEY,
            WAV_ULTIMO_ENTRANTE {'TIMESTAMP' if pg else 'TEXT'})""",
        f"""CREATE TABLE IF NOT EXISTS MOBILE_PUSH_TOKENS (
            id {pk}, emp_id INTEGER, usu_id INTEGER,
            push_token TEXT, platform TEXT, role TEXT, created_at {ts})""",
        f"""CREATE TABLE IF NOT EXISTS PUSH_SUBSCRIPTIONS (
            id {pk}, emp_id INTEGER, user_id TEXT,
            endpoint TEXT, p256dh TEXT, auth TEXT, created_at {ts})""",
        "CREATE INDEX IF NOT EXISTS ix_push_subs_emp_user ON PUSH_SUBSCRIPTIONS(emp_id, user_id)",
        "CREATE INDEX IF NOT EXISTS ix_mobile_push_emp_usu ON MOBILE_PUSH_TOKENS(emp_id, usu_id)",
    ]


def ensure_esquema_movil():
    if USE_POSTGRES:
        stmts = [f'ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c} {d}' for t, c, d in _COLUMNAS]
        stmts += _tablas(True) + [_MARCAR_DUPLICADOS, _UNIQUE_COBRO]
        run_setup_sql(stmts)
        return
    for t, c, d in _COLUMNAS:
        if c.upper() not in _columnas_sqlite(t):
            try:
                execute(f'ALTER TABLE {t} ADD COLUMN {c} {d}')
            except Exception:
                pass
    for stmt in _tablas(False) + [_MARCAR_DUPLICADOS, _UNIQUE_COBRO]:
        try:
            execute(stmt)
        except Exception as e:
            print(f'[DB] esquema movil: {e}')
