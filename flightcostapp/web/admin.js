"use strict";

const telegram = window.Telegram?.WebApp;
const initData = telegram?.initData;
const ui = {
  dashboard: document.getElementById("dashboard"),
  refresh: document.getElementById("refresh"),
  load: document.getElementById("load-state"),
  action: document.getElementById("action-state"),
  ticketAction: document.getElementById("ticket-action-state"),
  form: document.getElementById("airport-form"),
  controls: document.getElementById("airport-controls"),
  run: document.getElementById("run"),
  asOf: document.getElementById("as-of"),
  journalist: document.getElementById("journalist-toggle"),
};

const numberFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const dateFormat = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});
const shortDateFormat = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
});
const calendarDateFormat = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
});
const number = value => Number.isFinite(value) ? numberFormat.format(value) : "—";
const list = value => Array.isArray(value) ? value : [];
const publishedChargeComparisons = [
  ["DAAG", "Алжир", "LFPG", "29.11.2026", 1713.394794797351, 2352.9751917619,
    "Добавлено 1 300 DZD за вылетающего пассажира. Посадочная ставка сохранена.",
    "https://www.joradp.dz/FTP/jo-francais/2016/F2016006.pdf#page=30"],
  ["LEPA", "Пальма", "LFPG", "29.11.2026", 2888.659394, 2743.027394,
    "В ноябре скидка 20% на обслуживание пассажиров и безопасность. При запросе без месяца работают базовые ставки.",
    "https://www.aena.es/doc/detalleprensa/260801-guia-tarifas-aena-agosto-2026.pdf#page=18"],
  ["EDDB", "Берлин", "EDDM", "29.11.2026", 2662.2515, 2728.1115,
    "Добавлено 0,89 € за обслуживание маломобильных пассажиров на вылет.",
    "https://corporate.berlin-airport.de/content/dam/corporate/no-language/geschaeftspartner/entgelte/entgeltordnung-ber-alt.pdf#page=46"],
  ["EFHK", "Хельсинки", "EDDM", "01.01.2027", 3430.8165, 3475.2565,
    "С 1 января меняются пассажирская ставка, безопасность, стоянка и сопровождение. Сценарий с тремя часами на перроне.",
    "https://www.finavia.fi/sites/default/files/documents/Finavia%C2%B4s%20Pricing%20Decision%20on%202027%20Airport%20Charges_0.pdf"],
  ["OTHH", "Доха", "OMDB", "29.11.2026", 1615.859008341379, 1601.2904443487114,
    "При стоянке два часа у телетрапа новая версия учитывает бесплатное окно.",
    "https://www.aim.gov.qa/eaip/2020-09-10-AIRAC/html/eAIP/GEN-4.1-en-GB.html"],
];
const chargeViewButtons = [...document.querySelectorAll("[data-charge-view]")];
let chargeView = "published";
let chargeDraftReviews = [];
let busy = false;
let agentActive = false;
let accessExpired = false;
let statusSnapshot;
let airportEdit;
let ticketEdit;
let airportPreview;
let ticketPreview;

function date(value, format = dateFormat) {
  if (typeof value !== "string" || !value) return "";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "" : format.format(parsed);
}

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = text;
  return element;
}

function showNotice(element, text, error = false) {
  element.textContent = text;
  element.classList.toggle("is-error", error);
  element.hidden = !text;
}

function renderMetrics(id, items, groupClass = "stat") {
  const metrics = document.getElementById(id);
  const groups = items.map(([label, value, className]) => {
    const group = node("div", null, groupClass);
    group.append(node("dt", label), node("dd", value, className));
    return group;
  });
  metrics.replaceChildren(...groups);
}

function renderRows(id, entries, rowValues, empty) {
  const rows = document.getElementById(id);
  const children = entries.map(entry => {
    const [title, metadata, detail, actions] = rowValues(entry);
    const row = node("li", null, "row");
    const content = node("div");
    content.append(node("div", title, "row-main"));
    if (metadata) content.append(node("div", metadata, "row-meta"));
    if (detail) content.append(node("p", detail, "row-detail"));
    row.append(content);
    if (actions?.length) {
      const controls = node("div", null, "actions");
      controls.append(...actions);
      row.classList.add("queue-entry");
      row.append(controls);
    }
    return row;
  });
  if (!children.length) children.push(node("li", empty, "row dim"));
  rows.replaceChildren(...children);
}

