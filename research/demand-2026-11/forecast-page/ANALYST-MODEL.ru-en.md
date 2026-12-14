# FlightCost · Модель прогноза / Forecast model

Версия / Edition `2026-11-28-analyst-v1`. Контрольный прогноз / Baseline forecast, 28 November 2026.

## Как повторить расчёт

Откройте `FlightCost-forecast.xlsx` в настольном Excel. В листе **Scenarios** задайте цены топлива, владение ВС, ставки и реакцию пассажиров на тариф. **World** и **Regions** пересчитают структурный прогноз, **Route comparison** покажет изменение маржи при фиксированной программе и сравнит варианты рейсов после изменения тарифа. «No launch» означает, что в сравниваемой сетке расчётная годовая прибыль не превышает ноль.

Цепочка мирового расчёта начинается с оценки ИКАО за 2025 год и изменения пассажирооборота IATA за январь–сентябрь 2026 года. Для IV квартала применён тот же темп, средняя дальность считается постоянной. Долгосрочный темп выведен из сопоставимых значений ИКАО ARC за 2015 и 2024 годы. Маршрутная поправка использует вес отложенной проверки только для покрытой части; между указанными горизонтами поправка интерполируется.

Доли 22 субрегионов получаются из страновых рядов. Страновая база складывается из наблюдаемых компонентов и распределённого остатка по положительным разрывам между наблюдаемой базой и оценкой WDI. Дальше используются местный темп и ВВП WEO или только ВВП при недостаточной истории. Деловой компонент использует опубликованные опросы, оценки мировых поездок и редактируемый темп. **Departure build** отдельно показывает маршрутную поправку по стране вылета. **Regions** использует географию регистрации перевозчика.

В **Sources** и `sources.json` один реестр источников. Для производной строки найдите идентификатор в книге, затем откройте указанный выпуск, таблицу или страницу первичной публикации. Если опубликованной строки нет, реестр указывает происхождение промежуточной оценки и её статус. Часть входов зависит от неполных государственных панелей и оценок вместо наблюдений.

Сценарии топлива используют годовые траектории EIA в реальном выражении. Применение темпов изменения американской цены конечного потребления к опорному споту и региональные коэффициенты заправки являются оценкой FlightCost. **Frozen** фиксирует спот технического среза. ТОиР складывается из ставок за блок-час и цикл, затем индексируется и учитывает возраст. Покупка использует годовой эквивалент цены за вычетом дисконтированной остаточной стоимости. Лизинг использует сухую ставку. Ввод для перекрытия ТОиР резервами предназначен для случаев, когда в лизинговых платежах уже учтены соответствующие денежные расходы.

В **Backtests** есть проверки тарифа, доли и объёма по США и Бразилии, включая вариант без изменения и вариант с эластичностью. У рядов нет сопоставимых данных о предельных расходах перевозчика на той же линии и на ту же дату. Поэтому перенос издержек в тариф остаётся допущением. Мировая и региональная линии в этой книге используют структурный прогноз. Сценарии затрат применяются к восьми выбранным парам.

## Modules

1. Copy the three data rows from **Module input** to the example UTF-8 CSV, preserving headers, the comma delimiter and decimal points. If needed, use an editor to convert a local Excel CSV export to that convention.
2. Run `python3 analyst_modules.py module-input-example.csv --out scenario-results`.
3. Paste *values only* from the three data rows of `scenario-results/module-results.csv` into **Module results** columns A–M, starting at A2. The workbook checks the release, scenario drivers, geography, years, direction and measurement unit. State is recalculated in column N.

`route-directions.csv.gz` contains both airport directions for the current issue's covered route panel. This panel covers a subset of world demand. An estimate split equally into two directions is marked in the direction basis. The module keeps the independent route projection and reweights it against the structural case. This step does not rerun the route projections against a new source vintage.

To rebuild the workbook from this release's model inputs, extract `forecast-inputs.json` and run the project's `analyst_workbook.mjs` with those inputs and an output XLSX path. Set `FLIGHTCOST_WORKSPACE_NODE_MODULES` to a workspace dependency directory with `@oai/artifact-tool`. The bilingual PDF in this package links to the same source IDs as the workbook.

### Network and timetable search

The separate FlightCost network archive includes a full-country solver example for Portugal in 2029 with 19 airports and the matching direct-route catalog. Download and unpack it as `network` beside this package. Use Python 3.11+, NumPy and SciPy with MILP support. Use the bundled example CSV, or copy **Network input** from Excel into a UTF-8 CSV with commas and decimal points. The worksheet exports a case called `workbook_pt`. [Download the published network module](https://flightcost.app/outputs/forecast-leased-network/%D0%A1%D0%B5%D1%82%D0%B8%20%D0%BF%D0%BE%20%D1%81%D1%82%D1%80%D0%B0%D0%BD%D0%B0%D0%BC.zip)

```sh
python3 analyst_cost_network.py \
  --snapshot network/portable/PT-2029 \
  --technical network/portable/markets-world/world-direct-options.zip \
  --runtime "Сети по странам.zip" \
  --scenarios analyst_cost_network_example.csv --case base_2029 \
  --out portugal-base --hubs LPPT
```

Omit `--hubs LPPT` to check all Portuguese bases. The module revalidates the original timetable at the new costs and reruns the schedule search. It reports the feasible programme, profit and an upper bound. The original files stay available for the baseline replay in `NETWORK-REPLAY.ru.md`. The solver's fare and demand menus remain fixed. The network worksheet therefore exports cost controls only. Fuel, maintenance, the common EUR-equivalent exposure multiplier and the lease or equity decision apply to the Portugal example. A network search with a revised fare or market response requires a compatible grid export.

## Workbook guide

Use **Scenarios** to change the drivers. **World** and **Regions** show the structural forecast. **Route comparison** shows the fixed-operation margin and searches the displayed fare, frequency and aircraft grid. **Sources** gives the document, table or page, vintage, units, coverage and status of each input. **Checks** shows numerical reconciliations and the independent JNB–CPT fuel replay.

Market evidence and cost inputs differ in coverage. The **Backtests** results from the US and Brazil are dated checks of fares, relative share and volume. Fuel-to-fare pass-through remains a scenario input. Regional and global aggregates continue to show the structural forecast until linked cost effects can be validated over a measured share of the market.
