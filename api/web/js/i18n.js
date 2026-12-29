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
        let guardado = null;
        try { guardado = localStorage.getItem('lastmile_lang'); } catch (e) {}
        // Orden: ?lang=xx, lo elegido antes y, para quien llega por primera vez,
        // el idioma de su navegador (si es uno de los 12). Si no, espanol.
        this.lang = I18N_LANGS.includes(guardado) ? guardado : (I18n._delNavegador() || defaultLang);
        this.translations = {};
        this.listeners = [];
        this.rtlLanguages = ['ar'];
        // Region de la empresa (lanzamiento mundial): moneda de operacion,
        // unidades km/mi y pais. Sin sesion o empresa de Mexico: MXN y km.
        this.region = null;
        try { this.region = JSON.parse(sessionStorage.getItem('lm_region') || 'null'); } catch (e) {}
    }

    // Primer idioma del navegador que este entre los 12 ("pt-BR" -> "pt").
    static _delNavegador() {
        try {
            const pref = (navigator.languages && navigator.languages.length) ? navigator.languages : [navigator.language];
            for (const l of pref) {
                const c = String(l || '').slice(0, 2).toLowerCase();
                if (I18N_LANGS.includes(c)) return c;
            }
        } catch (e) {}
        return null;
    }

    // Moneda en que opera la empresa de la sesion (MXN si es de Mexico o no hay sesion).
    getMoneda() {
        return (this.region && this.region.moneda) || 'MXN';
    }

    getUnidades() {
        return (this.region && this.region.unidades) || 'km';
    }

    esMexico() {
        return !this.region || this.region.mexico !== false;
    }

    // Nombre del pais en el idioma de la pantalla (CLDR del navegador).
    paisNombre(code) {
        try { return new Intl.DisplayNames([this._getLocale()], { type: 'region' }).of(code) || code; } catch (e) { return code; }
    }

    // Distancias y velocidades: el sistema guarda km; una empresa en millas las ve en mi.
    // Unidades con el formato del idioma (CLDR): "3,5 km", "٣٫٥ كم", "3.5 公里".
    // Antes se pegaba " km" en latin y en arabe salia "km ٣" al reves.
    formatDistance(km, dec = 1) {
        const n = parseFloat(km) || 0;
        const mi = this.getUnidades() === 'mi';
        const v = mi ? n / 1.609344 : n;
        try {
            return new Intl.NumberFormat(this._getLocale(), { style: 'unit', unit: mi ? 'mile' : 'kilometer', maximumFractionDigits: dec }).format(v);
        } catch (e) {
            return new Intl.NumberFormat(this._getLocale(), { maximumFractionDigits: dec }).format(v) + (mi ? ' mi' : ' km');
        }
    }

    formatSpeed(kmh) {
        const n = parseFloat(kmh) || 0;
        const mi = this.getUnidades() === 'mi';
        const v = mi ? n / 1.609344 : n;
        try {
            return new Intl.NumberFormat(this._getLocale(), { style: 'unit', unit: mi ? 'mile-per-hour' : 'kilometer-per-hour', maximumFractionDigits: 0 }).format(v);
        } catch (e) {
            return new Intl.NumberFormat(this._getLocale(), { maximumFractionDigits: 0 }).format(v) + (mi ? ' mph' : ' km/h');
        }
    }

    // Con sesion abierta se pregunta una vez la region de la empresa y se
    // esconden las piezas que solo aplican en Mexico (CFDI, Carta Porte, OXXO, SPEI).
    async _cargarRegion() {
        let token = '';
        try { token = sessionStorage.getItem('lm_token') || ''; } catch (e) {}
        if (!token || this.region) return;
        try {
            const r = await fetch('/api/empresa/pais', { headers: { 'Authorization': 'Bearer ' + token } });
            const j = await r.json();
            if (j && j.success && j.data) {
                this.region = { pais: j.data.pais, moneda: j.data.moneda, unidades: j.data.unidades,
                                mexico: !!j.data.mexico, moneda_cobro: j.data.moneda_cobro,
                                zona_horaria: j.data.zona_horaria };
                try { sessionStorage.setItem('lm_region', JSON.stringify(this.region)); } catch (e) {}
            }
        } catch (e) {}
    }

    _aplicarRegion() {
        const mx = this.esMexico();
        document.querySelectorAll('[data-solo-mx]').forEach(el => { el.style.display = mx ? '' : 'none'; });
        document.querySelectorAll('[data-fuera-mx]').forEach(el => { el.style.display = mx ? 'none' : ''; });
        // Ejemplos mexicanos (RFC, CP) solo en Mexico.
        document.querySelectorAll('[data-solo-mx-ph]').forEach(el => {
            if (el.dataset.phMx === undefined) el.dataset.phMx = el.getAttribute('placeholder') || '';
            el.setAttribute('placeholder', mx ? el.dataset.phMx : '');
        });
        document.querySelectorAll('[data-distancia-km]').forEach(el => {
            el.textContent = this.formatDistance(el.getAttribute('data-distancia-km'));
        });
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
        this._initPromise = Promise.all([this._cargarIniciales(), this._cargarRegion()]);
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

    // Mensajes que manda el servidor (error, message...). Llegan ya en el
    // idioma de la pantalla: cada fetch a /api/ lleva X-Lang y el servidor los
    // traduce con su catalogo (api/textos_i18n_*.py, una sola fuente para la
    // web y las apps). Aqui solo se cubre el mensaje vacio con la clave de
    // respaldo de la pantalla.
    srv(msg, fallbackKey) {
        const texto = (msg === undefined || msg === null) ? '' : String(msg).trim();
        if (!texto) return fallbackKey ? this.t(fallbackKey) : '';
        return texto;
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
        // Con data-con-codigo ademas se escribe el codigo ("$999 MXN"): en la
        // portada el "$" solo se confundia con dolares.
        document.querySelectorAll('[data-mxn]').forEach(el => {
            el.textContent = el.hasAttribute('data-con-codigo')
                ? this.formatPrecioConCodigo(el.getAttribute('data-mxn'), 'MXN')
                : this.formatMoney(el.getAttribute('data-mxn'));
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
        this._aplicarRegion();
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

    // Los importes del sistema estan en la moneda de la empresa (MXN en Mexico;
    // EUR, USD, JPY... para las de otros paises): el idioma cambia el formato
    // (separadores, simbolo "MX$"), nunca la moneda.
    // Montos con la convencion del pais cuando la pantalla esta en su idioma
    // (es-ES "49 €", fr-CH, de-AT, en-GB...). Mexico y cualquier otro caso: el
    // locale de siempre del idioma.
    _localeMonto() {
        const base = this._getLocale();
        const pais = (this.region && this.region.pais) || this.paisPrecios || '';
        const porIdioma = {
            es: ['ES', 'CO', 'AR', 'CL', 'PE', 'UY', 'EC', 'GT', 'CR', 'PA', 'DO', 'BO', 'PY', 'SV', 'HN', 'PR'],
            en: ['GB', 'IE', 'CA', 'AU', 'NZ', 'IN', 'SG'], pt: ['PT'], fr: ['BE', 'CH', 'LU', 'CA'],
            de: ['AT', 'CH'], it: ['CH'], nl: ['BE'], zh: ['TW', 'HK', 'SG'], ar: ['AE', 'EG', 'QA', 'KW']
        };
        if (!pais || pais === 'MX' || !(porIdioma[this.lang] || []).includes(pais)) return base;
        const cand = this.lang + '-' + pais;
        try { return Intl.NumberFormat.supportedLocalesOf([cand]).length ? cand : base; } catch (e) { return base; }
    }

    formatCurrency(amount, currency, opts = {}) {
        const locale = this._localeMonto();
        // Sin moneda explicita: la de la empresa de la sesion (MXN en Mexico).
        const curr = currency || this.getMoneda();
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

    // Precio con la moneda UNA sola vez y sin ambiguedad, con el formato del idioma:
    // "$999 MXN" y "$49 USD" (el "$" solo no dice cual), pero "49 €", "R$ 199",
    // "‏٥٥ US$" o "₹4,999" tal cual (antes salia "‏٥٥ US$ USD" en arabe).
    formatPrecioConCodigo(amount, currency, dec = 0) {
        const curr = String(currency || this.getMoneda()).toUpperCase();
        const n = parseFloat(amount);
        const v = isNaN(n) ? 0 : n;
        let partes;
        try {
            partes = new Intl.NumberFormat(this._localeMonto(), { style: 'currency', currency: curr, currencyDisplay: 'narrowSymbol',
                minimumFractionDigits: dec, maximumFractionDigits: dec }).formatToParts(v);
        } catch (e) {
            return this.formatCurrency(v, curr, { minimumFractionDigits: dec, maximumFractionDigits: dec });
        }
        const txt = partes.map(p => p.value).join('');
        const simbolo = ((partes.find(p => p.type === 'currency') || {}).value || '').trim();
        // Simbolos que comparten varias monedas: ahi si va el codigo ISO.
        const ambiguos = ['$', '¥', '￥', 'kr', 'kr.', 'Kr', 'Rs', '₨', 'R', 'C$', '元'];
        if (!simbolo || simbolo.toUpperCase().indexOf(curr) >= 0 || ambiguos.indexOf(simbolo) < 0) return txt;
        return txt + ' ' + curr;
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
