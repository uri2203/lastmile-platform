/**
 * i18n.js - Internationalization client library for Last Mile Delivery
 * Supports: es, en, pt, fr, de, zh, ja, ko, ar, hi, it, nl (12 languages)
 */
const I18N_LANGS = ['es', 'en', 'pt', 'fr', 'de', 'zh', 'ja', 'ko', 'ar', 'hi', 'it', 'nl'];

class I18n {
    constructor(defaultLang = 'es') {
        // ?lang=xx manda (lo traen los enlaces de los correos); luego lo guardado.
        let deUrl = null;
        try { deUrl = (new URLSearchParams(window.location.search).get('lang') || '').slice(0, 2).toLowerCase(); } catch (e) {}
        if (I18N_LANGS.includes(deUrl)) {
            try { localStorage.setItem('lastmile_lang', deUrl); } catch (e) {}
        }
        const guardado = localStorage.getItem('lastmile_lang');
        this.lang = I18N_LANGS.includes(guardado) ? guardado : defaultLang;
        this.translations = {};
        this.listeners = [];
        this.rtlLanguages = ['ar'];
    }

    async load(lang) {
        try {
            const resp = await fetch(`/i18n/${lang}.json`);
            if (!resp.ok) throw new Error(`Failed to load ${lang}.json`);
            this.translations[lang] = await resp.json();
            return true;
        } catch (e) {
            console.error(`i18n load error for ${lang}:`, e);
            return false;
        }
    }

    async init() {
        if (this._initPromise) { await this._initPromise; this.applyTranslations(); return this; }
        this._initPromise = this._cargarIniciales();
        await this._initPromise;
        this._avisarSW();
        this.applyTranslations();
        this.listeners.forEach(fn => { try { fn(this.lang); } catch (e) {} });
        return this;
    }

    async _cargarIniciales() {
        // Solo el idioma activo y el espanol (el respaldo de t()): cargar los 12
        // eran 12 descargas en cada carga de pagina. setLanguage pide el resto.
        const langs = this.lang === 'es' ? ['es'] : [this.lang, 'es'];
        await Promise.all(langs.map(l => this.translations[l] ? true : this.load(l)));
    }

    // El service worker traduce los avisos push: necesita saber el idioma.
    _avisarSW() {
        try {
            const sw = navigator.serviceWorker;
            if (sw && sw.controller) sw.controller.postMessage({ type: 'SET_LANG', lang: this.lang });
        } catch (e) {}
    }

    isRTL() {
        return this.rtlLanguages.includes(this.lang);
    }

    // Idioma activo (lo usan el alta y el onboarding para guardarlo en la cuenta).
    getLanguage() {
        return this.lang;
    }

    // <div data-lang-mount></div> -> selector de los 12 idiomas (paginas que no
    // traen el suyo: legales, 404, eliminar cuenta).
    _montarSelectores() {
        document.querySelectorAll('[data-lang-mount]').forEach(box => {
            if (box.querySelector('select')) return;
            const sel = document.createElement('select');
            sel.setAttribute('data-lang-select', '');
            sel.setAttribute('aria-label', 'Idioma / Language');
            sel.style.cssText = 'background:#1a1a24;color:#e8e8ed;border:1px solid rgba(255,255,255,0.15);border-radius:8px;padding:4px 8px;font-size:12px;cursor:pointer;';
            this.getAvailableLanguages().forEach(l => {
                const o = document.createElement('option');
                o.value = l.code; o.textContent = l.flag + ' ' + l.name;
                sel.appendChild(o);
            });
            sel.value = this.lang;
            sel.addEventListener('change', () => { this.setLanguage(sel.value); location.reload(); });
            box.appendChild(sel);
        });
    }

