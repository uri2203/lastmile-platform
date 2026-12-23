# -*- coding: utf-8 -*-
"""
LAST MILE DELIVERY - Complemento Carta Porte 3.1 (CFDI 4.0).

Quien traslada mercancia ajena por caminos de jurisdiccion FEDERAL necesita un
CFDI de Traslado con este complemento; el reparto que no sale de la ciudad no
lo necesita (regla 2.7.7.2.1 de la RMF, "transporte local"). Por eso aqui no se
genera solo: el tenant lo pide por pedido.

Los nombres de los campos son los del XML del SAT, que es como los recibe
FacturAPI en complements[].data (ver api/cfdi_service.py). Las claves de los
catalogos son las del SAT; aqui va el subconjunto que usa el reparto de ultima
milla, no el catalogo entero.

Nada se envia al PAC sin estar completo: si falta un dato, se levanta
DatoCartaPorteFaltante con el texto que le dice a la persona donde capturarlo.
Un CFDI rechazado por el SAT cuesta mas que un aviso a tiempo.
"""
import re
import uuid
from datetime import datetime

VERSION = '3.1'
PAIS_MX = 'MEX'
UNIDAD_PESO_KG = 'KGM'          # c_ClaveUnidadPeso: kilogramo
CLAVE_UNIDAD_DEFAULT = 'H87'    # c_ClaveUnidad: pieza
TIPO_CFDI_TRASLADO = 'T'

# c_ConfigAutotransporte (subconjunto de reparto; VL es la camioneta tipica).
CONFIG_AUTOTRANSPORTE = {
    'VL': 'Vehiculo ligero de carga (2 llantas en el eje delantero y 2 en el trasero)',
    'C2': 'Camion Unitario (2 llantas en el eje delantero y 4 en el eje trasero)',
    'C3': 'Camion Unitario (2 llantas en el eje delantero y 6 o mas en los ejes traseros)',
    'OTROEVGP': 'Especializado de carga Voluminosa y/o Gran Peso',
    'OTROSG': 'Otros Servicio de Grua',
}

# c_TipoPermiso (los que aplican a transporte de carga por carretera).
TIPO_PERMISO_SCT = {
    'TPAF01': 'Autotransporte Federal de carga general',
    'TPAF02': 'Transporte privado de carga',
    'TPAF03': 'Autotransporte Federal de Carga Especializada de materiales y residuos peligrosos',
    'TPAF04': 'Transporte de automoviles sin rodar en vehiculo tipo gondola',
    'TPAF05': 'Transporte de carga de gran peso y/o volumen de hasta 90 toneladas',
    'TPAF06': 'Transporte de carga especializada de gran peso y/o volumen de mas 90 toneladas',
    'TPXX00': 'Permiso no contemplado en el catalogo',
}

# c_FiguraTransporte
TIPO_FIGURA = {
    '01': 'Operador',
    '02': 'Propietario',
    '03': 'Arrendador',
    '04': 'Notificado',
}

# c_Estado (Mexico). La clave es lo que viaja en el XML; el nombre es para
# reconocer lo que ya esta capturado en los pedidos, que es texto libre.
ESTADOS_MX = {
    'AGU': 'Aguascalientes', 'BCN': 'Baja California', 'BCS': 'Baja California Sur',
    'CAM': 'Campeche', 'CHP': 'Chiapas', 'CHH': 'Chihuahua', 'COA': 'Coahuila',
    'COL': 'Colima', 'CMX': 'Ciudad de Mexico', 'DUR': 'Durango', 'GUA': 'Guanajuato',
    'GRO': 'Guerrero', 'HID': 'Hidalgo', 'JAL': 'Jalisco', 'MEX': 'Mexico',
    'MIC': 'Michoacan', 'MOR': 'Morelos', 'NAY': 'Nayarit', 'NLE': 'Nuevo Leon',
    'OAX': 'Oaxaca', 'PUE': 'Puebla', 'QUE': 'Queretaro', 'ROO': 'Quintana Roo',
    'SLP': 'San Luis Potosi', 'SIN': 'Sinaloa', 'SON': 'Sonora', 'TAB': 'Tabasco',
    'TAM': 'Tamaulipas', 'TLA': 'Tlaxcala', 'VER': 'Veracruz', 'YUC': 'Yucatan',
    'ZAC': 'Zacatecas',
}

_ALIAS_ESTADO = {
    'DISTRITO FEDERAL': 'CMX', 'CDMX': 'CMX', 'MEXICO CITY': 'CMX',
    'EDOMEX': 'MEX', 'ESTADO DE MEXICO': 'MEX', 'VERACRUZ DE IGNACIO DE LA LLAVE': 'VER',
    'MICHOACAN DE OCAMPO': 'MIC', 'COAHUILA DE ZARAGOZA': 'COA',
}

