import json
from .store import act,one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS answer_sets(id TEXT PRIMARY KEY,service TEXT,service_uid TEXT,service_generation INTEGER,members TEXT,issued_at INTEGER,expires INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS client_pins(id TEXT PRIMARY KEY,client TEXT,answer TEXT,issued_at INTEGER,expires INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS lookup_receipts(id TEXT PRIMARY KEY,client TEXT,answer TEXT,at INTEGER,result TEXT);
'''

def run(db,x):return act(db,'resolver',x,handle)

def owner_valid(db,service,at):
    owner=one(db,"SELECT 1 FROM service_owners WHERE name=? AND tenant=? AND status='active' AND expires>? ORDER BY generation DESC LIMIT 1",(service['name'],service['tenant'],at)) if service else None
    return bool(owner)

def handle(db,x):
    op=x['op']
    if op=='answer':
        s=one(db,'SELECT * FROM services WHERE name=?',(x['service'],))
        if not s or s['status']!='active' or not owner_valid(db,s,x['at']) or x['expires']<=x['at']:return {'decision':'answer_denied'}
        members=many(db,"SELECT id,address,port FROM endpoint_members WHERE service=? AND service_uid=? AND status='published' ORDER BY id",(s['name'],s['uid']))
        if not members:return {'decision':'no_healthy_endpoints'}
        db.execute('INSERT INTO answer_sets VALUES(?,?,?,?,?,?,?,?)',(x['id'],s['name'],s['uid'],s['generation'],json.dumps(members,sort_keys=True),x['at'],x['expires'],'active'))
        return {'decision':'answer_issued','addresses':[m['address'] for m in members]}
    if op=='pin':
        a=one(db,'SELECT * FROM answer_sets WHERE id=?',(x['answer'],))
        s=one(db,'SELECT * FROM services WHERE name=?',(a['service'],)) if a else None
        if not a or not s or not owner_valid(db,s,x['at']) or a['status']!='active' or a['service_uid']!=s['uid'] or a['service_generation']!=s['generation'] or not a['issued_at']<=x['at']<a['expires']:
            return {'decision':'pin_denied'}
        db.execute('INSERT INTO client_pins VALUES(?,?,?,?,?,?)',(x['id'],x['client'],x['answer'],x['at'],a['expires'],'active'))
        return {'decision':'cache_pinned'}
    if op=='lookup':
        pin=one(db,'SELECT * FROM client_pins WHERE id=?',(x['pin'],))
        a=one(db,'SELECT * FROM answer_sets WHERE id=?',(pin['answer'],)) if pin else None
        s=one(db,'SELECT * FROM services WHERE name=?',(a['service'],)) if a else None
        valid=bool(pin and a and s and owner_valid(db,s,x['at']) and pin['client']==x['client'] and pin['status']=='active' and a['status']=='active' and s['status']=='active' and a['service_uid']==s['uid'] and a['service_generation']==s['generation'] and pin['issued_at']<=x['at']<pin['expires'])
        result='cache_valid' if valid else 'cache_refresh_required'
        db.execute('INSERT INTO lookup_receipts VALUES(?,?,?,?,?)',(x['id'],x['client'],a['id'] if a else None,x['at'],result))
        if pin and not valid:db.execute("UPDATE client_pins SET status='refresh' WHERE id=?",(pin['id'],))
        return {'decision':result}
    if op=='revoke':
        a=one(db,'SELECT * FROM answer_sets WHERE id=?',(x['answer'],))
        if not a or a['status']!='active':return {'decision':'revoke_denied'}
        db.execute("UPDATE answer_sets SET status='revoked' WHERE id=?",(a['id'],))
        db.execute("UPDATE client_pins SET status='refresh' WHERE answer=? AND status='active'",(a['id'],))
        return {'decision':'answer_revoked'}
    if op=='signed':
        from .dial_cache import signed_readback
        return signed_readback(db,x)
    return {'decision':'unknown_operation'}
