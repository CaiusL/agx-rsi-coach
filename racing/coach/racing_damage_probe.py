"""Bounded Crossover experiments driven by the measured retirement approach."""
import ast
import hashlib
import json

from coach import racing_driver, racing_incident, racing_profiles, training

INPUT_VERSION = 2


def result_path(objective, probe):
    kind = probe.get('kind', 'entry-speed')
    amount = probe.get('speed_percent', probe.get('lookahead_cs', probe.get('min_lookahead_m')))
    return (training.STORE / 'racing-damage-probes' / objective['baseline_sha256'] / objective['evaluator'] /
            probe['match_id'] / f'{kind}-{amount}.json')


def approach_samples(replay, damage_tick, warning_tick):
    """Extract legal own-seat telemetry from before retirement."""
    trace = replay['training']
    raw, _ = training.paths('racing', trace['match_id'], trace['seat'])
    last = warning = None
    for row in racing_incident.rows(raw):
        observation = row.get('observation') or {}
        tick = observation.get('tick', -1)
        if tick >= damage_tick:
            break
        if tick < damage_tick-360 or observation.get('phase') != 'race':
            continue
        car = observation['self']
        if car['status'] != 'racing' or row.get('fault'):
            continue
        last = {k:car[k] for k in (
            'lap','s','n','speed_mps','heading_error','g_lat','g_long','front_sliding','rear_sliding','ride_height_mm',
            'drive_force_n','brake_force_max_n') if k in car}
        last.update(tick=tick, phase_tick=observation['phase_tick'],
                    wetness=observation['weather']['track_wetness'],
                    action=row['applied_action'])
        if warning_tick is not None and warning is None and tick >= warning_tick:
            warning = last
    return last, warning


def _initial_probes(objective):
    for case in objective['cases']:
        sample = case.get('last_racing_sample') or {}
        advisory = case.get('left_edge_advisory') or {}
        if (case.get('verdict') != 'unexplained_damage' or advisory.get('first_warning_tick') is None
                or type(sample.get('s')) not in (int, float) or type(sample.get('speed_mps')) not in (int, float)):
            continue
        base = {'match_id':case['match_id'], 'station_m':sample['s'], 'observed_speed_mps':sample['speed_mps']}
        if case.get('weather_at_incident') == 'dry' and sample['speed_mps'] >= 15:
            for percent in (90, 85):
                yield {**base,'speed_percent':percent}
        elif case.get('weather_at_incident') == 'wet' and type(sample.get('phase_tick')) is int:
            if sample['phase_tick'] < 360:
                for value in (275, 350):
                    yield {**base,'kind':'launch-gap','lookahead_cs':value}
            else:
                for value in (40, 65):
                    yield {**base,'kind':'wet-corner-edge','lookahead_cs':value}


def probes(objective):
    if not objective or not objective.get('evaluator'):
        return
    initial = list(_initial_probes(objective))
    yield from initial
    # If changing the timing helps but still crosses the warning, test the
    # launch steering itself from the live car. Do not carry the timing edit.
    warnings = {case['match_id']: (case.get('left_edge_advisory') or {}).get('warning_n_m')
                for case in objective['cases']}
    followed = set()
    for trial in initial:
        if trial.get('kind') != 'launch-gap' or trial['match_id'] in followed:
            continue
        path = result_path(objective, trial)
        if not path.is_file():
            continue
        report = json.loads(path.read_text()).get('review') or {}
        paired = report.get('crossover_damage') or {}
        match = trial['match_id']
        target = next((row for row in paired.get('replays', []) if row['match_id'] == match), {})
        traffic = (target.get('variants') or {}).get('recorded_traffic') or {}
        before, after = traffic.get('peak_projected_left_m', [None, None])
        warning = warnings[match]
        if (paired.get('ok') and traffic.get('first_changed_tick') is not None
                and traffic.get('reached_station') is True and all(x is not None for x in (before, after, warning))
                and warning <= after < before):
            followed.add(match)
            yield {'kind':'launch-steering-lookahead', 'match_id':match, 'min_lookahead_m':6}


def next_probe(objective):
    return next((probe for probe in probes(objective) if not result_path(objective, probe).is_file()),None)


def completed(objective):
    """Keep measured verdicts available to later model plans across round changes."""
    rows = []
    for probe in probes(objective):
        path = result_path(objective, probe)
        if not path.is_file():
            continue
        row = json.loads(path.read_text())
        review = row['review']
        coverage = review.get('coverage') or {}
        paired = review.get('crossover_damage') or {}
        target = next((r for r in paired.get('replays', []) if r['match_id']==probe['match_id']),None)
        rows.append({'probe':probe, 'reason':review.get('reason'), 'target':target,
                     'clean_finishes':coverage['cases']-len(coverage['failures']) if coverage else None})
    return rows


def _launch_gap(source, seconds):
    method = racing_driver.methods(source)['act']
    matches = [node for node in ast.walk(method) if isinstance(node, ast.GeneratorExp)
               and "r['speed_mps'] > v + 0.25" in ast.unparse(node)]
    if not matches:
        raise ValueError('The deployed driver has no wet launch escape trigger.')
    for node in matches:
        node.generators[0].ifs.append(ast.parse(
            f"-r['gap_m'] - (r['speed_mps'] - v) * {seconds!r} <= 7.2", mode='eval').body)
    return racing_driver.replace_method(source, 'act', ast.unparse(method))


