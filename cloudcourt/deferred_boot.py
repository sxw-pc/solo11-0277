"""Cold-start a local service set and retain actual boot bindings."""
from . import endpoint, resolver
from .store import many, one, tx

NEEDS={'a':('m',),'b':('m',),'m':('a','b')}
LIVE={'a':11,'b':22,'m':33}
MEDIUM={'a':{'m':7},'b':{'m':8},'m':{'a':1,'b':2}}
SCHEMA="""
CREATE TABLE boot_receipts(name TEXT PRIMARY KEY, method TEXT, word INTEGER);
"""


def initialize(db, name, method, *, permitted, media, at):
    if one(db,'SELECT 1 FROM boot_receipts WHERE name=?',(name,)):
        return 'already-booted'
    if method=='medium':
        used=one(db,"SELECT count(*) n FROM boot_receipts WHERE method='medium'")['n']
        if name not in permitted or used>=media:
            return 'medium-denied'
        values=MEDIUM[name]
    else:
        values={}
        for neighbor in NEEDS[name]:
            key=f'{name}-{neighbor}-{at}'
            ans=resolver.run(db,dict(event_id=key,op='answer',service=neighbor,id=key,at=at,expires=at+2))
            if ans['decision']!='answer_issued':
                return 'peer-not-resolved'
            values[neighbor]=int(ans['addresses'][0])
    word=sum(values.values())
    db.execute('INSERT INTO boot_receipts VALUES (?,?,?)',(name,method,word))
    endpoint.run(db,dict(event_id='h-'+name,op='health',id='h-'+name,member='p-'+name,
                         pod_uid='pod-'+name,at=at,healthy=True))
    publication=endpoint.run(db,dict(event_id='p-'+name,op='publish',member='p-'+name))
    return publication['decision']


class Held(Exception):
    pass


def run(db,proposed,*,permitted,media,blocked=None):
    trace=[]
    try:
        with tx(db):
            for tick,(name,method) in enumerate(proposed,5):
                result=initialize(db,name,method,permitted=permitted,media=media,at=tick)
                trace.append([name,method,result])
                if result!='member_published':
                    raise Held(result)
                if name==blocked:
                    endpoint.run(db,dict(event_id='down-'+name,op='health',id='down-'+name,member='p-'+name,
                                         pod_uid='pod-'+name,at=tick+1,healthy=False))
            if len(many(db,'SELECT * FROM boot_receipts'))!=len(NEEDS):
                raise Held('incomplete-group')
    except Held as err:
        return {'status':str(err),'trace':trace}
    return {'status':'booted','trace':trace}


def fixed_current(db, permitted, media):
    ordered=sorted(NEEDS)
    start=next(name for name in ordered if name in permitted)
    tail=[(name,'live') for name in ordered if name!=start]
    return run(db,[(start,'medium'),*tail],permitted=permitted,media=media)
