"""Static geography and route data for the FRA article. Only selection needs JS."""
import json
from math import cos, radians, sin
from pathlib import Path

import _report as R
from _report import T, n, e
from flightcostapp.network_case import CITIES, FREQUENCIES

GEO = Path(__file__).resolve().parents[1] / 'routes-2026-11' / 'out'
# Label centres relative to the projected coordinates, in SVG units.
OFFSET = dict(EDI=(-2,-29), OSL=(-46,0), ARN=(40,-18), TLL=(3,32), GOT=(-52,0),
              HAJ=(-65,-24), DUS=(-33,-26), BRU=(-48,1), LUX=(-49,16),
              FRA=(41,12), DRS=(42,-7), KRK=(47,0), BUD=(48,0), GRZ=(47,0),
              ZRH=(45,-15), GVA=(-58,-35), LYS=(-49,4), MRS=(-49,4),
              NCE=(13,34), BLQ=(45,15), VCE=(45,-1))
BEND = dict(GVA=13, LYS=-9, MRS=10, NCE=-12, ZRH=-5, EDI=18,
            ARN=10, OSL=-18, GOT=-6, TLL=14, KRK=-8, VCE=12, BLQ=10)


def project(lat, lon):
    p, d, p0 = map(radians, (lat, lon - 10, 51.5))
    return (310 + 1700*cos(p)*sin(d),
            300 - 1700*(cos(p0)*sin(p)-sin(p0)*cos(p)*cos(d)))


def land():
    # Keep only paths touching the frame. The SVG viewport clips the edges.
    parts = []
    for polygon in json.loads((GEO/'land_europe.json').read_text())['polys']:
        pts = [project(lat, lon) for lon, lat in polygon]
        if any(0 <= x <= 620 and 0 <= y <= 600 for x,y in pts):
            parts.append('M'+' '.join(f'{x:.1f},{y:.1f}' for x,y in pts)+'Z')
    return ''.join(parts)


CSS = """<style>
.framap{display:grid;grid-template-columns:1.15fr 1fr;align-items:center;border:1px solid var(--line);border-radius:10px;overflow:hidden;background:var(--panel);font-variant-numeric:tabular-nums}
.framap .geo{display:block;width:100%;height:auto;background:#0b1216}
.framap .coast{fill:#232c31;stroke:#39464c;stroke-width:1}
.framap .route{stroke:var(--sky);stroke-width:2.1;fill:none;opacity:.65}
.framap .route.active{stroke:var(--aqua-t);stroke-width:5.5;opacity:1}
.framap .hit{fill:none;stroke:transparent;stroke-width:15;cursor:pointer}
.framap .pin{cursor:pointer;outline:none}
.framap .leader{stroke:#94abb6;stroke-width:1.6;opacity:.82;pointer-events:none}
.framap .pin circle{fill:var(--sky);stroke:#0b1216;stroke-width:2}
.framap .pin text{fill:#fff;stroke:#10171b;stroke-width:5;paint-order:stroke;font:600 19px var(--sans);text-anchor:middle}
.framap .pin rect{fill:transparent}
.framap .pin:is(:hover,:focus-visible,[aria-pressed=true]) rect{fill:#0b1216;stroke:var(--aqua-t);stroke-width:2}
.framap .pin[aria-pressed=true] circle{fill:var(--aqua-t);r:10px}
.framap .pin[aria-pressed=true] text{fill:var(--aqua-t)}
.framap .base{pointer-events:none}.framap .base circle{fill:#fff;stroke:#0b1216;stroke-width:3}
.framap .inspector{min-width:0;padding:16px}
.framap .switches{display:flex;gap:8px;margin-bottom:12px}
.framap button{font:inherit;font-size:14px;color:var(--ink);background:var(--raise);border:1px solid var(--line);border-radius:6px;cursor:pointer;padding:7px;flex:1}
.framap button[aria-pressed=true],.framap button:hover{border-color:var(--sky);color:var(--sky-t);background:var(--select)}
.framap .linecard[hidden]{display:none}
.framap .pair{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap}
.framap .pair b{color:var(--ink2)}.framap .pair span{color:var(--dim)}
.framap .stats{display:grid;grid-template-columns:minmax(0,1fr) repeat(2, minmax(0,.69fr));align-items:center;margin-top:8px;font-size:14px}
.framap .stats.single{grid-template-columns:1.45fr 1fr}
.framap .stat{display:grid;grid-column:1/-1;grid-template-columns:subgrid;align-items:center;gap:4px;padding:8px 0;border-top:1px solid var(--line);line-height:1.3}
.framap .stat>span{color:var(--dim)}
.framap .stat>b{text-align:right;font-weight:500;white-space:nowrap}
.framap .stat.key>b{font-weight:600;color:var(--calc)}
.framap .stat>b.loss{color:var(--warn)}
.framap .stat:first-child{border-top:none;font-size:13px}
.framap .stat:first-child b:last-child{color:var(--sky-t)}
.framap .map-delta{font-size:13px;line-height:1.5;color:var(--ink);margin-top:8px;padding:9px 10px;background:var(--select);border-radius:5px}
.framap .map-delta b{color:var(--ink2);white-space:nowrap}
.framap .geo text{user-select:none}
@media(max-width:900px){.framap{grid-template-columns:1fr 1.12fr}.framap .inspector{padding:12px}.framap .stats{font-size:13px}.framap .pin text{font-size:22px}}
@media(max-width:735px){.framap{grid-template-columns:1fr}.framap .geo{max-width:520px;margin:auto}.framap .pin text{font-size:24px}.framap .stat{padding:6px 0}.framap .switches{margin-bottom:8px}}
@media(max-width:385px){.framap .stats:not(.single) .stat:not(:first-child){grid-template-columns:1fr 1fr}.framap .stats:not(.single) .stat:not(:first-child)>span{grid-column:1/-1}.framap .stats:not(.single) .stat>b{text-align:left}.framap .stats:not(.single) .stat:first-child{grid-template-columns:1fr 1fr}.framap .stats:not(.single) .stat:first-child>span{grid-column:1/-1}}
@media print{.framap .switches{display:none}.framap .geo{print-color-adjust:exact}}
</style>"""

