# -*- coding: utf-8 -*-
"""Complemento Carta Porte 3.1 (CFDI de Traslado).

Cubre: catalogos del SAT, validacion de cada dato que el SAT exige (con el
mensaje que dice donde capturarlo), el complemento armado tal como lo recibe
FacturAPI, el CFDI de traslado en ceros, que no se duplique por pedido y que
un operador no pueda emitirla.
"""
import json
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from db import query, execute  # noqa: E402
import carta_porte as cp  # noqa: E402


# ---------- utilidades ----------
def _veh_completo(emp_id=1):
    """Vehiculo con TODOS los datos del SAT, recien creado para esta corrida."""
    unidad = 'CP-' + uuid.uuid4().hex[:6].upper()
    execute("INSERT INTO VEHICULOS (EMP_ID, VEH_UNIDAD, VEH_PLACAS, VEH_ANIO, VEH_CONFIG_SAT, VEH_PERMISO_SCT, "
            "VEH_NUM_PERMISO_SCT, VEH_ASEGURADORA, VEH_POLIZA, VEH_PESO_BRUTO_T) "
            "VALUES (?, ?, 'ABC1234', '2021', 'VL', 'TPAF01', 'SCT-123456', 'QUALITAS', 'POL-998877', 3.5)",
            [emp_id, unidad])
    return query("SELECT * FROM VEHICULOS WHERE EMP_ID=? AND VEH_UNIDAD=?", [emp_id, unidad])[0]


def _cho_completo(emp_id=1):
    execute("INSERT INTO CHOFERES (EMP_ID, CHO_NOMBRE, CHO_APELLIDO, CHO_RFC, CHO_LICENCIA) "
            "VALUES (?, 'Juan', 'Perez', 'PEPJ800101AB1', 'LIC-4455')", [emp_id])
    return query("SELECT * FROM CHOFERES WHERE EMP_ID=? ORDER BY CHO_ID DESC LIMIT 1", [emp_id])[0]


def _pedido_completo(emp_id=1, veh=None, cho=None):
    num = 'CP-' + uuid.uuid4().hex[:8].upper()
    execute("INSERT INTO PEDIDOS (EMP_ID, PED_NUMERO, PED_CLIENTE_NOMBRE, PED_ORIGEN_DIR, PED_DESTINO_DIR, "
            "PED_DESTINO_CIUDAD, PED_DESTINO_ESTADO, PED_DESTINO_CP, PED_DESCRIPCION, PED_PESO_KG, PED_BULTOS, "
            "PED_VALOR_DECLARADO, PED_COSTO_TOTAL, PED_ESTADO, PED_CP_ORIGEN, PED_DISTANCIA_KM, PED_CLAVE_PROD_SAT, "
            "CHO_ID, VEH_ID) VALUES (?, ?, 'Tienda del Centro', 'Bodega 5, Zapopan', 'Av. Juarez 100', "
            "'Guadalajara', 'Jalisco', '44100', 'Cajas de refacciones', 120.5, 3, 15000, 850, 'ENTREGADO', "
            "'45040', 38.4, '24112004', ?, ?)",
            [emp_id, num, (cho or {}).get('CHO_ID'), (veh or {}).get('VEH_ID')])
    return query("SELECT * FROM PEDIDOS WHERE EMP_ID=? AND PED_NUMERO=?", [emp_id, num])[0]


@pytest.fixture
def emisor_fiscal(client, auth_headers):
    r = client.put('/api/cfdi/empresa-fiscal', headers=auth_headers, json={
        'rfc': 'TDE200101AB1', 'razonSocial': 'TRANSPORTES DEMO', 'regimenFiscal': '601',
        'codigoPostal': '45040', 'estado': 'JAL', 'email': 'facturas@demo.mx'})
    assert r.status_code == 200
    if not query("SELECT 1 FROM CFDI_FOLIOS WHERE EMP_ID=1 AND FOL_ESTATUS='ACTIVO'"):
        execute("INSERT INTO CFDI_FOLIOS (EMP_ID, FOL_SERIE, FOL_SIGUIENTE, FOL_FINAL, FOL_ESTATUS) "
                "VALUES (1,'A',1,100000,'ACTIVO')")
    execute("UPDATE CFDI_FOLIOS SET FOL_FINAL=100000 WHERE EMP_ID=1")


