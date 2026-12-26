// The picker keeps its own draft. Only an explicit copy updates the editor.
const networkPicker = (() => {
  const panel = $("#np"), edit = $("#np-edit"), openButton = $("#np-open");
  const modes = {base:_t("Из базы"), fleet:_t("Под парк"), type:_t("Тип ВС")};
  const titles = {base:_t("Сеть из базы"), fleet:_t("Сеть под парк"), type:_t("Тип ВС для сети")};
  const headings = {base:_t("Подбираем парк, линии и частоты"), fleet:_t("Подбираем линии и частоты"),
    type:_t("Сохраняем линии и частоты")};
  const marketModes = [
    ["all",_t("Все доступные данные")],
    ["observed",_t("Наблюдаемый рынок")],
    ["strict",_t("Строгий отбор")]
  ];
  const marketNotes = {
    all:_t("Допускаем расчётные оценки спроса и тарифов."),
    observed:_t("Нужны данные о пассажиропотоке между аэропортами и цены в обе стороны или средний оплаченный тариф DB1C. Подойдут вторичные сводки потока. Пропуски в частотах дополняем историей, если она есть."),
    strict:_t("Нужны подтверждённый пассажиропоток, цены и наблюдения частот конкурентов в обе стороны.")
  };
  const names = {service:_t("С наименьшим убытком"), best:_t("Лучший вариант"), one:_t("До одной новой линии"),
    existing:_t("Без новых линий"), original:_t("Исходный план")};
  const demandLabel = _t("Итог за год с учётом спроса");
  const types = () => ACS.filter(t => t.usable && !t.icao.includes(","));
  const aircraft = ac => types().find(t => t.icao === ac);
  const number = x => fUpTo1(x);
  const money = x => (x > 0.05 ? "+" : "") + number(M(x) / 1000);
  const unit = () => _t("тыс.") + " " + CUR.code;
  const tone = x => x < 0 ? "negative" : x > 0 ? "positive" : "";
  const fleet = row => row.n + " × " + esc(acShort(row.ac));
  const destination = key => key.split("-").find(code => code !== S.base);
  const pair = key => S.base + "-" + destination(key);
  const btn = (act, text, cls="np-link") => `<button type="button" class="${cls}" data-np="${act}">${text}</button>`;
  let active = false, S, source, sourceKey, inputs, answer, preview, busy, error;
  const elapsedDigits = new Intl.NumberFormat(LOCALE,{minimumIntegerDigits:2,useGrouping:false});
  const rankings = {
    result:_t("Итог за год"), downside:_t("При снижении числа пассажиров на 10%"), fleet:_t("Бортов")
  };
  const reasons = {
    fare:_t("Недостаточно данных о тарифах"),
    boundaries:_t("Нет границ для расчёта облёта"),
    rights:_t("Ограничения прав на перевозку"), airspace:_t("Ограничения воздушного пространства"),
    range:_t("Ограничения дальности или вместимости"), error:_t("Ошибка расчёта"),
    data:_t("Недостаточно данных"), estimate:_t("Оценочные данные"),
    capacity:_t("Мало кресел"), fleet:_t("Нет ставки лизинга или ТОиР"), hours:_t("Не хватает налёта"), loss:_t("Нет рейсов с положительным вкладом")
  };
  const baseNotices = [
    noticePattern("Расчёт недоступен. Запустите подбор ещё раз."),
    noticePattern("Слишком много расчётов. Повторите через минуту."),
    noticePattern("Очередь расчётов занята."),
    noticePattern("Не удалось завершить подбор сети."),
    noticePattern("Неизвестный базовый аэропорт"),
    noticePattern("Проверьте выбранные типы ВС"),
    noticePattern("Недоступное рабочее место"),
    noticePattern("Проверьте заданные цены, потоки и ставки"),
    noticePattern("Для этой базы нет направлений с данными"),
    noticePattern("Данные обновились. Повторите расчёт.")
  ];
  let index = 0, expanded = false, choosingBase = false;
  const mapTools = $("#np-map");
  mapTools.addEventListener("click", e=>{
    const button=e.target.closest("[data-map]");
    if (!button || baseRun) return;
    choosingBase=button.dataset.map==="base";
    renderMapTools();
  });
  const previous = new Map();
  let baseRun, baseResult, baseCancelled = false, rank = "result", rankType = "best";
  const allowed = code => /^[A-Z0-9]{3,4}$/.test(code);
  const lockIcon = locked => `<svg width="15" height="16" viewBox="0 0 16 17" fill="none" stroke="currentColor"
    stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><rect x="2.5" y="7.5" width="11" height="8" rx="1.5"/>
    <path d="M5 7V5a3 3 0 0 1 6 0${locked?'v2':''}M8 11v1.5"/></svg>`;
  edit.textContent = _t("Редактор");
  openButton.textContent = _t("Подбор");
  $("#nplan-copy").textContent = _t("Копия");
  $("#nplan-copy").onclick = () => netUsePlan("copy");
  edit.onclick = () => close();
  openButton.onclick = () => { if (!active) open(S?.mode || "fleet"); };

  function editor() {
    const input=$("#nplan-base");
    input.disabled=!NET.airports.length;
    const label=NET.base?airportLabel(netApt(NET.base),NET.base):"";
    if (input.defaultValue!==label || input!==document.activeElement) {
      input.defaultValue=input.value=label;
      input.title=label;
      markClear(input);
    }
    for (const button of document.querySelectorAll("#nplan-topology button"))
      button.setAttribute("aria-pressed",String((button.dataset.topology==="base")===NET.hubOnly));
    $("#nplan-copy").hidden = NET.plan !== "copy" && !netPlanDrafts.has("copy");
    const holder = $("#np-copy");
    holder.hidden = !NET.pickDemand;
    if (NET.pickDemand) {
      const cap = NET.pickDemand.unlimited ? "" : `${_t("до")} ${number(NET.pickDemand.pax)} ${_t("пасс./рейс")} · `;
      holder.innerHTML = `<span>${_t("Спрос по линиям")} · ${cap}${_t("доля до")} ${number(NET.pickDemand.share)}% · ${_t("загрузка до")} ${netLoadText(netLoadFactor())}</span>
        ${btn("uniform",_t("Задать общую загрузку"))}`;
      holder.querySelector("button").onclick = () => { NET.pickDemand = null; netPlanEdit(); netRun(); };
    }
  }
  function toggle(on) {
    active = on;
    panel.hidden = !on;
    mapTools.hidden = !on;
    document.body.classList.toggle("picking",on);
    edit.setAttribute("aria-pressed",String(!on));
    openButton.setAttribute("aria-pressed",String(on));
  }
  function close() {
    detachBaseRun();
    preview = null;
    toggle(false);
    if (NET.on) { netRender(); netFit(); drawGlobe(); }
  }
  function seed(mode) {
    const st = structuredClone(netState());
    delete st.saved_at;
    const key = JSON.stringify([st,NET.plan,netParams().get("set"),NET.dirty]);
    if (sourceKey !== key) {
      sourceKey = key;
      source = st;
      inputs = netParams();
      const ac = st.ac, base = st.base || "FRA";
      const pool = [...new Set([ac,...(st.types||[]),"A320","A319","B738","A20N"])].filter(aircraft);
      const seats = Number(inputs.get("seats")) || (!NET.dirty && NET.res?.pairs?.find(p=>p.legs?.length)?.legs[0].seats)
        || aircraft(ac)?.seats || 180;
      const reserve = st.pick_demand?.reserve ?? networkDefaults.reserve;
      const hours = st.util ? Math.round(st.util*12/(st.pick_demand ? 1-reserve/100 : 1)) : networkDefaults.hours;
      S = {mode,base,ac,n:st.fleet || 2,max:Math.max(3,st.fleet || 1),hours,
        reserve,share:st.pick_demand?.share ?? 15,lf:st.pick_demand ? Math.round(st.lf*100) : 90,
        pax:(!st.pick_demand?.unlimited && st.pick_demand?.pax) || Math.max(1,Math.round(seats*st.lf)),
        min:3,maxFreq:14,conv:st.fare_conv || null,mult:st.fare_mult ?? 1,
        basePax:null,model:false,fresh:false,allTypes:true,baseTypes:pool.length?[pool[0]]:[],
        marketMode:{base:{evidence:"all",noFormulaFares:false},fleet:{evidence:"all",noFormulaFares:false}},
        types:pool.slice(0,4),allCandidates:true,locks:{},initial:{},drafts:new Map()};
      // Keep user-entered fleet and schedule assumptions apart from a new base search.
      S.editorInputs=false;
      S.profiles={
        clean:{...networkDefaults,share:15,lf:90,conv:null,mult:1,basePax:null},
        editor:{hours,reserve,share:S.share,lf:Math.round(st.lf*100),conv:S.conv,mult:S.mult,
          basePax:st.pick_demand&&!st.pick_demand.unlimited?st.pick_demand.pax:null}
      };
      S.max=3;
      S.baseTypes=[aircraft("A320")?"A320":pool[0]].filter(Boolean);
      previous.clear();
      S.original = {}; S.auto = [];
      S.nonHub = false;
      for (const k of netPlanPairs()) {
        if (netFrequencyOff(k)) continue;
        if (!k.split("-").includes(base)) { S.nonHub = true; continue; }
        const calculated = !NET.dirty && NET.res?.network?.pairs.find(p=>p.key===k || p.key===netReversePair(k));
        const freq = Number(netFrequency(k)) || calculated?.freq_week;
        if (freq>0) S.original[pair(k)] = freq;
        else S.auto.push(pair(k));
      }
      S.locks = Object.fromEntries(Object.keys(S.original).map(k=>[k,true]));
    }
    selectMode(mode);
  }
  const useEditor = () => S.mode!=="base" || S.editorInputs;
  const conversionMode = cv => cv==null?"auto":cv===1.25?"fixed":"custom";
  function selectMode(mode) {
    S.mode=mode;
    const profile=useEditor()?"editor":"clean";
    if (profile!==S.profile) {
      if (S.profile) {
        const old=S.profiles[S.profile];
        for (const k of Object.keys(old)) old[k]=S[k];
        old.convMode=S.convMode;
      }
      S.profile=profile;
      const next=S.profiles[profile];
      Object.assign(S,next);
      S.convMode=next.convMode || conversionMode(next.conv);
    }
    choosingBase=mode==="base";
    if (mode!=="base" && !S.drafts.has(S.base)) {
      const current=S.base===source.base;
      const routes=current?{...S.original}:{};
      S.drafts.set(S.base,{routes,locks:current?{...S.locks}:{},auto:current?[...S.auto]:[]});
    }
    const draft=mode==="base"?null:S.drafts.get(S.base);
    if (mode==="type" && draft.auto.length) {
      for (const key of draft.auto) draft.routes[key] ??= S.min;
      draft.auto=[];
      draft.suggested=true;
    }
    S.initial=draft?.routes || {};
    S.held=draft?.locks || {};
  }
  function open(mode, evidence) {
    drawerClose();
    seed(mode);
    if (mode==="fleet" && marketModes.some(([key])=>key===evidence)) {
      S.marketMode.fleet.evidence=evidence;
    }
    toggle(true);
    refresh();
  }
  function publish() {
    const row = answer?.rows[index];
    if (!row?.lines.length || row.why || busy) return;
    const same = useEditor() && row.ac === source.ac;
    const st = {...(useEditor()?source:{}),fare_conv:S.conv,fare_mult:S.mult,airports:[S.base,...row.lines.map(l=>l.k)],base:S.base,
      hub_only:true,ac:row.ac,fleet:row.n,util:S.hours*(1-S.reserve/100)/12,
      lf:S.lf/100,pick_demand:{pax:paxLimit(),
        share:S.share,reserve:S.reserve,hours:S.hours,unlimited:S.mode!=="type" && S.basePax===null},
      freqs:{...row.F},types:[row.ac],tset:{},mode:"fleet"};
    if (!same) Object.assign(st,{layout:"*",seats:null,lease_eur:null,lease_observation:null,maint_fh_eur:null,maint_fc_eur:null});
    netPlanDrafts.set("copy",{state:st,forecast:null});
    close();
    if (NET.plan==="copy") netApply(st,{plan:"copy"});
    else { netUsePlan("copy"); netRun(); }
    $("#nplan").scrollIntoView({block:"start"});
  }

  const paxLimit = () => S.mode==="type" ? S.pax : S.basePax ?? 1000;
  const marketMode = () => S.marketMode[S.mode];
  function scenarioParams() {
    // Whitelist the neutral context. No example fares, layouts or rates leak into the report either.
    const p=useEditor()?new URLSearchParams(inputs):new URLSearchParams({
      airports:S.base,ac:aircraft("A320")?"A320":S.baseTypes[0]||types()[0].icao,operator:"*",period:"year"
    });
    p.set("fare_conv",S.conv??"");
    p.set("fare_mult",S.mult);
    p.set("lf",S.lf/100);
    return p;
  }
  function baseParams() {
    const p = scenarioParams();
    const fleet=S.mode==="fleet", type=S.mode==="type";
    p.set("base",S.base);
    p.set("hub_only","1");
    if (S.base!==source.base) p.set("airports",S.base);
    const locks=fleet?Object.keys(S.initial).filter(k=>S.held[k]):[];
    const types=fleet?[S.ac]:type?(S.allCandidates?[]:S.types):(S.allTypes?[]:S.baseTypes);
    const market = marketMode();
    const all = market?.evidence==="all";
    p.set("config",JSON.stringify({mode:S.mode,base:S.base,ac:p.get("ac"),max:fleet?S.n:S.max,
      hours:S.hours,reserve:S.reserve,share:S.share,lf:S.lf,pax:paxLimit(),
      min:type?1:S.min,maxFreq:type?35:S.maxFreq,estimated:true,
      model:S.mode==="base"&&all&&S.model,fresh:S.fresh,conv:S.conv,mult:S.mult,
      ...(market?{evidence:market.evidence}:{}),
      noFormulaFares:all&&market.noFormulaFares,types,initial:S.initial,locks}));
    return p;
  }
  const baseJob = fields => fetchNetwork("/api/netpick",new URLSearchParams({hub_only:"1",...fields}));
  function cancelJob(run) {
    return run.cancellation ??= baseJob({job:run.id,cancel:"1"}).then(async response=>{
      if (!response.ok) throw Error();
      const status = await response.json();
      if (status.error) throw Error();
      return status;
    }).catch(error=>{ run.cancellation = null; throw error; });
  }
  function detachBaseRun() {
    const run = baseRun;
    if (!run) return;
    baseRun = null;
    clearInterval(run.timer);
    if (run.id) void cancelJob(run).catch(()=>{});
  }
  function prepareBase(keepSettings,fit=true) {
    baseResult=previous.get(S.mode);
    answer = baseResult?.key===baseParams().toString() ? baseResult.answer : null;
    error = ""; busy = ""; baseCancelled = false;
    index = answer ? bestIndex(answer.rows) : 0;
    expanded = false; rank = "result"; rankType = "best";
    if (keepSettings) {
      panel.querySelector("[data-section=setup] > summary").textContent = settingsSummary();
      if (S.mode==="type") panel.querySelector("[data-total-freq]").textContent=totalFrequency();
    }
    paint(keepSettings);
    mapResult(fit);
  }
  const eligible = row => Boolean(row && !row.why && row.lines?.length);
  function bestIndex(rows) {
    return S.mode==="fleet"?0:Math.max(0,rows.findIndex(eligible));
  }
  async function runBase() {
    if (baseRun) return;
    const custom=panel.querySelector('[data-key="conv"]');
    if (custom && !custom.reportValidity()) return;
    if (S.mode==="type" && !Object.keys(S.initial).length) {
      const dest=$("#np-dest");
      dest.setCustomValidity(_t("Добавьте хотя бы одну линию и задайте частоту."));
      dest.reportValidity();return;
    }
    if ((S.mode!=="type"&&S.maxFreq<S.min) || (S.mode==="base"&&!S.allTypes&&!S.baseTypes.length) ||
        (S.mode==="type"&&!S.allCandidates&&!S.types.length)) {
      error = S.maxFreq<S.min ? _t("Максимальная частота меньше минимальной.") : _t("Выберите хотя бы один тип ВС.");
      paint();
      return;
    }
    const p = baseParams(), key = p.toString();
    const run = {id:"",started:performance.now(),progress:{}};
    baseRun = run;
    answer = null; baseCancelled = false; busy = _t("Проверяем направления…"); error = "";
    index = 0; expanded = false; rank = "result"; rankType = "best";
    paint();
    mapResult();
    run.timer = setInterval(updateBaseTime,1000);
    try {
      let response = await fetchNetwork("/api/netpick",p);
      while (true) {
        let next = await response.json();
        run.id = next.job || run.id;
        if (baseRun!==run) {
          if (run.id && next.pending) void cancelJob(run).catch(()=>{});
          return;
        }
        if (!response.ok || next.error) throw Error(next.error || _t("Сервер не ответил"));
        if (next.pending && run.cancelRequested) {
          try { next = await cancelJob(run); }
          catch (_) { run.cancelRequested = false; run.cancelError = true; }
          if (baseRun!==run) return;
        }
        run.progress = next.progress || run.progress;
        if (next.cancelled) { baseCancelled = true; break; }
        if (!next.pending) {
          const codes = (next.airports || []).map(a=>a.icao || a.key).filter(allowed);
          await loadNetworkAirports(codes);
          if (baseRun!==run) return;
          answer = next;
          answer.original = next.rows.find(r=>r.kind==="original");
          answer.unlocked = next.rows.find(r=>r.kind==="unlocked");
          index = bestIndex(answer.rows);
          baseResult = {key,answer,job:run.id,progress:{...run.progress,elapsed:run.progress.elapsed ?? elapsedBase(run)}};
          previous.set(S.mode,baseResult);
          break;
        }
        paint();
        await new Promise(resolve=>setTimeout(resolve,700));
        if (baseRun!==run) return;
        response = await baseJob({job:run.id});
      }
    } catch (e) {
      if (baseRun!==run) return;
      if (run.id) void cancelJob(run).catch(()=>{});
      error = e instanceof SyntaxError || e instanceof TypeError ? _t("Сервер не ответил") : e.message || _t("Сервер не ответил");
    } finally {
      clearInterval(run.timer);
      if (baseRun===run) {
        baseRun = null; busy = "";
        paint();
        mapResult();
      }
    }
  }
  function elapsedBase(run) {
    return Math.max(run.progress.elapsed ?? 0,(performance.now()-run.started)/1000);
  }
  function duration(seconds) {
    const s = Math.max(0,Math.floor(seconds));
    const mm = elapsedDigits.format(Math.floor(s/60) % 60), ss = elapsedDigits.format(s % 60);
    return s>=3600 ? `${elapsedDigits.format(Math.floor(s/3600))}:${mm}:${ss}` : `${mm}:${ss}`;
  }
  function updateBaseTime() {
    const timer = panel.querySelector(".np-elapsed");
    if (baseRun && timer) timer.textContent = _t("Прошло {1}").replace("{1}",duration(elapsedBase(baseRun)));
  }
  async function exportBase(button) {
    const result = baseResult, selected = index;
    if (!result?.job || answer!==result.answer || (answer.rows.length && !eligible(answer.rows[selected]))) return;
    const base = S.base;
    button.disabled = true;
    const qs = new URLSearchParams({job:result.job,index:String(selected),lang:LANG});
    try {
      const response = await pageFetch("/api/netpick.xlsx?"+qs);
      if (!response.ok) throw Error();
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `flightcost-${base}-${result.answer.rows[selected]?.ac || "search"}-${result.answer.rows[selected]?.kind || "base"}.xlsx`;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),2000);
    } catch (_) {
      if (button.isConnected) panel.querySelector(".np-export-error").textContent = _t("Не удалось выгрузить Excel.");
    } finally { button.disabled = false; }
  }

  function refresh(keepSettings=false,fit=true) {
    detachBaseRun();
    prepareBase(keepSettings,fit);
  }
  function draftSchedule() {
    if (S.mode==="base") return "";
    const draft=S.drafts.get(S.base);
    const fleet=S.mode==="fleet";
    const rows=Object.entries(S.initial).map(([key,f])=>{
      const k=destination(key), locked=!!S.held[key];
      const label=netApt(k)?.tr?.[LANG] || netApt(k)?.name || "";
      return `<div class="np-draft-row">
        <b>${esc(k)}</b><span title="${escA(label)}">${esc(label)}</span>
        <input type="number" min="1" max="99999" step="1" data-freq="${escA(key)}" value="${f}" aria-label="${escA(key+" · "+_t("Об./нед."))}">
        ${fleet?`<button type="button" class="btn np-lock" data-hold="${escA(key)}" aria-label="${_t("Закрепить частоту")} ${escA(k)}" aria-pressed="${locked}">${lockIcon(locked)}</button>`:""}
        <button type="button" class="btn np-delete" data-drop="${escA(key)}" aria-label="${_t("Убрать")} ${escA(k)}">×</button></div>`;
    }).join("");
    return `<div class="np-draft">
      <div class="np-between"><h3>${fleet?_t("Исходные линии"):_t("Заданная сеть")}</h3><small>${_t("Оборотов в неделю")}</small></div>
      ${draft.suggested?`<p class="np-note">${_t("Для линий с автоматической частотой предложен минимум. Проверьте частоты перед расчётом.")}</p>`:""}
      <div class="np-draft-list">${rows}</div>
      <div class="np-new-line">${lookup("dest","",_t("Аэропорт назначения"))}
      <input id="np-freq" type="number" min="1" max="99999" step="1" value="${S.min}" aria-label="${_t("Об./нед.")}">${btn("add-line",_t("Добавить"),"btn")}</div>
      ${fleet&&rows?`<div class="np-between"><small>${_t("Замок сохраняет частоту линии при подборе.")}</small>${Object.values(S.held).some(Boolean)?btn("free",_t("Снять фиксацию частот")):""}</div>`:""}
      ${S.nonHub?`<p class="negative">${_t("Показываем только прямые линии из базы. Остальные линии редактора не участвуют.")}</p>`:""}
      </div>`;
  }
  const field = (k,title,min,max,step=1,placeholder="") =>
    `<label class="np-field">${title}<input type="number" data-key="${k}" ${k==="conv"?"required":""} min="${min}" max="${max}" step="${step}" value="${S[k] ?? ""}" placeholder="${escA(placeholder)}"></label>`;
  // Reuse the calculator's airport and aircraft rows, including tier, ICAO and silhouette.
  function lookup(key,title,placeholder="") {
    const id="np-"+key;
    const selected=key==="base"?airportLabel(netApt(S.base)):key==="ac"?acLabel(aircraft(S.ac)||{icao:S.ac}):"";
    return `<div class="np-field np-lookup">${title?`<label for="${id}">${title}</label>`:""}
      <input id="${id}" data-lookup="${key}" value="${escA(selected)}" role="combobox" autocomplete="off" spellcheck="false"
        aria-label="${escA(title||placeholder)}" aria-autocomplete="list" aria-expanded="false"
        aria-controls="${id}-hits" placeholder="${escA(placeholder)}">
      <div class="hits" role="listbox" id="${id}-hits"></div></div>`;
  }
  const airportName = a => a.tr?.[LANG] || a.name || "";
  const airportLabel = (a,fallback=S.base) => !a ? fallback : compactNetwork.matches ? code(a) : `${code(a)} — ${airportName(a)}`;
  const chosenTypes = () => S.mode==="base"?S.baseTypes:S.types;
  function bindLookup(input) {
    const key=input.dataset.lookup, editorBase=key==="editor-base";
    const base=key==="base" || editorBase, dest=key==="dest", airport=base||dest;
    const box=document.getElementById(input.getAttribute("aria-controls"));
    const restore=()=>{input.value=input.defaultValue; markClear(input);};
    const value=a=>airport?a.key:a.icao;
    function options(q) {
      if (!airport) return acSearch(q,ACS.length).filter(a=>a.usable && !a.icao.includes(",") &&
        (key!=="add" || !chosenTypes().includes(a.icao)));
      const list=editorBase
        ? NET.airports.map(netApt).filter(a=>a && a.find.includes(q.toLowerCase()))
        : search(q,APTS.length).filter(a=>allowed(a.key) &&
        (!dest || (a.key!==S.base && !S.initial[S.base+"-"+a.key])));
      const term=q.toUpperCase();
      const exact=list.findIndex(a=>a.key===term || a.icao===term);
      if (exact>0) list.unshift(...list.splice(exact,1));
      return editorBase?list:list.slice(0,12);
    }
    let rows=[], cursor=-1;
    function hide() {
      box.classList.remove("on");
      input.setAttribute("aria-expanded","false");
      input.removeAttribute("aria-activedescendant");
      cursor=-1;
    }
    function choose(a) {
      hide();
      input.setCustomValidity("");
      if (dest) { input.value=a.key; return; }
      if (!input.isConnected) return;
      restore();
      if (editorBase) {
        if (NET.base!==a.key) { NET.base=a.key; netPlanEdit(true); }
        return;
      }
      if (base) return changeBase(a.key);
      if (key==="add") chosenTypes().push(a.icao);
      else S.ac=a.icao;
      refresh();
    }
    function show(editing=false) {
      const q=!editing && input.value===input.defaultValue?"":input.value.trim();
      input.setCustomValidity("");
      rows=options(q);
      cursor=-1;
      input.removeAttribute("aria-activedescendant");
      box.innerHTML=rows.map(a=>airport?hitRow(a,airportName(a)):acRow(a)).join("") ||
        `<div class="hit">${base?_t("База не найдена"):_t("ничего не нашлось")}</div>`;
      rows.forEach((a,i)=>{
        const el=box.children[i];
        el.id=box.id+"-"+i;
        el.setAttribute("role","option");
        el.setAttribute("aria-selected","false");
        el.onmousedown=e=>e.preventDefault();
        el.onclick=()=>choose(a);
        markNetworkMatches(el, q);
      });
      box.classList.add("on");
      box.scrollTop=0;
      input.setAttribute("aria-expanded","true");
    }
    input.onfocus=()=>{input.select(); show();};
    input.onclick=()=>{if (!box.classList.contains("on")) {input.select();show();}};
    input.oninput=()=>show(true);
    input.onblur=()=>{
      hide();
      if (dest) return;
      const term=input.value.trim().toUpperCase();
      const exact=rows.find(a=>value(a)===term || (airport && a.icao===term));
      if (exact && input.value!==input.defaultValue) choose(exact);
      else restore();
    };
    input.onkeydown=e=>{
      if (e.isComposing) return;
      if (e.key==="Escape") { hide();restore();return; }
      if (!["ArrowDown","ArrowUp","Enter"].includes(e.key)) return;
      e.preventDefault();
      if (!box.classList.contains("on")) show();
      if (!rows.length) return;
      if (e.key==="Enter") {
        if (cursor<0 && input.defaultValue && input.value===input.defaultValue) return hide();
        return choose(rows[Math.max(0,cursor)]);
      }
      if (cursor>=0) {
        box.children[cursor].classList.remove("sel");
        box.children[cursor].setAttribute("aria-selected","false");
      }
      cursor=(cursor+(e.key==="ArrowDown"?1:cursor<0?0:-1)+rows.length)%rows.length;
      const el=box.children[cursor];
      el.classList.add("sel");
      el.setAttribute("aria-selected","true");
      input.setAttribute("aria-activedescendant",el.id);
      el.scrollIntoView({block:"nearest"});
    };
  }
  bindLookup($("#nplan-base"));
  function evidenceChoices(current) {
    return `<div class="np-field"><span>${_t("Качество данных")}</span>
      <div class="nplan-scenarios np-choices" role="group" aria-label="${_t("Качество данных")}" aria-describedby="np-market-note">
        ${marketModes.map(([id,text])=>`<button type="button" class="btn" data-evidence="${escA(id)}" aria-pressed="${id===current}">${esc(text)}</button>`).join("")}
      </div></div>`;
  }
  function ranking(key,title,values,current) {
    const text=values.find(([k])=>k===current)?.[1] || values[0][1];
    return `<div class="np-field"><span>${title}</span><details class="np-menu"><summary>${esc(text)}</summary>
      <div class="hits on">${values.map(([id,name])=>`<button type="button" class="hit" data-${key}="${escA(id)}" aria-pressed="${id===current}">${esc(name)}</button>`).join("")}</div></details></div>`;
  }
  function fareSettings() {
    const modes=[["auto",_t("По потоку")],["fixed","×"+f2(1.25)],["custom",_t("Свой")]];
    const title=_t("Средний чек к минимуму");
    return `<div class="np-market np-field"><span>${title}${S.mult!==1?" · "+_t("Цена к рынку")+" ×"+f2(S.mult):""}</span>
      <div class="nplan-scenarios np-choices" role="group" aria-label="${title}">
        ${modes.map(([key,label])=>`<button type="button" class="btn" data-conv="${key}" aria-pressed="${S.convMode===key}">${label}</button>`).join("")}
      </div>
      ${S.convMode==="custom"?field("conv",_t("Коэффициент от 0,5 до 3"),0.5,3,"any"):""}
      ${S.mode==="base"&&S.editorInputs?`<span>${_t("С допущениями редактора")} · ${esc(source.ac)}</span>`:""}</div>`;
  }
  function settingsSummary() {
    return `${f0(S.hours)} − ${S.reserve}% (${_t("резерв")}) = ${number(S.hours*(1-S.reserve/100))} ${_t("ч/борт в год")} · ${_t("доля до")} ${S.share}%`;
  }
  const totalFrequency = () => Object.values(S.initial).reduce((a,b)=>a+b,0);
  function settings() {
    const m=S.mode, fromBase=m==="base", count=Object.keys(S.initial).length;
    const available=types();
    const typeCount = S.allTypes ? _t("Все {1}").replace("{1}",f0(available.length)) : f0(S.baseTypes.length);
    const fixed=(title,value)=>`<div class="np-field">${title}<b>${value}</b></div>`;
    const base=lookup("base",_t("База"));
    const groups=m==="fleet"?lookup("ac",_t("Тип ВС"))+field("n",_t("Бортов"),1,Number.MAX_SAFE_INTEGER):
      m==="type"?fixed(_t("Линий"),count)+fixed(_t("Оборотов/нед."),`<span data-total-freq>${totalFrequency()}</span>`):
      field("max",_t("Макс. бортов"),1,Number.MAX_SAFE_INTEGER)+fixed(_t("Типов ВС"),typeCount);
    const chosen = chosenTypes();
    const chooseTypes = m!=="fleet" && !(fromBase?S.allTypes:S.allCandidates);
    const market = marketMode();
    const all = market?.evidence==="all";
    const check = (key,label) => `<label class="np-check"><input type="checkbox" data-key="${key}" ${S[key]?"checked":""}>${label}</label>`;
    return `<section class="nplan-card np-settings"><h3>${headings[m]}</h3>
      <fieldset class="np-inputs" ${baseRun?"disabled":""}>
      <div class="np-fields">${base}${groups}</div>
      ${market?`<div class="np-market">
        ${evidenceChoices(market.evidence)}
        <p id="np-market-note" class="np-note">${marketNotes[market.evidence]} ${m==="fleet"?_t("Требования к данным относятся к новым линиям."):""}</p>
        </div>`:""}
      ${fareSettings()}
      ${draftSchedule()}
      ${m==="type"?`<div class="np-fields np-target">${field("pax",_t("Пасс./рейс, до"),1,1000)}${fixed(_t("Типов ВС"),S.allCandidates?f0(available.length):f0(S.types.length))}</div>`:""}
      ${fromBase&&all?check("model",_t("Искать линии без данных о рынке (дольше)")):""}
      <details data-section="setup"><summary>${settingsSummary()}</summary>
      <div class="np-fields">
      ${field("hours",_t("Часы до резерва"),1,8760)}${field("reserve",_t("Резерв, %"),0,90)}${field("share",_t("Доля рынка, %"),1,100)}
      ${m!=="type"?field("basePax",_t("Пасс./рейс, до"),1,1000,1,_t("Без ограничения")):""}${field("lf",_t("Загрузка до, %"),1,100)}
      ${m==="type"?"":field("min",_t("Мин. об./нед."),1,35)+field("maxFreq",_t("Макс. об./нед."),1,35)}
      </div>
      ${fromBase?check("editorInputs",_t("Использовать допущения редактора")):""}
      ${fromBase?`<p class="np-note">${S.editorInputs?_t("Из редактора взяты тарифы, спрос и параметры парка. Проверьте коэффициент чека."):_t("Типовые компоновки и ставки. Ручные значения из редактора не используются.")}</p>`:""}
      ${all?`<label class="np-check"><input type="checkbox" data-key="noFormulaFares"
        ${market.noFormulaFares?"checked":""}>${_t("Исключить расчётные тарифы и перенос с обратного рейса")}</label>`:""}
      ${m==="fleet"?"":check(fromBase?"allTypes":"allCandidates",_t("Проверять все доступные типы ВС"))}${check("fresh",_t("Пересчитать без кэша"))}
      ${chooseTypes?`<div class="np-types">${chosen.map(t=>chosen.length===1?`<b>${esc(t)}</b>`:
        `<button type="button" class="btn" data-remove="${escA(t)}" aria-label="${_t("Убрать")} ${escA(t)}">${esc(t)} ×</button>`).join("")}</div>
        ${chosen.length<available.length?lookup("add",_t("Типы для сравнения"),_t("Добавить тип ВС")):""}`:""}
      <div class="np-note">${_t("Доля рынка ограничена также долей частот. Резерв вычитается из налёта до подбора.")}</div>
      </details></fieldset>
      <button type="button" class="btn np-go" data-np="start" ${baseRun?"disabled":""}>${m==="fleet"?_t("Подобрать сеть"):m==="type"?_t("Подобрать тип ВС"):_t("Рассчитать сеть")}</button></section>`;
  }
  function progressCounts(p, finished=false) {
    const items = [];
    if (Number.isFinite(p.total) && p.total>0) items.push(_t("Расчёты линий: {1} из {2}")
      .replace("{1}",f0(p.done || 0)).replace("{2}",f0(p.total)));
    if (Number.isFinite(p.markets)) items.push(_t("Направлений")+" "+f0(p.markets));
    if (Number.isFinite(p.types)) items.push(_t("Типов ВС: {1} из {2}")
      .replace("{1}",f0(p.finished ?? (finished?p.types:0))).replace("{2}",f0(p.types)));
    if (Number.isFinite(p.cached)) items.push(_t("Из кэша: {1}").replace("{1}",f0(p.cached)));
    return items.map(item=>'<span style="display:inline-block">'+esc(item)+'</span>').join(" · ");
  }
  function progressCard(run) {
    const p = run.progress, leader = p.leader;
    const phase = !p.total ? _t("Проверяем направления…") : p.done<p.total ? _t("Рассчитываем линии") : _t("Подбираем парк и частоты…");
    return `<section class="nplan-card np-result">
      <h3>${run.cancelRequested?_t("Останавливаем расчёт…"):phase}</h3>
      <progress class="np-progress-base" aria-label="${escA(_t("Ход расчёта"))}" ${p.total>0?`max="${p.total}" value="${p.done || 0}"`:""}></progress>
      <div class="np-note" role="status">${progressCounts(p)}</div>
      <div class="np-note np-elapsed">${_t("Прошло {1}").replace("{1}",duration(elapsedBase(run)))}</div>
      ${leader?`<p>${_t("Предварительный лидер")} · <b>${fleet(leader)}</b> · <b class="${tone(leader.v)}">${money(leader.v)}</b> ${unit()}/${_t("год")}</p>`:""}
      ${run.cancelError?`<p class="negative" role="alert">${_t("Не удалось отменить расчёт. Повторите попытку.")}</p>`:""}
      <button type="button" class="btn np-secondary" data-np="cancel" ${run.cancelRequested?"disabled":""}>${_t("Отменить расчёт")}</button>
      </section>`;
  }
  function completion() {
    if (!baseResult || answer!==baseResult.answer) return "";
    const p = baseResult.progress;
    const time = p.elapsed<60 ? number(p.elapsed)+" "+_t("с") : duration(p.elapsed);
    const warning = answer.reasons?.boundaries
      ? `<p class="negative" role="status">${_t("Расчёт неполный. Для части линий не загружены границы закрытых зон.")}</p>` : "";
    return `${warning}<div class="np-note">${_t("Расчёт завершён за {1}").replace("{1}",time)}<br>${progressCounts(p,true)}</div>`;
  }
  const objective = x => x.kind==="robust" ? x.stressV : x.v;
  function competitionCoverage(lines) {
    if (S.mode==="type" || !lines.some(l=>l.compKind)) return "";
    const observed = lines.filter(l=>l.compKind==="observed").length;
    if (observed===lines.length) return "";
    const text = _t("Наблюдения частот в обе стороны доступны для {1} из {2} линий.")
      .replace("{1}",f0(observed)).replace("{2}",f0(lines.length));
    return `<p class="np-note">${esc(text)}</p>`;
  }
  function scenarios(x) {
    if (S.mode!=="base" || !Number.isFinite(x.stressV)) return "";
    const robust=x.kind==="robust";
    const alternative = answer.rows.find(r=>r.kind!==x.kind && eligible(r));
    const lost=x.lines.filter(l=>l.stressV<=0).map(l=>esc(l.k));
    return `<div class="nplan-scenarios np-stress">
      <button type="button" class="btn" data-scenario="base" aria-pressed="${!robust}">${_t("Базовый план")}</button>
      <button type="button" class="btn" data-scenario="robust" aria-pressed="${robust}" ${alternative?"":"disabled"}>${_t("Устойчивый план")}</button></div>
      <div class="np-note">${robust?_t("Парк и расписание подобраны при сниженных тарифах."):_t("Проверяем тот же план при сниженных тарифах.")}
      ${lost.length?_t("Линии без положительного вклада")+" · "+lost.join(", "):""}
      ${!alternative?_t("При сниженных тарифах ни одна линия не даёт положительного вклада."):""}</div>`;
  }
  const ratioText = k => "×"+k.toLocaleString(LOCALE,{maximumFractionDigits:3,minimumFractionDigits:2});
  function fareSummary(x) {
    const passengers=x.lines.reduce((a,l)=>a+l.pax*l.f,0);
    const gross=x.lines.reduce((a,l)=>a+l.pax*l.f*l.avgFare*l.conv*S.mult,0);
    const quoted=x.lines.filter(l=>!l.fareKinds.every(k=>k==="paid"));
    const ratios=quoted.map(l=>l.conv);
    const low=Math.min(...ratios),high=Math.max(...ratios);
    const sparse=x.lines.filter(l=>l.fareKinds.includes("sparse"));
    const caption=!quoted.length?_t("Оплаченные тарифы"):ratioText(low)+(high===low?"":"–"+ratioText(high));
    return `<div class="np-note np-fare-summary">${_t("Средний чек")} <b>${passengers?m0(gross/passengers)+" "+CUR.code:"—"}</b> · ${caption}
      ${S.mult!==1?" · "+_t("Цена к рынку")+" "+ratioText(S.mult):""}
      ${sparse.length?`<br>${_t("Неполная выборка тарифов")} · ${sparse.map(l=>esc(l.k)).join(", ")}`:""}</div>`;
  }
  function checkResult(x,metric,amount) {
    if (!Number.isFinite(x.checkV)) return "";
    const best=answer.conservative;
    const changes=[];
    if (best) {
      const added=[],removed=[],updated=[];
      for (const k of new Set([...Object.keys(x.F),...Object.keys(best.F)])) {
        const code=esc(destination(k)),before=x.F[k],after=best.F[k];
        if (!before) added.push(`${code} × ${after}`);
        else if (!after) removed.push(code);
        else if (before!==after) updated.push(`${code} ${before} → ${after}`);
      }
      for (const [label,items] of [[_t("Добавить"),added],[_t("Убрать"),removed],[_t("Изменить"),updated]]) {
        if (items.length) changes.push(`<p>${label} · ${items.join(", ")}</p>`);
      }
    }
    const same=best&&x.ac===best.ac&&x.n===best.n&&!changes.length;
    const unchanged=x.lines.every(l=>l.conv===l.checkConv);
    return `<div class="np-fare-check">
      <h3>${_t("Проверка среднего чека")} · ${_t("до")} ×${f2(1.25)}</h3>
      <dl class="nplan-values">
        ${metric(_t("Тот же план"),amount(x.checkV))}
        ${best?metric(_t("Повторный подбор"),amount(best.v)):""}
      </dl>
      <div class="np-note">${unchanged?_t("Чек уже в пределах проверки.")+" ":""}${same?_t("Парк и расписание не меняются."):best?
        `<b>${fleet(best)}</b> · ${_t("Линий")} ${best.lines.length} · ${best.f} ${_t("об./нед.")}`:
        _t("Нет линий с положительным вкладом.")}</div>
      ${best&&best.v-x.checkV>0.05?`<div class="np-note">${_t("Выигрыш от смены плана")} · ${amount(best.v-x.checkV)}</div>`:""}
      <details data-section="check"><summary>${changes.length?_t("Изменения частот и допущения"):_t("Как проверяем")}</summary>
        ${changes.length?`<p class="np-note">${_t("Оборотов в неделю")}</p>${changes.join("")}`:""}
        <p class="np-note">${_t("Ограничиваем коэффициент чека на каждой линии значением 1,25. Меньшие коэффициенты и оплаченные тарифы DB1C сохраняем. Сравниваем выбранный план с новым подбором при тех же ограничениях.")}</p>
      </details></div>`;
  }
  function result(x) {
    if (baseRun) return progressCard(baseRun);
    if (S.mode!=="base" && !answer && !error) {
      const fleet=S.mode==="fleet";
      return `<section class="nplan-card np-result" role="status"><h3>${baseCancelled?_t("Расчёт отменён"):fleet?_t("Сеть под парк"):_t("Тип ВС для сети")}</h3>
      <p>${fleet?_t("Подберём линии и частоты для заданного парка. Лизинг учитывается для всего парка, включая простаивающие борта."):_t("Сохраним линии и частоты. Для каждого типа проверим вместимость и рассчитаем, сколько бортов нужно по налёту.")}</p>
      <p class="np-note">${fleet?_t("Можно начать с пустой сети или закрепить обязательные рейсы."):_t("Предел пассажиров на рейс задаёт общий для всех типов объём перевозок с учётом спроса.")}</p></section>`;
    }
    if (S.mode==="base") {
      if (!answer && !error) {
        return `<section class="nplan-card np-result" role="status"><h3>${baseCancelled?_t("Расчёт отменён"):_t("Подбор сети из базы")}</h3>
          <p>${marketMode().evidence==="all"&&S.model?_t("Проверим направления с наблюдаемым рынком и пары с расчётным спросом."):_t("Проверим направления из выбранной базы по заданным требованиям к данным.")}</p></section>`;
      }
    }
    if (busy) return `<section class="nplan-card np-result" role="status"><h3>${_t("Подбор")}</h3><div class="np-progress"></div>${esc(busy)}</section>`;
    if (error || !x || x.why || !x.lines.length || x.kind==="unlocked") {
      const problem = error || x?.why || (S.mode==="type"?_t("Ни один тип не выполняет весь план при заданном спросе."):
        S.mode==="fleet"&&Object.values(S.held).some(Boolean)?_t("Закреплённые линии не помещаются в парк или недоступны."):_t("Ни одна дополнительная линия не покрывает свои расходы."));
      const alt=answer?.rows.findIndex(r=>r.kind==="service");
      const message = S.mode==="base" || error ? resultText(problem,baseNotices,noticeArgument) : problem;
      return `<section class="nplan-card np-result"><h3 class="negative">${_t("Нет подходящего варианта")}</h3>
        <div class="np-message" role="status">${esc(noticeText(_t(message,false)))}</div>
        ${x?.kind==="best"&&!x.lines.length?`<p class="negative">${_t("Без полётов")} · ${_t("Итог за год")} ${money(x.v)} ${unit()}</p>`:""}
        ${completion()+failures()+exclusions()+(baseResult && answer===baseResult.answer && (!x || x.lines.length) ? btn("excel",_t("Скачать расчёт в Excel"),"btn np-secondary") + '<div class="np-note np-export-error" role="alert"></div>' : "")}
        ${x?.h>S.hours*x?.n*(1-S.reserve/100)?`<p>${_t("Нужно часов")} ${f0(x.h)} · ${_t("доступно")} ${f0(S.hours*x.n*(1-S.reserve/100))}</p>`:""}
        ${alt>=0?`<button class="btn np-go" data-choice="${alt}">${_t("Показать линию с наименьшим убытком")}</button>`:
          S.mode==="fleet"&&Object.values(S.held).some(Boolean)&&!error?btn("release",_t("Снять фиксацию частот"),"btn np-go"):
          error?S.mode==="base"?"":btn("retry",_t("Повторить"),"btn np-go"):btn("setup",_t("Изменить допущения"),"btn np-go")}</section>`;
    }
    const metric=(title,val)=>`<div><dt>${title}</dt><dd>${val}</dd></div>`;
    const amount=v=>`<b class="${tone(v)}">${money(v)}</b> <small>${unit()}</small>`;
    const budget = x.n*S.hours*(1-S.reserve/100);
    const baseline = answer.original;
    const diff = x.v-(baseline?.v || 0);
    const newLines = x.lines.filter(l=>!S.initial[pair(l.key)]);
    const removed = Object.keys(S.initial).filter(key=>!x.lines.some(l=>pair(l.key)===key));
    const updated = x.lines.filter(l=>S.initial[pair(l.key)]&&S.initial[pair(l.key)]!==l.f);
    const route = l => esc(l.k)+" × "+l.f;
    const action = S.mode==="type"?
      `${x.seats} ${_t("кресел")} · ${number(100*x.lines.reduce((a,l)=>a+l.pax*l.f,0)/(x.seats*x.f))}% ${_t("загрузки")}`:
      S.mode==="base"?_t("Линий")+" "+f0(x.lines.length)+" · "+f0(x.f)+" "+_t("об./нед."):
      [newLines.length?_t("Добавить")+" "+newLines.map(route).join(", ")+" "+_t("в неделю"):"",
       removed.length?_t("Убрать")+" "+removed.map(k=>esc(destination(k))).join(", "):"",
       ...updated.map(l=>esc(l.k)+" "+S.initial[pair(l.key)]+" → "+l.f)].filter(Boolean).join(" · ") || _t("Сохранить текущие частоты");
    return `<section class="nplan-card np-result" aria-live="polite">
      <div class="np-between"><h3>${S.mode==="type"?esc(aircraft(x.ac)?.name||x.ac):_t("Результат подбора")}</h3><b>${fleet(x)}</b></div>
      <div class="np-action">${action}</div>
      ${S.mode!=="base"?`<div class="np-note">${_t("Лизинг")} · ${m0(x.lease)} ${CUR.code} ${_t("на борт в месяц")} · ${leaseSource(x)}</div>`:""}
      ${fareSummary(x)}${completion()}${scenarios(x)}
      <dl class="nplan-values">
      ${x.kind==="robust"?metric(_t("При снижении тарифов"),amount(x.stressV)):""}
      ${metric(x.kind==="robust"?_t("При базовых тарифах"):x.v<0?_t("Убыток за год"):_t("Итог за год"),amount(x.v))}
      ${x.kind!=="robust"&&Number.isFinite(x.stressV)?metric(_t("При снижении тарифов"),amount(x.stressV)):""}
      ${S.mode!=="base"&&baseline?.lines.length&&!baseline.why?metric(_t("К исходному плану"),amount(diff)):
          metric(_t("Лизинг парка за год"),number(M(x.lease*x.n*12)/1000)+" <small>"+unit()+"</small>")}
      ${metric(S.mode==="base"?rankings.downside:_t("При снижении спроса на 10%"),amount(x.v-x.risk))}
      ${metric(_t("Налёт парка"),f0(x.h)+" <small>"+_t("из")+" "+f0(budget)+" "+_t("ч")+"</small>")}
      </dl><div class="np-bar"><span style="width:${100*x.h/(x.n*S.hours)}%"></span><i style="width:${S.reserve}%"></i></div>
      <div class="np-between np-note"><span>${_t("Свободно")} ${f0(Math.max(0,budget-x.h))} ${_t("ч")}</span><span>${_t("Резерв")} ${f0(x.n*S.hours-budget)} ${_t("ч")}</span></div>
      ${checkResult(x,metric,amount)}
      ${objective(x)<0?`<p class="negative">${_t("При этих условиях запуск убыточен.")}</p>`:""}
      ${btn("copy",_t("Открыть копию в редакторе"),"btn np-go")}
      ${baseResult?.job?btn("excel",_t("Скачать план в Excel"),"btn np-secondary")+`<div class="np-note np-export-error" role="alert"></div>`:""}
      </section>`;
  }
  function lines(x) {
    if (!eligible(x) || error || x.kind==="unlocked") return "";
    const isFleet = S.mode==="fleet", entries = new Map(x.lines.map(l=>[pair(l.key),l]));
    const keys = [...new Set([...(isFleet?Object.keys(S.initial):[]),...entries.keys()])];
    const rows = keys.map(key=>{
      const before = S.initial[key], l = entries.get(key), k=destination(key);
      const locked = Boolean(S.held[key]), port=netApt(k);
      const tag = !isFleet?"":!before?_t("Новая"):!l?_t("Убрать"):l.f!==before?_t("Изменить"):"";
      const text = port?.tr?.[LANG] || port?.name || k;
      const lock = isFleet && before ? `<button type="button" class="btn np-lock" data-lock="${escA(key)}" aria-label="${_t("Закрепить частоту")} ${escA(k)}" aria-pressed="${locked}">${lockIcon(locked)}</button>`:"";
      return `<tr data-pair="${escA(l?.key || key)}" class="${isFleet&&!before?"np-add":""}"><td>${netLineButton(l?.key || key,k)} <small class="np-tag">${tag}</small>
        <small class="np-city" title="${escA(text)}">${esc(text)}</small>
        ${l?.via?.length?`<small class="np-tag">${_t("обход")} +${number(l.detourKm)} ${_t("км")}</small>`:""}</td>
        <td><div class="np-held">${lock}${isFleet?(before||"—"):number(l.pax)}</div></td>
        <td><b>${l?.f||"—"}</b></td><td>${l?money(x.kind==="robust"?l.stressV:l.v):"—"}${l?.estimated?' <span class="negative">*</span>':""}</td></tr>`;
    }).join("");
    const beforeTotal=Object.values(S.initial).reduce((a,b)=>a+b,0);
    const best = answer.unlocked, delta = best?.v - x.v;
    const sum = x.lines.reduce((v,l)=>v+(x.kind==="robust"?l.stressV:l.v),0);
    const extra = x.lines.filter(l=>!S.initial[pair(l.key)]);
    const left = S.hours*x.n*(1-S.reserve/100)-x.h;
    const marginal = extra.find(l=>l.f<S.maxFreq && l.h/l.f>left);
    return `<section class="nplan-card np-lines">
      <div class="np-between"><h3>${isFleet?_t("Изменения сети"):S.mode==="base"?_t("Предлагаемая сеть"):_t("Заданная сеть")}</h3><small>${_t("Оборотов в неделю")}</small></div>
      ${keys.length?`<table><thead><tr><th>${esc(S.base)} →</th>
      <th>${isFleet?_t("Было"):_t("Пасс./рейс")}</th><th>${isFleet?_t("Стало"):_t("Об./нед.")}</th><th>${_t("Вклад")}<br>${unit()}</th></tr></thead>
      <tbody>${rows}</tbody><tfoot><tr><td>${_t("Всего")}</td><td>${isFleet?beforeTotal:""}</td><td>${x.f}</td><td>${money(sum)}</td></tr></tfoot></table>`:""}
      ${x.kind==="robust"?`<p class="np-note">${_t("Вклад при сниженных тарифах, до лизинга.")}</p>`:""}
      ${isFleet&&beforeTotal?`<div class="np-note">${_t("Замок сохраняет частоту линии при подборе.")}</div>`:""}
      ${x.lines.some(l=>l.estimated)?`<p class="negative">* ${_t("В расчёте есть оценочные данные.")}</p>`:""}
      ${competitionCoverage(x.lines)}
      ${isFleet&&marginal&&!x.why?`<p>${_t("Ещё один оборот в неделю")} · ${esc(marginal.k)} · ${number(marginal.h/marginal.f)} ${_t("ч/год")} · ${_t("не хватает")} ${number(marginal.h/marginal.f-left)} ${_t("ч")}</p>`:""}
      ${isFleet&&Object.values(S.held).some(Boolean)&&!x.why&&!best?.why&&delta>.1?`<div class="np-why">${_t("Если разрешить менять все частоты")} <b class="positive">${money(delta)} ${unit()}/${_t("год")}</b>
      <br>${btn("release",_t("Снять фиксацию и сравнить")+" →")}</div>`:""}
      ${S.mode==="type"?`<p>${_t("Для всех типов задан одинаковый поток пассажиров.")}</p>`:""}
      ${evidence(x)}</section>`;
  }
  function exclusions() {
    const items = Object.entries(answer?.reasons || {}).filter(([,n])=>n>0);
    const total = items.reduce((sum,[,n])=>sum+n,0);
    if (!total) return "";
    return `<details data-section="excluded"><summary>${_t("Исключённые сочетания линии и типа")} · ${f0(total)}</summary>
      <dl class="np-reasons">${items.map(([code,n])=>`<div><dt>${esc(reasons[code] || reasons.error)}</dt><dd>${f0(n)}</dd></div>`).join("")}</dl></details>`;
  }
  function evidence(x) {
      const estimates = x.lines.filter(l=>l.estimated).length;
      const modelled = x.lines.filter(l=>l.fareKinds.some(k=>["formula","paired"].includes(k)));
      const count = estimates ? " · "+_t("Линий с оценками: {1}").replace("{1}",f0(estimates)) : "";
      return `<details data-section="data"><summary>${_t("Данные и допущения")}${count}</summary>
        <p>${paxLimit()!==1000?`${_t("До")} ${f0(paxLimit())} ${_t("пасс./рейс")} · `:""}${_t("загрузка до")} ${number(S.lf)}% · ${_t("доля до")} ${number(S.share)}%</p>
        <p>${_t("Лизинг")} ${m0(x.lease)} ${CUR.code} ${_t("на борт в месяц")} · ${esc(answer.as_of||"")}</p>
        <p>${_t("При том же потоке снижаем тарифы на 10%, при неполной выборке на 20%, для обратной оценки на 25%, для формулы на 30%. Учитываем и более сильное снижение до нижнего квартиля или, при неполных данных, до оценки по региону. Предел снижения 50%.")}</p>
        ${modelled.length?`<p class="negative">${_t("Расчётный тариф хотя бы в одну сторону")} · ${modelled.map(l=>esc(l.k)).join(", ")}</p>`:""}
        ${evidenceLines(x)}</details>${exclusions()}`;
  }
  function failures() {
    const items=Object.entries(answer?.failures || {});
    if (!items.length) return "";
    return `<details data-section="failures"><summary>${_t("Типов ВС без результата: {1}").replace("{1}",f0(items.length))}</summary>
      ${items.map(([ac,f])=>`<p><b>${esc(ac)}</b> · ${esc(f.key)} · ${esc(reasons[f.code] || noticeText(_t(f.why,false)))}</p>`).join("")}</details>`;
  }
  function evidenceLines(x) {
    return x.lines.map(l=>`<div class="np-why"><b>${esc(l.k)}</b> · ${f0(l.marketPax)} ${_t("пасс./год")} · ${number(l.pax)} ${_t("пасс./рейс")} · ${number(l.h)} ${_t("ч/год")}
       <div>${_t("Средний чек")} · ${m0(l.avgFare*l.conv*S.mult)} ${CUR.code} · ${l.fareKinds.every(k=>k==="paid")?_t("Оплаченные тарифы"):ratioText(l.conv)}</div>
       ${l.via?.length?`<div>${_t("С обходом закрытого неба")} · +${number(l.detourKm)} ${_t("км")} ${_t("на рейс")}</div>`:""}
       <div class="np-note">${esc(noticeText(_t(l.marketSrc||"",false)))}<br>${[...new Set(l.fareSrc || [])].map(t=>esc(noticeText(_t(t||"",false)))).join(" · ")}</div></div>`).join("");
  }
  function rankedBaseRows() {
    const kind = answer.rows[index]?.kind;
    const rows = answer.rows.map((row,i)=>({row,i})).filter(({row})=>eligible(row) && row.kind===kind);
    const score = row => rank==="downside" ? row.v-row.risk : rank==="fleet" ? -row.n : objective(row);
    rows.sort((a,b)=>score(b.row)-score(a.row)||b.row.v-a.row.v||a.i-b.i);
    // Pick each type's best annual result before sorting the representatives by the requested metric.
    if (rankType==="best") {
      const best = new Map();
      for (const {row,i} of rows) {
        if (!best.has(row.ac) || objective(answer.rows[best.get(row.ac)])<objective(row)) best.set(row.ac,i);
      }
      return rows.filter(({row,i})=>best.get(row.ac)===i);
    }
    return rankType==="all" ? rows : rows.filter(({row})=>row.ac===rankType);
  }
  // Keep the map selection as the reference. One schedule per other type.
  let comparison, trialRate = "";
  function plansFor(x) {
    if (comparison?.ref!==x) {
      const other=answer.rows.find(r=>eligible(r)&&r.kind===x.kind&&r.ac!==x.ac);
      const keep = comparison?.answer===answer && comparison.ref.kind===x.kind
        ? comparison.rows.filter(r=>r.ac!==x.ac).slice(0,3) : [];
      comparison={answer,ref:x, rows:keep.length?[x,...keep]:other?[x,other]:[x]};
      trialRate="";
    }
    return comparison.rows;
  }
  function fleetReportLink(x, rows, lease) {
    const p = scenarioParams();
    const codes=rows.map(r=>r.ac);
    const params = {airports:[S.base,...x.lines.map(l=>l.k)].join(","),base:S.base,
      types:codes.join(","),fleet:x.n,mode:"fleet",period:"year",hub_only:1,
      plans:rows.map(r=>r.ac+":"+r.n+":"+r.lines.map(l=>l.k+"="+l.f).join(",")).join("|"),
      comparison:S.mode==="type"?"sized":"own",scenario:x.kind,fare_mult:S.mult,fare_conv:S.conv??"",
      freqs:pairsQ(x.F),lf:S.lf/100,pick_share:S.share/100,pick_pax:paxLimit(),
      util_h:S.hours*(1-S.reserve/100)/12,cur:CUR.code,lang:LANG};
    for (const [k,v] of Object.entries(params)) p.set(k,String(v));
    if (!codes.includes(p.get("ac"))) {
      p.set("ac",x.ac);
      for (const k of ["seats","lease","lease_observation","maint_fh","maint_fc"]) p.delete(k);
      const common=(p.get("set")||"").split("~").filter(v=>v &&
        !/^charge_context\.(?:.*\.)?(noise_cat|ac_class|stand_group|body_class)=/.test(v));
      if (common.length) p.set("set",common.join("~")); else p.delete("set");
    }
    const keys=new Set(rows.flatMap(r=>r.lines.flatMap(l=>[l.key,netReversePair(l.key)])));
    for (const k of ["fares","market"]) {
      const pairs=(p.get(k)||"").split(",").filter(v=>keys.has(v.split(":")[0]));
      if (pairs.length) p.set(k,pairs.join(",")); else p.delete(k);
    }
    p.delete("tset");
    if (lease!=null) p.set("tset",x.ac+":lease="+lease);
    if (DEV_PROBE) p.set("probe","dev");
    return "/report?"+p;
  }
  const rival = rows => rows.slice(1).sort((a,b)=>objective(b)-objective(a))[0];
  const leaseSource = r => r.leaseSrc==="source"?_t("из публикации"):
    r.leaseSrc==="default"?_t("модельная ставка"):leaseOrigin({lease_prov:r.leaseSrc});
  function leaseCheck(x) {
    const rows=plansFor(x), other=rival(rows);
    if (!other || !x.n || !Number.isFinite(x.lease)) return "";
    const rate = v => number(M(v)/1000);
    const bound=x.lease+(objective(x)-objective(other))/(12*x.n);
    const item = r => `<div class="np-plan">
      <b>${fleet(r)}</b><b>${money(objective(r))}</b>
      <small>${r.lines.map(l=>esc(l.k)+" × "+f0(l.f)).join(" · ")}</small>
      <small>${_t("Лизинг")} ${rate(r.lease)} ${unit()}/${_t("мес")} · ${leaseSource(r)}</small></div>`;
    return `<details class="np-lease" data-section="lease">
      <summary>${_t("Сравнить планы и проверить лизинг")}</summary>
      <p class="np-note">${S.mode==="type"?_t("Для всех типов задан одинаковый поток пассажиров."):_t("У каждого типа свой план.")} ${x.kind==="robust"?_t("При снижении тарифов"):_t("При базовых тарифах")} · ${unit()}/${_t("год")}</p>
      ${rows.map(item).join("")}
      <p>${bound<0?_t("Даже при нулевом лизинге этот план уступает."):
        _t("Планы равны при ставке {1} за борт в месяц.").replace("{1}",esc(x.ac)+" <b>"+f0(M(bound))+" "+CUR.code+"</b>")}</p>
      <label class="np-field">${_t("Своя ставка за борт в месяц")} · ${esc(x.ac)} · ${CUR.code}
        <input data-lease-rate value="${escA(trialRate)}" type="number" step="any" min="0" max="10000000000" placeholder="${escA(f0(M(x.lease)))}"></label>
      <output aria-live="polite"></output>
      </details>`;
  }
  function updateLease(input) {
    const x=answer.rows[index], rows=plansFor(x), other=rival(rows);
    trialRate=input.value;
    const lease=input.value===""?null:toEur(input.valueAsNumber);
    const box=input.closest("details"), report=box.closest(".np-compare").querySelector("[data-report]");
    const output=box.querySelector("output");
    if (!input.validity.valid || (lease!=null && !Number.isFinite(lease))) {
      report.removeAttribute("href");
      output.textContent=_t("Проверьте ставку лизинга");
      return;
    }
    const result=objective(x)+12*x.n*(x.lease-(lease??x.lease));
    const gap=result-objective(other);
    output.innerHTML=`${esc(x.ac)} · ${money(result)} ${unit()}/${_t("год")}<br>
      ${_t("Разница с")} ${esc(other.ac)} <b class="${tone(gap)}">${money(gap)} ${unit()}/${_t("год")}</b>`;
    report.href=fleetReportLink(x,rows,lease);
  }
  function compareBase() {
    const rows = rankedBaseRows();
    if (!rows.length) return "";
    const x=answer.rows[index], plans=plansFor(x);
    const selection = [...new Set(answer.rows.filter(row=>eligible(row)&&row.kind===answer.rows[index].kind).map(row=>row.ac))].sort();
    const modeChoices = [["best",_t("Лучшие по типам")],["all",_t("Все варианты парка")],
      ...selection.map(ac=>[ac,acLabel(aircraft(ac) || {icao:ac,name:ac})])];
    const unavailableTypes = S.mode==="type"?[]:answer.unavailable || [];
    const shown = expanded ? rows : rows.slice(0,4);
    if (!expanded && !shown.some(({i})=>i===index)) {
      const current = rows.find(({i})=>i===index);
      if (current) shown.push(current);
    }
    return `<section class="nplan-card np-compare"><div class="np-between"><h3>${_t("Варианты парка")}</h3>
      <small>${unit()}/${_t("год")}</small></div>
      <p class="np-note">${S.mode==="type"?_t("Отметьте до четырёх типов для сравнения на заданной сети."):_t("Отметьте от двух до четырёх типов. График для общей сети задаёт выбранная строка.")}</p>
      <a class="btn np-secondary np-report" data-report target="_blank" rel="noopener"
         ${plans.length>1?`href="${escA(fleetReportLink(x,plans,null))}"`:'aria-disabled="true"'}>${_t("Сравнить")} · ${plans.map(r=>esc(r.ac)).join(" / ")} ↗</a>
      ${leaseCheck(x)}
      <div class="np-fields np-ranking">${S.mode==="type"?"":ranking("rank-type",_t("Парк и тип ВС"),modeChoices,rankType)}
      ${ranking("rank",_t("Сортировать по"),Object.entries(answer.rows[index].kind==="robust"?{...rankings,result:_t("При снижении тарифов")}:rankings),rank)}</div>
      ${rankType!=="best" && rows.length < S.max * new Set(rows.map(({row})=>row.ac)).size
        ? `<p class="np-note">${_t("Если линии и частоты совпадают, показываем наименьший парк. Вариант с заданным максимумом оставляем для сравнения.")}</p>`:""}
      ${shown.map(({row,i})=>`<div class="np-candidate">
      <label><input type="checkbox" data-compare="${i}" aria-label="${escA(_t("Сравнить")+" "+fleet(row))}"
        ${plans.includes(row)?"checked":""} ${row.ac===x.ac || (!plans.some(r=>r.ac===row.ac)&&plans.length>=4)?"disabled":""}></label>
      <button type="button" class="btn np-option" data-choice="${i}" aria-pressed="${index===i}">
      <span><b>${fleet(row)}</b><small>${S.mode==="type"?f0(row.seats)+" "+_t("кресел"):_t("Линий")+" "+f0(row.lines.length)+" · "+f0(row.f)+" "+_t("об./нед.")} · ${f0(row.h)} ${_t("ч")}</small></span>
      <span class="${tone(objective(row))}">${money(objective(row))}${rank==="downside"?`<small class="${tone(row.v-row.risk)}">${money(row.v-row.risk)}*</small>`:""}</span></button></div>`).join("")}
      ${rank==="downside"?`<div class="np-note">* ${rankings.downside}</div>`:""}
      ${rows.length>4?btn("expand",expanded?_t("Свернуть"):_t("Все варианты")+" ("+f0(rows.length)+")"):""}
      ${failures()}
      ${unavailableTypes.length?`<details data-section="unavailable"><summary>${_t("Типов ВС без результата: {1}").replace("{1}",f0(unavailableTypes.length))}</summary><p>${unavailableTypes.map(esc).join(", ")}</p></details>`:""}
      ${answer.approximate?`<p class="negative">${_t("Поиск расписания приближённый.")}</p>`:""}</section>`;
  }
  function compare() {
    if (!answer?.rows.length) return "";
    if (S.mode!=="fleet") return compareBase();
    const rows = answer.rows;
    if (rows[0].kind==="unlocked" || !rows.some(r=>r.lines.length && r.kind!=="unlocked")) return "";
    return `<section class="nplan-card np-compare"><div class="np-between"><h3>${S.mode==="fleet"?_t("Сравнение планов"):_t("Варианты парка")}</h3>
      <small>${unit()}/${_t("год")}</small></div>
      ${rows.map((x,i)=>x.kind==="unlocked"||rows.slice(0,i).some(r=>r.lines.length===x.lines.length && x.lines.every(l=>r.F[l.key]===l.f))?"":`<button type="button" class="btn np-option" data-choice="${i}" aria-pressed="${index===i}" ${x.why?"disabled":""}>
      <span><b>${!x.lines.length&&!x.why&&S.mode==="fleet"?_t("Без полётов"):names[x.kind]||fleet(x)}</b><small>${S.mode==="type"?(x.seats||"—")+" "+_t("кресел"):x.f+" "+_t("об./нед.")} · ${f0(x.h)} ${_t("ч")}</small></span>
      <span class="${x.why?"":tone(x.v)}">${x.why?esc(noticeText(_t(x.why,false))):money(x.v)}</span></button>`).join("")}
      ${answer.approximate?`<p class="negative">${_t("Поиск сокращён. Оптимальность не гарантирована.")}</p>`:""}</section>`;
  }
  function paint(keepSettings=false) {
    if (!active) return;
    renderMapTools();
    netLineCard.close();
    const opened = new Set([...panel.querySelectorAll("details[data-section][open]")].map(el=>el.dataset.section));
    const focus=document.activeElement, key=["data-conv","data-choice","data-np","data-lock","data-mode-pick","data-key","data-evidence"].find(k=>focus?.hasAttribute(k));
    const x=answer?.rows[index];
    if (!panel.querySelector(".np-modes")) {
      panel.innerHTML=`<div class="nplan-scenarios np-modes">${Object.keys(modes).map(k=>
        `<button type="button" class="btn" data-mode-pick="${k}"><span class="nplan-full">${titles[k]}</span><span class="nplan-short">${modes[k]}</span></button>`).join("")}</div>
        <div class="np-grid"><div class="np-input-column"></div><div class="np-output-column"></div></div><div class="np-note np-foot">${_t("Типовой год. Слоты, расписание по дням и смены экипажей требуют отдельной проверки.")}</div>`;
    }
    for (const b of panel.querySelectorAll("[data-mode-pick]")) b.setAttribute("aria-pressed",String(b.dataset.modePick===S.mode));
    const grid=panel.querySelector(".np-grid");
    grid.classList.toggle("np-type",S.mode==="type");
    grid.classList.toggle("np-base-grid",S.mode==="base");
    const left=grid.querySelector(".np-input-column");
    const right=grid.querySelector(".np-output-column");
    const html = settings();
    if (keepSettings) grid.dataset.settings=html;
    else if (grid.dataset.settings!==html) {
      grid.dataset.settings=html;
      left.innerHTML=html;
      left.querySelectorAll("[data-lookup]").forEach(bindLookup);
    }
    left.querySelector(".np-lines")?.remove();
    left.insertAdjacentHTML("beforeend",lines(x));
    right.innerHTML=result(x)+compare();
    const rate=grid.querySelector("[data-lease-rate]");
    if (rate) updateLease(rate);
    for (const d of grid.querySelectorAll("details")) if (d.dataset.section) d.open=opened.has(d.dataset.section);
    if(key&&!focus.isConnected)panel.querySelector("["+key+"="+CSS.escape(focus.getAttribute(key))+"]")?.focus({preventScroll:true});
  }
  function changeBase(code,fit=true) {
    if (baseRun) return;
    S.base=code;
    selectMode(S.mode);
    refresh(false,fit);
  }
  function addLine(code,frequency,fit=true) {
    const key=S.base+"-"+code;
    const draft=S.drafts.get(S.base);
    draft.auto=draft.auto.filter(k=>k!==key);
    S.initial[key]=frequency;
    S.held[key]=true;
    refresh(false,fit);
  }
  function pickAirport(icao,event) {
    if (baseRun) return;
    const code=APTS.find(a=>a.icao===icao)?.key;
    if (!code || !allowed(code)) return;
    $("#gpop").style.display="none";
    if (choosingBase) return changeBase(code,false);
    if (code===S.base) return;
    const key=S.base+"-"+code;
    if (preview.network.pairs.some(p=>p.key===key || p.key===netReversePair(key)))
      return netLineCard.show(key,event);
    if (!S.initial[key]) addLine(code,S.min,false);
  }
  function renderMapTools() {
    const editable=S.mode!=="base" && !baseRun;
    mapTools.innerHTML=`<b>${_t("База")} · ${esc(S.base)}</b>
      ${editable?`<div class="nplan-scenarios">
        <button type="button" class="btn" data-map="base" aria-pressed="${choosingBase}">${_t("Сменить базу")}</button>
        <button type="button" class="btn" data-map="line" aria-pressed="${!choosingBase}">${_t("Добавить линии")}</button>
      </div>`:""}
      <span>${baseRun?_t("Считаем сеть…"):choosingBase?_t("Нажмите на аэропорт, чтобы выбрать базу."):_t("Нажмите на аэропорт, чтобы добавить линию.")}</span>`;
  }
  function mapResult(fit=true) {
    const row=answer?.rows[index];
    const draft=!row || !!row.why || row.kind==="unlocked";
    const lines=draft?Object.keys(S.initial).map(key=>({key})):row.lines;
    const pairs=lines.map(({key,via})=>{
      const [a,b]=key.split("-");
      return {a,b,a_icao:netIcao(a),b_icao:netIcao(b),status:"ok",draft,via:via || []};
    });
    preview={airports:[S.base,...pairs.map(p=>p.a===S.base?p.b:p.a)],pairs,
      network:{pairs:pairs.map(p=>({key:p.a+"-"+p.b}))},
      caption:titles[S.mode]+" · "+S.base+" · "+_t("Линий")+" "+pairs.length};
    $("#hdr").textContent=preview.caption;
    if (fit) netFit();
    else drawGlobe();
  }
  document.addEventListener("click",e=>{
    if (!active) return;
    for (const menu of panel.querySelectorAll(".np-menu[open]"))
      if (!menu.contains(e.target)) menu.open=false;
  });
  panel.addEventListener("keydown",e=>{
    const menu=e.target.closest(".np-menu[open]");
    if (e.key==="Escape" && menu) {menu.open=false;menu.querySelector("summary").focus();}
  });
  panel.addEventListener("click",e=>{
    const b=e.target.closest("button"); if(!b||b.disabled)return;
    const d=b.dataset;
    if (d.conv) {
      if (S.convMode===d.conv) return;
      S.convMode=d.conv;
      S.conv=d.conv==="auto"?null:d.conv==="fixed"?1.25:S.customConv??1.25;
      refresh(false,false);
      if (d.conv==="custom") {
        const field=panel.querySelector('[data-key="conv"]');
        field.focus();field.select();
      }
      return;
    }
    if (d.evidence) {
      if (marketMode().evidence===d.evidence) return;
      marketMode().evidence=d.evidence;
      return refresh();
    }
    if (d.rank || d.rankType) {
      if (d.rank) rank=d.rank; else rankType=d.rankType;
      expanded=false;
      const rows=rankedBaseRows();
      if (rows.length && !rows.some(({i})=>i===index)) index=rows[0].i;
      paint(); mapResult(); return;
    }
    if (d.modePick) {
      selectMode(d.modePick);
      return refresh();
    }
    if (d.scenario) {
      const next = answer.rows.findIndex(row=>row.kind===d.scenario && eligible(row));
      if (next<0 || answer.rows[index]?.kind===d.scenario) return;
      index=next; expanded=false; rank="result"; rankType="best";
      paint(); mapResult(); return;
    }
    if (d.choice!==undefined) { index=+d.choice; paint(); mapResult(); return; }
    if (d.lock || d.hold) {
      const key=d.lock || d.hold;
      S.held[key]=!S.held[key];
      refresh();
      if (d.lock) void runBase();
      return;
    }
    if (d.drop) {delete S.initial[d.drop];delete S.held[d.drop];return refresh();}
    if (d.np==="add-line") {
      const dest=$("#np-dest"), freq=$("#np-freq");
      const term=dest.value.trim().toUpperCase();
      const code=APTS.find(a=>a.key===term||a.icao===term)?.key;
      if (!code || !allowed(code) || code===S.base || S.initial[S.base+"-"+code]) {
        dest.setCustomValidity(_t("Выберите другой аэропорт назначения."));dest.reportValidity();return;
      }
      if (!freq.value || !freq.reportValidity()) return;
      return addLine(code,Number(freq.value));
    }
    if (d.remove) {
      const key = S.mode==="base"?"baseTypes":"types";
      S[key] = S[key].filter(t=>t!==d.remove);
      return refresh();
    }
    if (d.np==="start") return runBase();
    if (d.np==="cancel" && baseRun) { baseRun.cancelRequested = true; baseRun.cancelError = false; paint(); return; }
    if (d.np==="excel") return exportBase(b);
    if (d.np==="copy") return publish();
    if (d.np==="retry") return runBase();
    if (d.np==="release" || d.np==="free") {
      for (const key in S.held) S.held[key]=false;
      refresh();
      if (d.np==="release") void runBase();
      return;
    }
    if (d.np==="expand") { expanded=!expanded; paint(); mapResult(); }
    if (d.np==="setup") {panel.querySelector("details").open=true;panel.querySelector("details").scrollIntoView({block:"nearest"});}
  });
  panel.addEventListener("input",e=>{
    if (e.target.hasAttribute("data-lease-rate")) return updateLease(e.target);
  });
  panel.addEventListener("change",e=>{
    const el=e.target,k=el.dataset.key;
    if (el.hasAttribute("data-compare")) {
      const x=answer.rows[index], row=answer.rows[+el.dataset.compare];
      const rows=plansFor(x).filter(r=>r.ac!==row.ac);
      if (el.checked && rows.length<4) rows.push(row);
      comparison.rows=rows;
      paint(true);
      panel.querySelector('[data-compare="'+el.dataset.compare+'"]')?.focus({preventScroll:true});
      return;
    }
    if (el.dataset.freq) {
      if (!el.value || !el.reportValidity()) {el.value=S.initial[el.dataset.freq];return;}
      S.initial[el.dataset.freq]=Number(el.value);
      return refresh(true);
    }
    if (k==="conv" && !el.validity.valid) {
      answer=null;
      paint(true);
      mapResult(false);
      el.reportValidity();
      return;
    }
    if (k==="editorInputs") {
      S.editorInputs=el.checked;
      selectMode(S.mode);
      return refresh(false,false);
    }
    if (k==="noFormulaFares") marketMode().noFormulaFares=el.checked;
    else if (el.type==="checkbox" && k) {
      S[k]=el.checked;
    } else if (k) {
      if (k==="basePax" && el.value==="" && el.validity.valid) S[k]=null;
      else {
        if (!el.value || !el.reportValidity()) {el.value=S[k] ?? "";return;}
        S[k]=Number(el.value);
        if (k==="conv") S.customConv=S.conv;
      }
    } else return;
    refresh(!["allTypes","allCandidates"].includes(k));
  });
  function lineInfo(key) {
    const row = answer?.rows[index];
    const line = row?.lines.find(l=>pair(l.key)===pair(key));
    if (preview?.pairs.some(p=>p.draft && p.a+"-"+p.b===key)) return {message:
      S.initial[pair(key)]+" "+_t("об./нед.")+" · "+_t("Рассчитайте сеть, чтобы увидеть показатели линии.")};
    if (!line) return {message:_t("Линия не входит в этот вариант сети.")};
    return {...line, ac:row.ac, mult:S.mult};
  }
  return {open,close,editor,demandLabel,lineInfo,pickAirport,repaint:paint,get active(){return active;},get preview(){return preview;}};
})();
