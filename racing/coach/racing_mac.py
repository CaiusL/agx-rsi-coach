"""One-change, replay-seeded Mac CPU screening for the racing release path."""

import ast
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from coach import racing_coverage, racing_driver, racing_incident, racing_pace, racing_profiles, racing_reference, racing_resources, racing_sector_screen, racing_trial_evidence, training
from coach.config import ROOT

SIM = ROOT / 'racing/agx_racing_gpusim'
RUNNER = Path(__file__).with_name('racing_mac_runner.py')


def _driver_parts(code):
    tree = ast.parse(code)
    driver = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Driver')
    methods = {node.name: ast.dump(node) for node in driver.body if isinstance(node, ast.FunctionDef)}
    driver.body = [node for node in driver.body if not isinstance(node, ast.FunctionDef)]
    return ast.dump(tree), methods


def changes(candidate, baseline):
    before, after = baseline['strategy'], candidate['strategy']
    fields = set(before) | set(after)
    result = [key for key in sorted(fields - {'name', 'thesis', 'map_profiles'}) if before.get(key) != after.get(key)]
    profiles = before.get('map_profiles') or {}
    updated = after.get('map_profiles') or {}
    for track in sorted(profiles.keys() | updated.keys()):
        old, new = profiles.get(track, {}), updated.get(track, {})
        result.extend(f'{track}.{key}' for key in sorted(old.keys() | new.keys()) if old.get(key) != new.get(key))
    wrapper_a, driver_a = racing_driver.unpack(baseline['code'])
    wrapper_b, driver_b = racing_driver.unpack(candidate['code'])
    if ast.dump(ast.parse(wrapper_a)) != ast.dump(ast.parse(wrapper_b)):
        result.append('dispatcher')
    old, old_methods = _driver_parts(driver_a)
    new, new_methods = _driver_parts(driver_b)
    if old != new:
        result.append('driver module')
    result.extend('Driver.' + name for name in sorted(old_methods.keys() | new_methods.keys())
                  if old_methods.get(name) != new_methods.get(name))
    old, new = racing_profiles.profiles(baseline['code']), racing_profiles.profiles(candidate['code'])
    result.extend(f'{track}.line profile' for track in sorted(old.keys() | new.keys()) if old.get(track) != new.get(track))
    return result


def scope_driver(candidate, baseline, focus, *, shared_race_rule=False, circuit_only=False, distance_track=None):
    """Keep the old method outside the observed circuit, weather band and race phase."""
    scope = racing_reference.context(focus)
    if not scope and not distance_track:
        return candidate['code']
    units = changes(candidate, baseline)
    if len(units) != 1 or not units[0].startswith('Driver.'):
        return candidate['code']
    name = units[0].split('.', 1)[1]
    if name == '__init__':
        return candidate['code']
    _, before = racing_driver.unpack(baseline['code'])
    wrapper, after = racing_driver.unpack(candidate['code'])
    original, updated = racing_driver.methods(before)[name], racing_driver.methods(after)[name]
    inputs = [arg.arg for arg in updated.args.posonlyargs + updated.args.args]
    obs = 'observation' if 'observation' in inputs else "(getattr(self, 'o', None) or {})"
    race = f"{obs}.get('phase') == 'race'"
    if distance_track:
        if distance_track not in racing_coverage.TRACKS:
            raise ValueError('Unknown target circuit for full-distance trial')
        grid = json.loads((ROOT/f'racing/assets/grid/{distance_track}.json').read_text())
        length = float(grid['observation']['track_length_m'])
        condition = f"abs(self.length - {length!r}) <= .1 and {race}"
    elif shared_race_rule and not circuit_only:
        condition = race
    else:
        length = float(focus['public_analysis']['track']['length_m'])
        condition = f"abs(self.length - {length!r}) <= .1 and {race}"
        if not circuit_only:
            incident = racing_incident.incident_spec(focus['public_analysis']) or {}
            regime = incident.get('target_regime', scope.split(':', 1)[1])
            wet = f"({obs}.get('weather') or {{}}).get('track_wetness', -1)"
            weather = {'wet': f'{wet} >= .5', 'damp': f'.05 < {wet} < .5', 'dry': f'0 <= {wet} <= .05'}
            condition += f" and {weather[regime]}"
    guard = ast.parse(condition,mode='eval').body
    updated.body = [ast.If(test=guard, body=updated.body, orelse=original.body)]
    scoped = racing_driver.replace_method(before, name, ast.unparse(ast.fix_missing_locations(updated)))
    return racing_driver.snapshot(wrapper, scoped, racing_profiles.profiles(candidate['code']),base=candidate['code'])


