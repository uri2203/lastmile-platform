"""La fecha del negocio, no la del servidor.

El servidor corre en UTC. Mexico esta en UTC-6, asi que de las 18:00 en
adelante `datetime.utcnow().date()` ya devuelve el dia SIGUIENTE. Con eso, el
cobro y los avisos se adelantaban un dia frente al calendario del cliente: una
suscripcion que termina el 23 se tomaba por vencida desde las 18:00 del 22, y
el "proximo cobro" que ve el cliente no coincidia con su propio dia.

Todo lo que sea una fecha de calendario (vencimientos, proximo cobro, dias
restantes, inicio del mes) pasa por aqui. Las comparaciones contra marcas de
tiempo guardadas en UTC NO deben usar esto: mezclar un dia local con horas UTC
corre la ventana seis horas.

La zona se puede cambiar con TZ_NEGOCIO (por ejemplo America/Tijuana).

Lanzamiento mundial (dic-2026): cada empresa tiene su zona (EMPRESAS.
EMP_ZONA_HORARIA, elegida en el alta segun su pais; ver paises.py). Con
emp_id, hoy()/ahora()/inicio_de_mes() usan el calendario de ESA empresa: el
vencimiento de una empresa de Madrid cambia a la medianoche de Madrid, no a la
de la Ciudad de Mexico. Sin emp_id (procesos globales) o para una empresa de
Mexico sin zona guardada, todo sigue exactamente como antes.
"""
import os
from datetime import datetime, timedelta, timezone

TZ_POR_DEFECTO = 'America/Mexico_City'

# Si la imagen no trae la base de zonas horarias (python:slim no la trae; por
# eso `tzdata` esta en requirements), se usa el desfase fijo de la zona del
# centro de Mexico, que desde 2022 ya no cambia con el horario de verano.
_DESFASE_RESPALDO = timedelta(hours=-6)


def zona(emp_id=None):
    """Nombre de la zona horaria del negocio (o de la empresa emp_id)."""
    if emp_id:
        try:
            from paises import config_empresa
            cfg = config_empresa(emp_id)
            if cfg['zona_explicita'] or not cfg['mexico']:
                return cfg['zona_horaria']
        except Exception:
            pass
    return (os.environ.get('TZ_NEGOCIO') or '').strip() or TZ_POR_DEFECTO


def _ahora_utc():
    """Separado a proposito: asi las pruebas pueden fijar el instante."""
    return datetime.now(timezone.utc)


def ahora(emp_id=None):
    """Fecha y hora en la zona del negocio (o de la empresa emp_id)."""
    base = _ahora_utc()
    try:
        from zoneinfo import ZoneInfo
        return base.astimezone(ZoneInfo(zona(emp_id)))
    except Exception:
        # Desfase fijo, pero bien etiquetado: una hora corrida con el letrero
        # "UTC" confunde a cualquiera que la lea en una bitacora.
        return base.astimezone(timezone(_DESFASE_RESPALDO, 'GMT-6'))


def hoy(emp_id=None):
    """El dia de hoy para el negocio (o para la empresa emp_id)."""
    return ahora(emp_id).date()


def inicio_de_mes(emp_id=None):
    """El primero del mes en curso, segun el calendario del negocio o de la empresa."""
    return hoy(emp_id).replace(day=1)
