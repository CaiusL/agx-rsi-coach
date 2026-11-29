"""Evidence-bound preflight for a proposed cancellation of a recorded pit stop."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from coach import racing_coverage, racing_resources, training


def cancellation(candidate):
    experiment = candidate.get('experiment') or {}
    if experiment.get('semantic_lever') == 'pit_request_cancellation':
        return True
    text = ' '.join(str(x or '') for x in [candidate.get('strategy', {}).get('thesis'),
        experiment.get('why_this_lever'), experiment.get('hypothesis')]).lower()
    lever = str(experiment.get('lever') or experiment.get('function') or '')
    pit_context = re.search(r'\b(pit|compound|tyre|tire)\b', text) or lever in ('Driver.pit', 'Driver.pit_approach')
    return bool(pit_context and re.search(r'\b(stop|stopping|pit request|pit entry|pit approach)\b', text) and
                re.search(r'\b(skip|suppress|cancel|avoid|omit|prevent|defer|delay|stay out)\w*\b', text))


def anchor(focus, raw):
    """Pair a published own-seat pit entry with the preceding contiguous own requests."""
    mid, seat = focus.get('match_id'), focus.get('seat')
    trace = focus.get('training') or {}
    if trace.get('status') != 'verified' or trace.get('match_id') != mid or trace.get('seat') != seat:
        return {'status': 'unverified_official_trace'}
    root = training.STORE.parent
    roots = [root/'recordings/racing', root/'training/racing-pace-trials/podium-all-maps/post-reactivation/recordings/racing',
             root/'training/racing-pace-trials/podium-all-maps/inputs/recordings/racing']
    entries = []
    for folder in roots:
        path = folder/str(mid)/f'seat{seat}.summary.json'
        if path.is_file():
            summary = json.loads(path.read_text())
            if (summary.get('status') != 'verified' or summary.get('match_id') != mid
                    or summary.get('seat') != seat or summary.get('our_seat') != seat):
                continue
            entries = [e for e in (summary.get('pit_timeline_by_seat') or {}).get(str(seat), [])
                       if e.get('kind') == 'pit_entry' and type(e.get('tick')) is int]
            if entries:
                break
    if not entries:
        return {'status': 'missing_official_pit_entry', 'match_id': mid, 'seat': seat}
    if len(entries) != 1:
        return {'status': 'ambiguous_official_pit_entries', 'match_id': mid, 'seat': seat, 'entry_count': len(entries)}
    entry = entries[0]
    run = []
    with Path(raw).open() as lines:
        for line in lines:
            row = json.loads(line)
            o, a = row.get('observation') or {}, row.get('action') or {}
            if o.get('phase') != 'race' or type(o.get('tick')) is not int:
                continue
            if o['tick'] > entry['tick']:
                break
            c, w = o.get('self') or {}, (o.get('weather') or {}).get('track_wetness')
            if a.get('pit_request') is True and not c.get('pit_state') and c.get('status') == 'racing':
                if run and (o['tick'] - run[-1][0] > 2 or c.get('lap') != run[-1][2]):
                    run = []
                run.append((o['tick'], c.get('s'), c.get('lap'), w, a.get('pit_compound')))
            elif run and not (o['tick'] == entry['tick'] and c.get('pit_state')):
                run = []
    if not run:
        return {'status': 'zero_official_requests', 'match_id': mid, 'seat': seat, 'entry_tick': entry['tick']}
    if (entry['tick'] - run[-1][0] not in (0, 1, 2) or
            run[-1][4] != (entry.get('payload') or {}).get('requested_compound') or
            run[-1][4] is None):
        return {'status': 'pit_event_request_mismatch', 'match_id': mid, 'entry_tick': entry['tick']}
    if any(type(x[1]) not in (int, float) or type(x[2]) is not int or type(x[3]) not in (int, float) for x in run):
        return {'status': 'incomplete_official_observations', 'match_id': mid, 'entry_tick': entry['tick']}
    return {'status': 'verified', 'semantic_lever': 'pit_request_cancellation', 'match_id': mid, 'seat': seat,
            'entry_tick': entry['tick'], 'entry_compound': (entry.get('payload') or {}).get('requested_compound'),
            'request_ticks': [run[0][0], run[-1][0]], 'request_count': len(run), 'lap': run[0][2],
            'station_m': [min(x[1] for x in run), max(x[1] for x in run)],
            'wetness': [min(x[3] for x in run), max(x[3] for x in run)],
            'trace_sha256': trace.get('sha256')}


def target_contains(target, witness):
    return bool(target and witness.get('status') == 'verified' and witness['lap'] in target['laps'] and
                target['station_m'][0] <= witness['station_m'][0] <= witness['station_m'][1] <= target['station_m'][1] and
                target['wetness'][0] <= witness['wetness'][0] <= witness['wetness'][1] <= target['wetness'][1])



def canonical_target(witness, length):
    """Use only the verified recorded request run as the command witness."""
    from coach import racing_sector_screen
    if not isinstance(witness, dict) or witness.get('status') != 'verified':
        raise ValueError('A verified official pit-request witness is required.')
    return racing_sector_screen.validate({'station_m': witness['station_m'], 'laps': [witness['lap']],
                                          'wetness': witness['wetness']}, length)


def preflight(parent, candidate, raw, witness):
    if witness.get('status') != 'verified':
        return {'ok': False, 'status': witness['status'], 'reason': 'Official pit-request witness unavailable.', 'witness': witness}
    with tempfile.TemporaryDirectory(prefix='pit-witness-') as folder:
        with racing_coverage.sim_slot():
            process = subprocess.run([sys.executable, '-I', str(Path(__file__).with_name('racing_pit_witness_runner.py')),
            str(parent), str(candidate), str(raw), json.dumps(witness)], capture_output=True, text=True,
            cwd=folder, timeout=180, env=racing_resources.environment())
        if process.returncode:
            raise ValueError((process.stderr or process.stdout).strip().splitlines()[-1])
        result = json.loads(process.stdout.splitlines()[-1])
    return {**result, 'witness': witness}
