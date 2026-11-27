"""Screen a Parkland incident on the Mac CPU before a full-distance sweep."""

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


APPROACH_M = 150.0
EXIT_M = 40.0
CONTROLS = ('steer', 'throttle', 'brake', 'gear', 'aero_mode', 'ers_mode')
RUNNER = Path(__file__).resolve()


class _WindowEnded(Exception):
    pass


def applies(target):
    return bool(target and target.get('track') == 'parkland' and target.get('first_event'))


def _drive(package, track, profile, incident, compare=None):
    # The isolated subprocess observes the existing simulator at its normal
    # action and physics boundaries. Full-race physics and caches stay shared.
    from unittest.mock import patch
    from coach import racing_distance_runner as runner
    from coach.replay_racing import action_error

    outcome = {'event': None, 'reached': False, 'cleared': False, 'min_road_m': None,
               'compared_calls': 0, 'changed_calls': 0, 'first_control_change': None}
    corner_distance = None

    class ObservedRules(runner.RaceRules):
        def observe(self, tick, x, y, yaw, *, in_pit=False, distance=None):
            nonlocal corner_distance
            super().observe(tick, x, y, yaw, in_pit=in_pit, distance=distance)
            circuit = self.geometry.track
            if corner_distance is None:
                position = (incident['s_m'] - self._station + self.distance) % circuit.L
                corner_distance = float(incident['lap'] * circuit.L + position)
            if self.distance >= corner_distance - APPROACH_M and not in_pit:
                station, offset, _ = circuit.project(x, y, self._track_index)
                clearance = self.geometry.road_clearance(station, offset)
                previous = outcome['min_road_m']
                outcome['min_road_m'] = clearance if previous is None else min(previous, clearance)
                outcome['reached'] = outcome['reached'] or bool(self.distance >= corner_distance - 1.0)
            if self.events:
                outcome['event'] = self.events[0]
                raise _WindowEnded
            if self.distance >= corner_distance + EXIT_M and not in_pit:
                outcome['cleared'] = True
                raise _WindowEnded

    load_agent = runner.cpu._agent

    def paired_agent(path, folder, name, metadata):
        agent, errors = load_agent(path, folder, name, metadata)
        challenger, challenger_errors = load_agent(compare, folder.with_name('comparison'), 'corner_comparison', metadata)
        baseline_act = agent.act

        def act(observation):
            changed = challenger.act(deepcopy(observation))
            original = baseline_act(observation)
            if challenger_errors or challenger._track_id != track or action_error(changed):
                raise ValueError('The candidate failed to return legal controls on the parent approach.')
            car = observation['self']
            if (not car.get('pit_state') and corner_distance - APPROACH_M <= car['distance'] <= corner_distance):
                outcome['compared_calls'] += 1
                fields = [key for key in CONTROLS
                          if not math.isclose(original.get(key, 0), changed.get(key, 0), rel_tol=0, abs_tol=1e-6)]
                if fields:
                    outcome['changed_calls'] += 1
                    if outcome['first_control_change'] is None:
                        outcome['first_control_change'] = {
                            'tick': observation['phase_tick'], 'station_m': float(car['s']),
                            'wetness': float(observation['weather']['track_wetness']), 'controls': fields,
                        }
            return original

        agent.act = act
        return agent, errors

    with patch.object(runner, 'RaceRules', ObservedRules), \
            patch.object(runner.cpu, '_agent', paired_agent if compare else load_agent):
        try:
            result = runner.simulate(package, track, profile)
        except _WindowEnded:
            pass
        else:
            # A late-lap target can be closer than EXIT_M to the finish line.
            outcome['cleared'] = bool(result['end'] == 'finished' and result['clean']
                                      and result['distance_m'] >= corner_distance)
    return outcome


