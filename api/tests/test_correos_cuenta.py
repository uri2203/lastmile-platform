"""Los correos de cuenta (verificación y recuperación de contraseña) sí se mandan.

Antes server.py hacía `from notification_service import email_service`, nombre
que no existía: el ImportError quedaba tragado por un try/except y ningún correo
de verificación ni de recuperación salía nunca.
"""
from unittest import mock


def test_email_service_existe_y_es_el_de_notificaciones():
    import notification_service
    assert notification_service.email_service is notification_service.notification_service.email


def test_recuperar_contrasena_manda_el_correo(client, _seed):
    from db import query
    # Una cuenta ACTIVA (la recuperacion no se manda a cuentas cerradas) y en
    # orden fijo: sin ORDER BY, Postgres devolvia a veces una cuenta dada de
    # baja por otra prueba y esta fallaba segun el orden de la suite.
    fila = query("SELECT USU_EMAIL FROM USUARIOS WHERE USU_EMAIL IS NOT NULL AND USU_EMAIL <> '' "
                 "AND COALESCE(USU_ACTIVO,'S')='S' ORDER BY USU_ID LIMIT 1")
    assert fila, 'la semilla debe tener al menos un usuario con correo'
    row = fila[0]
    email = row.get('USU_EMAIL') or row.get('usu_email')
    import notification_service
    with mock.patch.object(notification_service.email_service, 'send',
                           return_value={'success': True}) as enviar:
        res = client.post('/api/auth/forgot-password', json={'email': email})
    assert res.status_code == 200
    assert enviar.called, 'el correo de recuperación no se intentó mandar'
    assert enviar.call_args.kwargs['to'] == email