@pytest.fixture
def limpia():
    """Lo que cree cada prueba se borra: los choferes y vehiculos cuentan contra
    el limite del plan y, si se quedan, el alta normal empieza a responder 402."""
    creados = {'VEHICULOS': [], 'CHOFERES': [], 'PEDIDOS': []}
    yield creados
    for fac in query("SELECT FAC_ID FROM CFDI_FACTURAS WHERE FAC_PED_ID IN (%s)"
                     % (','.join(str(int(i)) for i in creados['PEDIDOS']) or '0')):
        execute("DELETE FROM CFDI_FACTURAS WHERE FAC_ID=?", [fac['FAC_ID']])
    for tabla, ids in creados.items():
        col = {'VEHICULOS': 'VEH_ID', 'CHOFERES': 'CHO_ID', 'PEDIDOS': 'PED_ID'}[tabla]
        for i in ids:
            execute("DELETE FROM %s WHERE %s=?" % (tabla, col), [i])


@pytest.fixture
def viaje(emisor_fiscal, limpia):
    veh = _veh_completo()
    cho = _cho_completo()
    ped = _pedido_completo(veh=veh, cho=cho)
    limpia['VEHICULOS'].append(veh['VEH_ID'])
    limpia['CHOFERES'].append(cho['CHO_ID'])
    limpia['PEDIDOS'].append(ped['PED_ID'])
    return {'veh': veh, 'cho': cho, 'ped': ped}


# ---------- piezas sueltas ----------
def test_el_idccp_tiene_el_formato_que_pide_el_sat():
    idccp = cp.nuevo_idccp()
    assert len(idccp) == 36 and idccp.startswith('CCC')
    assert cp.es_idccp(idccp)
    assert not cp.es_idccp('no-es-un-idccp')
    assert cp.nuevo_idccp() != cp.nuevo_idccp()


@pytest.mark.parametrize('escrito,clave', [
    ('Jalisco', 'JAL'), ('JAL', 'JAL'), ('jalisco', 'JAL'),
    ('Ciudad de Mexico', 'CMX'), ('CDMX', 'CMX'), ('Distrito Federal', 'CMX'),
    ('Nuevo Leon', 'NLE'), ('Michoacan de Ocampo', 'MIC'), ('Pais de Nunca Jamas', ''),
])
def test_el_estado_se_reconoce_como_lo_escribe_la_gente(escrito, clave):
    assert cp.clave_estado(escrito) == clave


@pytest.mark.parametrize('placa,vale', [('ABC1234', True), ('ABC-123', True), ('AB1', False),
                                        ('DEMASIADOLARGA', False), ('', False)])
def test_la_placa_se_normaliza_como_la_quiere_el_sat(placa, vale):
    assert cp.es_placa(cp.normaliza_placa(placa)) is vale


# ---------- validaciones: el aviso dice donde capturar ----------
@pytest.mark.parametrize('campo,texto', [
    ('VEH_CONFIG_SAT', 'configuracion vehicular'),
    ('VEH_PERMISO_SCT', 'permiso SCT'),
    ('VEH_NUM_PERMISO_SCT', 'numero del permiso'),
    ('VEH_ASEGURADORA', 'aseguradora'),
    ('VEH_POLIZA', 'poliza'),
])
def test_sin_un_dato_del_vehiculo_no_se_timbra_y_se_dice_cual(campo, texto, limpia):
    veh = dict(_veh_completo())
    limpia['VEHICULOS'].append(veh['VEH_ID'])
    veh[campo] = ''
    with pytest.raises(cp.DatoCartaPorteFaltante) as e:
        cp.valida_vehiculo(veh)
    assert texto in str(e.value)
    assert 'Vehiculos' in str(e.value) or 'catalogo' in str(e.value)


def test_una_configuracion_que_no_existe_se_rechaza_con_las_opciones(limpia):
    veh = dict(_veh_completo())
    limpia['VEHICULOS'].append(veh['VEH_ID'])
    veh['VEH_CONFIG_SAT'] = 'XX'
    with pytest.raises(cp.DatoCartaPorteFaltante) as e:
        cp.valida_vehiculo(veh)
    assert 'VL' in str(e.value)


@pytest.mark.parametrize('campo,texto', [('CHO_RFC', 'RFC'), ('CHO_LICENCIA', 'licencia')])
def test_sin_rfc_o_licencia_del_chofer_no_hay_carta_porte(campo, texto, limpia):
    cho = dict(_cho_completo())
    limpia['CHOFERES'].append(cho['CHO_ID'])
    cho[campo] = ''
    with pytest.raises(cp.DatoCartaPorteFaltante) as e:
        cp.valida_chofer(cho)
    assert texto in str(e.value)


