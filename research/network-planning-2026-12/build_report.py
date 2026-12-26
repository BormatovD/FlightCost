"""Build the three local editions from a frozen, aggregate-only case."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _report as R
import figures as fig
import timetable
import route_map
from _report import T, n, money

CASE = json.loads((HERE / 'out/case.json').read_text())
A, B = CASE['market'], CASE['economic']
Y = 365.25 / 7
SLUG = HERE.name


def table(head, rows):
    th = ''.join(f'<th scope="col">{v}</th>' for v in head)
    body = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in row) + '</tr>' for row in rows)
    return f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def ref(i):
    return f' <sup class="cite"><a href="#src{i}">[{i}]</a></sup>'


def build():
    lang = R.LANG
    title = R.article_title(SLUG).split(' · ')[0]
    h, g = (plan['lines']['HAJ'] for plan in (A, B))
    b, c = (plan['lines']['BRU'] for plan in (A, B))
    assert h['f'] == b['f'] == 4 and g['f'] == 3 and c['f'] == 5
    dh, db = g['v']-h['v'], c['v']-b['v']
    delta, stress = B['v']-A['v'], B['stressV']-A['stressV']
    assert abs(dh + db - delta) < .01
    lost = dh / (g['risk'] * 10)
    ha, br = T('Ганновер','Hanover','Hannover'), T('Брюссель','Brussels','Brüssel')
    hrs = T('ч','h','Std.')
    def annual(l):
        return l['pax'] * 2 * l['f'] * Y
    def m(v, d=0, sign=False, nc=False):
        # Keep the original value when switching currencies in large amounts.
        return money(v,d=d,sign=sign,nc=nc).replace(f'data-v="{v:.6g}"',f'data-v="{v:.8f}"')
    def plus(v):
        return m(v,sign=True)
    def pct(v):
        return n(v*100,1)+'%'
    def section(ru,en,de,anchor=""):
        attr = f' id="{anchor}"' if anchor else ""
        return f'</section><section{attr}><h2>{T(ru,en,de)}</h2>'
    def p(ru,en,de,src=None):
        return '<p>'+T(ru,en,de)+(ref(src) if src else '')+'</p>'
    url=f'/{lang}/calc?mode=net&amp;pick=fleet&amp;cur=EUR&amp;case=fra-3-a320&amp;evidence=strict'
    prior=f'/{lang}/research/network-2026-10'
    data = json.loads((HERE / 'out/illustrations.json').read_text())
    parts = [R.ARTICLE_CSS, fig.CSS, timetable.CSS, route_map.CSS]
    add = parts.append
    def text(*args,src=None):
        add(p(*args,src=src))
    def chapter(*args, anchor=''):
        add(section(*args, anchor=anchor))
    add('<p class="meta">FlightCost Research · '+T('26 декабря 2026 года','26 December 2026','26. Dezember 2026')+'</p>')
    add(f'<h1>{title}</h1>')
    add(R.calc_badge(SLUG))
    links = [('schedule', T('Расписание','Schedule','Flugplan')),
             ('connections', T('Пересадки','Connections','Anschlüsse')),
             ('slots', T('Слоты','Airport slots','Slots')),
             ('costs', T('Стоимость рейса','Flight costs','Flugkosten')),
             ('frankfurt', T('Ганновер или Брюссель','Hanover or Brussels','Hannover oder Brüssel')),
             ('network-map', T('Карта сети','Route map','Streckenkarte')),
             ('calculator', T('Повторить расчёт','Try the calculation','Nachrechnen'))]
    add('<nav class="fc-contents" aria-label="'+T('В статье','In this article','In diesem Artikel')+'">'+
        ''.join(f'<a href="#{key}">{label}</a>' for key,label in links)+'</nav>')
    text('У авиакомпании три самолёта. Она хочет связать шесть городов. Можно ли каждый день летать из любого города в любой другой без пересадки?',
         'An airline has three aircraft and wants to connect six cities. Can it offer a daily nonstop flight between every pair of cities?',
         'Eine Fluggesellschaft hat drei Flugzeuge und möchte sechs Städte verbinden. Kann sie jeden Tag von jeder Stadt aus alle anderen ohne Umsteigen anfliegen?')
    text('Начнём с Ганновера. Из него нужно открыть пять линий. Из Брюсселя ещё четыре, потому что линию в Ганновер мы уже посчитали. Дальше остаются три, две и одна. Всего <b>15 линий</b>. Вместе они составляют маршрутную сеть авиакомпании.',
         'Start in Hanover. It needs five routes. Brussels needs four more because we have already counted the route to Hanover. Then we add three, two and one. These <b>15 routes</b> make up the airline’s network.',
         'Wir beginnen in Hannover mit fünf Strecken. Für Brüssel kommen vier hinzu, denn die Strecke nach Hannover haben wir schon gezählt. Dann folgen drei, zwei und eine. Diese <b>15 Strecken</b> bilden zusammen das Streckennetz der Fluggesellschaft.')
    text('С пересадками для тех же шести городов хватит пяти линий. Сравним три варианта. На каждой линии поставим один рейс туда и один обратно в день.',
         'With connections, five routes can link the same six cities. Let’s compare three networks with one flight each way per route every day.',
         'Mit Umsteigen reichen fünf Strecken für dieselben sechs Städte. Wir vergleichen drei Netze mit täglich einem Flug je Strecke und Richtung.')
    add(fig.networks())
    add('<section><h2>'+T('Хватит ли трёх самолётов на 15 линий?','Can three aircraft cover 15 routes?','Reichen drei Flugzeuge für 15 Strecken?')+'</h2>')
    text('На первой схеме нужно выполнить <b>30 рейсов в день</b>. Допустим, летать можно с 06:00 до 23:00. Для простоты отведём на каждый рейс полтора часа, а между рейсами ещё 40 минут, чтобы высадить пассажиров, подготовить салон и принять следующих.',
         'The first network needs <b>30 flights a day</b>. Suppose flights can operate from 06:00 to 23:00. Allow 90 minutes per flight and 40 minutes between flights for passengers to get off, the cabin to be prepared and the next passengers to board.',
         'Für das erste Netz brauchen wir <b>30 Flüge am Tag</b>. Nehmen wir an, wir dürfen von 06:00 bis 23:00 Uhr fliegen. Für jeden Flug rechnen wir mit 90 Minuten und dazwischen mit 40 Minuten für das Aussteigen, die Vorbereitung der Kabine und das Einsteigen.')
    text('Самолёт, который вылетел в 06:00, закончит восьмой рейс в 22:40. На сами рейсы уйдёт 12 часов, на семь остановок между ними ещё 4 часа 40 минут. Девятый рейс уже не поместится.',
         'An aircraft starting at 06:00 finishes its eighth flight at 22:40. The eight flights take 12 hours and the seven stops take another 4 hours and 40 minutes. There is no time for a ninth flight.',
         'Startet ein Flugzeug um 06:00 Uhr, endet sein achter Flug um 22:40 Uhr. Die acht Flüge dauern 12 Stunden, die sieben Bodenaufenthalte zusammen 4 Stunden und 40 Minuten. Für einen neunten Flug reicht die Zeit nicht.')
    text('Даже без задержек три самолёта успеют выполнить максимум <b>3 × 8 = 24 рейса</b>. На оставшиеся шесть рейсов самолётов не хватит. Придётся взять как минимум четвёртый самолёт, летать по некоторым линиям реже или предложить пассажирам пересадку.',
         'Even without delays, three aircraft can fly at most <b>3 × 8 = 24 flights</b>. That leaves six flights uncovered. The airline would need at least a fourth aircraft, fewer flights on some routes or connecting services.',
         'Selbst ohne Verspätungen schaffen drei Flugzeuge höchstens <b>3 × 8 = 24 Flüge</b>. Für sechs Flüge fehlt ein Flugzeug. Die Airline braucht mindestens eine vierte Maschine, muss manche Strecken seltener bedienen oder Umsteigeverbindungen anbieten.')
    text(f'Сколько стоит четвёртый самолёт? По ставке из нашего расчёта для Франкфурта одна только аренда A320 обойдётся в <b>{m(B["lease"])} в месяц</b>. Добавим расходы на экипаж, топливо и обслуживание в аэропортах. Окупятся ли эти затраты за счёт билетов, которые мы продадим благодаря прямым рейсам?',
         f'What would a fourth aircraft cost? At the rate used in our Frankfurt example, leasing one A320 costs <b>{m(B["lease"])} a month</b>. Crew, fuel and airport services cost extra. How many tickets could the airline sell on these flights?',
         f'Was kostet die vierte Maschine? Allein das Leasing eines A320 kostet nach den Annahmen unseres Frankfurter Beispiels <b>{m(B["lease"])} im Monat</b>. Hinzu kommen Kosten für Besatzung, Treibstoff und Abfertigung. Wie viele Tickets könnte die Airline für diese Flüge verkaufen?',src=3)
    chapter('Зачем лететь через Франкфурт','Why connect in Frankfurt?','Warum in Frankfurt umsteigen?')
    text('Предположим, из Ганновера в каждый из пяти городов сегодня хотят улететь по 20 человек. Для прямого сообщения понадобится пять рейсов из Ганновера. На каждом полетят всего 20 пассажиров.',
         'Suppose 20 people in Hanover want to travel to each of the other five cities today. In the first network, five flights leave Hanover with 20 passengers each.',
         'Angenommen, heute wollen von Hannover aus jeweils 20 Personen in jede der fünf anderen Städte fliegen. Im ersten Netz starten in Hannover fünf Flüge mit je 20 Passagieren.')
    text('По второй схеме все 100 человек могут вылететь из Ганновера одним рейсом. Во Франкфурте 20 закончат поездку, а остальные 80 пересядут на рейсы в Брюссель, Мюнхен, Цюрих и Вену. Аэропорт, где авиакомпания организует такие пересадки, называют <b>хабом</b>.',
         'In the second network, all 100 can leave Hanover on one flight. In Frankfurt, 20 finish their journey and the other 80 change planes for Brussels, Munich, Zurich and Vienna. An airport where an airline arranges such connections is a <b>hub</b>.',
         'Im zweiten Netz können alle 100 mit einem Flug in Hannover starten. Für 20 endet die Reise in Frankfurt. Die übrigen 80 steigen nach Brüssel, München, Zürich oder Wien um. Einen Flughafen, an dem eine Fluggesellschaft solche Anschlüsse organisiert, nennt man <b>Drehkreuz</b>.')
    text('Из Ганновера теперь достаточно одного вылета вместо пяти. Дальше нужно проверить, есть ли для этих 80 человек места на следующих рейсах и успеют ли они пересесть. Если ради них придётся назначить дополнительные рейсы из Франкфурта, их тоже нужно оплатить.',
         'That saves four departures from Hanover. We still have to check that the 80 passengers have seats on the onward flights and enough time to connect. Any extra departures needed from Frankfurt also cost money.',
         'Damit entfallen vier Abflüge in Hannover. Für die 80 Umsteiger müssen auf den Anschlussflügen Plätze frei sein und die Umsteigezeit muss reichen. Zusätzliche Flüge ab Frankfurt würden ebenfalls Geld kosten.')
    text('Пока самолёт везёт 20 человек в Вену, он не может взять 100 пассажиров во Франкфурт. Куда выгоднее отправить наши три самолёта? Для каждого варианта сложим выручку от продажи билетов за год по всей сети и вычтем расходы на рейсы и аренду. Если для прямых рейсов брать четвёртый самолёт, сравним, сколько дополнительных денег он принесёт за год и сколько мы могли бы заработать, вложив ту же сумму в другое дело.',
         'While an aircraft flies 20 people to Vienna, it cannot take 100 to Frankfurt. How can the airline make the best use of its three aircraft? We compare the money left from ticket sales across the network over a year after paying for flights and leases. Before adding a fourth aircraft, we compare its extra earnings after costs with other ways to invest the same money.',
         'Solange ein Flugzeug 20 Menschen nach Wien bringt, kann es keine 100 nach Frankfurt fliegen. Wie lassen sich die drei Flugzeuge am besten einsetzen? Wir vergleichen, wie viel vom jährlichen Ticketumsatz im ganzen Netz nach Abzug der Flug- und Leasingkosten übrig bleibt. Vor der Entscheidung für ein viertes Flugzeug vergleichen wir seinen zusätzlichen Ertrag nach Kosten mit anderen Möglichkeiten, dasselbe Geld einzusetzen.')
    chapter('Где будут ночевать самолёты','Where will the aircraft spend the night?','Wo übernachten die Flugzeuge?')
    text('Многие авиакомпании собирают пересадочные рейсы в одном хабе. Одно из удобств такой схемы — обслуживание самолётов на общей базе. Если самолёты к вечеру возвращаются в один аэропорт, одна бригада техников может по очереди осмотреть несколько бортов. Инструменты и запасные части хранятся там же. В других аэропортах можно заранее договориться с местной службой на случай поломки.',
         'A single hub is a common arrangement for network airlines. Returning the aircraft to one airport each evening also lets a small fleet share technicians, tools and spare parts. An aircraft can be inspected overnight and leave from the same airport the next morning.',
         'Ein einziges Drehkreuz ist bei Netzwerkgesellschaften ein verbreitetes Modell. Kehren die Flugzeuge abends zum selben Flughafen zurück, kann eine kleine Flotte Techniker, Geräte und Ersatzteile gemeinsam nutzen. Nach der nächtlichen Kontrolle startet das Flugzeug morgens am selben Ort.',src=1)
    text('<b>База</b> — аэропорт, где авиакомпания размещает самолёты и экипажи. База и хаб могут совпадать. Если из Франкфурта утром вылететь в Ганновер, вернуться и затем отправиться в Брюссель, борт обслужит две линии с одной базы. Чтобы пассажир из Ганновера успел пересесть на рейс в Вену, придётся ещё согласовать время прилёта одного самолёта и вылета другого.',
         'A <b>base</b> is where an airline stations aircraft and crews. A hub can also be a base. The same aircraft can fly from Frankfurt to Hanover and back, then on to Brussels. For a passenger from Hanover to connect to Vienna, the airline must also coordinate the arrival of one aircraft with the departure of another.',
         'An einer <b>Basis</b> stationiert die Fluggesellschaft Flugzeuge und Besatzungen. Ein Drehkreuz kann zugleich Basis sein. Ein Flugzeug kann von Frankfurt nach Hannover und zurück und dann nach Brüssel fliegen. Für den Anschluss nach Wien müssen zudem die Ankunft der einen und der Abflug der anderen Maschine zusammenpassen.')
    text('На третьей схеме часть рейсов перенесли в Мюнхен. Из Цюриха в Вену теперь можно лететь через Мюнхен. Зато пассажиру из Ганновера в Вену придётся пересаживаться дважды. Если таких пассажиров много, стоит отдельно посчитать прямой рейс. Так в одной сети появляются и пересадочные, и прямые маршруты.',
         'The third diagram gives Munich a share of the connections. Zurich passengers can reach Vienna via Munich. The traveller from Hanover now needs two changes. If enough people make that journey, the airline can consider a nonstop flight alongside its connecting services.',
         'In der dritten Grafik übernimmt München einen Teil der Anschlüsse. Von Zürich geht es über München nach Wien. Aus Hannover braucht man nun zwei Umstiege. Bei genügend Nachfrage lohnt es sich, zusätzlich einen Direktflug zu prüfen.')
    chapter('Как составить расписание на день','Building a day’s timetable','Ein Flugplan für einen Tag', anchor="schedule")
    text('Вернёмся к схеме с одним хабом. Если на каждой из пяти линий летать туда и обратно один раз в день, получится десять рейсов. Но если утром отправить единственный самолёт из Франкфурта в Вену раньше, чем прилетят пассажиры из Ганновера, им придётся ждать до завтра.',
         'Return to the single hub. One flight each way on five routes gives ten flights a day. If the only flight to Vienna leaves Frankfurt before the passengers from Hanover arrive, they have to wait until tomorrow.',
         'Zurück zum Netz mit einem Drehkreuz. Ein Hin- und Rückflug auf jeder der fünf Strecken ergibt zehn Flüge am Tag. Startet der einzige Flug nach Wien vor der Ankunft aus Hannover, müssen die Reisenden bis morgen warten.')
    text('Попробуем летать в каждый город несколько раз в день. Все три A320 ночуют во Франкфурте. Сначала отправим их в Ганновер, Мюнхен и Цюрих. Подберём время обратных рейсов так, чтобы все три самолёта вернулись с пассажирами к девяти утра.',
         'Let’s serve each city several times a day. All three A320s spend the night in Frankfurt. We send them to Hanover, Munich and Zurich first, timing the return flights to bring passengers back to Frankfurt by nine.',
         'Wir fliegen jede Stadt mehrmals täglich an. Alle drei A320 übernachten in Frankfurt. Zuerst geht es nach Hannover, München und Zürich. Die Rückflüge legen wir so, dass alle drei Maschinen ihre Passagiere bis neun Uhr nach Frankfurt bringen.')
    text('Для примера зададим каждой линии своё время в пути. До Ганновера заложим час, до Вены полтора. Это учебное расписание. Время рейсов, стоянок и пересадок мы выбрали сами. В конце статьи разберём отдельно годовой расчёт FlightCost.',
         'We now give each route its own duration, allowing an hour to Hanover and 90 minutes to Vienna. We chose the flight, ground and connection times for this example. The annual FlightCost calculation comes separately later.',
         'Jede Strecke bekommt nun ihre eigene Dauer. Für Hannover rechnen wir mit einer Stunde, für Wien mit 90 Minuten. Flug-, Boden- und Umsteigezeiten sind für dieses Beispiel frei gewählt. Die Jahresrechnung von FlightCost folgt separat.')
    text('Проследим за первым самолётом. В 06:00 он отправляется из Франкфурта, в 07:00 прибывает в Ганновер. Пассажиры выходят, багаж выгружают, салон готовят к следующему рейсу. Затем нужно посадить пассажиров и загрузить багаж. Часть работ можно провести одновременно. В нашем примере на всё отвели 40 минут.',
         'Take one aircraft. It leaves Frankfurt at 06:00 and arrives in Hanover at 07:00. Passengers get off, bags are unloaded and the cabin is prepared for the next flight. New passengers and their bags then come aboard. Some jobs run in parallel. We allow 40 minutes in this example.',
         'Eine Maschine startet um 06:00 in Frankfurt und kommt um 07:00 in Hannover an. Die Passagiere steigen aus, das Gepäck wird entladen und die Kabine vorbereitet. Dann steigen die nächsten Passagiere ein und ihr Gepäck wird verladen. Einiges läuft gleichzeitig. Wir setzen hier 40 Minuten an.')
    text('В 07:40 самолёт отправляется обратно и в 08:40 возвращается во Франкфурт. Два рейса, туда и обратно, вместе называют <b>оборотом</b>. Следующий вылет в Брюссель стоит на 09:30. Из 50 минут на земле 40 займёт подготовка. На случай задержки остаётся 10 минут.',
         'The aircraft leaves at 07:40 and returns to Frankfurt at 08:40. The two flights together form one <b>round trip</b>. Its Brussels departure is at 09:30. Of the 50 minutes on the ground, 40 go to preparation. That leaves 10 minutes for delays.',
         'Um 07:40 geht es zurück. Die Maschine erreicht Frankfurt um 08:40. Hin- und Rückflug bilden zusammen einen <b>Umlauf</b>. Um 09:30 soll sie nach Brüssel abfliegen. Von 50 Minuten am Boden benötigen wir 40 für die Abfertigung. Es bleiben 10 Minuten Puffer.')
    add(timetable.schedule())
    text('У каждого самолёта за день по четыре оборота. Всего 12 оборотов, или 24 рейса. В Мюнхен и Вену мы слетаем по три раза, в остальные города по два. Последним в 21:30 вернётся первый борт. За день три самолёта проведут в рейсах 26 часов 30 минут.',
         'Each aircraft makes four round trips, giving 12 round trips or 24 flights. We serve Munich and Vienna three times each and the other cities twice each. Aircraft 1 returns last at 21:30. The three aircraft log a combined 26 hours and 30 minutes.',
         'Jede Maschine schafft vier Umläufe, zusammen also zwölf Umläufe oder 24 Flüge. München und Wien bedienen wir je dreimal, alle anderen Städte je zweimal. Flugzeug 1 kommt um 21:30 als letztes zurück. Die Blockzeit beträgt insgesamt 26 Stunden und 30 Minuten.')
    chapter('Как пересесть во Франкфурте','Changing planes in Frankfurt','Umsteigen in Frankfurt', anchor="connections")
    text('Теперь проследим за одним из 20 пассажиров, которые летят из Ганновера в Вену. В 07:40 он вылетит на первом самолёте. Во Франкфурте этот самолёт отправится дальше в Брюссель. Пассажиру нужно найти выход на посадку в Вену. Туда в 09:35 полетит второй самолёт, который утром побывал в Мюнхене.',
         'Follow one of the 20 passengers travelling from Hanover to Vienna. They leave at 07:40 on aircraft 1. Its next destination after Frankfurt is Brussels. The passenger walks to the gate for Vienna, where aircraft 2, back from Munich, is due to leave at 09:35.',
         'Wir begleiten einen der 20 Reisenden von Hannover nach Wien. Um 07:40 fliegt er mit Flugzeug 1 nach Frankfurt. Diese Maschine fliegt weiter nach Brüssel. Der Reisende geht zum Flugsteig für Wien. Dort startet um 09:35 Flugzeug 2, das morgens in München war.')
    add(timetable.wave())
    text('Между 08:40 и 09:35 есть 55 минут. Допустим, на пересадку пассажира и перегрузку его багажа нужно хотя бы 45 минут. Остаётся 10 минут запаса. Если рейс из Ганновера опоздает на четверть часа, останется только 40 минут. Такую пересадку мы уже не можем обещать при наших условиях.',
         'From 08:40 to 09:35 there are 55 minutes. We allow at least 45 minutes for the passenger and the bag to change planes. That leaves 10 minutes to spare. A 15-minute delay from Hanover leaves just 40 minutes, below our assumed minimum.',
         'Zwischen 08:40 und 09:35 liegen 55 Minuten. Für den Umstieg samt Gepäck setzen wir mindestens 45 Minuten an. Es bleiben 10 Minuten Puffer. Bei 15 Minuten Verspätung aus Hannover bleiben nur 40 Minuten. Das reicht nach unserer Vorgabe nicht.')
    text('С 08:35 до 08:45 мы собрали три прилёта. Первый вылет назначили на 09:30, через 45 минут после последнего прилёта. Такую группу прилётов и следующих за ними вылетов называют <b>волной</b>. Время пересадки зависит от конкретных рейсов и аэропорта. Здесь 45 минут взяты для примера.',
         'The three flights arrive between 08:35 and 08:45. The first departure is at 09:30, 45 minutes after the last arrival. This group of arrivals followed by departures is a <b>bank</b>. The actual minimum depends on the flights and the airport. We chose 45 minutes for illustration.',
         'Die drei Flüge kommen zwischen 08:35 und 08:45 an. Der erste Abflug ist um 09:30, also 45 Minuten nach der letzten Ankunft. Diese Gruppe aus Ankünften und anschließenden Abflügen ist eine <b>Umsteigewelle</b>. Die nötige Umsteigezeit hängt von Flughafen und Flügen ab. Die 45 Minuten sind eine Annahme.',src=1)
    text('А что с 20 пассажирами из Ганновера, которым надо в Цюрих? Утренний рейс ушёл в 06:15. Следующий в 13:40. Ждать пять часов. Если пассажиры выберут другую авиакомпанию, рассчитывать на все 100 проданных билетов из Ганновера уже нельзя.',
         'What about the 20 passengers from Hanover bound for Zurich? The morning flight left at 06:15. The next one leaves at 13:40, a five-hour wait. If they choose another airline, we can no longer count on selling all 100 tickets out of Hanover.',
         'Und die 20 Reisenden aus Hannover mit Ziel Zürich? Der Morgenflug ist um 06:15 abgeflogen. Der nächste geht um 13:40. Das bedeutet fünf Stunden Wartezeit. Wählen sie eine andere Airline, können wir nicht mehr mit allen 100 Tickets ab Hannover rechnen.')
    text('Так составляют план для каждого борта на каждый день недели. К нему подбирают смены экипажей, оставляют время для техобслуживания и проверяют, где самолёт закончит день. Если в понедельник он остался в Брюсселе, во вторник утром вылететь из Франкфурта на нём не получится.',
         'Planners repeat this for every aircraft and every day of the week. They assign crews, allow time for maintenance and check where each aircraft ends the day. An aircraft left in Brussels on Monday cannot start Tuesday in Frankfurt.',
         'Das wird für jedes Flugzeug und jeden Wochentag geplant. Dazu kommen die Dienste der Besatzungen und die Wartungszeiten. Bleibt ein Flugzeug am Montagabend in Brüssel, kann es am Dienstagmorgen nicht in Frankfurt starten.',src=1)
    chapter('О чём нужно договориться с аэропортами','What the airline needs to arrange at each airport','Was die Fluggesellschaft vor Ort vereinbaren muss', anchor="slots")
    text('В загруженном аэропорту на одно и то же время претендуют несколько авиакомпаний. Во Франкфурте время прилёта и вылета нужно заранее согласовать с координатором. Выделенное для конкретной операции время называется <b>слотом</b>. Для рейса туда и обратно во Франкфурте нужны два слота. В аэропорту назначения отдельно проверяют условия прилёта и обратного вылета.',
         'At busy airports several airlines may want the same time. In Frankfurt the airline requests arrival and departure times from the coordinator in advance. The time allocated for one operation is an airport <b>slot</b>. A round trip requires two slots in Frankfurt. The airline also checks arrangements for arrival and departure at the destination.',
         'An stark ausgelasteten Flughäfen möchten oft mehrere Gesellschaften dieselbe Zeit. In Frankfurt beantragt die Fluggesellschaft Ankunfts- und Abflugzeiten vorab beim Koordinator. Die zugewiesene Zeit für einen Vorgang heißt <b>Slot</b>. Ein Umlauf benötigt in Frankfurt zwei Slots. Am Ziel werden Ankunft und Rückflug gesondert geprüft.',src=4)
    add('<h3>'+T('Что делать, если вместо 08:40 нам предложили 09:10?','What if we get 09:10 instead of 08:40?','Was passiert, wenn wir statt 08:40 nur 09:10 bekommen?')+'</h3>')
    text('Допустим, мы ещё составляем расписание на сезон. Координатор предложил принять рейс из Ганновера на полчаса позже. Тогда и вылет из Ганновера перенесём с 07:40 на 08:10. Посмотрим, что произойдёт во Франкфурте, если остальные рейсы оставить на месте.',
         'While we are planning the season, suppose the coordinator offers an arrival from Hanover half an hour later. We move the Hanover departure from 07:40 to 08:10. What happens in Frankfurt if we leave the other flights unchanged?',
         'Wir planen die Saison. Der Koordinator bietet für die Ankunft aus Hannover einen 30 Minuten späteren Slot an. Den Abflug in Hannover verlegen wir von 07:40 auf 08:10. Was passiert in Frankfurt, wenn alle anderen Zeiten bleiben?')
    add(timetable.slots())
    text('В 09:10 первый самолёт только встанет на стоянку. Через 40 минут, в 09:50, он сможет отправиться в Брюссель. Но для пассажиров из Ганновера мы отвели 45 минут, даже если они снова сядут в тот же самолёт. Самый ранний вылет с учётом пересадки получается в <b>09:55</b>.',
         'Aircraft 1 reaches its stand at 09:10. After 40 minutes it can leave for Brussels at 09:50. We allow passengers from Hanover 45 minutes even if they reboard the same aircraft. The earliest departure that allows the connection is <b>09:55</b>.',
         'Flugzeug 1 erreicht die Parkposition um 09:10. Nach 40 Minuten könnte es um 09:50 nach Brüssel starten. Für Reisende aus Hannover rechnen wir auch beim Wiedereinstieg in dieselbe Maschine mit 45 Minuten. Mit Anschluss geht es frühestens um <b>09:55</b> los.')
    text('Попросим новые слоты на 09:55 в Брюссель, на 10:00 в Вену и на 10:05 в Мюнхен. Проверим, как изменится день второго самолёта. Из Вены он вернётся на 25 минут позже. Следующий вылет в Ганновер назначен на 14:05. На подготовку останется всего 25 минут.',
         'We request 09:55 for Brussels, 10:00 for Vienna and 10:05 for Munich. Follow aircraft 2. It returns from Vienna 25 minutes later. With Hanover scheduled for 14:05, the crew would have just 25 minutes to turn the aircraft around.',
         'Wir beantragen 09:55 für Brüssel, 10:00 für Wien und 10:05 für München. Flugzeug 2 kommt 25 Minuten später aus Wien zurück. Bis zum Abflug nach Hannover um 14:05 bleiben nur 25 Minuten für die Abfertigung.')
    add(R.chain([('10:00',T('Вылет в Вену','Depart for Vienna','Abflug nach Wien')),('13:40',T('Обратно во Франкфурте','Back in Frankfurt','Zurück in Frankfurt')),('14:25',T('Новый вылет в Ганновер','New Hanover departure','Neuer Abflug nach Hannover')),('17:05',T('Возвращение из Ганновера','Back from Hanover','Zurück aus Hannover'))]))
    text('Перенесём вылет в Ганновер на 14:25. После возвращения в 17:05 до рейса в Брюссель в 17:45 останется ровно 40 минут. Если самолёт вернётся хотя бы на пять минут позже, то и в Брюссель он вылетит минимум на пять минут позже.',
         'Move Hanover to 14:25. From the return at 17:05 to the Brussels departure at 17:45 there are exactly 40 minutes. We can keep the evening departure, with no margin for delays.',
         'Wir verlegen Hannover auf 14:25. Von der Rückkehr um 17:05 bis zum Abflug nach Brüssel um 17:45 bleiben genau 40 Minuten. Der Abendflug kann bleiben, aber ohne Puffer.')
    text('Все эти переносы ещё нужно согласовать в обоих концах каждой линии. Допустим, вылет в Вену перенести с 09:35 не удалось. Следующий наш рейс туда только в 13:25. Пассажир из Ганновера прилетит в Вену в 14:55 вместо 11:05, если на дневном рейсе найдётся место. Перед продажей билетов придётся решить, стоит ли предлагать такую поездку.',
         'The new times still need agreement at both ends of each route. If Vienna stays at 09:35, our next flight there is at 13:25. A passenger from Hanover would reach Vienna at 14:55 instead of 11:05, provided there is a seat. Would we offer that itinerary for sale?',
         'Die neuen Zeiten müssen an beiden Enden jeder Strecke abgestimmt werden. Bleibt Wien bei 09:35, geht unser nächster Flug erst um 13:25. Der Reisende aus Hannover erreicht Wien um 14:55 statt um 11:05, sofern ein Platz frei ist. Wollen wir diese Verbindung anbieten?')
    text('С аэропортом и подрядчиками согласовывают место стоянки, регистрацию, погрузку багажа, заправку и помощь при неисправности. Для расчёта нужны цены и сроки. Если обслужить самолёт за 40 минут можно только со второй бригадой, её стоимость должна попасть в расчёт до продажи билетов.',
         'The airline agrees on parking, check-in, baggage handling, refuelling and technical support with the airport and service providers. It needs both prices and service times. If a 40-minute turnaround requires a second team, the cost belongs in the plan before tickets go on sale.',
         'Mit Flughafen und Dienstleistern vereinbart die Gesellschaft Standplätze, Check-in, Gepäckabfertigung, Betankung und technische Hilfe. Preise und Dauer gehören zusammen. Benötigt die Abfertigung in 40 Minuten ein zweites Team, müssen dessen Kosten vor dem Ticketverkauf einkalkuliert werden.')
    chapter('Сколько рейсов могут выполнить три самолёта','How much flying can three aircraft do?','Wie viel können drei Flugzeuge fliegen?')
    text('Для первого расчёта достаточно оценить, сколько часов в год мы можем использовать. Налёт считаем с момента, когда самолёт тронулся со стоянки перед вылетом, до остановки на стоянке после прилёта. Время подготовки между рейсами сюда не входит.',
         'For an initial estimate we need the annual hours available for flights. We count block time from leaving the parking stand before departure to stopping at the arrival stand. Ground handling between flights is separate.',
         'Für die erste Rechnung schätzen wir die verfügbaren Stunden im Jahr. Die Blockzeit beginnt beim Verlassen der Parkposition und endet an der Parkposition am Ziel. Die Abfertigung zwischen Flügen zählt separat.')
    text(f'В <a href="{prior}">исследовании налёта</a> мы сравнили, сколько в среднем летают самолёты разных авиакомпаний. Для сети с пересадками получили ориентир от {n(9.5,1)} до 11 часов в сутки. Верхняя граница даёт примерно {n(4000)} часов в год. В этом примере берём её за предел и оставляем десятую часть свободной. Получается около {n(3600/365.25,1)} часа в сутки на самолёт.',
         f'Our <a href="{prior}">fleet utilisation study</a> suggests {n(9.5,1)} to 11 hours a day for a hub network. The upper end is about {n(4000)} hours per year. We use that as a ceiling and leave a tenth free. That gives {n(3600/365.25,1)} hours per aircraft per day.',
         f'Unsere <a href="{prior}">Untersuchung zur Flugzeugnutzung</a> ergibt für Drehkreuznetze etwa {n(9.5,1)} bis 11 Stunden täglich. Das obere Ende entspricht rund {n(4000)} Stunden im Jahr. Wir halten davon ein Zehntel frei. So kommen wir auf {n(3600/365.25,1)} Stunden je Flugzeug und Tag.',src=1)
    add(fig.hours())
    text('Резерв в 10% мы выбрали для примера. Он даёт запас по часам, но не гарантирует наличия свободного самолёта в нужное утро. Два коротких рейса и один длинный могут занять одинаковое время в воздухе. В первом случае понадобится ещё одна остановка на земле.',
         'The 10% reserve is a planning choice. Spare hours do not guarantee a spare aircraft on a particular morning. Two short flights can take as much time in the air as one longer flight, with an extra stop on the ground.',
         'Die 10 % Reserve sind eine Annahme. Freie Stunden garantieren kein verfügbares Flugzeug an einem bestimmten Morgen. Zwei kurze Flüge können so viel Flugzeit wie ein langer beanspruchen und erfordern einen zusätzlichen Bodenaufenthalt.')
    chapter('Сколько билетов можно продать','How many tickets could we sell?','Wie viele Tickets lassen sich verkaufen?')
    text(f'По данным Eurostat за 2024 год между Франкфуртом и Ганновером перевезли {n(h["marketPax"])} пассажира в обе стороны. Если человек улетел утром и вернулся вечером, его посчитали дважды. В эту цифру входят и те, кто во Франкфурте пересел на другой самолёт.',
         f'Eurostat recorded {n(h["marketPax"])} passenger journeys between Frankfurt and Hanover in 2024, both directions combined. A passenger who flew out in the morning and back that evening counted twice. People who changed aircraft in Frankfurt are included.',
         f'Eurostat erfasste 2024 zwischen Frankfurt und Hannover {n(h["marketPax"])} Beförderungen in beiden Richtungen. Wer morgens hinflog und abends zurückkam, zählt zweimal. Auch Umsteiger in Frankfurt sind enthalten.',src=2)
    text('На обеих линиях уже работают другие перевозчики. Для начала сравним частоту вылетов. Если мы летаем трижды в неделю, а конкуренты девять раз, наша доля вылетов составляет 3 из 12, или 25%. Доля проданных билетов может оказаться меньше. Например, у конкурента удобнее время или дешевле билет.',
         'Some travellers already fly with other airlines. If we fly three times a week and competitors fly nine, we offer 3 of 12 departures, or 25%. Our share of tickets could be smaller if competitors offer better times or lower fares.',
         'Ein Teil der Reisenden fliegt bereits mit anderen Anbietern. Bei drei eigenen und neun fremden Flügen pro Woche stellen wir 3 von 12 Abflügen, also 25 %. Günstigere Zeiten oder Preise der Konkurrenz können unseren Anteil an den verkauften Tickets verringern.')
    text('Поэтому в расчёте есть второе ограничение. Для первого плана допустим, что сможем продать до 15 билетов из каждых 100 на рынке. Модель берёт меньшую из двух долей. Свежих данных о том, сколько клиентов выберут новую авиакомпанию, у нас нет. Ниже проверим и другие значения.',
         'For the first calculation we assume the airline could sell at most 15 tickets out of every 100 in the market. The model uses the smaller of this cap and our departure share. We have no measured share for a new airline, so we test other values below.',
         'Wir nehmen zunächst an, höchstens 15 von 100 Tickets auf dem Markt verkaufen zu können. Das Modell nimmt den kleineren Wert aus dieser Grenze und dem Frequenzanteil. Für eine neue Fluggesellschaft fehlt ein gemessener Marktanteil. Daher prüfen wir weitere Werte.')
    text(f'Для Ганновера получаем {n(h["marketPax"])} × 15% ≈ <b>{n(annual(h))} билета в год</b>. Для простоты разделим спрос поровну между полётами туда и обратно. Три оборота в неделю дают шесть рейсов. За год их будет около {n(6*Y)}. В среднем на каждом полетят {n(g["pax"],1)} пассажира.',
         f'For Hanover that gives {n(h["marketPax"])} × 15% ≈ <b>{n(annual(h))} tickets a year</b>. We split demand evenly between directions. Three weekly round trips give six flights a week, about {n(6*Y)} a year. That means {n(g["pax"],1)} passengers per flight.',
         f'Für Hannover ergeben sich {n(h["marketPax"])} × 15 % ≈ <b>{n(annual(h))} Tickets im Jahr</b>. Wir verteilen die Nachfrage gleichmäßig auf beide Richtungen. Drei Umläufe ergeben sechs Flüge pro Woche, rund {n(6*Y)} im Jahr. Das sind {n(g["pax"],1)} Passagiere je Flug.')
    text(f'В нашем A320 установлено 170 кресел. Летом и по пятницам спрос может быть выше среднего, в другие дни часть мест останется пустой. Чтобы план не требовал полной продажи всех мест круглый год, ограничим среднюю загрузку 90%. Это 153 пассажира на рейс. В 2024 году между Франкфуртом и Брюсселем перевезли {n(b["marketPax"])} пассажиров. Посмотрим, хватит ли им мест при той же доле рынка.',
         f'Our A320 has 170 seats. Demand may be higher in summer or on Fridays and lower on other days. To allow for uneven sales we cap the annual average load at 90%, or 153 passengers per flight. That matters for Brussels, with {n(b["marketPax"])} journeys in 2024.',
         f'Unser A320 hat 170 Sitze. Im Sommer oder freitags kann die Nachfrage höher ausfallen als an anderen Tagen. Wegen dieser Schwankungen begrenzen wir die mittlere Auslastung auf 90 %, also 153 Personen je Flug. Für Brüssel mit {n(b["marketPax"])} Beförderungen im Jahr 2024 ist das entscheidend.',src=2)
    add(fig.cabins([(ha,(h,g)),(br,(b,c))]))
    text(f'В Ганновере можно разместить всех ожидаемых пассажиров на трёх оборотах в неделю. В Брюсселе при четырёх оборотах мы продадим за год около {n(annual(b))} билетов из {n(annual(c))} возможных. Пятый оборот позволит продать ещё {n(annual(c)-annual(b))} билет.',
         f'Three weekly round trips can carry the expected demand for Hanover. Four Brussels trips let us sell about {n(annual(b))} of a possible {n(annual(c))} tickets a year. The fifth trip makes room for {n(annual(c)-annual(b))} additional sales.',
         f'Für Hannover reichen drei Umläufe pro Woche. Bei vier Umläufen nach Brüssel verkaufen wir rund {n(annual(b))} von möglichen {n(annual(c))} Tickets im Jahr. Ein fünfter Umlauf ermöglicht weitere {n(annual(c)-annual(b))} Verkäufe.',src=3)
    chapter('Сколько стоит один рейс','What does one flight cost?','Was kostet ein Flug?', anchor="costs")
    u=data['costs']['HAJ']
    fare=u['fare']*1.25
    margin=fare*.93-u['per_pax']
    text(f'Возьмём рейс между Франкфуртом и Ганновером. Для двух направлений взяли по одной оценке из выборки минимальных цен Aviasales и нашли их среднее. Получили {m(u["fare"],2)} за билет в одну сторону. Авиакомпания продаёт места на одном рейсе по разным ценам. Покупатель, которому нужна возможность вернуть билет, может заплатить дороже.',
         f'For Frankfurt–Hanover our Aviasales sample gives a low-fare reference of {m(u["fare"],2)} averaged over the two directions. An airline sells seats on the same flight at different prices. A traveller who needs a refund option may pay more.',
         f'Für Frankfurt–Hannover liegen die günstigen Angebote unserer Aviasales-Stichprobe im Mittel beider Richtungen bei {m(u["fare"],2)}. Auf demselben Flug gibt es verschiedene Preise. Wer eine Erstattungsmöglichkeit braucht, zahlt unter Umständen mehr.',src=3)
    text(f'Фактические продажи нам неизвестны. Предположим, что из-за разницы в тарифах средний билет обойдётся на 25% дороже. Получится {m(fare,2)}. В FlightCost это настраиваемый коэффициент {n(1.25,2)}. Для решения об открытии рейса мы бы запросили у перевозчика среднюю цену проданных билетов отдельно по месяцам и направлениям.',
         f'We have no sales records. We assume an average ticket price 25% above that reference, giving {m(fare,2)}. FlightCost lets you change this {n(1.25,2)} multiplier. Before starting service we would request actual ticket revenue per passenger by month and direction.',
         f'Verkaufsdaten fehlen. Wir setzen den Durchschnittspreis im Beispiel 25 % höher an und erhalten {m(fare,2)}. Der Faktor {n(1.25,2)} lässt sich in FlightCost ändern. Vor der Streckenaufnahme würden wir die tatsächlichen Durchschnittserlöse je Monat und Richtung anfordern.')
    text('Часть расходов зависит от числа пассажиров. Например, аэропорт взимает сбор за каждого вылетающего. Другие расходы возникают уже из-за того, что самолёт выполняет рейс. К ним относятся работа экипажа, основная часть расхода топлива, обслуживание самолёта и плата за навигацию.',
         'Some costs depend on passenger numbers. An airport may charge for each departing passenger. Other costs arise from operating the flight itself, including crew, most fuel, aircraft maintenance and navigation charges.',
         'Ein Teil der Kosten hängt von der Passagierzahl ab, etwa ein Entgelt je abfliegendem Fluggast. Weitere Kosten fallen pro Flug an. Dazu gehören die Besatzung, der größte Teil des Treibstoffs, die Wartung und die Flugsicherung.')
    text('Из каждых 100 евро выручки оставим 7 евро на продажу билетов. Сюда входят, например, платежи посредникам. В реальном плане этот процент нужно взять из договоров с агентами и данных о продажах через собственный сайт.',
         'We allow 7 euros per 100 euros of ticket revenue for distribution, including agent fees. For an actual plan, use agency contracts and the share of sales through the airline’s website.',
         'Von 100 Euro Ticketerlös setzen wir 7 Euro für den Vertrieb an, etwa für Vermittler. Für einen konkreten Plan benötigt man die Verträge mit Agenturen und den Anteil des Direktvertriebs.')
    add(table([T('Один рейс в среднем','Average one-way flight','Durchschnitt je Flug'),T('Расчёт','Calculation','Rechnung'),T('Сумма','Amount','Betrag')],[
      (T('Билет','Ticket','Ticket'),m(u['fare'],2)+' × '+n(1.25,2),m(fare,2)),
      (T('Продажа билета','Distribution','Vertrieb'),T('Допущение', 'Assumption','Annahme')+' · 7%',m(-fare*.07,2)),
      (T('Расходы на пассажира','Cost per passenger','Kosten je Fluggast'),'FRA ↔ HAJ',m(-u['per_pax'],2)),
      (T('Остаётся с билета','Left per ticket','Je Ticket verbleiben'),m(fare,2)+' × 93% − '+m(u['per_pax'],2),m(margin,2)),
      (T('Остаётся со всех билетов','All tickets combined','Alle Tickets zusammen'),n(g['pax'],1)+' × '+m(margin,2),m(g['pax']*margin)),
      (T('Расходы на рейс','Flight costs','Kosten je Flug'),'FRA ↔ HAJ',m(-u['fixed'])),
      (T('Остаётся до лизинга','Before leases','Vor Leasing'),T('За один рейс','One flight','Je Flug'),plus(g['pax']*margin-u['fixed']))]))
    add('<p class="small">'+T('Среднее двух направлений при трёх оборотах в неделю. В таблице округлены исходные значения. Итог посчитан с полной точностью.',
        'Average of both directions at three weekly round trips. Displayed inputs are rounded. The calculation uses full precision.',
        'Mittel beider Richtungen bei drei Umläufen pro Woche. Anzeige gerundet, Rechnung mit voller Genauigkeit.')+ref(3)+'</p>')
    text(f'За аренду самолёта авиакомпания платит каждый месяц, даже если борт стоит на земле. В нашем примере ежемесячный платёж за один A320 составляет {m(B["lease"])}. Складываем остатки от всех рейсов за год и вычитаем стоимость аренды трёх бортов за 12 месяцев — {m(B["lease"]*36)}.',
         f'These amounts also have to cover aircraft leases. We add them across all flights and deduct the annual lease bill. Both plans use three A320s at the same annual cost of {m(B["lease"]*36)}.',
         f'Die Beträge müssen auch das Leasing decken. Wir addieren sie für alle Flüge und ziehen die Jahreskosten der Flotte ab. Die drei A320 kosten in beiden Plänen {m(B["lease"]*36)} Leasing pro Jahr.')
    chapter('Как распределить оставшиеся часы','Allocating the remaining hours','Die übrigen Stunden verteilen', anchor="frankfurt")
    text('Теперь возьмём полный расчёт из Франкфурта. Сначала FlightCost перебирает варианты частоты на каждой линии. Затем ищет сочетание, которое даёт наибольший остаток после лизинга в пределах доступных часов. Из 468 направлений в план вошли 20. При строгом отборе нужны данные о пассажиропотоке, ценах и частоте рейсов. Отдельно проверяется, долетит ли A320 с нужным запасом топлива. Для каждой подходящей линии мы разрешили от 3 до 14 оборотов в неделю. Минимум позволяет, например, летать по понедельникам, средам и пятницам. Максимум позволяет поставить по одному утреннему и вечернему вылету каждый день. В расчёте пока задано только число рейсов.',
         'Now consider the full Frankfurt calculation. The plan includes 20 of 468 destinations. Strict selection requires traffic, fare and frequency data. The model also checks aircraft range with fuel reserves. We allowed 3 to 14 weekly round trips per route, from several weekly services to an average of two per day.',
         'Der gesamte Frankfurter Plan enthält 20 von 468 Zielen. Die strenge Auswahl verlangt Daten zu Passagieren, Preisen und Frequenzen. Die Reichweite mit Treibstoffreserve wird gesondert geprüft. Je Strecke erlauben wir 3 bis 14 Umläufe pro Woche, von einigen Verbindungen pro Woche bis zu durchschnittlich zwei pro Tag.',src=3)
    text('Оставим эти 20 линий в обоих вариантах. На каждую поставим по три оборота в неделю. Получилось 60. Следующие пять отдадим самым крупным рынкам — Цюриху, Стокгольму, Брюсселю, Будапешту и Осло. Так получается 65 оборотов в неделю.',
         'Keep the same 20 routes in both plans. Three weekly round trips on each give 60. Assign the next five to the largest markets, Zurich, Stockholm, Brussels, Budapest and Oslo. So far each has received just one extra round trip.',
         'Wir behalten in beiden Plänen dieselben 20 Strecken. Drei Umläufe pro Woche je Strecke ergeben 60. Die nächsten fünf gehen an die größten Märkte Zürich, Stockholm, Brüssel, Budapest und Oslo. Bisher bekam jeder nur einen zusätzlichen Umlauf.')
    left=10800-B['h']+c['h']/5
    text(f'На весь год осталось около {n(left)} часов. Следующий по числу пассажиров — Краков. На один дополнительный оборот каждую неделю нужно 185 часов в год. Венеция, Гётеборг, Женева и Лион тоже не помещаются. Доходим до Ганновера. Ему хватает 108 часов. Есть и другой вариант — добавить ещё один оборот в Брюссель. Сравним эти два варианта.',
         f'We have {n(left,1)} hours left for the year. Of the routes still at three frequencies, Hanover is the largest market that fits. Alternatively we can give Brussels a second extra frequency.',
         f'Für das Jahr bleiben {n(left,1)} Stunden. Unter den Strecken mit bisher drei Umläufen ist Hannover der größte Markt, der noch hineinpasst. Alternativ kann Brüssel einen zweiten zusätzlichen Umlauf bekommen.')
    add(R.bars([(ha,h['h']/4,''),(br,c['h']/5,''),(T('Доступно','Available','Verfügbar'),left,'')],fmt=lambda v:n(v,1)+' '+hrs))
    add('<p class="small">'+T('Налёт на один дополнительный оборот каждую неделю в течение года.','Block hours for one extra round trip every week for a year.','Blockstunden für einen zusätzlichen Umlauf pro Woche im ganzen Jahr.')+ref(3)+'</p>')
    text(f'Переходим от четырёх оборотов на каждой линии к трём в Ганновер и пяти в Брюссель. В Ганновере при том же количестве проданных билетов экономим {m(dh)} на выполнении рейсов. В Брюсселе после оплаты дополнительных рейсов остаётся ещё {m(db)}. На остальных 18 линиях всё совпадает.',
         f'Move from four round trips on each route to three for Hanover and five for Brussels. Hanover saves {m(dh)} in flight costs for the same ticket sales. Brussels adds {m(db)} after the extra flights are paid for. The other 18 routes are identical.',
         f'Wir wechseln von je vier Umläufen auf drei nach Hannover und fünf nach Brüssel. Hannover spart bei gleichem Absatz {m(dh)} an Flugkosten. In Brüssel bleiben nach den zusätzlichen Flügen weitere {m(db)}. Die übrigen 18 Strecken bleiben gleich.')
    add(R.bars([(ha,dh,''),(br,db,''),(T('Вся сеть','Network','Gesamtnetz'),delta,'')],fmt=plus))
    add('<p class="small">'+T('Изменение за модельный год при доле рынка до 15%. Суммы округлены по отдельности.','Change over the model year at a 15% market cap. Each value is rounded separately.','Änderung im Modelljahr bei maximal 15 % Marktanteil. Werte einzeln gerundet.')+ref(3)+'</p>')
    add(table([T('Показатель','Measure','Kennzahl'),T('4 в Ганновер, 4 в Брюссель','4 Hanover, 4 Brussels','4 Hannover, 4 Brüssel'),T('3 в Ганновер, 5 в Брюссель','3 Hanover, 5 Brussels','3 Hannover, 5 Brüssel')],[
      (T('Налёт парка за год','Annual fleet block hours','Blockstunden pro Jahr'),*[n(plan['h'],1)+' '+hrs for plan in (A,B)]),
      (T('Лизинг трёх A320 за год','Annual leases for three A320s','Leasing für drei A320 pro Jahr'),*[m(plan['lease']*36) for plan in (A,B)]),
      (T('Итог за год после лизинга','Annual result after leases','Jahresergebnis nach Leasing'),*[plus(plan['v']) for plan in (A,B)]),
      (T('При снижении тарифов','At lower fares','Bei niedrigeren Tarifen'),*[plus(plan['stressV']) for plan in (A,B)])]))
    chapter('Что будет, если продать меньше билетов','What if fewer tickets sell?','Was passiert bei weniger verkauften Tickets?')
    text(f'При доле рынка 15% за год мы получили на <b>{m(delta)}</b> больше, выбрав Брюссель. Проверим, насколько решение зависит от этих 15%. Оставим расписания и цены без изменений и пересчитаем оба варианта при пяти разных ограничениях доли рынка.',
         f'At a 15% market share cap, Brussels adds <b>{m(delta)}</b> over the year. We recalculated the same two plans with the same fares at five different caps.',
         f'Bei 15 % Marktanteil bringt Brüssel im Jahr <b>{m(delta)}</b> mehr. Wir rechnen beide Pläne mit unveränderten Preisen für fünf verschiedene Obergrenzen durch.')
    add(fig.sensitivity(data['shares'],plus))
    weak=data['shares']['10']['over65']
    text(f'Если нам достанется только 10% рынка, на Брюссель придётся около {n(b["marketPax"]*.10)} билетов в год. Четыре оборота уже позволяют перевезти всех этих пассажиров. При тех же условиях трёх оборотов хватает для Ганновера. Мы проверили <b>третий вариант — оставить 65 оборотов в неделю</b>. Он выгоднее плана с дополнительным оборотом в Ганновер на {m(-weak[0])} за год, а плана с дополнительным оборотом в Брюссель — на {m(-weak[1])}.',
         f'At a 10% share we would sell about {n(b["marketPax"]*.10)} tickets a year on Brussels. Four weekly trips already cover that demand. Three suffice for Hanover. We tested a <b>third plan with 65 weekly round trips</b>. It beats the extra Hanover trip by {m(-weak[0])} per year and the extra Brussels trip by {m(-weak[1])}.',
         f'Bei 10 % Marktanteil verkaufen wir rund {n(b["marketPax"]*.10)} Tickets im Jahr nach Brüssel. Dafür reichen vier Umläufe. Für Hannover genügen drei. Wir haben eine <b>dritte Variante mit 65 Umläufen</b> berechnet. Sie bringt im Jahr {m(-weak[0])} mehr als der zusätzliche Umlauf nach Hannover und {m(-weak[1])} mehr als der nach Brüssel.')
    text(f'Есть и другой риск. Если убрать удобный вылет из Ганновера, часть людей выберет другую авиакомпанию. Если за год мы продадим примерно на {pct(lost)} меньше билетов, экономия на этой линии исчезнет. Чтобы проверить риск, нужны данные о продажах по дням недели и о пересадках во Франкфурте.',
         f'Some Hanover customers might switch airlines if their preferred flight disappears. At our assumed fares, losing about {n(annual(g)*lost)} tickets a year would wipe out the saving on that route. We need bookings by day of week and connecting traffic at Frankfurt to check this.',
         f'Entfällt ein günstiger Abflug aus Hannover, könnten Kunden die Gesellschaft wechseln. Bei unseren Preisen würden rund {n(annual(g)*lost)} entfallene Tickets pro Jahr die Ersparnis auf dieser Strecke aufzehren. Zur Prüfung brauchen wir Buchungen je Wochentag und Daten zu Umsteigern in Frankfurt.')
    add('<h3>'+T('Если билеты продаются дешевле','If realised fares are lower','Bei niedrigeren Ticketpreisen')+'</h3>')
    add(p(f'Вернёмся к доле рынка 15%. На 17 из 20 линий выборка цен неполная хотя бы в одну сторону. Снижаем тарифы на 10–50% в зависимости от качества и разброса данных. Частоты и число пассажиров оставляем прежними. У плана с пятым оборотом в Брюссель сохраняется преимущество {m(stress)} в год.',
          f'Back at the 15% cap, on 17 of the 20 routes the fare sample is incomplete in at least one direction. We cut fares by 10–50% according to sample quality and dispersion, holding frequencies and passengers constant. The fifth Brussels trip still gives the network an annual advantage of {m(stress)}.',
          f'Wir rechnen wieder mit 15 % Marktanteil. Auf 17 der 20 Strecken ist die Preisstichprobe in mindestens einer Richtung lückenhaft. Wir senken die Tarife je nach Datenqualität und Streuung um 10–50 %. Frequenzen und Passagierzahlen bleiben gleich. Der Plan mit dem fünften Umlauf nach Brüssel behält einen jährlichen Vorteil von {m(stress)}.',3))
    add('<h3>'+T('Три убыточные линии при сниженных тарифах','Three loss-making routes at lower fares','Drei defizitäre Strecken bei niedrigeren Tarifen')+'</h3>')
    add(table([T('Линия','Route','Strecke'),T('За год до лизинга','Before leases, annual','Pro Jahr vor Leasing'),T('При снижении тарифов','At lower fares','Bei niedrigeren Tarifen')],
      [('FRA–'+k,plus(B['lines'][k]['v']),'<b>'+m(B['lines'][k]['stressV'])+'</b>') for k in ('DUS','HAJ','EDI')]))
    add(p(f'В Ганновере сокращение частоты уменьшает годовой убыток с {m(-h["stressV"])} до {m(-g["stressV"])}. Линия всё равно убыточна. Прежде чем сохранять её в плане, мы бы проверили реальные цены продаж и доход от стыковочных пассажиров.',
          f'In Hanover the frequency cut reduces the annual loss from {m(-h["stressV"])} to {m(-g["stressV"])}. The route still loses money. Before retaining it we would check realised fares and revenue from connecting passengers.',
          f'In Hannover sinkt der Jahresverlust durch die geringere Frequenz von {m(-h["stressV"])} auf {m(-g["stressV"])}. Die Strecke bleibt defizitär. Vor einer Entscheidung würden wir die tatsächlich erzielten Preise und die Erlöse aus Umsteigeverbindungen prüfen.',3))
    chapter('Карта сети из Франкфурта','Frankfurt route map','Streckenkarte ab Frankfurt', anchor='network-map')
    text('Вот куда полетят три A320 по нашему расчёту. На 18 из 20 линий число рейсов в обоих планах одинаковое. В первом плане мы летаем в Ганновер и Брюссель по четыре раза в неделю. Во втором — три раза в Ганновер и пять в Брюссель.',
         'These are the 20 routes for our three A320s. Frequencies are identical on 18 of them. Plan 1 has four weekly round trips each to Hanover and Brussels. Plan 2 has three to Hanover and five to Brussels.',
         'Unsere drei A320 bedienen 20 Strecken. Auf 18 davon sind die Frequenzen gleich. In Plan 1 fliegen wir je viermal pro Woche nach Hannover und Brüssel. In Plan 2 fliegen wir dreimal nach Hannover und fünfmal nach Brüssel.')
    text('Нажмите на линию или код аэропорта, чтобы посмотреть частоту, загрузку и результат за год.',
         'Select a route or an airport code to see frequency, load factor and annual results.',
         'Wählen Sie eine Linie oder einen Flughafencode für Frequenz, Auslastung und Jahresergebnis.')
    add(route_map.render(A['lines'],B['lines'],m,annual))
    add(section('Как повторить расчёт в FlightCost','Repeat the calculation in FlightCost','So rechnen Sie das Beispiel in FlightCost nach', anchor="calculator"))
    add(p(f'Откройте «Сеть» → «Под парк». Выберите Франкфурт (FRA), три A320 и «Строгий отбор». Начните без закреплённых линий. Проверьте лимит налёта и резерв, задайте коэффициент среднего чека {n(1.25,2)} и нажмите «Подобрать сеть».',
          f'Open Network and select the fleet search. Choose Frankfurt (FRA), three A320s and Strict selection. Start with no locked routes. Check the hours and reserve, set the average fare multiplier to {n(1.25,2)}, then select “Find a network”.',
          f'Öffnen Sie die Flottensuche im Streckennetz. Wählen Sie Frankfurt (FRA), drei A320 und „Strenge Auswahl“. Starten Sie ohne festgelegte Strecken. Prüfen Sie die Blockstunden und die Reserve, setzen Sie den Preisfaktor auf {n(1.25,2)} und klicken Sie auf „Netz suchen“.'))
    add(f'<a class="fc-cta" href="{url}">'+T('Открыть подбор для трёх A320','Open the three-A320 example','Beispiel mit drei A320 öffnen')+'</a>')
    add(p('В результате откройте карточки линий и посмотрите, что ограничивает перевозки. Для точного сравнения по снимку возьмите второй план из таблицы ниже, задайте по четыре оборота в Ганновер и Брюссель и оставьте остальные частоты прежними. Сравните число пассажиров, налёт и остаток после оплаты рейсов. На сайте данные обновляются, поэтому новый подбор может дать другой список.',
          'Open the route cards and check what limits passenger volume. To reproduce the comparison from the snapshot, take the second plan below and set both Hanover and Brussels to four round trips. Leave everything else unchanged. Compare passengers, hours and contribution before leases. A fresh search may select different routes as the live data change.',
          'Öffnen Sie die Streckenkarten und prüfen Sie, was das Passagieraufkommen begrenzt. Nehmen Sie für den Vergleich den zweiten Plan aus der Tabelle und setzen Sie Hannover und Brüssel auf je vier Umläufe. Lassen Sie alle übrigen Frequenzen gleich. Vergleichen Sie Passagiere, Blockzeit und Beiträge vor Leasing. Eine neue Suche kann mit aktualisierten Daten andere Ziele ergeben.'))
    add('<details><summary>'+T('Все 20 линий из Франкфурта и оба плана','All 20 Frankfurt routes and both plans','Alle 20 Strecken ab Frankfurt und beide Pläne')+'</summary>')
    add(table([T('Аэропорт','Airport','Flughafen'),T('Первый план, об./нед.','Plan 1, trips/week','Plan 1, Umläufe/Woche'),T('Второй план, об./нед.','Plan 2, trips/week','Plan 2, Umläufe/Woche'),T('Часов за год во втором плане','Annual hours in plan 2','Jahresstunden in Plan 2')],
              [(f'<a href="#network-map" data-map-link="{k}">{k}</a>',n(A['lines'][k]['f']),n(v['f']),n(v['h'],1)) for k,v in sorted(B['lines'].items(),key=lambda z:(z[0] not in ('BRU','HAJ'),z[0]))]))
    add('</details><!--WORKBOOKS-->')
    add(f'<p><a href="/{lang}/network#fra-3-a320">'+T('Сравнить три варианта подбора сети из Франкфурта','Compare three network plans from Frankfurt','Drei Netzvarianten ab Frankfurt vergleichen')+'</a></p>')
    text(f'При доле рынка 15% мы выбрали бы пятый оборот в Брюссель. У трёх самолётов осталось бы всего {n(10800-B["h"],1)} часа сверх резерва за весь год. Следующий шаг — разложить эти 66 оборотов по дням, получить слоты и проверить стыковки. Если для очередного вылета потребуется четвёртый самолёт, придётся заново сравнить расходы на парк.',
         f'The plan with five Brussels round trips leaves {n(10800-B["h"],1)} hours outside the reserve over the year. The next step is to assign the 66 trips to days, secure slots and check connections. If a departure needs a fourth aircraft, the fleet cost must be reassessed.',
         f'Der Plan mit fünf Brüssel-Umläufen lässt im Jahr noch {n(10800-B["h"],1)} Stunden außerhalb der Reserve. Jetzt gilt es, die 66 Umläufe auf Wochentage zu verteilen, Slots zu sichern und Anschlüsse zu prüfen. Wird ein viertes Flugzeug nötig, sind die Flottenkosten neu zu berechnen.')
    add('</section><section><h2>'+T('Источники и проверка','Sources and checks','Quellen und Prüfung')+'</h2>')
    add('<ol class="src">')
    add(f'<li id="src1"><a href="{prior}">FlightCost · '+T('Как построить сеть, чтобы самолёт летал больше','How to build a network so the aircraft flies more','Wie man ein Netz baut, damit das Flugzeug mehr fliegt')+'</a> · 30.10.2026.</li>')
    add('<li id="src2">Eurostat · <a href="https://ec.europa.eu/eurostat/databrowser/view/avia_par_de/default/table?lang=en">avia_par_de</a> · <a href="https://ec.europa.eu/eurostat/cache/metadata/en/avia_pa_esms.htm">'+T('методика','methodology','Methodik')+'</a> · FRA–HAJ, FRA–BRU · 01–12.2024.</li>')
    add('<li id="src3">FlightCost · FRA · A320 · 26.12.2026 · '+T('снимок базы от 19.12.2026. Сравнили два плана построчно. По 18 линиям совпадают все показатели. Из исходных данных Excel независимо пересчитали вклад 20 линий и вычли лизинг. Совпадение итогов до цента проверяет арифметику модели. Фактических продаж перевозчика у нас нет.',
        'Database snapshot of 19 December 2026. Eighteen routes match on every measure. We independently recalculated the 20 contributions and lease costs from workbook inputs. The totals agree to the cent. This checks model arithmetic. Actual ticket sales were unavailable.',
        'Datenstand 19. Dezember 2026. Bei 18 Strecken sind alle Kennzahlen identisch. Wir haben die Beiträge aller 20 Strecken und die Leasingkosten mit den Eingabedaten der Tabellen unabhängig nachgerechnet. Die Summen stimmen auf den Cent überein. Tatsächliche Ticketverkäufe liegen uns nicht vor.')+'</li>')
    add('<li id="src4"><a href="https://www.iata.org/en/programs/ops-infra/slots/coordinated-airports/">IATA · Coordinated Airports</a> · <a href="https://fluko.org/en/flughaefen/flughaefen-level-3/">Fluko · Level 3 · Frankfurt</a></li></ol>')
    add('<details><summary>'+T('Допущения и формулы для проверки','Assumptions and formulas','Annahmen und Rechenweg')+'</summary>')
    add(p(f'Берём меньшее из 15% рынка и доли наших оборотов в общей частоте. На обеих линиях при выбранных частотах срабатывает предел 15%. За 57 дней наблюдений с 8 сентября по 3 ноября 2026 года конкуренты в модели выполняли в среднем {n(h["comp"],1)} оборота в неделю в Ганновер и {n(b["comp"],1)} в Брюссель.',
          f'We use the smaller of 15% and our share of total frequency. The 15% cap binds on both routes. During 57 days of observations from 8 September to 3 November 2026, the model recorded weekly competitor frequencies of {n(h["comp"],1)} for Hanover and {n(b["comp"],1)} for Brussels.',
          f'Wir verwenden den kleineren Wert aus 15 % und unserem Frequenzanteil. Auf beiden Strecken greift die Grenze von 15 %. In 57 Beobachtungstagen vom 8. September bis 3. November 2026 erfasste das Modell für die Konkurrenz im Wochenschnitt {n(h["comp"],1)} Umläufe nach Hannover und {n(b["comp"],1)} nach Brüssel.'))
    add(p(f'Цены предложений Aviasales за сентябрь–декабрь 2026 года умножаем на {n(1.25,2)} для оценки среднего чека. Для Ганновера есть наблюдения на 21 дату вылета туда и 33 обратно, для Брюсселя на 26 и 24. На всех четырёх плечах выборка ограничена. На продажу билетов закладываем 7% выручки.',
          f'We multiply Aviasales quotes from September–December 2026 by {n(1.25,2)} to estimate average fares. We have 21 outbound and 33 inbound departure dates for Hanover and 26 and 24 for Brussels. All four samples are sparse. Distribution costs are set at 7% of ticket revenue.',
          f'Wir multiplizieren die Preisangebote von Aviasales aus September bis Dezember 2026 mit {n(1.25,2)}. Für Hannover liegen 21 Hinflug- und 33 Rückflugtermine vor, für Brüssel 26 und 24. Alle vier Stichproben sind klein. Wir setzen 7 % der Ticketerlöse als Vertriebskosten an.'))
    add('<p class="formula">'+T('Остаток до лизинга = выручка от билетов × 93% − расходы на пассажиров − расходы на рейсы','Route contribution = ticket revenue × 93% − passenger costs − flight costs','Streckenbeitrag = Ticketerlöse × 93 % − Passagierkosten − Flugkosten')+'</p>')
    add(p(f'Проверим, сколько пассажиров мы можем потерять в Ганновере при тех же ценах. После комиссии и затрат на пассажира с одного билета остаётся {m(10*g["risk"]/annual(g),2)}. Делим экономию {m(dh)} на эту сумму. Получаем примерно {n(annual(g)*lost)} билет. В расчёте использованы неокруглённые суммы.',
          f'At unchanged fares each Hanover boarding leaves {m(10*g["risk"]/annual(g),2)} after distribution and passenger costs. Dividing the saving of {m(dh)} by this margin gives a threshold of about {n(annual(g)*lost)} boardings. We use unrounded inputs.',
          f'Bei unveränderten Preisen bleiben je Beförderung nach Vertriebs- und Passagierkosten {m(10*g["risk"]/annual(g),2)}. Die Einsparung von {m(dh)} geteilt durch diesen Betrag ergibt rund {n(annual(g)*lost)} Beförderungen. Wir rechnen mit ungerundeten Werten.'))
    add('</details></section>')
    add(route_map.SCRIPT)
    return R.page(R.article_title(SLUG), '\n'.join(parts))


if __name__ == '__main__':
    R.write_all(HERE, SLUG, build)
