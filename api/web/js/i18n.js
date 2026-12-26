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
        // Solo el idioma activo y el espanol (el respaldo de t()): cargar los 12
        // eran 12 descargas en cada carga de pagina. setLanguage pide el resto.
        const langs = this.lang === 'es' ? ['es'] : [this.lang, 'es'];
        await Promise.all(langs.map(l => this.load(l)));
        this.applyTranslations();
        return this;
    }

    isRTL() {
        return this.rtlLanguages.includes(this.lang);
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

    t(key) {
        const keys = key.split('.');
        for (const lang of [this.lang, 'es']) {
            let val = this.translations[lang];
            for (const k of keys) {
                if (val && typeof val === 'object') val = val[k];
                else { val = null; break; }
            }
            if (val) return val;
        }
        return key;
    }

    onLanguageChange(fn) {
        this.listeners.push(fn);
    }

    applyTranslations() {
        document.querySelectorAll('[data-i18n]').forEach(el => {
            const key = el.getAttribute('data-i18n');
            const translated = this.t(key);
            if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
                el.placeholder = translated;
            } else {
                el.textContent = translated;
            }
        });
        document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
            el.placeholder = this.t(el.getAttribute('data-i18n-placeholder'));
        });
        document.querySelectorAll('[data-i18n-title]').forEach(el => {
            el.title = this.t(el.getAttribute('data-i18n-title'));
        });
        document.documentElement.lang = this.lang;
        document.documentElement.dir = this.isRTL() ? 'rtl' : 'ltr';
    }

    formatDate(date, options = {}) {
        const defaults = { year: 'numeric', month: 'short', day: 'numeric' };
        const locale = this._getLocale();
        return new Date(date).toLocaleDateString(locale, { ...defaults, ...options });
    }

    formatTime(date, options = {}) {
        const defaults = { hour: '2-digit', minute: '2-digit' };
        const locale = this._getLocale();
        return new Date(date).toLocaleTimeString(locale, { ...defaults, ...options });
    }

    formatDateTime(date) {
        return `${this.formatDate(date)} ${this.formatTime(date)}`;
    }

    formatCurrency(amount, currency) {
        const locale = this._getLocale();
        const curr = currency || this._getCurrency();
        return new Intl.NumberFormat(locale, { style: 'currency', currency: curr }).format(amount);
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