function displaySummary(id, label, count) {
  document.getElementById(id).textContent =
    Number.isFinite(count) ? label + " · " + number(count) : label;
}

function chargeReviewSource(url) {
  try {
    const source = new URL(url);
    if (!["https:", "http:"].includes(source.protocol) || source.username || source.password) return null;
    const link = node("a", "Тарифный документ");
    link.href = source.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  } catch {
    return null;
  }
}

function publishedChargeRow(entry) {
  const [icao, name, counterpart, day, before, after, note, url] = entry;
  const result = node("details", null, "charge-review-entry");
  result.name = "charge-review-items";
  const heading = node("summary");
  const route = node("span", null, "charge-review-route");
  route.append(node("strong", name), node("span", icao + " → " + counterpart + " · " + day, "row-meta"));
  const delta = after - before;
  const values = node("span", null, "charge-review-values");
  values.append(node("span", number(before) + " → " + number(after) + " €"),
    node("strong", (delta > 0 ? "+" : "−") + number(Math.abs(delta)) + " €"));
  const track = node("span", null, "charge-review-track");
  track.setAttribute("aria-hidden", "true");
  const fill = node("span");
  fill.style.width = Math.max(2, Math.abs(delta) / 650 * 100) + "%";
  track.append(fill);
  values.append(track);
  heading.append(route, values);
  const body = node("div", null, "charge-review-body");
  body.append(node("p", note));
  const source = chargeReviewSource(url);
  if (source) body.append(source);
  result.append(heading, body);
  return result;
}

function draftChargeRow(row) {
  const result = node("details", null, "charge-review-entry");
  result.name = "charge-review-items";
  const heading = node("summary");
  const route = node("span", null, "charge-review-route");
  const summary = row.status === "compared" ? [
    "Новые " + number(row.added), "Сменили значение " + number(row.changed),
    row.omitted ? "Вне черновика " + number(row.omitted) : "",
  ].filter(Boolean).join(" · ") : row.status === "expired" ? "Редакция завершилась" : "Нужна проверка файла";
  route.append(node("strong", row.icao), node("span", row.date || "", "row-meta"));
  heading.append(route, node("span", summary, "charge-review-values"));
  const body = node("div", null, "charge-review-body");
  body.append(node("p", row.file, "row-meta"));
  if (row.status === "compared") {
    if (row.omitted) body.append(node("p", "Проверьте сохранение действующих ставок при подстановке файла.", "charge-review-warning"));
    if (!row.published) body.append(node("p", "Проверьте сохранение оценки оборота при импорте.", "charge-review-warning"));
    if (row.unpriced) body.append(node("p", "Статьи без цены · " + number(row.unpriced), "row-meta"));
    const rates = node("ul", null, "rows");
    for (const rate of list(row.samples)) {
      const entry = node("li", null, "row");
      entry.append(node("strong", rate.article), node("span",
        (Number.isFinite(rate.before) ? number(rate.before) + " → " : "") + number(rate.after) +
          " " + rate.currency + " · " + rate.base, "row-meta"));
      rates.append(entry);
    }
    if (rates.childElementCount) body.append(rates);
    const source = chargeReviewSource(row.source);
    if (source) body.append(source);
  }
  result.append(heading, body);
  return result;
}

function renderChargeReview() {
  const published = chargeView === "published";
  for (const button of chargeViewButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.chargeView === chargeView));
  }
  document.getElementById("charge-review-context").textContent = published
    ? "Сверка №87 и №88 от 29.11.2026 · A320, 78 т, 148 пассажиров · оба аэропорта за рейс"
    : "Сравнение ставок на дату редакции · последние черновики по 12 аэропортам";
  const rows = published ? publishedChargeComparisons.map(publishedChargeRow) : chargeDraftReviews.map(draftChargeRow);
  document.getElementById("charge-review-rows").replaceChildren(
    ...(rows.length ? rows : [node("p", "Сравнение черновиков пока отсутствует в снимке панели.", "dim")]));
}

for (const button of chargeViewButtons) {
  button.addEventListener("click", () => {
    chargeView = button.dataset.chargeView;
    renderChargeReview();
  });
}

