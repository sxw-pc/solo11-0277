import json,tempfile,unittest
from pathlib import Path
import cloudcourt
from cloudcourt.store import connect,one,many,replay

ROOT=Path(__file__).resolve().parents[1]

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'state.sqlite';self.db=connect(str(self.path))
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def run_event(self,sub,payload):return cloudcourt.MODULES[sub].run(self.db,payload)
    def fixture(self,sub,kind):
        events=json.loads((ROOT/'fixtures'/f'{sub}-{kind}.json').read_text(encoding='utf-8'))
        return [self.run_event(sub,event) for event in events]
    def start(self):
        self.fixture('identity','normal');self.fixture('endpoint','normal');self.fixture('resolver','normal')
    def test_modules_resolve_to_this_repository(self):
        self.assertEqual(Path(cloudcourt.__file__).resolve().parents[1],ROOT)
    def test_owner_service_generation_and_port_contract(self):
        self.assertEqual(self.fixture('identity','normal')[-1]['decision'],'service_active')
        self.assertEqual(self.fixture('identity','failure')[0]['decision'],'stale_or_invalid_service')
        self.assertEqual(self.fixture('identity','failure')[1]['decision'],'owner_conflict')
    def test_member_health_and_duplicate_pod(self):
        self.fixture('identity','normal');self.assertEqual(self.fixture('endpoint','normal')[-1]['decision'],'member_published')
        self.assertEqual(self.fixture('endpoint','failure')[0]['decision'],'member_denied')
        self.assertEqual(self.fixture('endpoint','failure')[1]['decision'],'health_denied')
    def test_answer_and_ttl(self):
        self.start();self.assertEqual(one(self.db,"SELECT result FROM lookup_receipts WHERE id='lookup-1'")['result'],'cache_valid')
        self.assertEqual(self.fixture('resolver','failure')[0]['decision'],'cache_refresh_required')
    def test_service_rebuild_revokes_current_answer_and_member(self):
        self.start();self.assertEqual(self.run_event('identity',{'event_id':'i3','op':'service','id':'revision-2','name':'checkout','uid':'svc-b','tenant':'tenant-a','generation':2,'port':9090,'at':10})['decision'],'service_active')
        self.assertEqual(self.run_event('resolver',{'event_id':'r4','op':'lookup','id':'lookup-2','pin':'pin-1','client':'client-a','at':11})['decision'],'cache_refresh_required')
        self.assertEqual(one(self.db,"SELECT status FROM endpoint_members WHERE id='member-a'")['status'],'review')
        self.assertEqual(self.run_event('resolver',{'event_id':'r5','op':'answer','id':'answer-2','service':'checkout','at':12,'expires':100})['decision'],'no_healthy_endpoints')
    def test_drain_revokes_new_answer_but_keeps_member_until_deadline(self):
        self.start();self.assertEqual(self.run_event('endpoint',{'event_id':'e8','op':'drain','member':'member-a','at':10,'until':20})['decision'],'member_draining')
        self.assertEqual(self.run_event('endpoint',{'event_id':'e9','op':'remove','member':'member-a','at':19})['decision'],'remove_denied')
        self.assertEqual(self.run_event('endpoint',{'event_id':'e10','op':'remove','member':'member-a','at':20})['decision'],'member_removed')
        self.assertEqual(self.run_event('resolver',{'event_id':'r4','op':'lookup','id':'lookup-2','pin':'pin-1','client':'client-a','at':11})['decision'],'cache_refresh_required')
    def test_withdraw_revokes_answer(self):
        self.start();self.assertEqual(self.run_event('identity',{'event_id':'i3','op':'withdraw','name':'checkout','generation':1})['decision'],'service_withdrawn')
        self.assertEqual(self.run_event('resolver',{'event_id':'r4','op':'lookup','id':'lookup-2','pin':'pin-1','client':'client-a','at':11})['decision'],'cache_refresh_required')
    def test_failed_health_revokes_answer_containing_member(self):
        self.start()
        self.assertEqual(self.run_event('endpoint',{'event_id':'e8','op':'health','id':'health-fail','member':'member-a','pod_uid':'pod-a','at':11,'healthy':False})['decision'],'member_isolated')
        self.assertEqual(self.run_event('resolver',{'event_id':'r4','op':'lookup','id':'lookup-2','pin':'pin-1','client':'client-a','at':12})['decision'],'cache_refresh_required')
    def test_healthy_refresh_preserves_published_member(self):
        self.start()
        self.assertEqual(self.run_event('endpoint',{'event_id':'e8','op':'health','id':'health-refresh','member':'member-a','pod_uid':'pod-a','at':11,'healthy':True})['decision'],'member_healthy')
        self.assertEqual(one(self.db,"SELECT status FROM endpoint_members WHERE id='member-a'")['status'],'published')
        self.assertEqual(self.run_event('resolver',{'event_id':'r4','op':'lookup','id':'lookup-2','pin':'pin-1','client':'client-a','at':12})['decision'],'cache_valid')
    def test_cross_tenant_service_name_cannot_steal_old_identity(self):
        self.fixture('identity','normal')
        self.run_event('identity',{'event_id':'other-owner','op':'owner','id':'other-owner','name':'checkout','tenant':'tenant-b','owner':'team-b','generation':1,'at':3,'expires':200})
        self.assertEqual(self.run_event('identity',{'event_id':'other-service','op':'service','id':'other-rev','name':'checkout','uid':'svc-b','tenant':'tenant-b','generation':2,'port':8080,'at':4})['decision'],'service_owner_conflict')
    def test_two_candidate_slices_cannot_publish_same_pod(self):
        self.fixture('identity','normal')
        events=json.loads((ROOT/'fixtures'/'endpoint-normal.json').read_text(encoding='utf-8'))
        for event in events[:2]:self.run_event('endpoint',event)
        self.run_event('endpoint',{'event_id':'other-slice','op':'slice','id':'slice-b','service':'checkout','service_uid':'svc-a','generation':1})
        self.assertEqual(self.run_event('endpoint',{'event_id':'other-member','op':'member','id':'other-member','slice':'slice-b','service':'checkout','pod_uid':'pod-a','address':'10.0.0.1','port':8080,'at':3})['decision'],'member_denied')
    def test_owner_expiry_invalidates_answers_even_when_ttl_remains(self):
        self.start()
        self.assertEqual(self.run_event('resolver',{'event_id':'late-answer','op':'answer','id':'late-answer','service':'checkout','at':201,'expires':300})['decision'],'answer_denied')
        self.assertEqual(self.run_event('resolver',{'event_id':'long-answer','op':'answer','id':'long-answer','service':'checkout','at':100,'expires':300})['decision'],'answer_issued')
        self.assertEqual(self.run_event('resolver',{'event_id':'long-pin','op':'pin','id':'long-pin','client':'client-long','answer':'long-answer','at':101})['decision'],'cache_pinned')
        self.assertEqual(self.run_event('resolver',{'event_id':'late-lookup','op':'lookup','id':'late-lookup','client':'client-long','pin':'long-pin','at':201})['decision'],'cache_refresh_required')
    def test_event_identity_and_replay(self):
        self.start();self.fixture('identity','failure');self.fixture('endpoint','failure');self.fixture('resolver','failure')
        command=json.loads((ROOT/'fixtures'/'identity-normal.json').read_text(encoding='utf-8'))[0]
        self.assertEqual(self.run_event('identity',command)['decision'],'owner_accepted')
        self.assertEqual(self.run_event('identity',dict(command,owner='other'))['decision'],'event_identity_conflict')
        check=replay(str(self.path));self.assertTrue(check['verified'],check['mismatch']);self.assertEqual(check['decisions'],18)

print('module_file',cloudcourt.__file__)
