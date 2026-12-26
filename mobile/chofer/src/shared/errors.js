/**
 * @module errors
 * @description Mensaje de error para el usuario en su idioma.
 *
 * El backend responde en espanol; en los otros 11 idiomas se muestra un
 * texto traducido segun el codigo del error (o el estado HTTP) y, si no hay,
 * el mensaje de respaldo de la pantalla. En espanol se respeta el detalle
 * que manda el servidor.
 */
import { t, getLanguage, hasKey } from './i18n-core';

export function localizedError(error, fallbackKey) {
  if (error?.i18nKey) return t(error.i18nKey, error.i18nVars);
  const code = error?.data?.code || error?.code;
  if (typeof code === 'string' && hasKey(getLanguage(), `apiError.${code}`)) {
    return t(`apiError.${code}`, error?.data || undefined);
  }
  const status = Number(error?.status);
  if (status === 0) return t('api.network');
  if (status === 408) return t('api.timeout');
  if (status === 429) return t('api.tooMany');
  if (status >= 500) return t('api.server');
  if (status === 401) return t('api.sessionExpired');
  const serverMessage = error?.data?.error || error?.data?.message;
  if (getLanguage() === 'es' && serverMessage) return serverMessage;
  if (fallbackKey) return t(fallbackKey);
  return serverMessage || t('common.unknownError');
}

export default { localizedError };