_SIN_ACENTO = str.maketrans('ÁÉÍÓÚÜÑáéíóúüñ', 'AEIOUUNAEIOUUN')


class DatoCartaPorteFaltante(Exception):
    """Falta un dato que el SAT exige. El texto dice donde capturarlo."""


def nuevo_idccp():
    """IdCCP: 36 caracteres que empiezan con CCC y siguen con un UUID v4.

    El SAT lo pide desde la version 3.0 y lo genera quien emite, no el PAC.
    """
    return 'CCC' + str(uuid.uuid4())[3:]


def es_idccp(valor):
    return bool(re.match(r'^CCC[0-9a-fA-F]{5}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}'
                         r'-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$', str(valor or '')))


def clave_estado(valor):
    """Acepta la clave del SAT ('JAL') o el nombre escrito a mano ('Jalisco')."""
    v = str(valor or '').strip()
    if not v:
        return ''
    if v.upper() in ESTADOS_MX:
        return v.upper()
    plano = v.translate(_SIN_ACENTO).upper()
    if plano in _ALIAS_ESTADO:
        return _ALIAS_ESTADO[plano]
    for clave, nombre in ESTADOS_MX.items():
        if nombre.translate(_SIN_ACENTO).upper() == plano:
            return clave
    return ''


def es_placa(valor):
    """El SAT pide la placa sin guiones ni espacios, de 5 a 7 caracteres."""
    return bool(re.match(r'^[A-Z0-9]{5,7}$', str(valor or '').upper().replace('-', '').replace(' ', '')))


def normaliza_placa(valor):
    return str(valor or '').upper().replace('-', '').replace(' ', '').strip()


def _falta(que, donde):
    raise DatoCartaPorteFaltante('Para la Carta Porte falta %s. Capturalo en %s.' % (que, donde))


def _cp(valor):
    v = re.sub(r'\D', '', str(valor or ''))
    return v if len(v) == 5 else ''


def _num(valor, por_defecto=0.0):
    try:
        return float(valor)
    except (TypeError, ValueError):
        return por_defecto


def _fecha(valor):
    """El SAT quiere aaaa-mm-ddThh:mm:ss, sin zona horaria."""
    if isinstance(valor, datetime):
        return valor.strftime('%Y-%m-%dT%H:%M:%S')
    texto = str(valor or '').strip().replace(' ', 'T')
    if re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', texto):
        return texto[:19]
    if re.match(r'^\d{4}-\d{2}-\d{2}$', texto):
        return texto + 'T08:00:00'
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def valida_vehiculo(veh):
    """Los datos del SAT que no estaban en el alta normal de un vehiculo."""
    donde = 'Vehiculos > el vehiculo > Datos para Carta Porte'
    if not veh:
        _falta('elegir el vehiculo que hace el traslado', donde)
    config = str(veh.get('VEH_CONFIG_SAT') or '').strip().upper()
    if not config:
        _falta('la configuracion vehicular del SAT (por ejemplo VL para camioneta)', donde)
    if config not in CONFIG_AUTOTRANSPORTE:
        raise DatoCartaPorteFaltante(
            'La configuracion vehicular "%s" no existe en el catalogo del SAT. Usa una de: %s'
            % (config, ', '.join(sorted(CONFIG_AUTOTRANSPORTE))))
    permiso = str(veh.get('VEH_PERMISO_SCT') or '').strip().upper()
    if not permiso:
        _falta('el tipo de permiso SCT (por ejemplo TPAF01)', donde)
    if permiso not in TIPO_PERMISO_SCT:
        raise DatoCartaPorteFaltante(
            'El permiso SCT "%s" no existe en el catalogo del SAT. Usa uno de: %s'
            % (permiso, ', '.join(sorted(TIPO_PERMISO_SCT))))
    num_permiso = str(veh.get('VEH_NUM_PERMISO_SCT') or '').strip()
    if not num_permiso and permiso != 'TPXX00':
        _falta('el numero del permiso SCT', donde)
    placa = normaliza_placa(veh.get('VEH_PLACAS'))
    if not placa:
        _falta('la placa del vehiculo', 'Vehiculos > el vehiculo')
    if not es_placa(placa):
        raise DatoCartaPorteFaltante(
            'La placa "%s" no le sirve al SAT: van de 5 a 7 letras o numeros, sin guiones ni espacios.'
            % veh.get('VEH_PLACAS'))
    anio = re.sub(r'\D', '', str(veh.get('VEH_ANIO') or ''))
    if len(anio) != 4:
        _falta('el anio del modelo del vehiculo (4 digitos)', 'Vehiculos > el vehiculo')
    if not str(veh.get('VEH_ASEGURADORA') or '').strip():
        _falta('la aseguradora de responsabilidad civil', donde)
    if not str(veh.get('VEH_POLIZA') or '').strip():
        _falta('el numero de poliza del seguro', donde)
    return {'config': config, 'permiso': permiso, 'num_permiso': num_permiso or 'Permiso no contemplado',
            'placa': placa, 'anio': anio}