function renderCharges(updates) {
  const recent = list(updates.recent);
  const airport = updates.airport_recent ?? recent.filter(row => row.kind === "airport");
  const navigation = updates.enroute_recent ?? recent.filter(row => row.kind === "enroute");
  const legacyTerminal = row => row.label?.endsWith(" · терминальные");
  const enroute = list(navigation).filter(row => !legacyTerminal(row));
  const terminal = updates.terminal_recent ?? [
    ...recent.filter(row => row.kind === "terminal"), ...list(navigation).filter(legacyTerminal),
  ];
  const common = recent.filter(row => !["airport", "enroute", "terminal"].includes(row.kind));
  const rowValues = row => [
    row.label || "Обновление",
    date(row.at),
    Array.isArray(row.details) ? row.details.join("\n") : row.details,
  ];
  renderMetrics("airport-metric", [["Правила аэропортовых сборов за 30 дней", number(updates.airport_rules)]]);
  renderMetrics("enroute-metric", [["Маршрутные ставки за 30 дней", number(updates.enroute_rates)]]);
  renderMetrics("terminal-metric", [["Терминальные ставки за 30 дней", number(updates.terminal_rates)]]);
  renderRows("airport-updates", list(airport), rowValues, "Свежих изменений в списке нет.");
  renderRows("enroute-updates", enroute, rowValues, "Свежих изменений в списке нет.");
  renderRows("terminal-updates", list(terminal), rowValues, "Свежих изменений в списке нет.");
  document.getElementById("common-updates").hidden = !common.length;
  renderRows("recent-updates", common, rowValues, "");
}

const chargesOutcomes = new Map([
  ["auth", ["Остановился", "Ключ OpenAI отсутствует, отклонён или не имеет доступа"]],
  ["budget", ["Остановился", "Недостаточно остатка бюджета для следующего вызова"]],
  ["budget_unavailable", ["Остановился", "Месячный бюджет не удалось проверить"]],
  ["busy", ["Ожидает запуска", "Попытка пропущена, пока шёл другой прогон агента"]],
  ["completed", ["Ожидает запуска", "Черновики переданы на проверку"]],
  ["failed_start", ["Остановился", "Не удалось запустить обработку"]],
  ["missing_cost", ["Остановился", "Полная стоимость прогона неизвестна"]],
  ["no_valid_drafts", ["Ожидает запуска", "Обработка завершилась без пригодных черновиков"]],
  ["queue_empty", ["Ожидает запуска", "В очереди не оказалось подходящих аэропортов"]],
  ["quota", ["Остановился", "Исчерпан баланс или лимит API OpenAI"]],
  ["run_error", ["Остановился", "Ошибка при обработке"]],
  ["run_timeout", ["Остановился", "Истекло время вызова модели"]],
  ["systemd_failed", ["Остановился", "Служба завершилась с ошибкой"]],
  ["systemd_timeout", ["Остановился", "Служба превысила время выполнения"]],
]);

const chargesTimerStates = new Map([
  ["inactive", "Таймер не активен"],
  ["unscheduled", "Таймер не назначил время"],
]);

