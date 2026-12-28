/**
 * @module i18n
 * @description Idiomas de la app (12): detecta el idioma del telefono con
 * respaldo a espanol, guarda la eleccion del usuario en SecureStore, aplica
 * la direccion RTL para arabe (I18nManager) y da el hook useI18n para que las
 * pantallas se vuelvan a pintar al cambiar de idioma.
 *
 * Sin dependencias nuevas: el locale del telefono se lee de los modulos
 * nativos de React Native y, si no estan, de Intl.
 */
import { useSyncExternalStore } from 'react';
import { I18nManager, NativeModules, Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import {
  SUPPORTED_LANGUAGES,
  LANGUAGE_NAMES,
  resolveLanguage,
  isSupportedLanguage,
  getLanguage,
  setCurrentLanguage,
  subscribeLanguage,
  isRTL,
  getIntlLocale,
  t,
} from './i18n-core';

export const LANGUAGE_KEY = 'lastmile_language';
/** Ultima direccion (ltr/rtl) para la que ya se aviso que hay que reabrir la app. */
export const RTL_NOTICE_KEY = 'lastmile_rtl_notice';

/** Locale crudo del telefono ("es_MX", "en-US", ...) o null. */
export function getDeviceLocale() {
  try {
    if (Platform.OS === 'ios') {
      const manager = NativeModules.SettingsManager;
      const settings = manager?.settings || manager?.getConstants?.()?.settings;
      const value = settings?.AppleLanguages?.[0] || settings?.AppleLocale;
      if (value) return value;
    } else {
      const constants = typeof I18nManager.getConstants === 'function' ? I18nManager.getConstants() : I18nManager;
      if (constants?.localeIdentifier) return constants.localeIdentifier;
      const legacy = NativeModules.I18nManager?.localeIdentifier;
      if (legacy) return legacy;
    }
  } catch (error) {
    // seguimos con Intl
  }
  try {
    return Intl.DateTimeFormat().resolvedOptions().locale || null;
  } catch (error) {
    return null;
  }
}

/** Idioma del telefono si esta entre los 12; si no, espanol. */
export function getDeviceLanguage() {
  return resolveLanguage(getDeviceLocale());
}

/**
 * Pone la direccion de la interfaz segun el idioma. Regresa true si hay que
 * reiniciar la app para que React Native aplique el cambio de direccion.
 */
export function applyLayoutDirection(lang = getLanguage()) {
  const rtl = isRTL(lang);
  try {
    I18nManager.allowRTL(rtl);
    if (I18nManager.isRTL !== rtl) {
      I18nManager.forceRTL(rtl);
      return true;
    }
  } catch (error) {
    // Plataformas sin I18nManager (pruebas): no hay nada que reiniciar.
  }
  return false;
}

// Primer render ya en el idioma del telefono (sin esperar a SecureStore).
setCurrentLanguage(getDeviceLanguage());

/**
 * Carga la eleccion guardada (si la hay) y aplica la direccion. Se llama una
 * vez al arrancar la app. Regresa { language, needsRestart }.
 */
export async function initI18n() {
  let stored = null;
  try {
    stored = await SecureStore.getItemAsync(LANGUAGE_KEY);
  } catch (error) {
    stored = null;
  }
  const language = setCurrentLanguage(isSupportedLanguage(stored) ? stored : getDeviceLanguage());
  const needsRestart = applyLayoutDirection(language);
  return { language, needsRestart };
}

/**
 * Al arrancar en arabe (o al salir de el) React Native aplica la direccion
 * hasta reabrir la app. Avisa una sola vez por direccion para que no se
 * repita en cada arranque si el sistema no la aplica.
 */
export async function shouldNotifyRestart(language = getLanguage()) {
  const direction = isRTL(language) ? 'rtl' : 'ltr';
  try {
    const last = await SecureStore.getItemAsync(RTL_NOTICE_KEY);
    if (last === direction) return false;
    await SecureStore.setItemAsync(RTL_NOTICE_KEY, direction);
  } catch (error) {
    // Sin almacenamiento: avisar igual (es solo un aviso).
  }
  return true;
}

/**
 * Cambia el idioma desde el selector de Perfil y lo guarda. Si se pasa
 * null/'device', vuelve a seguir el idioma del telefono.
 * Regresa { language, needsRestart } (needsRestart: cambio de LTR<->RTL).
 */
export async function changeLanguage(lang) {
  const followDevice = !lang || lang === 'device';
  const language = setCurrentLanguage(followDevice ? getDeviceLanguage() : lang);
  try {
    if (followDevice) {
      await SecureStore.deleteItemAsync(LANGUAGE_KEY);
    } else {
      await SecureStore.setItemAsync(LANGUAGE_KEY, language);
    }
  } catch (error) {
    // Si no se pudo guardar, el cambio vale para esta sesion.
  }
  const needsRestart = applyLayoutDirection(language);
  return { language, needsRestart };
}

/** Icono que apunta "hacia adelante/atras" volteado en RTL. */
export function directionalIcon(name) {
  if (!I18nManager.isRTL) return name;
  if (name.includes('forward')) return name.replace('forward', 'back');
  if (name.includes('back')) return name.replace('back', 'forward');
  return name;
}

/** Flecha "origen -> destino" que apunta en el sentido de lectura. */
export function directionalArrow() {
  return I18nManager.isRTL ? '←' : '→';
}

/** Hook: re-pinta el componente cuando cambia el idioma. */
export function useI18n() {
  const language = useSyncExternalStore(subscribeLanguage, getLanguage, getLanguage);
  return {
    t,
    language,
    locale: getIntlLocale(language),
    isRTL: isRTL(language),
    languages: SUPPORTED_LANGUAGES,
    languageNames: LANGUAGE_NAMES,
    changeLanguage,
  };
}

export { t, getLanguage, getIntlLocale, isRTL, SUPPORTED_LANGUAGES, LANGUAGE_NAMES };

export default {
  t,
  useI18n,
  initI18n,
  shouldNotifyRestart,
  changeLanguage,
  getLanguage,
  getDeviceLanguage,
  getDeviceLocale,
  applyLayoutDirection,
  directionalIcon,
  directionalArrow,
};
