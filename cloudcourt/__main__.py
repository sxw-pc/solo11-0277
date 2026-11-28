import argparse,json
from pathlib import Path
from . import MODULES
from .store import connect,replay,many

def signed_main(argv=None):
    """CLI for authorising, signing and re-reading ordered cache answers."""
    parser=argparse.ArgumentParser(prog='python -m cloudcourt signed',
                                   description='Authorise, sign and read back ordered checkout cache answers.')
    parser.add_argument('--db',required=True)
    sub=parser.add_subparsers(dest='command',required=True)
    auth=sub.add_parser('authorize')
    auth.add_argument('--contract',required=True)
    auth.add_argument('--service',default='checkout')
    auth.add_argument('--at',type=int,required=True)
    auth.add_argument('--expires',type=int,required=True)
    auth.add_argument('--event-id',required=True)
    auth.add_argument('--slots',type=int)
    auth.add_argument('--attempts')
    auth.add_argument('--prefix')
    auth.add_argument('--members')
    auth.add_argument('--dial-facts')
    issue=sub.add_parser('issue')
    issue.add_argument('--contract',required=True)
    issue.add_argument('--at',type=int,required=True)
    issue.add_argument('--expires',type=int,required=True)
    issue.add_argument('--event-id',required=True)
    issue.add_argument('--answer-id')
    read=sub.add_parser('readback')
    read.add_argument('--contract',required=True)
    read.add_argument('--at',type=int,required=True)
    read.add_argument('--event-id',required=True)
    args=parser.parse_args(argv)
    from . import dial_cache,resolver
    db=connect(args.db)
    try:
        if args.command=='authorize':
            payload={'event_id':args.event_id,'op':'authorize','contract':args.contract,
                     'service':args.service,'at':args.at,'expires':args.expires}
            if args.slots is not None:payload['slots']=args.slots
            if args.attempts is not None:payload['attempts']=[int(v) for v in args.attempts.split(',') if v]
            if args.prefix is not None:payload['prefix']=[v for v in args.prefix.split(',') if v]
            if args.members is not None:payload['members']=[v for v in args.members.split(',') if v]
            if args.dial_facts is not None:payload['dial_facts']=json.loads(args.dial_facts)
            result=dial_cache.run(db,payload)
        elif args.command=='issue':
            payload={'event_id':args.event_id,'op':'issue','contract':args.contract,
                     'at':args.at,'expires':args.expires}
            if args.answer_id:payload['answer']=args.answer_id
            result=dial_cache.run(db,payload)
        else:
            result=resolver.run(db,{'event_id':args.event_id,'op':'signed',
                                    'contract':args.contract,'at':args.at})
        print(json.dumps(result,ensure_ascii=False,sort_keys=True))
        return 0
    finally:
        db.close()

def _fixture_commands(name,kind):
    """Fixtures are optional; the dial cache module is driven by contracts."""
    path=Path('fixtures')/f'{name}-{kind}.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=[*MODULES,'demo','replay','report','signed'])
    parser.add_argument('--db',default='demo.sqlite')
    parser.add_argument('--fixture')
    args,extra=parser.parse_known_args(argv)
    if args.command=='signed':
        raise SystemExit(signed_main(['--db',args.db,*extra]))
    if args.command=='replay':
        result=replay(args.db)
    else:
        db=connect(args.db)
        if args.command=='report':result=many(db,'SELECT * FROM events ORDER BY seq')
        elif args.command=='demo':
            result=[]
            for index,name in enumerate(MODULES):
                commands=_fixture_commands(name,'normal')
                if commands is None:continue
                path=Path('fixtures')/f'{name}-normal.json'
                result.append({'fixture':str(path),'results':[MODULES[name].run(db,x) for x in commands]})
                path=Path('fixtures/path.json')
                if index==1 and path.exists():
                    commands=json.loads(path.read_text(encoding='utf-8'))
                    result.append({'fixture':str(path),'results':[MODULES[x['subsystem']].run(db,x['payload']) for x in commands]})
            for name in MODULES:
                commands=_fixture_commands(name,'failure')
                if commands is None:continue
                path=Path('fixtures')/f'{name}-failure.json'
                result.append({'fixture':str(path),'results':[MODULES[name].run(db,x) for x in commands]})
        else:
            commands=_fixture_commands(args.command,'normal') if not args.fixture else None
            if args.fixture:
                commands=json.loads(Path(args.fixture).read_text(encoding='utf-8'))
            if commands is None:parser.error('--fixture required')
            result=[MODULES[args.command].run(db,x) for x in commands]
        db.close()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if args.command=='replay' and not result['verified']:raise SystemExit(2)

if __name__=='__main__':main()