def _fingerprint(scope):
    track = scope.split(':', 1)[0]
    paths = (Path(__file__), RUNNER, Path(racing_incident.__file__), Path(racing_pace.__file__),
             Path(racing_sector_screen.__file__), racing_sector_screen.PROBE,
             Path(__file__).with_name('racing_pit_witness.py'), Path(__file__).with_name('racing_pit_witness_runner.py'),
             Path(__file__).with_name('racing_ghost_tasks.py'),
             Path(__file__).with_name('racing_field_gate.py'),
             SIM/'sim/ref/model.py', SIM/'sim/ref/track.py',
             SIM/'sim/ref/race_rules.py', SIM/'sim/registry.json', SIM/f'tracks_public/{track}.json',
             SIM/f'docs/kit_20261113/racing-{track}.mapdata.json')
    return hashlib.sha256(b''.join(path.read_bytes() for path in paths) + racing_coverage.fingerprint().encode()).hexdigest()


def _asset_changes(blob, baseline, change):
    """Prevent regenerated assets from silently adding a second change."""
    with zipfile.ZipFile(blob) as before, zipfile.ZipFile(baseline) as after:
        files = set(before.namelist()) | set(after.namelist())
        allowed = {'strategy.py'}
        if change == 'dispatcher':
            allowed.add('agent.py')
        elif change.startswith('Driver.') or change == 'driver module':
            allowed.add('formula_driver.py')
        elif change.endswith('.line profile'):
            allowed.add('weights/' + change.split('.', 1)[0] + '/plan.npz')
        else:
            allowed.add('design.json')
        return [name for name in sorted(files - allowed)
                if name not in before.namelist() or name not in after.namelist()
                or before.read(name) != after.read(name)]


def _control_replay_passed(result):
    """A different circuit can supply safety evidence without target improvement."""
    if result.get('full_incident'):
        return result['ok']  # Keep the complete-incident verdict authoritative.
    if not result['ok'] and (result['status'], result['reason']) != (
            'inconclusive', 'No improvement beyond replay error on a supported target window.'):
        return False
    controls = [row for row in result.get('windows', []) if row['supported']]
    return any(row['kind'] == 'clean_control' for row in controls) and all(
        not row['new_incident'] and row['progress_signal'] >= 0 and row['clearance_signal'] >= 0
        for row in controls)


def _edit_key(candidate, change):
    """Ignore draft names, whitespace and method documentation."""
    name = change.removeprefix('Driver.')
    method = racing_driver.methods(racing_driver.unpack(candidate['code'])[1])[name]
    if ast.get_docstring(method) is not None:
        method.body.pop(0)
    return hashlib.sha256(ast.dump(method).encode()).hexdigest()


def _failed_edit_paths(info):
    root = training.STORE/'racing-mac'/'failed-edits'
    parent = info.get('change_parent_sha256') or info['baseline_sha256']
    identity = [parent, info['edit_key'], info['evaluator']]
    keys = (identity, identity + [info['test_target'], info['trace_sha256']])
    return tuple(root/(hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()+'.json')
                 for key in keys)


def _traffic_objective(candidate, ghost_task=None):
    experiment = candidate.get('experiment') or {}
    return bool(experiment.get('traffic_assignment') is not None and not ghost_task)


