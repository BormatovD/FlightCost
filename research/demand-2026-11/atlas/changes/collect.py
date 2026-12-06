"""Cache a bounded set of public annual observations for the descriptive comparisons."""
import argparse
import hashlib
import json
import io
import gzip
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

INDICATORS={'pop':'SP.POP.TOTL','gdp':'NY.GDP.MKTP.KD','consumption':'NE.CON.PRVT.PC.KD','airlines':'IS.AIR.PSGR'}
MACRO_INDICATORS={'urban':'SP.URB.TOTL','departures':'IS.AIR.DPRT'}
OECD=('https://sdmx.oecd.org/public/rest/v1/data/OECD.SDD.NAD,DSD_HHDASH@DF_HHDASH_INDIC,1.0/'
      'A..B6GS1M_R_POP.?startPeriod=2003&endPeriod=2024&format=csvfile')

def fetch(cache):
    cache.mkdir(exist_ok=True,parents=True)
    sources={k+'.zip':f'https://api.worldbank.org/v2/en/indicator/{code}?downloadformat=csv' for k,code in (INDICATORS|MACRO_INDICATORS).items()}
    sources['oecd-2003-2024.csv']=OECD
    sources['eurostat-2003-2024.json']='https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/tepsr_wc310?lang=EN&sinceTimePeriod=2003&untilTimePeriod=2024'
    estat = 'https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/'
    national_accounts = {
        'b6g-received': 'nasa_10_nf_tr?na_item=B6G&sector=S14_S15&unit=CP_MNAC&direct=RECV',
        'nominal-consumption': 'nama_10_gdp?na_item=P31_S14_S15&unit=CP_MNAC',
        'real-consumption': 'nama_10_gdp?na_item=P31_S14_S15&unit=CLV20_MNAC',
        'population-nc': 'nama_10_pe?na_item=POP_NC&unit=THS_PER',
    }
    for name, query in national_accounts.items():
        sources[name+'-2003-2023.json']=estat+query+'&sinceTimePeriod=2003&untilTimePeriod=2023'
    for cc in ('de','es','fr','it','nl'):
        sources[f'routes-{cc}-2003.tsv.gz']=(f'https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/avia_par_{cc}/'
                                            'M.PAS.PAS_CRD.?startPeriod=2003-01&endPeriod=2003-12&format=TSV&compressed=true')
    sources['un-consumption.xlsx']='https://unstats.un.org/unsd/amaapi/api/file/6'
    sources['bitre-city.csv']=('https://data.gov.au/data/dataset/d9fbffaa-836f-4f52-80e8-324249ff269f/'
                               'resource/ebcafd83-9514-4f72-a995-fe7ee90cb9da/download/city_pairs.csv')
    sources['organizedviolencecy-261-csv.zip']='https://ucdp.uu.se/downloads/organizedviolencecy/organizedviolencecy-261-csv.zip'
    sources['borders.zip']='https://naturalearth.s3.amazonaws.com/50m_cultural/ne_50m_admin_0_map_units.zip'
    manifest={}
    for name,url in sources.items():
        path=cache/name
        if path.exists():
            data=path.read_bytes()
        else:
            limit=18000000 if name=='bitre-city.csv' else 9000000
            with urlopen(Request(url,headers={'User-Agent':'FlightCost aviation research',**({'Accept':'application/vnd.sdmx.data+csv;version=2.0.0'} if name.startswith('oecd-') else {})}),timeout=45) as response:
                data=response.read(limit+1)
            if not data or len(data)>limit: raise ValueError(name)
            if name=='borders.zip':
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    assert 'ne_50m_admin_0_map_units.shp' in z.namelist()
            elif name=='organizedviolencecy-261-csv.zip':
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    assert 'OrganizedViolenceCYDataSet26_1.csv' in z.namelist()
            elif name.endswith('.zip'):
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    assert len([n for n in z.namelist() if n.startswith('API_')])==1
            elif name.endswith('.xlsx'):
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    assert 'xl/workbook.xml' in z.namelist()
            elif name.endswith('.tsv.gz'):
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as tsv:
                    assert b'airp_pr' in tsv.readline(4096)
            elif name.endswith('.json'):
                assert json.loads(data)['class']=='dataset'
            elif name=='bitre-city.csv':
                assert {b'AustralianPort',b'ForeignPort',b'Passengers_Total'} <= set(data.splitlines()[0].split(b','))
            elif b'OBS_VALUE' not in data.splitlines()[0]:raise ValueError((name,data[:160]))
            tmp=cache/(name+'.part')
            tmp.write_bytes(data)
            tmp.replace(path)
        manifest[name]={'url':url,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    (cache/'sources.json').write_text(json.dumps(manifest,indent=2)+'\n')
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('cache',type=Path)
    fetch(ap.parse_args().cache)
