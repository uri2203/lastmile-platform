# Lanzamiento mundial de Last-Mile: qué funciona por país y qué falta

Estado al 28 de diciembre de 2026, en la rama `feat/lanzamiento-mundial`.

La empresa elige su país en el alta. De ese país salen la moneda, la zona horaria (el "hoy" del negocio), las unidades (km o mi), el teléfono en E.164, el formato de dirección y de código postal, el número fiscal, el impuesto, la factura y los avisos legales.

Las empresas que ya existían quedan como México y siguen funcionando igual que antes. CFDI, Carta Porte, RFC, OXXO y SPEI solo aparecen para empresas de México.

## 1. Qué funciona ya en todos los países del alta

- **Alta:** país, zona horaria, número fiscal (opcional fuera de México), teléfono E.164, precio en la moneda en que se va a cobrar y avisos de la región.
- **Operación:** pedidos, cobro contra entrega, tarifas y liquidaciones en la moneda de la empresa. La geocodificación ya no supone México.
- **Tablero y COD:** "hoy" se cuenta con la zona horaria de la empresa.
- **Teléfonos:** los que se capturan en el panel (choferes, pedidos, clientes, usuarios) se guardan en E.164 con la lada del país.
- **Plan:** se cobra con Stripe en la moneda local, con los métodos locales del país. Los países sin precio propio pagan en USD. Mercado Pago funciona en México y Latinoamérica, con una cuenta por país.
- **Factura genérica:**
  - numeración consecutiva, números fiscales y el impuesto del país (tasa ajustable por empresa);
  - impresión y PDF en los 12 idiomas, con los importes en el formato de cada idioma;
  - se puede emitir desde un envío entregado, una sola vez por envío.
- **Cookies:** en la UE, Reino Unido, Suiza y Brasil se pide consentimiento con "Rechazar" igual de visible y opciones por tipo.

## 2. Tabla por país

Significado de las columnas:
- **Factura:** "genérica" quiere decir que es válida como factura simple. "comprobante interno" quiere decir que el país exige factura electrónica, así que el documento se marca como no fiscal y se avisa.
- **Legal:** "pendiente" quiere decir que la página dice claramente que el texto está pendiente de revisión legal.

| País | Moneda de operación / del plan | Factura en Last-Mile | Factura electrónica obligatoria (no disponible aún) | Legal |
|---|---|---|---|---|
| México | MXN / MXN | CFDI 4.0, Carta Porte, complemento de pagos | — (ya integrado con FacturAPI) | publicado (LFPDPPP) |
| Estados Unidos, Puerto Rico | USD / USD | genérica (sales tax configurable por estado) | — | publicado (privacidad EE. UU.), revisar estatales |
| Canadá | CAD / CAD | genérica (GST/HST/PST configurable) | — | pendiente (PIPEDA, Ley 25 de Quebec) |
| Reino Unido | GBP / GBP | genérica (VAT 20 %) | — | pendiente (UK GDPR, PECR) |
| Irlanda, Luxemburgo, Austria, Países Bajos | EUR / EUR | genérica | — | pendiente (GDPR) |
| Alemania | EUR / EUR | genérica, con aviso de e-Rechnung | emitirla será obligatorio en 2027-2028 (XRechnung/ZUGFeRD) | pendiente (GDPR, Impressum) |
| España | EUR / EUR | comprobante interno | VeriFactu / TicketBAI / B2B (AEAT) | pendiente (GDPR, LOPDGDD) |
| Francia | EUR / EUR | comprobante interno | PDP / PPF (septiembre de 2026) | pendiente (GDPR, CNIL) |
| Bélgica | EUR / EUR | comprobante interno | Peppol B2B (2026) | pendiente (GDPR) |
| Italia | EUR / EUR | comprobante interno | SdI / FatturaPA | pendiente (GDPR, Garante) |
| Portugal | EUR / EUR | comprobante interno | software certificado AT (ATCUD/SAF-T) | pendiente (GDPR) |
| Suiza | CHF / CHF | genérica (MWST 8.1 %) | — | pendiente (nFADP) |
| Brasil | BRL / BRL | comprobante interno | NF-e / NFS-e / CT-e | pendiente (LGPD) |
| Colombia, Argentina, Chile, Perú, Uruguay, Ecuador | moneda local (Ecuador USD) / la misma | comprobante interno | DIAN / ARCA / SII / SUNAT / DGI / SRI | pendiente (ley local) |
| Centroamérica, Rep. Dominicana, Bolivia, Paraguay | moneda local / USD | comprobante interno (Honduras: genérica) | FEL, Hacienda, DGI, e-CF, SIAT, SIFEN, DTE | pendiente |
| India | INR / INR | comprobante interno | e-Invoice GST (IRP) | pendiente (DPDP Act 2023) |
| Australia, Nueva Zelanda, Singapur, Hong Kong | moneda local / la misma | genérica | — | pendiente (Privacy Act, PDPA, PDPO) |
| Japón | JPY / JPY | genérica (factura calificada con número T) | — | pendiente (APPI) |
| Corea del Sur | KRW / KRW | comprobante interno | 전자세금계산서 (NTS) | pendiente (PIPA) |
| Taiwán | TWD / TWD | comprobante interno | 電子發票 (e-GUI) | pendiente (PDPA) |
| Arabia Saudita | SAR / SAR | comprobante interno | Fatoora (ZATCA) | pendiente (PDPL) |
| Emiratos | AED / AED | comprobante interno | e-invoicing FTA (por fases desde 2026) | pendiente (PDPL) |
| Egipto | EGP / EGP | comprobante interno | E-Invoice ETA | pendiente (Ley 151/2020) |
| Qatar, Kuwait | moneda local / la misma | genérica (sin IVA hoy) | — | pendiente |

