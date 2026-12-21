import Constants from 'expo-constants';

export const FALLBACK_API_URL = 'https://lastmile-platform.onrender.com';

export const API_URL = Constants?.expoConfig?.extra?.apiUrl || FALLBACK_API_URL;

export const SUPPORT_EMAIL = 'soporte@lastmile-platform.onrender.com';

export default { API_URL, FALLBACK_API_URL, SUPPORT_EMAIL };