def assess(state, candidate, baseline, focus, *, diagnose=False, change_parent=None, distance_target=None,
           test_target=None, pace_only=False, ghost_task=None):
    """Run the two frozen packages on the same recorded windows."""
    from coach import loop
    from coach.bundle import build

    scope = racing_reference.context(focus)
    info = {'scope': scope, 'match_id': focus.get('match_id'), 'draft_id': loop.draft_id(candidate),
            'baseline_id': baseline.get('id'), 'status': 'unavailable', 'ok': False}
    assignment = (candidate.get('experiment') or {}).get('traffic_assignment')
    if assignment is not None:
        info['traffic_assignment'] = assignment
    if not scope or not baseline.get('archive'):
        return {**info, 'reason': 'Waiting for a verified circuit, weather and archived baseline.'}
    try:
        parent = change_parent or baseline
        units = [] if diagnose else changes(candidate, parent)
        if not diagnose and (len(units) != 1 or units[0] in ('dispatcher', 'driver module', 'Driver.__init__')):
            return {**info, 'status': 'scope_hold', 'changes': units,
                    'reason': 'The draft needs one independently testable lever relative to the stable baseline.'}
        if distance_target:
            if units and not units[0].startswith('Driver.'):
                return {**info, 'status':'scope_hold', 'changes':units,
                        'reason':'Use one circuit-scoped driver method for a different-track distance target.'}
            info['distance_target'] = {k:distance_target[k] for k in ('track','profile')}
        if test_target is not None:
            if diagnose or distance_target or not units[0].startswith('Driver.'):
                raise ValueError('An exact sector test requires one driver change on the replay circuit.')
            test_target = racing_sector_screen.validate(test_target, focus['public_analysis']['track']['length_m'])
            info['test_target'] = test_target
        if ghost_task:
            from coach import racing_ghost_tasks
            if ((test_target, ghost_task['parent_sha256'], f"Driver.{ghost_task['method']}") !=
                    (ghost_task['test_target'], parent['bundle_sha256'], units[0])
                    or ghost_task['track'] != scope.split(':')[0]
                    or ghost_task['evaluator'] != racing_coverage.fingerprint()
                    or ghost_task['id'] != racing_ghost_tasks._task_key(ghost_task)):
                raise ValueError('The draft no longer matches the assigned winner-ghost task.')
            info['ghost_task_id'] = ghost_task['id']
        info['change'] = 'baseline diagnosis' if diagnose else units[0]
        if not diagnose and units[0] in candidate['strategy']:
            key = units[0]
            info['setup_change'] = {key:{'before':parent['strategy'].get(key),'after':candidate['strategy'][key]}}
        observed, played = racing_reference.comparison(state, focus, {}, winner=False)
        if not played.get('archive'):
            return {**info, 'reason': 'The observed car design could not be bound to its played archive.'}
        trace = observed.get('training') or {}
        if (trace.get('status') != 'verified' or trace.get('match_id') != focus.get('match_id')
                or trace.get('seat') != focus.get('seat')):
            return {**info, 'reason': 'Waiting for the verified own-seat replay.'}
        raw, _ = training.paths('racing', trace['match_id'], trace['seat'])
        stat = raw.stat()
        if (stat.st_size, stat.st_mtime_ns) != (trace['file_size'], trace['file_mtime_ns']):
            return {**info, 'reason': 'The verified replay changed.'}
        archived = Path(baseline['archive']).read_bytes()
        if hashlib.sha256(archived).hexdigest() != baseline['bundle_sha256']:
            return {**info, 'reason': 'The stable baseline archive changed.'}
        blob = archived if diagnose else build('racing', candidate['strategy'], candidate['code'])
        parent_blob = archived
        if change_parent:
            parent_blob = Path(parent['archive']).read_bytes()
            if hashlib.sha256(parent_blob).hexdigest() != parent['bundle_sha256']:
                return {**info,'reason':'The development parent archive changed.'}
            info['change_parent_sha256'] = parent['bundle_sha256']
        if not diagnose and (extra := _asset_changes(io.BytesIO(blob), io.BytesIO(parent_blob), units[0])):
            return {**info, 'status': 'scope_hold', 'changes': units + extra,
                    'reason': 'The bundle changes files outside the selected lever.'}
        traffic_objective = bool(test_target and _traffic_objective(candidate, ghost_task) and not distance_target)
        if not diagnose and assignment is None:
            from coach import racing_traffic_release
            if racing_traffic_release.traffic_change(parent_blob, blob):
                from coach.racing_cycle import traffic_assignment
                assignment = traffic_assignment(focus, test_target) or {'primary': None, 'holdout': None, 'missing_holdout': True}
        replay_control = parent if (distance_target or test_target) and not diagnose else baseline
        if (distance_target or test_target) and not diagnose:
            info['regression_baseline_sha256'] = replay_control['bundle_sha256']
        info.update(bundle_sha256=hashlib.sha256(blob).hexdigest(), trace_sha256=trace['sha256'],
                    evaluator=_fingerprint(scope), baseline_sha256=baseline['bundle_sha256'])
        if test_target:
            info['edit_key'] = _edit_key(candidate, units[0])
            unsafe_edit, target_failure = _failed_edit_paths(info)
            for previous in (unsafe_edit, target_failure):
                if previous.is_file():
                    prior = json.loads(previous.read_text())
                    return {**info,'status':'repeated_failed_edit',
                            'reason':'Skipped a measured failed edit against this parent. '+prior['reason']}
        public = focus['public_analysis']
        winner_flag = racing_pace.winner_flag(focus)
        if winner_flag:
            info['winner_flag'] = winner_flag
        incident = racing_incident.incident_spec(public)
        if pace_only and incident and not racing_reference._damage_retirement(focus):
            info['recorded_contact_advisory'] = {'tick': incident['tick'], 'reason': incident['reason']}
            incident = None
        info['target_regime'] = (incident or {}).get('target_regime', scope.split(':', 1)[1])
        key = hashlib.sha256(json.dumps([info, incident], sort_keys=True).encode()).hexdigest()
        report_path = training.STORE/'racing-mac'/f'{key}.json'
        # Field inputs can be backfilled or replaced independently of the
        # target trace. Re-resolve and verify both matches for every field run.
        if report_path.is_file() and assignment is None:
            return json.loads(report_path.read_text())
        public = focus['public_analysis']
        damage = [row for row in (public.get('our_result') or {}).get('retirements', [])
                  if row.get('phase') == 'race' and row.get('reason') == 'damage']
        windows = [row for row in public.get('retirement_windows', [])
                   if row.get('phase') == 'race' and row.get('reported_reason') == 'damage']
        failure = next((row['tick'] for row in reversed(damage + windows)
                        if type(row.get('tick')) is int and row['tick'] > 0), None)
        if (damage or windows) and failure is None:
            return {**info, 'reason': 'Waiting for the tick of the reported race damage.'}
        with tempfile.TemporaryDirectory(prefix='racing-mac-screen-') as folder:
            package = Path(folder)/'candidate.zip'
            package.write_bytes(blob)
            # A stop-cancellation claim must reach the actual pit_request, not merely
            # alter an approach speed after the request has already been made.
            from coach import racing_pit_witness
            if not diagnose and racing_pit_witness.cancellation(candidate):
                witness = racing_pit_witness.anchor(focus, raw)
                info['pit_witness'] = witness
                info['pit_parent_sha256'] = hashlib.sha256(parent_blob).hexdigest()
                if witness.get('status') != 'verified':
                    return {**info, 'status': witness['status'], 'reason': 'Official pit-entry/request evidence is unavailable.'}
                if units != ['Driver.pit']:
                    return {**info, 'status': 'wrong_pit_lever', 'reason': 'Stop cancellation must change Driver.pit, which controls pit_request; the recorded request is on a different semantic lever.'}
                if test_target and not racing_pit_witness.target_contains(test_target, witness):
                    return {**info, 'status': 'wrong_pit_target', 'reason': 'The proposed sector, zero-based lap or wetness excludes the recorded pit-request witness.'}
                preflight = racing_pit_witness.preflight(Path(parent['archive']), package, raw, witness)
                info['pit_preflight'] = preflight
                if not preflight['ok']:
                    return {**info, 'status': preflight['status'], 'reason': preflight['reason']}
            with racing_coverage.sim_slot():
                process = subprocess.run([
                    '/usr/bin/nice', '-n','10',sys.executable, '-I', str(RUNNER), str(SIM/'sim/ref'), scope, str(raw),
                    str(played['archive']), str(replay_control['archive']), str(package), str(failure or 0),
                    json.dumps(incident), json.dumps(test_target),
                ], capture_output=True, text=True, timeout=360 if incident else 120, cwd=folder,
                   env=racing_resources.environment())
            if process.returncode:
                raise ValueError((process.stderr or process.stdout).strip().splitlines()[-1])
            result = {**info, **json.loads(process.stdout.splitlines()[-1])}
            unexplained = (result.get('full_incident') or {}).get('verdict') == 'unexplained_damage'
            if unexplained:
                result.update(ok=False, status='unexplained_damage',
                              reason='AGX reported damage without identifying its cause. This replay provides advisory evidence only.')
            if diagnose:
                result.update(ok=False, status='baseline_measured',
                              reason=result.get('incident_error') or
                              (result['reason'] if unexplained else 'Stable baseline replayed before planning.'))
            elif distance_target:
                if _control_replay_passed(result):
                    result.update(ok=True,status='screen_passed',distance_regression_ok=True,
                                  reason='Paired regression replay passed for the distance trial.')
                elif result['ok']:
                    result.update(ok=False,status='regression',reason='The distance trial regressed in the recorded control windows.')
            elif traffic_objective and not (failure or incident):
                if _control_replay_passed(result):
                    result.update(ok=True, status='screen_passed', objective='traffic_field',
                                  reason='Clean matched control; target gain must be established in the recorded traffic field.')
                else:
                    result.update(ok=False, status='regression', reason='The matched clean control did not pass.')
            elif test_target and (ghost_task or not (failure or incident)):
                if _control_replay_passed(result):
                    parent_zip, track = Path(parent['archive']), scope.split(':')[0]
                    if ghost_task:
                        sector = racing_ghost_tasks.screen(parent_zip, package, ghost_task, ghost_task['control'])
                        preflight = {'exercised':sector['exercised'], 'source':'recorded_ghost_weather'}
                        result.update(sector_screen=sector, **{k:sector[k] for k in ('ok', 'status', 'reason')})
                    else:
                        preflight = racing_sector_screen.preflight(parent_zip, package, track, test_target,
                                                               result.get('target_replay') or {})
                        if preflight['exercised']:
                            sector = racing_sector_screen.screen(parent_zip, package, track, test_target)
                            result.update(sector_screen=sector, **{k:sector[k] for k in ('ok', 'status', 'reason')})
                        else:
                            result.update(ok=False, status='target_untested',
                                          reason=f"Target untested. Zero changed controls in {preflight['eligible_calls']} matched Mac approach calls. Full races skipped.")
                    result['sector_preflight'] = preflight
                    result['objective'] = 'equal_distance_pace'
                elif result['ok']:
                    result.update(ok=False, status='regression',
                                  reason='The patch regressed in the recorded control windows.')
            if not diagnose and result['ok']:
                if assignment is not None:
                    from coach import racing_field_gate
                    field = racing_field_gate.screen(Path(parent['archive']), package, assignment,
                                                     target=test_target, setup=not units[0].startswith('Driver.'))
                    result['traffic_field'] = field
                    if not field['ok']:
                        result.update(ok=False, status=field['status'], reason=field['reason'])
            if not diagnose and result['ok']:
                coverage = racing_coverage.screen(package, Path(baseline['archive']), winner_flag=winner_flag)
                result['coverage'] = coverage
                if not coverage['ok']:
                    result.update(ok=False,status='coverage_failed',reason='Full-distance circuit/weather tests failed.')
        after = raw.stat()
        if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            return {**info, 'reason': 'The replay changed while the CPU test ran.'}
        training._save(report_path, result)
        if test_target:
            status = result['status']
            if status in ('sector_regression', 'coverage_failed'):
                training._save(unsafe_edit, {k:result[k] for k in ('status','reason','bundle_sha256')})
            elif status in ('target_untested', 'sector_not_improved') and (
                    (result.get('sector_preflight') or {}).get('eligible_calls') or result.get('sector_screen')):
                training._save(target_failure, {k:result[k] for k in ('status','reason','bundle_sha256')})
        return result
    except (OSError, ValueError, SyntaxError, KeyError, TypeError, IndexError, StopIteration, zipfile.BadZipFile,
            subprocess.SubprocessError) as exc:
        return {**info, 'reason': f'Mac CPU evidence unavailable: {exc}'[:380]}


