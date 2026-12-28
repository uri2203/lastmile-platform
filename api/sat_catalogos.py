# -*- coding: utf-8 -*-
"""Catalogos del SAT para CFDI 4.0 y traduccion de lo que guarda el sistema.

Antes, cfdi_service.py mandaba estos campos fijos en el codigo:

    regimen_fiscal del receptor = '601'   (General de Ley Personas Morales)
    domicilio del receptor      = CP '06600'
    forma_pago                  = '01'    (Efectivo)
    metodo_pago                 = 'PUE'
    uso_cfdi                    = 'G03'
    lugar_expedicion            = EMP_CP, una columna QUE NO EXISTE -> '06600'

En CFDI 4.0 el regimen fiscal y el codigo postal del receptor tienen que
coincidir con lo que el SAT tiene registrado, asi que un cliente persona fisica
o en RESICO, o un pago con tarjeta, daba factura rechazada o mal emitida. Aqui
viven los catalogos y la traduccion; la regla de oro es que si el dato no esta,
se devuelve un error que dice que completar, en vez de inventarlo.
"""

# c_RegimenFiscal
REGIMENES_FISCALES = {
    '601': 'General de Ley Personas Morales',
    '603': 'Personas Morales con Fines no Lucrativos',
    '605': 'Sueldos y Salarios e Ingresos Asimilados a Salarios',
    '606': 'Arrendamiento',
    '607': 'Regimen de Enajenacion o Adquisicion de Bienes',
    '608': 'Demas ingresos',
    '610': 'Residentes en el Extranjero sin Establecimiento Permanente en Mexico',
    '611': 'Ingresos por Dividendos (socios y accionistas)',
    '612': 'Personas Fisicas con Actividades Empresariales y Profesionales',
    '614': 'Ingresos por intereses',
    '615': 'Regimen de los ingresos por obtencion de premios',
    '616': 'Sin obligaciones fiscales',
    '620': 'Sociedades Cooperativas de Produccion que optan por Diferir sus Ingresos',
    '621': 'Incorporacion Fiscal',
    '622': 'Actividades Agricolas, Ganaderas, Silvicolas y Pesqueras',
    '623': 'Opcional para Grupos de Sociedades',
    '624': 'Coordinados',
    '625': 'Regimen de las Actividades Empresariales con ingresos a traves de Plataformas Tecnologicas',
    '626': 'Regimen Simplificado de Confianza',
}

# Solo personas morales / solo personas fisicas, por la longitud del RFC
REGIMENES_PERSONA_MORAL = {'601', '603', '610', '620', '623', '624', '626'}
REGIMENES_PERSONA_FISICA = {
    '605', '606', '607', '608', '610', '611', '612', '614', '615', '616',
    '621', '622', '625', '626',
}

# c_FormaPago
FORMAS_PAGO = {
    '01': 'Efectivo', '02': 'Cheque nominativo',
    '03': 'Transferencia electronica de fondos', '04': 'Tarjeta de credito',
    '05': 'Monedero electronico', '06': 'Dinero electronico',
    '08': 'Vales de despensa', '12': 'Dacion en pago',
    '13': 'Pago por subrogacion', '14': 'Pago por consignacion',
    '15': 'Condonacion', '17': 'Compensacion', '23': 'Novacion',
    '24': 'Confusion', '25': 'Remision de deuda',
    '26': 'Prescripcion o caducidad', '27': 'A satisfaccion del acreedor',
    '28': 'Tarjeta de debito', '29': 'Tarjeta de servicios',
    '30': 'Aplicacion de anticipos', '31': 'Intermediario pagos',
    '99': 'Por definir',
}

# c_UsoCFDI (4.0)
USOS_CFDI = {
    'G01': 'Adquisicion de mercancias', 'G02': 'Devoluciones, descuentos o bonificaciones',
    'G03': 'Gastos en general',
    'I01': 'Construcciones', 'I02': 'Mobiliario y equipo de oficina por inversiones',
    'I03': 'Equipo de transporte', 'I04': 'Equipo de computo y accesorios',
    'I05': 'Dados, troqueles, moldes, matrices y herramental',
    'I06': 'Comunicaciones telefonicas', 'I07': 'Comunicaciones satelitales',
    'I08': 'Otra maquinaria y equipo',
    'D01': 'Honorarios medicos, dentales y gastos hospitalarios',
    'D02': 'Gastos medicos por incapacidad o discapacidad',
    'D03': 'Gastos funerales', 'D04': 'Donativos',
    'D05': 'Intereses reales efectivamente pagados por creditos hipotecarios',
    'D06': 'Aportaciones voluntarias al SAR', 'D07': 'Primas por seguros de gastos medicos',
    'D08': 'Gastos de transportacion escolar obligatoria',
    'D09': 'Depositos en cuentas para el ahorro, primas que tengan como base planes de pensiones',
    'D10': 'Pagos por servicios educativos (colegiaturas)',
    'S01': 'Sin efectos fiscales', 'CP01': 'Pagos', 'CN01': 'Nomina',
}

