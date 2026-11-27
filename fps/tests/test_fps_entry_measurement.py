import unittest
import math
from unittest.mock import patch
from types import SimpleNamespace

from coach import fps_entry_sim as entry
from coach.fps_interactions import Utilities


class EntryMeasurement(unittest.TestCase):
    def test_support_can_watch_a_public_approach_while_smoke_covers_its_known_bomb(self):
        memory={}
        def act(obs):
            if obs.get('map'):
                memory['route']=[node['position'] for node in obs['map']['nav']['nodes'][:4]][1:]
                memory['approach']=obs['map']['spawns']['CT'][0]['position']
            if obs['phase']!='live':return {}
            planted=obs['bomb']['state']=='planted'
            if planted:memory['route']=[obs['bomb']['position']]
            me=obs['me'];pos=[me[k] for k in ('x','y','z')];route=memory['route']
            while len(route)>1 and math.dist(pos,route[0])<.4:route.pop(0)
            close=len(route)==1 and math.dist(pos,route[0])<2.
            target=memory['approach'] if close else route[0]
            desired=math.atan2(-(target[1]-pos[1]),target[0]-pos[0])
            error=math.atan2(math.sin(desired-me['yaw']),math.cos(desired-me['yaw']))
            return {'yaw_rate':max(-1.,min(1.,error/.15)),
                    'move_forward':1. if abs(error)<.2 and not close else 0.}
        # The attacking team receives its own planted position even when its
        # line to that point is masked. The task still requires both accesses.
        with patch.object(Utilities,'obscured',return_value=True):
            result=entry._run(SimpleNamespace(act=act),6)
        self.assertTrue(result['arrived'])
        self.assertTrue(result['objective_checkpoints']['preplant_access'])
        self.assertTrue(result['objective_checkpoints']['followup_access'])
        self.assertEqual(result['releases'],0)

    def test_probe_exposes_recorded_clock_receipts_and_stereo_fields(self):
        observed = []

        def record(observation):
            if observation['round_tick'] in (0, 3, 360, 363):
                observed.append(observation)
            if observation['round_tick'] == 0:
                return {'buy': 'flashbang'}
            return {}

        agent = SimpleNamespace(act=record)
        entry._run(agent, 2)
        entry._run(agent, 2, round_index=1, reset=False)
        first, bought, live, _, second, *_ = observed
        self.assertEqual(first['match_tick'], 0)
        self.assertEqual(live['match_tick'], 360)
        self.assertEqual(first['buy_deadline_tick'], 1860)
        self.assertEqual(live['me']['throw_ready'], 0)
        self.assertIn('map', first)
        self.assertNotIn('map', second)
        self.assertEqual(first['map']['bounds']['min'], [0., -14., 0.])
        self.assertEqual(bought['receipts'][0]['events'][-1]['kind'], 'flashbang')
        self.assertTrue(bought['receipts'][0]['ok'])
        self.assertEqual(live['sounds'], [{'type': 'footstep', 'direction': 'center', 'distance_band': 'mid'}])

    def test_all_four_roles_include_owned_purchase_and_no_inventory_cases(self):
        result = entry.audit(SimpleNamespace(act=lambda _: {}))
        self.assertEqual((len(result['cases']), result['eligible_cases']), (12, 8))
        for role in ('attacker_carrier', 'defender_retake', 'attacker_support', 'defender_preplant'):
            cases = [r for r in result['cases'] if r['objective_context'] == role]
            self.assertEqual(len(cases), 3)
            self.assertEqual(sum(r['requires_purchase'] for r in cases), 1)
            self.assertEqual(sum(r['inventory_available'] for r in cases), 2)
            self.assertFalse(any(r['arrived'] or r['protected_entry'] for r in cases))

    def test_role_transition_has_legal_bomb_knowledge_and_stationary_timeout(self):
        for i, role in ((6, 'attacker_support'), (7, 'defender_preplant')):
            seen = []
            def record(o):
                if o['phase'] == 'live' and o['round_tick'] in (360, 360 + entry.PLANT_STEP * 3):
                    seen.append(o)
                return {}
            row = entry._run(SimpleNamespace(act=record), i)
            first, planted = seen
            self.assertFalse(first['me']['carrying_bomb'])
            self.assertEqual(row['objective_context'], role)
            self.assertEqual(planted['bomb']['state'], 'planted')
            if role == 'attacker_support':
                self.assertEqual(first['bomb']['carrier'], 1)
                self.assertEqual(first['bomb']['state'], 'held')
                self.assertIn('position', planted['bomb'])
            else:
                self.assertEqual(first['bomb'], {'state': 'unknown', 'fuse_end_tick': None})
                self.assertEqual(entry._bomb(False, False, True, [0, 0, 0], False, 100),
                                 {'state': 'planted', 'fuse_end_tick': 100})
            self.assertEqual(row['elapsed_s'], row['objective_timeout_s'])
            self.assertEqual(row['objective_checkpoints'], {'preplant_access': False, 'planted_observed': True, 'followup_access': False})

    def test_only_playable_nonstalling_exposure_savings_receive_task_time_credit(self):
        case = dict(entry._failed(0, RuntimeError()), errors=[], releases=1, detonations=1,
                    arrived=True, elapsed_s=4., unprotected_exposure_s=.25, protected_task_s=.25)
        control = dict(case, unprotected_exposure_s=.5)
        self.assertEqual(entry._score(dict(case), control)['protection_basis'], 'paired_exposure_reduction')
        for change in ({'protected_task_s': 0.}, {'elapsed_s': 4.3}, {'arrived': False},
                       {'self_blind_s': .8}, {'teammate_flash_events': 1}, {'unprotected_exposure_s': .45}):
            with self.subTest(change=change):
                self.assertFalse(entry._score(dict(case, **change), control)['protected_entry'])
        self.assertFalse(entry._score(dict(case), dict(control, errors=['unavailable']))['protected_entry'])

    def test_flash_effect_can_supply_contact_credit_and_self_flash_can_veto_it(self):
        # Inject an already-detonated game effect. No controller or throw action is used.
        effect = Utilities()
        effect.flashes = [{'position': [1., 0., 1.62], 'at': 2.}]
        virtual_eye = [0., 0., 1.62]
        blinded = effect.pending_blindness(virtual_eye, 0., 2.)
        outside = effect.pending_blindness([40., 0., 1.62], 0., 2.)
        self.assertGreater(blinded, .75)
        self.assertEqual(outside, 0.)
        row = dict(entry._failed(0, RuntimeError()), errors=[], releases=1, detonations=1,
                   arrived=True, advantaged_contacts=int(blinded > 0), self_blind_s=outside)
        self.assertEqual(entry._score(dict(row))['protection_basis'], 'advantaged_contact')
        self.assertFalse(entry._score(dict(row, self_blind_s=blinded))['protected_entry'])
        self.assertFalse(entry._score(dict(row, teammate_flash_events=1))['protected_entry'])

    def test_release_and_detonation_after_last_observed_window_explains_zero(self):
        row = dict(entry._failed(0, RuntimeError()), errors=[], releases=1, detonations=1,
                   arrived=True, timeline={'first_detonation_s': 4., 'last_exposure_opportunity_s': 3.})
        self.assertEqual(entry._score(row)['stage'], 'effect_after_exposure_window')
        self.assertIsNone(row['exposure_saved_s'])

    def test_policies_rejecting_before_any_valid_release_remain_audited(self):
        idle = entry.audit(SimpleNamespace(act=lambda _: {}))
        malformed = entry.audit(SimpleNamespace(act=lambda _: {'not_a_legal_game_action': True}))
        self.assertIn('utility_runtime', entry.compare(idle, malformed)['regressions'])
        rejected = entry.audit(SimpleNamespace(act=lambda _: {'throw': 'flashbang', 'throw_state': 'release'}))
        compared = entry.compare(idle, rejected)
        self.assertTrue(compared['applicable'])
        self.assertIn('utility_inventory_or_cadence', compared['regressions'])

    def test_successful_claim_requires_reused_round_and_independent_layout(self):
        idle = entry.audit(SimpleNamespace(act=lambda _: {}))
        updated = dict(idle, cases=[dict(r) for r in idle['cases']], protected_entries=1)
        row = updated['cases'][0]
        row.update(releases=1, protected_entry=True, round_reset={'protected_entry': True},
                   holdback={'protected_entry': False})
        result = entry.compare(idle, updated)
        self.assertFalse(result['gain'])
        self.assertEqual(result['regressions'], ['utility_holdback'])
        row['holdback']['protected_entry'] = True
        self.assertTrue(entry.compare(idle, updated)['gain'])


if __name__ == '__main__':
    unittest.main()
