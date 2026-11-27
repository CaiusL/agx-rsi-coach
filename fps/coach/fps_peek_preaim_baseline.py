"""Reviewed opening sightlines and a fixed moving-target contact for plan drafts."""

import json
from pathlib import Path

from coach.public_match_data import sha


CHECK = 'fps_peek_preaim_baseline'
FIXTURE = Path(__file__).resolve().parents[2] / 'fps/tests/fixtures/fps_peek_preaim_plan_v1.json'


def fixture():
    data = json.loads(FIXTURE.read_bytes())
    if data['schema'] != 1 or len(data['maps']) != 5 or any(
            set(row['T_openings']) != {'A', 'B'} for row in data['maps'].values()):
        raise ValueError('Invalid FPS peek and pre-aim fixture')
    return data


def identity():
    return {'fixture_sha256': sha(FIXTURE), 'evaluator_sha256': sha(Path(__file__))}


def planning_evidence(reference, map_id):
    from coach import fps_ct_hold_baseline

    data = fixture()
    if reference.get('source_sha256') != data['agent_sha256'] or map_id not in data['maps']:
        return None
    return {**data['maps'][map_id], 'map_id': map_id,
            'CT_holds': {site: {'position': point, 'watch': watch}
                         for site, (point, watch) in fps_ct_hold_baseline.anchors(reference['bundle_sha256'])[map_id].items()},
            'scope': 'T windows are from staged map-matched openings with fixed CT posts and checked sightlines. '
                     'They are indicative travel times and headings. Live contact depends on spawn, route and opposition.'}


def check(folder, package):
    """Run the fixed recorded target through the packaged aiming controller at 20 Hz."""
    from coach.fps_mirage_seat2 import _policy
    from coach.gate_fps import action_error

    proof = {'bundle_sha256': package['bundle_sha256']}
    try:
        data = fixture()
        if package['source_sha256'] != data['agent_sha256']:
            # Historical runtimes retain their own preservation gates.
            return None
        if sha(folder / 'agent.py') != data['agent_sha256']:
            raise ValueError('Packaged pre-aim controller differs from the reviewed source')
        case = data['recorded_contact']
        proof.update(identity(), map_sha256=data['maps'][case['map_id']]['map_sha256'],
                     reference_bundle_sha256=data['reference_bundle_sha256'], trace_sha256=case['trace_sha256'])
        initial = case['initial_me']
        yaw, pitch = initial['yaw'], initial['pitch']
        frames, hz, step = case['frames'], case['physics_hz'], case['decision_ticks']
        started = frames[0][0]
        ticks = [row[0] for row in frames]
        if ticks != list(range(started, case['baseline_first_fire_request_tick'] + 1, step)) or (hz, step) != (60, 3):
            raise ValueError('Fixed contact must retain its recorded 20 Hz decision clock')
        fired = None
        with _policy(folder) as bot:
            bot.init({'contract_id': 'rsi-fps-5.5', 'seat': case['seat'], 'role': 0,
                      'seed': 419, 'weights_dir': str(folder)})
            for tick, *fields in frames:
                target = dict(zip(case['target_fields'], fields, strict=True))
                bot.MEM['tick'] = tick
                action = bot.fight({**initial, 'yaw': yaw, 'pitch': pitch}, target)
                problem = action_error(action)
                if problem or action.get('move_forward') != 0 or action.get('move_right') != 0:
                    raise ValueError(problem or 'The settled contact emitted movement')
                if action.get('fire'):
                    fired = (tick - started) / hz
                    break
                yaw = bot.wrap(yaw + .15 * action['yaw_rate'])
                pitch += .1 * action['pitch_rate']
        limit = case['max_latency_s']
        elapsed = f'{fired:.2f} s' if fired is not None else 'no fire request'
        return {'ok': fired is not None and fired <= limit, 'identity': proof,
                'first_fire_request_s': fired, 'max_latency_s': limit,
                'detail': f'Molo fixed visible crossing yielded {elapsed} with a {limit:.2f} s limit.'}
    except (OSError, ImportError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, IndexError) as exc:
        return {'ok': False, 'identity': proof, 'detail': f'{type(exc).__name__}: {exc}'}