    setLanguage(lang) {
        if (!I18N_LANGS.includes(lang)) return;
        this.lang = lang;
        // Se guarda ANTES de cualquier await: las pantallas hacen
        // setLanguage(...) seguido de location.reload() y la eleccion se perderia.
        localStorage.setItem('lastmile_lang', lang);
        // Con sesion abierta, el servidor guarda el idioma del usuario: sus
        // correos, SMS/WhatsApp y push le llegan en el mismo idioma que la pantalla.
        let token = '';
        try { token = sessionStorage.getItem('lm_token') || ''; } catch (e) {}
        if (token) {
            fetch('/api/auth/idioma', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
                body: JSON.stringify({ idioma: lang })
            }).catch(() => {});
        }
        this._avisarSW();
        if (!this.translations[lang]) {
            this.load(lang).then(() => {
                this.applyTranslations();
                this.listeners.forEach(fn => fn(lang));
            });
            return;
        }
        this.applyTranslations();
        this.listeners.forEach(fn => fn(lang));
    }

    // t('ns.clave', {n: 3}) -> sustituye {n} y {{n}}. Sin la clave en el idioma
    // activo cae al espanol; si ni el espanol esta cargado devuelve '' en vez de
    // la clave cruda (no se le muestra "tenant.status_activo" a nadie).
    t(key, vars) {
        const keys = String(key).split('.');
        let out = null;
        for (const lang of [this.lang, 'es']) {
            let val = this.translations[lang];
            for (const k of keys) {
                if (val && typeof val === 'object') val = val[k];
                else { val = null; break; }
            }
            if (typeof val === 'string' && val) { out = val; break; }
        }
        if (out === null) return this.translations.es ? key : '';
        if (vars) {
            out = out.replace(/\{\{?\s*(\w+)\s*\}?\}/g, (m, n) => (vars[n] !== undefined && vars[n] !== null) ? String(vars[n]) : m);
        }
        return out;
    }

    // Mensajes que manda el servidor (en espanol): se buscan en srv.* por su
    // texto exacto y se muestran en el idioma activo. Si no estan catalogados y
    // el idioma no es espanol se usa la clave de respaldo (mensaje generico
    // traducido) y el original queda en la consola para soporte.
    srv(msg, fallbackKey) {
        const texto = (msg === undefined || msg === null) ? '' : String(msg).trim();
        if (!texto) return fallbackKey ? this.t(fallbackKey) : '';
        const es = this.translations.es && this.translations.es.srv;
        if (es) {
            if (!this._srvIdx) {
                this._srvIdx = {};
                const norm = x => String(x).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[\s.!¡¿?]+/g, ' ').trim();
                this._srvNorm = norm;
                Object.keys(es).forEach(k => { this._srvIdx[norm(es[k])] = k; });
            }
            const k = this._srvIdx[this._srvNorm(texto)];
            if (k) return this.t('srv.' + k);
            // Mensajes con datos ("...en {n} segundos"): la plantilla en es.json
            // con {var} se compara como patron y los valores pasan a la traduccion.
            if (!this._srvPat) {
                this._srvPat = [];
                Object.keys(es).forEach(key => {
                    const tpl = String(es[key]);
                    const names = [];
                    if (tpl.indexOf('{') === -1) return;
                    const re = tpl.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{(\w+)\}/g, (m, n) => { names.push(n); return '(.+?)'; });
                    this._srvPat.push({ key, names, re: new RegExp('^' + re + '$') });
                });
            }
            for (const p of this._srvPat) {
                const m = texto.match(p.re);
                if (m) {
                    const vars = {};
                    // Un dato que a su vez es un mensaje del servidor ("Faltan datos
                    // fiscales del cliente: {detalle}") tambien se traduce.
                    p.names.forEach((n, i) => { vars[n] = this.srv(m[i + 1]); });
                    return this.t('srv.' + p.key, vars);
                }
            }
        }
        if (this.lang === 'es' || !fallbackKey) return texto;
        // Un mensaje que no parece espanol (un dato, un nombre) se muestra tal cual.
        if (!this._pareceEspanol(texto)) return texto;
        try { console.info('[i18n] mensaje del servidor sin traducir:', texto); } catch (e) {}
        return this.t(fallbackKey);
    }

    _pareceEspanol(texto) {
        const s = String(texto || '').toLowerCase();
        if (/[ñ¿¡]/.test(s)) return true;
        if (this.lang !== 'pt' && this.lang !== 'it' && /[áéíóú]/.test(s) && !/[àâçèêëîïôûùœäöüßãõ]/.test(s)) return true;
        const pal = s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').match(/[a-z]+/g) || [];
        const es = ['el', 'la', 'los', 'las', 'de', 'del', 'que', 'no', 'se', 'por', 'para', 'con', 'una', 'un', 'tu', 'su', 'es', 'esta', 'pedido', 'cuenta', 'usuario', 'contrasena', 'correo', 'invalido', 'requerido', 'encontrado', 'error', 'debe', 'puedes', 'ya', 'sin', 'al'];
        const hits = pal.filter(w => es.indexOf(w) !== -1).length;
        return hits >= 2 || (pal.length <= 3 && hits >= 1 && this.lang !== 'pt' && this.lang !== 'it');
    }

    // Codigo de estado del backend (EN_RUTA, pendiente, TIMBRADA, admin...) ->
    // etiqueta en el idioma activo. Sin traduccion: el codigo legible.
    estado(code) {
        if (code === null || code === undefined || code === '') return '';
        const k = String(code).trim().toUpperCase().replace(/[\s-]+/g, '_');
        const es = this.translations.es && this.translations.es.estado;
        if (es && es[k]) return this.t('estado.' + k);
        return String(code).replace(/_/g, ' ');
    }

    // Promesa que se resuelve cuando el idioma activo (y el espanol) ya cargaron.
    ready() {
        if (!this._ready) this._ready = this.init();
        return this._ready;
    }

    onLanguageChange(fn) {
        this.listeners.push(fn);
    }

    applyTranslations() {
        this._montarSelectores();
        document.querySelectorAll('[data-i18n]').forEach(el => {
            const key = el.getAttribute('data-i18n');
            let translated = this.t(key);
            // <title data-i18n="legal.x" data-i18n-suffix=" - Last Mile">: la marca no se traduce.
            if (el.hasAttribute('data-i18n-suffix')) translated += el.getAttribute('data-i18n-suffix');
            // Dentro de un documento legal en espanol (data-legal-es lang="es") la
            // navegacion traducida declara su propio idioma (lectores de pantalla).
            if (el.closest && el.closest('[data-legal-es]')) { el.setAttribute('lang', this.lang); el.setAttribute('dir', this.isRTL() ? 'rtl' : 'ltr'); }
            if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
                el.placeholder = translated;
            } else {
                this._setText(el, translated);
            }
        });
        document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
            el.placeholder = this.t(el.getAttribute('data-i18n-placeholder'));
        });
        document.querySelectorAll('[data-i18n-title]').forEach(el => {
            el.title = this.t(el.getAttribute('data-i18n-title'));
        });
        document.querySelectorAll('[data-i18n-aria-label]').forEach(el => {
            el.setAttribute('aria-label', this.t(el.getAttribute('data-i18n-aria-label')));
        });
        document.querySelectorAll('[data-i18n-alt]').forEach(el => {
            el.alt = this.t(el.getAttribute('data-i18n-alt'));
        });
        document.querySelectorAll('[data-i18n-value]').forEach(el => {
            el.value = this.t(el.getAttribute('data-i18n-value'));
        });
        document.querySelectorAll('[data-i18n-html]').forEach(el => {
            // Solo para textos propios con marcado basico (<strong>, <a>): vienen
            // de los JSON del repo, nunca de datos de usuarios.
            el.innerHTML = this.t(el.getAttribute('data-i18n-html'));
        });
        // <span data-mxn="999">$999</span>: precio en pesos con el formato del idioma
        // ("$999" en es-MX, "MX$999" en ingles; nunca parece dolares o euros).
        document.querySelectorAll('[data-mxn]').forEach(el => {
            el.textContent = this.formatMoney(el.getAttribute('data-mxn'));
        });
        // Los selectores de idioma de cualquier pantalla quedan en el idioma activo.
        document.querySelectorAll('select#lang-select, select[data-lang-select]').forEach(sel => {
            if (sel.value !== this.lang) sel.value = this.lang;
        });
        // Legales: el texto vinculante esta en espanol (ley mexicana); en otro
        // idioma se avisa con una nota traducida arriba del documento.
        document.querySelectorAll('[data-legal-notice]').forEach(el => {
            el.hidden = this.lang === 'es';
        });
        document.documentElement.lang = this.lang;
        document.documentElement.dir = this.isRTL() ? 'rtl' : 'ltr';
    }

    // "2026-12-25" (fecha sin hora) es un dia del calendario, no la medianoche
    // UTC: con new Date() a secas en Mexico se veia el dia anterior.
    _toDate(date) {
        if (date instanceof Date) return date;
        if (typeof date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(date.trim())) {
            const [y, m, d] = date.trim().split('-').map(Number);
            return new Date(y, m - 1, d);
        }
        return new Date(date);
    }

    // Cambia solo el texto: un <button data-i18n><i class="fas ..."></i> Guardar</button>
    // conserva su icono (antes textContent lo borraba).
    _setText(el, txt) {
        if (!el.children || el.children.length === 0) { el.textContent = txt; return; }
        const nodos = Array.prototype.filter.call(el.childNodes, n => n.nodeType === 3 && n.nodeValue.trim());
        if (nodos.length) {
            const antes = nodos[0].previousSibling ? ' ' : '';
            nodos[0].nodeValue = antes + txt;
            nodos.slice(1).forEach(n => { n.nodeValue = ''; });
        } else {
            el.appendChild(document.createTextNode(' ' + txt));
        }
    }

    formatDate(date, options = {}) {
        const defaults = { year: 'numeric', month: 'short', day: 'numeric' };
        const d = this._toDate(date);
        if (isNaN(d.getTime())) return String(date || '');
        return d.toLocaleDateString(this._getLocale(), { ...defaults, ...options });
    }

    formatTime(date, options = {}) {
        const defaults = { hour: '2-digit', minute: '2-digit' };
        const d = this._toDate(date);
        if (isNaN(d.getTime())) return '';
        return d.toLocaleTimeString(this._getLocale(), { ...defaults, ...options });
    }

    formatDateTime(date) {
        const d = this._toDate(date);
        if (isNaN(d.getTime())) return String(date || '');
        return `${this.formatDate(d)} ${this.formatTime(d)}`;
    }

    // Los importes del sistema estan en pesos mexicanos: el idioma cambia el
    // formato (separadores, simbolo "MX$"), nunca la moneda. Antes un usuario en
    // ingles veia "$1,234.00" interpretado como dolares y uno en japones "￥".
    formatCurrency(amount, currency, opts = {}) {
        const locale = this._getLocale();
        const curr = currency || 'MXN';
        const n = parseFloat(amount);
        try {
            return new Intl.NumberFormat(locale, Object.assign({ style: 'currency', currency: curr }, opts)).format(isNaN(n) ? 0 : n);
        } catch (e) {
            return (isNaN(n) ? 0 : n).toFixed(2) + ' ' + curr;
        }
    }

    // Monto sin decimales (tableros y KPIs).
    formatMoney(amount, currency) {
        return this.formatCurrency(amount, currency, { minimumFractionDigits: 0, maximumFractionDigits: 0 });
    }

    formatNumber(num) {
        const locale = this._getLocale();
        return new Intl.NumberFormat(locale).format(num);
    }

    _getLocale() {
        const map = {
            es: 'es-MX', en: 'en-US', pt: 'pt-BR', fr: 'fr-FR',
            de: 'de-DE', zh: 'zh-CN', ja: 'ja-JP', ko: 'ko-KR',
            ar: 'ar-SA', hi: 'hi-IN', it: 'it-IT', nl: 'nl-NL'
        };
        return map[this.lang] || 'es-MX';
    }

    _getCurrency() {
        const map = {
            es: 'MXN', en: 'USD', pt: 'BRL', fr: 'EUR',
            de: 'EUR', zh: 'CNY', ja: 'JPY', ko: 'KRW',
            ar: 'SAR', hi: 'INR', it: 'EUR', nl: 'EUR'
        };
        return map[this.lang] || 'MXN';
    }

    getLanguageName(lang) {
        const names = {
            es: 'Español', en: 'English', pt: 'Português', fr: 'Français',
            de: 'Deutsch', zh: '中文', ja: '日本語', ko: '한국어',
            ar: 'العربية', hi: 'हिन्दी', it: 'Italiano', nl: 'Nederlands'
        };
        return names[lang] || lang;
    }

    getAvailableLanguages() {
        return [
            { code: 'es', name: 'Español', flag: '🇲🇽' },
            { code: 'en', name: 'English', flag: '🇺🇸' },
            { code: 'pt', name: 'Português', flag: '🇧🇷' },
            { code: 'fr', name: 'Français', flag: '🇫🇷' },
            { code: 'de', name: 'Deutsch', flag: '🇩🇪' },
            { code: 'zh', name: '中文', flag: '🇨🇳' },
            { code: 'ja', name: '日本語', flag: '🇯🇵' },
            { code: 'ko', name: '한국어', flag: '🇰🇷' },
            { code: 'ar', name: 'العربية', flag: '🇸🇦' },
            { code: 'hi', name: 'हिन्दी', flag: '🇮🇳' },
            { code: 'it', name: 'Italiano', flag: '🇮🇹' },
            { code: 'nl', name: 'Nederlands', flag: '🇳🇱' },
        ];
    }

    getCountryCurrency(countryCode) {
        const map = {
            MX: 'MXN', BR: 'BRL', CO: 'COP', AR: 'ARS',
            CL: 'CLP', PE: 'PEN', UY: 'UYU', EC: 'USD'
        };
        return map[countryCode] || 'USD';
    }
}

