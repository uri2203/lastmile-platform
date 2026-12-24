"""Un token basura no puede costar un error 500.

PyJWT 2.13.0 (la version que estaba fijada) soltaba `RecursionError` al leer la
cabecera de un token muy anidado. `RecursionError` NO hereda de `PyJWTError`,
asi que el `except jwt.PyJWTError` de auth.decode_token no lo atrapaba y subia
hasta Flask: respuesta 500.

Por el encabezado Authorization no se alcanzaba (hacen falta ~16,900 niveles, o
sea un token de 44 KB, y gunicorn corta los encabezados en 8,190 bytes), pero
/api/auth/refresh recibe el token en el CUERPO, que no tiene ese tope: una
peticion anonima bastaba. Medido: 500 con 2.13.0, 401 con 2.15.1.
"""
import base64
import io
import os
import re

import jwt
import pytest

# Profundidad medida a la que PyJWT 2.13.0 desbordaba la pila.
NIVELES = 16913


def _token_anidado(niveles=NIVELES):
    def b64(crudo):
        return base64.urlsafe_b64encode(crudo).rstrip(b'=')
    cabecera = b'[' * niveles + b']' * niveles
    return b'.'.join([b64(cabecera), b64(b'{}'), b64(b'x')]).decode()


def test_la_libreria_no_desborda_la_pila():
    """Si alguien baja la version de PyJWT, esto lo caza aqui y no en produccion."""
    try:
        jwt.decode(_token_anidado(), 'secreto_de_prueba', algorithms=['HS256'])
    except jwt.PyJWTError:
        pass  # Lo esperado: un error que el codigo si atrapa.
    except RecursionError:
        pytest.fail('PyJWT %s desborda la pila: el except del proyecto no lo atrapa' % jwt.__version__)


def test_refresh_con_token_anidado_responde_401_no_500(client):
    """El camino real: el token viaja en el cuerpo, sin iniciar sesion."""
    r = client.post('/api/auth/refresh', json={'refresh_token': _token_anidado()})
    assert r.status_code < 500, 'una peticion anonima no puede provocar un %s' % r.status_code
    assert r.status_code == 401, 'se esperaba 401, llego %s' % r.status_code


def test_el_token_anidado_tampoco_rompe_por_el_encabezado(client):
    """Mas corto, para que quepa en un encabezado: tiene que salir 401 igual."""
    r = client.get('/api/pedidos',
                   headers={'Authorization': 'Bearer ' + _token_anidado(2000)})
    assert r.status_code == 401, 'se esperaba 401, llego %s' % r.status_code


def test_pyjwt_queda_fijado_en_una_version_con_el_arreglo():
    """El arreglo es la version: que no vuelva a bajar sin que nadie lo note."""
    ruta = os.path.join(os.path.dirname(__file__), '..', 'requirements.txt')
    texto = io.open(ruta, encoding='utf-8').read()
    m = re.search(r'^PyJWT==(\d+)\.(\d+)\.(\d+)', texto, flags=re.M)
    assert m, 'PyJWT tiene que ir fijado a una version exacta en requirements.txt'
    mayor, menor = int(m.group(1)), int(m.group(2))
    assert (mayor, menor) >= (2, 14), \
        'PyJWT %s es anterior al arreglo del desbordamiento de pila' % m.group(0)
