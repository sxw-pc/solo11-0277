from .store import act,one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS services(name TEXT PRIMARY KEY,uid TEXT,tenant TEXT,generation INTEGER,port INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS service_revisions(id TEXT PRIMARY KEY,name TEXT,uid TEXT,generation INTEGER,port INTEGER,at INTEGER);
CREATE TABLE IF NOT EXISTS service_owners(id TEXT PRIMARY KEY,name TEXT,tenant TEXT,owner TEXT,generation INTEGER,expires INTEGER,status TEXT);
'''

def run(db,x):return act(db,'identity',x,handle)

def handle(db,x):
    op=x['op'];name=x.get('name')
    if op=='service':
        old=one(db,'SELECT * FROM services WHERE name=?',(name,))
        if old and old['tenant']!=x['tenant']:return {'decision':'service_owner_conflict'}
        if x['generation']<=0 or x['port']<=0 or x['port']>65535 or old and x['generation']<=old['generation']:
            return {'decision':'stale_or_invalid_service'}
        owner=one(db,"SELECT * FROM service_owners WHERE name=? AND tenant=? AND status='active' ORDER BY generation DESC LIMIT 1",(name,x['tenant']))
        if not owner or owner['expires']<=x['at']:return {'decision':'owner_unproven'}
        db.execute('INSERT INTO service_revisions VALUES(?,?,?,?,?,?)',(x['id'],name,x['uid'],x['generation'],x['port'],x['at']))
        db.execute('INSERT INTO services VALUES(?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET uid=excluded.uid,tenant=excluded.tenant,generation=excluded.generation,port=excluded.port,status=excluded.status',(name,x['uid'],x['tenant'],x['generation'],x['port'],'active'))
        if old and (old['uid']!=x['uid'] or old['port']!=x['port']):
            db.execute("UPDATE endpoint_members SET status='review' WHERE service=? AND status IN ('published','healthy')",(name,))
            db.execute("UPDATE answer_sets SET status='revoked' WHERE service=? AND status='active'",(name,))
            db.execute("UPDATE client_pins SET status='refresh' WHERE answer IN (SELECT id FROM answer_sets WHERE service=?) AND status='active'",(name,))
        return {'decision':'service_active','generation':x['generation']}
    if op=='owner':
        old=one(db,'SELECT * FROM service_owners WHERE name=? AND tenant=? AND status="active" ORDER BY generation DESC LIMIT 1',(name,x['tenant']))
        if x['expires']<=x['at'] or old and (x['generation']<=old['generation'] or old['owner']!=x['owner'] and old['expires']>x['at']):return {'decision':'owner_conflict'}
        if old:db.execute("UPDATE service_owners SET status='superseded' WHERE id=?",(old['id'],))
        db.execute('INSERT INTO service_owners VALUES(?,?,?,?,?,?,?)',(x['id'],name,x['tenant'],x['owner'],x['generation'],x['expires'],'active'))
        return {'decision':'owner_accepted'}
    if op=='withdraw':
        old=one(db,'SELECT * FROM services WHERE name=?',(name,))
        if not old or old['generation']!=x['generation'] or old['status']!='active':return {'decision':'withdraw_denied'}
        db.execute("UPDATE services SET status='withdrawn' WHERE name=?",(name,))
        db.execute("UPDATE answer_sets SET status='revoked' WHERE service=? AND status='active'",(name,))
        db.execute("UPDATE client_pins SET status='refresh' WHERE answer IN (SELECT id FROM answer_sets WHERE service=?) AND status='active'",(name,))
        return {'decision':'service_withdrawn'}
    return {'decision':'unknown_operation'}
