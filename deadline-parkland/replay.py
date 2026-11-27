"""Reproduce the shared Parkland checkpoint and dry-field tests."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
STORE = HERE.parent / 'state'
ASSETS = STORE / 'training/racing-pace-trials/podium-all-maps'
sys.path[:0] = [str(HERE.parent), str(ASSETS)]

from matched import cov, rr, run, training

CASES = {
    'p9': ('9f4b8120-8e7b-47ef-97e3-aecd2ea4c4c5', 4, 88359),
    'p7': ('4d4cf428-5cbf-42a2-b98f-6c02e159d553', 4, 87945),
    'dry': ('3c8fb1a8-0d06-4f3e-a37c-a01c27338879', 5, None),
}
RELEASE = '092fc67f5e103bc512a629aeeca392d659f524e7cfdb934f25c68d42178135f6'


def pin():
    installed = rr.racing_simulator.INSTALLATION
    source = json.loads((installed / 'source.json').read_text())
    assert source['archive_sha256'] == RELEASE
    snapshot = ASSETS.parent / 'simulator-releases/092fc67f5e10/comp-harness-physics'
    for name in ('sim/ref/model.py', 'sim/registry.json', 'tune.json'):
        assert hashlib.sha256((snapshot / name).read_bytes()).hexdigest() == source['sha256'][name]
    rr.racing_simulator.INSTALLATION = snapshot
    return cov.fingerprint()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('cases', nargs='+', choices=CASES)
    parser.add_argument('--label')
    args = parser.parse_args()
    evaluator = pin()
    original_slot = cov.sim_slot
    cov.sim_slot = lambda: original_slot(HERE / 'slot')
    label = args.label or args.bundle.stem
    for case in args.cases:
        match, seat, tick = CASES[case]
        row = run(label, match, seat, args.bundle.resolve(), checkpoint=tick, isolated=ASSETS / 'post-reactivation')
        assert row['evaluator'] == evaluator
        row['release'] = RELEASE
        training._save(HERE / f'{label}-{case}.json', row)
        r = row['result']
        print(label, case, row['forecast_rank'], r['completed_laps'], r['elapsed_s'], r['end'], r['events'], row['tyres_legal'], flush=True)
