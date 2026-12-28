/**
 * Last Mile PWA - Install Prompt, Offline Indicator, Update Notifications
 * Include in all panels: <script src="js/pwa-install.js"></script>
 */
(function() {
  'use strict';

  // Texto traducido con respaldo en espanol si i18n aun no cargo.
  function tx(k, fb) { const v = window._t ? window._t(k) : ''; return (v && v !== k) ? v : fb; }

  // ========================================
  // INSTALL PROMPT
  // ========================================
  let deferredPrompt = null;

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredPrompt = e;
    showInstallBanner();
  });

  function showInstallBanner() {
    if (localStorage.getItem('lastmile_install_dismissed')) return;
    if (window.matchMedia('(display-mode: standalone)').matches) return;

    const banner = document.createElement('div');
    banner.id = 'pwa-install-banner';
    banner.innerHTML = `
      <div style="position:fixed;bottom:0;left:0;right:0;z-index:10000;background:var(--surface,#1a1a2e);border-top:1px solid var(--border,#2a2a3e);padding:12px 16px;display:flex;align-items:center;gap:12px;box-shadow:0 -4px 20px rgba(0,0,0,0.5);font-family:var(--font-family,system-ui);">
        <div style="flex:1;">
          <div style="font-weight:600;font-size:14px;color:var(--text,#e0e0e0);">${tx('ui.pwa_instalar_titulo', '📱 Instalar Last Mile')}</div>
          <div style="font-size:12px;color:var(--text-muted,#888);">${tx('ui.pwa_instalar_desc', 'Añade a tu pantalla para acceso rápido')}</div>
        </div>
        <button id="pwa-install-btn" style="background:var(--primary,#6366f1);color:#fff;border:none;border-radius:8px;padding:8px 16px;font-weight:600;cursor:pointer;font-size:13px;">${tx('ui.pwa_instalar', 'Instalar')}</button>
        <button id="pwa-install-dismiss" style="background:none;border:none;color:var(--text-muted,#888);cursor:pointer;font-size:18px;padding:4px 8px;">✕</button>
      </div>
    `;
    document.body.appendChild(banner);

    document.getElementById('pwa-install-btn').addEventListener('click', () => {
      if (deferredPrompt) {
        deferredPrompt.prompt();
        deferredPrompt.userChoice.then(choice => {
          if (choice.outcome === 'accepted') {
            console.log('[PWA] App installed');
          }
          deferredPrompt = null;
          banner.remove();
        });
      }
    });

    document.getElementById('pwa-install-dismiss').addEventListener('click', () => {
      localStorage.setItem('lastmile_install_dismissed', '1');
      banner.remove();
    });
  }

  window.addEventListener('appinstalled', () => {
    deferredPrompt = null;
    const b = document.getElementById('pwa-install-banner');
    if (b) b.remove();
  });

  // ========================================
  // OFFLINE INDICATOR
  // ========================================
  function createOfflineIndicator() {
    const el = document.createElement('div');
    el.id = 'offline-indicator';
    el.style.cssText = 'display:none;position:fixed;top:0;left:0;right:0;z-index:10001;background:#ef4444;color:#fff;text-align:center;padding:6px;font-size:12px;font-weight:600;font-family:var(--font-family,system-ui);';
    el.setAttribute('data-i18n', 'ui.offline_banner');
    el.textContent = tx('ui.offline_banner', '📡 Sin conexión - Modo offline activo');
    document.body.prepend(el);
    return el;
  }

  const offlineEl = createOfflineIndicator();

  function updateOnlineStatus() {
    // Paginas con su propio aviso de modo offline (panel-chofer) no duplican la barra.
    if (document.body.hasAttribute('data-own-offline-bar')) { offlineEl.style.display = 'none'; return; }
    if (navigator.onLine) {
      offlineEl.style.display = 'none';
      document.body.classList.remove('is-offline');
    } else {
      offlineEl.style.display = 'block';
      document.body.classList.add('is-offline');
    }
  }

  window.addEventListener('online', () => {
    updateOnlineStatus();
    showReconnectingToast();
  });
  window.addEventListener('offline', updateOnlineStatus);
  updateOnlineStatus();

  function showReconnectingToast() {
    const toast = document.createElement('div');
    toast.style.cssText = 'position:fixed;top:12px;right:12px;z-index:10002;background:#22c55e;color:#fff;padding:10px 16px;border-radius:8px;font-size:13px;font-weight:500;animation:fadeIn 0.3s;box-shadow:0 4px 12px rgba(0,0,0,0.3);font-family:var(--font-family,system-ui);';
    toast.textContent = tx('ui.conexion_restaurada', '✅ Conexión restaurada');
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 3000);
  }

  // ========================================
  // SERVICE WORKER REGISTRATION + UPDATE
  // ========================================
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').then(reg => {
      console.log('[PWA] SW registered, scope:', reg.scope);

      // Check for updates every 60 minutes
      setInterval(() => reg.update(), 3600000);

      // Notify when new version available
      reg.addEventListener('updatefound', () => {
        const newWorker = reg.installing;
        newWorker.addEventListener('statechange', () => {
          if (newWorker.state === 'installed' && navigator.serviceWorker.controller) {
            showUpdateBanner();
          }
        });
      });

      // Periodic background sync
      if ('periodicSync' in reg) {
        reg.periodicSync.register('refresh-pedidos', {
          minInterval: 300000 // 5 minutes
        }).catch(() => console.log('[PWA] Periodic sync not available'));
      }

      // Background sync
      if ('sync' in reg) {
        console.log('[PWA] Background sync available');
      }

      // Push notifications
      if ('pushManager' in reg) {
        console.log('[PWA] Push notifications available');
        subscribePush(reg);
      }
    }).catch(err => {
      console.warn('[PWA] SW registration failed:', err);
    });

    // Listen for SW messages
    navigator.serviceWorker.addEventListener('message', (event) => {
      const d = event.data || {};
      // El service worker no puede leer sessionStorage: pide el token vigente
      // a la pagina justo antes de reenviar la cola offline.
      if (d.type === 'GET_TOKEN' && event.ports && event.ports[0]) {
        event.ports[0].postMessage({ token: currentToken() });
        return;
      }
      if (d.type === 'REFRESH_TOKEN' && event.ports && event.ports[0]) {
        refreshToken().then(t => event.ports[0].postMessage({ token: t }));
        return;
      }
      if (d.type === 'SYNC_COMPLETE' && d.synced) {
        showToast(tx('ui.datos_sincronizados', '✅ Datos sincronizados'));
      }
      if (d.type === 'REFRESH_DATA') {
        window.dispatchEvent(new CustomEvent('pwa-refresh'));
      }
      if (['SYNC_COMPLETE', 'DELIVERY_SYNCED', 'DELIVERY_REJECTED'].indexOf(d.type) !== -1) {
        window.dispatchEvent(new CustomEvent('lm-queue', { detail: d }));
      }
    });
  }

  function subscribePush(reg) {
    reg.pushManager.getSubscription().then(sub => {
      if (sub) return; // Already subscribed
      fetch('/api/vapid-public-key').then(r => r.json()).then(d => {
        if (!d.publicKey) return;
        const vapidKey = urlBase64ToUint8Array(d.publicKey);
        return reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: vapidKey
        }).then(subscription => {
          // El backend toma tenant y usuario del token (ya no del body).
          let token = '';
          try { token = sessionStorage.getItem('lm_token') || ''; } catch (e) {}
          if (!token) return;
          return fetch('/api/push/subscribe', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
            body: JSON.stringify({ subscription: subscription.toJSON ? subscription.toJSON() : subscription })
          }).then(() => console.log('[PWA] Push subscribed'));
        });
      }).catch(() => {});
    });
  }

  // ========================================
  // UPDATE BANNER
  // ========================================
  function showUpdateBanner() {
    const banner = document.createElement('div');
    banner.style.cssText = 'position:fixed;bottom:60px;left:8px;right:8px;z-index:10000;background:var(--surface,#1a1a2e);border:1px solid var(--primary,#6366f1);border-radius:12px;padding:14px 16px;display:flex;align-items:center;gap:12px;box-shadow:0 8px 30px rgba(99,102,241,0.3);font-family:var(--font-family,system-ui);';
    banner.innerHTML = `
      <div style="flex:1;">
        <div style="font-weight:600;font-size:14px;color:var(--text,#e0e0e0);">${tx('ui.pwa_actualizacion', '🔄 Actualización disponible')}</div>
        <div style="font-size:12px;color:var(--text-muted,#888);">${tx('ui.pwa_nueva_version', 'Nueva versión de Last Mile')}</div>
      </div>
      <button id="pwa-update-btn" style="background:var(--primary,#6366f1);color:#fff;border:none;border-radius:8px;padding:8px 14px;font-weight:600;cursor:pointer;font-size:13px;">${tx('ui.pwa_actualizar', 'Actualizar')}</button>
      <button id="pwa-update-dismiss" style="background:none;border:none;color:var(--text-muted,#888);cursor:pointer;font-size:18px;">✕</button>
    `;
    document.body.appendChild(banner);

    document.getElementById('pwa-update-btn').addEventListener('click', () => {
      if (navigator.serviceWorker.controller) {
        navigator.serviceWorker.controller.postMessage({ type: 'SKIP_WAITING' });
      }
      window.location.reload();
    });

    document.getElementById('pwa-update-dismiss').addEventListener('click', () => {
      banner.remove();
    });
  }

  // ========================================
  // OFFLINE DATA QUEUE
  // ========================================
  // Entregas: PUT /api/entregas/<id> (la ruta solo acepta PUT).
  // GPS: POST /api/tracking. Nunca se guarda el token: se pide al momento
  // de reenviar. Sin service worker, la cola vive en localStorage y la
  // reenvia esta misma pagina al volver la conexion.
  function currentToken() {
    try { return (window.LMAuth && LMAuth.getToken) ? LMAuth.getToken() : (sessionStorage.getItem('lm_token') || ''); }
    catch (e) { return ''; }
  }

  function refreshToken() {
    let rt = '';
    try { rt = localStorage.getItem('lm_refresh_token') || ''; } catch (e) {}
    if (!rt) return Promise.resolve('');
    return fetch('/api/auth/refresh', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: rt })
    }).then(r => r.json()).then(d => {
      if (d && d.success && d.token) {
        if (window.LMAuth && LMAuth.setToken) LMAuth.setToken(d.token);
        return d.token;
      }
      return '';
    }).catch(() => '');
  }

  const LOCAL_KEY = 'lm-offline-queue';
  function localQueue() { try { return JSON.parse(localStorage.getItem(LOCAL_KEY) || '[]'); } catch (e) { return []; } }
  function saveLocalQueue(q) { try { localStorage.setItem(LOCAL_KEY, JSON.stringify(q)); } catch (e) {} }

  function enqueue(kind, item) {
    if (navigator.serviceWorker && navigator.serviceWorker.controller) {
      navigator.serviceWorker.controller.postMessage({ type: kind === 'delivery' ? 'ADD_PENDING_DELIVERY' : 'ADD_PENDING_LOCATION',
        delivery: kind === 'delivery' ? item : undefined, location: kind === 'location' ? item : undefined });
      return Promise.resolve(true);
    }
    const q = localQueue();
    q.push(Object.assign({ kind: kind, ts: Date.now() }, item));
    saveLocalQueue(q.slice(-500));
    return Promise.resolve(true);
  }

  let syncingLocal = false;
  async function syncLocalQueue() {
    if (syncingLocal || !navigator.onLine) return;
    syncingLocal = true;
    try {
      let q = localQueue();
      const rest = [];
      let synced = 0;
      for (let i = 0; i < q.length; i++) {
        const it = q[i];
        let token = currentToken();
        const send = t => fetch(it.url, { method: it.method, headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + t }, body: JSON.stringify(it.data) });
        let resp;
        try {
          resp = await send(token);
          if (resp.status === 401) { token = await refreshToken(); if (token) resp = await send(token); }
        } catch (e) { rest.push.apply(rest, q.slice(i)); break; }
        if (resp.ok) {
          synced++;
          if (it.kind === 'delivery') window.dispatchEvent(new CustomEvent('lm-queue', { detail: { type: 'DELIVERY_SYNCED', entId: it.data.entId } }));
        } else if (it.kind === 'delivery' && resp.status >= 400 && resp.status < 500 && resp.status !== 401 && resp.status !== 408 && resp.status !== 429) {
          let err = '';
          try { err = (await resp.json()).error || ''; } catch (e) {}
          window.dispatchEvent(new CustomEvent('lm-queue', { detail: { type: 'DELIVERY_REJECTED', entId: it.data.entId, status: resp.status, error: err } }));
        } else {
          rest.push(it);  // se reintenta despues: no se pierde
        }
      }
      saveLocalQueue(rest);
      window.dispatchEvent(new CustomEvent('lm-queue', { detail: { type: 'SYNC_COMPLETE', synced: synced } }));
    } finally { syncingLocal = false; }
  }
  window.addEventListener('online', () => setTimeout(syncLocalQueue, 1500));

  window.PWAQueue = {
    addPendingDelivery: function(data) {
      return enqueue('delivery', { url: '/api/entregas/' + encodeURIComponent(data.entId), method: 'PUT', entId: data.entId, data: data });
    },
    addPendingLocation: function(data) {
      return enqueue('location', { url: '/api/tracking', method: 'POST', data: data });
    },
    syncNow: function() {
      if (navigator.serviceWorker && navigator.serviceWorker.controller) {
        navigator.serviceWorker.controller.postMessage({ type: 'SYNC_NOW' });
      }
      return syncLocalQueue();
    },
    getPendingCount: function() {
      return new Promise(resolve => {
        const local = localQueue().length;
        if (!navigator.serviceWorker || !navigator.serviceWorker.controller) { resolve(local); return; }
        const channel = new MessageChannel();
        channel.port1.onmessage = e => resolve((e.data.count || 0) + local);
        navigator.serviceWorker.controller.postMessage({ type: 'GET_PENDING_COUNT' }, [channel.port2]);
      });
    }
  };

  // ========================================
  // HELPERS
  // ========================================
  function urlBase64ToUint8Array(base64String) {
    const padding = '='.repeat((4 - base64String.length % 4) % 4);
    const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; ++i) outputArray[i] = rawData.charCodeAt(i);
    return outputArray;
  }

  function showToast(msg) {
    const toast = document.createElement('div');
    toast.style.cssText = 'position:fixed;top:12px;right:12px;z-index:10002;background:var(--surface,#1a1a2e);color:var(--text,#e0e0e0);padding:10px 16px;border-radius:8px;font-size:13px;border:1px solid var(--border,#2a2a3e);animation:fadeIn 0.3s;box-shadow:0 4px 12px rgba(0,0,0,0.3);font-family:var(--font-family,system-ui);';
    toast.textContent = msg;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 3000);
  }

})();
