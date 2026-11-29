"""Conservative, auditable same-lap timing evidence for recorded-field replays.

Times are seconds from race lights-out; lap is one-based.  Samples are either
runner arrays [time,x,y,speed,station,lap,...] or dictionaries with keys
``time_s``, ``x_m``, ``y_m``, ``speed_mps``, ``station_m``, ``lap``, ``n_m``
and ``peers`` (seat strings mapped to signed ``gap_m`` and ``dn_m``).  Array
samples provide crossings but cannot by themselves establish local fidelity.

The caller must verify source identities and pass the verified raced and parent
SHA-256s. Caps are explicit provisional engineering tolerances, not measured
physics-error guarantees.  A missing measurement is inconclusive, never a win.
"""
import math


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _normalize(samples, length):
    result = []
    for row in samples:
        if isinstance(row, (list, tuple)) and len(row) >= 6:
            row = dict(zip(('time_s', 'x_m', 'y_m', 'speed_mps', 'station_m', 'lap'), row[:6]))
        if not isinstance(row, dict):
            raise ValueError('Invalid sample.')
        for key in ('time_s', 'x_m', 'y_m', 'speed_mps', 'station_m', 'lap'):
            if not _finite(row.get(key)):
                raise ValueError('Missing or non-finite sample field: ' + key)
        if int(row['lap']) != row['lap'] or row['lap'] < 1 or not 0 <= row['station_m'] < length:
            raise ValueError('Invalid lap or station.')
        if result and row['time_s'] <= result[-1]['time_s']:
            raise ValueError('Sample times must strictly increase.')
        result.append(row)
    if len(result) < 2:
        raise ValueError('Insufficient samples.')
    return result


def _cross(samples, lap, station, length, max_interval):
    target = (lap - 1) * length + station
    matches = []
    for a, b in zip(samples, samples[1:]):
        d0 = (a['lap'] - 1) * length + a['station_m']
        d1 = (b['lap'] - 1) * length + b['station_m']
        if d0 <= target < d1:
            dt = b['time_s'] - a['time_s']
            if dt > max_interval:
                raise ValueError('Crossing is bounded by a sampling gap.')
            f = (target - d0) / (d1 - d0)
            row = {'time_s': a['time_s'] + f * dt, 'interval_s': dt}
            for key in ('x_m', 'y_m', 'speed_mps', 'n_m'):
                if _finite(a.get(key)) and _finite(b.get(key)):
                    row[key] = a[key] + f * (b[key] - a[key])
            row['peers'] = {}
            row['incomplete_near_peers'] = []
            pa, pb = a.get('peers', {}), b.get('peers', {})
            if isinstance(pa, dict) and isinstance(pb, dict):
                for seat in pa.keys() ^ pb.keys():
                    observation = pa.get(seat, pb.get(seat))
                    if not isinstance(observation, dict) or not _finite(observation.get('gap_m')) or abs(observation['gap_m']) <= 100:
                        row['incomplete_near_peers'].append(str(seat))
                for seat in pa.keys() & pb.keys():
                    if all(isinstance(p, dict) and all(_finite(p.get(k)) for k in ('gap_m', 'dn_m')) for p in (pa[seat], pb[seat])):
                        row['peers'][str(seat)] = {k: pa[seat][k] + f * (pb[seat][k] - pa[seat][k]) for k in ('gap_m', 'dn_m')}
                    else:
                        row['incomplete_near_peers'].append(str(seat))
            matches.append(row)
    if not matches:
        raise ValueError('Missing same-lap marker crossing.')
    if len(matches) != 1:
        raise ValueError('Ambiguous same-lap marker crossing.')
    return matches[0]