def valida_chofer(cho):
    donde = 'Choferes > el chofer'
    if not cho:
        _falta('elegir el chofer que hace el traslado', donde)
    rfc = str(cho.get('CHO_RFC') or '').strip().upper()
    if not rfc:
        _falta('el RFC del chofer', donde)
    if len(rfc) not in (12, 13):
        raise DatoCartaPorteFaltante('El RFC del chofer ("%s") no tiene 12 ni 13 caracteres.' % rfc)
    licencia = str(cho.get('CHO_LICENCIA') or '').strip()
    if not licencia:
        _falta('el numero de licencia del chofer', donde)
    nombre = ('%s %s' % (cho.get('CHO_NOMBRE') or '', cho.get('CHO_APELLIDO') or '')).strip()
    if not nombre:
        _falta('el nombre del chofer', donde)
    return {'rfc': rfc, 'licencia': licencia, 'nombre': nombre}


def _domicilio(calle, cp, estado, municipio='', colonia=''):
    dom = {'Pais': PAIS_MX, 'CodigoPostal': cp}
    if calle:
        dom['Calle'] = str(calle)[:100]
    if estado:
        dom['Estado'] = estado
    if municipio:
        dom['Municipio'] = str(municipio)[:120]
    if colonia:
        dom['Colonia'] = str(colonia)[:120]
    return dom


