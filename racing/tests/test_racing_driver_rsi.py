import io
import hashlib
import json
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

from coach import bundle,hybrid_ml,loop,racing_driver as driver,racing_workflow,validate,code_review_skill
from coach.strategies import seed
from coach.omlx import OmlxError
from coach.fps_context import book_key
from pathlib import Path


SOURCE='''import math
class Driver:
    def __init__(self, plan, controls, mechanics=None):
        self.plan = plan
    def act(self, observation):
        """Baseline test method."""
        return observation
    def other(self):
        return 3
'''


class RacingDriverTests(unittest.TestCase):
    def test_long_pace_method_supplies_editable_target_and_keeps_hidden_lines(self):
        from coach import racing_distance_edit

        source = ('class Driver:\n    def open_road_speed(self, speed):\n'
                  '        if self.blocked:\n            return speed\n'
                  + ''.join(f'        ignored_{i} = self.reference_speed * self.wet\n' for i in range(120))
                  + '        requested = speed * 0.95\n        return min(requested, self.limit)\n')
        code = driver.snapshot('wrapper',source)
        target = {'track':'highland','profile':'wet','parent_id':'played'}
        cfg = SimpleNamespace(omlx_url='unused',omlx_model='test',omlx_key='')
        edit = {'method':'Driver.open_road_speed','before':'    requested = speed * 0.95',
                'after':'    requested = speed * 0.96','control':'throttle',
                'hypothesis':'Test the lower speed deficit.','falsifier':'No sector time gain.'}
        with patch.object(racing_distance_edit,'chat_json',return_value=edit) as author:
            _, updated, _, _ = racing_distance_edit.propose(cfg,{},seed('racing'),code,target,{},None)
        excerpt = json.loads(author.call_args.args[2][1]['content'])['editable_methods'][edit['method']]
        self.assertIn(edit['before'],excerpt)
        self.assertIn('return min(requested, self.limit)',excerpt)
        self.assertNotIn('ignored_50',excerpt)
        self.assertIn('ignored_50',driver.unpack(updated)[1])
        with patch.object(racing_distance_edit,'chat_json',return_value={**edit,
                'before':'    ignored_50 = self.reference_speed * self.wet','after':'    ignored_50 = 1'}):
            with self.assertRaisesRegex(OmlxError,'visible source excerpt'):
                racing_distance_edit.propose(cfg,{},seed('racing'),code,target,{},None)

    def test_measured_distance_case_uses_one_scoped_edit_and_avoids_recent_regression(self):
        from coach import racing_distance_edit, training

        source = ('class Driver:\n'
                  '    def open_road_speed(self, speed):\n        return min(speed, 20)\n'
                  '    def straight_attack(self, speed):\n        return min(speed, 24)\n'
                  '    def budget_deployment(self, mode):\n        return mode\n')
        code = driver.snapshot('wrapper', source)
        book = seed('racing')
        target = {'track':'crossover','profile':'saturated','parent_id':'parent','completed_laps':3}
        state = {'racing_sim_baseline':{'distance_target':target,'development_parent':{'bundle_sha256':'parent-bytes'}}}
        cfg = SimpleNamespace(omlx_url='unused', omlx_model='test', omlx_key='')
        edit = {'method':'Driver.open_road_speed', 'before':'    return min(speed, 20)',
                'after':'    return min(speed, 21)', 'control':'throttle',
                'hypothesis':'Test the cap on the measured approach.', 'falsifier':'Distance fails to improve.'}
        with tempfile.TemporaryDirectory() as folder, patch.object(training,'STORE',Path(folder)):
            cache = Path(folder)/'racing-mac'; cache.mkdir()
            (cache/'previous.json').write_text(json.dumps({
                'distance_target':{'track':'crossover','profile':'saturated'},'change_parent_sha256':'parent-bytes',
                'change':'Driver.straight_attack','status':'regression','reason':'Control regressed','bundle_sha256':'prior'}))
            trace = {}
            with patch.object(racing_distance_edit,'chat_json',return_value=edit) as author, \
                    patch.object(loop,'diagnose') as general, patch.object(loop.awareness,'plan'):
                candidate = loop.propose(cfg,'racing',book,'unrelated general evidence',trace=trace,
                                         live_code=code,proposal_state=state)
            general.assert_not_called()
            messages = author.call_args.args[2]
            task = json.loads(messages[1]['content'])
            self.assertEqual(task['case'],target)
            self.assertNotIn('Driver.straight_attack', task['editable_methods'])
            self.assertNotIn('unrelated general evidence', messages[1]['content'])
            self.assertEqual(book_key(candidate),book_key(book))
            self.assertIn('return min(speed, 21)',driver.unpack(trace['driver_code'])[1])
            self.assertIn('return min(speed, 24)',driver.unpack(trace['driver_code'])[1])
            for invalid in ({**edit,'method':'Driver.straight_attack'}, {**edit,'before':'    return 900'},
                            {**edit,'after':'\n'.join(['    pass']*13)}, {**edit,'fuel':99}):
                with self.subTest(invalid=list(invalid)), patch.object(racing_distance_edit,'chat_json',return_value=invalid), \
                        self.assertRaises(OmlxError):
                    racing_distance_edit.propose(cfg,state,book,code,target,{},None)

    def test_driver_generation_joins_only_matching_source_and_metadata_fragments(self):
        from coach import omlx

        book = seed('racing')
        code = driver.snapshot('wrapper', SOURCE)
        cfg = SimpleNamespace(omlx_url='unused', omlx_model='test', omlx_key='')
        diagnosis = {'target':'driver', 'function':'Driver.act'}
        source = {'name':'driver-test', 'thesis':'Test observed steering response.', 'method':'Driver.act',
                  'source':'def act(self, observation):\n    return dict(observation)\n'}
        experiment = {'lever':'Driver.act', 'why_this_lever':'Observed control failure',
                      'dry_hypothesis':'Test response', 'wet_hypothesis':'Measure clearance',
                      'uncertainty':'Physical effect unknown', 'falsifier':'Controls are unchanged',
                      'simulation_effect_s':None}

        def generate(response):
            with patch.object(omlx, 'chat_text', return_value=response) as request:
                result = driver.propose(cfg, book, code, diagnosis, {}, 'evidence')
            request.assert_called_once()
            return result

        for reply in (json.dumps(source) + '\n' + json.dumps(experiment),
                      json.dumps(source) + ', "experiment": ' + json.dumps(experiment) + '}'):
            candidate, snapshot, review = generate(reply)
            self.assertEqual(candidate['name'], source['name'])
            self.assertEqual(book_key(candidate), book_key(book))
            self.assertIn('return dict(observation)', driver.unpack(snapshot)[1])
            self.assertEqual({key:review[key] for key in experiment}, experiment)
        for fragments in (
            (source, {**experiment, 'lever':'Driver.steering'}),
            (source, {**experiment, 'source':'a different method'}),
            (source, experiment, {'decision':'no_change'}),
            ({**source, 'experiment':experiment}, {**source, 'name':'other'}),
        ):
            with self.subTest(fragments=len(fragments)), self.assertRaises(omlx.OmlxJsonConflict):
                generate('\n'.join(json.dumps(fragment) for fragment in fragments))

    def test_metadata_failure_retains_model_method_and_resumes_without_regeneration(self):
        from coach import config,omlx
        book=seed('racing');code=driver.snapshot('wrapper',SOURCE);focus={'match_id':'latest'}
        diagnosis={'target':'driver','function':'Driver.act','change':'Driver.act: copy a valid observation.'}
        artifact={'name':'method-copy','thesis':'A source-grounded response experiment.',
            'method':'Driver.act','source':'def act(self, observation):\n    return dict(observation)\n',
            'experiment':{'lever':'Driver.act','why_this_lever':'Recorded control failure',
                'dry_hypothesis':'Test response','wet_hypothesis':'Test reduced grip response',
                'uncertainty':'Replay is not physical validation','simulation_effect_s':None}}
        ledger={'survival_priority':True,'latest_failure':{'match_id':'latest'}}
        completion={'source_match_id':'latest','hypothesis':'Address observed failure',
            'pace_tradeoff':'Unknown physical effect','falsifier':'Failure repeats','cross_track_risk':'All maps affected'}
        cfg=SimpleNamespace(omlx_url='unused',omlx_model='test',omlx_key='')
        with tempfile.TemporaryDirectory() as folder,patch.object(config,'ROOT',Path(folder)):
            with patch.object(omlx,'chat_json',side_effect=[artifact,OmlxError('metadata unavailable')]) as author:
                with self.assertRaises(OmlxError):driver.propose(cfg,book,code,diagnosis,ledger,'evidence',focus=focus)
            self.assertIn(code_review_skill.load('racing')['instructions'],author.call_args_list[0].args[2][0]['content'])
            saved=driver.pending_artifact(code,book,focus)
            self.assertEqual(saved['artifact']['source'],artifact['source'])
            self.assertEqual(saved['artifact']['experiment']['code_quality_guidance']['sha256'],code_review_skill.load('racing')['sha256'])
            self.assertIsNone(driver.pending_artifact(code,book,{'match_id':'other'}))
            with patch.object(omlx,'chat_json',return_value={**completion,'source_match_id':'foreign'}):
                with self.assertRaisesRegex(OmlxError,'source_match_id'):
                    driver.propose(cfg,book,code,diagnosis,ledger,'evidence',focus=focus)
            self.assertEqual(driver.pending_artifact(code,book,focus)['artifact']['source'],artifact['source'])
            with patch.object(omlx,'chat_json',return_value=completion) as metadata:
                candidate,new_code,experiment=driver.propose(cfg,book,code,diagnosis,ledger,'evidence',focus=focus)
            metadata.assert_called_once();self.assertFalse(metadata.call_args.kwargs['think'])
            self.assertEqual(book_key(candidate),book_key(book))
            self.assertIn('return dict(observation)',driver.unpack(new_code)[1])
            self.assertEqual(experiment['completion'],completion)
            self.assertIsNone(driver.pending_artifact(code,book,focus))
            driver.remember_artifact(code,book,focus,diagnosis,artifact,status='source_revision_required')
            with patch.object(omlx,'chat_json',side_effect=[artifact,{'completion':completion}]) as revise:
                driver.propose(cfg,book,code,diagnosis,ledger,'evidence',focus=focus)
            self.assertEqual(revise.call_count,2)
            self.assertIn('previous_implementation',str(revise.call_args_list[0].args[2]))
            repeated={**artifact,'source':'def act(self, observation):\n    return observation\n'}
            with patch.object(omlx,'chat_json',return_value=repeated):
                with self.assertRaises(racing_workflow.NoNewRacingExperiment) as unchanged:
                    driver.propose(cfg,book,code,diagnosis,ledger,'evidence',focus=focus)
            self.assertEqual(unchanged.exception.kind,'duplicate_functional')

    def test_control_audit_is_attributed_only_to_the_exact_source_book_and_trace(self):
        book=seed('racing');code=driver.snapshot('wrapper',SOURCE)
        row={'status':'verified_replay','match_id':'match','trace_sha256':'trace',
            'driver_sha256':hashlib.sha256(SOURCE.encode()).hexdigest(),'book_sha256':book_key(book)}
        focus={'match_id':'match','training':{'sha256':'trace'}}
        with patch.object(Path,'read_text',return_value=json.dumps(row)):
            self.assertEqual(racing_workflow.execution_audit(focus,code,book)['status'],'verified_replay')
            self.assertEqual(racing_workflow.execution_audit(focus,code,{**book,'kv':book['kv']+.1})['status'],'different_source_or_match')
            self.assertEqual(racing_workflow.execution_audit({'match_id':'other'},code,book)['status'],'different_source_or_match')

    def test_snapshot_packages_exact_driver_and_preserves_legacy_release_bytes(self):
        wrapper=loop.runtime_code('racing');book=seed('racing')
        old=bundle.build('racing',book,wrapper)
        code=driver.snapshot(wrapper,SOURCE)
        with zipfile.ZipFile(io.BytesIO(bundle.build('racing',book,code))) as archive:
            self.assertEqual(archive.read('agent.py').decode(),wrapper)
            self.assertEqual(archive.read('formula_driver.py').decode(),SOURCE)
        self.assertEqual(old,bundle.build('racing',book,wrapper))

    def test_wrapper_refresh_preserves_the_selected_driver(self):
        code=driver.snapshot('old wrapper',SOURCE)
        self.assertEqual(driver.unpack(driver.refresh_wrapper(code,'new wrapper')),('new wrapper',SOURCE))

    def test_upload_does_not_reset_a_revised_driver_to_the_baseline(self):
        code=driver.snapshot(loop.runtime_code('racing'),SOURCE);book=seed('racing')
        record={'strategy':book,'code':code,'live_hash':loop.digest(book,code)}
        self.assertTrue(loop.ensure_live(SimpleNamespace(),'racing',{'B':record},None,'B',True))
        self.assertEqual(record['code'],code)

    def test_method_patch_preserves_other_methods_globals_and_signature(self):
        source=driver.replace_method(SOURCE,'Driver.act','def act(self, observation):\n    return dict(observation)\n')
        self.assertIn('import math',source);self.assertIn('def other(self):\n        return 3',source)
        self.assertEqual(set(driver.methods(source)),set(driver.methods(SOURCE)))
        self.assertIn('def other(self)',driver.source_view(SOURCE.replace('return observation','return self.other()'),'act'))
        grid=SOURCE+'    def at(self, values, station):\n        return values[int((station % self.length) / self.ds)]\n'
        self.assertIn('station % self.length',driver.context(driver.snapshot('wrapper',grid))['station_lookup_source'])
        self.assertEqual(driver.source_view(grid,'act').count('def at('),1)
        for reply in ('def other(self):\n    return 4', 'def act(self):\n    return {}',
                      'def act(self, observation):\n    """Reworded claim."""\n    return observation'):
            with self.assertRaises(OmlxError):driver.replace_method(SOURCE,'Driver.act',reply)

    def test_bad_snapshot_and_broken_driver_are_rejected(self):
        for source in ('not python !', 'class Driver:\n    pass\n'):
            ok,report=validate.check('racing',driver.snapshot(loop.runtime_code('racing'),source),seed('racing'))
            self.assertFalse(ok);self.assertIn('FAIL',report)

    def test_actual_baseline_driver_snapshot_passes_map_binding_gate(self):
        code=driver.snapshot(loop.runtime_code('racing'),driver.baseline())
        ok,report=validate.check('racing',code,seed('racing'))
        self.assertTrue(ok,report)
        for track in ('parkland','highland','crossover'):self.assertIn('PASS driver_bind_'+track,report)

    def test_driver_experiment_can_pass_without_changing_a_setup_scalar(self):
        book=seed('racing');candidate={**book,'name':'driver-test'}
        experiment={'lever':'Driver.act','why_this_lever':'Observed recovery failure',
            'dry_hypothesis':'Test control response','wet_hypothesis':'Test reduced-grip response',
            'uncertainty':'No physical outcome from replay','simulation_effect_s':None}
        self.assertEqual(racing_workflow.experiment_problem({'experiment':experiment},candidate,book,{},driver_method='Driver.act'),'')
        candidate['kv']+=.1
        self.assertIn('preserve all setup',racing_workflow.experiment_problem({'experiment':experiment},candidate,book,{},driver_method='Driver.act'))

    def test_diagnosis_routes_to_driver_generation_instead_of_a_setup_artifact(self):
        book=seed('racing');code=driver.snapshot('wrapper',SOURCE);result={**book,'name':'driver-test'};trace={}
        with patch.object(loop,'diagnose',return_value=json.dumps({'target':'driver','function':'Driver.act'})),\
             patch.object(driver,'propose',return_value=(result,code,{'lever':'Driver.act'})) as generate,\
             patch.object(loop,'chat_json') as setup,patch.object(loop.awareness,'plan'):
            actual=loop.propose(SimpleNamespace(omlx_model='test'),'racing',book,'evidence',trace=trace,live_code=code,exploration={},proposal_state={})
        self.assertEqual(actual,result);self.assertEqual(trace['driver_code'],code)
        generate.assert_called_once();setup.assert_not_called()
        with patch.object(driver,'pending_artifact',return_value={'diagnosis':{'target':'driver','function':'Driver.act'}}),\
             patch.object(loop,'diagnose') as rethink,patch.object(loop.awareness,'plan'),\
             patch.object(driver,'propose',return_value=(result,code,{'lever':'Driver.act'})):
            self.assertEqual(loop.propose(SimpleNamespace(omlx_model='test'),'racing',book,'evidence',
                live_code=code,exploration={},proposal_state={}),result)
        rethink.assert_not_called()

    def test_explicit_method_change_cannot_silently_become_a_setup_artifact(self):
        book=seed('racing');code=driver.snapshot('wrapper',SOURCE);result={**book,'name':'driver-test'}
        with patch.object(loop,'diagnose',return_value=json.dumps({'change':'Driver.act: fix the observed branch.'})),\
             patch.object(driver,'propose',return_value=(result,code,{'lever':'Driver.act'})) as generate,\
             patch.object(loop,'chat_json') as setup,patch.object(loop.awareness,'plan'):
            loop.propose(SimpleNamespace(omlx_model='test'),'racing',book,'evidence',live_code=code,exploration={},proposal_state={})
        self.assertEqual(generate.call_args.args[3]['function'],'Driver.act');setup.assert_not_called()
        with self.assertRaises(OmlxError):driver.route_diagnosis({'target':'driver','change':'Driver.missing: fix'},code)
        with self.assertRaises(OmlxError):driver.route_diagnosis({'change':'Keep Driver.act unchanged; tune kv instead.'},code)
        self.assertEqual(driver.route_diagnosis({'target':'setup','change':'Compare Driver.act but tune kv'},code)['target'],'setup')
        original={'target':'driver','function':'Driver.missing','change':'repair the response','hypothesis':'preserve this hypothesis'}
        cfg=SimpleNamespace(omlx_url='unused',omlx_model='test',omlx_key='')
        with patch('coach.omlx.chat_json',return_value={'target':'driver','function':'Driver.act','change':'Driver.act: repair the response'}) as correct:
            fixed=driver.resolve_diagnosis(cfg,original,code)
        self.assertEqual(fixed['function'],'Driver.act')
        self.assertEqual(fixed['hypothesis'],original['hypothesis'])
        self.assertFalse(correct.call_args.kwargs['think'])


    def test_setup_only_proposal_preserves_an_existing_driver_snapshot(self):
        book=seed('racing');code=driver.snapshot(loop.runtime_code('racing'),SOURCE)
        state={'A':{'strategy':book,'code':code},'B':{},'history':[]}
        with patch.object(loop,'attach_standings'),patch.object(loop.awareness,'begin'),\
             patch.object(loop,'evidence',return_value='facts'),patch.object(loop,'played_for_result',return_value=book),\
             patch.object(loop,'sampling_for',return_value={}),\
             patch.object(loop,'propose',return_value={**book,'name':'new-setup','preview':.25}),\
             patch.object(loop.racing_workflow,'coverage',return_value={}),\
             patch.object(loop,'racing_assessment',return_value={}),patch.object(loop,'note_decision'),\
             patch.object(hybrid_ml,'version',return_value='test'),\
             patch.object(loop,'save_state'):
            loop.write_plan(SimpleNamespace(llm_provider='omlx',omlx_model='test'),'racing',state,None,'loss',{})
        self.assertEqual(state['B']['code'],code)


if __name__=='__main__':unittest.main()
