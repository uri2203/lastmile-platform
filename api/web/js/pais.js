/**
 * pais.js - Pais de quien visita / se da de alta (lanzamiento mundial).
 *
 * - Adivina el pais (?pais=XX, lo elegido antes, la region del idioma del
 *   navegador, su zona horaria, el idioma de la pantalla) y lo recuerda.
 * - Monta el selector de pais (nombres en el idioma de la pantalla con
 *   Intl.DisplayNames) y el de zona horaria.
 * - Pinta el precio de cada plan en la moneda que de verdad se le cobrara a ese
 *   pais: <span data-plan-precio="STARTER">.
 * El servidor es la fuente: /api/paises y /api/billing/precios?pais=XX.
 */
(function () {
  var KEY = 'lastmile_pais';
  var POR_IDIOMA = { es: 'MX', en: 'US', pt: 'BR', fr: 'FR', de: 'DE', it: 'IT', nl: 'NL', ja: 'JP', ko: 'KR', zh: 'TW', ar: 'SA', hi: 'IN' };
  var POR_ZONA = {
    'Europe/Madrid': 'ES', 'Atlantic/Canary': 'ES', 'Europe/London': 'GB', 'Europe/Dublin': 'IE', 'Europe/Paris': 'FR',
    'Europe/Brussels': 'BE', 'Europe/Zurich': 'CH', 'Europe/Berlin': 'DE', 'Europe/Vienna': 'AT', 'Europe/Rome': 'IT',
    'Europe/Amsterdam': 'NL', 'Europe/Lisbon': 'PT', 'Europe/Luxembourg': 'LU', 'Asia/Tokyo': 'JP', 'Asia/Seoul': 'KR',
    'Asia/Taipei': 'TW', 'Asia/Hong_Kong': 'HK', 'Asia/Singapore': 'SG', 'Asia/Kolkata': 'IN', 'Asia/Riyadh': 'SA',
    'Asia/Dubai': 'AE', 'Africa/Cairo': 'EG', 'Asia/Qatar': 'QA', 'Asia/Kuwait': 'KW', 'America/Bogota': 'CO',
    'America/Lima': 'PE', 'America/Santiago': 'CL', 'America/Argentina/Buenos_Aires': 'AR', 'America/Sao_Paulo': 'BR',
    'America/Montevideo': 'UY', 'America/Guayaquil': 'EC', 'Australia/Sydney': 'AU', 'Pacific/Auckland': 'NZ',
    'America/Toronto': 'CA', 'America/Vancouver': 'CA', 'America/New_York': 'US', 'America/Chicago': 'US',
    'America/Denver': 'US', 'America/Los_Angeles': 'US', 'America/Mexico_City': 'MX'
  };
  var paises = null, porIdioma = {}, precios = null, cargando = null, montados = [];

  function lang() { return (window.i18n && window.i18n.lang) || 'es'; }
  function _locale() { return (window.i18n && window.i18n._getLocale) ? window.i18n._getLocale() : lang(); }

  function adivinar() {
    try {
      var u = (new URLSearchParams(location.search).get('pais') || '').toUpperCase();
      if (/^[A-Z]{2}$/.test(u)) return u;
    } catch (e) {}
    try { var g = localStorage.getItem(KEY); if (g) return g; } catch (e) {}
    var langs = (navigator.languages || [navigator.language || '']);
    for (var i = 0; i < langs.length; i++) {
      var m = /^[a-z]{2,3}-([A-Z]{2})$/i.exec(langs[i] || '');
      if (m) return m[1].toUpperCase();
    }
    try {
      var z = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (POR_ZONA[z]) return POR_ZONA[z];
    } catch (e) {}
    return POR_IDIOMA[lang()] || 'MX';
  }

  function nombre(code) {
    return window.i18n && window.i18n.paisNombre ? window.i18n.paisNombre(code) : code;
  }

  function cargarPaises() {
    if (paises) return Promise.resolve(paises);
    if (cargando) return cargando;
    cargando = fetch('/api/paises').then(function (r) { return r.json(); }).then(function (j) {
      paises = {};
      (j.data || []).forEach(function (p) { paises[p.codigo] = p; });
      porIdioma = j.por_idioma || {};
      return paises;
    });
    return cargando;
  }

  var LMPais = {
    actual: adivinar(),
    datos: function (code) { return paises ? paises[code || LMPais.actual] : null; },
    guardar: function (code) {
      LMPais.actual = code;
      try { localStorage.setItem(KEY, code); } catch (e) {}
    },
    cargarPaises: cargarPaises,
    // <select> de paises: primero los del idioma de la pantalla, luego el resto por nombre.
    montarSelect: function (sel, alCambiar) {
      if (!sel) return Promise.resolve();
      return cargarPaises().then(function () {
        if (!paises[LMPais.actual]) LMPais.actual = POR_IDIOMA[lang()] || 'MX';
        LMPais.rotular(sel, LMPais.actual);
        if (montados.indexOf(sel) < 0) montados.push(sel);
        sel.onchange = function () { LMPais.guardar(sel.value); if (alCambiar) alCambiar(paises[sel.value]); LMPais.pintarPrecios(); };
        if (alCambiar) alCambiar(paises[sel.value]);
      });
    },
    // Opciones del <select> con los nombres en el idioma ACTUAL de la pantalla
    // (Intl.DisplayNames). Se vuelve a llamar al cambiar de idioma: antes los
    // nombres se quedaban en el idioma con el que se abrio la pagina.
    rotular: function (sel, valor) {
      if (!sel || !paises) return;
      var primero = (porIdioma[lang()] || []).filter(function (c) { return paises[c]; });
      var resto = Object.keys(paises).filter(function (c) { return primero.indexOf(c) < 0; })
        .sort(function (a, b) { return nombre(a).localeCompare(nombre(b), _locale()); });
      sel.innerHTML = '';
      primero.concat(resto).forEach(function (c, i) {
        var o = document.createElement('option');
        o.value = c; o.textContent = nombre(c);
        sel.appendChild(o);
        if (i === primero.length - 1 && resto.length) {
          var sep = document.createElement('option');
          sep.disabled = true; sep.textContent = '──────────';
          sel.appendChild(sep);
        }
      });
      sel.value = valor || LMPais.actual;
    },
    // <select> de zonas horarias del pais (oculto si el pais tiene una sola).
    montarZonas: function (sel, pais, caja) {
      if (!sel || !pais) return;
      sel.innerHTML = '';
      pais.zonas.forEach(function (z) {
        var o = document.createElement('option');
        o.value = z; o.textContent = z.replace(/_/g, ' ');
        sel.appendChild(o);
      });
      try {
        var mia = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (pais.zonas.indexOf(mia) >= 0) sel.value = mia;
      } catch (e) {}
      if (caja) caja.style.display = pais.zonas.length > 1 ? '' : 'none';
    },
    // Precio de cada plan en la moneda de cobro del pais.
    pintarPrecios: function () {
      var pais = LMPais.actual;
      return fetch('/api/billing/precios?pais=' + encodeURIComponent(pais)).then(function (r) { return r.json(); })
        .then(function (j) {
          if (!j || !j.success) return;
          precios = j;
          LMPais.render();
        }).catch(function () {});
    },
    render: function () {
      if (!precios || !window.i18n) return;
      window.i18n.paisPrecios = precios.pais || LMPais.actual;
      if (window.landingPais) window.landingPais();
      var mapa = {};
      (precios.planes || []).forEach(function (p) { mapa[p.id] = p; });
      document.querySelectorAll('[data-plan-precio]').forEach(function (el) {
        var p = mapa[el.getAttribute('data-plan-precio')];
        if (!p || p.precio === null || p.precio === undefined) return;
        el.removeAttribute('data-mxn');
        var dec = (Math.round(p.precio) === p.precio) ? 0 : 2;
        // data-con-codigo (portada): "$999 MXN", "49 €", "US$ 55": la moneda una sola vez y sin ambiguedad.
        el.textContent = el.hasAttribute('data-con-codigo') && window.i18n.formatPrecioConCodigo
          ? window.i18n.formatPrecioConCodigo(p.precio, p.moneda, dec)
          : window.i18n.formatCurrency(p.precio, p.moneda, { minimumFractionDigits: dec, maximumFractionDigits: dec });
      });
      document.querySelectorAll('[data-precio-nota]').forEach(function (el) {
        el.textContent = precios.impuestos_incluidos ? window.i18n.t('pais.precio_iva_incluido')
          : (precios.impuestos_se_suman ? window.i18n.t('pais.precio_mas_impuestos') : window.i18n.t('pais.precio_sin_impuestos_locales'));
      });
      // Lo que solo aplica en Mexico (CFDI, OXXO) frente a lo de los demas paises.
      var mx = precios.pais === 'MX';
      document.querySelectorAll('[data-pais-mx]').forEach(function (el) { el.style.display = mx ? '' : 'none'; });
      document.querySelectorAll('[data-pais-otro]').forEach(function (el) { el.style.display = mx ? 'none' : ''; });
      document.querySelectorAll('[data-pais-select]').forEach(function (sel) {
        if (sel.value !== precios.pais && paises && paises[precios.pais]) sel.value = precios.pais;
      });
    }
  };

  window.LMPais = LMPais;

  function arrancar() {
    // Selectores de pais "sueltos" (landing): <select data-pais-select>.
    document.querySelectorAll('select[data-pais-select]').forEach(function (sel) { LMPais.montarSelect(sel); });
    if (document.querySelector('[data-plan-precio]')) LMPais.pintarPrecios();
    if (window.i18n && window.i18n.onLanguageChange) window.i18n.onLanguageChange(function () {
      montados.forEach(function (sel) { LMPais.rotular(sel, sel.value); });
      LMPais.render();
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () {
    if (window.i18n && window.i18n.ready) window.i18n.ready().then(arrancar); else arrancar();
  });
  else if (window.i18n && window.i18n.ready) window.i18n.ready().then(arrancar); else arrancar();
})();
