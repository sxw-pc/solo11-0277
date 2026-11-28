"""Issue ordered cache answers for checkout and verify them on the dial bench.

The bench is synthetic: :data:`ZONE` and :data:`REACHABLE` describe the two
failure domains and which client class can reach which member.  A signed answer
is only accepted when every contract client actually lands on a published
address inside its tick budget for the normal, east-down and west-down drills.
"""
import hashlib
import json
import re
from itertools import permutations

from .store import act, many, one

REACHABLE = {'x': {'a', 'b', 'd'}, 'y': {'a', 'c', 'd'}}
ZONE = {'a': 'east', 'b': 'west', 'c': 'west', 'd': 'west'}

MAX_CANDIDATES = 8
MAX_SLOTS = 3
TICK_BUDGET = 3

# The two work orders that the synthetic bench is allowed to sign.  Explicit
# authorisations may override these values, but never beyond MAX_CANDIDATES /
# MAX_SLOTS.
DEFAULT_CONTRACTS = {
    'carry': {'slots': 3, 'attempts': [2, 3], 'prefix': ['a', 'b']},
    'fresh': {'slots': 2, 'attempts': [2, 2], 'prefix': []},
}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS dial_contracts(contract TEXT PRIMARY KEY,service TEXT,service_uid TEXT,generation INTEGER,slots INTEGER,attempts TEXT,prefix TEXT,members TEXT,dial_facts TEXT,not_before INTEGER,expires INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS dial_answers(id TEXT PRIMARY KEY,contract TEXT,service TEXT,service_uid TEXT,generation INTEGER,members TEXT,addresses TEXT,signature TEXT,issued_at INTEGER,expires INTEGER,status TEXT);
'''


def _natural(value):
    return tuple(int(part) if part.isdigit() else part for part in re.split(r'(\d+)', value))


def service_record(db, name='checkout'):
    return one(db, 'SELECT * FROM services WHERE name=?', (name,))


def owner_valid(db, service, at):
    """Re-read the currently effective owner at ``at`` from identity state."""
    if not service:
        return False
    owner = one(db, "SELECT 1 FROM service_owners WHERE name=? AND tenant=? AND status='active' AND expires>? ORDER BY generation DESC LIMIT 1", (service['name'], service['tenant'], at))
    return bool(owner)


def published(db, service='checkout'):
    """Currently published members for the active service identity."""
    rows = many(db, """SELECT m.id,m.address FROM endpoint_members m JOIN services s
                       ON s.name=m.service AND s.uid=m.service_uid
                       WHERE s.name=? AND s.status='active' AND m.status='published'""", (service,))
    rows.sort(key=lambda row: _natural(row['id']))
    return {r['id'].removeprefix('member-'): r['address'] for r in rows}


def candidate_members(db, service='checkout'):
    """Deduplicated candidate member ids in address-list numbering order."""
    records = published(db, service)
    seen = set()
    result = []
    for member, address in records.items():
        if address in seen:
            continue
        seen.add(address)
        result.append(member)
        if len(result) >= MAX_CANDIDATES:
            break
    return result


def dial_facts():
    return {'zone': dict(sorted(ZONE.items())),
            'reachable': {client: sorted(members) for client, members in sorted(REACHABLE.items())}}


def dial_facts_json():
    return json.dumps(dial_facts(), sort_keys=True, separators=(',', ':'))


def contract_spec(db, contract):
    """Return the authorised contract, falling back to the bench defaults."""
    row = one(db, 'SELECT * FROM dial_contracts WHERE contract=?', (contract,))
    if row:
        if row['status'] != 'active':
            return None
        return {'slots': row['slots'],
                'attempts': json.loads(row['attempts']),
                'prefix': json.loads(row['prefix'])}
    return DEFAULT_CONTRACTS.get(contract)


def answer_signature(contract, service, service_uid, generation, members, addresses, issued_at, expires):
    payload = json.dumps({'contract': contract, 'service': service, 'service_uid': service_uid,
                          'generation': generation, 'members': list(members),
                          'addresses': list(addresses), 'issued_at': issued_at,
                          'expires': expires}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def play(db, order, contract):
    """Dial ``order`` for both client classes under all three drills.

    ``order`` is an ordered tuple of member ids.  Client ``x`` starts at slot 1,
    client ``y`` at slot 2; failures wrap around the same list.  Each client
    makes at most its contract allowance of attempts, never dials one address
    twice, and a landing at tick 4 or later is not a success.
    """
    records = published(db)
    spec = contract_spec(db, contract)
    order = tuple(order)
    if not spec:
        return {'status': 'layout-blocked', 'order': list(order), 'reason': 'unknown-contract'}
    limit, attempts, prefix = spec['slots'], spec['attempts'], tuple(spec['prefix'])
    if (not order or len(order) > limit or len(order) > MAX_SLOTS
            or (prefix and len(order) != limit)
            or len(set(order)) != len(order) or order[:len(prefix)] != prefix):
        return {'status': 'layout-blocked', 'order': list(order), 'reason': 'contract-layout'}
    if any(member not in records for member in order):
        return {'status': 'endpoint-unpublished', 'order': list(order)}
    addresses = [records[member] for member in order]
    if len(set(addresses)) != len(addresses):
        return {'status': 'layout-blocked', 'order': list(order), 'reason': 'duplicate-address'}
    if any(member not in ZONE for member in order):
        return {'status': 'layout-blocked', 'order': list(order), 'reason': 'unknown-member'}

    receipts = {}
    for down in ('none', 'east', 'west'):
        receipts[down] = {}
        for start, client in enumerate(('x', 'y')):
            trace = []
            landed = None
            time = 0
            for i in range(min(attempts[start], len(order))):
                member = order[(start + i) % len(order)]
                up = ZONE[member] != down and member in REACHABLE[client]
                time += 2 if client == 'x' and (member, up) in {('a', True), ('d', False)} else 1
                trace.append([member, up])
                if time > TICK_BUDGET:
                    break
                if up:
                    landed = records[member]
                    break
            receipts[down][client] = {'address': landed, 'attempts': trace, 'ticks': time}
    full = all(result['address'] for clients in receipts.values() for result in clients.values())
    return {'status': 'issued' if full else 'routes-incomplete', 'order': list(order), 'routes': receipts}


def candidate_orders(db, contract):
    """Enumerate contract-legal orders, shortest first then list numbering."""
    spec = contract_spec(db, contract)
    if not spec:
        return []
    slots, prefix = spec['slots'], tuple(spec['prefix'])
    pool = candidate_members(db)
    if prefix and (len(prefix) > slots or any(member not in pool for member in prefix)):
        return []
    lengths = [slots] if prefix else list(range(1, slots + 1))
    rank = {member: index for index, member in enumerate(pool)}
    orders = []
    seen = set()
    for length in lengths:
        if length < len(prefix) or length > MAX_SLOTS:
            continue
        tail = [member for member in pool if member not in prefix]
        for extra in permutations(tail, length - len(prefix)):
            order = prefix + extra
            if order in seen:
                continue
            seen.add(order)
            orders.append(order)
    orders.sort(key=lambda order: (len(order), tuple(rank[member] for member in order)))
    return orders


def select_order(db, contract):
    """First signable order under the shortest-then-numbering tie-break."""
    for order in candidate_orders(db, contract):
        result = play(db, order, contract)
        if result['status'] == 'issued':
            return order, result
    return None, None


def _contract_current(db, row, at):
    """Formal re-read of identity, generation, owner, endpoint set and facts."""
    service = service_record(db, row['service'])
    if not service or service['status'] != 'active':
        return 'service-inactive'
    if service['uid'] != row['service_uid'] or service['generation'] != row['generation']:
        return 'stale-service-generation'
    if not owner_valid(db, service, at):
        return 'owner-invalid'
    if not (row['not_before'] <= at < row['expires']):
        return 'contract-expired'
    if dial_facts_json() != row['dial_facts']:
        return 'dial-facts-changed'
    authorised = set(json.loads(row['members']))
    if set(published(db, row['service'])) != authorised:
        return 'endpoint-set-changed'
    return None


def _active_answer(db, contract):
    return one(db, "SELECT * FROM dial_answers WHERE contract=? AND status='active' ORDER BY issued_at DESC,id DESC LIMIT 1", (contract,))


def handle(db, x):
    op = x['op']
    if op == 'authorize':
        contract = x['contract']
        service = service_record(db, x.get('service', 'checkout'))
        if not service or service['status'] != 'active':
            return {'decision': 'contract_denied', 'reason': 'service-inactive'}
        at, expires = x['at'], x['expires']
        if expires <= at:
            return {'decision': 'contract_denied', 'reason': 'invalid-contract-ttl'}
        if not owner_valid(db, service, at):
            return {'decision': 'contract_denied', 'reason': 'owner-invalid'}
        defaults = DEFAULT_CONTRACTS.get(contract, {})
        slots = x.get('slots', defaults.get('slots'))
        attempts = list(x.get('attempts', defaults.get('attempts', [])))
        prefix = list(x.get('prefix', defaults.get('prefix', [])))
        if not isinstance(slots, int) or not 1 <= slots <= MAX_SLOTS:
            return {'decision': 'contract_denied', 'reason': 'invalid-slots'}
        if len(attempts) != 2 or any(not isinstance(v, int) or v < 1 or v > slots for v in attempts):
            return {'decision': 'contract_denied', 'reason': 'invalid-attempts'}
        if len(set(prefix)) != len(prefix) or len(prefix) > slots:
            return {'decision': 'contract_denied', 'reason': 'invalid-prefix'}
        current = published(db, service['name'])
        if any(member not in current for member in prefix):
            return {'decision': 'contract_denied', 'reason': 'prefix-unpublished'}
        if 'members' in x and set(x['members']) != set(current):
            return {'decision': 'contract_denied', 'reason': 'endpoint-mismatch'}
        if 'dial_facts' in x and json.dumps(x['dial_facts'], sort_keys=True, separators=(',', ':')) != dial_facts_json():
            return {'decision': 'contract_denied', 'reason': 'dial-facts-mismatch'}
        db.execute('INSERT INTO dial_contracts VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(contract) DO UPDATE SET service=excluded.service,service_uid=excluded.service_uid,generation=excluded.generation,slots=excluded.slots,attempts=excluded.attempts,prefix=excluded.prefix,members=excluded.members,dial_facts=excluded.dial_facts,not_before=excluded.not_before,expires=excluded.expires,status=excluded.status',
                   (contract, service['name'], service['uid'], service['generation'], slots,
                    json.dumps(attempts), json.dumps(prefix),
                    json.dumps(sorted(current, key=_natural)), dial_facts_json(), at, expires, 'active'))
        return {'decision': 'contract_authorized', 'contract': contract,
                'service_uid': service['uid'], 'generation': service['generation'],
                'slots': slots, 'attempts': attempts, 'prefix': prefix,
                'members': sorted(current, key=_natural), 'expires': expires}

    if op == 'issue':
        contract = x['contract']
        row = one(db, 'SELECT * FROM dial_contracts WHERE contract=?', (contract,))
        if not row or row['status'] != 'active':
            return {'decision': 'contract_not_authorized', 'contract': contract}
        at, expires = x['at'], x['expires']
        if expires <= at:
            return {'decision': 'invalid_ttl', 'contract': contract}
        reason = _contract_current(db, row, at)
        if reason:
            return {'decision': 'no_signable_answer', 'contract': contract, 'reason': reason}
        order, sim = select_order(db, contract)
        if not order:
            return {'decision': 'no_signable_answer', 'contract': contract,
                    'reason': 'no-order-satisfies-contract'}
        records = published(db, row['service'])
        members = list(order)
        addresses = [records[member] for member in members]
        signature = answer_signature(contract, row['service'], row['service_uid'],
                                     row['generation'], members, addresses, at, expires)
        answer_id = x.get('answer') or f'{contract}-{at}'
        prior = _active_answer(db, contract)
        if prior:
            db.execute("UPDATE dial_answers SET status='superseded' WHERE id=?", (prior['id'],))
        db.execute('INSERT INTO dial_answers VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   (answer_id, contract, row['service'], row['service_uid'], row['generation'],
                    json.dumps(members), json.dumps(addresses), signature, at, expires, 'active'))
        return {'decision': 'answer_signed', 'contract': contract, 'answer': answer_id,
                'service': row['service'], 'service_uid': row['service_uid'],
                'generation': row['generation'], 'order': members, 'addresses': addresses,
                'signature': signature, 'issued_at': at, 'expires': expires,
                'routes': sim['routes']}

    if op == 'signed':
        return signed_readback(db, x)

    return {'decision': 'unknown_operation'}


def signed_readback(db, x):
    """Re-read the active signed answer for ``contract`` against live state.

    Every check is a fresh read: identity, service generation, effective owner,
    contract authorisation, dial facts, the full published endpoint set and the
    answer TTL.  A failed re-verification never mutates the stored answer, so a
    later issue can still be refused without replacing the original signature.
    """
    contract = x['contract']
    a = _active_answer(db, contract)
    if not a:
        decision, reason = 'signed_refresh_required', 'no-signed-answer'
    else:
        service = service_record(db, a['service'])
        c = one(db, 'SELECT * FROM dial_contracts WHERE contract=?', (contract,))
        members, addresses = json.loads(a['members']), json.loads(a['addresses'])
        reason = None
        if a['status'] != 'active':
            reason = 'answer-not-active'
        elif not service or service['status'] != 'active':
            reason = 'service-inactive'
        elif not c or c['status'] != 'active':
            reason = 'contract-not-active'
        elif service['uid'] != a['service_uid'] or service['generation'] != a['generation']:
            reason = 'stale-service-generation'
        elif c['service_uid'] != a['service_uid'] or c['generation'] != a['generation']:
            reason = 'stale-contract-generation'
        elif not set(members) <= set(json.loads(c['members'])):
            reason = 'contract-members-changed'
        elif c['dial_facts'] != dial_facts_json():
            reason = 'dial-facts-changed'
        elif not owner_valid(db, service, x['at']):
            reason = 'owner-invalid'
        elif not a['issued_at'] <= x['at'] < a['expires']:
            reason = 'answer-expired'
        elif not c['not_before'] <= x['at'] < c['expires']:
            reason = 'contract-expired'
        else:
            current = published(db, a['service'])
            if [m for m in members if m not in current]:
                reason = 'endpoint-unpublished'
            elif any(current[m] != address for m, address in zip(members, addresses)):
                reason = 'address-changed'
            elif answer_signature(a['contract'], a['service'], a['service_uid'], a['generation'],
                                  members, addresses, a['issued_at'], a['expires']) != a['signature']:
                reason = 'signature-mismatch'
        decision = 'signed_valid' if reason is None else 'signed_refresh_required'
    db.execute('INSERT INTO lookup_receipts VALUES(?,?,?,?,?)',
               (x['event_id'], 'signed', a['id'] if a else None, x['at'], decision))
    result = {'decision': decision, 'contract': contract}
    if a:
        result.update({'answer': a['id'], 'order': json.loads(a['members']),
                       'addresses': json.loads(a['addresses']), 'signature': a['signature'],
                       'issued_at': a['issued_at'], 'expires': a['expires']})
    if decision != 'signed_valid':
        result['reason'] = reason
    return result


def run(db, x):
    return act(db, 'dial_cache', x, handle)
