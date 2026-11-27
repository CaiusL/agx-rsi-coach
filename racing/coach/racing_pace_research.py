"""Run a bounded winner-ghost trial from the verified local research build."""

import fcntl
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import ZipFile

from coach import bundle, public_match_data, racing_coverage, racing_distance_edit, racing_ghost_tasks
from coach import racing_mac, racing_sim_replay, racing_winner_ghosts, training
from coach.omlx import OmlxError, OmlxTransportError


def _clean(row):
    return row['end'] == 'finished' and row['completed_laps'] == 4 and row['clean']


def _load(store):
    root = Path(store)/'training'/'racing-pace-trials'/'within-30'
    progress = json.loads((root/'progress.json').read_text())
    head = progress['verified_research_candidate']
    archived = json.loads(Path(head['proof']['all-winners']).read_text())
    report = racing_sim_replay.current_comparison(store)
    if (report['bundle_sha256'] != archived['bundle_sha256'] or archived['bundle_sha256'] != head['bundle_sha256']
            or public_match_data.sha(Path(head['package'])) != head['bundle_sha256']
            or len({case['match_id'] for case in archived['cases']}) != 23
            or archived['clean_finishes'] != 23
            or len(archived['cases']) != 23):
        raise ValueError('The verified local build and its archived cases must agree.')
    queue = [case for case in report['cases'] if case['sim']['gap_s'] > report['target_gap_s']]
    queue.sort(key=lambda row: row['sim']['gap_s'])
    return root, head, archived, report, queue


def plan(store):
    _, head, archived, report, queue = _load(store)
    return {'bundle_sha256':head['bundle_sha256'], 'target_gap_s':report['target_gap_s'],
            'replay_evaluator':archived['evaluator'], 'current_evaluator':racing_coverage.fingerprint(),
            'cases':[{'track':row['track'], 'profile':row['weather'], 'match_id':row['winner']['match_id'],
                      'gap_s':row['sim']['gap_s']} for row in queue]}


def _scenario(case):
    return {key:case[key] for key in ('track', 'profile', 'weather_file', 'weather_sha256', 'winner_s')}


def _find_task(store, parent, archived, queue, state, tolerance):
    from coach.racing_distance_runner import Track
    cases = {row['match_id']:row for row in archived['cases']}
    skipped = []
    for row in queue:
        match = row['winner']['match_id']
        case = cases[match]
        scenario = {**_scenario(case), 'winner_match_id':match,
                    'ghost':racing_winner_ghosts.replay(store, match)['ghost']}
        baseline = racing_ghost_tasks._baseline(parent, scenario, store=store)
        status, task = racing_ghost_tasks.select_scenario(
            state, parent, scenario, Track(case['track']).L, match, baseline=baseline, tolerance=tolerance)
        if task:
            return task, skipped
        skipped.append({key:status[key] for key in ('track', 'profile', 'status')})
    return None, skipped


def _validate(store, parent, package, archived):
    gate = Path(racing_mac.__file__).with_name('gate_racing.py')
    with TemporaryDirectory() as temp:
        with ZipFile(package) as archive:
            if any(row.file_size > 256*1024 for row in archive.infolist()
                   if row.filename.endswith(('.py', '.json'))):
                return {'ok':False, 'reason':'The edited package exceeds the AGX source-file size limit.'}
            archive.extractall(temp)
        check = subprocess.run([sys.executable, '-I', str(gate), temp], check=True,
                               capture_output=True, text=True, timeout=60)
        api = json.loads(check.stdout)
    if not api['ok']:
        return {'ok':False, 'reason':'The package failed API validation.', 'api':api}
    coverage = racing_coverage.screen(package, Path(parent['archive']))
    matrix = json.loads((Path(coverage['folder'])/'report.json').read_text())
    standard = sum(_clean(row) for row in matrix['cases'])
    if not coverage['ok'] or standard != len(matrix['cases']) or standard != 18:
        return {'ok':False, 'reason':'The standard race matrix did not pass 18/18.', 'coverage':coverage}
    candidate = {'archive':str(package), 'bundle_sha256':public_match_data.sha(package)}
    recorded = []
    for case in archived['cases']:
        scenario = _scenario(case)
        before = racing_ghost_tasks._baseline(parent, scenario, store=store)
        after = racing_ghost_tasks._baseline(candidate, scenario, store=store)
        gain = before['elapsed_s'] - after['elapsed_s']
        recorded.append({**scenario, 'match_id':case['match_id'], 'parent_s':before['elapsed_s'],
                         'candidate_s':after['elapsed_s'], 'gain_s':gain, 'clean':_clean(after)})
        if not _clean(after) or (_clean(before) and gain < -racing_ghost_tasks.MIN_GAIN_S):
            return {'ok':False, 'reason':'An archived race failed clean completion or regressed.',
                    'coverage':coverage, 'recorded':recorded}
    return {'ok':True, 'coverage':coverage, 'standard_clean':standard,
            'recorded_clean':len(recorded), 'recorded':recorded, 'api':api}


