import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from coach import fps_live_budget as budget


class Clock:
    value=0.
    def __init__(self):self.value=0.
    def now(self):return self.value
    def add(self,seconds):self.value+=seconds


class LiveBudgetTests(unittest.TestCase):
    def run_timed(self,phases,act_times,decode=.0,encode=.0,initialization=0.):
        clock=Clock();calls=[]
        def decoder(raw):clock.add(decode);calls.append('decode');return json.loads(raw)
        def encoder(action):clock.add(encode);calls.append('encode');return json.dumps(action)
        def act(obs):clock.add(act_times[len([c for c in calls if c=='act'])]);calls.append('act');return {'move_forward':1.}
        rows=[json.dumps({'phase':phase,'match_tick':i*3,'round_tick':i*3}) for i,phase in enumerate(phases)]
        return budget.run_sequence(SimpleNamespace(act=act),rows,initialization_cpu_ms=initialization,
            decoder=decoder,encoder=encoder,cpu_clock=clock.now,wall_clock=clock.now,validator=lambda action:None),calls

    def test_only_callback_one_gets_grace_not_first_live(self):
        result,_=self.run_timed(['buy','buy','live'],[.08,.001,.06])
        self.assertEqual(result['first_callback']['budget_cpu_ms'],1000)
        self.assertEqual(result['first_live_callback']['callback_index'],3)
        self.assertEqual(result['first_live_callback']['budget_cpu_ms'],50)
        self.assertFalse(result['ok']);self.assertEqual(result['would_disable_at_callback'],3)

    def test_decode_and_response_encoding_are_inside_cpu_budget(self):
        result,calls=self.run_timed(['buy','live'],[.001,.041],decode=.006,encode=.006)
        self.assertEqual(calls,['decode','act','encode']*2)
        self.assertAlmostEqual(result['first_live_callback']['cpu_ms'],53)
        self.assertFalse(result['ok'])

    def test_cumulative_ledger_includes_initialization(self):
        result,_=self.run_timed(['buy'],[.001],initialization=64000)
        self.assertFalse(result['ok'])
        self.assertIn('seat_cumulative_cpu_limit',result['violations'][0]['problems'])
        self.assertFalse(result['whole_game_cpu_budget_certified'])

    def test_valid_window_has_positive_margin_and_no_false_disable(self):
        result,_=self.run_timed(['buy','live'],[.2,.012],decode=.002,encode=.001,initialization=100)
        self.assertTrue(result['ok']);self.assertIsNone(result['would_disable_at_callback'])
        self.assertEqual(result['max_post_first_cpu_ms'],15)
        self.assertEqual(result['first_live_callback']['phase'],'live')

    def test_exceptions_and_illegal_actions_are_reported_without_fabricating_response(self):
        agent=SimpleNamespace(act=lambda observation:(_ for _ in ()).throw(ValueError('bad callback')))
        result=budget.run_sequence(agent,['{"phase":"live"}'],validator=lambda action:None)
        self.assertFalse(result['ok']);self.assertIn('ValueError',result['violations'][0]['problems'][0])
        self.assertIsNone(result['violations'][0]['response_bytes'])

    def test_stage_delivers_map_only_in_first_buy_and_live_is_callback121(self):
        mapping={'id':'test','spawns':{'T':[{'position':[1,2,3],'yaw':.4}],
                 'CT':[{'position':[4,5,6]}]},'nav':{'nodes':[],'edges':[]},'sites':[]}
        rows=[json.loads(r) for r in budget.staged_observations({'map':mapping},live_calls=2)]
        self.assertEqual(len(rows),122);self.assertIn('map',rows[0]);self.assertNotIn('map',rows[1])
        self.assertTrue(all(r['phase']=='buy' for r in rows[:120]))
        self.assertEqual(rows[120]['phase'],'live');self.assertEqual(rows[120]['round_tick'],360)
        self.assertNotIn('map',rows[120])

    def test_own_trace_reader_preserves_recorded_fault_callback_number(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'trace.jsonl';rows=[{'type':'metadata','job_id':'mine','seed':419},
                {'observation':{'phase':'buy'},'fault':False},
                {'observation':{'phase':'live'},'fault':True}, {'type':'export_complete'}]
            p.write_text('\n'.join(json.dumps(row) for row in rows))
            observations,metadata=budget._actual_observations(p)
            self.assertEqual(len(observations),2);self.assertEqual(metadata['recorded_fault_callbacks'],[2])

    def test_side_switch_reuses_seat_and_map_and_gets_no_new_budget_grace(self):
        mapping={'id':'test','spawns':{'T':[{'position':[1,2,3]}],'CT':[{'position':[4,5,6]}]},
                 'nav':{'nodes':[],'edges':[]},'sites':[]}
        raw=budget.side_switch_observations({'map':mapping},live_calls=3)
        rows=list(map(json.loads,raw))
        self.assertEqual([i for i,r in enumerate(rows) if 'map' in r],[0])
        self.assertEqual({r['seat'] for r in rows},{5})
        self.assertEqual((rows[120]['side'],rows[243]['side']),('defend','attack'))
        self.assertEqual(rows[243]['round_index'],12)
        self.assertGreater(rows[243]['match_tick'],rows[120]['match_tick'])
        result=budget.run_sequence(SimpleNamespace(act=lambda observation:{}),raw)
        self.assertEqual([(r['callback_index'],r['budget_cpu_ms']) for r in result['live_transitions']],
                         [(121,50),(244,50)])


if __name__=='__main__':unittest.main()
