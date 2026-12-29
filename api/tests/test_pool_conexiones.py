# -*- coding: utf-8 -*-
"""Cada peticion devuelve su conexion al pool de PostgreSQL.

Con gunicorn + eventlet cada peticion corre en un greenlet propio. Si una
peticion terminaba con la conexion tomada (set_tenant_context la toma al inicio
y algunos endpoints responden sin volver a consultar la base), la conexion se
perdia con el greenlet y nunca volvia al pool: tras unas cuantas peticiones,
"connection pool exhausted" y 500 en todo el panel. Lo encontro el ciclo
completo en navegador contra gunicorn+eventlet.
"""
import threading

import db


def test_la_peticion_no_se_queda_con_la_conexion(client, auth_headers):
    for ruta in ('/api/empresa/pais', '/api/empresa/pais', '/api/billing/planes', '/api/pedidos?limite=1'):
        r = client.get(ruta, headers=auth_headers)
        assert r.status_code < 500, (ruta, r.status_code)
        assert getattr(db._thread_local, 'pg_conn', None) is None, ruta
        assert getattr(db._thread_local, 'pg_emp_id', None) is None, ruta


def test_peticiones_en_hilos_nuevos_no_agotan_el_pool(app, auth_headers):
    """Como los greenlets de eventlet: un hilo nuevo por peticion. Mas peticiones
    que el tamano del pool, ninguna sale con error."""
    errores = []

    def una():
        with app.test_client() as c:
            r = c.get('/api/empresa/pais', headers=auth_headers)
            if r.status_code >= 500:
                errores.append(r.status_code)

    for _ in range(25):
        t = threading.Thread(target=una)
        t.start()
        t.join()
    assert not errores
    if db.USE_POSTGRES and db._pool is not None:
        assert len(db._pool._used) <= 1
