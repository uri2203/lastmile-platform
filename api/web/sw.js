// v6 (28-dic-2026): la portada cambio sus textos en i18n/*.json; sin subir la version,
// quien ya tenia el SW veia claves crudas (los JSON se sirven cache-first).
// v7 (28-dic-2026): sesion de soporte (js/soporte.js), textos nuevos y precios de la portada.
const CACHE_NAME = 'lastmile-v9';
const CACHE_API = 'lastmile-api-v1';
const urlsToCache = [
  '/',
  '/index.html',
  '/panel-chofer.html',
  '/panel-admin.html',
  '/panel-admin.js',
  '/panel-operacion.html',
  '/panel-cliente.html',
  '/tracking-cliente.html',
  '/css/design-system.css',
  '/js/app.js',
  '/js/auth.js',
  '/js/esc.js',
  '/js/branding.js',
  '/js/theme.js',
  '/js/i18n.js',
  '/js/pwa-install.js',
  '/js/cookie-consent.js',
  '/js/soporte.js',
  '/i18n/es.json',
  '/i18n/en.json',
  '/i18n/pt.json',
  '/i18n/fr.json',
  '/i18n/de.json',
  '/i18n/zh.json',
  '/i18n/ja.json',
  '/i18n/ko.json',
  '/i18n/ar.json',
  '/i18n/hi.json',
  '/i18n/it.json',
  '/i18n/nl.json',
  '/manifest.json'
];

// ========================================
// INSTALL
// ========================================
// Librerias de CDN que usan los paneles: se guardan para que el panel del
// chofer abra sin conexion (si alguna falla al instalar, no tumba el SW).
const CDN_ASSETS = [
  'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js',
  'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css',
  'https://cdn.socket.io/4.7.5/socket.io.min.js',
  'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.0/css/all.min.css'
];
const CDN_HOSTS = ['unpkg.com', 'cdn.socket.io', 'cdnjs.cloudflare.com', 'cdn.jsdelivr.net', 'fonts.googleapis.com', 'fonts.gstatic.com'];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(urlsToCache).then(() =>
        Promise.all(CDN_ASSETS.map(u => cache.add(new Request(u, { mode: 'cors' })).catch(() => null)))))
      .then(() => self.skipWaiting())
  );
});

// ========================================
// ACTIVATE - clean old caches
// ========================================
self.addEventListener('activate', event => {
  console.log('[SW] Activating...');
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(
        keys.filter(k => k !== CACHE_NAME && k !== CACHE_API && k !== LANG_CACHE).map(k => {
          console.log('[SW] Deleting old cache:', k);
          return caches.delete(k);
        })
      )
    ).then(() => self.clients.claim())
  );
});

// ========================================
// FETCH - Network-first for API, Cache-first for assets
// ========================================
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);

  // Skip non-GET and chrome-extension
  if (event.request.method !== 'GET' || url.protocol === 'chrome-extension:') return;

  // API requests: network-first with cache fallback
  if (url.pathname.startsWith('/api/')) {
    // Don't cache auth/login/push endpoints
    if (url.pathname.includes('/auth/') || url.pathname.includes('/push/') || url.pathname.includes('/whatsapp/')) {
      return;
    }
    event.respondWith(
      fetch(event.request)
        .then(response => {
          if (response.ok) {
            const clone = response.clone();
            caches.open(CACHE_API).then(cache => cache.put(event.request, clone));
          }
          return response;
        })
        .catch(() => caches.match(event.request))
    );
    return;
  }

  // Paginas HTML: red primero (para no servir versiones viejas) y, sin
  // conexion, la copia guardada de esa misma pagina.
  if (event.request.mode === 'navigate' || event.request.destination === 'document') {
    event.respondWith(
      fetch(event.request).then(response => {
        if (response.ok && response.type === 'basic') {
          const clone = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(event.request, clone));
        }
        return response;
      }).catch(() => caches.match(event.request, { ignoreSearch: true })
        .then(c => c || caches.match('/panel-chofer.html')))
    );
    return;
  }

  // Static assets (propios y de CDN): cache-first
  const cacheable = r => r.ok && (r.type === 'basic' || (r.type === 'cors' && CDN_HOSTS.indexOf(url.hostname) !== -1));
  event.respondWith(
    caches.match(event.request).then(cached => {
      if (cached) return cached;
      return fetch(event.request).then(response => {
        if (cacheable(response)) {
          const clone = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(event.request, clone));
        }
        return response;
      });
    })
  );
});

