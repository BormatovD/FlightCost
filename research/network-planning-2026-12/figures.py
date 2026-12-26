"""Inline SVG and responsive diagrams for the three editions."""
from itertools import combinations
from _report import T, n, e

CSS = """<style>
.fc-books{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}
.fc-books a{display:block;color:var(--sky-t);border:1px solid var(--line);border-radius:6px;padding:8px 12px;text-decoration:none}
.fc-books a:hover,.fc-books a:focus-visible{border-color:var(--sky);background:var(--select)}
@media(max-width:640px){.fc-books a{width:100%;text-align:center}}
.fc-contents{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:13px;border-bottom:1px solid var(--line);padding-bottom:9px;margin:10px 0}
.wrap .meta{margin:0 0 8px}.doc .wrap{padding-top:14px}.wrap .fc-net .fc-box{padding:10px 12px}.wrap .fc-net svg{max-width:268px}
.wrap{max-width:1060px}.wrap section{padding-top:24px}.wrap h2{line-height:1.26}
.wrap p{margin:10px 0 13px}.wrap .lede{font-size:16px}
.wrap figure{margin:16px 0 22px}.wrap figcaption,.fc-detail{font-size:13px;color:var(--dim);line-height:1.5;margin:8px 0}
.fc-net,.fc-half{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.fc-half{grid-template-columns:repeat(2,minmax(0,1fr))}
.fc-box{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:14px;min-width:0}
.fc-box strong{color:var(--ink2)}.fc-box svg{display:block;width:100%;margin:6px auto;max-width:380px}
.fc-box .fc-detail{margin:3px 0}.fc-route{color:var(--sky-t);font-weight:600;font-size:13px}
.fc-box svg text{font:600 13px var(--sans);fill:var(--ink2)}
.fc-box .fc-n{display:block;font-variant-numeric:tabular-nums;font-weight:600}
.fc-key{display:flex;flex-wrap:wrap;gap:4px 20px;font-size:13px;margin:6px 0}
.fc-key i{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:6px}
.fc-track{display:flex;position:relative;overflow:hidden;border-radius:5px;height:28px;background:var(--raise)}
.fc-tick{display:flex;justify-content:space-between;font-size:12px;color:var(--dim);font-variant-numeric:tabular-nums;margin:4px 0}
.fc-piece{background:var(--sky);color:var(--bg)}
.fc-pair{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:14px;flex-wrap:wrap;margin:9px 0 5px}
.fc-pair b,.fc-value{font-variant-numeric:tabular-nums;color:var(--ink2);font-weight:600}
.fc-meter{height:12px;background:var(--raise);display:flex;border-radius:3px;overflow:hidden}
.fc-rule{border-top:1px solid var(--line);margin:14px 0;padding-top:10px}
.fc-experiment label{cursor:pointer;display:inline-block;padding:6px 12px;border:1px solid var(--line);border-radius:6px;font-size:14px;margin:0 3px 8px 0}
.fc-experiment input{position:absolute;opacity:0;width:1px;height:1px}
.fc-experiment input:checked+label{border-color:var(--sky);background:var(--select);color:var(--ink2)}
.fc-experiment input:focus-visible+label{outline:2px solid var(--sky)}
.fc-experiment input:not(:checked)+label+.fc-opt{display:none}
.fc-experiment{display:flex;flex-wrap:wrap}.fc-opt{order:2;width:100%}
.fc-result{font-weight:600;margin:8px 0 0}.fc-axis{position:relative;background:var(--raise);height:14px;border-radius:3px}
.fc-axis:after{content:"";position:absolute;left:8%;top:-3px;bottom:-3px;border-left:1px solid var(--ink)}
.fc-axis i{position:absolute;top:0;bottom:0;background:var(--sky);min-width:2px}
.fc-axis .fc-neg{background:var(--dim)}
.fc-cta{background:var(--sky);color:var(--bg);display:inline-block;padding:8px 14px;border-radius:6px;font-weight:600;text-decoration:none}
.wrap td:not(:first-child),.wrap th:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}
.wrap tr:last-child td{font-weight:600;background:var(--raise)}
.wrap .formula{font:inherit;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.wrap .bar{grid-template-columns:140px minmax(0,1fr) 190px}
@media(max-width:820px){.fc-net{grid-template-columns:1fr}.fc-net .fc-box{display:grid;grid-template-columns:1fr 1fr;align-content:center;align-items:center;column-gap:12px}.fc-box svg{grid-row:1/5;grid-column:1}.fc-net .fc-box>*:not(svg){grid-column:2}}
@media(max-width:640px){.fc-half{grid-template-columns:1fr}.wrap .bar{grid-template-columns:1fr auto;gap:5px}.bar .track{grid-row:2;grid-column:1/-1}.wrap{overflow-wrap:anywhere}.fc-box{padding:12px}}
@media(max-width:510px){.fc-net .fc-box{display:block}.fc-net .fc-box svg{max-width:290px}}
@media print{.fc-experiment .fc-opt{display:block!important}.fc-box,figure{break-inside:avoid}.fc-experiment label{display:none}}
</style>"""