function renderAirports(agent, airports, budget) {
  agentActive = agent.active === true;
  const [idleStatus, reason] = chargesOutcomes.get(agent.outcome?.reason) || ["Ожидает запуска"];
  const agentFacts = [
    ["Статус", agentActive ? "Работает" : agent.active === false ? idleStatus : "Состояние службы неизвестно",
      agentActive ? "is-active" : undefined],
  ];
  if (agent.model) agentFacts.push(["Модель", agent.model]);
  if (reason) {
    agentFacts.push(["Итог последней попытки", [reason, date(agent.outcome.at)].filter(Boolean).join(" · ")]);
  } else if (date(agent.last_finished)) {
    agentFacts.push(["Последнее завершение", date(agent.last_finished)]);
  }
  agentFacts.push(["Следующая попытка", date(agent.next) || chargesTimerStates.get(agent.timer_state) ||
    "Расписание недоступно"]);
  if (Number.isFinite(budget.spent) && Number.isFinite(budget.limit)) {
    agentFacts.push(["Учтено за месяц", number(budget.spent) + " из " + number(budget.limit) + " USD"]);
  } else if (Number.isFinite(budget.limit)) {
    agentFacts.push(["Бюджет", "Учёт недоступен · лимит " + number(budget.limit) + " USD"]);
  }
  if (Number.isFinite(budget.reserved)) agentFacts.push(["В резерве", number(budget.reserved) + " USD"]);
  if (Number.isFinite(budget.available)) agentFacts.push(["Доступно", number(budget.available) + " USD"]);
  const reconciliation = budget.reconciliation;
  if (Number.isFinite(reconciliation?.platform_usd) && Number.isFinite(reconciliation?.accounted_usd)) {
    agentFacts.push(["Сверка по API", [
      number(reconciliation.platform_usd) + " USD на платформе",
      number(reconciliation.accounted_usd) + " USD учтено",
      date(reconciliation.at),
    ].filter(Boolean).join(" · ")]);
  }
  renderMetrics("agent", agentFacts, "fact");

  const queue = list(airports.queued);
  const drafts = list(airports.drafts);
  displaySummary("queue-heading", "Очередь аэропортов", airports.total_queued ?? queue.length);
  displaySummary("drafts-heading", "Черновики агента", airports.waiting_review);
  document.getElementById("airport-acceptance-count").textContent =
    "Пакеты к приёмке · " + (Number.isFinite(airports.pending_acceptance)
      ? number(airports.pending_acceptance) : "—");
  const deferred = list(airports.deferred).map(row => typeof row === "string" ? { icao: row } : row);
  document.getElementById("deferred-section").hidden = !deferred.length;
  displaySummary("deferred-heading", "Исключённые аэропорты", airports.total_deferred ?? deferred.length);
  const queueCodes = new Set(queue.map(row => row.icao));
  const extra = list(airports.manual).filter(row => !queueCodes.has(row.icao));
  document.getElementById("extra-airport-priority").hidden = !extra.length;
  displaySummary("extra-airport-priority-heading", "Другие ручные приоритеты", extra.length);
  const queueRow = row => [
    [row.icao, row.city].filter(Boolean).join(" · "),
    [row.region, row.origin === "manual" ? "Ручной приоритет" : ""].filter(Boolean).join(" · "),
    null,
    row.origin === "manual"
      ? [queueButton("airports", row.icao, "prioritize"), queueButton("airports", row.icao, "remove")]
      : [queueButton("airports", row.icao, "prioritize"), queueButton("airports", row.icao, "defer")],
  ];
  renderRows("airport-queue", queue, queueRow, "Очередь пуста.");
  renderRows("extra-priority-airports", extra, queueRow, "");
  renderRows("airport-deferred", deferred, row => [
    [row.icao, row.city].filter(Boolean).join(" · "),
    row.region,
    null,
    [queueButton("airports", row.icao, "restore")],
  ], "Исключённых аэропортов нет.");
  renderRows("airport-drafts", drafts, row => [
    row.icao,
    [date(row.updated_at), Number.isFinite(row.rules) ? "Правил: " + number(row.rules) : ""]
      .filter(Boolean).join(" · "),
  ], airports.waiting_review === null ? "Статусы черновиков обновляются." : "Черновиков в списке нет.");
}

function renderTickets(tickets) {
  const metrics = [
    ["В плане", tickets.total],
    ["Проверено", tickets.checked],
    ["С ценами", tickets.with_prices],
    ["Наблюдений", tickets.observations],
    ["Без покрытия", tickets.unsupported],
  ];
  renderMetrics("ticket-metrics", metrics.map(([label, value]) => [label, number(value)]));
  renderRows("recent-routes", list(tickets.recent), row => [
    row.route,
    [date(row.at), Number.isFinite(row.observations) ? "Наблюдений: " + number(row.observations) : ""]
      .filter(Boolean).join(" · "),
  ], "Свежих проверок в списке нет.");
  const prioritized = new Set(list(tickets.prioritized));
  const deferred = list(tickets.deferred);
  const editable = Array.isArray(tickets.deferred) && Array.isArray(tickets.prioritized);
  document.getElementById("deferred-tickets-section").hidden = !deferred.length;
  displaySummary("deferred-tickets-heading", "Отложенные маршруты", deferred.length);
  const planned = list(tickets.planned);
  const plannedCodes = new Set(planned.map(row => row.route));
  const extra = [...prioritized].filter(route => !plannedCodes.has(route));
  document.getElementById("extra-ticket-priority").hidden = !extra.length;
  displaySummary("extra-ticket-priority-heading", "Другие приоритетные маршруты", extra.length);
  renderRows("extra-priority-routes", extra, route => [
    route, null, null, [queueButton("tickets", route, "normal")],
  ], "");
  renderRows("planned-routes", planned, row => {
    const priority = row.priority === true || prioritized.has(row.route);
    const controls = editable ? [
      queueButton("tickets", row.route, priority ? "normal" : "prioritize"),
      queueButton("tickets", row.route, "defer"),
    ] : [];
    const metadata = [row.region, priority ? "Приоритетный" : "", row.ready === false ? "Ждёт повторной проверки" : ""];
    return [row.route, metadata.filter(Boolean).join(" · "), null, controls];
  }, "Запланированных маршрутов в списке нет.");
  renderRows("deferred-routes", deferred, route => [
    route, null, null, [queueButton("tickets", route, "restore")],
  ], "Отложенных маршрутов нет.");
}