def focus_for(state):
    return (state.get('B' if state.get('phase') == 'play_B' else 'A') or {}).get('last') or {}


def record_trial(state, draft):
    review = draft.get('racing_mac') or {}
    receipt = state.get('release_attempt') or {}
    version = (receipt.get('activation_response') or {}).get('version_id')
    if (review.get('ok') and version and receipt.get('draft_id') == draft.get('id')
            and receipt.get('bundle_sha256') == review.get('bundle_sha256')):
        state['racing_trial'] = {
            'draft_id': draft['id'], 'version_id': version, 'scope': review['scope'],
            'target_regime': review.get('target_regime', review['scope'].split(':')[1]),
            'bundle_sha256': review['bundle_sha256'], 'status': 'waiting_for_scope',
        }
        if review.get('objective') == 'lap_four_before_flag':
            state['racing_trial']['objective'] = 'lap_four_before_flag'
            return
        if review.get('ghost_task_id'):
            sector = review['sector_screen']
            state['racing_trial']['ghost_benchmark'] = {k:sector[k] for k in ('winner_match_id', 'winner_s', 'profile')}
        try:
            state['racing_trial']['exposure_spec'] = racing_trial_evidence.binding(draft)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # A missing target cannot invalidate a confirmed AGX publication.


def _awaiting_safe_exposure(state, focus):
    trial = state.get('racing_trial') or {}
    if trial.get('status') != 'waiting_for_scope':
        return False
    if trial.get('objective') == 'lap_four_before_flag':
        return True
    # A new damage retirement warrants an immediate repair even if the car
    # never reached the previous experiment. Exposure attribution stays open.
    return not (_same_trial_build(trial, focus) and racing_reference._damage_retirement(focus))


