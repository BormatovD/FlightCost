"""One fictional day at FRA, independent of the financial case. All times local."""
from _report import T

GROUND, TRANSFER = 40, 45
DURATION = dict(HAJ=60, BRU=65, MUC=55, ZRH=55, VIE=90)
# Minutes past midnight, outbound from Frankfurt, followed by a return to FRA.
PLAN = (
    (('HAJ', 360), ('BRU', 570), ('ZRH', 820), ('VIE', 1070)),
    (('MUC', 365), ('VIE', 575), ('HAJ', 845), ('BRU', 1065)),
    (('ZRH', 375), ('MUC', 580), ('VIE', 805), ('MUC', 1075)),
)


def clock(t):
    return f'{t//60:02}:{t%60:02}'


def city(code):
    return dict(HAJ=T('Ганновер','Hanover','Hannover'), BRU=T('Брюссель','Brussels','Brüssel'),
                MUC=T('Мюнхен','Munich','München'), ZRH=T('Цюрих','Zurich','Zürich'),
                VIE=T('Вена','Vienna','Wien'))[code]


def board(i):
    return T('Борт','Aircraft','Flugzeug') + f' {i+1}'


def day(scenario):
    # 0 requested, 1 change the inbound slot alone, 2 negotiate new timings.
    changes = {(0,1):595, (1,1):600, (2,1):605, (1,2):865} if scenario == 2 else {}
    fleet = []
    for i, rotations in enumerate(PLAN):
        trips = []
        for j, (code, start) in enumerate(rotations):
            dep = changes.get((i,j), start)
            arrival = dep + DURATION[code]
            back = arrival + GROUND + (30 if scenario and (i,j)==(0,0) else 0)
            trips.append((code, dep, arrival, back, back + DURATION[code]))
        fleet.append(trips)
    return fleet


def verify():
    for k in range(3):
        fleet = day(k)
        assert len(fleet)==3 and sum(map(len,fleet))==12
        assert {r[0] for row in fleet for r in row}==set(DURATION)
        assert all(360<=a<b<=c-GROUND<d<=1380 for row in fleet for _,a,b,c,d in row)
        gaps = [y[1]-x[4] for row in fleet for x,y in zip(row,row[1:])]
        assert [g for g in gaps if g<GROUND] == ([20] if k==1 else [])
        assert [row[1][1]-fleet[0][0][4] for row in fleet]==([20,25,30] if k==1 else [50,55,60] if k==0 else [45,50,55])
        assert sum(2*DURATION[r[0]] for row in fleet for r in row)==1590
        assert fleet[1][1][4] == (820 if k==2 else 795)
        assert fleet[1][2][4] == (1025 if k==2 else 1005)
        assert fleet[0][2][1]-fleet[0][0][4]>=TRANSFER
    assert min(row[1][1] for row in day(0))-max(row[0][4] for row in day(0))==TRANSFER


