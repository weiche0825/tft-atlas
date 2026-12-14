"""Daily public Riot catalog update. Optional authorized meta JSON feed. No OP.GG scraping."""
import os,json,urllib.request,datetime,pathlib,tempfile,shutil,sys,re,math,copy,hashlib
from html import unescape
ROOT=pathlib.Path(__file__).resolve().parent
DD='https://ddragon.leagueoflegends.com'
def fetch(url):
    if not url.startswith('https://'): raise ValueError('HTTPS only')
    req=urllib.request.Request(url,headers={'User-Agent':'TFT-Atlas/1.0 (public catalog; daily refresh)'})
    with urllib.request.urlopen(req,timeout=45) as r: return json.load(r)
def plain(s): return unescape(re.sub('<[^>]+>',' ',s or '')).strip()
def write(name,obj):
    p=ROOT/name
    if p.exists(): shutil.copyfile(p,p.with_suffix('.previous.json'))
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=ROOT,delete=False) as f:
        json.dump(obj,f,ensure_ascii=False,separators=(',',':')); path=f.name
    os.replace(path,p)
def norm(s): return ''.join(c.lower() for c in (s or '') if c.isalnum())
def catalog():
    # Prefer the verified S19 asset branch; do not silently mix future sets with S19 statistics.
    version=next(v for v in fetch(DD+'/api/versions.json') if v.startswith('16.24.'))
    base=f'{DD}/cdn/{version}'
    out={'version':version,'updated':datetime.datetime.now(datetime.timezone.utc).isoformat()}
    for key,filename,group in [('champions','tft-champion','tft-champion'),('items','tft-item','tft-item'),('augments','tft-augments','tft-augment')]:
        en=fetch(f'{base}/data/en_US/{filename}.json')['data']; zh=fetch(f'{base}/data/zh_TW/{filename}.json')['data']
        rows=[]
        for id,x in en.items():
            z=zh.get(id,{}) or {}; im=x.get('image') or {}; fn=im.get('icon') or im.get('full')
            rows.append({'id':id,'name':x['name'],'zh':z.get('name') or x['name'],'cost':x.get('cost'),'rarity':x.get('rarity') if x.get('rarity') in [1,2,3] else None,'traits':[],'desc':plain(z.get('description') or x.get('description')),'image':f'{base}/img/{group}/{fn}' if fn else ''})
        if not rows or (key=='champions' and len(rows)<30): raise ValueError(f'Incomplete {key}')
        out[key]=rows
    # Optional enrichment: preserve verified Riot catalog even if CommunityDragon is unavailable.
    try:
        cd=fetch('https://raw.communitydragon.org/16.24/cdragon/tft/zh_tw.json')
        sets=[s for s in cd.get('setData',[]) if str(s.get('number'))=='19']; s=next((s for s in sets if 'standard' in str(s.get('mutator','')).lower()),sets[0] if sets else {})
        byid={a.get('apiName'):a for a in s.get('champions',[])}; byname={norm(a.get('name')):a for a in s.get('champions',[])}
        for c in out['champions']:
            a=byid.get(c['id']) or byname.get(norm(c['zh']))
            if a: c['traits']=a.get('traits') or [];c['desc']=plain((a.get('ability') or {}).get('desc')) or c['desc']
        byid={a.get('apiName'):a for a in cd.get('items',[])};byname={norm(a.get('name')):a for a in cd.get('items',[])}
        for c in out['augments']+out['items']:
            a=byid.get(c['id']) or byname.get(norm(c['zh']))
            if a: c['desc']=plain(a.get('desc')) or c['desc'];c['rarity']=a.get('tier') if a.get('tier') in [1,2,3] else c['rarity']
    except Exception as e: print('Optional CommunityDragon enrichment failed:',e,file=sys.stderr)
    return out

