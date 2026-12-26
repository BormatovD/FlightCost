"""Reconcile model outputs with workbook inputs, then export only aggregates."""
from pathlib import Path
import json
import sys
import openpyxl

HERE = Path(__file__).parent
src = Path(sys.argv[1])
case = json.loads((HERE/'out/case.json').read_text())
sensitivity = json.loads((src/'share-check.json').read_text())
book = openpyxl.load_workbook(src/'market-ru.xlsx',read_only=True)
legs = list(book.worksheets[3].values)[6:46]
costs = {}
for code in ['HAJ','BRU']:
    rows = [r for r in legs if r[1]=='FRA-'+code]
    assert len(rows)==2
    costs[code]={k:sum(r[j] for r in rows)/2 for k,j in [('fare',7),('fixed',10),('per_pax',11)]}
    l=case['market']['lines'][code]
    for share,trial in sensitivity.items():
        def contribution(freq):
            flights=freq*2*365.25/7
            pax=min(flights*153, l['marketPax']*min(float(share)/100,freq/(freq+l['comp'])))
            return pax*(costs[code]['fare']*1.25*.93-costs[code]['per_pax'])-flights*costs[code]['fixed']
        after=case['economic']['lines'][code]['f']
        assert abs(contribution(after)-contribution(4)-trial[code.lower()])<.001
        assert abs(trial['net']-trial['bru']-trial['haj'])<.001
book.close()
(HERE/'out/illustrations.json').write_text(json.dumps(dict(costs=costs,shares=sensitivity),indent=2)+'\n')
