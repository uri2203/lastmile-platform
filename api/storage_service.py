"""
LAST MILE DELIVERY - Storage Service
Sube comprobantes de entrega (foto/firma) a Supabase Storage via su API REST.
No usa el SDK oficial (supabase-py) para no agregar una dependencia nueva --
`requests` ya es dependencia del proyecto y la API de Storage es simple.

Las evidencias tienen datos personales (domicilio, rostro, firma): el bucket
es PRIVADO. En la base se guarda una referencia estable `sb://<bucket>/<ruta>`
y al consultarla se genera una URL firmada de vida corta
(firmar_url / firmar_referencias). Las URLs publicas viejas
(/object/public/...) tambien se firman, para que sigan viendose cuando el
bucket se pase a privado.
"""
import os
import base64
import logging
import uuid
from urllib.parse import unquote

logger = logging.getLogger('lastmile.storage')

SUPABASE_URL = os.environ.get('SUPABASE_URL', '').rstrip('/')
# Puede ser una service_role key clasica (JWT, "eyJ...") o una API key nueva
# de Supabase ("sb_secret_..."). Para el endpoint de Storage, ambas se mandan
# solo en el header `apikey` -- mandar tambien `Authorization: Bearer` rompe
# la subida con las keys nuevas ("Invalid Compact JWS", porque Storage intenta
# decodificarla como JWT para RLS y el formato sb_secret_ no lo es).
SUPABASE_SERVICE_KEY = os.environ.get('SUPABASE_SERVICE_KEY', '')
BUCKET = os.environ.get('SUPABASE_EVIDENCIA_BUCKET', 'entregas-evidencia')
# Vida de las URLs firmadas (segundos). Corta a proposito.
SIGNED_URL_TTL = int(os.environ.get('EVIDENCIA_URL_TTL', '300') or 300)
# Tope por archivo ya decodificado. La app comprime a ~1280 px / calidad 0.5.
MAX_EVIDENCIA_BYTES = int(os.environ.get('EVIDENCIA_MAX_BYTES', str(4 * 1024 * 1024)) or 4 * 1024 * 1024)
TIPOS_PERMITIDOS = ('image/jpeg', 'image/png')
REF_PREFIX = 'sb://'

ENABLED = bool(SUPABASE_URL and SUPABASE_SERVICE_KEY)
if ENABLED:
    logger.info(f'[STORAGE] Supabase Storage configurado (bucket privado={BUCKET})')
else:
    logger.info('[STORAGE] SUPABASE_URL/SUPABASE_SERVICE_KEY no configurados - evidencia se guarda solo como referencia local')


