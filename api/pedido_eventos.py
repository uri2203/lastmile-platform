"""
LAST MILE DELIVERY - Flujo comun de eventos de un pedido.

Un solo lugar para lo que debe pasar cuando un pedido cambia de estado o se
cobra en efectivo, sin importar quien lo dispare (panel web, PWA del chofer o
app nativa):
- lista blanca de estados y transiciones validas para el chofer,
- sincronizar la fila ENTREGAS (la que lee el panel del chofer),
- avisar al cliente por correo/SMS/WhatsApp y push (Expo + Web Push),
- registrar el cobro contra entrega (COD) validado contra el monto del servidor.
"""
import logging
from datetime import datetime

from db import query, execute, USE_POSTGRES

logger = logging.getLogger('lastmile.pedidos')

# ----------------------------------------------------------------------------
# Estados
# ----------------------------------------------------------------------------
ESTADOS_PEDIDO = ('PENDIENTE', 'ASIGNADO', 'RECOLECTADO', 'EN_RUTA', 'ENTREGADO',
                  'FALLIDO', 'NO_ENTREGADO', 'DEVUELTO', 'CANCELADO')
ESTADOS_FINALES = ('ENTREGADO', 'CANCELADO', 'DEVUELTO')
_FALLA = {'FALLIDO', 'NO_ENTREGADO'}
TRANSICIONES_CHOFER = {
    'PENDIENTE': {'ASIGNADO', 'RECOLECTADO', 'EN_RUTA', 'ENTREGADO'} | _FALLA,
    'ASIGNADO': {'RECOLECTADO', 'EN_RUTA', 'ENTREGADO'} | _FALLA,
    'RECOLECTADO': {'EN_RUTA', 'ENTREGADO'} | _FALLA,
    'EN_RUTA': {'ENTREGADO'} | _FALLA,
    # Reintento de una entrega que fallo
    'FALLIDO': {'EN_RUTA'},
    'NO_ENTREGADO': {'EN_RUTA'},
}
# Estados que puede dejar un chofer al reportar un problema.
ESTADOS_REPORTE_CHOFER = ('FALLIDO', 'NO_ENTREGADO')

# Formas de pago que el chofer cobra en efectivo al entregar.
FORMAS_PAGO_EFECTIVO = ('EFECTIVO', 'COD', 'CONTRA_ENTREGA', 'CONTRAENTREGA', 'CASH')
ESTATUS_PAGO_LIQUIDADO = ('COBRADO', 'PAGADO')
TOLERANCIA_COBRO = 0.01


def normalizar_estado(estado):
    return str(estado or '').strip().upper()


def es_forma_pago_efectivo(forma_pago):
    """La app chofer manda 'COD' y el backend guarda 'EFECTIVO': ambas son
    contra entrega."""
    return str(forma_pago or '').strip().upper().replace(' ', '_') in FORMAS_PAGO_EFECTIVO


def validar_estado(estado):
    """Devuelve el error (str) si el estado no esta en la lista blanca."""
    if normalizar_estado(estado) not in ESTADOS_PEDIDO:
        return f"Estado invalido. Validos: {', '.join(ESTADOS_PEDIDO)}"
    return None


def validar_transicion_chofer(actual, nuevo):
    """Devuelve el error (str) si un chofer no puede pasar de `actual` a `nuevo`."""
    err = validar_estado(nuevo)
    if err:
        return err
    actual = normalizar_estado(actual) or 'PENDIENTE'
    nuevo = normalizar_estado(nuevo)
    if nuevo not in TRANSICIONES_CHOFER.get(actual, set()):
        return f'No se puede pasar de {actual} a {nuevo}'
    return None


