"""Exercise actual peer resolution with two local boot authorizations."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import endpoint, identity
from cloudcourt.deferred_boot import LIVE, SCHEMA, boot, fixed_current, plan, run, verify
from cloudcourt.store import connect, many

FULL='abm'
EDGE_PERMIT='ab'
SWAPPED=[('a','medium'),('m','live'),('b','live')]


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


def revisit(root,label,impl):
    with closing(connect(root/f'{label}.sqlite')) as db:
        return impl(db)


def audit(root):
    core_plan=plan(permitted=FULL,media=1)
    edge_plan=plan(permitted=EDGE_PERMIT,media=2)
    assert core_plan==[('m','medium'),('a','live'),('b','live')]
    assert edge_plan==[('a','medium'),('b','medium'),('m','live')]
    core=trial(root,'core',lambda db:boot(db,permitted=FULL,media=1))
    edge=trial(root,'edge',lambda db:boot(db,permitted=EDGE_PERMIT,media=2))
    ordinary=trial(root,'ordinary',lambda db:fixed_current(db,FULL,1))
    swapped=trial(root,'swapped',lambda db:run(db,SWAPPED,permitted=FULL,media=1))
    changed=trial(root,'changed',lambda db:run(db,core_plan,permitted=FULL,media=1,blocked='m'))
    stranded=trial(root,'stranded',lambda db:boot(db,permitted=EDGE_PERMIT,media=1))
    # Two rooms, same input, really deliver different three readings.
    assert core['status']=='booted' and edge['status']=='booted'
    assert core['plan']==[['m','medium'],['a','live'],['b','live']]
    assert edge['plan']==[['a','medium'],['b','medium'],['m','live']]
    assert [r['word'] for r in core['cold_boot']]==[33,33,3]
    assert [r['word'] for r in edge['cold_boot']]==[7,8,33]
    assert all(r['status']=='published' for key in (core,edge) for r in key['cold_members'])
    # Both complete regular sequences with the wrong first piece really fail.
    assert ordinary['trace']==[['a','medium','member_published'],['b','live','peer-not-resolved']]
    assert swapped['trace']==[['a','medium','member_published'],['m','live','peer-not-resolved']]
    # Changed upstream status cannot sign the old combination.
    for rejected in ordinary,swapped,changed:
        assert rejected['status']=='peer-not-resolved' and rejected['cold_boot']==[]
        assert all(r['status']=='candidate' for r in rejected['cold_members'])
    # No legal plan leaves the cold machine untouched.
    assert stranded['status']=='no-plan' and stranded['cold_boot']==[]
    assert all(r['status']=='candidate' for r in stranded['cold_members'])
    # Re-opened duplicate work order is checked against media and native results.
    again=revisit(root,'core',lambda db:run(db,core_plan,permitted=FULL,media=1))
    assert again['status']=='already-booted' and again['trace']==[['m','medium','already-booted']]
    checks={'core':revisit(root,'core',lambda db:verify(db,permitted=FULL,media=1)),
            'edge':revisit(root,'edge',lambda db:verify(db,permitted=EDGE_PERMIT,media=2))}
    assert all(c['verified'] and c['receipts']==3 for c in checks.values())
    assert checks['core']['medium_used']==1 and checks['edge']['medium_used']==2
    return dict(core=core,edge=edge,ordinary=ordinary,swapped=swapped,changed=changed,
                stranded=stranded,reopened=again,checks=checks)


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(audit(Path(tmp)),sort_keys=True))
