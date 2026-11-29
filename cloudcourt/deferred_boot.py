"""Cold-start a local service set and retain actual boot bindings.

A work order either boots every declared process or rolls the whole group
back to a cold machine.  ``plan`` searches the granted authorization (named
boot media plus a consumption quota) for one sequence in which every process
really starts: a medium start consumes one permitted medium bound to named
content, a live start resolves every declared dependency through the native
resolver.  ``boot`` plans and executes such a work order, while ``run`` and
``fixed_current`` keep the manual cold-start sequence and the regular entry
that picks the first permitted boot object.  ``verify`` re-checks persisted
cold-boot receipts against the actual media and the native answer sets.
"""
import heapq
import json

from . import endpoint, resolver
from .store import many, one, tx

NEEDS={'a':('m',),'b':('m',),'m':('a','b')}
LIVE={'a':11,'b':22,'m':33}
MEDIUM={'a':{'m':7},'b':{'m':8},'m':{'a':1,'b':2}}
MAX_PROCESSES=6
MAX_DEPENDENCIES=3
SCHEMA="""
CREATE TABLE boot_receipts(name TEXT PRIMARY KEY, method TEXT, word INTEGER, source TEXT);
"""


def initialize(db, name, method, *, permitted, media, at):
    if one(db,'SELECT 1 FROM boot_receipts WHERE name=?',(name,)):
        return 'already-booted'
    if method=='medium':
        used=one(db,"SELECT count(*) n FROM boot_receipts WHERE method='medium'")['n']
        if name not in permitted or used>=media:
            return 'medium-denied'
        values=MEDIUM[name]
        source={'medium':values}
    else:
        values={}
        answers={}
        for neighbor in NEEDS[name]:
            key=f'{name}-{neighbor}-{at}'
            ans=resolver.run(db,dict(event_id=key,op='answer',service=neighbor,id=key,at=at,expires=at+2))
            if ans['decision']!='answer_issued':
                return 'peer-not-resolved'
            values[neighbor]=int(ans['addresses'][0])
            answers[neighbor]=key
        source={'live':answers}
    word=sum(values.values())
    db.execute('INSERT INTO boot_receipts VALUES (?,?,?,?)',(name,method,word,json.dumps(source,sort_keys=True)))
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


def _validate(needs, medium):
    if not 0<len(needs)<=MAX_PROCESSES:
        raise ValueError('process-count-outside-envelope')
    for name,deps in needs.items():
        if len(deps)>MAX_DEPENDENCIES:
            raise ValueError(f'{name}:dependency-count-outside-envelope')
        if any(dep not in needs for dep in deps):
            raise ValueError(f'{name}:unknown-dependency')
    for name,content in medium.items():
        if name not in needs:
            raise ValueError(f'{name}:medium-not-bound-to-named-process')
        if set(content)!=set(needs[name]):
            raise ValueError(f'{name}:medium-is-not-the-complete-named-content')


def plan(*, permitted, media, needs=None, medium=None):
    """Find one work order that really boots every process, else None.

    The search is a uniform-cost walk over (booted, media-used) states, so
    the returned sequence never exceeds the media quota and spends the fewest
    entity media possible.  A live step is only offered once every declared
    dependency already booted, which is exactly what the native resolver can
    answer; a medium step requires the process to be named in the permit.
    """
    needs=NEEDS if needs is None else needs
    medium=MEDIUM if medium is None else medium
    _validate(needs,medium)
    permitted=set(permitted)
    names=sorted(needs)
    goal=frozenset(names)
    queue=[(0,0,0,[],frozenset())]
    ticket=1
    seen={(frozenset(),0)}
    while queue:
        used,_,_,sequence,booted=heapq.heappop(queue)
        if booted==goal:
            return sequence
        for name in names:
            if name in booted:
                continue
            options=[]
            if all(dep in booted for dep in needs[name]):
                options.append((name,'live',0))
            if name in medium and name in permitted and used<media:
                options.append((name,'medium',1))
            for item,method,cost in options:
                state=(booted|{item},used+cost)
                if state in seen:
                    continue
                seen.add(state)
                heapq.heappush(queue,(used+cost,len(sequence)+1,ticket,sequence+[(item,method)],state[0]))
                ticket+=1
    return None


def boot(db, *, permitted, media):
    """Plan and run one work order that really boots the whole group."""
    sequence=plan(permitted=permitted,media=media)
    if sequence is None:
        return {'status':'no-plan','trace':[],'plan':None}
    result=run(db,sequence,permitted=permitted,media=media)
    result['plan']=[[name,method] for name,method in sequence]
    return result


def verify(db, *, permitted, media, needs=None, medium=None):
    """Re-check persisted cold-boot receipts against media and native answers."""
    needs=NEEDS if needs is None else needs
    medium=MEDIUM if medium is None else medium
    permitted=set(permitted)
    receipts=many(db,'SELECT * FROM boot_receipts ORDER BY name')
    problems=[]
    if receipts and {r['name'] for r in receipts}!={*needs}:
        problems.append('incomplete-group')
    used=0
    for receipt in receipts:
        name,method,word=receipt['name'],receipt['method'],receipt['word']
        try:
            source=json.loads(receipt['source'])
        except (TypeError,ValueError):
            source=None
        if not isinstance(source,dict):
            problems.append(f'{name}:source-unreadable')
            continue
        if method=='medium':
            used+=1
            if name not in permitted:
                problems.append(f'{name}:medium-not-permitted')
            content=source.get('medium')
            if content!=medium.get(name):
                problems.append(f'{name}:medium-content-mismatch')
            elif word!=sum(content.values()):
                problems.append(f'{name}:medium-word-mismatch')
        elif method=='live':
            answers=source.get('live')
            if not isinstance(answers,dict) or {*answers}!={*needs.get(name,())}:
                problems.append(f'{name}:live-sources-mismatch')
                continue
            total=0
            missing=False
            for neighbor,answer_id in answers.items():
                row=one(db,'SELECT * FROM answer_sets WHERE id=? AND service=?',(answer_id,neighbor))
                if row is None:
                    problems.append(f'{name}:native-answer-missing')
                    missing=True
                    break
                total+=int(json.loads(row['members'])[0]['address'])
            if not missing and word!=total:
                problems.append(f'{name}:live-word-mismatch')
        else:
            problems.append(f'{name}:unknown-method')
    if used>media:
        problems.append('medium-quota-exceeded')
    return {'verified':not problems,'receipts':len(receipts),'medium_used':used,'problems':problems}
