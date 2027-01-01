/**
 * soporte.js - Sesion de soporte ("Entrar como" del superadmin).
 *
 * Se carga en los paneles (admin, operacion, chofer, cliente, IA) ANTES que
 * auth.js / app.js. Si la pestana trae una sesion de soporte:
 *  - aisla el localStorage de la pestana (empresa, usuario, rol, refresh token
 *    y datos del panel viven en sessionStorage): la sesion del superadmin en
 *    otras pestanas no se toca, y un "cerrar sesion" no borra la suya;
 *  - muestra el banner "Sesion de soporte como X · Salir" con el tiempo que queda;
 *  - "Salir" (o el cierre de sesion del panel, o el fin de la hora) cierra la
 *    sesion en el servidor (bitacora) y regresa al panel SaaS si la pestana
 *    venia de ahi, o deja la pestana lista para cerrarse.
 * Fuera de una sesion de soporte no hace nada.
 */
(function () {
  var KEY = 'lm_soporte';
  var PREF = 'lm_soporte_ls_';
  var VOLVER = 'lm_soporte_volver';
  // Preferencias de la pantalla que si se comparten (tema, idioma, pais, cookies).
  var COMPARTIDAS = { 'lm-theme': 1, lastmile_lang: 1, lastmile_pais: 1, lastmile_install_dismissed: 1,
    lastmile_cookie_consent: 1, 'lm-cookie-consent': 1, cookie_consent: 1 };
  var ss = window.sessionStorage;
  var P = window.Storage && window.Storage.prototype;
  var get = P && P.getItem, set = P && P.setItem, del = P && P.removeItem, clear = P && P.clear;
  var info = null;
  try { info = JSON.parse(get.call(ss, KEY) || 'null'); } catch (e) { info = null; }

  function token() { try { return get.call(ss, 'lm_token') || ''; } catch (e) { return ''; } }

  // ---- utilidades que tambien usa soporte.html para abrir la sesion
  function limpiar() {
    var borrar = [];
    for (var i = 0; i < ss.length; i++) {
      var k = ss.key(i);
      if (k && (k.indexOf(PREF) === 0 || k === KEY || k === 'lm_token' || k === 'lm_region' || k === 'lm_billing_only')) borrar.push(k);
    }
    borrar.forEach(function (k) { del.call(ss, k); });
  }

  function terminar(motivo) {
    var tok = token();
    if (tok && info) {
      try {
        fetch('/api/auth/logout', { method: 'POST', keepalive: true,
          headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok } }).catch(function () {});
      } catch (e) {}
    }
    var volver = get.call(ss, VOLVER);
    limpiar();
    if (volver) {
      del.call(ss, VOLVER);
      set.call(ss, 'lm_token', volver);
      if (motivo !== 'sin_navegar') window.location.replace('/panel-saas.html');
      return;
    }
    if (motivo === 'sin_navegar') return;
    try { window.close(); } catch (e) {}
    window.location.replace('/soporte.html#fin');
  }

  window.LMSoporte = {
    activa: !!info,
    info: info,
    terminar: terminar,
    // soporte.html: guarda la sesion que manda el panel SaaS y devuelve el panel a abrir.
    abrir: function (datos) {
      var actual = token();
      var previa = null;
      try { previa = JSON.parse(get.call(ss, KEY) || 'null'); } catch (e) {}
      // La sesion del superadmin de esta pestana se guarda para volver a ella al salir.
      if (actual && !previa && !get.call(ss, VOLVER)) set.call(ss, VOLVER, actual);
      limpiar();
      var d = datos.data || {};
      set.call(ss, 'lm_token', datos.token);
      set.call(ss, KEY, JSON.stringify({
        nombre: (datos.soporte && datos.soporte.como) || d.nombre || d.usuario, usuario: d.usuario, rol: d.rol,
        empresa: d.empresa, emp_id: d.emp_id, por: datos.soporte && datos.soporte.por,
        exp: Math.floor(Date.now() / 1000) + (parseInt(datos.expires_in, 10) || 3600)
      }));
      var ls = { empId: d.emp_id, 'lm-emp-id': d.emp_id, empNombre: d.empresa || '', user: d.usuario || '',
        rol: d.rol || '', empId_ts: String(Date.now()), currentEmpId: d.emp_id };
      Object.keys(ls).forEach(function (k) { set.call(ss, PREF + k, String(ls[k] == null ? '' : ls[k])); });
      if (datos.idioma) { try { set.call(window.localStorage, 'lastmile_lang', datos.idioma); } catch (e) {} }
      return datos.panel || '/panel-admin.html';
    }
  };

  // soporte.html solo abre la sesion: ni banner ni temporizador ahi.
  if (!info || !P || /\/soporte\.html$/.test(window.location.pathname)) return;

  // ---- localStorage aislado en esta pestana durante la sesion de soporte
  function propia(store, k) { return store === window.localStorage && !COMPARTIDAS[k]; }
  P.getItem = function (k) { return propia(this, k) ? get.call(ss, PREF + k) : get.call(this, k); };
  P.setItem = function (k, v) { return propia(this, k) ? set.call(ss, PREF + k, v) : set.call(this, k, v); };
  P.removeItem = function (k) { return propia(this, k) ? del.call(ss, PREF + k) : del.call(this, k); };
  P.clear = function () {
    if (this === window.localStorage) {
      var borrar = [];
      for (var i = 0; i < ss.length; i++) { var k = ss.key(i); if (k && k.indexOf(PREF) === 0) borrar.push(k); }
      borrar.forEach(function (x) { del.call(ss, x); });
      return;
    }
    if (this === ss) { terminar('sin_navegar'); return; }  // "Cerrar sesion" de los paneles
    return clear.call(this);
  };

  // ---- se acabo la hora: se cierra sola
  var restante = (info.exp || 0) * 1000 - Date.now();
  if (restante <= 0) { terminar(); return; }
  setTimeout(function () { terminar(); }, restante);

  // ---- banner
  function textoBanner() {
    var t = window.i18n && window.i18n.t ? function (k, v) { return window.i18n.t(k, v); } : null;
    var min = Math.max(0, Math.ceil(((info.exp || 0) * 1000 - Date.now()) / 60000));
    var rol = window.i18n && window.i18n.estado ? window.i18n.estado(info.rol || '') : (info.rol || '');
    var base = t ? t('soporte.banner', { nombre: info.nombre || info.usuario || '', empresa: info.empresa || '' }) : '';
    return { texto: (base || ((info.nombre || '') + ' · ' + (info.empresa || ''))) + ' (' + rol + ')',
      resto: t ? t('soporte.restante', { min: min }) : (min + ' min'), salir: (t && t('soporte.salir')) || '×',
      aviso: t ? t('soporte.aviso_restringido') : '' };
  }

  function pintar() {
    var b = document.getElementById('lm-soporte-banner');
    if (!b) {
      b = document.createElement('div');
      b.id = 'lm-soporte-banner';
      b.setAttribute('role', 'status');
      b.setAttribute('data-soporte', '');
      b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483000;display:flex;align-items:center;' +
        'justify-content:center;gap:12px;flex-wrap:wrap;padding:6px 12px;background:#b45309;color:#fff;' +
        'font:600 13px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.35);';
      var ico = document.createElement('span');
      ico.textContent = '\u{1F6E0}';
      ico.setAttribute('aria-hidden', 'true');
      var txt = document.createElement('span');
      txt.id = 'lm-soporte-texto';
      var resto = document.createElement('span');
      resto.id = 'lm-soporte-resto';
      resto.style.cssText = 'font-weight:400;opacity:.9;';
      var btn = document.createElement('button');
      btn.id = 'lm-soporte-salir';
      btn.type = 'button';
      btn.style.cssText = 'background:#fff;color:#92400e;border:0;border-radius:6px;padding:3px 12px;font-weight:700;cursor:pointer;';
      btn.addEventListener('click', function () { terminar(); });
      b.appendChild(ico); b.appendChild(txt); b.appendChild(resto); b.appendChild(btn);
      document.body.insertBefore(b, document.body.firstChild);
      document.body.style.paddingTop = (b.offsetHeight || 34) + 'px';
    }
    var t = textoBanner();
    document.getElementById('lm-soporte-texto').textContent = t.texto;
    document.getElementById('lm-soporte-resto').textContent = '· ' + t.resto;
    document.getElementById('lm-soporte-salir').textContent = t.salir;
    b.title = t.aviso;
  }

  function arrancar() {
    pintar();
    setInterval(pintar, 30000);
    if (window.i18n && window.i18n.ready) window.i18n.ready().then(pintar).catch(function () {});
    if (window.i18n && window.i18n.onLanguageChange) window.i18n.onLanguageChange(pintar);
    // El cierre de sesion de cada panel termina la sesion de soporte (y vuelve al panel SaaS).
    if (window.LMAuth && window.LMAuth.logout) window.LMAuth.logout = function () { terminar(); };
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', arrancar);
  else arrancar();
})();