def networks():
    # The same passenger journey is highlighted in each of the three networks.
    names = dict(HAJ=T('Ганновер','Hanover','Hannover'),BRU=T('Брюссель','Brussels','Brüssel'),
                 FRA=T('Франкфурт','Frankfurt','Frankfurt'),MUC=T('Мюнхен','Munich','München'),
                 ZRH=T('Цюрих','Zurich','Zürich'),VIE=T('Вена','Vienna','Wien'))
    coords = [
        [(68,38),(43,105),(211,38),(237,105),(68,173),(211,173)],
        [(62,36),(43,131),(144,104),(218,36),(144,178),(237,131)],
        [(47,36),(47,171),(92,104),(188,104),(233,36),(233,171)]]
    paths=[(0,5),(0,2,5),(0,2,3,5)]
    routes=[list(combinations(range(6),2)),[(2,k) for k in (0,1,3,4,5)],[(0,2),(1,2),(2,3),(3,4),(3,5)]]
    headings=[T('Все города напрямую','Every pair nonstop','Alle Städte direkt'),T('Один хаб','One hub','Ein Drehkreuz'),T('Два хаба','Two hubs','Zwei Drehkreuze')]
    captions=[T('15 линий · без пересадки','15 routes · nonstop','15 Strecken · direkt'),
              T('5 линий · одна пересадка','5 routes · one connection','5 Strecken · einmal umsteigen'),
              T('5 линий · две пересадки','5 routes · two connections','5 Strecken · zweimal umsteigen')]
    panels=[]
    for idx,points in enumerate(coords):
        edges=routes[idx]
        assert len(edges)==len(set(tuple(sorted(pair)) for pair in edges))
        def line(i,j,active=False):
            x,y=points[i]
            u,v=points[j]
            col='var(--sky)' if active else 'var(--dim)'
            return f'<line x1="{x}" y1="{y}" x2="{u}" y2="{v}" stroke="{col}" stroke-width="{3.5 if active else 1.4}" opacity="{1 if active else .5}"/>'
        path=paths[idx]
        svg=''.join(line(*a) for a in edges)+''.join(line(i,j,True) for i,j in zip(path,path[1:]))
        for i,(code,(x,y)) in enumerate(zip(names,points)):
            hub=idx>0 and i==2 or idx==2 and i==3
            col='var(--sky)' if i in path else 'var(--dim)'
            if hub:svg+=f'<circle cx="{x}" cy="{y}" r="11" fill="var(--panel)" stroke="{col}" stroke-width="2"/>'
            pos=y-16 if y<70 else y+26
            svg+=f'<circle cx="{x}" cy="{y}" r="6.5" fill="{col}" stroke="var(--panel)" stroke-width="2"/>'
            svg+=f'<text x="{x}" y="{pos}" text-anchor="middle" stroke="var(--panel)" stroke-width="4" paint-order="stroke">{names[code]}</text>'
        route=' → '.join(list(names)[i] for i in path)
        flights = f'{2*len(edges)} ' + T('рейсов в день','flights a day','Flüge am Tag')
        panels.append(f'<div class="fc-box"><strong>{headings[idx]}</strong><svg viewBox="0 0 280 218" role="img" aria-label="{e(route)}">{svg}</svg><div class="fc-route">{route}</div><div class="fc-detail">{captions[idx]}</div><div class="fc-n">{flights}</div></div>')
    return '<figure><div class="fc-net">'+''.join(panels)+'</div><figcaption>'+T(
        'Голубым показан путь пассажира из Ганновера в Вену. Двойной круг обозначает хаб. Серые линии показывают остальные прямые рейсы. Схемы условные, расстояния не в масштабе.',
        'Blue shows a passenger travelling from Hanover to Vienna. Double circles mark hubs. Grey lines are other nonstop services. Illustrative networks, not to scale.',
        'Blau zeigt die Reise von Hannover nach Wien. Doppelkreise markieren Drehkreuze, graue Linien weitere Direktflüge. Beispiele ohne Maßstab.')+'</figcaption></figure>'


