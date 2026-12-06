"""Run with python evaluate.py <affordability source cache>. Outputs contain no microdata."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from calculate import UF, fare_table, read_survey, tail_difference

YEARS = [2019, 2020, 2021, 2023, 2024]
FEATURES = ['income', 'ratio']
TARGETS = ['share', 'frequency']
IPCA_URL = 'https://apisidra.ibge.gov.br/values/t/1737/n1/1/v/2266/p/201901-202412'


def annual_ipca(path):
    monthly = pd.DataFrame(json.loads(path.read_text())[1:])
    assert monthly.D3C.nunique() == 72 and set(monthly.D2C) == {'2266'}
    return monthly.V.astype(float).groupby(monthly.D3C.str[:4].astype(int)).mean().to_dict()


def read_waves(cache):
    hist = cache/'historical'
    indices = annual_ipca(hist/'ipca.json')
    manifest = json.loads((HERE/'sources.json').read_text())
    frames, fare_rows, audit = [], [], {}
    for year in YEARS:
        files = None
        if year < 2024:
            months = [f'{year}{m:02}.csv' for m in range(1,13)]
            files = [(hist/n,manifest[n]['bytes']) for n in months]
        fares, coverage = fare_table(cache,year,files)
        persons, checks = read_survey(cache,year)
        persons['state'] = persons.uf.map(UF)
        persons['obs_share'] = (persons.personal > 0).astype(int)
        persons['trips'] = persons.personal
        persons['year'] = year
        persons['income'] = 12*persons.monthly_income*indices[2023]/indices[year]
        persons['ratio'] = 12*persons.monthly_income/persons.state.map(fares.round_trip)
        persons['real_fare'] = persons.state.map(fares.round_trip)*indices[2023]/indices[year]
        chosen = ['year','state','w','psu','stratum','income','ratio','real_fare','obs_share','trips','extra']
        frames.append(persons[chosen])
        fare_rows.extend(dict(year=year,state=uf,round_trip_brl=r.round_trip,sold_seats=int(r.seats))
                         for uf,r in fares.iterrows())
        audit[year] = dict(usable=len(persons),raw_flyers=int(persons.obs_share.sum()),
                           national_fare=coverage['national_round_trip'],seat_coverage=coverage['matched_seats']/coverage['seats'],
                           round_trip_seats=int(coverage['matched_seats']),registry_seats=int(coverage['seats']),
                           sample_households=checks['households'],over_three=checks['censored_households'],
                           unreported_mode=int(checks.get('missing_mode_trips',0)),
                           hh_travel_pct=100*checks['weighted_travelling_hh']/checks['weighted_hh'],
                           parents16=checks['records16plus'],ipca=indices[year])
        print(year, 'usable',len(persons),'hh_travel',round(audit[year]['hh_travel_pct'],2),flush=True)
    p=pd.concat(frames,ignore_index=True)
    inventory = []
    for n in sorted(manifest):
        with (hist/n).open('rb') as f:
            inventory.append(dict(file=n,sha256=hashlib.file_digest(f,'sha256').hexdigest()))
    assert (p.w>0).all() and p.groupby('year').state.nunique().eq(27).all()
    return p,pd.DataFrame(fare_rows),audit,inventory


def design(data,feature,levels,scale,clip,state_effect):
    # Median normalization makes a change of currency/units immaterial.
    z=np.log1p(np.minimum(data[feature].to_numpy(),clip)/scale)
    columns=[np.ones(len(z)),z,z*z]
    columns.extend((data.year.to_numpy()==level).astype(float) for level in levels)
    if state_effect:
        columns.extend((data.state.to_numpy()==s).astype(float) for s in sorted(UF.values())[1:])
    return np.column_stack(columns)


def fit_pair(train, test, feature, state_effect=False, *, add_price=False):
    # Collapse identical design rows while preserving weighted totals exactly.
    g=train.assign(events=train.w*train.obs_share,trips_total=train.w*train.trips).groupby(
        ['year','state',feature],as_index=False,observed=True)[['w','events','trips_total']].sum()
    gy=g.groupby('year').w.transform('sum')
    wt=(g.w/gy/g.year.nunique()).to_numpy()
    order=np.argsort(g[feature].to_numpy())
    rank=(np.cumsum(wt[order])-wt[order]/2)/wt.sum()
    scale,clip=np.interp([.5,.999],rank,g[feature].to_numpy()[order])
    levels=sorted(map(int,set(g.year)))[:-1]
    X=design(g,feature,levels,scale,clip,state_effect)
    Z=design(test,feature,levels,scale,clip,state_effect)
    if add_price:
        # One additional coefficient on the real local fare, shared across years.
        fares=train[['year','state','real_fare']].drop_duplicates()
        assert len(fares)==len(fares.drop_duplicates(['year','state']))
        fare=g[['year','state']].merge(fares,how='left',validate='many_to_one',sort=False).real_fare
        price_center=float(wt@np.log(fare))
        X=np.column_stack([X,np.log(fare)-price_center])
        Z=np.column_stack([Z,np.log(test.real_fare)-price_center])
    out={}
    coefficients={}
    for target,v in [('share','events'),('frequency','trips_total')]:
        y=(g[v]/g.w).to_numpy()
        def objective(b):
            eta=X@b
            if target=='share':
                mu=expit(eta)
                value=wt@(np.logaddexp(0,eta)-y*eta)
            else:
                mu=np.exp(eta)
                value=wt@(mu-y*eta)
            return value,X.T@(wt*(mu-y))
        init=np.zeros(X.shape[1])
        init[0]=np.log(wt@y)
        b=minimize(objective,init,jac=True,method='BFGS',options=dict(gtol=2e-9,maxiter=700))
        assert np.max(np.abs(b.jac)) < 2e-7, (target,b.message,np.max(np.abs(b.jac)))
        eta=Z@b.x
        out[target]=expit(eta) if target=='share' else np.exp(eta)
        coefficients[target]=b.x.tolist()
    return out,dict(median=scale,upper_clip=clip,year_dummies=levels,
                    base_year=int(g.year.max()),state_effect=state_effect,coefficients=coefficients,
                    price_center=price_center if add_price else None)


def state_facts(p):
    a=p.assign(residents=p.w,people=p.w*p.obs_share,total_trips=p.w*p.trips).groupby('state').agg(
        n=('w','size'),sample_flyers=('obs_share','sum'),residents=('residents','sum'),
        people=('people','sum'),total_trips=('total_trips','sum'))
    return a.assign(actual_share=a.people/a.residents,actual_frequency=a.total_trips/a.residents)


def predict(train,test,state_effect):
    forecasts={}
    coeff={}
    for feature in FEATURES:
        estimates,coeff[feature]=fit_pair(train,test,feature,state_effect)
        for target in TARGETS:
            forecasts[f'{feature}_{target}']=estimates[target]
    return forecasts,coeff


def aggregate(future,input_data,forecasts):
    frame=state_facts(future)
    for key,estimate in forecasts.items():
        frame[key]=(input_data.w*estimate).groupby(input_data.state).sum()/input_data.groupby('state').w.sum()
    return frame


def score(states):
    rows=[]
    for y in TARGETS:
        actual=states[f'actual_{y}']
        errors={k:100*(states[f'{k}_{y}']-actual) for k in FEATURES}
        a,b=errors.values()
        pop=states.residents
        for metric,func in [('mae',lambda e:e.abs().mean()),('rmse',lambda e:np.sqrt(np.mean(e**2))),
                            ('population_mae',lambda e:np.average(abs(e),weights=pop))]:
            left,right=func(a),func(b)
            rows.append(dict(target=y,metric=metric,income=left,ratio=right,
                             gain_pct=100*(left-right)/left,states_won=int((abs(b)<abs(a)).sum())))
    return rows


def sampling_intervals(test,forecasts):
    # Stratified pairs of observed PSU totals; fitted coefficients and covariates'
    # generating process treated as fixed. Resample the weighted residuals themselves.
    p=pd.DataFrame({'state':test.state,'stratum':test.stratum,'psu':test.psu,'w':test.w})
    for f in FEATURES:
        for target,obs in [('share',test.obs_share),('frequency',test.trips)]:
            key=f'{f}_{target}'
            p[key]=test.w*(forecasts[key]-obs)
    psus=p.groupby(['state','stratum','psu']).sum().reset_index()
    values=['w','income_share','ratio_share','income_frequency','ratio_frequency']
    states=sorted(UF.values())
    draws=np.zeros((500,len(states),len(values)))
    rng=np.random.default_rng(3415)
    for (state,_),group in psus.groupby(['state','stratum']):
        a=group[values].to_numpy()
        n=len(a)
        counts=rng.multinomial(n,np.full(n,1/n),size=len(draws))
        draws[:,states.index(state)]+=counts@a
    resid=100*draws[:,:,1:]/draws[:,:,:1]
    losses=np.abs(resid).mean(axis=1)
    out={}
    for i,k in [(0,'share'),(2,'frequency')]:
        gain=100*(losses[:,i]-losses[:,i+1])/losses[:,i]
        out[k]=np.quantile(gain,[.025,.975]).tolist()
    return out


def historical_gradients(p):
    p=p.copy()
    p['band']=pd.cut(p.ratio,[-np.inf,10,20,30,50,80,np.inf],right=False,
                     labels=['<10','10–20','20–30','30–50','50–80','80+'])
    out=[]
    for (year,band),g in p.groupby(['year','band'],observed=True):
        out.append(dict(year=year,band=str(band),n=len(g),sample_flyers=int(g.obs_share.sum()),
                        share_pct=100*np.average(g.obs_share,weights=g.w),
                        trips_per100=100*np.average(g.trips,weights=g.w)))
    return pd.DataFrame(out)


def wave_landmarks(p):
    rows=[]
    for year, g in p.groupby('year'):
        values=g.ratio.to_numpy()
        order=np.argsort(values)
        w=g.w.to_numpy()[order]
        rank=(w.cumsum()-w/2)/w.sum()
        lo,q80,q90,hi=np.interp([.01,.8,.9,.99],rank,values[order])
        grid=np.linspace(lo,hi,2501)
        test=pd.DataFrame(dict(ratio=grid,year=year,state='SP'))
        pred,_=fit_pair(g,test,'ratio')
        row=dict(year=year,n=len(g),share_pct=100*np.average(g.obs_share,weights=g.w),
                 trips_per100=100*np.average(g.trips,weights=g.w))
        for pct in [1,2,5]:
            prob=pred['share']*100
            hits=np.flatnonzero((prob[:-1]<pct)&(prob[1:]>=pct))
            row[f'ratio_at_{pct}pct']=np.interp(pct,prob[hits[0]:hits[0]+2],grid[hits[0]:hits[0]+2]) if len(hits) else np.nan
        for label,mask in [('d9',(g.ratio>q80)&(g.ratio<=q90)),('d10',g.ratio>q90)]:
            row[label+'_trips100']=100*np.average(g.trips[mask],weights=g.w[mask])
        grouped=g.assign(decile=np.select([g.ratio>q90,g.ratio>q80],[10,9],default=0)).reset_index(drop=True)
        tail=tail_difference(grouped,grouped.trips)
        row['tail_gain_low95'],row['tail_gain_high95']=np.array(tail['ci95'])*100
        ninth=grouped[grouped.decile==9]
        row['tail_gain_worst_case']=row['d10_trips100']-100*np.average(ninth.trips+ninth.extra,weights=ninth.w)
        rows.append(row)
    return pd.DataFrame(rows)


def run(cache):
    p,fares,audit,manifest=read_waves(cache)
    annual=p[p.year.isin([2020,2021,2023])]
    future=p[p.year==2024].copy()
    last=p[p.year==2023].copy()
    scores=[]
    tables={}
    coefficients={}
    intervals={}
    configs=[
        ('inputs_2023',annual,last,False),
        ('observed_2024',annual,future,False),
        ('only_2023',last,future,False),
        ('state_intercepts',annual,future,True),
        ('with_2019',p[p.year<2024],future,False),
    ]
    for name,train,input_data,with_states in configs:
        assert train.year.max()==2023
        x=input_data.copy()
        # Carry the last observed travel climate into the target year.
        x['year']=2024
        forecast,coeff=predict(train,x,with_states)
        coefficients[name]=coeff
        if name in ('inputs_2023','observed_2024'):
            combined,params=fit_pair(train,x,'income',add_price=True)
            coefficients[name]['income_plus_fare']=params
            for target in TARGETS:
                forecast[f'income_plus_fare_{target}']=combined[target]
        states=aggregate(future,x,forecast)
        tables[name]=states
        scores.extend(dict(scenario=name,**row) for row in score(states))
        if name=='observed_2024':
            intervals[name]=sampling_intervals(future,forecast)
        if name=='inputs_2023':
            fixed={f'{f}_{t}':future.state.map(states[f'{f}_{t}']) for f in FEATURES for t in TARGETS}
            intervals[name]=sampling_intervals(future,fixed)
        print('scored',name,flush=True)
    # Earlier out-of-time tests use only survey waves preceding each test.
    for year in [2021,2023]:
        train=annual[annual.year<year]
        test=annual[annual.year==year]
        forecast,_=predict(train,test,False)
        scores.extend(dict(scenario=f'holdout_{year}',**row) for row in score(aggregate(test,test,forecast)))
    # The 2023 survey was first released in September 2024. Simulate the more
    # restrictive cutoff using only wave years already released by January 2024.
    earlier=annual[annual.year<=2021]
    old_inputs=earlier[earlier.year==2021].assign(year=2024)
    forecast,_=predict(earlier,old_inputs,False)
    scores.extend(dict(scenario='published_waves_2021',**row) for row in score(aggregate(future,old_inputs,forecast)))
    # Persistence is a useful benchmark for the amount of geographic variation
    # captured by last year's actual UF level without using fares or incomes.
    persistence=state_facts(last)
    state=tables['observed_2024'].copy()
    anchored=state.copy()
    for target in TARGETS:
        state[f'last_{target}']=persistence[f'actual_{target}']
        for feature in FEATURES:
            key=f'{feature}_{target}'
            change=state[key]-tables['inputs_2023'][key]
            est=(state[f'last_{target}']+change).clip(lower=0,upper=1 if target=='share' else None)
            anchored[key]=est
            state['anchored_'+key]=est
        for name in ['inputs_2023','state_intercepts']:
            for feature in FEATURES:
                state[f'{name}_{feature}_{target}']=tables[name][f'{feature}_{target}']
        state[f'gain_{target}']=100*(abs(state[f'income_{target}']-state[f'actual_{target}'])-
                                     abs(state[f'ratio_{target}']-state[f'actual_{target}']))
    assert len(state)==27
    scores.extend(dict(scenario='anchored_change',**row) for row in score(anchored))
    for scenario in ['inputs_2023','observed_2024']:
        for target in TARGETS:
            table=tables[scenario]
            error=100*(table[f'income_plus_fare_{target}']-table[f'actual_{target}']).abs()
            previous=100*(table[f'income_{target}']-table[f'actual_{target}']).abs()
            scores.append(dict(scenario=scenario+'_free_price',target=target,metric='mae',
                          income=previous.mean(),ratio=error.mean(),gain_pct=100*(1-error.mean()/previous.mean()),
                          states_won=int((error<previous).sum())))
    state.to_csv(HERE/'states.csv')
    fares.to_csv(HERE/'fares-by-year.csv',index=False)
    wave_landmarks(p).to_csv(HERE/'landmarks.csv',index=False)
    historical_gradients(p).to_csv(HERE/'waves.csv',index=False)
    score_frame=pd.DataFrame(scores)
    score_frame['comparison_model']=np.where(score_frame.scenario.str.endswith('_free_price'),'income_plus_fare','ratio')
    score_frame.to_csv(HERE/'scores.csv',index=False)
    meta=dict(waves=audit,coefficients=coefficients,ipca_url=IPCA_URL,sources=manifest,
              survey_bootstrap_gain_interval=intervals,
              persistence_mae={t:100*np.mean(abs(state[f'last_{t}']-state[f'actual_{t}'])) for t in TARGETS})
    (HERE/'audit.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('cache',type=Path)
    run(args.parse_args().cache)