CSS = """<style>
.fc-day,.fc-slots,.fc-wave{font-variant-numeric:tabular-nums}
.fc-day .fc-key{margin:8px 0 15px}
.fc-day .fc-pair{margin:12px 0 4px}
.fc-rail{display:flex;position:relative;background:var(--raise);height:46px;border-radius:4px;overflow:hidden}
.fc-leg{position:absolute;display:grid;place-items:center;top:0;bottom:0;background:var(--select);border-radius:4px;
 color:var(--ink2);line-height:1.35;font-size:13px;font-weight:600;align-content:center}
.fc-leg i{position:absolute;bottom:0;height:5px;background:var(--sky)}
.fc-leg i:first-child{left:0}.fc-leg i:last-child{right:0}
.fc-leg .fc-city{font-style:normal}.fc-day .fc-codes,.fc-leg .fc-iata{display:none}.fc-leg small{font-size:13px;font-weight:400}.fc-day .fc-tick{position:relative;font-size:13px;height:20px}.fc-day .fc-tick span{white-space:nowrap;position:absolute;transform:translateX(-50%)}.fc-day .fc-tick span:first-child{transform:none}.fc-day .fc-tick span:last-child{transform:translateX(-100%)}
.fc-day details{margin-top:12px}.fc-day summary{cursor:pointer;color:var(--sky-t)}
.fc-round{display:grid;grid-template-columns:1.05fr 1fr 1fr;gap:6px;border-bottom:1px solid var(--line);padding:5px 0;font-size:13px}
.fc-wave-row{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.fc-stop{background:var(--raise);border-radius:5px;padding:8px;text-align:center;line-height:1.45}
.fc-stop span,.fc-stop b{display:block}.fc-stop span{font-size:13px;color:var(--dim)}
.fc-stop.focus{box-shadow:inset 0 0 0 1px var(--sky);background:var(--select)}
.fc-stop.focus b{color:var(--sky-t)}
.fc-hub{margin:12px auto;text-align:center;font-size:14px}
.fc-hub b{display:block;color:var(--ink2)}
.fc-slots .fc-opt{min-width:0}.fc-slots .fc-experiment{margin:10px 0 0;gap:0 4px}
.fc-slots .fc-link{display:grid;grid-template-columns:minmax(105px,1fr) 1.8fr minmax(110px,1fr);align-items:center;gap:12px;margin:9px 0;font-size:14px}
.fc-link strong{display:block}.fc-link small{display:block;color:var(--dim);font-size:13px}
.fc-link .fc-meter{position:relative;height:16px}.fc-link .fc-meter:after{content:"";position:absolute;left:75%;top:0;bottom:0;border-left:2px solid var(--ink2)}
.fc-link .short{color:var(--warn)}.fc-link .short-bar{background:var(--warn)}
.fc-slots .fc-result{font-weight:400}.fc-slots .fc-detail{margin:6px 0}
@media(max-width:730px){.fc-leg small,.fc-leg .fc-city{display:none}.fc-leg .fc-iata,.fc-day .fc-codes{display:block}.fc-codes span{display:inline-block;margin-right:8px}.fc-slots .fc-detail span{display:block}.fc-slots .fc-detail em{display:none}.fc-rail{height:36px}.fc-stop{padding:7px 2px;font-size:13px}.fc-wave-row{gap:4px}
.fc-slots .fc-link{grid-template-columns:1fr 1fr;gap:4px}.fc-link .fc-meter{grid-row:2;grid-column:1/-1;height:10px}.fc-link>div:last-child{text-align:right}
.fc-round{grid-template-columns:1fr 1fr}.fc-round>:first-child{grid-column:1/-1}.fc-day .fc-tick span:nth-child(even){display:none}}
@media(max-width:390px){.fc-wave .fc-stop span{font-size:12px}.fc-wave .fc-stop{overflow-wrap:normal}.fc-day .fc-pair{font-size:13px}}
@media print{.fc-slots .fc-opt{break-inside:avoid}.fc-slots .fc-opt+.fc-opt{margin-top:16px}}
</style>"""


