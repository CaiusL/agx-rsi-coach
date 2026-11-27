"""Compare Parkland qualifying against the verified historical weather tapes."""
from bisect import bisect_right
import json
from pathlib import Path
import sys
from unittest.mock import patch

from replay import ASSETS, CASES, HERE, RELEASE, cov, pin, rr, training
from matched import pub


class QualifyingTape:
    def __init__(self, trace):
        self.metadata = next(pub.rows(trace))
        observations = [r['observation'] for r in pub.rows(trace)
                        if r.get('observation', {}).get('phase') == 'qualifying']
        self.checkpoint = {**observations[0], 'phase_tick': 0}
        self.ticks = [o['tick'] for o in observations]
        self.weather_rows = [o['weather'] for o in observations]

    def weather(self, tick):
        return self.weather_rows[max(0, bisect_right(self.ticks, tick) - 1)].copy()

    def warm_driver(self, agent, errors):
        pass

    def populate(self, obs):
        pass

    def check_step(self, rules, tick, previous, state):
        return False


if __name__ == '__main__':
    evaluator = pin()
    source = ASSETS / 'post-reactivation'
    rules = rr.RaceRules
    for bundle in map(Path, sys.argv[1:]):
        for case, (match, seat, _) in CASES.items():
            trace = source / 'training/racing' / f'{match}-seat{seat}.jsonl'
            tape = QualifyingTape(trace)
            with cov.sim_slot(HERE / 'qual-slot'), patch.object(rr, 'RaceRules', lambda *a, **k: rules(*a, **k, phase='qualifying')):
                result = rr.simulate(bundle, 'parkland', 'dry', traffic=tape, capture=True)
            circuit_length = rr.Track('parkland').L
            zero = next((b[0] for a, b in zip(result['samples'], result['samples'][1:]) if a[4] > circuit_length - 15 and b[4] < 15), None)
            data = {'match_id': match, 'seat': seat, 'bundle_sha256': pub.sha(bundle), 'evaluator': evaluator,
                    'release': RELEASE, 'flying_start_sample_s': zero, 'result': result}
            training._save(HERE / f'{bundle.stem}-{case}-qualifying.json', data)
            print(bundle.stem, case, result['elapsed_s'], zero, result['clean'],
                  result['completed_laps'], result['events'][:2], flush=True)