def _same_trial_build(trial, focus):
    trace = focus.get('training') or {}
    return (trace.get('status') == 'verified' and trace.get('match_id') == focus.get('match_id')
            and trace.get('seat') == focus.get('seat') and trace.get('source_hash') and trace.get('version_id')
            and (trace['source_hash'],trace['version_id']) == (trial.get('bundle_sha256'),trial.get('version_id')))


def independent_trial_research(state, focus):
    """A different verified circuit can use the live car for local tests."""
    trial = state.get('racing_trial') or {}
    track = racing_reference._track(focus)
    return bool(trial.get('status') == 'waiting_for_scope' and track
                and track != trial['scope'].split(':')[0] and _same_trial_build(trial, focus))


def wait_reason(state, focus, staged=None):
    if not state.get('racing_baselines_initialized'):
        return None
    trial = state.get('racing_trial') or {}
    independent = independent_trial_research(state, focus)
    if _awaiting_safe_exposure(state, focus) and not independent:
        return f"Waiting for the released experiment to run in {trial['scope']}."
    if not racing_reference.context(focus):
        return 'Waiting for verified circuit and weather evidence.'
    from coach.racing_cycle import crossover_damage_cases, research_focus, uncalibrated, verified_replay
    target = research_focus(state,focus)
    damage = crossover_damage_cases(state, focus)
    if damage and (target is focus or not any(verified_replay(row['match_id']) for row in damage)):
        return 'Waiting for the Crossover damage replays and verified traffic control.'
    if uncalibrated(state,target):
        return 'Waiting for a replay that reproduces the recorded damage with the current simulator.'
    if racing_reference.pace_held(state, target) and not independent:
        return 'Pace research waits for damage-free full-distance results on Crossover and wet Highland.'
    if (staged and staged.get('racing_mac') and staged.get('id') != staged.get('uploaded_id')
            and not release_issue(state, staged, focus)):
        return 'One Mac-screened candidate is selected. Keep it until its scheduled release.'
    return None


