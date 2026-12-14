/* Translate display text while leaving underlying model identifiers and values intact. */
(() => {
  'use strict';

  function create(lang) {
    const page = window.ForecastMapPageData;
    const messages = page?.lang === lang ? page.messages : undefined;
    function lookup(key) {
      return messages && Object.hasOwn(messages, key) ? messages[key] : key;
    }

    return (message, ...values) => {
      if (typeof message === 'string') return lookup(message);
      const key = message.reduce((text, part, index) => text + '{' + (index - 1) + '}' + part);
      return lookup(key).replace(/\{(\d+)\}/g, (_, index) => values[index]);
    };
  }

  window.ForecastMapLocale = {create};
})();
