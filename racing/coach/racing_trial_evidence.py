"""Attribute a published experiment to controls actually applied on a corner passage."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from coach import replay_racing, training
from coach.config import ROOT


def binding(draft):
    review = draft.get('racing_mac') or {}
    files = draft.get('release_files') or {}
    if not (files.get('archive') and review.get('baseline_id') and review.get('baseline_sha256')):
        return None
    targets = []
    # Direct operator experiments can specify an approach and a narrower apex.
    spec = ROOT/'state/driver-experiments'/draft['id']/'trial-target.json'
    if spec.is_file():
        data = json.loads(spec.read_text())
        if data['bundle_sha256'] != files['bundle_sha256'] or data['baseline_sha256'] != review['baseline_sha256']:
            return None
        targets = data['targets']
    else:
        experiment = draft.get('experiment') or {}
        scope = experiment.get('catalog_scope') or {}
        full = review.get('full_incident') or {}
        if full.get('ok') and full.get('exposure_target'):
            targets = [full['exposure_target']]
        elif target := experiment.get('test_target'):
            targets = [{'corner':target['station_m'], 'approach':target['station_m'],
                        'laps':target['laps'], 'wetness':target['wetness']}]
            if control := experiment.get('ghost_control'):
                targets[0]['controls'] = [control]
            if experiment.get('ghost_task_id'):
                targets[0].pop('laps')  # An official witness can occur on any lap at this corner and wetness.
        elif scope.get('station_m'):
            targets = [{'corner': scope['station_m'], 'approach': scope['station_m']}]
        else:
            metric = 'clearance_signal' if review.get('objective') == 'damage_free_completion' else 'progress_signal'
            for window in review.get('windows', []):
                if window.get('supported') and window.get(metric, 0) > 0 and window.get('station_m'):
                    bounds = window['station_m']
                    targets.append({'corner': bounds, 'approach': bounds})
    if not targets or not all(isinstance(t, dict) and all(
            isinstance(t.get(key), (tuple, list)) and len(t[key]) == 2
            and all(type(x) in (int, float) and x >= 0 for x in t[key])
            for key in ('approach', 'corner')) for t in targets):
        return None
    package = Path(files['archive'])
    for manifest in package.parent.parent.glob('racing-v*-' + review['baseline_id'][:12] + '/manifest.json'):
        parent = json.loads(manifest.read_text())
        if parent['draft_id'] == review['baseline_id'] and parent['bundle_sha256'] == review['baseline_sha256']:
            return {'played':str(package), 'parent':str(manifest.with_name(f"racing-v{parent['local_version']}.zip")),
                    'parent_sha256':review['baseline_sha256'], 'targets':targets}
    return None


def inside(station, interval):
    low, high = interval
    return low <= station <= high if low <= high else station >= low or station <= high


class Passage:
    def __init__(self, target, regime, length):
        self.target, self.regime, self.length = target, regime, length
        self.current = None
        self.reached = self.changed = 0
        self.witness = None

    def inspect(self, obs, parent, played, row):
        car = obs['self']
        if (obs.get('phase') != 'race' or car.get('status') != 'racing' or car.get('pit_state')
                or row.get('fault') or abs(obs['track_length_m'] - self.length) > .1
                or ('laps' in self.target and car['lap'] not in self.target['laps'])
                or not inside(car['s'], self.target['approach'])):
            self.current = None
            return
        if self.current is None or self.current['lap'] != car['lap']:
            self.current = {'lap':car['lap'], 'corner_tick':None, 'action':None}
        passage = self.current
        wet = (obs.get('weather') or {}).get('track_wetness')
        bounds = self.target.get('wetness')
        exact_wetness = type(wet) in (int, float) and (not bounds or bounds[0] <= wet <= bounds[1])
        if inside(car['s'], self.target['corner']) and passage['corner_tick'] is None and (not bounds or exact_wetness):
            passage['corner_tick'] = obs['tick']
            self.reached += 1
        if exact_wetness and 0 <= wet <= 1:
            regime = 'dry' if wet <= .05 else 'wet' if wet >= .5 else 'damp'
            applied = row.get('applied_action') or {}
            fields = [key for key in self.target.get('controls', ('throttle','brake','steer','gear','ers_mode','aero_mode','override','aid','pit_request','pit_compound'))
                      if key in played and key in parent and key in applied
                      and replay_racing.actions_differ({key:parent[key]}, {key:played[key]})
                      and not replay_racing.actions_differ({key:applied[key]}, {key:played[key]})]
            if (bounds or regime == self.regime) and fields:
                self.changed += 1
                if passage['action'] is None:
                    passage['action'] = {'tick':obs['tick'], 'station_m':car['s'], 'wetness':wet,
                        'controls':{k:{'parent':parent[k], 'applied':applied[k]} for k in fields}}
        if passage['corner_tick'] is not None and passage['action'] and self.witness is None:
            self.witness = dict(passage)


def audit(trial, focus, spec):
    trace = focus['training']
    raw, _ = training.paths('racing', focus['match_id'], focus['seat'])
    before = raw.stat()
    check = training.summarize(raw, 'racing', focus['match_id'], focus['seat'])
    if any(check[k] != trace[k] for k in ('sha256','version_id','source_hash')):
        raise ValueError('Replay identity mismatch')
    with tempfile.TemporaryDirectory(prefix='racing-trial-exposure-') as name:
        work = Path(name)
        for key, digest in [('played', trial['bundle_sha256']), ('parent', spec['parent_sha256'])]:
            path = Path(spec[key])
            blob = path.read_bytes()
            if hashlib.sha256(blob).hexdigest() != digest:
                raise ValueError('Trial archive identity mismatch')
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                z.extractall(work/key)
        args = [sys.executable,'-I',str(Path(__file__).resolve()),str(raw.resolve()),
                json.dumps(spec['targets']),trial.get('target_regime', trial['scope'].split(':')[1]),
                str(focus['public_analysis']['track']['length_m'])]
        proc = subprocess.run(args,cwd=work,text=True,capture_output=True,timeout=120,check=True)
        after = raw.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Replay changed during trial verification')
        return json.loads(proc.stdout.splitlines()[-1])


def replay(raw, targets, regime, length):
    passages = [Passage(target, regime, length) for target in targets]
    def inspect(obs, parent, played, row):
        for passage in passages:
            passage.inspect(obs,parent,played,row)
    # The baseline argument to run() is the package compared to AGX's recorded actions.
    ok, facts = replay_racing.run(Path('parent').resolve(), raw, Path('played').resolve(), inspect_pair=inspect)
    active = sum(p['active_calls'] for p in facts['phases'].values())
    if not ok or not active or facts['baseline_errors'] or facts['baseline_action_mismatches'] or facts['recorded_active_actions'] != active:
        raise ValueError('The played driver could not reproduce the verified actions')
    return {'corner_passages':sum(p.reached for p in passages), 'changed_target_calls':sum(p.changed for p in passages),
            'witness':next((p.witness for p in passages if p.witness),None)}


if __name__ == '__main__':
    raw, targets, regime, length = sys.argv[1:]
    print(json.dumps(replay(Path(raw), json.loads(targets), regime, float(length)), allow_nan=False))