// ========================================
// BACKGROUND SYNC - sync pending deliveries
// ========================================
function pendingCount(store) {
  return openDB().then(db => new Promise(resolve => {
    const req = db.transaction(store, 'readonly').objectStore(store).count();
    req.onsuccess = () => resolve(req.result || 0);
    req.onerror = () => resolve(0);
  }));
}

self.addEventListener('sync', event => {
  // Si algo queda en la cola (sin red o sin sesion abierta), se rechaza para
  // que el navegador vuelva a programar el sync mas tarde.
  if (event.tag === 'sync-entregas') {
    event.waitUntil(syncPendingDeliveries().then(() => pendingCount('pending_deliveries'))
      .then(n => { if (n) throw new Error('entregas pendientes: ' + n); }));
  }
  if (event.tag === 'sync-location') {
    event.waitUntil(syncPendingLocations().then(() => pendingCount('pending_locations'))
      .then(n => { if (n) throw new Error('ubicaciones pendientes: ' + n); }));
  }
});

// ========================================
// PERIODIC BACKGROUND SYNC - refresh data
// ========================================
self.addEventListener('periodicsync', event => {
  if (event.tag === 'refresh-pedidos') {
    event.waitUntil(refreshPedidos());
  }
});

async function refreshPedidos() {
  try {
    const clients = await self.clients.matchAll();
    clients.forEach(c => c.postMessage({ type: 'REFRESH_DATA' }));
  } catch (e) {
    console.warn('[SW] Periodic sync failed:', e);
  }
}

// ========================================
// PUSH NOTIFICATIONS - multi-language
// ========================================
// Idioma elegido en la pagina (i18n.js lo manda con postMessage). El SW no ve
// localStorage, asi que lo guarda en Cache Storage para sobrevivir reinicios.
let swLang = null;
const LANG_CACHE = 'lm-prefs';
async function getSwLang() {
  if (swLang) return swLang;
  try {
    const c = await caches.open(LANG_CACHE);
    const r = await c.match('/__lang');
    if (r) swLang = (await r.text()) || 'es';
  } catch (e) {}
  return swLang || 'es';
}
self.addEventListener('message', event => {
  const d = event.data || {};
  if (d.type === 'SET_LANG' && typeof d.lang === 'string' && /^[a-z]{2}$/.test(d.lang)) {
    swLang = d.lang;
    event.waitUntil(caches.open(LANG_CACHE).then(c => c.put('/__lang', new Response(d.lang))).catch(() => {}));
  }
});

// Tipos de aviso que el servidor manda en data.type -> texto en el idioma del usuario.
const PUSH_TYPE_MAP = {
  assignment: 'assignment', asignacion: 'assignment', pedido_asignado: 'assignment',
  delivery: 'delivery', pedido_entregado: 'delivery',
  cancelled: 'cancelled', pedido_cancelado: 'cancelled',
  payment: 'payment', pago: 'payment',
  route: 'route', pedido_en_ruta: 'on_route'
};

self.addEventListener('push', event => {
  event.waitUntil(getSwLang().then(storedLang => showPush(event, storedLang)));
});

