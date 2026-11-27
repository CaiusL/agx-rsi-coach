"""Keep historical movement evidence across edits without transferring replay claims."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import fps_context, fps_code_quality, hybrid_ml, map_catalog


def fixture():
    sources={key:{'sha256':key+'-sha'} for key in ('frames','events','static')}
    focus={'match_id':'match','seat':6,
        'training':{'status':'verified','match_id':'match','seat':6,'sha256':'own-trace'},
        'public_analysis':{'status':'verified','match_id':'match','our_seat':6,
            'top_killer_seat':8,'map':{'id':'nevaio'},'frame_rows':100,'source_files':sources}}
    row={'match_id':'match','map_id':'nevaio','own_seat':6,'leader_seat':8,'same_team':True,
        'agent_sha256':'played-source','provenance':{'source_files':copy.deepcopy(sources),
            'frame_rows':100,'own_trace_sha256':'own-trace'},
        'summaries':{'6':{'facts':{'kills':12,'deaths':16},'by_side':{'T':{
            'near_spawn_fraction':{'20':.5091},'median_exit15_among_exits_s':9.0833}}},
            '8':{'facts':{'kills':42,'deaths':11},'by_side':{'T':{
                'near_spawn_fraction':{'20':.185},'median_exit15_among_exits_s':4.0833}}}},
        'paired_first30':{'seconds':100,'players':{'6':{'path_m':1909},'8':{'path_m':1506}}},
        'rounds':[{'round':13,'players':{'6':{'first_exit15_s':26.45},'8':{'first_exit15_s':4.3333}}}],
        'definitions':{'limits':'Post-match routes cannot predict changed-world kills.'}}
    return focus,row


class MovementContextTests(unittest.TestCase):
    def test_public_comparison_is_attributed_to_played_match_not_proposed_code(self):
        focus,row=fixture();before=copy.deepcopy(row)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'fps-movement-study.json').write_text(json.dumps(row))
            result=fps_context.movement_comparison(focus,folder)
        self.assertEqual(result['status'],'verified_historical_movement')
        self.assertEqual(result['played_agent_sha256'],'played-source')
        self.assertEqual([p['kills'] for p in result['players']],[12,42])
        self.assertEqual(result['players'][0]['by_side']['T']['near_spawn_fraction']['20'],.5091)
        self.assertNotIn('escape_progress_audit',result)
        self.assertIn('has not reproduced or fixed',result['scope'])
        self.assertEqual(row,before)

    def test_changed_match_map_seat_or_raw_sources_cannot_reuse_the_study(self):
        focus,row=fixture()
        mutations=[lambda f:f.update(match_id='other'),lambda f:f.update(seat=7),
            lambda f:f['public_analysis']['map'].update(id='mirage'),
            lambda f:f['public_analysis'].update(status='pending'),
            lambda f:f['public_analysis'].update(our_seat=7),
            lambda f:f['public_analysis'].update(top_killer_seat=9),
            lambda f:f['public_analysis'].update(frame_rows=101),
            lambda f:f['training'].update(sha256='other-trace')]
        mutations.extend(lambda f,key=key:f['public_analysis']['source_files'][key].update(sha256='changed')
                         for key in ('frames','events','static'))
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,'fps-movement-study.json').write_text(json.dumps(row))
            for mutate in mutations:
                changed=copy.deepcopy(focus);mutate(changed)
                with self.subTest(focus=changed):
                    self.assertEqual(fps_context.movement_comparison(changed,folder),
                                     {'status':'different_match_or_sources'})

    def test_absent_study_is_unavailable(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(fps_context.movement_comparison(fixture()[0],folder),{'status':'unavailable'})

    def test_general_and_focused_packets_keep_history_after_source_replay_expires(self):
        movement={'status':'verified_historical_movement','match_id':'match','players':[{'seat':6,'kills':12}]}
        with patch.object(fps_context,'movement_comparison',return_value=movement),\
             patch.object(fps_context,'navigation_replay',return_value={'status':'different_source_or_match'}),\
             patch.object(fps_context,'source_review',return_value={'status':'different_source'}),\
             patch.object(hybrid_ml,'enabled',return_value=False),\
             patch.object(fps_code_quality,'evidence',return_value={}),\
             patch.object(map_catalog,'evidence',return_value={}):
            for measurements in ([],[{'id':'encounter','baseline':20,'minimum_gain':1,
                                     'priority_domain':'encounter_entry'}]):
                state={'_candidate_focus':fixture()[0],'fps_baseline_evidence':{'measurements':measurements}}
                for code in ('def act(o): return {}','def act(o): return {"fire": True}'):
                    text=fps_context.evidence(state,code,{'name':'candidate'})
                    packet=json.loads(text.split('\n',1)[1])
                    self.assertEqual(packet['top_frag_movement'],movement)
                    self.assertEqual(packet['navigation_replay']['status'],'different_source_or_match')

    def test_replay_compaction_keeps_counts_identity_and_stopped_command_example(self):
        value={'status':'verified_replay','match_id':'match','agent_sha256':'source','trace_sha256':'trace',
            'calls':33773,'action_mismatches':0,'counts':{'recovery_calls':12463},
            'rounds':{'unused':'x'*12000},'stall_samples':[{'step':n} for n in range(100)],
            'examples':{'opposed_route':[{'step':n} for n in range(100)]},
            'escape_progress_audit':{'escape_triggers':79,'active_alert_after_mostly_stopped':3,
                'examples_after_stopped':[{'previous_stopped_fraction':.9,'round':13}]*20}}
        before=copy.deepcopy(value);compact=fps_context._navigation_packet(value)
        self.assertEqual(value,before)
        for key in ('status','match_id','agent_sha256','trace_sha256','calls','action_mismatches','counts'):
            self.assertEqual(compact[key],value[key])
        self.assertEqual(compact['escape_progress_audit']['active_alert_after_mostly_stopped'],3)
        self.assertEqual(compact['escape_progress_audit']['examples_after_stopped'][0]['round'],13)
        self.assertLess(len(json.dumps(compact)),8000)

    def test_new_operator_evidence_refreshes_review_but_test_feedback_does_not(self):
        state={'phase':'play_B','B':{'last':fixture()[0]}};code='def act(o): return {}';book={'name':'live'}
        with patch.object(fps_context,'navigation_replay',return_value={'status':'unavailable'}),\
             patch.object(fps_context,'source_review',return_value={'status':'unavailable'}),\
             patch.object(fps_context,'movement_comparison',return_value={'status':'unavailable'}) as movement:
            identity=fps_context.review_identity(state,code,book)
            context=fps_context.planning_key(state,code,book)
            state['behavior_feedback']='A new candidate failed its experiment.'
            self.assertEqual(fps_context.review_identity(state,code,book),identity)
            movement.return_value={'status':'verified_historical_movement','match_id':'match','kills':[12,42]}
            self.assertNotEqual(fps_context.review_identity(state,code,book),identity)
            self.assertNotEqual(fps_context.planning_key(state,code,book),context)


if __name__=='__main__':unittest.main()
