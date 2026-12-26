import * as TaskManager from 'expo-task-manager';
import * as Location from 'expo-location';
import * as SecureStore from 'expo-secure-store';
import { t } from '../shared/i18n-core';

const BACKGROUND_TASK_NAME = 'background-location-task';

// Divulgacion destacada (politica de Google Play para ubicacion en segundo
// plano): el chofer debe aceptar una pantalla propia ANTES del dialogo del
// sistema. Se guarda la aceptacion por version del texto.
export const DISCLOSURE_KEY = 'bg_location_disclosure_v1';
let disclosureRequester = null;

/** App.js registra aqui la funcion que muestra la pantalla de divulgacion. */
export function setDisclosureRequester(fn) {
  disclosureRequester = fn;
}

export async function hasAcceptedDisclosure() {
  try {
    return (await SecureStore.getItemAsync(DISCLOSURE_KEY)) === 'accepted';
  } catch {
    return false;
  }
}

export async function setDisclosureAccepted(accepted) {
  try {
    if (accepted) {
      await SecureStore.setItemAsync(DISCLOSURE_KEY, 'accepted');
    } else {
      await SecureStore.deleteItemAsync(DISCLOSURE_KEY);
    }
  } catch (error) {
    console.error('No se pudo guardar la divulgacion de ubicacion:', error);
  }
}

async function ensureDisclosure() {
  if (await hasAcceptedDisclosure()) return true;
  if (!disclosureRequester) return false;
  const accepted = await disclosureRequester();
  if (accepted) await setDisclosureAccepted(true);
  return !!accepted;
}

/** Punto GPS para el backend (velocidad en m/s tal como la da expo-location). */
export function buildLocationPoint(location) {
  const c = location?.coords || {};
  const speed = typeof c.speed === 'number' && c.speed >= 0 ? c.speed : null;
  const heading = typeof c.heading === 'number' && c.heading >= 0 ? c.heading : null;
  return {
    latitude: c.latitude,
    longitude: c.longitude,
    accuracy: c.accuracy ?? null,
    speed_mps: speed,
    heading,
    timestamp: new Date(location?.timestamp || Date.now()).toISOString(),
  };
}

let trackingActive = false;
const trackingListeners = new Set();

function emitTrackingState() {
  trackingListeners.forEach((listener) => {
    try {
      listener();
    } catch (error) {
      console.error('tracking listener error:', error);
    }
  });
}

export function subscribeToTracking(listener) {
  trackingListeners.add(listener);
  return () => trackingListeners.delete(listener);
}

export function getTrackingState() {
  return trackingActive;
}

export async function requestPermissions() {
  const { status: foregroundStatus } = await Location.requestForegroundPermissionsAsync();
  if (foregroundStatus !== 'granted') {
    return { foreground: false, background: false };
  }

  const { status: backgroundStatus } = await Location.requestBackgroundPermissionsAsync();
  return { foreground: true, background: backgroundStatus === 'granted' };
}

export async function startBackgroundLocation() {
  // Primero la divulgacion propia; sin aceptarla no se pide ningun permiso.
  const disclosureOk = await ensureDisclosure();
  if (!disclosureOk) {
    trackingActive = false;
    emitTrackingState();
    return false;
  }

  const { status } = await Location.getForegroundPermissionsAsync();
  if (status !== 'granted') {
    const result = await requestPermissions();
    if (!result.foreground) {
      trackingActive = false;
      emitTrackingState();
      return false;
    }
  }

  const isRegistered = await TaskManager.isTaskRegisteredAsync(BACKGROUND_TASK_NAME);
  if (isRegistered) {
    trackingActive = true;
    emitTrackingState();
    return true;
  }

  try {
    await Location.startLocationUpdatesAsync(BACKGROUND_TASK_NAME, {
      accuracy: Location.Accuracy.Balanced,
      distanceInterval: 50,
      deferredUpdatesInterval: 30000,
      showsBackgroundLocationIndicator: true,
      foregroundService: {
        notificationTitle: 'Last Mile Delivery',
        notificationBody: t('gps.notificationBody'),
        notificationColor: '#6366f1',
      },
    });
    trackingActive = true;
    emitTrackingState();
    return true;
  } catch (error) {
    console.error('Failed to start background location:', error);
    trackingActive = false;
    emitTrackingState();
    return false;
  }
}

export async function stopBackgroundLocation() {
  try {
    const isRegistered = await TaskManager.isTaskRegisteredAsync(BACKGROUND_TASK_NAME);
    if (isRegistered) {
      await Location.stopLocationUpdatesAsync(BACKGROUND_TASK_NAME);
    }
  } catch (error) {
    console.error('Failed to stop background location:', error);
  } finally {
    trackingActive = false;
    emitTrackingState();
  }
}

export async function getCurrentLocation() {
  try {
    const { status } = await Location.getForegroundPermissionsAsync();
    if (status !== 'granted') {
      const result = await Location.requestForegroundPermissionsAsync();
      if (result.status !== 'granted') return null;
    }

    const location = await Location.getCurrentPositionAsync({
      accuracy: Location.Accuracy.High,
    });

    return {
      latitude: location.coords.latitude,
      longitude: location.coords.longitude,
      speed_mps: typeof location.coords.speed === 'number' && location.coords.speed >= 0
        ? location.coords.speed
        : null,
      heading: typeof location.coords.heading === 'number' && location.coords.heading >= 0
        ? location.coords.heading
        : null,
    };
  } catch (error) {
    console.error('Failed to get current location:', error);
    return null;
  }
}

export async function reportLocationToAPI(latitude, longitude, extra = {}) {
  try {
    const { post } = await import('../shared/api');
    await post('/api/gps/update', {
      latitude,
      longitude,
      speed_mps: extra.speed_mps ?? null,
      heading: extra.heading ?? null,
      timestamp: new Date().toISOString(),
    });
  } catch (error) {
    console.error('Failed to report location to API:', error);
  }
}

export default {
  BACKGROUND_TASK_NAME,
  DISCLOSURE_KEY,
  setDisclosureRequester,
  hasAcceptedDisclosure,
  setDisclosureAccepted,
  buildLocationPoint,
  getTrackingState,
  subscribeToTracking,
  requestPermissions,
  startBackgroundLocation,
  stopBackgroundLocation,
  getCurrentLocation,
  reportLocationToAPI,
};