function showPush(event, storedLang) {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { body: event.data ? event.data.text() : '' }; }
  const extra = data.data || {};
  const lang = data.lang || extra.lang || storedLang || 'es';

  const titles = {
    es: { assignment: 'Nueva asignación', delivery: 'Entrega completada', cancelled: 'Pedido cancelado', payment: 'Pago recibido', route: 'Nueva ruta optimizada', on_route: 'Tu pedido va en camino' },
    en: { assignment: 'New assignment', delivery: 'Delivery completed', cancelled: 'Order cancelled', payment: 'Payment received', route: 'New optimized route', on_route: 'Your order is on its way' },
    pt: { assignment: 'Nova atribuição', delivery: 'Entrega concluída', cancelled: 'Pedido cancelado', payment: 'Pagamento recebido', route: 'Nova rota otimizada', on_route: 'Seu pedido está a caminho' },
    fr: { assignment: 'Nouvelle attribution', delivery: 'Livraison terminée', cancelled: 'Commande annulée', payment: 'Paiement reçu', route: 'Nouvelle route optimisée', on_route: 'Votre commande est en route' },
    de: { assignment: 'Neue Zuweisung', delivery: 'Lieferung abgeschlossen', cancelled: 'Bestellung storniert', payment: 'Zahlung erhalten', route: 'Neue optimierte Route', on_route: 'Ihre Bestellung ist unterwegs' },
    zh: { assignment: '新分配', delivery: '配送完成', cancelled: '订单取消', payment: '收到付款', route: '新优化路线', on_route: '您的订单正在配送中' },
    ja: { assignment: '新しい割り当て', delivery: '配達完了', cancelled: '注文キャンセル', payment: '支払い受信', route: '新しい最適化ルート', on_route: 'ご注文の商品は配送中です' },
    ko: { assignment: '새 할당', delivery: '배송 완료', cancelled: '주문 취소', payment: '결제 수신', route: '새 최적화 경로', on_route: '주문하신 상품이 배송 중입니다' },
    ar: { assignment: 'تعيين جديد', delivery: 'اكتملت التوصيل', cancelled: 'تم إلغاء الطلب', payment: 'تم استلام الدفع', route: 'مسار محسّن جديد', on_route: 'طلبك في الطريق' },
    hi: { assignment: 'नई सौंपी गई', delivery: 'डिलीवरी पूर्ण', cancelled: 'ऑर्डर रद्द', payment: 'भुगतान प्राप्त', route: 'नया अनुकूलित मार्ग', on_route: 'आपका ऑर्डर रास्ते में है' },
    it: { assignment: 'Nuova assegnazione', delivery: 'Consegna completata', cancelled: 'Ordine annullato', payment: 'Pagamento ricevuto', route: 'Nuovo percorso ottimizzato', on_route: 'Il tuo ordine è in viaggio' },
    nl: { assignment: 'Nieuwe toewijzing', delivery: 'Levering voltooid', cancelled: 'Bestelling geannuleerd', payment: 'Betaling ontvangen', route: 'Nieuwe geoptimaliseerde route', on_route: 'Je bestelling is onderweg' }
  };

  const bodies = {
    es: { assignment: 'Tienes un nuevo paquete para entregar', delivery: 'La entrega se registró exitosamente', cancelled: 'El pedido fue cancelado', payment: 'Se recibió el pago del pedido', route: 'Se calculó una ruta más eficiente', on_route: 'El repartidor ya salió con tu paquete' },
    en: { assignment: 'You have a new package to deliver', delivery: 'Delivery was registered successfully', cancelled: 'The order has been cancelled', payment: 'Payment for the order was received', route: 'A more efficient route has been calculated', on_route: 'The driver has left with your package' },
    pt: { assignment: 'Você tem um novo pacote para entregar', delivery: 'A entrega foi registrada com sucesso', cancelled: 'O pedido foi cancelado', payment: 'O pagamento foi recebido', route: 'Uma rota mais eficiente foi calculada', on_route: 'O entregador já saiu com seu pacote' },
    fr: { assignment: 'Vous avez un nouveau colis à livrer', delivery: 'La livraison a été enregistrée', cancelled: 'La commande a été annulée', payment: 'Le paiement a été reçu', route: 'Un itinéraire plus efficace a été calculé', on_route: 'Le livreur est parti avec votre colis' },
    de: { assignment: 'Sie haben ein neues Paket zu liefern', delivery: 'Die Lieferung wurde erfolgreich registriert', cancelled: 'Die Bestellung wurde storniert', payment: 'Die Zahlung wurde erhalten', route: 'Eine effizientere Route wurde berechnet', on_route: 'Der Fahrer ist mit Ihrem Paket unterwegs' },
    zh: { assignment: '您有一个新包裹要配送', delivery: '配送已成功登记', cancelled: '订单已取消', payment: '已收到订单付款', route: '已计算出更高效的路线', on_route: '配送员已带着您的包裹出发' },
    ja: { assignment: '新しい荷物の配達があります', delivery: '配達が正常に記録されました', cancelled: '注文がキャンセルされました', payment: '支払いを受け取りました', route: 'より効率的なルートが計算されました', on_route: '配達員がお荷物を持って出発しました' },
    ko: { assignment: '새 배달 패키지가 있습니다', delivery: '배송이 성공적으로 기록되었습니다', cancelled: '주문이 취소되었습니다', payment: '결제가 수신되었습니다', route: '더 효율적인 경로가 계산되었습니다', on_route: '배송 기사가 고객님의 소포를 가지고 출발했습니다' },
    ar: { assignment: 'لديك طرد جديد للتوصيل', delivery: 'تم تسجيل التوصيل بنجاح', cancelled: 'تم إلغاء الطلب', payment: 'تم استلام الدفع', route: 'تم حساب مسار أكثر كفاءة', on_route: 'غادر السائق ومعه طردك' },
    hi: { assignment: 'आपके पास एक नया पैकेज है', delivery: 'डिलीवरी सफलतापूर्वक दर्ज की गई', cancelled: 'ऑर्डर रद्द कर दिया गया', payment: 'भुगतान प्राप्त हो गया', route: 'अधिक कुशल मार्ग की गणना की गई', on_route: 'डिलीवरी पार्टनर आपका पैकेज लेकर निकल चुका है' },
    it: { assignment: 'Hai un nuovo pacco da consegnare', delivery: 'La consegna è stata registrata', cancelled: 'L\'ordine è stato annullato', payment: 'Il pagamento è stato ricevuto', route: 'È stato calcolato un percorso più efficiente', on_route: 'Il corriere è partito con il tuo pacco' },
    nl: { assignment: 'U heeft een nieuw pakket te bezorgen', delivery: 'De levering is geregistreerd', cancelled: 'De bestelling is geannuleerd', payment: 'De betaling is ontvangen', route: 'Er is een efficiëntere route berekend', on_route: 'De bezorger is vertrokken met je pakket' }
  };

  // Antes todo aviso sin "type" salia como "Nueva asignacion" (el servidor
  // manda el tipo dentro de data). Tipo conocido -> texto traducido; si no, el
  // titulo y cuerpo que mando el servidor.
  const rawType = data.type || extra.type || '';
  const type = PUSH_TYPE_MAP[rawType] || null;
  const tl = titles[lang] || titles.es;
  const bl = bodies[lang] || bodies.es;
  const title = (type && tl[type]) || data.title || 'Last Mile';
  const body = (type && bl[type]) || data.body || '';
  const act = PUSH_ACTIONS[lang] || PUSH_ACTIONS.es;

  return (
    self.registration.showNotification(title, {
      body,
      icon: '/img/icon-192.svg',
      badge: '/img/icon-192.svg',
      vibrate: [200, 100, 200],
      data: data.url || '/panel-chofer.html',
      tag: data.tag || rawType || 'lastmile',
      renotify: true,
      requireInteraction: type === 'assignment',
      actions: type === 'assignment' ? [
        { action: 'view', title: act.view },
        { action: 'dismiss', title: act.dismiss }
      ] : []
    })
  );
}

