"""Construct the bounded Parkland pit experiment from an exact reviewed driver."""

import ast
import hashlib

from coach import racing_catalog, racing_driver, racing_profiles
from coach.omlx import OmlxError
from coach.racing_pace import number
from coach.strategies import effective_racing_book


CATALOG_ID = 'parkland_pit_timing'
PARKLAND_LENGTH_M = 5795.843
# AST hash of the reviewed Driver.pit in the archived active driver. Comments
# and formatting changes do not affect the hash. Modified behavior does.
PIT_AST_SHA256 = '48158d5300aa1e23e1fa5e8e9a67281d7f2bd551346ca96e8e64dfe53f8da90e'


def _reviewed(node):
    return node is not None and hashlib.sha256(
        ast.dump(node, include_attributes=False).encode()
    ).hexdigest() == PIT_AST_SHA256


def supports(code):
    """Check whether the reviewed insertion point still has its old semantics."""
    try:
        return _reviewed(racing_driver.methods(racing_driver.unpack(code)[1]).get('pit'))
    except (ValueError, SyntaxError, StopIteration):
        return False


def _observations(focus, book):
    trace = focus.get('training') or {}
    if (trace.get('status') != 'verified' or trace.get('match_id') != focus.get('match_id')
            or trace.get('seat') != focus.get('seat')):
        raise OmlxError('The Parkland trial requires verified own-seat inputs.')
    card = racing_catalog.evidence(focus)['entries'][CATALOG_ID]
    observed = card['observations']
    if card['status'] != 'eligible' or observed.get('own_stop_completed_laps_at_entry') != 1:
        raise OmlxError('Need a verified Parkland stop on lap 1 and a relevant later-stop comparison.')
    effective = effective_racing_book(book, 'parkland')
    stops = effective.get('stops') or []
    if len(stops) != 1 or stops[0].get('lap') != 1:
        raise OmlxError('The reviewed trial starts from one scheduled Parkland lap-1 stop.')
    public = focus['public_analysis']
    length = (public.get('track') or {}).get('length_m')
    if not number(length) or abs(length - PARKLAND_LENGTH_M) > .1:
        raise OmlxError('The public Parkland circuit has changed since the trial review.')
    winner = (public.get('field_results') or {}).get(str(public.get('winner_seat'))) or {}
    finish = winner.get('control_line_crossing_s')
    transit = observed.get('pit_lane_elapsed_s')
    if (winner.get('completed_laps') != 4 or not number(finish) or finish <= 0
            or not number(transit) or transit <= 0):
        raise OmlxError('The clock guard needs the observed four-lap winner and pit transit.')
    flag_seconds = 7200 * 4 / (int(305000 // length) + 1)
    return round(min(finish, flag_seconds), 3), round(max(40., transit + 5.), 3)


def propose(book, code, focus):
    """Defer only the eligible first stop and retain the original dry fallback."""
    wrapper, source = racing_driver.unpack(code)
    method = racing_driver.methods(source).get('pit')
    if not _reviewed(method):
        raise OmlxError('Driver.pit no longer matches the reviewed Parkland trial source.')
    latest_safe, pit_budget = _observations(focus or {}, book)
    body = f"""
request = self.s > 0 and distance <= stop.get('request_ahead_m', 150)
if (request and abs(self.length - {PARKLAND_LENGTH_M!r}) <= .1
        and type(o.get('track_length_m')) in (int, float)
        and abs(o.get('track_length_m', 0) - {PARKLAND_LENGTH_M!r}) <= .1
        and o['laps_total'] == 4 and required and not wet
        and c['lap'] == stop['lap'] == 1 and c['pit_stops'] == 0
        and max(c['tyre_wear']) < .35 and c.get('status') == 'racing'
        and not c.get('front_sliding', True) and not c.get('rear_sliding', True)
        and c.get('speed_mps', 0) >= 25 and abs(c.get('heading_error', 1.)) < .18
        and self.length < self.s < 2 * self.length):
    phase_tick = o.get('phase_tick')
    if (type(phase_tick) is int and phase_tick > 0
            and all(abs(r['gap_m']) >= 45 and type(r.get('lap')) is int and r['lap'] < c['lap'] + 2
                    for r in self.rivals)):
        elapsed = phase_tick / 60.
        estimated_lap = elapsed * self.length / self.s
        # Reserve 25% extra lap time, pit transit and time to use the new tyres.
        # The past matched winner is a conservative reference, not a forecast.
        if elapsed + 1.25 * estimated_lap + {pit_budget!r} + 8. <= {latest_safe!r}:
            self.diagnostic['pit_timing_deferred'] = True
            # Preserve the original approach cap even when declining entry.
            return False, compound
return request, compound
"""
    method.body[-1:] = ast.parse(body).body
    new_source = racing_driver.replace_method(source, 'pit', ast.unparse(method))
    candidate = {
        **book,
        'name': 'parkland-pit-delay-trial-01',
        'thesis': 'Defer an eligible healthy Parkland pit request by one lap, with the existing dry fallback.',
    }
    experiment = {
        'lever': 'Driver.pit',
        'catalog_id': CATALOG_ID,
        'catalog_scope': {'track_id': 'parkland', 'stop_lap': 2},
        'why_this_lever': 'The verified early stop and equal-distance P2 comparison support a single timing test.',
        'dry_hypothesis': 'An eligible healthy car can defer the first request and still take the original second-compound stop on lap 2.',
        'wet_hypothesis': 'If a wet waiver becomes observable during the extra lap, the original waiver logic can cancel the scheduled stop.',
        'uncertainty': 'The clock guard uses historical timing with reserves. The next lap, traffic and flag timing may differ.',
        'falsifier': 'A comparable run misses the required dry stop, worsens reliability, or fails to reduce equal-distance pit-interval loss.',
        'simulation_effect_s': None,
    }
    return candidate, racing_driver.snapshot(wrapper, new_source, racing_profiles.profiles(code),base=code), experiment
