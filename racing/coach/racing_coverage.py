"""Cache full-distance track/weather trials and run one CPU simulation at a time."""
import fcntl
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from coach import racing_pace, racing_resources, racing_rules, racing_simulator, training
from coach.config import ROOT

TRACKS = ('crossover', 'highland', 'parkland')
PROFILES = ('dry', 'wetting', 'wet', 'drying', 'damp', 'saturated')
RUNNER = Path(__file__).with_name('racing_distance_runner.py')


@contextmanager
def sim_slot(root=None, *, deadline=None):
    root = root or training.STORE/'racing-coverage'
    root.mkdir(parents=True,exist_ok=True)
    with (root/'sim.lock').open('a') as lock:
        if deadline is None:
            fcntl.flock(lock, fcntl.LOCK_EX)
            racing_resources.wait_for_capacity()
        else:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Simulation slot did not become available during the evaluation budget')
                    time.sleep(min(.25, remaining))
            racing_resources.wait_for_capacity(deadline)
        yield


def fingerprint():
    sim = ROOT/'racing/agx_racing_gpusim'
    paths = [RUNNER, Path(__file__), Path(racing_resources.__file__),
             Path(__file__).with_name('racing_mac_runner.py'), Path(__file__).with_name('replay_racing.py'),
             Path(__file__).with_name('racing_traffic.py'), Path(__file__).with_name('racing_multicar.py'),
             sim/'sim/registry.json', *(sim/'sim/ref'/n for n in ('model.py','race_rules.py','track.py')),
             Path(racing_rules.__file__), Path(racing_simulator.__file__), *racing_simulator.source_files()]
    for track in TRACKS:
        paths.extend([ROOT/f'racing/assets/grid/{track}.json',sim/f'tracks_public/{track}.json',
                      sim/f'docs/kit_20261113/racing-{track}.mapdata.json'])
    return hashlib.sha256(b''.join(p.read_bytes() for p in paths)).hexdigest()


def measure(package, root=None, *, scenarios=None, short=False, deadline=None):
    root = (root or training.STORE)/'racing-coverage'
    identity = hashlib.sha256(package.read_bytes()).hexdigest()
    evaluator = fingerprint()
    folder = root/evaluator/identity
    folder.mkdir(parents=True,exist_ok=True)
    cases = []
    full = scenarios is None
    scenarios = [(track, profile) for profile in PROFILES for track in TRACKS] if full else scenarios
    for track, profile in scenarios:
        if track not in TRACKS or profile not in PROFILES:
            raise ValueError('Unknown Racing simulation scenario')
        path = folder / f'{track}-{profile}{"-launch" if short else ""}.json'
        if path.exists():
            cases.append(json.loads(path.read_text()))
            continue
        with (sim_slot(root) if deadline is None else sim_slot(root, deadline=deadline)):
            if path.exists():
                row = json.loads(path.read_text())
            else:
                args = ['--launch'] if short else []
                timeout = 900 if deadline is None else min(900, deadline - time.monotonic())
                if timeout <= 0:
                    raise TimeoutError('Simulation evaluation budget exhausted')
                proc = subprocess.run(['/usr/bin/nice','-n','10',sys.executable,'-I',str(RUNNER),
                                       str(package.resolve()),track,profile,*args],capture_output=True,text=True,
                                      env=racing_resources.environment(),check=True,timeout=timeout)
                row = json.loads(proc.stdout)
                if (row['track'],row['profile']) != (track,profile):
                    raise ValueError('Full-distance case identity changed.')
                training._save(path,row)
        cases.append(row)
    report = {'bundle_sha256':identity,'evaluator':evaluator,'cases':cases,'folder':str(folder)}
    if full and not short:
        training._save(folder/'report.json', report)
    return report


def measure_pair(parent, candidate, track, profile, phase, probe, *, short=False, deadline=None):
    """Measure both archives on one frozen grid, phase and weather scenario."""
    root = training.STORE / 'racing-coverage'
    digests = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (parent, candidate)]
    evaluator = fingerprint()
    key = hashlib.sha256(json.dumps([digests, track, profile, phase, probe, short], sort_keys=True).encode()).hexdigest()
    path = root / evaluator / 'pairs' / f'{key}.json'
    if path.is_file():
        return json.loads(path.read_text())
    with sim_slot(root, deadline=deadline):
        if path.is_file():
            return json.loads(path.read_text())
        timeout = 900 if deadline is None else min(900, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError('Simulation evaluation budget exhausted')
        options = {'candidate': str(candidate.resolve()), 'phase': phase, 'probe': probe,
                   **({'end_tick': 900} if short else {})}
        proc = subprocess.run(['/usr/bin/nice', '-n', '10', sys.executable, '-I', str(RUNNER),
                               str(parent.resolve()), track, profile, '--paired', json.dumps(options)],
                              capture_output=True, text=True, env=racing_resources.environment(),
                              check=True, timeout=timeout)
        pair = json.loads(proc.stdout)
        if any((row['track'], row['profile'], row['phase']) != (track, profile, phase)
               for row in (pair['before'], pair['after'])):
            raise ValueError('Paired simulation scenario changed.')
        pair.update(evaluator=evaluator, parent_sha256=digests[0], candidate_sha256=digests[1])
        training._save(path, pair)
        return pair


def case_failures(row):
    problems = []
    if not row['clean'] or row['end'] not in ('finished','time_limit'):
        problems.append('damage, road exit or retirement')
    if row['completed_laps'] < 4:
        problems.append('four laps incomplete')
    if row.get('dry_compound_rule_met') is not True:
        problems.append('dry compound requirement')
    return problems


def screen(package, baseline, *, winner_flag=None):
    parent = measure(baseline)
    candidate = measure(package)
    failures = []
    flag_cases = []
    for before, after in zip(parent['cases'], candidate['cases']):
        if problems := case_failures(after):
            failures.append({'track':after['track'],'weather':after['profile'],'reasons':problems,
                             'baseline_laps':before['completed_laps'],'candidate_laps':after['completed_laps'],
                             'events':after['events'][:2], 'end':after['end']})
        if winner_flag and (timing := racing_pace.simulated_flag(after,winner_flag)) is not None:
            flag_cases.append({'profile':after['profile'], 'baseline':racing_pace.simulated_flag(before,winner_flag),
                               'candidate':timing})
    return dict(ok=not failures, cases=len(candidate['cases']), failures=failures,
                bundle_sha256=candidate['bundle_sha256'],baseline_sha256=parent['bundle_sha256'],
                evaluator=candidate['evaluator'], folder=candidate['folder'],baseline_folder=parent['folder'],
                **({'winner_flag':{**winner_flag,'synthetic_cases':flag_cases}} if winner_flag else {}))