def observe_trial(state, focus):
    trial = state.get('racing_trial') or {}
    trace = focus.get('training') or {}
    if (trial.get('status') != 'waiting_for_scope' or focus.get('status') != 'succeeded'
            or racing_reference._track(focus) != trial['scope'].split(':')[0]
            or not trace.get('sha256') or trace.get('status') != 'verified' or trace.get('match_id') != focus.get('match_id')
            or trace.get('seat') != focus.get('seat')
            or (trace.get('version_id'), trace.get('source_hash')) != (trial['version_id'], trial['bundle_sha256'])):
        return False
    facts = focus['public_analysis']['our_result']
    if facts.get('race_status') not in ('finished', 'retired', 'running'):
        return False
    if trial.get('objective') == 'lap_four_before_flag':
        if facts.get('wet_race') is not True:
            return False
        trial.update(status='observed', match_id=focus['match_id'], winner_flag=racing_pace.winner_flag(focus),
                     position=facts.get('final_position'), laps=facts.get('completed_laps'),
                     race_status=facts.get('race_status'), incidents=facts.get('incidents'),
                     retirements=facts.get('retirements') or [])
        return True
    last = trial.get('exposure') or {}
    if (last.get('match_id'), last.get('trace_sha256')) == (focus['match_id'], trace['sha256']):
        return False
    spec = trial.get('exposure_spec')
    try:
        if not spec:
            draft = state.get('draft') or {}
            if draft.get('id') != trial.get('draft_id'):
                return False
            spec = racing_trial_evidence.binding(draft)
        if not spec:
            return False
        result = racing_trial_evidence.audit(trial, focus, spec)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, zipfile.BadZipFile):
        return False
    trial['exposure_spec'] = spec
    trial['exposure'] = {**result, 'match_id':focus['match_id'], 'trace_sha256':trace['sha256']}
    if not result.get('witness'):
        return True  # Persist the verified miss while keeping the trial open.
    trial.update(status='observed', match_id=focus['match_id'], laps=facts.get('completed_laps'),
                 race_status=facts.get('race_status'), incidents=facts.get('incidents'),
                 retirements=facts.get('retirements') or [])
    return True