const overviewRows = [...document.querySelectorAll(".overview-row")];
const overviewUnits = { airports: "правил", enroute: "ставок", terminal: "ставок", tickets: "наблюдений" };

function overviewCell(row, field, primary, secondary) {
  const cell = row.querySelector('[data-field="' + field + '"]');
  cell.replaceChildren(node("div", primary || "—", "overview-primary overview-" + field));
  if (secondary) cell.append(node("div", secondary, "overview-secondary"));
}

function renderOverview(status) {
  for (const row of overviewRows) {
    const key = row.dataset.work;
    const work = status.work?.[key];
    const total = work?.total ?? (key === "tickets" ? status.tickets?.observations : null);
    overviewCell(row, "total", number(total), Number.isFinite(total) ? overviewUnits[key] : "");
    const last = work?.last;
    const lastAt = date(last?.at, shortDateFormat);
    const lastLabel = [
      last?.kind === "collection" ? "Собрано" : "",
      last?.label,
      Number.isFinite(last?.count) ? number(last.count) : "",
    ].filter(Boolean).join(" · ");
    overviewCell(row, "last", lastAt, lastLabel);

    const airport = list(status.airports?.queued)[0];
    const route = list(status.tickets?.planned)[0];
    const next = key === "airports" ? airport?.icao : key === "tickets" ? route?.route : null;
    const when = key === "tickets" && route?.due_at && route.due_at > (work?.next_at || "")
      ? route.due_at : work?.next_at;
    const nextAt = date(when, shortDateFormat);
    overviewCell(row, "next", next || nextAt, next ? nextAt : "");
    if (key === "enroute" || key === "terminal") {
      const schedule = date(work?.next_at);
      document.getElementById(key + "-schedule").textContent = schedule
        ? "Следующая проверка источников · " + schedule
        : "Время следующей проверки источников неизвестно.";
    }
  }
}

for (const row of overviewRows) {
  const button = row.querySelector(".overview-toggle");
  const detail = document.getElementById(button.getAttribute("aria-controls"));
  row.addEventListener("click", event => {
    if (!button.contains(event.target)) button.focus();
    detail.hidden = !detail.hidden;
    button.setAttribute("aria-expanded", String(!detail.hidden));
  });
}

const collectorStates = new Map([
  ["ready", "Готов к запуску"],
  ["running", "Работает"],
  ["paused", "Остановлен"],
  ["failed", "Сбой"],
  ["complete", "Сбор завершён"],
  ["unavailable", "Статус недоступен"],
]);

const collectorReasons = new Map([
  ["queue_unavailable", "Очередь пока недоступна"],
  ["state_unavailable", "Состояние последнего прогона недоступно"],
  ["budget", "Недостаточно средств для следующего пакета"],
  ["budget_unavailable", "Учёт расходов недоступен"],
  ["time_limit", "Истекло время прогона"],
  ["auth", "Сервису не удалось подтвердить доступ к API"],
  ["quota", "Достигнут лимит API"],
  ["missing_cost", "Учёт стоимости последнего пакета недоступен"],
  ["provider", "Исполнитель остановил обработку"],
  ["failed_run", "Служба завершилась с ошибкой"],
  ["invalid_drafts", "Часть черновиков не прошла проверку формата"],
  ["interrupted", "Предыдущий прогон был прерван"],
]);

