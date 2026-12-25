/**
 * @module numbers
 * @description Lee numeros escritos con el teclado de cualquiera de los 12
 * idiomas (montos, pesos, valor declarado), sin dependencias de React Native.
 *
 * Acepta coma o punto decimal ("2,5" en de/fr/it/nl/pt), separadores de miles
 * (punto, coma, espacio, apostrofe), digitos arabes ("١٢٣٫٥"), persas,
 * devanagari ("१२३.५") y de ancho completo ("１２３．５"), y quita "$"/"MXN".
 * Antes se usaba parseFloat: "1.234,50" se leia como 1.234 y "2,5" como 2.
 */
import { getIntlLocale } from './i18n-core';

const DIGIT_BLOCKS = [
  0x0660, // arabe-indio ٠-٩
  0x06f0, // arabe extendido (persa/urdu) ۰-۹
  0x0966, // devanagari ०-९
  0xff10, // ancho completo ０-９
];

/** Convierte digitos de otros sistemas y separadores locales a ASCII. */
export function normalizeDigits(text) {
  let out = '';
  for (const ch of String(text ?? '')) {
    const code = ch.codePointAt(0);
    const block = DIGIT_BLOCKS.find((start) => code >= start && code <= start + 9);
    if (block !== undefined) {
      out += String(code - block);
    } else if (ch === '\u066B' || ch === '\uFF0E') {
      out += '.'; // separador decimal arabe, punto de ancho completo
    } else if (ch === '\u066C' || ch === '\uFF0C' || ch === '\u060C') {
      out += ','; // separador de miles arabe, coma de ancho completo, coma arabe
    } else {
      out += ch;
    }
  }
  return out;
}

/** Separador decimal del idioma ("." en es-MX/en/zh/ja/ko/hi, "," en de/fr/it/nl/pt). */
export function decimalSeparator(locale = getIntlLocale()) {
  try {
    const sample = normalizeDigits(new Intl.NumberFormat(locale).format(1.5));
    const sep = sample.replace(/[0-9]/g, '').trim();
    if (sep === ',' || sep === '.') return sep;
  } catch (error) {
    // sin Intl: punto
  }
  return '.';
}

/**
 * Numero positivo escrito en cualquier idioma, o NaN.
 * @param {string|number} input
 * @param {{locale?: string, maxDecimals?: number}} [opts]
 *  Un solo separador con exactamente 3 digitos despues ("1,500" / "1.500")
 *  es ambiguo: si se permiten 3 decimales y es el separador decimal del
 *  idioma, es decimal; si no, es de miles.
 */
export function parseLocaleNumber(input, { locale = getIntlLocale(), maxDecimals = 2 } = {}) {
  const factor = 10 ** maxDecimals;
  if (typeof input === 'number') return Number.isFinite(input) && input >= 0 ? Math.round(input * factor) / factor : NaN;
  let s = normalizeDigits(input).trim();
  if (!s) return NaN;
  // Moneda, unidades comunes, espacios (incluye NBSP y espacio fino) y apostrofes de miles.
  s = s.replace(/MXN|MX\$|\$|kg|[\s\u00A0\u202F'’]/gi, '');
  if (!/^[0-9.,]+$/.test(s)) return NaN; // tambien rechaza negativos

  const lastDot = s.lastIndexOf('.');
  const lastComma = s.lastIndexOf(',');
  let decimalSep = null;
  if (lastDot >= 0 && lastComma >= 0) {
    decimalSep = lastDot > lastComma ? '.' : ',';
  } else if (lastDot >= 0 || lastComma >= 0) {
    const sep = lastDot >= 0 ? '.' : ',';
    const parts = s.split(sep);
    if (parts.length > 2) {
      decimalSep = null; // "1.234.567"
    } else if (parts[1].length === 3) {
      decimalSep = maxDecimals >= 3 && sep === decimalSeparator(locale) ? sep : null;
    } else {
      decimalSep = sep; // "250,5" / "12.75"
    }
  }

  let normalized;
  const intRaw = decimalSep ? s.slice(0, s.lastIndexOf(decimalSep)) : s;
  // Miles bien agrupados: "1.234.567" si, "1,2,3" o "12.34.5" no.
  if (/[.,]/.test(intRaw) && !/^\d{1,3}([.,])\d{3}(?:\1\d{3})*$/.test(intRaw)) return NaN;
  if (decimalSep) {
    const decPart = s.slice(s.lastIndexOf(decimalSep) + 1);
    if (/[.,]/.test(decPart) || decPart.length > maxDecimals) return NaN;
    normalized = `${intRaw.replace(/[.,]/g, '') || '0'}.${decPart || '0'}`;
  } else {
    normalized = s.replace(/[.,]/g, '');
  }
  if (!/^\d+(\.\d+)?$/.test(normalized)) return NaN;
  const value = Number(normalized);
  return Number.isFinite(value) ? Math.round(value * factor) / factor : NaN;
}

export default { normalizeDigits, decimalSeparator, parseLocaleNumber };
