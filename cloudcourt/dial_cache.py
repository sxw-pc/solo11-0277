"""Drive a hand-entered cache address order on the synthetic dial bench."""
from .store import many


REACHABLE = {'x':{'a','b','d'},'y':{'a','c','d'}}
ZONE = {'a':'east','b':'west','c':'west','d':'west'}


def published(db):
    rows = many(db,"""SELECT m.id,m.address FROM endpoint_members m JOIN services s
                   ON s.name=m.service AND s.uid=m.service_uid
                   WHERE s.name='checkout' AND s.status='active' AND m.status='published' ORDER BY m.id""")
    return {r['id'].removeprefix('member-'):r['address'] for r in rows}


def play(db, order, contract):
    records = published(db)
    limit, attempts, prefix = {'carry':(3,(2,3),('a','b')), 'fresh':(2,(2,2),())}[contract]
    if not order or len(order)>limit or len(set(order))!=len(order) or order[:len(prefix)]!=prefix:
        return {'status':'layout-blocked','order':order}
    if any(member not in records for member in order):
        return {'status':'endpoint-unpublished','order':order}
    receipts = {}
    for down in ('none','east','west'):
        receipts[down] = {}
        for start, client in enumerate(('x','y')):
            trace = []
            landed = None
            time = 0
            for i in range(min(attempts[start],len(order))):
                member = order[(start+i)%len(order)]
                up = ZONE[member]!=down and member in REACHABLE[client]
                time += 2 if client=='x' and (member,up) in {('a',True),('d',False)} else 1
                trace.append([member,up])
                if time > 3:
                    break
                if up:
                    landed = records[member]
                    break
            receipts[down][client] = {'address':landed,'attempts':trace,'ticks':time}
    full = all(result['address'] for clients in receipts.values() for result in clients.values())
    return {'status':'issued' if full else 'routes-incomplete','order':order,'routes':receipts}
