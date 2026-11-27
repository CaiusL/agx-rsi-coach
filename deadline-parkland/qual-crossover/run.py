"""Replay Crossover qualifying with recorded weather and track grip exposure."""
import argparse
from functools import partial
import json
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from qualifying import QualifyingTape
from replay import ASSETS, RELEASE, STORE, cov, pin, rr, training
from matched import pub

MATCHES = {
    'd56': ('d56db626-86d7-45c0-8b8c-8600a31414f2', 9),
    'wet': ('38333a46-400c-4ffb-88dd-224297f2ddfc', 2),
    'drying': ('4b325ddb-bf8e-428c-8e86-38ec414b7c25', 4),
    'dry': ('5f1adc98-69ef-45e8-8729-b89ed29ac1de', 4),
}
E32 = ASSETS / 'highland-upstream-queue-pass-later-laps.zip'
V49 = STORE / 'releases/counted-20261114T160000Z/racing-v49-5a197082c706/racing-v49.zip'
ORIGINAL_PROBE = ASSETS / 'qualifying-crossover-guarded-probe.zip'


def load_case(case):
    match, seat = MATCHES[case]
    trace = Path('training/racing') / f'{match}-seat{seat}.jsonl'
    official = Path('recordings/racing') / match / f'seat{seat}.summary.json'
    snapshot = ASSETS / 'post-reactivation'
    base = snapshot if (snapshot / trace).exists() else STORE
    tape = QualifyingTape(base / trace)
    field = json.loads((base / official).read_text())
    return match, seat, tape, field


def trial(bundle, case, evaluator, cold_start=None):
    match, seat, tape, field = load_case(case)
    if cold_start is not None:
        tape.checkpoint = {**tape.checkpoint, 'self': {**tape.checkpoint['self'], 'tyre_temp_c': [cold_start] * 4}}
    raw_rules, raw_agent = rr.RaceRules, rr.cpu._agent
    controls = []
    grip_windows = []

    def traced(*args, **kwargs):
        agent, errors = raw_agent(*args, **kwargs)
        act = agent.act

        def track(obs):
            control = act(obs)
            car = obs['self']
            driver = agent._driver
            active = bool(getattr(driver, 'gg_active', False))
            tick = obs['phase_tick']
            wet = obs['weather']['track_wetness']
            coldest = min(car['tyre_temp_c'])
            if active:
                if not grip_windows or tick - grip_windows[-1]['end_tick'] != 2:
                    grip_windows.append(dict(start_tick=tick, start_station_m=car['s'],
                                             minimum_tyre_c=coldest, max_wetness=wet))
                window = grip_windows[-1]
                window.update(end_tick=tick, end_station_m=car['s'],
                              minimum_tyre_c=min(window['minimum_tyre_c'], coldest),
                              max_wetness=max(window['max_wetness'], wet))
            if tick % 12 == 0:
                controls.append([tick, car['s'], car['n'], car['speed_mps'], coldest, wet, active,
                                 car['front_sliding'], car['rear_sliding'], control['throttle'], control['brake']])
            return control

        agent.act = track
        return agent, errors

    with cov.sim_slot(HERE / 'slot'), patch.object(rr, 'RaceRules', partial(raw_rules, phase='qualifying')), patch.object(rr.cpu, '_agent', traced):
        result = rr.simulate(bundle, 'crossover', 'dry', traffic=tape, capture=True)
    length = rr.Track('crossover').L
    cross = next((b[0] - (b[0]-a[0])*b[4]/(length-a[4]+b[4])
                  for a, b in zip(result['samples'], result['samples'][1:])
                  if a[4]>length-15 and b[4]<15), None)
    timed = result['elapsed_s'] - cross if cross is not None and result['completed_laps'] else None
    own = field['field_results'][str(seat)]['qualifying_s']
    rivals = sorted(v['qualifying_s'] for k, v in field['field_results'].items()
                    if int(k) != seat and v['qualifying_s'] is not None)
    rank = 1 + sum(t < timed for t in rivals) if result['clean'] and timed is not None else None
    return dict(match_id=match, seat=seat, bundle_sha256=pub.sha(bundle), evaluator=evaluator, release=RELEASE,
                result=result, line_start_s=cross, flying_lap_s=timed, fixed_cutoff_rank=rank,
                official_time_s=own, official_rival_times_s=rivals, official_rank=1+sum(t < own for t in rivals),
                first_weather_tick=tape.ticks[0], last_weather_tick=tape.ticks[-1],
                qualifying_weather=field['weather_by_phase']['qualifying'], cold_start_c=cold_start, grip_windows=grip_windows,
                controls=controls)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundles', nargs='+')
    parser.add_argument('--cases', nargs='+', choices=MATCHES, default=MATCHES)
    parser.add_argument('--cold-start', type=float)
    args = parser.parse_args()
    evaluator = pin()
    aliases = {'v49': V49, 'e32': E32, 'prior-probe': ORIGINAL_PROBE}
    for case in args.cases:
        for name in args.bundles:
            bundle = aliases.get(name, Path(name).resolve())
            label = name if name in aliases else bundle.stem
            if args.cold_start is not None:
                label += f'-cold-{args.cold_start:g}'
            row = trial(bundle, case, evaluator, args.cold_start)
            training._save(HERE / f'{case}-{label}.json', row)
            result = row['result']
            print(case, label, row['flying_lap_s'], row['fixed_cutoff_rank'], result['clean'],
                  result['min_road_m'], result['events'][:2], row['grip_windows'][:2], flush=True)