def _finish_cross(samples, lap, length, max_interval, finish):
    """Use the runner's exact race-clock lap event when capture ends at finish.

    The caller must bind these fields directly to the same simulator result,
    not to user-provided timing claims. This path is limited to lap four.
    """
    if lap != 4 or not isinstance(finish, dict) or finish.get('end') != 'finished' or finish.get('completed_laps') != lap:
        raise ValueError('Missing trusted completed fourth-lap finish event.')
    crossing = finish.get('time_s')
    last = samples[-1]
    if not _finite(crossing) or last['lap'] != lap:
        raise ValueError('Finish event does not follow the final lap sample.')
    dt = crossing - last['time_s']
    if not 0 <= dt <= max_interval + 1 / 60:
        raise ValueError('Finish event is not adjacent to the final sample.')
    # A car close to the start line must plausibly cover the remaining distance
    # in the measured interval; allow 2 m for sampling/projection resolution.
    if length - last['station_m'] > max(0., last['speed_mps']) * dt + 2.:
        raise ValueError('Final sample is too far from the finish line.')
    return {'time_s': crossing, 'interval_s': dt, 'source': 'simulator_lap_crossing'}


def _residual(a, b):
    if 'n_m' not in a or 'n_m' not in b:
        raise ValueError('Missing local lateral observation.')
    if a.get('incomplete_near_peers') or b.get('incomplete_near_peers'):
        raise ValueError('A nearby peer is missing from a crossing bracket.')
    seats = {s for s in a['peers'].keys() | b['peers'].keys()
             if (s in a['peers'] and abs(a['peers'][s]['gap_m']) <= 100)
             or (s in b['peers'] and abs(b['peers'][s]['gap_m']) <= 100)}
    if any(s not in a['peers'] or s not in b['peers'] for s in seats):
        raise ValueError('Nearby observed peer identities do not match.')
    if not seats:
        raise ValueError('Missing matched nearby peer observations.')
    return {'clock_s': abs(a['time_s'] - b['time_s']),
            'position_m': math.hypot(a['x_m'] - b['x_m'], a['y_m'] - b['y_m']),
            'speed_mps': abs(a['speed_mps'] - b['speed_mps']),
            'lateral_m': abs(a['n_m'] - b['n_m']),
            'peer_gap_m': max(abs(a['peers'][s]['gap_m'] - b['peers'][s]['gap_m']) for s in seats),
            'peer_lateral_m': max(abs(a['peers'][s]['dn_m'] - b['peers'][s]['dn_m']) for s in seats),
            'matched_peers': sorted(seats)}


