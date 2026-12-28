/**
 * @module offlineQueue
 * @description Cola sin conexion de la app del chofer, sin dependencias de
 * React Native (se prueba en node con un almacenamiento falso).
 *
 * Si no hay senal al iniciar ruta, entregar (fotos, firma y cobro incluidos)
 * o reportar un problema, la accion se guarda en el telefono y se manda en
 * orden cuando vuelve la conexion. Antes la accion se perdia con un "Error".
 * Los puntos GPS del rastreo en segundo plano que no se pudieron mandar
 * tambien se guardan (los mas recientes, con tope).
 *
 * - Errores de red, tiempo agotado, 429 y 5xx: se reintenta despues.
 * - Cualquier otro 4xx (p. ej. 409 porque el pedido ya cambio de estado en
 *   el panel): el servidor ya decidio; se descarta y se informa.
 */

export const DEFAULT_MAX_ITEMS = 50;
export const DEFAULT_MAX_GPS_POINTS = 500;
const GPS_TYPE = 'gps';

/** ¿Vale la pena reintentar despues este error? */
export function isRetryableError(error) {
  const status = Number(error?.status);
  if (!Number.isFinite(status) || status === 0) return true; // sin red
  if (status === 401) return true; // sesion por refrescar: no perder la entrega
  return status === 408 || status === 429 || status >= 500;
}

/**
 * Almacenamiento por pedazos sobre un key/value pequeno (SecureStore acepta
 * ~2 KB por valor y una firma o varias acciones pasan de eso).
 * @param {{getItemAsync, setItemAsync, deleteItemAsync}} kv
 */
export function createChunkedStorage(kv, baseKey = 'lm_offline_queue', chunkSize = 1800) {
  const countKey = `${baseKey}_n`;
  const chunkKey = (i) => `${baseKey}_${i}`;
  return {
    async load() {
      const n = parseInt((await kv.getItemAsync(countKey)) || '0', 10);
      if (!n) return [];
      let raw = '';
      for (let i = 0; i < n; i += 1) {
        const part = await kv.getItemAsync(chunkKey(i));
        if (part === null || part === undefined) return [];
        raw += part;
      }
      try {
        const items = JSON.parse(raw);
        return Array.isArray(items) ? items : [];
      } catch (error) {
        return [];
      }
    },
    async save(items) {
      const raw = items && items.length ? JSON.stringify(items) : '';
      const oldN = parseInt((await kv.getItemAsync(countKey)) || '0', 10);
      const n = raw ? Math.ceil(raw.length / chunkSize) : 0;
      for (let i = 0; i < n; i += 1) {
        await kv.setItemAsync(chunkKey(i), raw.slice(i * chunkSize, (i + 1) * chunkSize));
      }
      await kv.setItemAsync(countKey, String(n));
      for (let i = n; i < oldN; i += 1) {
        await kv.deleteItemAsync(chunkKey(i));
      }
    },
  };
}

let idSeq = 0;
function newId(now) {
  idSeq += 1;
  return `${now}-${idSeq}`;
}

/**
 * @param {object} opts
 * @param {{load: () => Promise<Array>, save: (items: Array) => Promise<void>}} opts.storage
 * @param {(item: object) => Promise<any>} opts.send - manda una accion (lanza ApiError).
 * @param {number} [opts.maxItems]
 * @param {number} [opts.maxGpsPoints]
 * @param {() => number} [opts.now]
 */
