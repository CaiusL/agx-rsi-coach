"""Historical own-seat FPS visibility timing for the planner, independent of acceptance."""
from collections import defaultdict
import statistics


LIMIT = ('Seconds from the first recorded live decision of the phase. Quantiles of first visibility use '
         'only rounds with an observed opponent. No-contact rounds are censored when alive phase observations end. '
         'A visibility spell is measured between contiguous visible samples. These times depend on this seat’s '
         'camera, route and survival. Enemy arrival, hidden sight and alternative utility outcomes are unobserved.')


def _quartiles(samples):
    if not samples:
        return None
    quartiles = statistics.quantiles(samples, n=4, method='inclusive') if len(samples) > 1 else samples * 3
    return {k: round(v / 60, 2) for k, v in zip(('p25', 'p50', 'p75'), quartiles)}


class VisibilityTiming:
    def __init__(self):
        self.phases = {}
        self.previous = None

    def step(self, observation):
        side = observation.get('side')
        tick = observation.get('round_tick')
        round_index = observation.get('round_index')
        if (observation.get('phase') != 'live' or side not in ('attack', 'defend')
                or type(tick) is not int or type(round_index) is not int):
            self.previous = None
            return
        phase = 'planted' if (observation.get('bomb') or {}).get('state') == 'planted' else 'preplant'
        key = round_index, side, phase
        row = self.phases.setdefault(key, {'start': tick, 'alive': False, 'alive_ticks': 0,
                                          'first': None, 'spell_ticks': 0, 'closed': False})
        alive = (observation.get('me') or {}).get('alive') is True
        visible = alive and bool(observation.get('visible'))
        if alive:
            row['alive'] = True
        prior = self.previous
        adjacent = bool(prior and prior[0] == key and 0 < tick - prior[1] <= 12)
        if adjacent and alive and prior[2]:
            row['alive_ticks'] += tick - prior[1]
        if visible and row['first'] is None:
            row['first'] = tick
        elif row['first'] is not None and not row['closed']:
            if adjacent and visible and prior[3]:
                row['spell_ticks'] += tick - prior[1]
            else:
                row['closed'] = True
        self.previous = (key, tick, alive, visible)

    def summary(self, verified, map_id):
        groups = defaultdict(list)
        for (_, side, phase), row in self.phases.items():
            if row['alive']:
                groups[side + '_' + phase].append(row)
        cohorts = {}
        for key, rows in groups.items():
            observed = [r for r in rows if r['first'] is not None]
            missing = [r['alive_ticks'] for r in rows if r['first'] is None]
            cohorts[key] = {'alive_rounds': len(rows), 'visible_rounds': len(observed),
                            'no_visible_rounds': len(missing),
                            'first_visible_s': _quartiles([r['first'] - r['start'] for r in observed]),
                            'first_visible_spell_s': _quartiles([r['spell_ticks'] for r in observed]),
                            'no_visible_alive_observed_s': _quartiles(missing)}
        return {'status': 'observed' if cohorts else 'unavailable', 'match_id': verified.get('match_id'),
                'seat': verified.get('seat'), 'trace_sha256': verified.get('sha256'), 'map_id': map_id,
                'cohorts': cohorts, 'limits': LIMIT}


def evidence(focus):
    trace = focus.get('training') or {}
    public = focus.get('public_analysis') or {}
    timing = (public.get('own_observed') or {}).get('first_visible_timing') or {}
    if (timing.get('status') == 'observed' and public.get('status') == trace.get('status') == 'verified'
            and timing.get('match_id') == trace.get('match_id') == public.get('match_id') == focus.get('match_id')
            and type(focus.get('seat')) is int and timing.get('seat') == trace.get('seat') == public.get('our_seat') == focus['seat']
            and timing.get('trace_sha256') and timing['trace_sha256'] == trace.get('sha256')
            and timing.get('map_id') and timing['map_id'] == (public.get('map') or {}).get('id')):
        return timing
    return {'status': 'unavailable', 'reason': 'Waiting for exact-match, map and own-seat visibility timing.'}