def _tipo_real(file_bytes):
    """Tipo segun los bytes (no segun lo que diga el cliente)."""
    if file_bytes[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if file_bytes[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    return None


def validar_imagen(file_b64, content_type):
    """Decodifica y valida una evidencia. Devuelve (bytes, tipo, error)."""
    ct = (content_type or 'image/jpeg').split(';')[0].strip().lower()
    if ct == 'image/jpg':
        ct = 'image/jpeg'
    if ct not in TIPOS_PERMITIDOS:
        return None, None, 'Solo se aceptan imagenes JPEG o PNG'
    if not file_b64:
        return None, None, 'Archivo vacio'
    # Rechazo temprano por tamano sin decodificar todo (base64 ~ 4/3).
    if len(file_b64) > (MAX_EVIDENCIA_BYTES * 4) // 3 + 8:
        return None, None, f'La imagen excede {MAX_EVIDENCIA_BYTES // (1024 * 1024)} MB'
    try:
        file_bytes = base64.b64decode(file_b64, validate=False)
    except Exception:
        return None, None, 'base64 invalido'
    if not file_bytes:
        return None, None, 'Archivo vacio'
    if len(file_bytes) > MAX_EVIDENCIA_BYTES:
        return None, None, f'La imagen excede {MAX_EVIDENCIA_BYTES // (1024 * 1024)} MB'
    real = _tipo_real(file_bytes)
    if real is None:
        return None, None, 'El archivo no es una imagen JPEG o PNG valida'
    return file_bytes, real, None


def upload_evidencia(file_b64, content_type, emp_id, ent_id, tipo='foto'):
    """Sube una foto o firma (base64, sin el prefijo data:...;base64,) al
    bucket privado. Devuelve la referencia `sb://bucket/ruta` o None si el
    storage no esta configurado, el archivo no es valido o la subida falla --
    el caller debe seguir funcionando (best-effort)."""
    if not ENABLED or not file_b64:
        return None
    file_bytes, ct, err = validar_imagen(file_b64, content_type)
    if err:
        logger.warning(f'[STORAGE] Evidencia rechazada: {err}')
        return None

    ext = 'png' if ct == 'image/png' else 'jpg'
    pref = 'firma' if tipo == 'firma' else 'ent'
    filename = f'emp{emp_id}/{pref}{ent_id}_{uuid.uuid4().hex[:12]}.{ext}'

    try:
        import requests
        resp = requests.post(
            f'{SUPABASE_URL}/storage/v1/object/{BUCKET}/{filename}',
            headers={
                'apikey': SUPABASE_SERVICE_KEY,
                'Content-Type': ct,
                'x-upsert': 'false',
            },
            data=file_bytes,
            timeout=20
        )
        if resp.status_code in (200, 201):
            return f'{REF_PREFIX}{BUCKET}/{filename}'
        logger.warning(f'[STORAGE] Upload fallo ({resp.status_code}): {resp.text[:200]}')
    except Exception as e:
        logger.warning(f'[STORAGE] Upload exception: {str(e)}')
    return None


def _bucket_y_ruta(ref):
    """(bucket, ruta) de una referencia sb://, de una URL publica vieja o de
    una URL firmada de este mismo Supabase; None si no es nuestra."""
    if not ref or not isinstance(ref, str):
        return None
    if ref.startswith(REF_PREFIX):
        resto = ref[len(REF_PREFIX):]
    else:
        resto = None
        for marca in ('/storage/v1/object/public/', '/storage/v1/object/sign/'):
            if SUPABASE_URL and ref.startswith(SUPABASE_URL + marca):
                resto = unquote(ref[len(SUPABASE_URL + marca):].split('?', 1)[0])
                break
        if resto is None:
            return None
    if '/' not in resto:
        return None
    bucket, ruta = resto.split('/', 1)
    if not bucket or not ruta or '..' in ruta:
        return None
    return bucket, ruta


def es_referencia_storage(valor):
    return _bucket_y_ruta(valor) is not None


def referencia_estable(valor):
    """Convierte una URL firmada/publica de nuestro storage a `sb://bucket/ruta`
    (lo que se guarda en la base: las URLs firmadas caducan). Cualquier otro
    valor se devuelve igual."""
    br = _bucket_y_ruta(valor)
    if br:
        return f'{REF_PREFIX}{br[0]}/{br[1]}'
    return valor


def firmar_url(ref, expires_in=None):
    """URL firmada de vida corta para una evidencia. Devuelve None si no se
    puede firmar (storage sin configurar o la referencia no es de aqui)."""
    br = _bucket_y_ruta(ref)
    if not br or not ENABLED:
        return None
    bucket, ruta = br
    try:
        import requests
        resp = requests.post(
            f'{SUPABASE_URL}/storage/v1/object/sign/{bucket}/{ruta}',
            headers={'apikey': SUPABASE_SERVICE_KEY, 'Content-Type': 'application/json'},
            json={'expiresIn': int(expires_in or SIGNED_URL_TTL)},
            timeout=10,
        )
        if resp.status_code in (200, 201):
            signed = (resp.json() or {}).get('signedURL') or (resp.json() or {}).get('signedUrl')
            if signed:
                if signed.startswith('http'):
                    return signed
                if not signed.startswith('/storage/v1'):
                    signed = '/storage/v1' + (signed if signed.startswith('/') else '/' + signed)
                return SUPABASE_URL + signed
        logger.warning(f'[STORAGE] Firma fallo ({resp.status_code})')
    except Exception as e:
        logger.warning(f'[STORAGE] Firma exception: {str(e)}')
    return None


def firmar_referencias(valores):
    """Convierte referencias de evidencia a URLs firmadas; deja pasar URLs
    http(s) ajenas a nuestro storage y omite lo que no se pueda firmar."""
    out = []
    for v in valores or []:
        if es_referencia_storage(v):
            url = firmar_url(v)
            if url:
                out.append(url)
        elif isinstance(v, str) and v.startswith(('http://', 'https://')):
            out.append(v)
        elif isinstance(v, str) and v.startswith(('data:image/jpeg;base64,', 'data:image/png;base64,',
                                                 'data:image/webp;base64,')):
            # Respaldo de #49: sin Storage la evidencia se guarda como data URL.
            out.append(v)
    return out


# ========================================
# DOCUMENTOS PRIVADOS (CFDI: PDF de facturas)
# ========================================
# Las facturas llevan datos fiscales del receptor: van a un bucket PRIVADO y se
# sirven solo a traves de la API (que valida rol y tenant), nunca con URL publica.
CFDI_BUCKET = os.environ.get('SUPABASE_CFDI_BUCKET', 'cfdi-facturas')
PRIVATE_PREFIX = 'supabase:'


def upload_privado(data, content_type, path, bucket=None):
    """Sube bytes a un bucket privado. Devuelve la referencia interna
    'supabase:<bucket>/<path>' o None si el storage no esta configurado o falla."""
    if not ENABLED or not data:
        return None
    bucket = bucket or CFDI_BUCKET
    try:
        import requests
        resp = requests.post(
            f'{SUPABASE_URL}/storage/v1/object/{bucket}/{path}',
            headers={'apikey': SUPABASE_SERVICE_KEY, 'Content-Type': content_type, 'x-upsert': 'true'},
            data=data, timeout=20)
        if resp.status_code in (200, 201):
            return f'{PRIVATE_PREFIX}{bucket}/{path}'
        logger.warning(f'[STORAGE] Upload privado fallo ({resp.status_code}): {resp.text[:200]}')
    except Exception as e:
        logger.warning(f'[STORAGE] Upload privado exception: {str(e)}')
    return None


def download_privado(ref):
    """Descarga un objeto subido con upload_privado(). Devuelve bytes o None."""
    if not ENABLED or not ref or not str(ref).startswith(PRIVATE_PREFIX):
        return None
    path = str(ref)[len(PRIVATE_PREFIX):]
    try:
        import requests
        resp = requests.get(f'{SUPABASE_URL}/storage/v1/object/{path}',
                            headers={'apikey': SUPABASE_SERVICE_KEY}, timeout=20)
        if resp.status_code == 200:
            return resp.content
        logger.warning(f'[STORAGE] Download privado fallo ({resp.status_code})')
    except Exception as e:
        logger.warning(f'[STORAGE] Download privado exception: {str(e)}')
    return None
