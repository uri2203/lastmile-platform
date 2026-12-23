/**
 * branding.js - Aplica la marca del tenant (white label) en paneles,
 * login y seguimiento publico: color de acento, logo y nombre comercial.
 * Solo usa valores ya validados por el backend (#hex, https:// o data:image).
 */
(function () {
  var KEY = 'lm-brand';
  var HEX = /^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?([0-9a-fA-F]{2})?$/;

  function hexToRgb(h) {
    h = h.replace('#', '');
    if (h.length === 3) h = h.split('').map(function (c) { return c + c; }).join('');
    var n = parseInt(h.slice(0, 6), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }

  function safeLogo(u) {
    u = String(u || '');
    return (/^https:\/\/[^\s"'<>()]+$/.test(u) || /^data:image\/(png|jpeg|webp|svg\+xml);base64,[A-Za-z0-9+/=]+$/.test(u)) ? u : '';
  }

  function apply(b) {
    if (!b) return;
    var root = document.documentElement;
    if (b.color_primary && HEX.test(b.color_primary)) {
      var rgb = hexToRgb(b.color_primary).join(',');
      root.style.setProperty('--accent', b.color_primary);
      root.style.setProperty('--accent-primary', b.color_primary);
      root.style.setProperty('--accent-hover', b.color_primary);
      root.style.setProperty('--accent-bg', 'rgba(' + rgb + ',0.08)');
      root.style.setProperty('--accent-border', 'rgba(' + rgb + ',0.2)');
      root.style.setProperty('--primary', b.color_primary);
    }
    if (b.color_secondary && HEX.test(b.color_secondary)) root.style.setProperty('--brand-secondary', b.color_secondary);
    var nombre = String(b.nombre || '').trim();
    var logo = safeLogo(b.logo_url);
    // Elementos marcados explicitamente en cada pagina
    document.querySelectorAll('[data-brand-name]').forEach(function (el) { if (nombre) el.textContent = nombre; });
    document.querySelectorAll('[data-brand-logo]').forEach(function (el) {
      if (!logo) return;
      if (el.tagName === 'IMG') { el.src = logo; el.alt = nombre || 'logo'; return; }
      var img = document.createElement('img');
      img.src = logo; img.alt = nombre || 'logo';
      img.style.cssText = 'max-height:100%;max-width:100%;object-fit:contain;border-radius:6px;';
      el.textContent = '';
      el.appendChild(img);
      el.style.background = 'transparent';
    });
    if (nombre && !document.body.hasAttribute('data-brand-keep-title')) {
      document.title = document.title.replace(/Last ?Mile( Delivery)?/i, nombre);
    }
    try { localStorage.setItem(KEY, JSON.stringify(b)); } catch (e) {}
  }

  function cached() {
    try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { return null; }
  }

  function empId() {
    try {
      var u = JSON.parse(localStorage.getItem('user') || '{}');
      return u.emp_id || localStorage.getItem('lm-emp-id') || localStorage.getItem('empId');
    } catch (e) { return localStorage.getItem('lm-emp-id') || localStorage.getItem('empId'); }
  }

  /** Paneles con sesion: marca del tenant del usuario. */
  function loadForTenant() {
    var c = cached();
    if (c) apply(c);
    var id = empId();
    if (!id) return Promise.resolve(null);
    return fetch('/api/whitelabel/' + encodeURIComponent(id))
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var b = d && d.data && d.data.branding;
        if (b) apply(b); else { try { localStorage.removeItem(KEY); } catch (e) {} }
        return b;
      }).catch(function () { return null; });
  }

  /** Login / paginas publicas: marca por dominio propio. */
  function loadForHost() {
    return fetch('/api/branding?host=' + encodeURIComponent(window.location.hostname))
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d && d.data) apply(d.data); return d && d.data; })
      .catch(function () { return null; });
  }

  window.LMBrand = { apply: apply, loadForTenant: loadForTenant, loadForHost: loadForHost, cached: cached };
})();