# ---------- el complemento armado ----------
def test_el_complemento_sale_con_la_forma_que_espera_facturapi(viaje):
    from cfdi_service import emisor_config
    comp = cp.construir(viaje['ped'], viaje['veh'], viaje['cho'], emisor_config(1),
                        query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=1")[0])
    assert comp['type'] == 'carta_porte'
    d = comp['data']
    assert cp.es_idccp(d['IdCCP'])
    assert d['TranspInternac'] == 'No'
    assert d['TotalDistRec'] == 38.4

    origen, destino = d['Ubicaciones']
    assert origen['TipoUbicacion'] == 'Origen'
    assert origen['Domicilio']['CodigoPostal'] == '45040'
    assert origen['Domicilio']['Estado'] == 'JAL', 'el SAT exige el estado en los dos domicilios'
    assert origen['RFCRemitenteDestinatario'] == 'TDE200101AB1'
    assert destino['TipoUbicacion'] == 'Destino'
    assert destino['Domicilio']['CodigoPostal'] == '44100'
    assert destino['Domicilio']['Estado'] == 'JAL', 'el estado va con la clave del SAT, no "Jalisco"'
    assert destino['DistanciaRecorrida'] == 38.4

    merc = d['Mercancias']
    assert merc['PesoBrutoTotal'] == 120.5 and merc['UnidadPeso'] == 'KGM'
    assert merc['Mercancia'][0]['BienesTransp'] == '24112004'
    assert merc['Mercancia'][0]['Cantidad'] == 3
    assert merc['Mercancia'][0]['ValorMercancia'] == 15000

    auto = merc['Autotransporte']
    assert auto['PermSCT'] == 'TPAF01' and auto['NumPermisoSCT'] == 'SCT-123456'
    assert auto['IdentificacionVehicular'] == {'ConfigVehicular': 'VL', 'PlacaVM': 'ABC1234',
                                               'AnioModeloVM': 2021, 'PesoBrutoVehicular': 3.5}
    assert auto['Seguros'] == {'AseguraRespCivil': 'QUALITAS', 'PolizaRespCivil': 'POL-998877'}

    figura = d['FiguraTransporte'][0]
    assert figura == {'TipoFigura': '01', 'RFCFigura': 'PEPJ800101AB1',
                      'NombreFigura': 'Juan Perez', 'NumLicencia': 'LIC-4455'}


def test_sin_el_estado_del_emisor_se_dice_donde_capturarlo(viaje):
    """El SAT exige el estado tambien en el domicilio de ORIGEN."""
    from cfdi_service import emisor_config
    fisc = dict(query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=1")[0])
    fisc['FISC_ESTADO'] = ''
    with pytest.raises(cp.DatoCartaPorteFaltante) as e:
        cp.construir(viaje['ped'], viaje['veh'], viaje['cho'], emisor_config(1), fisc)
    assert 'estado de donde sale' in str(e.value) and 'Datos fiscales' in str(e.value)


def test_sin_peso_o_sin_distancia_se_avisa_antes_de_timbrar(viaje):
    from cfdi_service import emisor_config
    fisc = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=1")[0]
    ped = dict(viaje['ped'])
    ped['PED_PESO_KG'] = 0
    with pytest.raises(cp.DatoCartaPorteFaltante) as e:
        cp.construir(ped, viaje['veh'], viaje['cho'], emisor_config(1), fisc)
    assert 'peso' in str(e.value)
    ped = dict(viaje['ped'])
    ped['PED_DISTANCIA_KM'] = 0
    with pytest.raises(cp.DatoCartaPorteFaltante) as e:
        cp.construir(ped, viaje['veh'], viaje['cho'], emisor_config(1), fisc)
    assert 'distancia' in str(e.value)


# ---------- por la API ----------
def test_los_catalogos_del_sat_llegan_al_panel(client, auth_headers):
    r = client.get('/api/cfdi/carta-porte/catalogos', headers=auth_headers)
    assert r.status_code == 200
    d = r.get_json()['data']
    assert d['config_vehicular']['VL'] and d['permisos_sct']['TPAF01'] and d['estados']['JAL']
    assert 'federal' in d['aviso'], 'hay que decirle al cliente cuando NO la necesita'


def test_la_vista_previa_no_gasta_folio(client, auth_headers, viaje):
    antes = query("SELECT FOL_SIGUIENTE FROM CFDI_FOLIOS WHERE EMP_ID=1 AND FOL_ESTATUS='ACTIVO'")[0]
    r = client.post('/api/cfdi/carta-porte/preview', headers=auth_headers,
                    json={'pedId': viaje['ped']['PED_ID']})
    assert r.status_code == 200, r.get_json()
    cpr = r.get_json()['carta_porte']
    assert cpr['placa'] == 'ABC1234' and cpr['operador'] == 'Juan Perez' and cpr['peso_kg'] == 120.5
    despues = query("SELECT FOL_SIGUIENTE FROM CFDI_FOLIOS WHERE EMP_ID=1 AND FOL_ESTATUS='ACTIVO'")[0]
    assert antes['FOL_SIGUIENTE'] == despues['FOL_SIGUIENTE']


def test_la_carta_porte_se_guarda_como_cfdi_de_traslado_en_ceros(client, auth_headers, viaje):
    r = client.post('/api/cfdi/carta-porte', headers=auth_headers,
                    json={'pedId': viaje['ped']['PED_ID']})
    assert r.status_code == 200, r.get_json()
    fac_id = r.get_json()['fac_id']
    fac = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=?", [fac_id])[0]
    assert fac['FAC_TIPO'] == 'T' and fac['FAC_CARTA_PORTE'] == 'S'
    assert float(fac['FAC_TOTAL']) == 0, 'el CFDI de traslado va en ceros'
    assert cp.es_idccp(fac['FAC_IDCCP'])
    guardado = json.loads(fac['FAC_COMPLEMENTO'])
    assert guardado['data']['IdCCP'] == fac['FAC_IDCCP'], 'el IdCCP timbrado debe ser el que se valido'


def test_el_payload_del_traslado_va_en_ceros_y_con_el_complemento(client, auth_headers, viaje):
    from cfdi_service import construir_payload, emisor_config
    r = client.post('/api/cfdi/carta-porte', headers=auth_headers, json={'pedId': viaje['ped']['PED_ID']})
    fac = query("SELECT * FROM CFDI_FACTURAS WHERE FAC_ID=?", [r.get_json()['fac_id']])[0]
    payload = construir_payload(fac, emisor_config(1))
    assert payload['type'] == 'T'
    assert payload['items'][0]['product']['price'] == 0
    assert payload['items'][0]['product']['taxes'] == []
    assert 'payment_form' not in payload and 'use' not in payload
    assert payload['complements'][0]['type'] == 'carta_porte'
    assert payload['complements'][0]['data']['Mercancias']['Autotransporte']['PermSCT'] == 'TPAF01'


def test_no_se_emiten_dos_cartas_porte_del_mismo_pedido(client, auth_headers, viaje):
    p = {'pedId': viaje['ped']['PED_ID']}
    assert client.post('/api/cfdi/carta-porte', headers=auth_headers, json=p).status_code == 200
    r = client.post('/api/cfdi/carta-porte', headers=auth_headers, json=p)
    assert r.status_code == 409
    assert 'ya tiene la Carta Porte' in r.get_json()['error']


def test_el_pedido_sin_datos_del_sat_explica_que_falta(client, auth_headers, emisor_fiscal, limpia):
    veh = _veh_completo()
    execute("UPDATE VEHICULOS SET VEH_POLIZA='' WHERE VEH_ID=?", [veh['VEH_ID']])
    cho = _cho_completo()
    ped = _pedido_completo(veh=query("SELECT * FROM VEHICULOS WHERE VEH_ID=?", [veh['VEH_ID']])[0], cho=cho)
    limpia['VEHICULOS'].append(veh['VEH_ID'])
    limpia['CHOFERES'].append(cho['CHO_ID'])
    limpia['PEDIDOS'].append(ped['PED_ID'])
    r = client.post('/api/cfdi/carta-porte', headers=auth_headers, json={'pedId': ped['PED_ID']})
    assert r.status_code == 400
    cuerpo = r.get_json()
    assert cuerpo['dato_faltante'] is True
    assert 'poliza' in cuerpo['error'] and 'Vehiculos' in cuerpo['error']


def test_un_operador_no_emite_carta_porte(client, auth_headers_operador, viaje):
    r = client.post('/api/cfdi/carta-porte', headers=auth_headers_operador,
                    json={'pedId': viaje['ped']['PED_ID']})
    assert r.status_code in (401, 403)


def test_el_vehiculo_rechaza_catalogos_inventados(client, auth_headers, limpia):
    unidad = 'CP-' + uuid.uuid4().hex[:5].upper()
    r = client.post('/api/vehiculos', headers=auth_headers,
                    json={'unidad': unidad, 'placas': 'XYZ9876', 'configSat': 'NO-EXISTE'})
    for v in query("SELECT VEH_ID FROM VEHICULOS WHERE EMP_ID=1 AND VEH_UNIDAD=?", [unidad]):
        limpia['VEHICULOS'].append(v['VEH_ID'])
    assert r.status_code == 400
    assert 'catalogo del SAT' in r.get_json()['error']


def test_el_vehiculo_guarda_sus_datos_del_sat(client, auth_headers, limpia):
    unidad = 'CP-' + uuid.uuid4().hex[:5].upper()
    r = client.post('/api/vehiculos', headers=auth_headers,
                    json={'unidad': unidad, 'placas': 'XYZ9876', 'anio': '2022', 'configSat': 'c2',
                          'permisoSct': 'tpaf01', 'numPermisoSct': 'SCT-7788',
                          'aseguradora': 'GNP', 'poliza': 'P-123', 'pesoBrutoT': 7.5})
    assert r.status_code == 200, r.get_json()
    veh = query("SELECT * FROM VEHICULOS WHERE EMP_ID=1 AND VEH_UNIDAD=?", [unidad])[0]
    limpia['VEHICULOS'].append(veh['VEH_ID'])
    assert veh['VEH_CONFIG_SAT'] == 'C2' and veh['VEH_PERMISO_SCT'] == 'TPAF01'
    assert veh['VEH_ASEGURADORA'] == 'GNP' and float(veh['VEH_PESO_BRUTO_T']) == 7.5


def test_guardar_los_datos_fiscales_no_borra_lo_que_la_pantalla_no_mando(client, auth_headers, emisor_fiscal):
    """Si el catalogo de estados no alcanza a cargar, guardar no debe vaciar el estado."""
    client.put('/api/cfdi/empresa-fiscal', headers=auth_headers, json={
        'rfc': 'TDE200101AB1', 'razonSocial': 'TRANSPORTES DEMO', 'regimenFiscal': '601',
        'codigoPostal': '45040', 'estado': 'JAL', 'claveProdCp': '24112004'})
    r = client.put('/api/cfdi/empresa-fiscal', headers=auth_headers, json={
        'rfc': 'TDE200101AB1', 'razonSocial': 'TRANSPORTES DEMO', 'regimenFiscal': '601',
        'codigoPostal': '45040'})
    assert r.status_code == 200
    fisc = query("SELECT * FROM CFDI_EMPRESA_FISCAL WHERE EMP_ID=1")[0]
    assert fisc['FISC_ESTADO'] == 'JAL'
    assert fisc['FISC_CLAVE_PROD_CP'] == '24112004'


def test_la_clave_del_producto_transportado_se_valida(client, auth_headers, emisor_fiscal):
    r = client.put('/api/cfdi/empresa-fiscal', headers=auth_headers, json={
        'rfc': 'TDE200101AB1', 'razonSocial': 'TRANSPORTES DEMO', 'regimenFiscal': '601',
        'codigoPostal': '45040', 'claveProdCp': '123'})
    assert r.status_code == 400
    assert 'c_ClaveProdServCP' in r.get_json()['error'] or '8 digitos' in r.get_json()['error']


def test_la_lista_de_facturas_distingue_la_carta_porte(client, auth_headers, viaje):
    """Sin esto la tarjeta del panel decia "no has emitido ninguna" con una ya emitida."""
    r = client.post('/api/cfdi/carta-porte', headers=auth_headers, json={'pedId': viaje['ped']['PED_ID']})
    assert r.status_code == 200
    fac_id = r.get_json()['fac_id']
    lista = client.get('/api/cfdi/facturas', headers=auth_headers).get_json()['data']
    fila = [f for f in lista if f['FAC_ID'] == fac_id]
    assert fila, 'la Carta Porte no aparece en la lista de facturas'
    assert fila[0]['FAC_CARTA_PORTE'] == 'S' and fila[0]['FAC_TIPO'] == 'T'
    assert fila[0]['FAC_IDCCP']