const PUSH_ACTIONS = {
  es: { view: 'Ver', dismiss: 'Cerrar' }, en: { view: 'View', dismiss: 'Dismiss' },
  pt: { view: 'Ver', dismiss: 'Fechar' }, fr: { view: 'Voir', dismiss: 'Fermer' },
  de: { view: 'Ansehen', dismiss: 'Schließen' }, zh: { view: '查看', dismiss: '关闭' },
  ja: { view: '表示', dismiss: '閉じる' }, ko: { view: '보기', dismiss: '닫기' },
  ar: { view: 'عرض', dismiss: 'إغلاق' }, hi: { view: 'देखें', dismiss: 'बंद करें' },
  it: { view: 'Vedi', dismiss: 'Chiudi' }, nl: { view: 'Bekijken', dismiss: 'Sluiten' }
};

// ========================================
// NOTIFICATION CLICK
// ========================================
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = event.notification.data || '/panel-chofer.html';

  if (event.action === 'dismiss') return;

  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(clientList => {
      for (const client of clientList) {
        if (client.url.includes('panel-') && 'focus' in client) {
          return client.focus();
        }
      }
      return clients.openWindow(url);
    })
  );
});

// ========================================
// MESSAGE HANDLER
// ========================================
self.addEventListener('message', event => {
  if (!event.data) return;

  switch (event.data.type) {
    case 'CACHE_ORDER':
      openDB().then(db => {
        const tx = db.transaction('cached_orders', 'readwrite');
        tx.objectStore('cached_orders').put(event.data.order);
      });
      break;

    case 'ADD_PENDING_DELIVERY':
      openDB().then(db => {
        const tx = db.transaction('pending_deliveries', 'readwrite');
        tx.objectStore('pending_deliveries').add(event.data.delivery);
        if ('sync' in self.registration) {
          self.registration.sync.register('sync-entregas');
        }
      });
      break;

    case 'ADD_PENDING_LOCATION':
      openDB().then(db => {
        const tx = db.transaction('pending_locations', 'readwrite');
        tx.objectStore('pending_locations').add(event.data.location);
        if ('sync' in self.registration) {
          self.registration.sync.register('sync-location');
        }
      });
      break;

    case 'GET_CACHED_ORDERS':
      openDB().then(db => {
        const tx = db.transaction('cached_orders', 'readonly');
        getAllFromStore(tx.objectStore('cached_orders')).then(orders => {
          event.source.postMessage({ type: 'CACHED_ORDERS', orders });
        });
      });
      break;

    case 'GET_PENDING_COUNT':
      openDB().then(db => {
        const tx = db.transaction('pending_deliveries', 'readonly');
        const req = tx.objectStore('pending_deliveries').count();
        req.onsuccess = () => {
          const msg = { type: 'PENDING_COUNT', count: req.result };
          if (event.ports && event.ports[0]) event.ports[0].postMessage(msg);
          else if (event.source) event.source.postMessage(msg);
        };
      });
      break;

    case 'SKIP_WAITING':
      self.skipWaiting();
      break;

    case 'SYNC_NOW':
      event.waitUntil(Promise.all([syncPendingDeliveries(), syncPendingLocations()]));
      break;

    case 'CHECK_ONLINE':
      if (event.source) {
        event.source.postMessage({ type: 'ONLINE_STATUS', online: navigator.onLine });
      }
      break;
  }
});

