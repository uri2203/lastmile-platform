"""
Tokens de tracking del cliente final (CLIENTE_FINAL.CLIF_TOKEN_TRACKING).

El link que mandan las notificaciones es /tracking?token=<token>: la pagina
de tracking lo valida contra PED_ID y EMP_ID (y el WebSocket del pedido solo
acepta ese token). Antes el link llevaba el PED_ID interno y la pagina
buscaba por PED_NUMERO, asi que nunca encontraba el pedido.
"""
import secrets

from db import query, execute


def get_tracking_token(emp_id, ped_id):
    rows = query('SELECT CLIF_TOKEN_TRACKING FROM CLIENTE_FINAL WHERE EMP_ID = ? AND PED_ID = ? '
                 'AND CLIF_TOKEN_TRACKING IS NOT NULL ORDER BY CLIF_ID DESC LIMIT 1', [int(emp_id), int(ped_id)])
    return rows[0]['CLIF_TOKEN_TRACKING'] if rows else None


def ensure_tracking_token(emp_id, ped_id, nombre=None, telefono=None, email=None):
    """Devuelve el token de tracking del pedido (lo crea si no existe). El
    pedido debe ser del tenant; si no, devuelve None."""
    if emp_id is None or ped_id is None:
        return None
    ped = query('SELECT PED_ID, PED_CLIENTE_NOMBRE, PED_CLIENTE_TELEFONO, PED_CLIENTE_EMAIL FROM PEDIDOS '
                'WHERE PED_ID = ? AND EMP_ID = ?', [int(ped_id), int(emp_id)])
    if not ped:
        return None
    tok = get_tracking_token(emp_id, ped_id)
    if tok:
        return tok
    tok = secrets.token_hex(32)
    p = ped[0]
    execute('INSERT INTO CLIENTE_FINAL (EMP_ID, PED_ID, CLIF_NOMBRE, CLIF_TELEFONO, CLIF_EMAIL, CLIF_TOKEN_TRACKING) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            [int(emp_id), int(ped_id), nombre or p.get('PED_CLIENTE_NOMBRE'), telefono or p.get('PED_CLIENTE_TELEFONO'),
             email or p.get('PED_CLIENTE_EMAIL'), tok])
    return tok


def order_for_token(token):
    """(PED_ID, EMP_ID, fila CLIENTE_FINAL) para un token valido cuyo pedido
    existe en el mismo tenant, o None."""
    if not token or not isinstance(token, str) or len(token) > 128:
        return None
    rows = query('SELECT CF.* FROM CLIENTE_FINAL CF JOIN PEDIDOS P ON P.PED_ID = CF.PED_ID AND P.EMP_ID = CF.EMP_ID '
                 'WHERE CF.CLIF_TOKEN_TRACKING = ?', [token])
    if not rows:
        return None
    return int(rows[0]['PED_ID']), int(rows[0]['EMP_ID']), rows[0]