export function createOfflineQueue({
  storage,
  send,
  maxItems = DEFAULT_MAX_ITEMS,
  maxGpsPoints = DEFAULT_MAX_GPS_POINTS,
  now = () => Date.now(),
}) {
  let items = null;
  let flushing = null;
  const listeners = new Set();

  const emit = () => {
    const count = items ? items.length : 0;
    listeners.forEach((listener) => {
      try {
        listener(count);
      } catch (error) {
        // un suscriptor roto no detiene la cola
      }
    });
  };

  async function ensureLoaded() {
    if (items === null) {
      try {
        items = (await storage.load()) || [];
      } catch (error) {
        items = [];
      }
    }
    return items;
  }

  async function persist() {
    try {
      await storage.save(items);
    } catch (error) {
      // Si el almacenamiento falla, la cola sigue viva en memoria.
    }
    emit();
  }

  /**
   * Guarda una accion. Con dedupeKey reemplaza la anterior con la misma
   * clave (p. ej. dos intentos de entregar el mismo pedido).
   * @param {{type: string, method: string, endpoint: string, body?: object, dedupeKey?: string, label?: object}} action
   */
  async function enqueue(action) {
    await ensureLoaded();
    const entry = { ...action, id: newId(now()), createdAt: now(), attempts: 0 };
    if (action.dedupeKey) {
      const idx = items.findIndex((it) => it.dedupeKey === action.dedupeKey);
      if (idx >= 0) {
        entry.createdAt = items[idx].createdAt;
        items[idx] = entry;
        await persist();
        return entry;
      }
    }
    items.push(entry);
    // Con tope: se descartan primero los lotes GPS mas viejos, nunca una entrega.
    while (items.length > maxItems) {
      const gpsIdx = items.findIndex((it) => it.type === GPS_TYPE);
      items.splice(gpsIdx >= 0 ? gpsIdx : 0, 1);
    }
    await persist();
    return entry;
  }

  /** Junta puntos GPS en un solo lote (los mas recientes, con tope). */
  async function enqueueGpsPoints(points) {
    await ensureLoaded();
    const valid = (points || []).filter(
      (p) => p && typeof p.latitude === 'number' && typeof p.longitude === 'number'
    );
    if (!valid.length) return null;
    let batch = items.find((it) => it.type === GPS_TYPE);
    if (!batch) {
      batch = {
        type: GPS_TYPE,
        method: 'POST',
        endpoint: '/api/gps/update',
        body: { locations: [] },
        id: newId(now()),
        createdAt: now(),
        attempts: 0,
      };
      items.push(batch);
    }
    batch.body.locations = batch.body.locations.concat(valid).slice(-maxGpsPoints);
    await persist();
    return batch;
  }

  /**
   * Manda en orden. Se detiene en el primer error reintentable (para no
   * desordenar las acciones); descarta las que el servidor rechazo.
   * @returns {Promise<{sent: number, sentItems: Array, dropped: Array, remaining: number}>}
   */
  function flush() {
    if (flushing) return flushing;
    flushing = (async () => {
      await ensureLoaded();
      const result = { sent: 0, sentItems: [], dropped: [], remaining: 0 };
      while (items.length) {
        const item = items[0];
        try {
          await send(item);
          items.shift();
          result.sent += 1;
          result.sentItems.push(item);
          await persist();
        } catch (error) {
          if (isRetryableError(error)) {
            item.attempts = (item.attempts || 0) + 1;
            item.lastError = String(error?.message || error);
            await persist();
            break;
          }
          items.shift();
          result.dropped.push({ item, error: { status: error?.status, message: error?.message, code: error?.data?.code } });
          await persist();
        }
      }
      result.remaining = items.length;
      return result;
    })();
    const done = flushing;
    done.finally(() => {
      flushing = null;
    });
    return done;
  }

  async function size() {
    await ensureLoaded();
    return items.length;
  }

  /** Acciones pendientes de una entrega (para mostrar "pendiente de enviar"). */
  async function pendingFor(deliveryId) {
    await ensureLoaded();
    return items.filter((it) => it.deliveryId !== undefined && String(it.deliveryId) === String(deliveryId));
  }

  async function list() {
    await ensureLoaded();
    return items.slice();
  }

  async function clear() {
    items = [];
    await persist();
  }

  function subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  return { enqueue, enqueueGpsPoints, flush, size, pendingFor, list, clear, subscribe };
}

export default { createOfflineQueue, createChunkedStorage, isRetryableError };