def release_issue(state, draft, focus):
    """Enforce the tested selection at the publisher, including on restart."""
    if draft.get('uploaded_id') and draft.get('uploaded_id') == draft.get('id'):
        return None
    if _awaiting_safe_exposure(state, focus):
        return 'Keep the released experiment until an official result exercises its circuit and weather.'
    from coach.racing_cycle import crossover_damage_cases, research_focus, preserves_latest, uncalibrated
    played = draft.get('racing_played_parent')
    if played:
        _, exact_base, binding = racing_reference.played_parent(state, focus)
        if binding != played:
            return 'Revalidate the draft against the exact AGX version in the latest official result.'
    damage = crossover_damage_cases(state, focus)
    target = research_focus(state, focus)
    if uncalibrated(state,target):
        return 'The recorded incident requires a reproducible baseline before release.'
    if target.get('match_id') != focus.get('match_id'):
        if not preserves_latest(draft, focus):
            return 'The historical incident candidate needs a matching control replay of the latest official race.'
        focus = target
    scope = racing_reference.context(focus)
    if not scope:
        return 'Waiting for verified circuit and weather evidence before the next Racing experiment.'
    if racing_reference.pace_held(state, focus):
        return 'Pace candidates wait while Crossover and wet Highland completion is unresolved.'
    review = draft.get('racing_mac') or {}
    benchmark = racing_reference.benchmark_for(state, focus)
    baseline = exact_base if played else (benchmark or {}).get('baseline') or {}
    files = draft.get('release_files') or {}
    if (not review.get('ok') or review.get('draft_id') != draft.get('id')
            or review.get('scope') != scope or review.get('match_id') != focus.get('match_id')
            or not baseline or review.get('baseline_id') != baseline.get('id')
            or review.get('baseline_sha256') != baseline.get('bundle_sha256')
            or not files.get('bundle_sha256') or review.get('bundle_sha256') != files['bundle_sha256']):
        return 'The exact draft needs a passing one-change Mac CPU test against the current circuit/weather baseline.'
    if test_target := (draft.get('experiment') or {}).get('test_target'):
        traffic_target = (review.get('objective') == 'traffic_field' and _traffic_objective(draft, (draft.get('experiment') or {}).get('ghost_task_id')))
        if traffic_target and (review.get('traffic_field') or {}).get('test_target') != test_target:
            return 'The recorded traffic witness must match the assigned lap, sector and wetness.'
        sector = review.get('sector_screen') or {}
        if not traffic_target and (sector.get('test_target') != test_target or not sector.get('ok') or not sector.get('exercised')
                or not (review.get('sector_preflight') or {}).get('exercised')
                or sector.get('bundle_sha256') != review['bundle_sha256']
                or sector.get('baseline_sha256') != (review.get('change_parent_sha256') or review['baseline_sha256'])):
            return 'The exact sector, lap and wetness need a passing test with changed driving controls.'
        if task_id := draft['experiment'].get('ghost_task_id'):
            finish = sector.get('recorded_finish') or {}
            if (task_id != sector.get('task_id') or task_id != review.get('ghost_task_id')
                    or sector.get('control') != draft['experiment'].get('ghost_control')
                    or not finish.get('clean') or finish.get('completed_laps') != 4):
                return 'The exact winner-ghost task needs a clean recorded-weather finish.'
    assignment = (draft.get('experiment') or {}).get('traffic_assignment')
    if assignment is not None:
        from coach import racing_field_gate
        try:
            if not racing_field_gate.release_valid(
                    review.get('traffic_field') or {}, assignment, review['bundle_sha256'],
                    review.get('change_parent_sha256') or review['baseline_sha256']):
                return 'The exact candidate needs a current paired traffic field and independent holdout.'
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            return 'The verified traffic field or its evidence changed. Recheck the candidate.'
    if damage:
        paired = review.get('crossover_damage') or {}
        if (not paired.get('ok') or paired.get('match_ids') != [r['match_id'] for r in damage]
                or paired.get('baseline_sha256') != damage[0]['bundle_sha256']
                or paired.get('bundle_sha256') != review['bundle_sha256']):
            return 'The exact draft needs the pending Crossover damage replays screened against the live package.'
    if played or test_target or (state.get('session') or {}).get('continuous_work'):
        coverage = review.get('coverage') or {}
        if (not coverage.get('ok') or coverage.get('failures')
                or coverage.get('cases') != len(racing_coverage.TRACKS)*len(racing_coverage.PROFILES)
                or coverage.get('bundle_sha256') != review['bundle_sha256'] or coverage.get('baseline_sha256') != baseline['bundle_sha256']):
            return 'The release needs a complete full-distance track and weather screen for these exact packages.'
    try:
        if review.get('evaluator') != _fingerprint(scope):
            return 'The Mac CPU evaluator changed. Recheck the saved candidate.'
    except OSError:
        return 'The Mac CPU simulator or public circuit data are unavailable.'
    return None
