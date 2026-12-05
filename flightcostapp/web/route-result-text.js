// Шаблоны относятся только к подписям шагов из econ.py.
// Рядом идут исходные node и ref, по которым открывается источник.
const ROUTE_STEP_LABELS = [
  [/^Топливо: (.+)$/, _t("Топливо: {1}")],
  [/^Зона (.+)$/, _t("Зона {1}")],
  [/^Полоса (.+)$/, _t("Полоса {1}")],
  [/^Условие ([^:]+): (.+)$/, _t("Условие {1}: {2}")],
  [/^Курс (\S+) для (.+)$/, _t("Курс {1} для {2}")],
  [/^Полнота начисления (.+)$/, _t("Полнота начисления {1}")],
  [/^Сбор ([^:]+): (.+)$/, _t("Сбор {1}: {2}")],
  [/^Площадь стоянки (\S+)$/, _t("Площадь стоянки {1}")],
  [/^Терминальные единицы (.+)$/, _t("Терминальные единицы {1}")],
  [/^Терминальная ставка \((.+)\)$/, _t("Терминальная ставка ({1})")],
  [/^Налёт \((.+)\)$/, _t("Налёт ({1})")],
];

function resultText(text, patterns, translateArgument) {
  if (LANG === "ru" || !text) return text;
  const translate = translateArgument || (value => _t(value, false));
  for (const [pattern, translation] of patterns) {
    const match = pattern.exec(text);
    if (match) return translation.replace(/\{(\d+)\}/g, (_, i) => translate(match[i]));
  }
  return _t(text, false);
}
