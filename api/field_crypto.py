"""
Cifrado en reposo de campos sensibles (llaves de PAC / proveedores fiscales).

Llave: FIELD_ENCRYPTION_KEY (una llave Fernet o cualquier texto largo; se
deriva con SHA-256). Si no esta definida se deriva de FLASK_SECRET_KEY. Para
descifrar se prueban ambas, asi que poner FIELD_ENCRYPTION_KEY despues no
rompe lo ya cifrado con la llave derivada (y los valores se re-cifran con la
nueva al guardarse otra vez).

Los valores cifrados llevan el prefijo "enc:v1:". Un valor sin prefijo es
texto en claro de antes de este cambio: se lee tal cual y la migracion
transparente lo cifra.
"""
import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

PREFIX = 'enc:v1:'
MASK_PREFIX = '****'


def _fernet_from(secret, label):
    if not secret:
        return None
    try:
        if label == 'field' and len(secret) == 44:
            return Fernet(secret.encode())
    except (ValueError, TypeError):
        pass
    digest = hashlib.sha256(f'lastmile:{label}:{secret}'.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _keys():
    keys = []
    field = _fernet_from(os.environ.get('FIELD_ENCRYPTION_KEY', ''), 'field')
    if field:
        keys.append(field)
    secret = os.environ.get('FLASK_SECRET_KEY', '')
    if not secret:
        try:
            from flask import current_app
            secret = current_app.config.get('SECRET_KEY') or ''
        except RuntimeError:
            secret = ''
    derived = _fernet_from(secret, 'flask')
    if derived:
        keys.append(derived)
    if not keys:
        raise RuntimeError('Sin llave de cifrado: define FIELD_ENCRYPTION_KEY o FLASK_SECRET_KEY')
    return keys


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value):
    if value is None or value == '' or is_encrypted(value):
        return value
    token = _keys()[0].encrypt(str(value).encode()).decode()
    return PREFIX + token


def decrypt(value):
    if not is_encrypted(value):
        return value
    try:
        return MultiFernet(_keys()).decrypt(value[len(PREFIX):].encode()).decode()
    except InvalidToken:
        print('[CRYPTO] No se pudo descifrar un campo (llave distinta a la usada al cifrar)')
        return None


def mask(value):
    """'****' + ultimos 4 del valor en claro (nunca el valor completo)."""
    plain = decrypt(value)
    if not plain:
        return plain
    plain = str(plain)
    return MASK_PREFIX + (plain[-4:] if len(plain) > 4 else '')


def is_masked(value):
    return isinstance(value, str) and value.startswith(MASK_PREFIX)