// ========================================
// OFFLINE SYNC FUNCTIONS
// ========================================
// El token de sesion vive en sessionStorage de la pagina (el SW no lo puede
// leer): se pide a una ventana abierta justo antes de reenviar. Sin ventana
// abierta no hay token -> la cola se queda intacta hasta que el chofer abra
// la app (la pagina dispara SYNC_NOW al cargar y al volver la conexion).
function askClient(type) {
  return self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(async list => {
    for (const c of list) {
      const token = await new Promise(resolve => {
        const ch = new MessageChannel();
        const t = setTimeout(() => resolve(null), 4000);
        ch.port1.onmessage = e => { clearTimeout(t); resolve((e.data && e.data.token) || null); };
        try { c.postMessage({ type }, [ch.port2]); } catch (e) { clearTimeout(t); resolve(null); }
      });
      if (token) return token;
    }
    return null;
  });
}

async function sendWithFreshToken(item, defaultMethod) {
  let token = await askClient('GET_TOKEN');
  if (!token) return { retry: true };
  const send = t => fetch(item.url, {
    method: item.method || defaultMethod,
    headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + t },
    body: JSON.stringify(item.data)
  });
  let resp = await send(token);
  if (resp.status === 401) {
    token = await askClient('REFRESH_TOKEN');
    if (!token) return { retry: true };
    resp = await send(token);
  }
  return { resp };
}

