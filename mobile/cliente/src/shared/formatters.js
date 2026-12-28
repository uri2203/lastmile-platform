/**
 * @module formatters
 * @description Formatos de la app (montos, fechas, horas, telefono, RFC y
 * estados) en el idioma activo. Fechas y montos usan Intl con el locale del
 * idioma; si Intl falla en el telefono, hay un formato manual de respaldo.
 */
import { t, getIntlLocale } from './i18n-core';

function toDate(date) {
  if (!date) return null;
  const d = date instanceof Date ? date : new Date(date);
  return isNaN(d.getTime()) ? null : d;
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

// Moneda de la empresa de la sesion (la manda /api/auth/login). Las empresas de
// Mexico (y cualquier sesion vieja sin el dato) siguen en MXN.
let monedaEmpresa = 'MXN';

export function setMoneda(codigo) {
  const c = String(codigo || '').trim().toUpperCase();
  monedaEmpresa = /^[A-Z]{3}$/.test(c) ? c : 'MXN';
}

export function getMoneda() {
  return monedaEmpresa;
}

// Unidades de distancia de la empresa (km o mi; la manda /api/auth/login).
let unidadesEmpresa = 'km';

export function setUnidades(u) {
  unidadesEmpresa = String(u || '').trim().toLowerCase() === 'mi' ? 'mi' : 'km';
}

export function getUnidades() {
  return unidadesEmpresa;
}

/** Kilometros en la unidad de la empresa, redondeado a 1 decimal (numero). */
export function kmEnUnidad(km) {
  const n = Number(km) || 0;
  return Math.round((unidadesEmpresa === 'mi' ? n / 1.609344 : n) * 10) / 10;
}

/**
 * Monto con la puntuacion del idioma en la moneda de la empresa. En pesos
 * mexicanos siempre lleva "MXN" para que no se confunda con otra moneda (p. ej.
 * "$1,234.56 MXN", "1.234,56 $ MXN"); en otra moneda, su simbolo o codigo
 * ("1.234,56 €", "¥8,300").
 * @param {number} amount
 * @param {string} [locale] - locale de Intl; por defecto el del idioma activo.
 * @param {string} [currency] - moneda del monto; por defecto la de la empresa.
 */
export function formatCurrency(amount, locale = getIntlLocale(), currency) {
  const moneda = (currency && /^[A-Za-z]{3}$/.test(currency)) ? currency.toUpperCase() : monedaEmpresa;
  if (moneda !== 'MXN') {
    let n = Number(amount);
    if (amount === null || amount === undefined || isNaN(n)) n = 0;
    try {
      return new Intl.NumberFormat(locale, { style: 'currency', currency: moneda }).format(n);
    } catch (error) {
      return `${n.toFixed(2)} ${moneda}`;
    }
  }
  let num = Number(amount);
  if (amount === null || amount === undefined || isNaN(num)) num = 0;
  let text;
  try {
    text = new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: 'MXN',
      currencyDisplay: 'narrowSymbol',
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(num);
  } catch (error) {
    try {
      text = new Intl.NumberFormat(locale, {
        style: 'currency',
        currency: 'MXN',
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(num);
    } catch (error2) {
      const sign = num < 0 ? '-' : '';
      const [ints, decs] = Math.abs(num).toFixed(2).split('.');
      text = `${sign}$${ints.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${decs}`;
    }
  }
  return /MXN|MX\$/.test(text) ? text : `${text} MXN`;
}

/**
 * Fecha corta en el idioma activo (p. ej. "22 sept 2026", "Sep 22, 2026",
 * "2026年9月22日").
 */
export function formatDate(date, locale = getIntlLocale()) {
  const d = toDate(date);
  if (!d) return '';
  try {
    return new Intl.DateTimeFormat(locale, { day: '2-digit', month: 'short', year: 'numeric' }).format(d);
  } catch (error) {
    return `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}/${d.getFullYear()}`;
  }
}

/** Hora (HH:mm o h:mm a. m. segun el idioma). */
export function formatTime(date, locale = getIntlLocale()) {
  const d = toDate(date);
  if (!d) return '';
  try {
    return new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' }).format(d);
  } catch (error) {
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
}

/** Fecha y hora en el idioma activo. */
export function formatDateTime(date, locale = getIntlLocale()) {
  const d = toDate(date);
  if (!d) return '';
  return `${formatDate(d, locale)}, ${formatTime(d, locale)}`;
}

/**
 * Tiempo relativo en el idioma activo ("hace 5 min", "5 min ago", "il y a 5 min").
 * @param {string|Date} date
 * @param {Date} [now] - para pruebas.
 */
export function formatRelativeTime(date, now = new Date()) {
  const d = toDate(date);
  if (!d) return '';

  const diffSec = Math.floor((now.getTime() - d.getTime()) / 1000);
  const diffMin = Math.floor(diffSec / 60);
  const diffHrs = Math.floor(diffMin / 60);
  const diffDays = Math.floor(diffHrs / 24);
  const diffWeeks = Math.floor(diffDays / 7);
  const diffMonths = Math.floor(diffDays / 30);

  if (diffSec < 0) return t('time.justNow');
  if (diffSec < 60) return t('time.seconds');
  if (diffMin < 60) return t('time.minutes', { count: diffMin });
  if (diffHrs < 24) return t('time.hours', { count: diffHrs });
  if (diffDays < 7) return t('time.days', { count: diffDays });
  if (diffWeeks < 4) return t('time.weeks', { count: diffWeeks });
  if (diffMonths < 12) return t('time.months', { count: diffMonths });
  return formatDate(d);
}

/**
 * Telefono mexicano de 10 digitos como "(55) 1234-5678".
 */
export function formatPhone(phone) {
  if (!phone) return '';
  const str = String(phone);
  const digits = str.replace(/\D/g, '');
  if (digits.length !== 10) return str;
  return `(${digits.slice(0, 2)}) ${digits.slice(2, 6)}-${digits.slice(6)}`;
}

/** RFC en mayusculas. */
export function formatRFC(rfc) {
  if (!rfc) return '';
  return String(rfc).trim().toUpperCase();
}

const STATUS_COLORS = {
  PENDIENTE: { color: '#d97706', bgColor: '#fef3c7' },
  ASIGNADO: { color: '#7c3aed', bgColor: '#ede9fe' },
  RECOLECTADO: { color: '#0891b2', bgColor: '#cffafe' },
  EN_RUTA: { color: '#2563eb', bgColor: '#dbeafe' },
  ENTREGADO: { color: '#16a34a', bgColor: '#dcfce7' },
  CANCELADO: { color: '#dc2626', bgColor: '#fee2e2' },
  FALLIDO: { color: '#b91c1c', bgColor: '#fef2f2' },
  NO_ENTREGADO: { color: '#b91c1c', bgColor: '#fef2f2' },
  DEVUELTO: { color: '#9333ea', bgColor: '#f3e8ff' },
};

/** Estados de pedido que la app sabe nombrar en los 12 idiomas. */
export const KNOWN_STATUSES = Object.keys(STATUS_COLORS);

/**
 * Etiqueta (en el idioma activo) y colores de un estado de pedido.
 * @returns {{ label: string, color: string, bgColor: string }}
 */
export function formatStatus(status) {
  const code = String(status || '').trim().toUpperCase().replace(/\s+/g, '_');
  const colors = STATUS_COLORS[code];
  if (colors) return { label: t(`status.${code}`), ...colors };
  return { label: status || t('status.UNKNOWN'), color: '#6b7280', bgColor: '#f3f4f6' };
}

/** Porcentaje entero en el idioma activo ("85%", "85 %", "٪85"). */
export function formatPercent(value, locale = getIntlLocale()) {
  const n = Number(value) || 0;
  try {
    return new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 0 }).format(n / 100);
  } catch (error) {
    return `${Math.round(n)}%`;
  }
}

/** Recorta texto con "...". */
export function truncate(text, maxLength = 50) {
  if (!text || text.length <= maxLength) return text || '';
  return text.slice(0, maxLength) + '...';
}

export default {
  formatCurrency,
  formatDate,
  formatTime,
  formatDateTime,
  formatRelativeTime,
  formatPhone,
  formatRFC,
  formatStatus,
  formatPercent,
  truncate,
};
