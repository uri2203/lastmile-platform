-- 009 - Guardar el identificador que da el PAC a cada factura
--
-- Para bajar el PDF o el XML timbrado hay que pedirselos al proveedor
-- (Facturapi: /invoices/<id>/pdf y /invoices/<id>/xml) y ese <id> no se
-- guardaba en ningun lado: solo se usaba el UUID del SAT, que no sirve para
-- esa llamada. Sin esta columna, una factura timbrada no se puede volver a
-- descargar nunca.

ALTER TABLE CFDI_FACTURAS ADD COLUMN IF NOT EXISTS FAC_PROVIDER_ID TEXT;

COMMENT ON COLUMN CFDI_FACTURAS.FAC_PROVIDER_ID IS
    'Id de la factura en el PAC (Facturapi), para descargar PDF y XML';
