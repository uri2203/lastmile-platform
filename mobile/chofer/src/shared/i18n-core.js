/**
 * @module i18n-core
 * @description Nucleo de idiomas sin dependencias de React Native (se puede
 * probar en node). Guarda el idioma actual, traduce claves con variables
 * {x} y plurales (_one/_other) y da el locale para Intl.
 *
 * El modulo i18n.js (React Native) detecta el idioma del telefono, guarda la
 * eleccion del usuario y aplica RTL; formatters/validators solo usan este.
 */
import LOCALES from './locales';

/** Los 12 idiomas que promete el producto. */
export const SUPPORTED_LANGUAGES = ['es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl'];

export const DEFAULT_LANGUAGE = 'es';

/** Idiomas que se escriben de derecha a izquierda. */
export const RTL_LANGUAGES = ['ar'];

/** Nombre de cada idioma escrito en su propio idioma (para el selector). */
export const LANGUAGE_NAMES = {
  es: 'Español',
  en: 'English',
  pt: 'Português',
  fr: 'Français',
  de: 'Deutsch',
  zh: '中文',
  ja: '日本語',
  ko: '한국어',
  ar: 'العربية',
  hi: 'हिन्दी',
  it: 'Italiano',
  nl: 'Nederlands',
};

/** Locale de Intl para fechas, horas y montos en cada idioma. */
export const INTL_LOCALES = {
  es: 'es-MX',
  en: 'en-US',
  pt: 'pt-BR',
  fr: 'fr-FR',
  de: 'de-DE',
  zh: 'zh-CN',
  ja: 'ja-JP',
  ko: 'ko-KR',
  ar: 'ar',
  hi: 'hi-IN',
  it: 'it-IT',
  nl: 'nl-NL',
};

let currentLanguage = DEFAULT_LANGUAGE;
const listeners = new Set();

/**
 * Convierte un locale del telefono ("en_US", "pt-BR", "zh-Hans-CN") al
 * idioma soportado; si no hay, regresa espanol.
 */
export function resolveLanguage(tag) {
  if (!tag || typeof tag !== 'string') return DEFAULT_LANGUAGE;
  const base = tag.trim().replace('_', '-').split('-')[0].toLowerCase();
  return SUPPORTED_LANGUAGES.includes(base) ? base : DEFAULT_LANGUAGE;
}

export function isSupportedLanguage(lang) {
  return SUPPORTED_LANGUAGES.includes(lang);
}

export function getLanguage() {
  return currentLanguage;
}

export function isRTL(lang = currentLanguage) {
  return RTL_LANGUAGES.includes(lang);
}

export function getIntlLocale(lang = currentLanguage) {
  return INTL_LOCALES[lang] || INTL_LOCALES[DEFAULT_LANGUAGE];
}

/** Cambia el idioma en memoria y avisa a los suscriptores (pantallas). */
export function setCurrentLanguage(lang) {
  const next = isSupportedLanguage(lang) ? lang : DEFAULT_LANGUAGE;
  if (next === currentLanguage) return next;
  currentLanguage = next;
  listeners.forEach((listener) => {
    try {
      listener(next);
    } catch (error) {
      // Un suscriptor roto no debe impedir que los demas cambien de idioma.
    }
  });
  return next;
}

export function subscribeLanguage(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function lookup(dict, key) {
  if (!dict) return undefined;
  const value = dict[key];
  return typeof value === 'string' ? value : undefined;
}

function interpolate(text, vars) {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (match, name) =>
    Object.prototype.hasOwnProperty.call(vars, name) && vars[name] !== undefined && vars[name] !== null
      ? String(vars[name])
      : match
  );
}

/**
 * Traduce una clave. Con vars.count usa la forma _one/_other si existe.
 * Orden de respaldo: idioma pedido -> espanol -> la clave (nunca truena).
 */
export function translate(lang, key, vars) {
  const dict = LOCALES[lang] || LOCALES[DEFAULT_LANGUAGE];
  const fallback = LOCALES[DEFAULT_LANGUAGE];
  let text;
  if (vars && typeof vars.count === 'number') {
    const form = vars.count === 1 ? '_one' : '_other';
    text = lookup(dict, key + form) || lookup(fallback, key + form);
  }
  if (text === undefined) text = lookup(dict, key);
  if (text === undefined) text = lookup(fallback, key);
  if (text === undefined) return key;
  return interpolate(text, vars);
}

/** Traduce en el idioma actual. */
export function t(key, vars) {
  return translate(currentLanguage, key, vars);
}

/** ¿Existe la clave (o su forma plural) en el idioma? */
export function hasKey(lang, key) {
  const dict = LOCALES[lang];
  return !!dict && (typeof dict[key] === 'string' || typeof dict[key + '_other'] === 'string');
}

export { LOCALES };

export default {
  SUPPORTED_LANGUAGES,
  DEFAULT_LANGUAGE,
  RTL_LANGUAGES,
  LANGUAGE_NAMES,
  INTL_LOCALES,
  resolveLanguage,
  isSupportedLanguage,
  getLanguage,
  isRTL,
  getIntlLocale,
  setCurrentLanguage,
  subscribeLanguage,
  translate,
  t,
  hasKey,
};