METODOS_PAGO = {'PUE': 'Pago en una sola exhibicion', 'PPD': 'Pago en parcialidades o diferido'}

# Publico en general: la combinacion que el propio SAT documenta. El RFC
# generico es XAXX010101000; XAXX010101010 (mal escrito) se acepta como alias.
RFC_PUBLICO_GENERAL = 'XAXX010101000'
RFC_PUBLICO_GENERAL_ALIAS = ('XAXX010101010',)
RAZON_PUBLICO_GENERAL = 'PUBLICO EN GENERAL'
REGIMEN_PUBLICO_GENERAL = '616'   # Sin obligaciones fiscales
USO_PUBLICO_GENERAL = 'S01'       # Sin efectos fiscales
RFC_EXTRANJERO = 'XEXX010101000'

# Lo que el sistema guarda en PED_FORMA_PAGO (texto libre) -> clave del SAT
_FORMA_PAGO_POR_TEXTO = {
    'EFECTIVO': '01', 'CASH': '01', 'CONTADO': '01', 'COD': '01',
    'CONTRA_ENTREGA': '01', 'CONTRAENTREGA': '01',
    'CHEQUE': '02',
    'TRANSFERENCIA': '03', 'SPEI': '03', 'DEPOSITO': '03', 'TRANSFER': '03',
    'MERCADOPAGO': '03', 'OXXO': '03', 'PAYPAL': '03',
    'TARJETA': '04', 'TARJETA_CREDITO': '04', 'CREDITO': '04',
    'CARD': '04', 'STRIPE': '04',
    'MONEDERO': '05', 'VALES': '08',
    'TARJETA_DEBITO': '28', 'DEBITO': '28',
    'TARJETA_SERVICIOS': '29',
    'ANTICIPO': '30',
}


class DatoFiscalFaltante(Exception):
    """Falta un dato que el SAT exige. El mensaje se le muestra al usuario."""


def forma_pago_sat(texto):
    """Traduce PED_FORMA_PAGO al catalogo del SAT. None si no se reconoce."""
    if not texto:
        return None
    clave = str(texto).strip().upper().replace(' ', '_').replace('-', '_')
    if clave in FORMAS_PAGO:          # ya venia como clave ('01', '04'...)
        return clave
    return _FORMA_PAGO_POR_TEXTO.get(clave)


def metodo_pago_sat(pagado):
    """PUE si el pedido ya esta pagado; PPD si se cobra despues."""
    return 'PUE' if pagado else 'PPD'


def valida_regimen(regimen, rfc=None, campo='regimen fiscal'):
    regimen = (regimen or '').strip()
    if not regimen:
        raise DatoFiscalFaltante('Falta el %s.' % campo)
    if regimen not in REGIMENES_FISCALES:
        raise DatoFiscalFaltante('El %s "%s" no esta en el catalogo del SAT.' % (campo, regimen))
    rfc = (rfc or '').strip().upper()
    if len(rfc) == 12 and regimen not in REGIMENES_PERSONA_MORAL:
        raise DatoFiscalFaltante(
            'El %s %s (%s) es de persona fisica y el RFC %s es de persona moral.'
            % (campo, regimen, REGIMENES_FISCALES[regimen], rfc))
    if len(rfc) == 13 and regimen not in REGIMENES_PERSONA_FISICA:
        raise DatoFiscalFaltante(
            'El %s %s (%s) es de persona moral y el RFC %s es de persona fisica.'
            % (campo, regimen, REGIMENES_FISCALES[regimen], rfc))
    return regimen


def valida_cp(cp, campo='codigo postal'):
    cp = str(cp or '').strip()
    if not cp:
        raise DatoFiscalFaltante('Falta el %s.' % campo)
    if not (len(cp) == 5 and cp.isdigit()):
        raise DatoFiscalFaltante('El %s "%s" no son 5 digitos.' % (campo, cp))
    return cp


def valida_uso_cfdi(uso, regimen_receptor=None):
    uso = (uso or '').strip().upper()
    if uso not in USOS_CFDI:
        raise DatoFiscalFaltante('El uso de CFDI "%s" no esta en el catalogo del SAT.' % uso)
    if regimen_receptor == REGIMEN_PUBLICO_GENERAL and uso != USO_PUBLICO_GENERAL:
        raise DatoFiscalFaltante(
            'Con el regimen 616 (sin obligaciones fiscales) el uso de CFDI tiene que ser S01.')
    if uso == USO_PUBLICO_GENERAL and regimen_receptor != REGIMEN_PUBLICO_GENERAL:
        raise DatoFiscalFaltante('El uso S01 solo va con el regimen 616.')
    return uso


