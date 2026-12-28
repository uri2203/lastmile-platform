/**
 * @module services/offlineSync
 * @description Conecta la cola sin conexion (shared/offlineQueue) con el
 * telefono: la guarda en SecureStore por pedazos, convierte las fotos
 * guardadas como archivo a base64 justo antes de mandarlas y reintenta al
 * volver a primer plano y cada 30 s mientras haya pendientes.
 */
import { useEffect, useState } from 'react';
import { Alert, AppState } from 'react-native';
import * as SecureStore from 'expo-secure-store';
import * as ImageManipulator from 'expo-image-manipulator';
import { post, put } from '../shared/api';
import { createOfflineQueue, createChunkedStorage, isRetryableError } from '../shared/offlineQueue';
import { t } from '../shared/i18n-core';

const RETRY_MS = 30000;

async function photoToDataUrl(uri) {
  if (/^(https?:|data:)/.test(uri)) return uri;
  try {
    const result = await ImageManipulator.manipulateAsync(uri, [], {
      compress: 0.8,
      format: ImageManipulator.SaveFormat.JPEG,
      base64: true,
    });
    return result?.base64 ? `data:image/jpeg;base64,${result.base64}` : null;
  } catch (error) {
    // El sistema pudo borrar la cache: se manda la entrega sin esa foto.
    console.error('No se pudo leer la foto guardada:', error);
    return null;
  }
}

/** Arma el cuerpo real a mandar (fotos de archivo -> base64). */
export async function prepareBody(item) {
  const body = { ...(item.body || {}) };
  if (Array.isArray(body.evidence_photo_files)) {
    const fromFiles = [];
    for (const uri of body.evidence_photo_files) {
      const dataUrl = uri ? await photoToDataUrl(uri) : null;
      if (dataUrl) fromFiles.push(dataUrl);
    }
    delete body.evidence_photo_files;
    body.evidence_photos = [...(body.evidence_photos || []), ...fromFiles];
  }
  return body;
}

async function send(item) {
  const body = await prepareBody(item);
  if (String(item.method).toUpperCase() === 'PUT') return put(item.endpoint, body);
  return post(item.endpoint, body);
}

export const offlineQueue = createOfflineQueue({
  storage: createChunkedStorage(SecureStore, 'lastmile_offline_queue'),
  send,
});

export { isRetryableError };

function reportDropped(dropped) {
  const visibles = dropped.filter((d) => d.item.type !== 'gps');
  if (!visibles.length) return;
  const lines = visibles.map((d) =>
    t('offline.droppedLine', {
      id: d.item.deliveryId ?? '—',
      action: t(`offline.action.${d.item.type}`),
      reason: d.error?.message || t('common.unknownError'),
    })
  );
  Alert.alert(t('offline.droppedTitle'), lines.join('\n'));
}

/** Intenta mandar lo pendiente; avisa al chofer de lo que se envio o rechazo. */
export async function flushOfflineQueue({ silent = false } = {}) {
  const result = await offlineQueue.flush();
  if (!silent) {
    reportDropped(result.dropped);
    const sentVisible = result.sentItems.filter((it) => it.type !== 'gps').length;
    if (sentVisible > 0) {
      // Aviso corto: lo guardado sin senal ya llego al servidor.
      Alert.alert(t('offline.syncedTitle'), t('offline.synced', { count: sentVisible }));
    }
  }
  return result;
}

/**
 * Arranca los reintentos (primer plano + cada 30 s). Regresa la funcion
 * para detenerlos (al cerrar sesion).
 */
export function startOfflineSync() {
  let timer = null;
  const tick = async () => {
    try {
      if ((await offlineQueue.size()) > 0) await flushOfflineQueue();
    } catch (error) {
      console.error('offline sync error:', error);
    }
  };
  const sub = AppState.addEventListener('change', (state) => {
    if (state === 'active') tick();
  });
  timer = setInterval(tick, RETRY_MS);
  tick();
  return () => {
    if (timer) clearInterval(timer);
    sub?.remove?.();
  };
}

/** Hook: numero de acciones pendientes de enviar. */
export function useOfflineQueueCount() {
  const [count, setCount] = useState(0);
  useEffect(() => {
    let alive = true;
    offlineQueue.size().then((n) => alive && setCount(n));
    const unsubscribe = offlineQueue.subscribe((n) => alive && setCount(n));
    return () => {
      alive = false;
      unsubscribe();
    };
  }, []);
  return count;
}

export default { offlineQueue, flushOfflineQueue, startOfflineSync, useOfflineQueueCount, prepareBody };