const collectorBatchLabels = new Map([
  ["airlines-local-registry", "Авиакомпании из справочника"],
  ["airlines-asia-calendar", "Азиатские авиакомпании с календарным годом"],
  ["airlines-asia-other", "Другие авиакомпании Азии"],
  ["airlines-middle-east", "Авиакомпании Ближнего Востока"],
  ["airlines-africa", "Авиакомпании Африки"],
  ["airlines-europe-standalone", "Европейские авиакомпании с отдельной отчётностью"],
  ["manufacturers-commercial-finance", "Финансы производителей"],
  ["manufacturers-new", "Новые производители"],
  ["lessors-fleet-leading", "Парк крупных лизингодателей"],
  ["lessors-diversify", "Другие лизингодатели"],
  ["mro-focused", "Специализированные организации ТОиР"],
  ["mro-mixed-segments", "Смешанные сегменты ТОиР"],
]);

function collectorCount(value) {
  return Number.isInteger(value) && value >= 0 ? number(value) : "—";
}

function renderArenaCollector(collector) {
  const panel = document.getElementById("arena-collector-panel");
  const available = collector !== null && typeof collector === "object" && collectorStates.has(collector.status);
  panel.hidden = !available;
  if (!available) return;

  const status = document.getElementById("arena-collector-status");
  status.textContent = collectorStates.get(collector.status);
  status.classList.toggle("is-active", collector.status === "running");
  const facts = [];
  if (collector.current && typeof collector.current.id === "string") {
    const label = collectorBatchLabels.get(collector.current.id) || collector.current.id;
    facts.push(["Текущий пакет", label]);
  }
  const reason = collectorReasons.get(collector.reason);
  if (reason) facts.push(["Причина", reason]);
  const updated = date(collector.updated_at);
  if (updated) facts.push(["Последнее изменение", updated]);
  const queueDate = date(collector.queue_date, calendarDateFormat);
  if (queueDate) facts.push(["Дата очереди", queueDate]);
  const next = date(collector.next);
  if (next) facts.push(["Следующий запуск", next]);
  const factsList = document.getElementById("arena-collector-facts");
  factsList.hidden = !facts.length;
  renderMetrics("arena-collector-facts", facts, "fact");

  const counts = document.getElementById("arena-collector-counts");
  counts.replaceChildren(...[
    ["total", "Всего"],
    ["pending", "Ожидают"],
    ["running", "В работе"],
    ["finished", "Черновики готовы"],
    ["failed", "С ошибками"],
  ].map(([key, label]) => {
    const row = node("tr");
    const heading = node("th", label);
    heading.scope = "row";
    row.append(heading, node("td", collectorCount(collector.batches?.[key])),
      node("td", collectorCount(collector.organizations?.[key])));
    return row;
  }));
}

function renderJournalist(state) {
  const available = typeof state?.paused === "boolean";
  document.getElementById("journalist-panel").hidden = !available;
  if (!available) return;
  ui.journalist.textContent = state.paused ? "Возобновить подготовку" : "Приостановить подготовку";
  document.getElementById("journalist-status").textContent = state.paused
    ? "Подготовка на паузе. Присланные статьи можно согласовывать."
    : "Подготовка включена. Бюджет журналиста — до 30 USD в месяц.";
}

function renderStatus(status) {
  const sameSnapshot = statusSnapshot && status.as_of === statusSnapshot.as_of;
  statusSnapshot = status;
  if (!sameSnapshot) {
    airportPreview = list(status.airports?.queued);
    ticketPreview = list(status.tickets?.planned);
    airportEdit = undefined;
    ticketEdit = undefined;
  }
  if (airportEdit) updateAirportQueue(airportEdit);
  if (ticketEdit) updateTicketQueue(ticketEdit);
  renderOverview(status);
  renderCharges(status.updates || {});
  chargeDraftReviews = list(status.charge_review);
  renderChargeReview();
  renderAirports(status.agent || {}, status.airports || {}, status.budget || {});
  renderTickets(status.tickets || {});
  renderArenaCollector(status.arena_collector);
  renderJournalist(status.journalist);
  const asOf = date(status.as_of);
  ui.asOf.textContent = asOf ? "Данные на " + asOf : "";
  ui.asOf.hidden = !asOf;
  ui.dashboard.hidden = false;
}

