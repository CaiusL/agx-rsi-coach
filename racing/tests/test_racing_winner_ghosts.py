import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from coach import public_match_data, racing_coverage, racing_ghost_tasks, racing_proposal_replay, racing_sim_replay, training
from coach import racing_winner_ghosts as ghosts


class WinnerGhostTests(unittest.TestCase):
    def test_live_comparison_refreshes_its_build_winner_and_exact_result(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            match = self.capture(root, 420., 1)
            evaluator, published = 'e'*64, 'a'*64
            release = {'stage':'published', 'activation_response':{'version_id':str(uuid4())},
                       'platform_number':92, 'active_from':'2026-01-01T00:00:00Z', 'bundle_sha256':published}
            training._save(root/'racing.json', {'release_attempt':release})
            package = root/'releases'/'test'/'racing-v60-123'/'racing-v60.zip'
            package.parent.mkdir(parents=True)
            package.write_bytes(b'candidate')
            digest = public_match_data.sha(package)
            training._save(package.parent/'operator-draft.json', {'ready':True, 'at':'2026-01-02T00:00:00Z',
                'strategy':{'name':'pace'}, 'release_files':{'archive':str(package), 'bundle_sha256':digest}})
            coverage = root/'training'/'racing-coverage'/evaluator/digest/'report.json'
            cases = [dict(track=track, profile=profile, clean=True, end='finished', completed_laps=4,
                          dry_compound_rule_met=True)
                     for track in racing_coverage.TRACKS for profile in racing_coverage.PROFILES]
            baseline = dict(track='parkland', profile='dry', end='finished', completed_laps=4, clean=True,
                            elapsed_s=450., recorded_weather_through_s=450., samples=[[0]*10])

            def save_run(match_id, checksum, **overrides):
                path = racing_ghost_tasks.weather_path(root, match_id)
                training._save(path, {'match_id':match_id})
                weather_sha = public_match_data.sha(path)
                training._save(root/'training'/'racing-ghost-tasks'/evaluator/weather_sha/f'{checksum}.json',
                               {**baseline, **overrides})

            save_run(match, published)
            with patch.object(racing_coverage, 'fingerprint', return_value=evaluator):
                before = racing_sim_replay.current_comparison(root, dashboard=True)
                self.assertEqual(before['bundle_sha256'], published)
                self.assertEqual(before['cases'][0]['sim']['gap_s'], 30.)
                training._save(coverage, {'bundle_sha256':digest, 'evaluator':evaluator, 'cases':cases})
                pending = racing_sim_replay.current_comparison(root, dashboard=True)
                self.assertEqual(pending['bundle_sha256'], digest)
                self.assertEqual(pending['cases'][0]['state'], 'queued')
                save_run(match, digest, elapsed_s=440.)
                measured = racing_sim_replay.current_comparison(root, dashboard=True)['cases'][0]
                self.assertEqual((measured['sim']['gap_s'], measured['gain_s']), (20., 10.))
                faster = self.capture(root, 410., 2)
                next_case = racing_sim_replay.current_comparison(root, dashboard=True)['cases'][0]
                self.assertEqual(next_case['winner']['match_id'], faster)
                self.assertIsNone(next_case['sim'])

    def test_comparison_uses_last_verified_raced_build_after_manual_upload(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            published, manual = 'a'*64, 'b'*64
            release = {'stage':'published', 'activation_response':{'version_id':str(uuid4())},
                       'platform_number':92, 'active_from':'2026-01-01T00:00:00Z', 'bundle_sha256':published}
            played = str(uuid4())
            outcome = {'match_id':played, 'status':'succeeded', 'seat':9,
                       'created_at':'2026-01-02T00:00:00Z', 'finished_at':'2026-01-02T00:12:00Z'}
            later = {**outcome, 'match_id':str(uuid4()), 'created_at':'2026-01-03T00:00:00Z',
                     'finished_at':'2026-01-03T00:12:00Z'}
            state = {'release_attempt':release, 'match_outcomes':[later, outcome]}
            training._save(root/'racing.json', state)
            trace = {'status':'verified', 'game':'racing', 'match_id':played, 'seat':8,
                     'version_id':str(uuid4()), 'source_hash':manual}
            path = root/'training'/'racing'/f'{played}-seat9.summary.json'
            training._save(path, trace)
            with patch.object(racing_coverage, 'fingerprint', return_value='e'*64):
                self.assertEqual(racing_sim_replay.current_comparison(root, dashboard=True)['bundle_sha256'], published)
                training._save(path, {**trace, 'seat':9})
                report = racing_sim_replay.current_comparison(root, dashboard=True)
                self.assertEqual(report['bundle_sha256'], manual)
                self.assertIsNone(report['version'])
                self.assertEqual(report['official']['match_id'], later['match_id'])
                release['active_from'] = '2026-01-02T00:05:00Z'
                training._save(root/'racing.json', state)
                self.assertEqual(racing_sim_replay.current_comparison(root, dashboard=True)['bundle_sha256'], published)

    def test_comparison_finds_exact_build_in_operator_experiment_archives(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root/'experiments/racing/review/played.zip'
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b'exact played package')
            digest = public_match_data.sha(archive)
            wrong = root/'releases/by-sha256'/f'{digest}.zip'
            wrong.parent.mkdir(parents=True)
            wrong.write_bytes(b'wrong package')

            self.assertEqual(racing_sim_replay._comparison_archive(root, {}, None, digest), archive.resolve())
            archive.write_bytes(b'changed package')
            self.assertIsNone(racing_sim_replay._comparison_archive(root, {}, None, digest))

    def test_weather_tape_keeps_an_official_wet_tick_between_damp_frames(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            match = str(uuid4())
            files = {kind: root/kind for kind in ('events', 'frames')}
            damp = dict(track_wetness=.499972, rain_intensity=0., air_temp_c=24., track_temp_c=26.,
                        condition='damp')
            wet = {**damp, 'track_wetness':.50, 'rain_intensity':.50, 'condition':'wet'}
            record = {'match_id':match, 'track':'parkland', 'weather':'variable', 'elapsed_s':.08}
            legacy = racing_ghost_tasks.weather_path(root, match)
            legacy.parent.mkdir(parents=True)
            legacy.write_text('{"rows": []}')
            events = [dict(phase='race', kind='lights_out', tick=60),
                      dict(phase='race', kind='weather_change', tick=63, payload=wet),
                      dict(phase='race', kind='weather_change', tick=64, payload=damp)]
            frames = [dict(phase='race', tick=tick, weather=damp) for tick in (60, 62, 65)]
            for kind, rows in (('events',events), ('frames',frames)):
                files[kind].write_text(''.join(json.dumps(row)+'\n' for row in rows))
            sources = {kind:{'sha256':public_match_data.sha(path)} for kind,path in files.items()}
            racing_ghost_tasks.retain_weather(root, record, files, sources)
            tape = json.loads(racing_ghost_tasks.weather_path(root, match).read_text())
            self.assertEqual(tape['weather_event_ticks'], [3,4])
            self.assertEqual([(row[0],row[-1]) for row in tape['rows']],
                             [(0,'damp'),(2,'damp'),(3,'wet'),(4,'damp'),(5,'damp')])
            self.assertEqual(tape['event_sha256'], sources['events']['sha256'])
            self.assertEqual(legacy.read_text(), '{"rows": []}')

    def test_failed_proposal_preview_is_paired_with_its_own_weather_and_parent(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            match = self.capture(root, 420., 1)
            self.capture(root, 410., 2)
            weather = racing_ghost_tasks.weather_path(root, match)
            weather.parent.mkdir(parents=True, exist_ok=True)
            weather.write_text(json.dumps({'match_id':match, 'track':'parkland', 'profile':'dry',
                'official_finish_s':420., 'columns':['tick', *racing_ghost_tasks.WEATHER_COLUMNS],
                'rows':[[0, 0., 0., 20., 30., 'dry']]}))
            proposal = {'strategy':{'name':'corner-proposal'}, 'code':'candidate'}
            review = {'bundle_sha256':'candidate-hash', 'baseline_sha256':'stable-hash',
                      'regression_baseline_sha256':'paired-hash', 'draft_id':'proposal-id',
                      'scope':'parkland:dry', 'match_id':match, 'ok':False,
                      'status':'target_untested', 'reason':'No controls changed.'}
            stable = {'archive':'stable.zip', 'bundle_sha256':'stable-hash'}
            paired = {'archive':'paired.zip', 'bundle_sha256':'paired-hash'}
            self.assertFalse(racing_proposal_replay.remember(root, proposal, review, stable))
            self.assertTrue(racing_proposal_replay.remember(root, proposal, review, stable, paired))
            with patch.object(racing_proposal_replay, '_capture', return_value={'track':'parkland'}) as capture:
                replay = racing_proposal_replay.prepare(root)
                self.assertEqual(replay, racing_proposal_replay.prepare(root))
                capture.assert_called_once()
            _, snapshot, winner, scenario = capture.call_args.args
            self.assertEqual(snapshot['parent'], paired)
            self.assertFalse(snapshot['verdict']['ok'])
            self.assertEqual(winner['record']['match_id'], match)
            self.assertEqual(scenario['weather_file'], str(weather.resolve()))

    def test_missing_latest_proposal_evidence_leaves_saved_preview_playable(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            proposal = root/'training/racing-pace-trials/proposal'
            training._save(proposal/'latest.json', {'name':'latest proposal', 'match_id':str(uuid4()),
                                                    'scope':'parkland:dry'})
            saved = {'proposal':{'name':'previous proposal', 'id':'saved-draft', 'verdict':{'ok':False}},
                     'candidate':{'samples':[[0., 1., 2.], [1., 2., 3.]]}}
            training._save(proposal/'preview.json', {'key':['saved-draft'], 'replay':saved})

            result = racing_proposal_replay.prepare(root)

            self.assertEqual(result, {**saved, 'saved_preview':{'requested_name':'latest proposal'}})
            self.assertEqual(json.loads((proposal/'preview.json').read_text())['replay'], saved)

    def test_proposal_can_use_verified_weather_without_a_winner_finish(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            match = str(uuid4())
            tape = dict(track='parkland', match_id=match, profile='dry', official_finish_s=None,
                        columns=['tick', *racing_ghost_tasks.WEATHER_COLUMNS], rows=[[0, 0., 0., 20., 30., 'dry']])
            training._save(racing_proposal_replay._weather_path(root, match), tape)
            folder = root/'training/racing-pace-trials/proposal'
            training._save(folder/'latest.json', {'name':'proposal', 'match_id':match, 'scope':'parkland:dry',
                'draft_id':'draft', 'at':'2026-11-28T00:00:00Z', 'bundle_sha256':'proposal-hash',
                'parent':{'bundle_sha256':'baseline-hash'}})
            with patch.object(racing_proposal_replay, '_capture', return_value={'track':'parkland'}) as capture:
                self.assertEqual(racing_proposal_replay.prepare(root), {'track':'parkland'})
                self.assertEqual(racing_proposal_replay.prepare(root), {'track':'parkland'})
            capture.assert_called_once()
            self.assertIsNone(capture.call_args.args[2])
            self.assertEqual(capture.call_args.args[3]['profile'], 'dry')

    def test_sim_replay_selects_the_race_instead_of_the_latest_track(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            match = self.capture(root, 420., 1)
            other = str(uuid4())
            saved = root/'training/racing-pace-trials'
            (saved/'match-replays').mkdir()
            (saved/'latest-sim-replay.json').write_text(json.dumps({
                'track':'Highland', 'source_match_id':other,
            }))
            with self.assertRaises(FileNotFoundError):
                racing_sim_replay.read(root, match_id=match)
            (saved/'match-replays'/f'{match}.json').write_text(json.dumps({
                'track':'Parkland', 'source_match_id':match, 'winner_flag_s':420.,
            }))
            replay = racing_sim_replay.read(root, match_id=match)
            self.assertEqual(replay['ghost']['match_id'], match)
            self.assertEqual(racing_sim_replay.read(root, match_id=other)['source_match_id'], other)
            self.assertEqual(racing_sim_replay.read(root)['track'], 'Highland')

    def test_latest_race_and_fastest_ghost_are_independent(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            first = self.capture(root, 420., 1)
            tied = self.capture(root, 420., 2)
            slow = self.capture(root, 425., 3)
            self.assertEqual(ghosts.replay(root, 'latest')['record']['match_id'], slow)
            self.assertEqual(ghosts.catalog(root)['best'][0]['match_id'], first)
            self.assertEqual(ghosts.replay(root, tied)['ghost']['result']['elapsed_s'], 420.)
            faster = self.capture(root, 419., 4)
            shorter = self.capture(root, 330., 5, laps=3)
            wet = self.capture(root, 415., 6, weather='wet')
            public = self.capture(root, 418., 7, owned=False)

            catalog = ghosts.catalog(root)
            self.assertEqual(catalog['matches_checked'], 7)
            self.assertEqual(catalog['latest']['match_id'], wet)
            self.assertEqual({r['match_id'] for r in catalog['best']}, {shorter, wet, public})
            self.assertEqual(ghosts.replay(root, faster)['ghost']['result']['elapsed_s'], 419.)
            focus = {'public_analysis':{'weather_by_phase':{'race':{
                'start':'dry', 'end':'dry', 'observed_conditions':['dry']}}}}
            benchmark = ghosts.pace_benchmark(root, focus, {'track':'parkland', 'finish_target':{'laps':4}})
            self.assertEqual(benchmark['match_id'], public)
            self.assertEqual(benchmark['finish_target']['bounds_s'], [413., 423.])

    def test_weather_profiles_keep_transitions_separate(self):
        for start, end, bands, peak, expected in (
            ('dry', 'wet', ['dry', 'damp', 'wet'], .72, 'wetting'),
            ('wet', 'damp', ['wet', 'damp'], 1., 'drying'),
            ('wet', 'wet', ['wet', 'damp'], 1., 'variable'),
            ('wet', 'wet', ['wet'], .98, 'saturated'),
            ('wet', 'wet', ['wet'], .80, 'wet'),
            ('unknown', 'dry', ['unknown', 'dry'], 0., None),
        ):
            with self.subTest(expected=expected):
                phase = dict(start=start, end=end, observed_conditions=bands, peak_wetness=peak)
                self.assertEqual(ghosts.weather_profile({'weather_by_phase':{'race':phase}}), expected)

    def test_collection_retries_an_older_result_after_a_newer_ghost_is_saved(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            newest = self.capture(root, 420., 2)
            missed = str(uuid4())
            matches = [
                {'id':newest, 'created_at':'2026-11-02T00:00:00Z', 'status':'succeeded', '_seat':0},
                {'id':missed, 'created_at':'2026-11-01T00:00:00Z', 'status':'succeeded', '_seat':1},
            ]
            with patch('coach.racing_match_data.read', return_value={'status':'preparing'}) as read:
                ghosts.collect_new_results(None, root, matches)
            read.assert_called_once_with(None, {'match_id':missed, 'status':'succeeded', 'seat':1,
                                                'created_at':'2026-11-01T00:00:00+00:00'}, background=True)

    def capture(self, root, elapsed, day, *, laps=4, weather='dry', owned=True):
        mid = str(uuid4())
        with TemporaryDirectory(dir=root) as directory:
            source = Path(directory)
            event = {'phase':'race', 'time':100., 'kind':'lights_out'}
            frames = [
                {'phase':'race', 'time':stamp, 'tick':tick,
                 'cars':[{'seat':0, 'x':0., 'y':0., 's':0., 'speed_mps':20., 'lap':lap}]}
                for stamp, tick, lap in [(100., 0, 0), (100. + elapsed, 60*int(elapsed), laps)]
            ]
            files = {}
            for kind, rows in [('events', [event]), ('frames', frames)]:
                path = source/f'{kind}.download'
                path.write_text(''.join(json.dumps(r)+'\n' for r in rows))
                files[kind] = {'bytes':path.stat().st_size, 'sha256':public_match_data.sha(path)}
            summary = {'status':'verified', 'game':'racing', 'match_id':mid, 'track':{'id':'parkland'},
                       'created_at':f'2026-11-{day:02d}T00:00:00Z', 'winner_seat':0, 'winner_name':'Winner',
                       'weather_by_phase':{'race':{'start':weather, 'end':weather,
                                                    'observed_conditions':[weather], 'peak_wetness':.75 if weather=='wet' else 0}},
                       'field_results':{'0':{'completed_laps':laps, 'control_line_crossing_s':elapsed,
                                              'classified':True, 'final_position':1, 'finish_event_position':1,
                                              'race_status':'finished'}},
                       'race_control_line_segments_by_seat':{}, 'source_files':files}
            path = source/'seat0.summary.json'
            path.write_text(json.dumps(summary))
            ghosts.capture(root, path, owned=owned)
        return mid
