"""Offline paired rolling forecasts. Run: python horizons.py analysis/demand-atlas-0064j."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

HERE=Path(__file__).resolve().parent
ATLAS=HERE.parents[2]
sys.path.insert(0,str(ATLAS/'changes'))
from macro_backtest import annual_panel

HORIZONS=(3,5,10)
MODEL_COLS=['base','income','known','flat']


def eurostat(path, registry):
    d=json.loads(path.read_text())
    assert d['id'][-2:]==['geo','time'] and all(s==1 for s in d['size'][:-2])
    rows=[]
    for geo,i in d['dimension']['geo']['category']['index'].items():
        cc={'EL':'GR','UK':'GB'}.get(geo,geo)
        if cc not in registry: continue
        for s,j in d['dimension']['time']['category']['index'].items():
            loc=str(i*d['size'][-1]+j)
            flag=d.get('status',{}).get(loc,'')
            v=d['value'].get(loc)
            rows.append((cc,int(s),float(v) if v is not None and 'u' not in flag else np.nan,'b' in flag))
    return pd.DataFrame(rows,columns=['cc','year','value','broken']).set_index(['cc','year'])


def europe(cache,registry,domestic=False):
    cols={}
    for name in ['income','pop15_64','pop65','domestic' if domestic else 'trips']:
        d=eurostat(cache/(name+'.json'),registry)
        cols[name]=d.value
        cols[name+'_b']=d.broken
    a=pd.DataFrame(cols)
    name='domestic' if domestic else 'trips'
    a['y']=100*a[name]/(a.pop15_64+a.pop65)
    a['y_b']=a[[name+'_b','pop15_64_b','pop65_b']].eq(True).any(axis=1)
    return a.rename(columns={'income':'x','income_b':'x_b'})[['y','x','y_b','x_b']].reset_index()


def british(cache):
    sys.path.insert(0,str(ATLAS/'catchments'))
    from test_income import growth, workbook, benchmark
    raw=cache/'raw'
    real=workbook(raw/'ons-real-regions.xlsx','Table 6')
    nominal=workbook(raw/'ons-gdhi-regions.xlsx','Table 3')
    cpi=benchmark.annual_csv(raw,'d7bt')
    weights=json.loads((ATLAS/'catchments/results.json').read_text())['weights']['2003']
    records=json.loads((ATLAS/'income_results.json').read_text())['partners']['panel']
    panel=pd.DataFrame(records).rename(columns={'airport':'cc','real_fare':'fare'})
    panel['y']=panel.pax/1000
    panel=panel[panel.year<=2024].copy()
    regional={}
    for cc,entry in weights.items():
        level=100.
        for year in range(1998,2025):
            rates=growth(real,nominal,cpi,year,True)
            level*=np.exp(sum(w*rates[code] for code,w in entry['weights'].items()))
            regional[cc,year]=level
    panel['x']=[regional[c,y] for c,y in zip(panel.cc,panel.year)]
    return panel.assign(x_b=False,y_b=False)


def world(cache,registry):
    panel=annual_panel(cache/'changes',registry,1960,2023)
    rows=[]
    for cc,d in panel.items():
        for y,p in d.get('pop',{}).items():
            air=d.get('airlines',{}).get(y)
            rows.append(dict(cc=cc,year=y,y=100*air/p if air and p>0 else np.nan,
                      x=d['consumption'].get(y),gdp=d.get('gdp',{}).get(y,np.nan)/p if p else np.nan,
                      departures=100*d.get('departures',{}).get(y,np.nan)/p if p else np.nan,
                      y_b=False,x_b=False))
    return pd.DataFrame(rows)


def household_carriers(cache,registry,panel):
    # Use one income series throughout each country; indexes/levels enter only as growth.
    from income_test import annual_csv
    iso={v['iso3']:k for k,v in registry.items()}
    src=pd.read_csv(cache/'changes/oecd-2003-2024.csv')
    assert set(src.MEASURE)=={'B6GS1M_R_POP'} and set(src.UNIT_MEASURE)=={'IX'}
    observed={(iso[r.REF_AREA],int(r.TIME_PERIOD)):r.OBS_VALUE for r in src.itertuples()
              if r.REF_AREA in iso and r.OBS_STATUS=='A' and iso[r.REF_AREA] not in ('US','GB')}
    sources={cc:'OECD' for cc,_ in observed}
    us=pd.read_csv(cache/'horizons/us-income.csv')
    observed.update({('US',int(d[:4])):v for d,v in zip(us.observation_date,us.A229RX0A048NBEA)})
    observed.update({('GB',y):v for y,v in annual_csv(cache/'raw','crxx').items()})
    sources.update(US='BEA',GB='ONS')
    panel=panel[panel.cc.isin(sources)].copy()
    panel['x']=[observed.get((c,y),np.nan) for c,y in zip(panel.cc,panel.year)]
    return panel


def lag_changes(panel,h,cols):
    # No link across a coded break. A break in the first year is permissible.
    panel=panel.sort_values(['cc','year']).copy()
    for k in cols:
        flag=panel[k+'_b'].eq(True) if k+'_b' in panel else pd.Series(False,index=panel.index)
        panel[k+'_segment']=flag.groupby(panel.cc).cumsum()
    end=panel[['cc','year',*cols,*[c+'_segment' for c in cols]]].copy()
    start=end.copy()
    start.year+=h
    d=end.merge(start,on=['cc','year'],suffixes=('','_start'),validate='one_to_one')
    for k in cols:
        ok=d[k].gt(0)&d[k+'_start'].gt(0)&d[k+'_segment'].eq(d[k+'_segment_start'])
        d['d_'+k]=np.log(d[k].where(ok)/d[k+'_start'].where(ok))
    return d


def design_fit(train,test,features):
    # Cross-country annual log-change model, refitted at each forecast origin.
    # Both variants get the same target, rows, and intercept. Bound large shifts
    # using limits estimated strictly in training; slopes may have either sign.
    y=train.d_y.to_numpy()
    y=np.clip(y,*np.quantile(y,[.025,.975]))
    if not features:return np.full(len(test),np.mean(y))
    X=train[features].to_numpy()
    lower,upper=np.quantile(X,[.025,.975],axis=0)
    X=np.clip(X,lower,upper)
    mean=X.mean(axis=0)
    scale=X.std(axis=0)
    scale[scale<1e-12]=1.
    X=(X-mean)/scale
    beta=np.linalg.solve(X.T@X+5*np.eye(len(features)),X.T@(y-y.mean()))
    return y.mean()+((np.clip(test[features].to_numpy(),lower,upper)-mean)/scale)@beta


def forecasts(dataset,df,regions):
    extra={'world':['gdp','departures'],'household_carriers':['gdp','departures'],'britain':['seats','fare']}.get(dataset,[])
    cols=['y','x',*extra]
    annual=lag_changes(df,1,cols).dropna(subset=['d_'+c for c in cols])
    all_rows=[]
    assoc=[]
    for h in HORIZONS:
        changes=lag_changes(df,h,cols)
        future=changes.rename(columns={'year':'target'})
        future['origin']=future.target-h
        # Realised joint growth is analysed even if the pre-origin history is short.
        observed=future.dropna(subset=['d_x','d_y'])[['cc','origin','target','d_y','d_x']].copy()
        observed['region']=observed.cc.map(regions);observed['h']=h
        assoc.append(observed)
        prior=changes[['cc','year',*['d_'+c for c in cols]]].rename(columns={'year':'origin',**{'d_'+c:'prior_'+c for c in cols}})
        lagged_y=changes[['cc','year','d_y']].rename(columns={'d_y':'previous_traffic'})
        lagged_y.year+=1
        lagged_y.previous_traffic/=h
        momentum_train=annual.merge(lagged_y,on=['cc','year'],validate='one_to_one').dropna(subset=['previous_traffic'])
        z=future.merge(prior,on=['cc','origin'],validate='one_to_one')
        # For the actual forecast the future income value is optional.
        z=z.dropna(subset=['d_y',*['prior_'+c for c in cols]])
        if dataset in ('britain','world','household_carriers'):
            z=z[z.origin>=2003] if dataset=='britain' else z[z.origin>=1990]
        for origin,g in z.groupby('origin'):
            train=annual[annual.year<=origin]
            if train.cc.nunique()<3 or train.year.nunique()<2 or len(train)<12:continue
            # Each forecast has observed demand and factors at origin and origin-h.
            g=g.copy()
            scenario=pd.DataFrame({'d_'+c:g['prior_'+c].to_numpy()/h for c in ['x',*extra]})
            base=design_fit(train,scenario,['d_'+c for c in extra])
            plus=design_fit(train,scenario,['d_'+c for c in [*extra,'x']])
            oracle=scenario.copy();oracle['d_x']=g.d_x.to_numpy()/h
            known=design_fit(train,oracle,['d_'+c for c in [*extra,'x']])
            anchor=g.y_start.to_numpy()
            result=pd.DataFrame(dict(dataset=dataset,cc=g.cc,region=g.cc.map(regions),origin=origin,
                target=origin+h,h=h,actual=g.y,anchor=anchor,
                base=anchor*np.exp(h*base),income=anchor*np.exp(h*plus),known=anchor*np.exp(h*known),flat=anchor,
                trend_base=np.nan,trend_income=np.nan,
                n_train=len(train),train_last=int(train.year.max()),prior_income_pct=np.expm1(g.prior_x)*100,
                actual_income_pct=np.expm1(g.d_x)*100))
            train_with_trend=momentum_train[momentum_train.year<=origin]
            if train_with_trend.cc.nunique()>=3 and train_with_trend.year.nunique()>=2 and len(train_with_trend)>=12:
                scenario['previous_traffic']=g.prior_y.to_numpy()/h
                controls=['previous_traffic',*['d_'+c for c in extra]]
                for output,features in [('trend_base',controls),('trend_income',[*controls,'d_x'])]:
                    result[output]=anchor*np.exp(h*design_fit(train_with_trend,scenario,features))
            all_rows.append(result)
    cases=pd.concat(all_rows,ignore_index=True) if all_rows else pd.DataFrame()
    return cases,pd.concat(assoc,ignore_index=True).assign(dataset=dataset)


def metrics(d):
    err={c:(d[c]-d.actual).abs().mean() for c in MODEL_COLS}
    known=d.dropna(subset=['known'])
    kb=(known.base-known.actual).abs().mean()
    trend=d.dropna(subset=['trend_base','trend_income'])
    tb=(trend.trend_base-trend.actual).abs().mean()
    ti=(trend.trend_income-trend.actual).abs().mean()
    base_errors=(d.base-d.actual).abs()
    model_errors=(d.income-d.actual).abs()
    sums=pd.DataFrame({'before':base_errors,'after':model_errors}).groupby(d.origin).sum()
    loo=sums.sum()-sums if len(sums)>1 else pd.DataFrame()
    leave_gain=100*(1-loo.after/loo.before) if len(loo) else pd.Series(dtype=float)
    return dict(n=len(d),countries=d.cc.nunique(),starts=d.origin.nunique(),
        first_origin=d.origin.min(),last_origin=d.origin.max(),
        first_target=d.target.min(),last_target=d.target.max(),**err,
        gain=100*(1-err['income']/err['base']) if err['base'] else np.nan,
        known_n=len(known),known_gain=100*(1-err['known']/kb) if kb else np.nan,
        trend_n=len(trend),trend_base=tb,trend_income=ti,trend_gain=100*(1-ti/tb) if tb>0 else np.nan,
        omit_start_min=leave_gain.min(),omit_start_max=leave_gain.max(),
        wins=(abs(d.income-d.actual)<abs(d.base-d.actual)).mean()*100,
        median_origin_gain=np.median([100*(1-(abs(g.income-g.actual).sum()/abs(g.base-g.actual).sum())) for _,g in d.groupby('origin')]))


def correlation(d):
    # Remove the start-year mean before correlating to reduce common reopening/trend effects.
    by_start=d.groupby('origin')
    centered=d[['d_y','d_x']]-by_start[['d_y','d_x']].transform('mean')
    centered=centered[by_start.cc.transform('size')>=2]
    rho=lambda x,y: spearmanr(x,y).statistic if len(x)>=4 and x.nunique()>1 and y.nunique()>1 else np.nan
    return dict(correlation_n=len(d),rho=rho(d.d_x,d.d_y),
        rho_net_year=rho(centered.d_x,centered.d_y))


def build(cache):
    registry=json.loads((ATLAS/'catchments/coverage.json').read_text())['countries']
    regions={cc:r['region'] for cc,r in registry.items()}
    cases=[]; associations=[]
    global_panel=world(cache,registry)
    regions.update({c:'Northern Europe' for c in ['EGLL','EGKK','EGSS','EGCC','EGGW']})
    for name,panel in [('europe',europe(cache/'horizons',registry)),
                       ('europe_domestic',europe(cache/'horizons',registry,True)),
                       ('britain',british(cache)),('household_carriers',household_carriers(cache,registry,global_panel)),('world',global_panel)]:
        a,b=forecasts(name,panel,regions);cases.append(a);associations.append(b)
    cases=pd.concat(cases,ignore_index=True);association=pd.concat(associations,ignore_index=True)
    assert (cases.train_last<=cases.origin).all() and (cases.target-cases.origin==cases.h).all()
    assert not cases.duplicated(['dataset','cc','h','origin']).any()
    # Keep empty horizon/region cells visible and distinguish description from forecast.
    groups=[]
    for name in cases.dataset.unique():
        rlist=sorted(set(regions.values())) if name=='world' else sorted(set(association.loc[association.dataset==name,'region']))
        for h in HORIZONS:
            sample=cases[(cases.dataset==name)&(cases.h==h)]
            pairs=association[(association.dataset==name)&(association.h==h)]
            for reg in ['All',*rlist]:
                s=sample if reg=='All' else sample[sample.region==reg]
                p=pairs if reg=='All' else pairs[pairs.region==reg]
                groups.append(dict(dataset=name,h=h,region=reg,**(metrics(s) if len(s) else {'n':0}),**correlation(p)))
    cases.to_csv(HERE/'cases.csv',index=False)
    pd.DataFrame(groups).to_csv(HERE/'scores.csv',index=False)
    association.to_csv(HERE/'observed-changes.csv',index=False)
    strata=[]
    for (dataset,h),g in cases.groupby(['dataset','h']):
        for label,part in [('through_2019',g[g.target<=2019]),('ends_2020_21',g[g.target.isin([2020,2021])]),('from_2022',g[g.target>=2022])]:
            if len(part):strata.append(dict(dataset=dataset,h=h,period=label,**metrics(part)))
    pd.DataFrame(strata).to_csv(HERE/'periods.csv',index=False)

if __name__=='__main__':
    build(Path(sys.argv[1]))