# ----------------------------------------------------------------------------
# ENTREGAS
# ----------------------------------------------------------------------------
def sincronizar_entrega(emp_id, ped_id, estado, evidencia=None, notas=None, cho_id=None):
    """Deja la fila ENTREGAS del pedido en el mismo estado que el pedido (lo
    hacia solo el panel web; la app nativa dejaba ENTREGAS en PENDIENTE)."""
    estado = normalizar_estado(estado)
    now_sql = 'NOW()' if USE_POSTGRES else "datetime('now')"
    try:
        filas = query("SELECT ENT_ID, CHO_ID FROM ENTREGAS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        if not filas and cho_id:
            execute("INSERT INTO ENTREGAS (EMP_ID, PED_ID, CHO_ID, ENT_ESTADO) VALUES (?, ?, ?, 'PENDIENTE')",
                    [emp_id, ped_id, cho_id])
            filas = query("SELECT ENT_ID, CHO_ID FROM ENTREGAS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        for f in filas:
            ent_id = f['ENT_ID']
            if estado == 'ENTREGADO':
                if evidencia:
                    execute(f"UPDATE ENTREGAS SET ENT_ESTADO='ENTREGADO', ENT_FECHA_LLEGADA={now_sql}, "
                            "ENT_EVIDENCIA=? WHERE ENT_ID=?", [evidencia, ent_id])
                else:
                    execute(f"UPDATE ENTREGAS SET ENT_ESTADO='ENTREGADO', ENT_FECHA_LLEGADA={now_sql} "
                            "WHERE ENT_ID=?", [ent_id])
            elif estado in _FALLA:
                execute("UPDATE ENTREGAS SET ENT_ESTADO='NO_ENTREGADO', ENT_NOTAS=? WHERE ENT_ID=?",
                        [notas or estado, ent_id])
            elif estado in ('CANCELADO', 'DEVUELTO'):
                execute("UPDATE ENTREGAS SET ENT_ESTADO=? WHERE ENT_ID=?", [estado, ent_id])
            elif estado in ('ASIGNADO', 'RECOLECTADO', 'EN_RUTA', 'PENDIENTE'):
                # El panel del chofer trabaja con ENT_ESTADO='PENDIENTE' para
                # todo lo que aun no termina (incluye en ruta).
                if cho_id and f.get('CHO_ID') != cho_id:
                    execute("UPDATE ENTREGAS SET ENT_ESTADO='PENDIENTE', CHO_ID=? WHERE ENT_ID=?", [cho_id, ent_id])
                else:
                    execute("UPDATE ENTREGAS SET ENT_ESTADO='PENDIENTE' WHERE ENT_ID=?", [ent_id])
    except Exception as e:
        logger.warning(f'sincronizar_entrega error ped={ped_id}: {e}')


# ----------------------------------------------------------------------------
# Notificaciones
# ----------------------------------------------------------------------------
def notificar_cambio_estado(emp_id, ped_id, estado, razon=None):
    """Avisos del cambio de estado: correo/SMS/WhatsApp (plantillas) y push
    Expo + Web Push SOLO al cliente dueno del pedido; al chofer cuando sale a
    ruta. Mismo flujo para panel web, PWA y app nativa. Best-effort."""
    estado = normalizar_estado(estado)
    resultado = {}
    try:
        from notification_service import notification_service, send_push_to_clientes
    except Exception as e:
        logger.warning(f'notification_service no disponible: {e}')
        return resultado
    try:
        pedido = query("SELECT CHO_ID, CLI_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_DESTINO_DIR "
                       "FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
        if not pedido:
            return resultado
        p = pedido[0]
        chofer_id = p.get('CHO_ID')
        cli_id = p.get('CLI_ID')
        numero = p.get('PED_NUMERO') or f'#{ped_id}'
        destino = p.get('PED_DESTINO_DIR') or ''

        if estado == 'EN_RUTA':
            ch = query("SELECT CHO_NOMBRE FROM CHOFERES WHERE CHO_ID=? AND EMP_ID=?",
                       [chofer_id, emp_id]) if chofer_id else None
            chofer_name = (ch[0].get('CHO_NOMBRE') if ch else None) or 'Chofer'
            resultado['cliente'] = notification_service.send(
                'pedido_en_ruta', ped_id, emp_id, cli_id=cli_id,
                extra={'chofer': chofer_name, 'destino': destino})
            if chofer_id:
                resultado['chofer'] = notification_service.send(
                    'pedido_asignado_chofer', ped_id, emp_id, chofer_id=chofer_id,
                    extra={'cliente': p.get('PED_CLIENTE_NOMBRE') or '', 'origen': '', 'destino': destino})
            send_push_to_clientes(emp_id, 'Tu pedido va en camino', f'{numero}: {chofer_name} esta en ruta', ped_id,
                                  clave='en_ruta', vars={'numero': numero, 'chofer': chofer_name})
        elif estado == 'ENTREGADO':
            resultado['cliente'] = notification_service.send(
                'pedido_entregado', ped_id, emp_id, cli_id=cli_id,
                extra={'fecha_entrega': datetime.now().strftime('%d/%m/%Y %H:%M'), 'destino': destino})
            send_push_to_clientes(emp_id, 'Pedido entregado', f'{numero} fue entregado', ped_id,
                                  clave='entregado', vars={'numero': numero})
        elif estado == 'CANCELADO':
            resultado['cliente'] = notification_service.send(
                'pedido_cancelado', ped_id, emp_id, cli_id=cli_id,
                extra={'razon': razon or 'Sin especificar'})
            send_push_to_clientes(emp_id, 'Pedido cancelado', f'{numero} fue cancelado', ped_id,
                                  clave='cancelado', vars={'numero': numero})
        elif estado in _FALLA:
            send_push_to_clientes(emp_id, 'Intento de entrega fallido',
                                  f'{numero}: no se pudo entregar{(" - " + razon) if razon else ""}', ped_id,
                                  clave='fallido' if not razon else 'fallido_razon',
                                  vars={'numero': numero, 'razon': razon or ''})
    except Exception as e:
        logger.warning(f'notificar_cambio_estado error ped={ped_id}: {e}')
    return resultado


# ----------------------------------------------------------------------------
# Contra entrega (COD)
# ----------------------------------------------------------------------------
class CobroError(Exception):
    def __init__(self, mensaje, status=400, codigo=None):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status = status
        self.codigo = codigo


def _a_monto(valor):
    try:
        monto = round(float(valor), 2)
    except (TypeError, ValueError):
        return None
    if monto != monto or monto <= 0 or monto > 10_000_000:  # NaN / negativos / absurdos
        return None
    return monto


def cobro_ya_registrado(emp_id, ped_id):
    try:
        rows = query("SELECT HOLDING_ID FROM DRIVER_CASH_HOLDINGS WHERE PED_ID=? AND EMP_ID=? "
                     "AND COALESCE(CASH_ESTADO,'HOLDING') <> 'DUPLICADO'", [ped_id, emp_id])
    except Exception:
        rows = []
    return bool(rows)


def registrar_cobro_contraentrega(emp_id, ped_id, monto, usuario, rol, cho_id_actor=None, notas=''):
    """Registra el efectivo cobrado al entregar un pedido contra entrega.

    Reglas (las mismas para el panel, la PWA y la app nativa):
    - el pedido es del tenant y su forma de pago es efectivo/COD;
    - un chofer solo cobra pedidos asignados a el (cho_id_actor);
    - un pedido se cobra una sola vez (UNIQUE(PED_ID) en DRIVER_CASH_HOLDINGS);
    - el monto esperado sale del servidor (PED_COSTO_TOTAL); si lo cobrado no
      cuadra se registra igual lo que el chofer trae en la mano y se abre una
      incidencia DIFERENCIA_COBRO para que operacion lo revise.
    Lanza CobroError(mensaje, status) si no procede."""
    monto = _a_monto(monto)
    if monto is None:
        raise CobroError('Monto invalido', 400)
    rows = query("SELECT * FROM PEDIDOS WHERE PED_ID=? AND EMP_ID=?", [ped_id, emp_id])
    if not rows:
        raise CobroError('Pedido no encontrado', 404)
    pedido = rows[0]
    cho_id = pedido.get('CHO_ID')
    if rol == 'chofer':
        if not cho_id_actor or cho_id != cho_id_actor:
            raise CobroError('No autorizado: este pedido no esta asignado a tu perfil de chofer', 403)
    if not cho_id:
        raise CobroError('Pedido sin chofer asignado', 400)
    if not es_forma_pago_efectivo(pedido.get('PED_FORMA_PAGO') or 'EFECTIVO'):
        raise CobroError(f"El pedido no es contra entrega (forma de pago {pedido.get('PED_FORMA_PAGO')})", 400,
                         'NO_ES_COD')
    if (str(pedido.get('PED_PAGO_ESTATUS') or '').upper() in ESTATUS_PAGO_LIQUIDADO
            or cobro_ya_registrado(emp_id, ped_id)):
        raise CobroError('Este pedido ya tiene un cobro registrado', 409, 'YA_COBRADO')

    esperado = round(float(pedido.get('PED_COSTO_TOTAL') or 0), 2)
    diferencia = round(monto - esperado, 2)
    # El efectivo se cobra en la moneda del pedido (la de la empresa).
    moneda = str(pedido.get('PED_MONEDA') or '').upper()
    if not moneda:
        from paises import moneda_empresa
        moneda = moneda_empresa(emp_id)
    try:
        execute(
            "INSERT INTO DRIVER_CASH_HOLDINGS (EMP_ID, CHO_ID, PED_ID, CASH_MONTO, CASH_MONTO_ESPERADO, "
            "CASH_DIFERENCIA, CASH_ESTADO, CASH_NOTAS, CASH_USUARIO, CASH_MONEDA) "
            "VALUES (?, ?, ?, ?, ?, ?, 'HOLDING', ?, ?, ?)",
            [emp_id, cho_id, ped_id, monto, esperado, diferencia, (notas or '')[:500], usuario or '', moneda]
        )
    except Exception as e:
        # UNIQUE(PED_ID): otra peticion lo registro al mismo tiempo
        if cobro_ya_registrado(emp_id, ped_id):
            raise CobroError('Este pedido ya tiene un cobro registrado', 409, 'YA_COBRADO')
        raise e
    execute(
        "UPDATE PEDIDOS SET PED_CANTIDAD_COBRADA=?, PED_PAGO_ESTATUS='COBRADO', PED_PAGO_FECHA=NOW() "
        "WHERE PED_ID=? AND EMP_ID=?", [monto, ped_id, emp_id]
    )
    incidencia = False
    if abs(diferencia) >= TOLERANCIA_COBRO:
        incidencia = True
        # Mexico como siempre ($); fuera, el codigo de la moneda de la empresa.
        sim = '$' if moneda in ('', 'MXN') else moneda + ' '
        try:
            execute(
                "INSERT INTO INCIDENCIAS (EMP_ID, PED_ID, CHO_ID, INC_TIPO, INC_DESCRIPCION, INC_USUARIO_REPORTA) "
                "VALUES (?, ?, ?, 'DIFERENCIA_COBRO', ?, ?)",
                [emp_id, ped_id, cho_id,
                 f'Cobro contra entrega: esperado {sim}{esperado:,.2f}, cobrado {sim}{monto:,.2f}, '
                 f'diferencia {sim}{diferencia:,.2f}', usuario or 'SISTEMA']
            )
        except Exception as e:
            logger.warning(f'incidencia DIFERENCIA_COBRO no registrada ped={ped_id}: {e}')
    try:
        execute("INSERT INTO PEDIDO_HISTORIAL (PED_ID, HIS_ESTADO, HIS_USUARIO, HIS_OBSERVACIONES) "
                "VALUES (?, ?, ?, ?)",
                [ped_id, pedido.get('PED_ESTADO') or 'COBRADO', usuario or 'SISTEMA',
                 f'COD cobrado: {monto:.2f} (esperado {esperado:.2f})' + ('' if moneda in ('', 'MXN') else ' ' + moneda)])
    except Exception:
        pass
    return {'monto': monto, 'esperado': esperado, 'diferencia': diferencia,
            'incidencia': incidencia, 'cho_id': cho_id}
