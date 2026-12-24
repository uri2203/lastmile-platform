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
"""
import os
from datetime import datetime, timedelta, timezone

TZ_POR_DEFECTO = 'America/Mexico_City'

# Si la imagen no trae la base de zonas horarias (python:slim no la trae; por
# eso `tzdata` esta en requirements), se usa el desfase fijo de la zona del
# centro de Mexico, que desde 2022 ya no cambia con el horario de verano.
_DESFASE_RESPALDO = timedelta(hours=-6)


def zona():
    """Nombre de la zona horaria del negocio."""
    return (os.environ.get('TZ_NEGOCIO') or '').strip() or TZ_POR_DEFECTO


def _ahora_utc():
    """Separado a proposito: asi las pruebas pueden fijar el instante."""
    return datetime.now(timezone.utc)


def ahora():
    """Fecha y hora en la zona del negocio."""
    base = _ahora_utc()
    try:
        from zoneinfo import ZoneInfo
        return base.astimezone(ZoneInfo(zona()))
    except Exception:
        # Desfase fijo, pero bien etiquetado: una hora corrida con el letrero
        # "UTC" confunde a cualquiera que la lea en una bitacora.
        return base.astimezone(timezone(_DESFASE_RESPALDO, 'GMT-6'))


def hoy():
    """El dia de hoy para el negocio."""
    return ahora().date()


def inicio_de_mes():
    """El primero del mes en curso, segun el calendario del negocio."""
    return hoy().replace(day=1)