def datos_receptor(cliente, cp_emisor):
    """Arma el receptor desde CLIENTES_LM. Sin RFC -> publico en general.

    Sin RFC el SAT pide la combinacion XAXX010101000 + regimen 616 + uso S01, y
    el codigo postal del receptor es el lugar de expedicion del emisor.
    """
    cliente = cliente or {}
    rfc = (cliente.get('CLI_RFC') or '').strip().upper()

    if not rfc or rfc == RFC_PUBLICO_GENERAL or rfc in RFC_PUBLICO_GENERAL_ALIAS:
        return {
            'rfc': RFC_PUBLICO_GENERAL,
            'nombre': RAZON_PUBLICO_GENERAL,
            'regimen_fiscal': REGIMEN_PUBLICO_GENERAL,
            'uso_cfdi': USO_PUBLICO_GENERAL,
            'cp': valida_cp(cp_emisor, 'codigo postal de tu empresa'),
            'email': cliente.get('CLI_EMAIL') or None,
            'publico_general': True,
        }

    nombre = (cliente.get('CLI_RAZON_SOCIAL') or '').strip()
    if not nombre:
        raise DatoFiscalFaltante(
            'Falta la razon social del cliente %s, tal como esta en su constancia de situacion fiscal.' % rfc)

    regimen = valida_regimen(cliente.get('CLI_REGIMEN_FISCAL'), rfc,
                             'regimen fiscal del cliente %s' % rfc)
    cp = valida_cp(cliente.get('CLI_CP'), 'codigo postal del cliente %s' % rfc)
    uso = valida_uso_cfdi(cliente.get('CLI_USO_CFDI') or 'G03', regimen)

    return {
        'rfc': rfc,
        'nombre': nombre,
        'regimen_fiscal': regimen,
        'uso_cfdi': uso,
        'cp': cp,
        'email': cliente.get('CLI_EMAIL') or None,
        'publico_general': False,
    }


def datos_emisor(fiscal, empresa=None):
    """Regimen y lugar de expedicion del emisor, desde CFDI_EMPRESA_FISCAL.

    Esa tabla y su pantalla (PUT /api/cfdi/empresa-fiscal) ya existian: el
    servicio simplemente no las leia, leia EMP_REGIMEN_FISCAL y EMP_CP, que no
    existen en EMPRESAS, y por eso TODA factura salia con regimen 601 y lugar
    de expedicion 06600 (un CP de la colonia Juarez, CDMX).
    """
    fiscal = fiscal or {}
    empresa = empresa or {}
    rfc = (fiscal.get('FISC_RFC') or empresa.get('EMP_RFC') or '').strip().upper()
    if not rfc:
        raise DatoFiscalFaltante(
            'Falta el RFC de tu empresa. Completalo en Configuracion > Datos fiscales.')
    if not fiscal:
        raise DatoFiscalFaltante(
            'Tu empresa todavia no tiene datos fiscales. Capturalos en '
            'Configuracion > Datos fiscales (regimen fiscal y codigo postal).')
    regimen = valida_regimen(fiscal.get('FISC_REGIMEN_FISCAL'), rfc,
                             'regimen fiscal de tu empresa')
    cp = valida_cp(fiscal.get('FISC_CODIGO_POSTAL'),
                   'codigo postal de tu empresa (lugar de expedicion)')
    return {'rfc': rfc, 'regimen_fiscal': regimen, 'lugar_expedicion': cp,
            'razon_social': (fiscal.get('FISC_RAZON_SOCIAL') or empresa.get('EMP_NOMBRE') or '').strip()}


def datos_pago(pedido):
    """forma_pago y metodo_pago reales del pedido.

    Si el pedido todavia no esta pagado es PPD, y entonces el SAT obliga a que
    la forma de pago sea 99 (Por definir). Si esta pagado pero la forma no se
    reconoce, se avisa en vez de mandar '01 Efectivo' como antes.
    """
    pedido = pedido or {}
    estatus = str(pedido.get('PED_PAGO_ESTATUS') or '').strip().upper()
    pagado = estatus in ('PAGADO', 'PAGADA', 'PAID')
    if estatus == 'COBRADO':
        # Contra entrega: el chofer lo cobro en efectivo. Antes salia PPD con
        # forma 99 como si no se hubiera pagado. Si cobro de menos (incidencia
        # abierta) queda saldo pendiente y sigue siendo PPD.
        try:
            cobrado = float(pedido.get('PED_CANTIDAD_COBRADA'))
            costo = float(pedido.get('PED_COSTO_TOTAL') or 0)
            pagado = cobrado + 0.005 >= costo
        except (TypeError, ValueError):
            pagado = True
    metodo = metodo_pago_sat(pagado)
    if not pagado:
        return {'forma_pago': '99', 'metodo_pago': 'PPD', 'pagado': False}
    forma = forma_pago_sat(pedido.get('PED_FORMA_PAGO'))
    if not forma:
        raise DatoFiscalFaltante(
            'No se reconoce la forma de pago "%s" del pedido; elige una del catalogo del SAT.'
            % (pedido.get('PED_FORMA_PAGO') or 'vacia'))
    if forma == '99':
        raise DatoFiscalFaltante(
            'La forma de pago 99 (Por definir) solo se puede usar en facturas PPD, '
            'y este pedido ya esta pagado.')
    return {'forma_pago': forma, 'metodo_pago': metodo, 'pagado': True}