const actionsByQueue = {
  airports: {
    prioritize: ["В начало", "в начале очереди"],
    remove: ["Снять приоритет", "без ручного приоритета"],
    defer: ["Исключить", "исключён из автоматической очереди"],
    restore: ["Вернуть в очередь", "возвращён в автоматическую очередь"],
  },
  tickets: {
    prioritize: ["Сделать приоритетным", "получил приоритет"],
    normal: ["Снять приоритет", "без ручного приоритета"],
    defer: ["Отложить", "отложен"],
    restore: ["Вернуть в очередь", "возвращён в очередь"],
  },
};

function queueButton(queue, code, action) {
  const [label, success] = actionsByQueue[queue][action];
  const button = node("button", label);
  button.type = "button";
  button.disabled = busy || accessExpired;
  button.dataset.queueAction = action;
  button.dataset.queueCode = code;
  button.setAttribute("aria-label", label + " · " + code);
  button.addEventListener("click", async () => {
    const section = button.closest(".detail-row");
    const airport = queue === "airports";
    const body = airport ? { icao: code, action } : { route: code, action };
    await runAction(queue + "/edit", body, "Обновляем очередь…",
      result => result.changed === false ? code + " · очередь уже обновлена." : code + " · " + success + ".",
      airport ? applyAirportEdit : applyTicketEdit, airport ? ui.action : ui.ticketAction);
    if (accessExpired || document.activeElement !== document.body) return;
    const replacement = [...section.querySelectorAll("[data-queue-code]")]
      .find(element => element.dataset.queueCode === code && element.offsetWidth);
    (replacement || section.previousElementSibling.querySelector("button")).focus();
  });
  return button;
}

function updateAirportQueue(result) {
  const airports = statusSnapshot.airports;
  const cached = new Map([...airportPreview, ...list(airports.deferred)].map(row => [row.icao, row]));
  const manual = result.manual.map(row => ({
    ...cached.get(row.icao), ...row, city: row.city || cached.get(row.icao)?.city, origin: "manual",
  }));
  const manualCodes = new Set(manual.map(row => row.icao));
  const deferredCodes = new Set(result.deferred);
  const automatic = airportPreview.filter(row => row.origin !== "manual"
    && !manualCodes.has(row.icao) && !deferredCodes.has(row.icao));
  airports.queued = [...manual, ...automatic].slice(0, 20);
  airports.manual = manual;
  airports.deferred = result.deferred.map(icao => cached.get(icao) || { icao });
  airports.total_deferred = airports.deferred.length;
}

function applyAirportEdit(result) {
  if (!Array.isArray(result.manual) || !Array.isArray(result.deferred) || !statusSnapshot) return;
  airportEdit = result;
  updateAirportQueue(result);
  renderOverview(statusSnapshot);
  renderAirports(statusSnapshot.agent || {}, statusSnapshot.airports, statusSnapshot.budget || {});
}

function updateTicketQueue(result) {
  const tickets = statusSnapshot.tickets;
  const deferred = new Set(result.deferred);
  const priorities = new Map(result.prioritized.map((route, index) => [route, index]));
  const planned = ticketPreview.filter(row => !deferred.has(row.route))
    .map(row => ({ ...row, priority: priorities.has(row.route) }));
  const priorityReady = row => row.priority && row.ready !== false;
  const first = planned.filter(priorityReady).sort((a, b) => priorities.get(a.route) - priorities.get(b.route));
  tickets.planned = [...first, ...planned.filter(row => !priorityReady(row))];
  tickets.deferred = result.deferred;
  tickets.prioritized = result.prioritized;
}

function applyTicketEdit(result) {
  if (!Array.isArray(result.prioritized) || !Array.isArray(result.deferred) || !statusSnapshot) return;
  ticketEdit = result;
  updateTicketQueue(result);
  renderOverview(statusSnapshot);
  renderTickets(statusSnapshot.tickets);
}