window.i18n = new I18n();

// Toda llamada a /api lleva el idioma de la pantalla (X-Lang): el servidor
// contesta sus mensajes en ese idioma.
(function () {
    if (typeof window.fetch !== 'function') return;
    const _fetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
        const url = (typeof input === 'string') ? input : (input && input.url) || '';
        if (url.indexOf('/api/') !== -1 && window.i18n && window.i18n.lang) {
            init = init || {};
            const headers = new Headers(init.headers || (typeof input !== 'string' && input.headers) || {});
            if (!headers.has('X-Lang')) headers.set('X-Lang', window.i18n.lang);
            init.headers = headers;
        }
        return _fetch(input, init);
    };
})();

// Atajo global: _t('ns.clave', {var: 1}). No se llama "t" porque varias pantallas
// ya usan "t" como variable local.
window._t = function (key, vars) { return window.i18n.t(key, vars); };
window._srv = function (msg, fallbackKey) { return window.i18n.srv(msg, fallbackKey); };
window._estado = function (c) { return window.i18n.estado(c); };
window._loc = function () { return window.i18n._getLocale(); };
window._fmtMoney = function (v, cur) { return window.i18n.formatMoney(v, cur); };
window._fmtDate = function (d, o) { return d ? window.i18n.formatDate(d, o) : ''; };
window._fmtDateTime = function (d) { return d ? window.i18n.formatDateTime(d) : ''; };
// Aplica el idioma guardado lo antes posible (lang/dir del <html>), antes de que
// lleguen las traducciones: el arabe no parpadea de izquierda a derecha.
try {
    document.documentElement.lang = window.i18n.lang;
    document.documentElement.dir = window.i18n.isRTL() ? 'rtl' : 'ltr';
} catch (e) {}
