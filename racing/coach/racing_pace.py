"""Compare public replay passages through the same parts of a circuit."""

import math
from statistics import median


WINNER_FINISH_TOLERANCE_S = 5.0


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def midpoint(bounds):
    return sum(bounds) / 2 if bounds and len(bounds) == 2 and all(map(number, bounds)) else None


def wet_band(value):
    return 'dry' if value <= .05 else 'damp' if value < .5 else 'wet'


class Passages:
    """Record clean passages between fixed station marks within a lap."""

    def __init__(self, length):
        self.length = length
        self.starts = {}
        self.sections = {}

    def observe(self, prior, current, start, end, wet):
        if not number(self.length) or self.length <= 250:
            return
        seat = current.get('seat')
        lap, after = current.get('lap'), current.get('s')
        before = prior.get('s')
        valid = (
            0 < end - start <= .2 and type(lap) is int and lap == prior.get('lap')
            and prior.get('status') == current.get('status') == 'racing'
            and prior.get('in_pit') is False and current.get('in_pit') is False
            and isinstance(current.get('compound'), str)
            and current['compound'] == prior.get('compound')
            and number(wet) and 0 <= wet <= 1
            and number(before) and number(after)
            and 0 <= before <= self.length and 0 <= after <= self.length
        )
        if not valid:
            self.starts.pop(seat, None)
            return

        # Include stationary or reversing time inside a section. Discard an
        # unfinished passage if the car reverses out of it.
        anchor = self.starts.get(seat)
        if anchor and after < anchor['station']:
            self.starts.pop(seat)
            anchor = None
        if anchor:
            anchor['min_wet'] = min(anchor['min_wet'], wet)
            anchor['max_wet'] = max(anchor['max_wet'], wet)
        mark = (int(before // 250) + 1) * 250
        if not before < mark <= after:
            return
        crossing = start + (end - start) * (mark - before) / (after - before)
        if anchor and anchor['lap'] == lap and anchor['station'] == mark - 250:
            self.sections.setdefault(seat, {}).setdefault((lap, mark - 250), {
                'seconds': crossing - anchor['crossing'],
                'min_wet': anchor['min_wet'], 'max_wet': anchor['max_wet'],
                'compound': current['compound'],
            })
        self.starts[seat] = {'station': mark, 'lap': lap, 'crossing': crossing,
                             'min_wet': wet, 'max_wet': wet}

    def compare(self, own, results, crossings, pit_timeline, designs):
        own_sections = self.sections.get(own, {})
        public_designs = {d['seat']: {k: v for k, v in d.items() if k != 'seat'} for d in designs or ()}
        own_design = public_designs.get(own)
        own_crossings = elapsed_by_lap(crossings.get(str(own), []))
        benchmarks = []
        for seat, result in sorted(results.items(), key=lambda item: item[1].get('final_position') or 99):
            position = result.get('final_position')
            if int(seat) == own or position not in (1, 2) or result.get('classified') is not True:
                continue
            design = public_designs.get(int(seat))
            complete_designs = own_design and design and None not in (*own_design.values(), *design.values())
            theirs = elapsed_by_lap(crossings.get(seat, []))
            same_laps = [
                {'completed_laps': lap, 'own_s': round(own_crossings[lap], 2),
                 'reference_s': round(theirs[lap], 2), 'deficit_s': round(own_crossings[lap] - theirs[lap], 2)}
                for lap in sorted(own_crossings.keys() & theirs.keys())
            ]
            sections = self.sections.get(int(seat), {})
            differences = {}
            matched_count = 0
            for key in own_sections.keys() & sections.keys():
                ours, reference = own_sections[key], sections[key]
                wetness = [sample[field] for sample in (ours, reference) for field in ('min_wet', 'max_wet')]
                if (ours['compound'] != reference['compound']
                        or max(wetness) - min(wetness) > .08
                        or wet_band(min(wetness)) != wet_band(max(wetness))):
                    continue
                _, station = key
                differences.setdefault(station, []).append(ours['seconds'] - reference['seconds'])
                matched_count += 1
            largest = sorted(
                ({'station_m': [s, s + 250], 'matched_laps': len(samples),
                  'median_deficit_s': round(median(samples), 2)} for s, samples in differences.items()),
                key=lambda row: (-row['median_deficit_s'], -row['matched_laps'], row['station_m'][0]),
            )
            benchmarks.append({
                'position': position, 'seat': int(seat), 'completed_laps': result.get('completed_laps'),
                'same_public_design': own_design == design if complete_designs else None,
                'pit_entries': sum(e['kind'] == 'pit_entry' for e in pit_timeline.get(seat, [])),
                'same_lap_crossings': same_laps,
                'matched_section_passages': matched_count,
                'largest_section_deficits': [row for row in largest if row['median_deficit_s'] > 0][:5],
            })
        return {
            'references': benchmarks,
            'own_pit_entries': sum(e['kind'] == 'pit_entry' for e in pit_timeline.get(str(own), [])),
            'limits': 'Compare equal lap crossings and 250 m sections on the same race lap and compound. '
                      'Matched sections exclude pits and require one weather band with at most 0.08 wetness spread. '
                      'Traffic, tyre temperature and racing line can still differ. Replay does not establish a safe target speed.',
        }


def elapsed_by_lap(segments):
    elapsed = {}
    for segment in segments:
        lap = segment.get('to_completed_laps')
        stamp = midpoint(segment.get('elapsed_from_lights_out_bounds_s'))
        if type(lap) is int and lap > 0 and stamp is not None:
            elapsed[lap] = stamp
    return elapsed


def _crossing(row):
    for key in ('control_line_crossing_s', 'finish_time_s'):
        value = row.get(key)
        if number(value) and value > 0:
            return value
    return None


def flag_timing(bounds, flag_s, *, reached=None):
    if (not isinstance(bounds, (tuple, list)) or len(bounds) != 2
            or not all(map(number, bounds)) or not 0 < bounds[0] <= bounds[1]):
        return {'status':'did_not_reach' if reached is False else 'unmeasured', 'gap_s':None}
    first, last = bounds
    status = 'before_flag' if last < flag_s else 'at_or_after_flag' if first >= flag_s else 'overlaps_flag'
    return {'status':status, 'lap_four_start_bounds_s':list(bounds), 'gap_s':round((first+last)/2-flag_s, 4)}


def same_lap_gaps(crossings, reference):
    return [round(elapsed - winner, 3) if number(elapsed) and number(winner) else None
            for elapsed, winner in zip(crossings, reference)]


def finish_target(winner_s, laps):
    return {'laps':laps, 'winner_s':winner_s, 'tolerance_s':WINNER_FINISH_TOLERANCE_S,
            'bounds_s':[winner_s - WINNER_FINISH_TOLERANCE_S, winner_s + WINNER_FINISH_TOLERANCE_S]}


def finish_comparison(target, laps, elapsed, finished):
    if not finished or laps != target['laps'] or not number(elapsed) or elapsed <= 0:
        return {'gap_s':None, 'within_target':False}
    lower, upper = target['bounds_s']
    return {'gap_s':round(elapsed - target['winner_s'], 3), 'within_target':lower <= elapsed <= upper}


def winner_flag(focus):
    """Measure the winner's pace at equal distance and their flag deadline."""
    public = focus.get('public_analysis') or {}
    match_id, seat = focus.get('match_id'), focus.get('seat')
    if (not match_id or type(seat) is not int or public.get('status') != 'verified'
            or (public.get('match_id'), public.get('our_seat', public.get('seat'))) != (match_id, seat)):
        return None
    winner_seat = public.get('winner_seat')
    winner = (public.get('field_results') or {}).get(str(winner_seat)) or {}
    track = (public.get('track') or {}).get('id')
    flag_s = _crossing(winner)
    winner_laps = winner.get('completed_laps')
    if (not track or type(winner_seat) is not int or flag_s is None or winner.get('final_position') != 1
            or winner.get('finish_event_position') != 1 or type(winner_laps) is not int or winner_laps < 4):
        return None
    own = public.get('our_result') or {}
    laps = own.get('completed_laps')
    exact = _crossing(own) if laps == 3 and own.get('race_status') == 'finished' else None
    all_segments = public.get('race_control_line_segments_by_seat') or {}
    segments = all_segments.get(str(seat)) or []
    bounds = [exact, exact] if exact is not None else next((row.get('elapsed_from_lights_out_bounds_s')
        for row in segments if row.get('from_completed_laps') == 2 and row.get('to_completed_laps') == 3), None)
    weather = (public.get('weather_by_phase') or {}).get('race') or {}
    conditions = set(weather.get('observed_conditions') or [])
    start, end, peak = (weather.get(k) for k in ('start','end','peak_wetness'))
    profiles = []
    if start == end and conditions == {start}:
        profiles = [start] if start in ('dry','damp','wet') else []
        if start == 'wet' and number(peak) and peak >= .975:
            profiles.append('saturated')
    elif start in ('dry','damp','wet') and end in ('dry','damp','wet') and start != end:
        order = ('dry','damp','wet')
        profiles = ['wetting' if order.index(start) < order.index(end) else 'drying']
    winner_crossings = elapsed_by_lap(all_segments.get(str(winner_seat)) or [])
    winner_crossings[winner_laps] = flag_s
    reference = [winner_crossings.get(lap) for lap in range(1, winner_laps + 1)]
    own_crossings = elapsed_by_lap(segments)
    if type(laps) is int and laps > 0 and own.get('race_status') == 'finished' and (own_finish := _crossing(own)) is not None:
        own_crossings[laps] = own_finish
    own_elapsed = [own_crossings.get(lap) for lap in range(1, min(winner_laps, max(own_crossings, default=0)) + 1)]
    official = flag_timing(bounds, flag_s, reached=laps >= 3 if type(laps) is int else None)
    official['winner_pace_gaps_s'] = same_lap_gaps(own_elapsed, reference)
    target = finish_target(flag_s, winner_laps)
    official['finish_comparison'] = finish_comparison(target, laps, _crossing(own), own.get('race_status') == 'finished')
    return {'match_id':match_id, 'track':track, 'winner_seat':winner_seat, 'finish_s':flag_s,
            'winner_crossings_s':reference, 'finish_target':target, 'profiles':profiles, 'official':official}


def simulated_flag(row, benchmark):
    if (row.get('track') != benchmark['track']
            or row.get('profile') not in benchmark['profiles']):
        return None
    crossings = row.get('lap_crossings_s') or []
    bounds = [crossings[2]] * 2 if len(crossings) >= 3 else None
    laps = row.get('completed_laps')
    timing = flag_timing(bounds, benchmark['finish_s'], reached=laps >= 3 if type(laps) is int else None)
    if reference := benchmark.get('winner_crossings_s'):
        timing['winner_pace_gaps_s'] = same_lap_gaps(crossings, reference)
    if target := benchmark.get('finish_target'):
        timing['finish_comparison'] = finish_comparison(target, laps, row.get('elapsed_s'),
                                                        row.get('clean') is True and row.get('end') == 'finished')
    return timing