def evaluate_timing_case(parent_samples, candidate_samples, recorded_samples, spec):
    """Recompute paired crossings and measured raced-parent calibration.

    ``spec`` requires track_length_m, lap, pre_station_m, post_station_m,
    next_lap, next_station_m, next_line_kind, calibration_stations_m,
    max_sample_interval_s, caps, rationale, parent_sha256 and raced_sha256.
    Optional trusted_finish_crossings maps parent/candidate to same-run result
    event dictionaries with time_s, completed_laps and end. The caller must
    bind these to the simulator output and verify its race-clock domain.
    A control line also requires control_line_description identifying its fixed
    track location. Calibration stations must bracket the maneuver (pre and
    post); comparisons are absolute race-clock times, never lap-relative.
    """
    out = {'status': 'inconclusive', 'ok': False}
    try:
        length, lap = spec['track_length_m'], spec['lap']
        pre, post, nxt, next_lap = (spec[k] for k in ('pre_station_m', 'post_station_m', 'next_station_m', 'next_lap'))
        interval = spec['max_sample_interval_s']
        if not all(_finite(v) for v in (length, lap, pre, post, nxt, next_lap, interval)) or length <= 0 or interval <= 0:
            raise ValueError('Invalid marker geometry or sample interval.')
        if int(lap) != lap or int(next_lap) != next_lap or lap < 1 or not (0 <= pre < post < length) or not 0 <= nxt < length:
            raise ValueError('Invalid same-lap maneuver markers.')
        if (next_lap - 1) * length + nxt <= (lap - 1) * length + post:
            raise ValueError('Next timing line must follow the post-conflict marker.')
        kind = spec['next_line_kind']
        if kind == 'lap_line':
            if nxt != 0 or next_lap != lap + 1:
                raise ValueError('Lap line must be the next lap start.')
        elif kind != 'control_line' or next_lap != lap or not str(spec.get('control_line_description', '')).strip():
            raise ValueError('Next timing line needs a defined physical control line.')
        calibration = spec['calibration_stations_m']
        if not isinstance(calibration, list) or len(calibration) < 2 or pre not in calibration or post not in calibration or any(not _finite(s) or not pre <= s <= post for s in calibration):
            raise ValueError('Calibration must cover pre- and post-conflict markers.')
        if not spec.get('parent_sha256') or spec['parent_sha256'] != spec.get('raced_sha256'):
            raise ValueError('Exact parent is not the verified recorded driver; calibration is inconclusive.')
        if not isinstance(spec.get('rationale'), str) or not spec['rationale'].strip():
            raise ValueError('Explicit provisional calibration-cap rationale is required.')
        keys = ('clock_s', 'position_m', 'speed_mps', 'lateral_m', 'peer_gap_m', 'peer_lateral_m')
        caps = spec['caps']
        if not isinstance(caps, dict) or any(not _finite(caps.get(k)) or caps[k] < 0 for k in keys):
            raise ValueError('Calibration caps must be finite and nonnegative.')
        parent, candidate, recorded = (_normalize(s, length) for s in (parent_samples, candidate_samples, recorded_samples))
        cal = []
        for station in sorted(set(calibration)):
            p = _cross(parent, lap, station, length, interval)
            r = _cross(recorded, lap, station, length, interval)
            residual = _residual(p, r)
            cal.append({'station_m': station, 'parent': p, 'recorded': r, 'residual': residual})
        out['calibration'] = cal
        if any(row['residual'][key] > caps[key] for row in cal for key in keys):
            raise ValueError('Recorded parent fidelity exceeds a declared calibration cap.')
        start_p = _cross(parent, lap, pre, length, interval)
        start_c = _cross(candidate, lap, pre, length, interval)
        start_residual = _residual(start_p, start_c)
        out['start_residual'] = start_residual
        if any(start_residual[key] > caps[key] for key in keys):
            raise ValueError('Paired approaches do not match within declared caps.')
        marks = [('post_conflict', lap, post), ('next_line', next_lap, nxt)]
        crossings = {}
        for name, mlap, station in marks:
            def crossing(samples, arm):
                try:
                    return _cross(samples, mlap, station, length, interval)
                except ValueError as exc:
                    if (str(exc) != 'Missing same-lap marker crossing.'
                            or name != 'next_line' or kind != 'lap_line' or lap != 4):
                        raise
                    return _finish_cross(samples, lap, length, interval, spec.get('trusted_finish_crossings', {}).get(arm))
            a = crossing(parent, 'parent')
            b = crossing(candidate, 'candidate')
            crossings[name] = {'lap': mlap, 'station_m': station, 'parent': a, 'candidate': b,
                               'gain_s': a['time_s'] - b['time_s']}
        out['crossings'] = crossings
        # Absolute raced-parent drift plus a conservative one-sample interval
        # for each arm. It is empirical local evidence, not a global bound.
        error = max(row['residual']['clock_s'] for row in cal)
        sampling = max([row['parent']['interval_s'] for row in cal] + [row['recorded']['interval_s'] for row in cal] + [c[k]['interval_s'] for c in crossings.values() for k in ('parent', 'candidate')])
        out['timing_uncertainty_s'] = error + 2 * sampling
        out['uncertainty_basis'] = {'max_calibration_clock_residual_s': error, 'max_sample_interval_s': sampling,
                                    'note': 'Empirical local uncertainty; fixed rivals and model error remain limitations.'}
        out['ok'] = all(c['gain_s'] > out['timing_uncertainty_s'] for c in crossings.values())
        out['status'] = 'gain_supported' if out['ok'] else 'gain_not_demonstrated'
        out['reason'] = ('Gain exceeds empirical local uncertainty at both downstream markers.' if out['ok'] else
                         'Gain does not exceed empirical local uncertainty at both downstream markers.')
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        out['reason'] = str(exc)
    return out