def construir(pedido, vehiculo, chofer, emisor, empresa_fiscal=None, distancia_km=None):
    """Arma complements[] de FacturAPI para un pedido. Valida todo antes.

    emisor: lo que devuelve cfdi_service.emisor_config (rfc, nombre, cp...).
    empresa_fiscal: fila de CFDI_EMPRESA_FISCAL, para el domicilio del origen.
    """
    pedido = pedido or {}
    emisor = emisor or {}
    fisc = empresa_fiscal or {}

    veh = valida_vehiculo(vehiculo)
    ope = valida_chofer(chofer)

    cp_origen = _cp(pedido.get('PED_CP_ORIGEN')) or _cp(fisc.get('FISC_CODIGO_POSTAL')) or _cp(emisor.get('cp'))
    if not cp_origen:
        _falta('el codigo postal de donde sale la mercancia',
               'Facturacion Fiscal > Datos fiscales de mi empresa, o el pedido')
    cp_destino = _cp(pedido.get('PED_DESTINO_CP'))
    if not cp_destino:
        _falta('el codigo postal de la entrega', 'el pedido')

    estado_origen = clave_estado(pedido.get('PED_ORIGEN_ESTADO') or fisc.get('FISC_ESTADO'))
    if not estado_origen:
        _falta('el estado de donde sale la mercancia',
               'Facturacion Fiscal > Datos fiscales de mi empresa (Estado)')
    estado_destino = clave_estado(pedido.get('PED_DESTINO_ESTADO'))
    if not estado_destino:
        raise DatoCartaPorteFaltante(
            'El estado de la entrega ("%s") no coincide con el catalogo del SAT. '
            'Escribelo como viene en el catalogo, por ejemplo Jalisco o JAL.'
            % (pedido.get('PED_DESTINO_ESTADO') or ''))

    peso = _num(pedido.get('PED_PESO_KG'))
    if peso <= 0:
        _falta('el peso en kilos de la mercancia', 'el pedido')
    distancia = _num(distancia_km if distancia_km is not None else pedido.get('PED_DISTANCIA_KM'))
    if distancia <= 0:
        _falta('la distancia recorrida en kilometros', 'el pedido o la pantalla de Carta Porte')

    bienes = str(pedido.get('PED_CLAVE_PROD_SAT') or fisc.get('FISC_CLAVE_PROD_CP') or '').strip()
    if not re.match(r'^\d{8}$', bienes):
        _falta('la clave del producto transportado del catalogo de Carta Porte (8 digitos)',
               'el pedido, o como valor por defecto en Facturacion Fiscal')

    cantidad = int(_num(pedido.get('PED_BULTOS'), 1)) or 1
    descripcion = str(pedido.get('PED_DESCRIPCION') or '').strip() or 'Mercancia en traslado'
    salida = _fecha(pedido.get('PED_FECHA_RECOLECTA') or pedido.get('PED_FECHA_PEDIDO'))
    llegada = _fecha(pedido.get('PED_FECHA_ENTREGA_REAL') or pedido.get('PED_FECHA_ENTREGA_EST') or salida)

    origen = {
        'TipoUbicacion': 'Origen',
        'RFCRemitenteDestinatario': str(emisor.get('rfc') or fisc.get('FISC_RFC') or '').upper(),
        'NombreRemitenteDestinatario': str(emisor.get('razon') or fisc.get('FISC_RAZON_SOCIAL') or ''),
        'FechaHoraSalidaLlegada': salida,
        'Domicilio': _domicilio(pedido.get('PED_ORIGEN_DIR'), cp_origen, estado_origen,
                                fisc.get('FISC_MUNICIPIO'), fisc.get('FISC_COLONIA')),
    }
    destino = {
        'TipoUbicacion': 'Destino',
        # Sin RFC del destinatario (venta a publico en general) va el generico.
        'RFCRemitenteDestinatario': str(pedido.get('PED_DESTINATARIO_RFC') or 'XAXX010101010').upper(),
        'NombreRemitenteDestinatario': str(pedido.get('PED_CLIENTE_NOMBRE') or 'PUBLICO EN GENERAL'),
        'FechaHoraSalidaLlegada': llegada,
        'DistanciaRecorrida': round(distancia, 2),
        'Domicilio': _domicilio(pedido.get('PED_DESTINO_DIR'), cp_destino, estado_destino,
                                pedido.get('PED_DESTINO_CIUDAD'), pedido.get('PED_DESTINO_COL')),
    }

    mercancia = {
        'BienesTransp': bienes,
        'Descripcion': descripcion[:300],
        'Cantidad': cantidad,
        'ClaveUnidad': str(pedido.get('PED_CLAVE_UNIDAD') or CLAVE_UNIDAD_DEFAULT),
        'PesoEnKg': round(peso, 3),
    }
    valor = _num(pedido.get('PED_VALOR_DECLARADO'))
    if valor > 0:
        mercancia['ValorMercancia'] = round(valor, 2)
        mercancia['Moneda'] = 'MXN'

    autotransporte = {
        'PermSCT': veh['permiso'],
        'NumPermisoSCT': veh['num_permiso'],
        'IdentificacionVehicular': {
            'ConfigVehicular': veh['config'],
            'PlacaVM': veh['placa'],
            'AnioModeloVM': int(veh['anio']),
        },
        'Seguros': {
            'AseguraRespCivil': str(vehiculo.get('VEH_ASEGURADORA')).strip(),
            'PolizaRespCivil': str(vehiculo.get('VEH_POLIZA')).strip(),
        },
    }
    peso_bruto_veh = _num(vehiculo.get('VEH_PESO_BRUTO_T'))
    if peso_bruto_veh > 0:
        autotransporte['IdentificacionVehicular']['PesoBrutoVehicular'] = round(peso_bruto_veh, 2)

    data = {
        'IdCCP': nuevo_idccp(),
        'TranspInternac': 'No',
        'TotalDistRec': round(distancia, 2),
        'Ubicaciones': [origen, destino],
        'Mercancias': {
            'PesoBrutoTotal': round(peso, 3),
            'UnidadPeso': UNIDAD_PESO_KG,
            'NumTotalMercancias': 1,
            'Mercancia': [mercancia],
            'Autotransporte': autotransporte,
        },
        'FiguraTransporte': [{
            'TipoFigura': '01',
            'RFCFigura': ope['rfc'],
            'NombreFigura': ope['nombre'],
            'NumLicencia': ope['licencia'],
        }],
    }
    return {'type': 'carta_porte', 'data': data}


def resumen(complemento):
    """Lo que se le enseña a la persona antes de timbrar."""
    d = (complemento or {}).get('data') or {}
    ubic = d.get('Ubicaciones') or [{}, {}]
    merc = (d.get('Mercancias') or {})
    auto = merc.get('Autotransporte') or {}
    ident = auto.get('IdentificacionVehicular') or {}
    figura = (d.get('FiguraTransporte') or [{}])[0]
    return {
        'idccp': d.get('IdCCP'),
        'distancia_km': d.get('TotalDistRec'),
        'origen_cp': (ubic[0].get('Domicilio') or {}).get('CodigoPostal'),
        'destino_cp': (ubic[-1].get('Domicilio') or {}).get('CodigoPostal'),
        'peso_kg': merc.get('PesoBrutoTotal'),
        'placa': ident.get('PlacaVM'),
        'permiso': auto.get('PermSCT'),
        'operador': figura.get('NombreFigura'),
    }
