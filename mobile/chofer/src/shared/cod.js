/**
 * @module cod
 * @description Cobro contra entrega (COD) sin dependencias de React Native.
 *
 * El monto lo teclea el chofer con el teclado de su idioma: puede venir con
 * coma decimal ("1.234,50" en de/fr/it/nl/pt), con digitos arabes
 * ("١٢٣٫٥٠"), devanagari ("१२३.५०") o de ancho completo ("１２３．５"), con
 * simbolo de moneda o espacios. Antes solo se cambiaba la primera coma por
 * punto y "1.234,50" se cobraba como 1.234.
 */

import { parseLocaleNumber, normalizeDigits } from './numbers';

const COD_METHODS = ['COD', 'EFECTIVO', 'CONTRA_ENTREGA', 'CONTRAENTREGA', 'CASH'];

/** ¿La forma de pago es efectivo / contra entrega? */
export function isCashMethod(method) {
  return COD_METHODS.includes(String(method || '').trim().toUpperCase().replace(/\s+/g, '_'));
}

/** ¿La entrega pide registrar cobro? (el backend manda cod_required). */
export function requiresCod(delivery) {
  if (typeof delivery?.cod_required === 'boolean') return delivery.cod_required;
  return isCashMethod(delivery?.metodo_pago || delivery?.payment_method);
}

/**
 * Monto cobrado escrito en cualquier idioma (2 decimales como maximo).
 * "1.234,50" -> 1234.5 ; "250,5" -> 250.5 ; "١٢٣٫٥" -> 123.5 ; "1,500" -> 1500.
 */
export function parseLocaleAmount(input, locale) {
  return parseLocaleNumber(input, { locale, maxDecimals: 2 });
}

/**
 * Valida el monto cobrado. Regresa { ok, amount, error } donde error es la
 * clave de i18n del problema.
 */
export function validateCodAmount(input, locale) {
  const amount = parseLocaleAmount(input, locale);
  if (!Number.isFinite(amount) || amount <= 0) {
    return { ok: false, amount: NaN, error: 'detail.codInvalidAmount' };
  }
  return { ok: true, amount, error: null };
}

/** Monto sugerido en el campo (monto esperado con 2 decimales o vacio). */
export function suggestedCodAmount(expected) {
  const n = Number(expected || 0);
  return n > 0 ? n.toFixed(2) : '';
}

export default {
  isCashMethod,
  requiresCod,
  normalizeDigits,
  parseLocaleAmount,
  validateCodAmount,
  suggestedCodAmount,
};
