/**
 * Last Mile - Cliente de autenticacion.
 *
 * - Guarda/lee el token JWT en sessionStorage (no en localStorage plano).
 * - Envuelve window.fetch para adjuntar "Authorization: Bearer <token>" a
 *   toda llamada a /api (excepto el propio login).
 * - Si el backend responde 401, intenta refresh con refresh_token antes de cerrar sesion.
 */
(function () {
  var TOKEN_KEY = 'lm_token';
  var REFRESH_KEY = 'lm_refresh_token';
  var LOGIN_URL = '/login';

  function getToken() {
    try { return sessionStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; }
  }

  function getRefreshToken() {
    try { return localStorage.getItem(REFRESH_KEY) || ''; } catch (e) { return ''; }
  }

  function setRefreshToken(t) {
    try { localStorage.setItem(REFRESH_KEY, t || ''); } catch (e) {}
  }

  function clearRefreshToken() {
    try { localStorage.removeItem(REFRESH_KEY); } catch (e) {}
  }

  window.LMAuth = {
    token: getToken,
    getToken: getToken,
    setToken: function (t) {
      try { sessionStorage.setItem(TOKEN_KEY, t || ''); } catch (e) {}
      // La region (moneda, pais, unidades) se vuelve a leer con la nueva sesion.
      try { sessionStorage.removeItem('lm_region'); } catch (e) {}
    },
    setRefreshToken: setRefreshToken,
    logout: function () {
      try { sessionStorage.removeItem(TOKEN_KEY); } catch (e) {}
      try { sessionStorage.removeItem('lm_region'); } catch (e) {}
      try { localStorage.removeItem(REFRESH_KEY); } catch (e) {}
      try {
        localStorage.removeItem('empId');
        localStorage.removeItem('rol');
        localStorage.removeItem('user');
      } catch (e) {}
      window.location.href = LOGIN_URL;
    },
    // Llamar al cargar un panel protegido: redirige al login si no hay token.
    requireAuth: function () {
      if (!getToken()) { window.location.href = LOGIN_URL; return false; }
      return true;
    },
    // Rol de la sesion (del propio token; el servidor lo vuelve a validar).
    rol: function () {
      try {
        var p = getToken().split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        while (p.length % 4) p += '=';
        return (JSON.parse(atob(p)).rol || '').toLowerCase();
      } catch (e) { return ''; }
    },
    // Panel que no es de este rol: se le lleva al suyo (antes un operador o un
    // chofer podia abrir panel-admin.html y veia Usuarios y Facturacion, aunque
    // el servidor le negara los datos).
    requireRol: function (permitidos) {
      if (!this.requireAuth()) return false;
      var r = this.rol();
      if (!r || permitidos.indexOf(r) >= 0) return true;
      var paneles = { superadmin: '/panel-saas.html', admin: '/panel-admin.html', operacion: '/panel-operacion.html',
                      chofer: '/panel-chofer.html', cliente: '/panel-cliente.html' };
      window.location.replace(paneles[r] || LOGIN_URL);
      return false;
    }
  };

  var _fetch = window.fetch.bind(window);
  // Un solo refresh a la vez: al abrir un panel con la sesion vencida salen
  // ~15 llamadas juntas; antes cada 401 pedia su propio refresh (y con la
  // sesion revocada se topaba el limite de 30/min con 429). Si el refresh
  // falla, la sesion se da por terminada y nadie mas lo reintenta.
  var refrescando = null;
  var sesionTerminada = false;
  function refrescarUnaVez(refreshToken) {
    if (sesionTerminada) return Promise.resolve(null);
    if (!refrescando) {
      refrescando = _fetch('/api/auth/refresh', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken })
      }).then(function (r) { return r.json(); }).then(function (data) {
        if (data && data.success && data.token) { window.LMAuth.setToken(data.token); return data.token; }
        sesionTerminada = true;
        return null;
      }).catch(function () { sesionTerminada = true; return null; })
        .then(function (tok) { setTimeout(function () { refrescando = null; }, 0); return tok; });
    }
    return refrescando;
  }
  window.fetch = function (input, init) {
    init = init || {};
    var url = (typeof input === 'string') ? input : (input && input.url) || '';
    var isApi = url.indexOf('/api/') !== -1;
    var isLogin = url.indexOf('/api/auth/login') !== -1;
    var isRefresh = url.indexOf('/api/auth/refresh') !== -1;

    if (isApi && !isLogin && !isRefresh) {
      var token = getToken();
      if (token) {
        var base = init.headers || (typeof input !== 'string' && input.headers) || {};
        var headers = new Headers(base);
        if (!headers.has('Authorization')) {
          headers.set('Authorization', 'Bearer ' + token);
        }
        init.headers = headers;
      }
    }

    return _fetch(input, init).then(function (resp) {
      if (resp.status === 401 && isApi && !isLogin && !isRefresh) {
        var refreshToken = getRefreshToken();
        if (refreshToken && !sesionTerminada) {
          return refrescarUnaVez(refreshToken).then(function (nuevo) {
            if (nuevo) {
              init.headers = init.headers || new Headers();
              if (init.headers instanceof Headers) {
                init.headers.set('Authorization', 'Bearer ' + nuevo);
              }
              return _fetch(input, init);
            }
            window.LMAuth.logout();
            return resp;
          });
        }
        window.LMAuth.logout();
      }
      return resp;
    });
  };
})();