def schedule():
    verify()
    s = ['<figure class="fc-box fc-day"><strong>'+T('Три A320 во Франкфурте · 24 рейса','Three A320s in Frankfurt · 24 flights','Drei A320 in Frankfurt · 24 Flüge')+'</strong>']
    s.append('<div class="fc-key"><span><i style="background:var(--sky)"></i>'+T('Рейс','Flight','Flug')+'</span><span><i style="background:var(--select)"></i>'+T('Стоянка в другом городе','Stop away from base','Aufenthalt am Ziel')+'</span><span><i style="background:var(--raise)"></i>'+T('Во Франкфурте','In Frankfurt','In Frankfurt')+'</span></div>')
    for i,row in enumerate(day(0)):
        hours,mins = divmod(sum(2*DURATION[r[0]] for r in row),60)
        total = str(hours)+T(' ч',' h',' Std.')+(f' {mins}'+T(' мин',' min',' Min.') if mins else '')
        s.append(f'<div class="fc-pair"><b>{board(i)} · {clock(row[0][1])}–{clock(row[-1][4])}</b><span>'+T('Налёт','Block time','Blockzeit')+f' {total}</span></div><div class="fc-rail">')
        for code,a,b,c,d in row:
            interval = clock(a)+'–'+clock(d)
            width = (b-a)*100/(d-a)
            s.append(f'<div class="fc-leg" title="{city(code)} · {interval}" style="left:{(a-360)/10.2:.4f}%;width:{(d-a)/10.2:.4f}%"><i style="width:{width:.3f}%"></i><span class="fc-city">{city(code)}</span><span class="fc-iata">{code}</span><small>{interval}</small><i style="width:{width:.3f}%"></i></div>')
        s.append('</div>')
    s.append('<div class="fc-tick">'+''.join(f'<span style="left:{(h-6)*100/17:.4f}%">{h:02}:00</span>' for h in (6,9,12,15,18,21,23))+'</div>')
    s.append('<div class="fc-codes fc-detail">'+''.join(f'<span>{code} · {city(code)}</span>' for code in DURATION)+'</div>')
    s.append('<details><summary>'+T('Время вылета и прилёта всех 24 рейсов','Departure and arrival times for all 24 flights','Abflug und Ankunft aller 24 Flüge')+'</summary>')
    for i,row in enumerate(day(0)):
        s.append(f'<div class="fc-rule"><strong>{board(i)}</strong></div>')
        for code,a,b,c,d in row:
            s.append(f'<div class="fc-round"><b>{city(code)} · {code}</b><span>FRA → {code} <b>{clock(a)}–{clock(b)}</b></span><span>{code} → FRA <b>{clock(c)}–{clock(d)}</b></span></div>')
    s.append('</details><figcaption>'+T('Учебный пример, местное время. Каждый блок начинается вылетом из Франкфурта и заканчивается возвращением. Два голубых отрезка внизу показывают полёт туда и обратно.',
        'Illustrative local times. Each block runs from departure at Frankfurt to the return there. The two blue segments below mark the outbound and return flights.',
        'Beispiel in Ortszeit. Jeder Block reicht vom Abflug in Frankfurt bis zur Rückkehr. Die beiden blauen Striche unten zeigen Hin- und Rückflug.')+'</figcaption></figure>')
    return ''.join(s)


def wave():
    s = ['<figure class="fc-box fc-wave">']
    for j in (0,1):
        stops = sorted((row[j][1 if j else 4],i,row[j][0]) for i,row in enumerate(day(0)))
        s.append('<div class="fc-wave-row">')
        for t,i,code in stops:
            path = code+' → FRA' if not j else 'FRA → '+code
            cls = ' focus' if code in ('HAJ','VIE') else ''
            s.append(f'<div class="fc-stop{cls}"><span>{board(i)}</span><b>{clock(t)}</b>{city(code)}<span>{path}</span></div>')
        s.append('</div>')
        if not j:
            s.append('<div class="fc-hub"><b>↓ '+T('Пересадка во Франкфурте','Change in Frankfurt','Umstieg in Frankfurt')+' ↓</b>'+T('Из Ганновера в Вену · 08:40 → 09:35 · 55 минут','Hanover to Vienna · 08:40 → 09:35 · 55 minutes','Hannover nach Wien · 08:40 → 09:35 · 55 Minuten')+'</div>')
    return ''.join(s)+'<figcaption>'+T('Сверху показано время прилёта, снизу — вылета. Голубым выделен путь пассажира. Номер борта помогает проследить, куда полетит сам самолёт.',
        'Arrivals above, departures below. Blue marks the passenger’s journey. Aircraft numbers show where each plane goes next.',
        'Oben die Ankünfte, unten die Abflüge. Blau markiert die Reise des Passagiers. Die Flugzeugnummer zeigt, wohin die Maschine weiterfliegt.')+'</figcaption></figure>'