**Integrar la factura electrónica de cada país:** el patrón ya existe. `fiscal_providers.py` declara el sistema de cada país, devuelve `no_disponible` con un aviso claro, y la factura genérica sale marcada como comprobante interno. Lo que falta es contratar un proveedor por país, o uno global de factura electrónica, y conectarlo igual que FacturAPI en México.

**Registro de impuestos:** el plan sale sin impuestos fuera de México. Con `STRIPE_TAX_ENABLED=1`, Stripe Tax calcula IVA/VAT/GST y pide el número fiscal en el checkout. Para cobrar impuestos en cada país, ORDINAL-BiA tiene que estar registrada ahí. Ver la sección 4.

## 3. Textos legales que necesita cada región

La landing, el alta y el panel ya enlazan la página de cada región. Mientras no haya un texto revisado, la página dice "pendiente de revisión legal". **No hay texto legal redactado por la herramienta.** Esto es lo que debe preparar un abogado de cada región:

| Región | Documentos |
|---|---|
| UE (DE, AT, FR, BE, NL, IT, ES, PT, IE, LU) | Aviso de privacidad (arts. 13 y 14 del RGPD); contrato de encargado de tratamiento (art. 28) para los datos de los clientes finales de cada empresa; política de cookies (ePrivacy); términos B2B; lista de subencargados y transferencias internacionales (CCT); representante en la UE (art. 27) si no hay establecimiento; Impressum en DE y AT |
| Reino Unido | Aviso de privacidad (UK GDPR); DPA; política de cookies (PECR); addendum IDTA para transferencias; representante en el Reino Unido |
| Suiza | Aviso de privacidad (nFADP); DPA; política de cookies |
| Brasil | Aviso de privacidad (LGPD) con un encargado (DPO) designado; términos; política de cookies |
| EE. UU. | Revisar `privacidad-eeuu.html`: avisos de CCPA/CPRA y de las leyes estatales (VA, CO, CT, TX...), "Do Not Sell/Share" y términos B2B |
| Canadá | Aviso de privacidad (PIPEDA) y Ley 25 de Quebec, con el texto en francés para Quebec |
| India | Aviso y consentimiento (DPDP Act 2023), con un responsable de quejas |
| Japón, Corea, Taiwán, Singapur, Hong Kong, Australia, Nueva Zelanda | Aviso de privacidad según la ley local (APPI, PIPA, PDPA, PDPO, Privacy Act). Corea: consentimiento separado para transferencias al extranjero |
| Arabia Saudita, Emiratos, Egipto, Qatar, Kuwait | Aviso de privacidad (PDPL y leyes locales); términos; en Arabia Saudita, el registro ante SDAIA si aplica |
| Latinoamérica (sin México) | Aviso de privacidad según la ley local (Ley 1581, 25.326, 19.628/21.719, 29733, 18.331, LOPDP...) y términos |

## 4. Lo que solo puede hacer el dueño

1. **Confirmar los precios por moneda.** Son equivalentes redondeados de 999, 2,499 y 5,999 MXN, y están marcados como "por confirmar". Se revisan en el panel SaaS (`PUT /api/saas/precios-moneda`).
2. **En Stripe:**
   - activar las monedas y los métodos locales en el Dashboard (SEPA, iDEAL, Bancontact, Bacs, BECS, ACH, Konbini, Boleto, PIX, Multibanco, TWINT, PayNow, EPS, Alipay);
   - activar Stripe Tax con `STRIPE_TAX_ENABLED=1` y dar de alta los registros fiscales: OSS/IOSS de la UE, VAT del Reino Unido, GST de Australia, Nueva Zelanda, Singapur e India, VAT de Arabia Saudita y Emiratos, sales tax de los estados de EE. UU. donde haya nexo, entre otros.
3. **Mercado Pago:** abrir una cuenta en cada país de Latinoamérica y configurar `MP_ACCESS_TOKEN_<PAÍS>` y `MP_WEBHOOK_SECRET_<PAÍS>`.
4. **Revisión legal** por región (sección 3) y publicar los textos revisados.
5. **Factura electrónica:** elegir un proveedor por país, o uno global, para los países marcados como "comprobante interno".
6. **Confirmar las tasas de impuesto iniciales** de `paises.py`. Cada empresa puede ajustar la suya.
