"""Exercise actual peer resolution with two local boot authorizations."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import endpoint, identity
from cloudcourt.deferred_boot import LIVE, SCHEMA, fixed_current, run
from cloudcourt.store import connect, many

CORE=[('m','medium'),('a','live'),('b','live')]
EDGE=[('a','medium'),('b','medium'),('m','live')]


def prepare(db):
    db.executescript(SCHEMA)
    for name,address in LIVE.items():
        identity.run(db,dict(event_id='o-'+name,op='owner',id='o-'+name,name=name,tenant='lab',owner='owner',
                             generation=1,at=1,expires=20))
        identity.run(db,dict(event_id='s-'+name,op='service',id='s-'+name,name=name,uid='uid-'+name,
                             tenant='lab',generation=1,at=2,port=5510))
        endpoint.run(db,dict(event_id='l-'+name,op='slice',id='l-'+name,service=name,service_uid='uid-'+name,generation=1))
        endpoint.run(db,dict(event_id='n-'+name,op='member',id='p-'+name,slice='l-'+name,service=name,
                             pod_uid='pod-'+name,address=str(address),port=5510,at=3))


def trial(root,label,impl):
    path=root/f'{label}.sqlite'
    with closing(connect(path)) as db:
        prepare(db)
        result=impl(db)
    with closing(connect(path)) as db:
        result['cold_boot']=many(db,'SELECT * FROM boot_receipts ORDER BY name')
        result['cold_members']=many(db,'SELECT id,status FROM endpoint_members ORDER BY id')
    return result


def audit(root):
    full='abm'
    core=trial(root,'core',lambda db:run(db,CORE,permitted=full,media=1))
    edge=trial(root,'edge',lambda db:run(db,EDGE,permitted='ab',media=2))
    ordinary=trial(root,'ordinary',lambda db:fixed_current(db,full,1))
    swapped=trial(root,'swapped',lambda db:run(db,[('a','medium'),('m','live'),('b','live')],permitted=full,media=1))
    changed=trial(root,'changed',lambda db:run(db,CORE,permitted=full,media=1,blocked='m'))
    assert [r['word'] for r in core['cold_boot']]==[33,33,3]
    assert [r['word'] for r in edge['cold_boot']]==[7,8,33]
    assert all(r['status']=='published' for key in (core,edge) for r in key['cold_members'])
    assert ordinary['trace']==[['a','medium','member_published'],['b','live','peer-not-resolved']]
    assert swapped['trace']==[['a','medium','member_published'],['m','live','peer-not-resolved']]
    for rejected in ordinary,swapped,changed:
        assert rejected['status']=='peer-not-resolved' and rejected['cold_boot']==[]
        assert all(r['status']=='candidate' for r in rejected['cold_members'])
    return dict(core=core,edge=edge,ordinary=ordinary,swapped=swapped,changed=changed)


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(audit(Path(tmp)),sort_keys=True))