def _launch_steering_lookahead(source, metres):
    method = racing_driver.methods(source)['act']
    targets = [node for node in ast.walk(method) if isinstance(node, ast.Assign)
               and any(isinstance(target, ast.Name) and target.id == 'look' for target in node.targets)
               and ast.unparse(node.value) == 'max(5.0, v * 0.7)']
    if not targets:
        raise ValueError('The deployed driver has no matching wet launch steering lookahead.')
    for target in targets:
        target.value.args[0] = ast.Constant(metres)
    return racing_driver.replace_method(source, 'act', ast.unparse(method))


def _wet_corner_edge(source, station, seconds):
    method = racing_driver.methods(source)['act']
    control = ast.parse(f"""
if self.wet >= .5 and o['phase_tick'] >= 360 and not c['pit_state']:
    distance = (c['s'] - {station!r} + self.length / 2) % self.length - self.length / 2
    if -60.0 <= distance <= 20.0:
        heading = c['heading_error']
        outward_mps = c['vx'] * math.sin(heading) + c['vy'] * math.cos(heading)
        projected_n = c['n'] + {seconds!r} * max(0.0, outward_mps)
        if projected_n >= 4.0:
            look = max(5.0, {seconds!r} * v)
            correction = math.atan(2 * self.p['wheelbase'] * (projected_n - 3.75) / look**2)
            steer = clip(steer - min(.45, correction / self.p['steer_max']), -1.0, 1.0)
""").body

    class InsertBeforeAction(ast.NodeTransformer):
        def visit_Return(self, node):
            if isinstance(node.value, ast.Call) and any(k.arg == 'steer' for k in node.value.keywords):
                return [*control, node]
            return node

    updated = InsertBeforeAction().visit(method)
    return racing_driver.replace_method(source,'act',ast.unparse(updated))


def candidate(baseline, probe):
    """Apply one replay-scoped lever to the deployed driver's exact source."""
    wrapper, source = racing_driver.unpack(baseline['code'])
    kind = probe.get('kind','entry-speed')
    if kind == 'entry-speed':
        updated, hypothesis = _entry_speed(source, probe)
        change = 'Driver.prepare_pace'
        name = f"crossover-dry-entry-{probe['speed_percent']}"
    elif kind == 'launch-steering-lookahead':
        metres = probe['min_lookahead_m']
        updated = _launch_steering_lookahead(source, metres)
        hypothesis = f'Increase the wet launch steering lookahead floor to {metres:g} m to reduce outward drift.'
        change = 'Driver.act'
        name = f'crossover-{kind}-{metres}'
    else:
        amount = probe['lookahead_cs']
        name = f'crossover-{kind}-{amount}'
        seconds = amount / 100
        if kind == 'launch-gap':
            updated = _launch_gap(source,seconds)
            hypothesis = f'Wait for a rear car to threaten the launch safety gap within {seconds:g} s before escaping.'
        else:
            station = round(probe['station_m'],2)
            updated = _wet_corner_edge(source,station,seconds)
            hypothesis = f'Damp outward steering near the wet corner at {station:.2f} m using {seconds:g} s of projected drift.'
        change = 'Driver.act'
    return {'strategy': {**baseline['strategy'], 'name':name, 'thesis':hypothesis},
            'code': racing_driver.snapshot(wrapper, updated, racing_profiles.profiles(baseline['code']),base=baseline['code']),
            'experiment': {'lever': change, 'hypothesis': hypothesis, 'probe': probe,
                           'source': 'local_replay_probe'}}


def _entry_speed(source, probe):
    method = racing_driver.methods(source)['prepare_pace']
    index = next(i for i, statement in enumerate(method.body)
                 if isinstance(statement, ast.Assign) and ast.unparse(statement.targets[0]) == 'limits')
    station = round(probe['station_m'], 2)
    limit = round(probe['observed_speed_mps'] * probe['speed_percent'] / 100, 2)
    method.body[index:index] = ast.parse(f"""
if self.wet <= .05:
    stations = np.arange(self.count) * self.ds
    distance = (stations - {station} + self.length / 2) % self.length - self.length / 2
    approach = (distance >= -70.0) & (distance <= 20.0)
    squared = np.where(approach, np.minimum(squared, {limit} ** 2), squared)
""").body
    hypothesis = f'A dry entry target of {limit:.2f} m/s near {station:.2f} m may reduce outward drift.'
    updated = racing_driver.replace_method(source, 'prepare_pace', ast.unparse(method))
    return updated, hypothesis


def record(objective, probe, draft, review, manual_result):
    from coach.bundle import build
    path = result_path(objective, probe)
    path.parent.mkdir(parents=True, exist_ok=True)
    archive = path.with_suffix('.zip')
    blob = build('racing', draft['strategy'], draft['code'])
    digest = hashlib.sha256(blob).hexdigest()
    if review.get('bundle_sha256') and review['bundle_sha256'] != digest:
        raise ValueError('Saved Crossover probe differs from the tested package.')
    archive.write_bytes(blob)
    training._save(path, {'probe':probe, 'baseline_sha256':objective['baseline_sha256'],
                          'evaluator':objective['evaluator'],
                          'bundle_sha256':digest, 'archive':str(archive), 'review':review,
                          'status':manual_result['status'], 'reasons':manual_result['rejection_reasons']})