SCRIPT = """<script>
(function(){
const root=document.querySelector('#network-map .framap');
function select(code){
  const card=root.querySelector('[data-card="'+code+'"]');
  if(!card)return;
  root.querySelectorAll('[data-card]').forEach(x=>x.hidden=x!==card);
  root.querySelectorAll('[aria-pressed]').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.dest===code)));
  root.querySelectorAll('.route').forEach(x=>x.classList.toggle('active',x.dataset.dest===code));
  root.querySelector('.routes').append(root.querySelector('.route.active'));
}
root.addEventListener('click',e=>{
  const item=e.target.closest('[data-dest]');
  if(item)select(item.dataset.dest);
});
root.addEventListener('keydown',e=>{
  if(e.target.matches('.pin[role=button]')&&(e.key==='Enter'||e.key===' ')){
    e.preventDefault();select(e.target.dataset.dest);
  }
});
document.querySelectorAll('[data-map-link]').forEach(a=>a.addEventListener('click',()=>{
  select(a.dataset.mapLink);
}));
})();
</script>"""


def render(a, b, money, annual):
    coords = {v[5]:project(*v[:2]) for v in json.loads((GEO/'airports.json').read_text()).values()
              if v[5] in OFFSET}
    names = dict(zip(FREQUENCIES, CITIES[R.LANG], strict=True))
    assert set(a)==set(b)==set(names)==set(coords)-{'FRA'}
    assert {k for k in a if a[k]!=b[k]}=={'BRU','HAJ'}
    assert {k:v['f'] for k,v in b.items()}==FREQUENCIES
    x0,y0=coords['FRA']
    pins, paths, hits, leaders, cards, buttons = [], [], [], [], [], []
    for k in sorted(names):
        x,y=coords[k]
        ox,oy=OFFSET[k]
        dx,dy=x-x0,y-y0
        bend=BEND.get(k,0)/(dx*dx+dy*dy)**.5
        d=f'M{x0:.1f},{y0:.1f} Q{x0+dx/2-dy*bend:.1f},{y0+dy/2+dx*bend:.1f} {x:.1f},{y:.1f}'
        chosen=k=='BRU'
        pressed=str(chosen).lower()
        paths.append(f'<path class="route{" active" if chosen else ""}" data-dest="{k}" d="{d}"/>')
        hits.append(f'<path class="hit" data-dest="{k}" d="{d}"/>')
        city=e(names[k])
        reach=1-min(28/abs(ox) if ox else 1, 15/abs(oy) if oy else 1)
        if reach>0:
            leaders.append(f'<path class="leader" d="M{x:.1f} {y:.1f} l{ox*reach:.1f} {oy*reach:.1f}"/>')
        pins.append(f'<g class="pin" role="button" tabindex="0" aria-label="{city} ({k})" aria-pressed="{pressed}" data-dest="{k}" transform="translate({x:.1f} {y:.1f})">'
                    f'<title>{city}</title><circle r="7"/><g transform="translate({ox} {oy})"><rect x="-32" y="-17" width="64" height="34" rx="6"/><text y="7">{k}</text></g></g>')
        if k in ('BRU','HAJ'):
            buttons.append(f'<button type="button" data-dest="{k}" aria-pressed="{pressed}">{city}</button>')
        plans=[a[k],b[k]] if a[k]!=b[k] else [b[k]]
        def row(label, fmt, cls=''):
            cells=''.join(f'<b class="{"loss" if cls=="stress" and p["stressV"]<0 else ""}">{fmt(p)}</b>' for p in plans)
            return f'<div class="stat {cls}"><span>{label}</span>{cells}</div>'
        heading=('<b>'+T('План 1','Plan 1','Plan 1')+'</b><b>'+T('План 2','Plan 2','Plan 2')+'</b>' if len(plans)==2
                 else '<b>'+T('Оба плана','Both plans','Beide Pläne')+'</b>')
        delta=b[k]['v']-a[k]['v']
        note=(T('Разница за год до лизинга','Annual difference before leases','Differenz pro Jahr vor Leasing')+f' <b>{money(delta,sign=True)}</b>'
              if len(plans)==2 else T('На этой линии оба плана совпадают.','Both plans are identical on this route.','Beide Pläne stimmen auf dieser Strecke überein.'))
        cards.append(f'<div class="linecard" data-card="{k}"{"" if chosen else " hidden"}>'
          f'<div class="pair"><b>FRA ↔ {k}</b><span>{city}</span></div>'
          f'<div class="stats{" single" if len(plans)==1 else ""}"><div class="stat"><span>{R.curname()}</span>{heading}</div>'
          +row(T('Оборотов в неделю','Round trips/week','Umläufe pro Woche'),lambda p:n(p['f']))
          +row(T('Пассажиров за рейс','Passengers/flight','Passagiere je Flug'),lambda p:n(p['pax'],1))
          +row(T('Загрузка','Load factor','Auslastung'),lambda p:n(100*p['pax']/170,1)+'%')
          +row(T('Пассажиров за год','Passengers/year','Passagiere pro Jahr'),lambda p:n(annual(p)))
          +row(T('Налёт за год, ч','Block hours/year','Blockstunden/Jahr'),lambda p:n(p['h'],1))
          +row(T('За год до лизинга','Annual, before leases','Pro Jahr vor Leasing'),lambda p:money(p['v'],nc=True),'key')
          +row(T('При снижении тарифов','At lower fares','Bei niedrigeren Tarifen'),lambda p:money(p['stressV'],nc=True),'stress')
          +f'</div><div class="map-delta">{note}</div></div>')
    x,y=OFFSET['FRA']
    hub=f'<g class="pin base" transform="translate({x0:.1f} {y0:.1f})"><circle r="11"/><text x="{x}" y="{y+7}">FRA</text></g>'
    title=T('20 линий из Франкфурта','20 routes from Frankfurt','20 Strecken ab Frankfurt')
    return ('<figure><div class="framap"><svg class="geo" viewBox="0 0 620 600" role="group" aria-label="'+title+'">'
            +f'<path class="coast" d="{land()}"/><g class="routes">'+''.join(paths)+'</g>'+''.join(hits)+''.join(leaders)+''.join(pins)+hub+'</svg>'
            +'<div class="inspector"><div class="switches">'+''.join(buttons)+'</div><div aria-live="polite" aria-atomic="true">'+''.join(cards)+'</div></div></div>'
            +'<figcaption>'+T('Оба направления вместе. Оборот включает рейс туда и обратно. Суммы по линии показаны до оплаты аренды самолётов. На карте соединены аэропорты, фактическая траектория рейса может отличаться.',
              'Both directions combined. One round trip includes two flights. Route figures exclude aircraft leases. Lines connect airports and do not trace actual flight paths.',
              'Beide Richtungen zusammen. Ein Umlauf umfasst Hin- und Rückflug. Streckenergebnisse vor Leasing. Die Linien verbinden Flughäfen und zeigen keine tatsächlichen Flugwege.')
            +' · FlightCost, 26.12.2026 · Natural Earth</figcaption></figure>')