def run_next(store, cfg):
    root, head, archived, report, queue = _load(store)
    legacy = root/'local-pace-worker'
    legacy.mkdir(exist_ok=True)
    folder = Path(store)/'experiments/racing/pace-research'
    folder.mkdir(parents=True, exist_ok=True)
    # Keep the original lock for any worker started before the layout change.
    with (legacy/'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ledger = folder/'attempts.json'
        saved_ledger = ledger if ledger.is_file() else legacy/'attempts.json'
        state = json.loads(saved_ledger.read_text()) if saved_ledger.is_file() else {}
        parent = {'id':head['bundle_sha256'], 'bundle_sha256':head['bundle_sha256'], 'archive':head['package']}
        snapshot = json.loads(Path(head['editable_snapshot']).read_text())
        if bundle.build('racing', snapshot['strategy'], snapshot['code']) != Path(parent['archive']).read_bytes():
            raise ValueError('The local editable source differs from its verified archive.')
        task, skipped = _find_task(store, parent, archived, queue, state, report['target_gap_s'])
        if not task:
            return {'status':'no_supported_target', 'cases':skipped}
        attempt = 2 if 'retry_feedback' in task else 1
        packet = racing_ghost_tasks.model_task(task)
        run = Path(mkdtemp(prefix=f"{task['id']}-{attempt}-", dir=folder))
        try:
            book, source, experiment, _ = racing_distance_edit.propose(
                cfg, state, snapshot['strategy'], snapshot['code'], packet, {}, None,
                selected_method=task['method'])
        except OmlxTransportError:
            raise
        except (OmlxError, ValueError) as exc:
            screen = {'ok':False, 'status':'proposal_failed', 'reason':str(exc)[:400]}
        else:
            draft = {'strategy':book, 'code':source}
            draft['code'] = racing_mac.scope_driver(draft, snapshot, {}, distance_track=task['track'])
            if racing_mac.changes(draft, snapshot) != [f"Driver.{task['method']}"]:
                raise ValueError('The local proposal must change exactly the selected driver method.')
            with TemporaryDirectory(prefix='screen-', dir=run) as scratch:
                package = Path(scratch)/'driver.zip'
                package.write_bytes(bundle.build('racing', book, draft['code']))
                candidate = {**draft, 'bundle_sha256':public_match_data.sha(package),
                             'parent_sha256':parent['bundle_sha256'], 'experiment':experiment}
                training._save(run/'draft.json', candidate)
                screen = racing_ghost_tasks.screen(parent['archive'], package, task, task['control'])
                if screen['ok']:
                    validation = _validate(store, parent, package, archived)
                    screen['validation'] = validation
                    if validation['ok']:
                        validated = package.replace(run/'driver.zip')
                        training._save(run/'draft.json', {**candidate, 'package':str(validated)})
                    else:
                        screen.update(ok=False, status='coverage_failed', reason=validation['reason'])
        receipt = {'parent_sha256':parent['bundle_sha256'], 'evaluator':racing_coverage.fingerprint(),
                   'task':packet, 'attempt':attempt, 'screen':screen}
        receipt_path = run/'result.json'
        training._save(receipt_path, receipt)
        racing_ghost_tasks.record(state, task, {**screen, 'sector_screen':screen}, limit=None)
        training._save(ledger, state)
        return {'status':'validated_local_candidate' if screen['ok'] else screen['status'],
                'reason':screen['reason'], 'receipt':str(receipt_path)}