def screen(parent, candidate, target):
    """Demand reproducible exposure, changed commands and a clean closed-loop exit."""
    track, profile, incident = target['track'], target['profile'], target['first_event']
    before = _drive(parent, track, profile, incident, compare=candidate)
    event = before['event'] or {}
    result = {'ok': False, 'track': track, 'profile': profile, 'incident': incident, 'before': before}
    if (not before['reached'] or not event or (event['kind'], event['lap']) != (incident['kind'], incident['lap'])
            or abs(event['s_m'] - incident['s_m']) > 1.0 or abs(event['tick'] - incident['tick']) > 2):
        return {**result, 'status':'corner_unreproduced', 'reason':'The parent did not reproduce the Parkland incident.'}
    if not before['compared_calls'] or not before['changed_calls']:
        return {**result, 'status':'corner_no_control_effect',
                'reason':f"The Parkland {profile} patch changed zero controls in {before['compared_calls']} matched approach decisions. The 18-case sweep was skipped."}

    after = _drive(candidate, track, profile, incident)
    result['after'] = after
    if not after['cleared'] or not after['reached'] or after['event'] or after['min_road_m'] is None or after['min_road_m'] < 0:
        return {**result, 'status':'corner_not_improved',
                'reason':f'The Parkland {profile} patch changed controls and still failed to clear the incident cleanly. The 18-case sweep was skipped.'}
    return {**result, 'ok':True, 'status':'corner_passed',
            'reason':f'The Parkland {profile} patch changed controls and cleared the incident cleanly.'}


def assess(candidate, parent, target):
    """Bind the local gate to the exact package pair used by the harness."""
    from coach import racing_coverage, racing_resources, training
    from coach.bundle import build
    from coach.racing_mac import changes

    try:
        edits = changes(candidate, parent)
        if len(edits) != 1:
            return {'ok':False, 'status':'corner_scope_hold', 'reason':'The Parkland incident needs one independently testable change.'}
        if target['parent_id'] != parent['id']:
            raise ValueError('The incident belongs to a different development parent.')
        parent_zip = Path(parent['archive'])
        parent_hash = hashlib.sha256(parent_zip.read_bytes()).hexdigest()
        if parent_hash != parent['bundle_sha256']:
            raise ValueError('The development parent archive changed.')
        bundle = build('racing', candidate['strategy'], candidate['code'])
        bundle_hash = hashlib.sha256(bundle).hexdigest()
        info = {'bundle_sha256':bundle_hash, 'change_parent_sha256':parent_hash, 'change':edits[0]}
        case = {key:target[key] for key in ('track', 'profile', 'first_event')}
        key = hashlib.sha256(json.dumps([info, case, racing_coverage.fingerprint()], sort_keys=True).encode()
                             + RUNNER.read_bytes()).hexdigest()
        path = training.STORE/'racing-corners'/f'{key}.json'
        if path.is_file():
            return json.loads(path.read_text())
        with tempfile.TemporaryDirectory(prefix='racing-corner-') as folder:
            candidate_zip = Path(folder)/'candidate.zip'
            candidate_zip.write_bytes(bundle)
            with racing_coverage.sim_slot():
                process = subprocess.run([
                    '/usr/bin/nice', '-n', '10', sys.executable, '-I', str(RUNNER),
                    str(parent_zip.resolve()), str(candidate_zip), json.dumps(case),
                ], capture_output=True, text=True, timeout=360, cwd=folder, env=racing_resources.environment())
            if process.returncode:
                detail = (process.stderr or process.stdout).strip().splitlines()
                raise ValueError(detail[-1] if detail else 'The Mac simulator stopped before returning a verdict.')
            result = {**json.loads(process.stdout.splitlines()[-1]), **info}
        training._save(path, result)
        return result
    except (OSError, ValueError, TypeError, KeyError, IndexError, SyntaxError, StopIteration, subprocess.SubprocessError) as exc:
        return {'ok':False, 'status':'corner_unavailable', 'reason':f'Parkland incident evidence unavailable: {exc}'[:400]}


if __name__ == '__main__':
    sys.path.insert(0, str(RUNNER.parents[2]))
    print(json.dumps(screen(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])), allow_nan=False))