def hours():
    return '<figure class="fc-box"><strong>'+T('Год одного A320','One A320 over a year','Ein Jahr mit einem A320')+'</strong><div class="fc-pair"><span>'+T('В плане','Planned','Geplant')+f' · {n(3600)}</span><span>'+T('Резерв','Reserve','Reserve')+f' · {n(400)}</span></div><div class="fc-track"><div class="fc-piece" style="width:90%"></div></div><figcaption>'+T(
        f'Из {n(4000)} часов на борт оставляем 10% на случай сбоев. На рейсы трёх самолётов остаётся 3 × {n(3600)} = {n(10800)} часов в год.',
        f'We hold back 10% of {n(4000)} hours per aircraft for disruptions. The three aircraft have 3 × {n(3600)} = {n(10800)} hours a year for flights.',
        f'Wir halten 10 % von {n(4000)} Stunden je Flugzeug für Störungen frei. Für die Flüge aller drei Maschinen bleiben 3 × {n(3600)} = {n(10800)} Stunden im Jahr.')+'</figcaption></figure>'


def cabins(plans):
    panels=[]
    for name,pair in plans:
        items=[]
        for row in pair:
            count=row['pax']
            cells=[]
            for j in range(170):
                # Seat count, not the physical cabin layout.
                x,y=3+9*(j//6),3+9*(j%6)+5*(j%6>=3)
                color='var(--sky)' if j<round(count) else 'var(--line)'
                cells.append(f'<rect x="{x}" y="{y}" width="7" height="7" rx="1.5" fill="{color}"/>')
            label=T(f'{row["f"]} об./нед.',f'{row["f"]} trips/week',f'{row["f"]} Umläufe/Woche')
            value=f'{n(count,1)} / 170 · {n(count*100/170,1)}%'
            items.append(f'<div class="fc-pair"><span>{label}</span><b>{value}</b></div><svg viewBox="0 0 266 63" role="img" aria-label="{label} · {value}">{"".join(cells)}</svg>')
        panels.append(f'<div class="fc-box"><strong>{name}</strong>{"".join(items)}</div>')
    return '<figure><div class="fc-half">'+''.join(panels)+'</div><figcaption>'+T(
        'Каждая клетка — одно из 170 кресел. Голубым показано среднее число пассажиров на рейс с округлением до человека. Модельный год, доля рынка до 15%.',
        'Each square is one of 170 seats. Blue shows average passengers per flight rounded to the nearest person. Model year with a 15% market share cap.',
        'Jedes Kästchen steht für einen von 170 Sitzen. Blau zeigt die durchschnittliche Zahl der Fluggäste pro Flug, auf ganze Personen gerundet. Modelljahr mit höchstens 15 % Marktanteil.')+'</figcaption></figure>'


def sensitivity(series,fmt):
    head=T('Доля рынка','Market share cap','Maximaler Marktanteil')
    title=T('Разница за год при выборе Брюсселя','Annual difference if Brussels is chosen','Jährlicher Unterschied bei Wahl von Brüssel')
    rows=[]
    for key,vals in series.items():
        val=vals['net']
        w=abs(val)/3000000*92
        label=n(float(key),int('.' in key))+'%'
        rows.append(f'<div class="fc-pair"><span>{head} · {label}</span><b>{fmt(val)}</b></div><div class="fc-axis"><i class="{"fc-neg" if val<0 else ""}" style="left:{8-w if val<0 else 8}%;width:{w}%"></i></div>')
    return '<figure class="fc-box"><strong>'+title+'</strong>'+''.join(rows)+'<figcaption>'+T(
      'Справа от нуля выгоднее пятый оборот в Брюссель, слева — четвёртый в Ганновер. Для каждого ограничения пересчитаны те же два плана. Источник — FlightCost, 26 декабря 2026 года.',
      'Right of zero favours the fifth Brussels trip. Left favours the fourth Hanover trip. We recalculated both fixed plans for each cap. FlightCost, 26 December 2026.',
      'Rechts von null lohnt sich der fünfte Umlauf nach Brüssel, links der vierte nach Hannover. Beide festen Pläne wurden für jede Obergrenze neu berechnet. FlightCost, 26. Dezember 2026.')+'</figcaption></figure>'
