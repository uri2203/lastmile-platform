# -*- coding: utf-8 -*-
"""Reglas de cotizacion compartidas por el panel, el portal y las apps.

Prioridad URGENTE: la web promete "Urgente (+$50)" y un "Recargo Urgente ($)"
configurable. Cada tarifa de Zonas y tarifas guarda su recargo
(ZTA_RECARGO_URGENTE, 50 por defecto); sin tarifas configuradas se usa el
mismo valor por defecto.
"""

RECARGO_URGENTE_DEFAULT = 50.0
PRIORIDADES_URGENTES = ('URGENTE', 'URGENT', 'CRITICA')


def es_urgente(prioridad):
    return str(prioridad or '').strip().upper() in PRIORIDADES_URGENTES


def _a_monto(valor):
    try:
        monto = float(valor)
    except (TypeError, ValueError):
        return None
    if monto != monto or monto in (float('inf'), float('-inf')):
        return None
    return max(0.0, round(monto, 2))


def recargo_urgente_de_entrada(valor):
    """Lo que captura el panel; vacio o invalido -> el recargo por defecto."""
    if valor is None or valor == '':
        return RECARGO_URGENTE_DEFAULT
    monto = _a_monto(valor)
    return RECARGO_URGENTE_DEFAULT if monto is None else monto


def recargo_urgente_de_tarifa(fila):
    """Recargo guardado en una fila de ZONA_TARIFAS (None -> por defecto)."""
    if not fila:
        return RECARGO_URGENTE_DEFAULT
    valor = fila.get('ZTA_RECARGO_URGENTE')
    if valor is None:
        return RECARGO_URGENTE_DEFAULT
    monto = _a_monto(valor)
    return RECARGO_URGENTE_DEFAULT if monto is None else monto