let syncingDeliveries = false;
async function syncPendingDeliveries() {
  if (syncingDeliveries) return;
  syncingDeliveries = true;
  let synced = 0;
  try {
    const db = await openDB();
    const all = await getAllFromStore(db.transaction('pending_deliveries', 'readonly').objectStore('pending_deliveries'));
    for (const delivery of all) {
      let r;
      try {
        r = await sendWithFreshToken(delivery, 'PUT');  // la ruta /api/entregas/<id> solo acepta PUT
      } catch (e) {
        break;  // sin red: se queda todo en la cola
      }
      if (r.retry) break;
      const entId = delivery.entId || (delivery.data && delivery.data.entId);
      if (r.resp.ok) {
        db.transaction('pending_deliveries', 'readwrite').objectStore('pending_deliveries').delete(delivery.id);
        synced++;
        notifyClients({ type: 'DELIVERY_SYNCED', entId });
      } else if (r.resp.status >= 400 && r.resp.status < 500 && [401, 408, 429].indexOf(r.resp.status) === -1) {
        // Rechazo definitivo del servidor (p.ej. la entrega ya no es suya):
        // se saca de la cola y se avisa al chofer con el motivo.
        let error = '';
        try { error = (await r.resp.json()).error || ''; } catch (e) {}
        db.transaction('pending_deliveries', 'readwrite').objectStore('pending_deliveries').delete(delivery.id);
        notifyClients({ type: 'DELIVERY_REJECTED', entId, status: r.resp.status, error });
      }
      // 5xx / 401 sin refresh / 408 / 429: se queda para el siguiente intento.
    }
  } finally {
    syncingDeliveries = false;
    notifyClients({ type: 'SYNC_COMPLETE', synced });
  }
}

let syncingLocations = false;
async function syncPendingLocations() {
  if (syncingLocations) return;
  syncingLocations = true;
  try {
    const db = await openDB();
    const all = await getAllFromStore(db.transaction('pending_locations', 'readonly').objectStore('pending_locations'));
    for (const loc of all) {
      let r;
      try {
        r = await sendWithFreshToken(loc, 'POST');
      } catch (e) {
        break;
      }
      if (r.retry) break;
      if (r.resp.ok || (r.resp.status >= 400 && r.resp.status < 500 && [401, 408, 429].indexOf(r.resp.status) === -1)) {
        // Enviada (o rechazada para siempre, p.ej. coordenadas invalidas): fuera de la cola.
        db.transaction('pending_locations', 'readwrite').objectStore('pending_locations').delete(loc.id);
      } else {
        break;  // se conserva el orden de las posiciones: se reintenta despues
      }
    }
  } finally {
    syncingLocations = false;
  }
}

async function notifyClients(msg) {
  const clients = await self.clients.matchAll();
  clients.forEach(c => c.postMessage(msg));
}

// ========================================
// INDEXEDDB HELPERS
// ========================================
function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open('lastmile_offline', 2);
    req.onupgradeneeded = e => {
      const db = e.target.result;
      if (!db.objectStoreNames.contains('pending_deliveries')) {
        db.createObjectStore('pending_deliveries', { keyPath: 'id', autoIncrement: true });
      }
      if (!db.objectStoreNames.contains('cached_orders')) {
        db.createObjectStore('cached_orders', { keyPath: 'PED_ID' });
      }
      if (!db.objectStoreNames.contains('pending_locations')) {
        db.createObjectStore('pending_locations', { keyPath: 'id', autoIncrement: true });
      }
    };
    req.onsuccess = e => resolve(e.target.result);
    req.onerror = e => reject(e.target.error);
  });
}

function getAllFromStore(store) {
  return new Promise((resolve, reject) => {
    const req = store.getAll();
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
