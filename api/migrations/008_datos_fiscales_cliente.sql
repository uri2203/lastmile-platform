-- 008 - Regimen fiscal y uso de CFDI por cliente (CFDI 4.0)
--
-- Para timbrar, el SAT exige el regimen fiscal del receptor y que coincida con
-- su constancia de situacion fiscal. CLIENTES_LM ya guardaba RFC, razon social
-- y CP, pero no el regimen ni el uso de CFDI, asi que cfdi_service.py mandaba
-- '601' fijo para todos: a un cliente persona fisica o en RESICO le rechazaban
-- la factura.
--
-- El emisor NO necesita columnas nuevas: su regimen y codigo postal ya viven en
-- CFDI_EMPRESA_FISCAL (FISC_REGIMEN_FISCAL, FISC_CODIGO_POSTAL); el servicio
-- simplemente no leia esa tabla.

ALTER TABLE CLIENTES_LM ADD COLUMN IF NOT EXISTS CLI_REGIMEN_FISCAL TEXT;
ALTER TABLE CLIENTES_LM ADD COLUMN IF NOT EXISTS CLI_USO_CFDI TEXT;

COMMENT ON COLUMN CLIENTES_LM.CLI_REGIMEN_FISCAL IS
    'Clave del catalogo c_RegimenFiscal del SAT (601, 612, 626...), como en la constancia del cliente';
COMMENT ON COLUMN CLIENTES_LM.CLI_USO_CFDI IS
    'Clave del catalogo c_UsoCFDI (G03 por defecto; S01 para publico en general)';

-- Los defaults viejos de CFDI_FACTURAS mentian: '601' y '00000' no son datos,
-- son relleno, y un CP '00000' no existe. Se quitan para que una factura sin
-- esos datos se note en vez de salir mal timbrada.
ALTER TABLE CFDI_FACTURAS ALTER COLUMN FAC_RECEPTOR_REGIMEN DROP DEFAULT;
ALTER TABLE CFDI_FACTURAS ALTER COLUMN FAC_RECEPTOR_CP DROP DEFAULT;
