// One view of the selected schedule for the globe, editor and picker tables.
const netLineCard = (() => {
  const box = $("#net-line-card");
  const weeks = 365.25 / 7;
  const same = (a,b) => a===b || a===netReversePair(b);
  const number = value => Number.isFinite(value) ? fUpTo1(value) : "—";
  const price = value => Number.isFinite(value) ? number(M(value))+" "+CUR.code : "—";
  const count = value => Number.isFinite(value) ? Math.round(value).toLocaleString(LOCALE) : "—";
  const competitionStatus = {
    observed:_t("Прямые наблюдения"),
    historical:_t("Исторические частоты"),
    partial:_t("Частичные данные")
  };
  const competitionSources = [
    noticePattern("Наблюдения"),
    noticePattern("Наблюдения за {1} дн. только в одну сторону"),
    noticePattern("Наблюдения только в одну сторону"),
    noticePattern("Наблюдения за {1} дн."),
    noticePattern("для {1} использована история"),
    noticePattern("{1} рейсов/мес. в обе стороны, разделено поровну"),
    noticePattern("Частоты неизвестны. Долю ограничивает только заданный предел.")
  ];
  let owner = null;

  function editorLine(key) {
    const p = NET.res?.pairs.find(pair=>same(pair.a+"-"+pair.b,key));
    const n = NET.res?.network;
    const x = n?.pairs.find(pair=>same(pair.key,key));
    if (NET.busy) return {message:_t("Считаем сеть…")};
    if (netFrequencyOff(key)) return {message:_t("Линия выключена")};
    if (!p || NET.dirty) return {message:_t("Рассчитайте сеть, чтобы увидеть показатели линии.")};
    if (p.status!=="ok") return {message:p.reasons.map(reasonText).join(" · ") || _t("нет расчёта")};
    if (!x) return {message:p.legs.some(l=>!l.fare_eur) ? _t("нет цены") : _t("не летается")};
    const flights = 2*x.freq_week*weeks;
    const counts = p.legs.map(l=>l.comp_week).filter(Number.isFinite);
    return {compKind:p.comp_kind, compSrc:p.comp_src,
      comp:counts.length ? counts.reduce((a,b)=>a+b,0)/counts.length : null,
      key:x.key, ac:n.aircraft, f:x.freq_week, seatsPerFlight:x.seats_year/flights,
      marketPax:p.market_pax_month==null ? null : p.market_pax_month*12,
      // pax_month is the threshold at break-even. Use plan traffic for the load factor.
      pax:x.carried_year/flights, fares:p.legs.map(l=>l.fare_eur), conv:x.fare_conv, mult:n.fare_mult,
      v:x.contribution_year, h:flights/2*p.legs.reduce((s,l)=>s+l.block_h,0), detourKm:p.detour_km,
      marketEstimated:["model","adsb"].includes(p.market_kind),
      fareKinds:p.legs.map(l=>l.fare_kind), fareSrc:p.legs.map(l=>l.fare_src)};
  }

  function content(key) {
    const l = networkPicker.active ? networkPicker.lineInfo(key) : editorLine(key);
    const [a,b] = (l.key || key).split("-");
    const heading = `<div class="nl-head"><b id="nl-title">${esc(a)} ↔ ${esc(b)}</b>
      <span>${esc(l.ac || "")}</span><button type="button" aria-label="${escA(_t("Закрыть"))}">×</button></div>`;
    if (l.message) return heading+`<p>${esc(l.message)}</p>`;
    const row = (label,value,cls="") => `<div class="${cls}"><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`;
    const paid = l.fareKinds.every(k=>k==="paid");
    const mixed = l.fareKinds.includes("market") && l.fareKinds.includes("formula");
    function fareRow(i,from,to) {
      const cls = i===0 ? "nl-divider" : "";
      const kind = l.fareKinds[i];
      let source;
      if (kind==="formula") source = _t("Оценка по расстоянию и региону");
      else if (kind==="paid") source = _t("Средний оплаченный тариф по паре") + " · BTS DB1C";
      else if (kind==="paired") source = _t("По обратному рейсу, собственных наблюдений нет");
      else if (kind==="sparse" || (kind==="market" && l.fareSrc[i]?.startsWith("Aviasales ·"))) {
        const dates = l.fareSrc[i]?.match(/^Aviasales · (\d+)/)?.[1];
        source = "Aviasales"+(dates?" · "+_t("дат: {1}").replace("{1}",dates):"")+(kind==="sparse"?" · "+_t("Неполная выборка"):"");
      }
      else if (kind==="input") source = _t("Задано в сценарии");
      else {
        source = _t("Наблюдаемая цена");
        // Older cached legs only have a free-text source. The kind and price
        // never depend on its format. Show the sample size when present.
        const match = l.fareSrc[i]?.match(/Aviasales .*покупка (.+), дат ([0-9]+)$/);
        if (match) source = "Aviasales · "+_t("дат: {1}").replace("{1}",match[2])+" · "+_t(match[1],false);
      }
      return row(_t("Тариф")+" "+from+" → "+to,price(l.fares[i]*(paid?l.conv:1)),cls)
        + `<div class="nl-source${["formula","paired"].includes(kind)?" nl-warn":""}">${esc(source)}</div>`;
    }
    const sold = l.pax*2*l.f*weeks;
    const share = l.marketPax>0 ? sold/l.marketPax : null;
    const fare = (l.fares[0]+l.fares[1])/2*l.conv*l.mult;
    const status = competitionStatus[l.compKind];
    const missingFrequency = l.compKind==="missing";
    const frequency = missingFrequency || !Number.isFinite(l.comp)
      ? "—" : _t("{1} в неделю на сторону").replace("{1}",number(l.comp));
    const rawSource = l.compSrc || (missingFrequency?_t("Частоты неизвестны. Долю ограничивает только заданный предел."):"");
    const sources = rawSource.split(" · ").filter(Boolean)
      .map(part=>part.replace(/^([0-9]+(?:[.][0-9]+)?) (?=рейсов[/]мес[.])/, (_,n)=>number(Number(n))+" "))
      .map(part=>resultText(part,competitionSources,noticeArgument));
    const frequencySource = (missingFrequency?sources:[status,...sources]).join(" · ");
    return heading+`<div class="nl-sub">${l.f} ${_t("об./нед.")} · ${number(l.seatsPerFlight)} ${_t("кресел")} · ${count(l.h)} ${_t("ч/год")}</div>
      <dl>
        ${row(_t("Поток рынка за год"),count(l.marketPax),l.marketEstimated?"nl-est":"")}
        ${row(_t("Пассажиры по плану"),count(sold))}
        ${row(_t("Доля рынка"),share==null?"—":number(share*100)+"%",share>1?"nl-warn":"")}
        ${status||missingFrequency?row(_t("Рейсы конкурентов"),frequency)+`<div class="nl-source${l.compKind==="observed"?"":" nl-warn"}">${esc(frequencySource)}</div>`:""}
        ${row(_t("Загрузка"),number(l.pax/l.seatsPerFlight*100)+"% · "+number(l.pax)+" "+_t("пасс./рейс"))}
        ${fareRow(0,a,b)}${fareRow(1,b,a)}
        ${mixed?`<div class="nl-source nl-warn">${_t("Наблюдения есть только в одну сторону. Разница цен не подтверждена.")}</div>`:""}
        ${row(_t("Средний чек по модели"),price(fare),"nl-divider")}
        <div class="nl-source">${_t("Среднее тарифов")} × ${((paid?1:l.conv)*l.mult).toLocaleString(LOCALE,{maximumFractionDigits:4})}</div>
        ${l.stressFares?row(_t("Чек при снижении тарифов"),price((l.stressFares[0]+l.stressFares[1])/2*l.conv*l.mult)):""}
        ${l.detourKm>0?row(_t("Облёт на рейс"),"+"+number(l.detourKm)+" "+_t("км")):""}
        ${row(_t("Вклад за год"),(l.v>0?"+":"")+number(M(l.v)/1000)+" "+_t("тыс.")+" "+CUR.code,"nl-total"+(l.v<0?" nl-warn":""))}
        ${Number.isFinite(l.stressV)?row(_t("При снижении тарифов"),(l.stressV>0?"+":"")+number(M(l.stressV)/1000)+" "+_t("тыс.")+" "+CUR.code,l.stressV<0?"nl-warn":""):""}
      </dl>
      <div class="nl-sub">${_t("Оба направления. Вклад до лизинга.")}</div>
      ${l.marketEstimated ? `<div class="nl-warn">${_t("* Оценка по модели или частотам рейсов.")}</div>` :
        l.estimated && !l.fareKinds.includes("formula") ? `<div class="nl-warn">${_t("В расчёте есть оценочные данные.")}</div>` : ""}`;
  }

  function highlight(key,on) {
    for (const el of document.querySelectorAll("tr[data-pair],.arc.net[data-pair]")) {
      if (!same(el.dataset.pair,key)) continue;
      el.classList.toggle("sel",on);
      el.querySelector(".nl-open")?.setAttribute("aria-expanded",String(on));
    }
  }
  function close(restore=false) {
    if (box.hidden) return;
    box.hidden = true;
    if (NET.sel) highlight(NET.sel,false);
    NET.sel = null;
    if (restore && owner?.isConnected) owner.focus({preventScroll:true});
    owner = null;
  }
  function show(key,event,row) {
    const repeat = NET.sel && same(NET.sel,key) && !box.hidden;
    close();
    if (repeat) return;
    const rect = (row || event.currentTarget).getBoundingClientRect();
    const x = row && !event.detail ? rect.left+rect.width/2 : event.clientX;
    owner = row?.querySelector(".nl-open");
    NET.sel = key;
    highlight(key,true);
    $("#gpop").style.display = "none";
    box.innerHTML = content(key);
    box.hidden = false;
    const w=box.offsetWidth, h=box.offsetHeight, pad=10;
    const clamp = (v,limit)=>Math.max(pad,Math.min(v,limit-pad));
    // Leave both airports visible. For a tall arc, use space at the side.
    const gap = row ? 10 : 18;
    let left=x-w/2, top=rect.top-gap-h;
    if (top<pad) {
      if (rect.bottom+gap+h<=innerHeight-pad) top=rect.bottom+gap;
      else if (!row && (rect.left>=w+gap+pad || rect.right+w+gap<=innerWidth-pad)) {
        left=rect.left>=w+gap+pad ? rect.left-gap-w : rect.right+gap;
        top=event.clientY-h/2;
      } else {
        const y = row ? (rect.top+rect.bottom)/2 : event.clientY;
        top=y>innerHeight/2 ? rect.top-gap-h : rect.bottom+gap;
      }
    }
    box.style.left = clamp(left,innerWidth-w)+"px";
    box.style.top = clamp(top,innerHeight-h)+"px";
    if (row && !event.detail) box.querySelector("button").focus({preventScroll:true});
  }
  document.addEventListener("click",event=>{
    if (!NET.on || box.contains(event.target)) return;
    if (event.target.closest("#globe [data-pair],#globe [data-pair-hit]")) return;
    const row=event.target.closest("tr[data-pair]");
    if (row && !event.target.closest("input,select,label,a,button:not(.nl-open),.clx"))
      show(row.dataset.pair,event,row);
    else close();
  },true);
  box.addEventListener("click",e=>{ if (e.target.closest("button")) close(true); });
  document.addEventListener("keydown",e=>{
    if (e.key==="Escape" && !box.hidden) {
      e.stopPropagation();
      close(true);
    }
  },true);
  addEventListener("scroll",e=>{ if (!box.hidden && !box.contains(e.target)) close(); },true);
  addEventListener("resize",()=>close());
  $("#globe").addEventListener("pointermove",e=>{ if (e.buttons && !box.hidden && e.currentTarget.hasPointerCapture(e.pointerId)) close(); });
  return {show,close};
})();

function netLineButton(key,label=key) {
  return `<button type="button" class="nl-open" aria-label="${escA(_t("Показатели линии")+" "+key)}" aria-controls="net-line-card" aria-expanded="false"><b>${esc(label)}</b></button>`;
}