def slots():
    labels = [T('Запросили 08:40','Requested 08:40','08:40 beantragt'),
              T('Предложили 09:10','Offered 09:10','09:10 angeboten'),
              T('Перенесли вылеты','Revised departures','Abflüge verlegt')]
    results = [
        T('До вылета в Брюссель у первого борта 50 минут. Подготовка займёт 40. У пассажиров на Вену остаётся 10 минут сверх минимума.',
          'Aircraft 1 has 50 minutes before Brussels and needs 40 to turn around. Vienna passengers have 10 minutes to spare.',
          'Flugzeug 1 hat vor Brüssel 50 Minuten und braucht davon 40 für die Abfertigung. Für Reisende nach Wien bleiben 10 Minuten Puffer.'),
        T('К 09:30 первый борт ещё не готов. В Вену и Мюнхен самолёты могут улететь вовремя, но пассажирам из Ганновера не хватит времени на пересадку.',
          'Aircraft 1 is not ready at 09:30. Vienna and Munich can depart on time, but passengers from Hanover have too little time to connect.',
          'Flugzeug 1 ist um 09:30 noch nicht bereit. Die Flüge nach Wien und München können pünktlich starten, doch für Reisende aus Hannover reicht die Umsteigezeit nicht.'),
        T('Все три пересадки снова укладываются в расписание. На Брюссель запаса нет. Для Вены остаётся 5 минут, для Мюнхена 10.',
          'All three connections meet the minimum. Brussels has no buffer, Vienna has 5 minutes and Munich has 10.',
          'Alle drei Anschlüsse erfüllen die Vorgabe. Für Brüssel bleibt kein Puffer, für Wien bleiben 5 Minuten, für München 10.')]
    s=['<figure class="fc-box fc-slots"><strong>'+T('Успеют ли пассажиры из Ганновера?','Can passengers from Hanover connect?','Reicht die Zeit zum Umsteigen aus Hannover?')+'</strong><div class="fc-experiment">']
    unit=T(' мин',' min',' Min.')
    for k,label in enumerate(labels):
        fleet = day(k)
        arr = fleet[0][0][4]
        s.append(f'<input type="radio" name="fra-slot" id="slot{k}" {"checked" if not k else ""}><label for="slot{k}">{label}</label><div class="fc-opt">')
        s.append('<div class="fc-detail"><span>'+T('Прилёт из Ганновера','Arrival from Hanover','Ankunft aus Hannover')+' · '+clock(arr)+'</span><em> &nbsp; / &nbsp; </em><span>'+T('Первый борт готов','Aircraft 1 ready','Flugzeug 1 bereit')+' · '+clock(arr+GROUND)+'</span></div>')
        for i,row in enumerate(fleet):
            code,dep,*_ = row[1]
            gap = dep-arr
            delta = gap-TRANSFER
            label = (T('Не хватает ','Short by ','Es fehlen ') if delta<0 else T('Запас ','Buffer ','Puffer '))+str(abs(delta))+unit
            s.append(f'<div class="fc-link"><div><strong>{clock(dep)} · {city(code)}</strong><small>{board(i)}</small></div>'
                     f'<div class="fc-meter"><div class="fc-piece{" short-bar" if delta<0 else ""}" style="width:{gap/60*100:.3f}%"></div></div>'
                     f'<div><strong>{gap}{unit}</strong><small class="{"short" if delta<0 else ""}">{label}</small></div></div>')
        s.append('<div class="fc-result">'+results[k]+'</div></div>')
    return ''.join(s)+'</div><figcaption>'+T('Выберите вариант расписания. Длина полосы показывает время между рейсами. Белая риска — 45 минут, которые мы отвели на пересадку. Оранжевым отмечены слишком короткие пересадки.',
        'Choose a timetable. Bars show time between flights. The white mark is our assumed 45-minute minimum. Orange means the connection is too short.',
        'Flugplan wählen. Die Balken zeigen die Umsteigezeit, der weiße Strich unsere Vorgabe von 45 Minuten. Orange markiert zu kurze Anschlüsse.')+'</figcaption></figure>'
