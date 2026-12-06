# Проверка на 3, 5 и 10 лет · Forecasts at 3, 5 and 10 years · Prognosen über 3, 5 und 10 Jahre

## Русский

Для каждого года старта сравнили три оценки пассажиров авиакомпаний на 100 жителей через h лет. Первую получили переносом уровня в год старта. Вторую получили из роста реального ВВП и вылетов на жителя. Для третьей добавили рост реального потребления домохозяйств на жителя. Страну определяли по регистрации авиакомпании.

Модель заново подбирает коэффициенты на годовых логарифмических изменениях до года старта включительно. При обучении крайние значения отклика и факторов ограничены 2,5-м и 97,5-м процентилями. Для стандартизованных факторов штраф равен сумме квадратов коэффициентов, умноженной на 5. На вход прогноза подаётся логарифмическое изменение каждого фактора за предыдущие h лет, делённое на h. Для оценки на целевой год модель умножает стартовый уровень на exp(h × годовой логарифмический темп). Ряды WDI содержат последующие пересмотры.

В таблице ниже средняя абсолютная ошибка в пассажирах на 100 жителей. Каждый прогноз для пары «страна × год старта» имеет одинаковый вес. Полные результаты доступны в [CSV](income-horizons-scores.csv).

## English

At each origin, we compared three estimates of airline passengers per 100 residents h years ahead. The first carries forward the starting level. The second uses growth in real GDP and departures per resident. The third adds growth in real household consumption per resident. Country follows the airline’s registration.

For each origin, the model refits its coefficients on annual log changes through the origin year. Training outcomes and predictors are clipped to their 2.5th and 97.5th percentiles. The standardized predictors have a ridge penalty of 5. Each forecast input is the factor’s log change over the preceding h years divided by h. The forecast multiplies the starting level by exp(h × annual log growth). The WDI history includes later revisions.

The table gives mean absolute error in passengers per 100 residents. Each country–origin forecast has equal weight. The [CSV](income-horizons-scores.csv) contains the detailed results.

## Deutsch

Für jedes Startjahr vergleichen wir drei Schätzungen der Passagierzahl je 100 Einwohner nach h Jahren. Die erste schreibt das Ausgangsniveau fort. Die zweite verwendet das Wachstum von realem BIP und Abflügen je Einwohner. Die dritte ergänzt das Wachstum des realen Haushaltskonsums je Einwohner. Die Länderzuordnung richtet sich nach dem Registrierungsland der Fluggesellschaft.

Für jedes Startjahr schätzt das Modell die Koeffizienten mit jährlichen logarithmischen Änderungen bis einschließlich zum Startjahr. Zielgröße und Einflussgrößen werden im Training auf das 2,5. und 97,5. Perzentil begrenzt. Die standardisierten Einflussgrößen erhalten einen Ridge-Strafparameter von 5. In die Prognose geht die logarithmische Veränderung der vorausgehenden h Jahre geteilt durch h ein. Für den Zielwert multipliziert das Modell das Ausgangsniveau mit exp(h × jährliches logarithmisches Wachstum). Die WDI-Reihen enthalten spätere Revisionen.

Die Tabelle zeigt den mittleren absoluten Fehler in Passagieren je 100 Einwohner. Jede Kombination aus Land und Startjahr erhält das gleiche Gewicht. Die detaillierten Ergebnisse stehen in der [CSV-Datei](income-horizons-scores.csv).

## WDI · World · All

| Горизонт / Horizon / Jahre | Прогнозы / Forecasts / Prognosen | Страны / Countries / Länder | Стартовый уровень / Starting level / Ausgangsniveau | ВВП и вылеты / GDP and departures / BIP und Abflüge | С потреблением / Adding consumption / Mit Konsum |
|---:|---:|---:|---:|---:|---:|
| 3 | 3,219 | 150 | 31.78 | 35.85 | 35.83 |
| 5 | 2,777 | 144 | 37.31 | 43.95 | 43.86 |
| 10 | 1,904 | 118 | 54.69 | 69.54 | 69.25 |

[Реестр исходных выгрузок, версии и контрольные суммы / Source downloads and checksums / Quelldateien und Prüfsummen](income-horizons-sources.json) · [Код исходного исследования / Research code / Code der Untersuchung](../../demand-2026-11/atlas/forecast/history/income-horizons/horizons.py)