async function request(path, body) {
  const headers = { Accept: "application/json", Authorization: "tma " + initData };
  const options = { headers, cache: "no-store", credentials: "omit", redirect: "error" };
  if (body !== undefined) {
    options.method = "POST";
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/bot-admin/api/" + path, options);
  if (!response.ok) {
    const failure = await response.json().catch(() => ({}));
    const error = new Error("Request failed");
    error.status = response.status;
    error.publicMessage = typeof failure?.error === "string" ? failure.error : "";
    throw error;
  }
  return response.status === 204 ? {} : response.json();
}

function authFailed(error) {
  if (error.status !== 401 && error.status !== 403) return false;
  accessExpired = true;
  ui.dashboard.hidden = true;
  ui.refresh.hidden = true;
  ui.asOf.hidden = true;
  showNotice(ui.load, "Доступ не подтверждён. Закройте панель и снова откройте её из бота FlightCost.", true);
  return true;
}

function setBusy(value) {
  busy = value;
  ui.refresh.disabled = busy || accessExpired;
  ui.controls.disabled = busy || accessExpired;
  ui.run.disabled = busy || agentActive || accessExpired;
  ui.journalist.disabled = busy || accessExpired;
  for (const button of ui.dashboard.querySelectorAll("[data-queue-action]")) {
    button.disabled = busy || accessExpired;
  }
  ui.dashboard.setAttribute("aria-busy", String(busy));
}

async function refreshStatus() {
  showNotice(ui.load, ui.dashboard.hidden ? "Загружаем данные…" : "");
  try {
    const status = await request("status");
    if (!status || typeof status !== "object" || !status.updates || !status.airports || !status.tickets) {
      throw new Error("Invalid status response");
    }
    renderStatus(status);
    showNotice(ui.load, "");
  } catch (error) {
    if (authFailed(error)) return;
    const text = ui.dashboard.hidden
      ? "Не удалось загрузить данные. Нажмите «Обновить», чтобы повторить."
      : "Не удалось обновить данные. Ниже показано предыдущее состояние.";
    showNotice(ui.load, text, true);
  }
}

async function refresh() {
  if (busy || accessExpired) return;
  setBusy(true);
  try {
    await refreshStatus();
  } finally {
    setBusy(false);
  }
}

async function runAction(path, body, pending, success, onSuccess, notice = ui.action) {
  if (busy || accessExpired || ui.dashboard.hidden) return;
  setBusy(true);
  showNotice(notice, pending);
  try {
    const result = await request(path, body);
    if (onSuccess) onSuccess(result);
    showNotice(notice, success(result));
    if (!onSuccess) await refreshStatus();
  } catch (error) {
    if (authFailed(error)) return;
    const conflict = path === "airports" ? "Аэропорт уже в очереди."
      : path === "run" ? "Агент уже запущен." : "Очередь изменилась. Проверьте её перед повтором.";
    const failure = path === "run"
      ? "Не удалось подтвердить запуск. Проверьте статус агента перед повтором."
      : "Не удалось обновить очередь. Проверьте её перед повтором.";
    showNotice(notice, error.publicMessage || (error.status === 409 ? conflict : failure), true);
    await refreshStatus();
  } finally {
    setBusy(false);
  }
}

if (initData) {
  telegram.ready();
  telegram.expand();
  ui.refresh.hidden = false;
  ui.refresh.addEventListener("click", refresh);
  ui.journalist.addEventListener("click", () => {
    if (!statusSnapshot?.journalist) return;
    runAction("journalist", {paused: !statusSnapshot.journalist.paused}, "Сохраняем…",
      result => result.paused ? "Новые задания приостановлены." : "Подготовка возобновлена.",
      result => {
        statusSnapshot.journalist = result;
        renderJournalist(result);
      }, document.getElementById("journalist-notice"));
  });
  ui.form.addEventListener("submit", event => {
    event.preventDefault();
    const icao = ui.form.elements.icao.value.trim().toUpperCase();
    const city = ui.form.elements.city.value.trim();
    if (!/^[A-Z]{4}$/.test(icao)) return;
    runAction("airports", { icao, city }, "Добавляем аэропорт…",
      result => result.already_queued ? icao + " уже в очереди." : icao + " добавлен в очередь.",
      result => {
        applyAirportEdit(result);
        ui.form.reset();
      });
  });
  ui.run.addEventListener("click", () => {
    if (agentActive) return;
    runAction("run", {}, "Отправляем запрос на запуск…",
      () => "Запрос на запуск принят.");
  });
  refresh();
} else {
  showNotice(ui.load, "Откройте эту панель из бота FlightCost в Telegram.", true);
}