def meta_valid(x):
    if x.get('set')!=19 or not isinstance(x.get('patch'),str) or not isinstance(x.get('date'),str):return False
    try: datetime.date.fromisoformat(x['date'])
    except ValueError:return False
    if not all(isinstance(x.get(k),list) and x[k] for k in ('comps','items','augments')): return False
    for r in x['comps']:
        if not isinstance(r.get('name'),str) or not isinstance(r.get('zh'),str) or not isinstance(r.get('units'),list) or not all(isinstance(n,str) for n in r['units']):return False
    for k in ('comps','items','augments'):
        for r in x[k]:
            if not isinstance(r.get('name'),str) or not isinstance(r.get('source'),str) or not r['source'].startswith('https://'):return False
            if any(r.get(n) is not None and (isinstance(r[n],bool) or not isinstance(r[n],(int,float))) for n in ('avg','top','win','pick','games')):return False
    return True
def merge_authorized(feeds):
    # All feeds must have a common current set, main patch and date. Source records
    # stay separate; exact unit multiset + patch + required condition only.
    out=copy.deepcopy(feeds[0]); out['comps']=[]
    bykey={}; names=set()
    for feed in feeds:
        if (feed['set'],feed['patch'],feed['date'])!=(out['set'],out['patch'],out['date']):
            raise ValueError('Authorized feeds disagree on set/patch/date; previous snapshot retained')
        for r0 in feed['comps']:
            r=copy.deepcopy(r0); r.setdefault('patch',feed['patch'])
            r.setdefault('sources',[{'site':r['source'],'url':r['source'],'name':r['name'],'patch':r['patch'],'date':feed['date'],'condition':r.get('condition'),'stats':{k:r[k] for k in ('avg','top','win','pick') if r.get(k) is not None}}])
            if not r['sources'] or any(not isinstance(q,dict) or not str(q.get('url','')).startswith('https://') or not q.get('site') or q.get('patch')!=r['patch'] for q in r['sources']):
                raise ValueError('Missing or inconsistent source records')
            if not r['units'] or len(r['units'])>14:raise ValueError('Invalid board size')
            for q in r['sources']:
                for k,v in q.get('stats',{}).items():
                    if v is not None and (not isinstance(v,(int,float)) or isinstance(v,bool) or not math.isfinite(v) or v<0 or (k=='avg' and not 1<=v<=8) or (k in ('top','win') and v>100)):raise ValueError('Invalid statistic')
            key=(r['patch'],tuple(sorted(norm(n) for n in r['units'])),str(r.get('condition') or '').strip())
            if key in bykey:
                existing=bykey[key]
                for q in r['sources']:
                    if q not in existing['sources']:existing['sources'].append(q)
                for q in r.get('related',[]):
                    if q not in existing.setdefault('related',[]):existing['related'].append(q)
            else:
                if r['name'] in names:r['name']+=' ['+hashlib.sha256(repr(key).encode()).hexdigest()[:8]+']'
                names.add(r['name']);bykey[key]=r;out['comps'].append(r)
    # Items and augments keep first feed's full dataset; other feeds are for comps only.
    return out

if __name__=='__main__':
    failed=False
    try: write('catalog.json',catalog());print('Catalog updated')
    except Exception as e: failed=True;print('Catalog update failed; old data retained:',e,file=sys.stderr)
    urls=[x.strip() for x in (os.environ.get('TFT_AUTHORIZED_META_URLS') or os.environ.get('TFT_AUTHORIZED_META_URL','')).splitlines() if x.strip()]
    if urls:
        try:
            feeds=[fetch(url) for url in urls]
            if not all(meta_valid(x) for x in feeds):raise ValueError('Invalid or incomplete meta feed')
            x=merge_authorized(feeds)
            old=ROOT/'meta.json'
            if old.exists():
                previous=json.loads(old.read_text())
                if x['date']<previous['date']:raise ValueError('Older snapshot')
                if x['patch']==previous['patch'] and len(x['comps'])<len(previous['comps']):raise ValueError('Coverage decreased; manual review required')
            write('meta.json',x);print('Authorized statistics updated:',len(x['comps']))
        except Exception as e:failed=True;print('Meta update failed; old data retained:',e,file=sys.stderr)
    else:print('No authorized statistics feed configured; snapshot unchanged.')
    sys.exit(int(failed))
