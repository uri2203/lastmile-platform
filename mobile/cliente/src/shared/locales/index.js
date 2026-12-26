/**
 * Textos de la app en los 12 idiomas. Las claves son planas
 * ("detail.startRoute"); variables con {x} y plurales con _one/_other.
 * api/tests/test_i18n_movil.py falla si a un idioma le falta una clave del
 * espanol o si repite el texto en espanol.
 */
const LOCALES = {
  es: require('./es.json'),
  en: require('./en.json'),
  pt: require('./pt.json'),
  fr: require('./fr.json'),
  de: require('./de.json'),
  zh: require('./zh.json'),
  ja: require('./ja.json'),
  ko: require('./ko.json'),
  ar: require('./ar.json'),
  hi: require('./hi.json'),
  it: require('./it.json'),
  nl: require('./nl.json'),
};

export default LOCALES;
