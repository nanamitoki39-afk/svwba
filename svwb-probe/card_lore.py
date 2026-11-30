"""On-demand official card details; never fetch the whole card catalogue."""
from pathlib import Path
import json, tempfile, os

def details(cache,cid):
    for suffix in ('.details.json','.json'):
        try:
            value=json.loads((Path(cache)/(str(cid)+suffix)).read_bytes())
            if not isinstance(value,dict):continue
            common=value.get('common',{})
            if not isinstance(common,dict):continue
            if int(common.get('card_id',0))==int(cid) and 'flavour_text' in common:
                return value
        except (OSError,ValueError,TypeError):
            pass
    return None

def fetch(cache,cid):
    cid=int(cid)
    if not 10000000<=cid<=99999999:raise ValueError('Invalid public card ID')
    existing=details(cache,cid)
    if existing is not None:return existing
    import requests
    r=requests.get('https://shadowverse-wb.com/web/CardList/card',
                   params={'card_id':cid},headers={'Lang':'chs'},timeout=15)
    r.raise_for_status()
    if len(r.content)>2*1024*1024:raise ValueError('Card response too large')
    value=r.json()['data']['card_details'][str(cid)]
    if int(value['common']['card_id'])!=cid:raise ValueError('Card ID mismatch')
    value['common'].setdefault('flavour_text','')
    target=Path(cache);target.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=target,suffix='.tmp',delete=False) as f:
        name=f.name;json.dump(value,f,ensure_ascii=False)
    try:os.replace(name,target/(str(cid)+'.details.json'))
    finally:
        if os.path.exists(name):os.unlink(name)
    return value
