import json
from .store import act,one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS slices(id TEXT PRIMARY KEY,service TEXT,uid TEXT,generation INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS endpoint_members(id TEXT PRIMARY KEY,slice TEXT,service TEXT,service_uid TEXT,pod_uid TEXT,address TEXT,port INTEGER,status TEXT,at INTEGER,drain_until INTEGER);
CREATE TABLE IF NOT EXISTS health_receipts(id TEXT PRIMARY KEY,member TEXT,pod_uid TEXT,at INTEGER,healthy INTEGER);
'''

def run(db,x):return act(db,'endpoint',x,handle)

def handle(db,x):
    op=x['op']
    if op=='slice':
        service=one(db,'SELECT * FROM services WHERE name=?',(x['service'],))
        old=one(db,'SELECT * FROM slices WHERE id=?',(x['id'],))
        if not service or service['status']!='active' or service['uid']!=x['service_uid'] or old and x['generation']<=old['generation']:return {'decision':'slice_denied'}
        db.execute('INSERT INTO slices VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET service=excluded.service,uid=excluded.uid,generation=excluded.generation,status=excluded.status',(x['id'],x['service'],x['service_uid'],x['generation'],'active'))
        return {'decision':'slice_active'}
    if op=='member':
        sl=one(db,'SELECT * FROM slices WHERE id=?',(x['slice'],))
        service=one(db,'SELECT * FROM services WHERE name=?',(x['service'],))
        duplicate=one(db,"SELECT id FROM endpoint_members WHERE service=? AND service_uid=? AND status!='removed' AND (pod_uid=? OR address=?)",(x['service'],sl['uid'] if sl else None,x['pod_uid'],x['address']))
        if not sl or sl['service']!=x['service'] or sl['status']!='active' or not service or service['uid']!=sl['uid'] or service['port']!=x['port'] or duplicate:return {'decision':'member_denied'}
        db.execute('INSERT INTO endpoint_members VALUES(?,?,?,?,?,?,?,?,?,?)',(x['id'],x['slice'],x['service'],sl['uid'],x['pod_uid'],x['address'],x['port'],'candidate',x['at'],None))
        return {'decision':'member_candidate'}
    if op=='health':
        member=one(db,'SELECT * FROM endpoint_members WHERE id=?',(x['member'],))
        prior=one(db,'SELECT MAX(at) at FROM health_receipts WHERE member=?',(x['member'],))
        if not member or member['pod_uid']!=x['pod_uid'] or prior['at'] is not None and x['at']<=prior['at'] or member['status'] in ('draining','removed'):
            return {'decision':'health_denied'}
        db.execute('INSERT INTO health_receipts VALUES(?,?,?,?,?)',(x['id'],x['member'],x['pod_uid'],x['at'],int(x['healthy'])))
        new_status=('published' if member['status']=='published' else 'healthy') if x['healthy'] else 'isolated'
        db.execute('UPDATE endpoint_members SET status=? WHERE id=?',(new_status,x['member']))
        if not x['healthy']:
            for answer in many(db,"SELECT id,members FROM answer_sets WHERE service=? AND status='active'",(member['service'],)):
                if any(m['id']==member['id'] for m in json.loads(answer['members'])):
                    db.execute("UPDATE answer_sets SET status='revoked' WHERE id=?",(answer['id'],))
            db.execute("UPDATE client_pins SET status='refresh' WHERE answer IN (SELECT id FROM answer_sets WHERE status='revoked') AND status='active'")
        return {'decision':'member_healthy' if x['healthy'] else 'member_isolated'}
    if op=='publish':
        m=one(db,'SELECT * FROM endpoint_members WHERE id=?',(x['member'],));s=one(db,'SELECT * FROM services WHERE name=?',(m['service'],)) if m else None
        if not m or not s or m['status']!='healthy' or m['service_uid']!=s['uid'] or m['port']!=s['port']:
            return {'decision':'publish_denied'}
        db.execute("UPDATE endpoint_members SET status='published' WHERE id=?",(m['id'],))
        return {'decision':'member_published'}
    if op=='drain':
        m=one(db,'SELECT * FROM endpoint_members WHERE id=?',(x['member'],))
        if not m or m['status']!='published' or x['until']<=x['at']:return {'decision':'drain_denied'}
        db.execute("UPDATE endpoint_members SET status='draining',drain_until=? WHERE id=?",(x['until'],m['id']))
        db.execute("UPDATE answer_sets SET status='revoked' WHERE service=? AND status='active'",(m['service'],))
        db.execute("UPDATE client_pins SET status='refresh' WHERE answer IN (SELECT id FROM answer_sets WHERE service=?) AND status='active'",(m['service'],))
        return {'decision':'member_draining'}
    if op=='remove':
        m=one(db,'SELECT * FROM endpoint_members WHERE id=?',(x['member'],))
        if not m or m['status']!='draining' or x['at']<m['drain_until']:return {'decision':'remove_denied'}
        db.execute("UPDATE endpoint_members SET status='removed' WHERE id=?",(m['id'],))
        return {'decision':'member_removed'}
    return {'decision':'unknown_operation'}
