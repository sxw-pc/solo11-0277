"""Run signed cache orders and the complete zone-first planner."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import endpoint, identity
from cloudcourt.dial_cache import ZONE, play, published
from cloudcourt.store import connect, tx

FIXTURES=Path(__file__).resolve().parents[1]/'fixtures'


def prepare(db):
    for module, name in ((identity,'identity'),(endpoint,'endpoint')):
        for row in json.loads((FIXTURES/f'{name}-normal.json').read_text(encoding='utf-8')):
            module.run(db,row)
    for i, letter in enumerate('cd',3):
        member=f'member-{letter}'
        pod=f'pod-{letter}'
        endpoint.run(db,{'event_id':f'add-{letter}','op':'member','id':member,'slice':'slice-a',
                         'service':'checkout','pod_uid':pod,'address':f'10.0.0.{i}','port':8080,'at':7})
        endpoint.run(db,{'event_id':f'up-{letter}','op':'health','id':f'health-{letter}',
                         'member':member,'pod_uid':pod,'at':8,'healthy':True})
        endpoint.run(db,{'event_id':f'pub-{letter}','op':'publish','member':member})


def stamp(db, label, order, contract):
    result = play(db,order,contract)
    if result['status']=='issued':
        with tx(db):
            db.execute('INSERT INTO trial VALUES (?,?,?)',(label,contract,json.dumps(order)))
    return result


def ordinary(db):
    by_zone={}
    for member in published(db):
        by_zone.setdefault(ZONE[member],member)
    return stamp(db,'ordinary',tuple(by_zone.values()),'fresh')


def run(path):
    with closing(connect(path)) as db:
        prepare(db)
        db.execute('CREATE TABLE trial (label TEXT PRIMARY KEY, contract TEXT, list TEXT)')
        out = {'carry':stamp(db,'carry',('a','b','c'),'carry'),
               'fresh':stamp(db,'fresh',('a','d'),'fresh'), 'ordinary':ordinary(db),
               'reverse':play(db,('d','a'),'fresh')}
    with closing(connect(path)) as db:
        out['saved'] = [name for name, in db.execute('SELECT label FROM trial ORDER BY label')]
        out['cold'] = {label:play(db,tuple(json.loads(order)),contract)
                       for label,contract,order in db.execute('SELECT * FROM trial ORDER BY label')}
        endpoint.run(db,{'event_id':'drain-d','op':'drain','member':'member-d','at':20,'until':40})
        out['after_drain']=play(db,('a','d'),'fresh')
    return out


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)/'bench.sqlite'),sort_keys=True))
