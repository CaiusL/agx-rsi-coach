"""Align simulated and public winner movement at equal lap and track position."""

from bisect import bisect_right
from math import dist

from coach.racing_pace import number, wet_band


def _crossings(run, stations, length):
    crossings = {}
    samples = [r for r in run.get('samples', ()) if len(r) >= 10 and all(map(number, r[:6]))]
    # The starting grid can be before the line, with the last sector still
    # ahead even though the replay already labels the car as lap one.
    grid_approach = bool(samples and samples[0][0] <= .2 and samples[0][5] == 1 and samples[0][4] > length / 2)
    for before, after in zip(samples, samples[1:]):
        if grid_approach:
            if after[5] == 1 and after[4] > length / 2:
                continue
            grid_approach = False
        if before[5] != after[5] or not 0 < after[0] - before[0] <= .3 or after[4] <= before[4]:
            continue
        first = bisect_right(stations, before[4], 1, len(stations) - 1)
        last = bisect_right(stations, after[4], first, len(stations) - 1)
        for station in stations[first:last]:
            fraction = (station - before[4]) / (after[4] - before[4])
            crossings.setdefault((int(after[5]), station), [
                before[i] + fraction * (after[i] - before[i])
                if number(before[i]) and number(after[i]) else None for i in (0, 3, 6, 7, 8, 9, 1, 2)])
    times = run['result'].get('lap_crossings_s') or []
    for lap, elapsed in enumerate(times, 1):
        if number(elapsed):
            crossings[lap, length] = [elapsed, None, None, None, None, None]
            crossings[lap + 1, 0] = crossings[lap, length]
    crossings[1, 0] = [0., None, None, None, None, None]
    return crossings


def _comparable_wetness(values):
    return all(map(number, values)) and max(values) - min(values) <= .08 and wet_band(min(values)) == wet_band(max(values))


def comparison_status(passage, weather_through_s):
    if max(passage['own_exit_s'], passage['winner_exit_s']) > weather_through_s:
        return 'outside_weather_recording'
    return 'matched' if passage['matched_wetness'] else 'different_wetness'


def compare(run, ghost, length, stations=None, *, control_reference=False):
    """Rank observed time losses and report locally comparable passages separately."""
    if not number(length) or length <= 0:
        return None
    interior = range(250, int(length), 250) if stations is None else stations
    stations = [0, *sorted({s for s in interior if 0 < s < length}), length]
    bounds = list(zip(stations, stations[1:]))
    probes = {(start, end): [start + (end - start) * step / 4 for step in (1, 2, 3)]
              for start, end in bounds} if control_reference else {}
    marks = sorted(set(stations).union(station for group in probes.values() for station in group))
    own, winner = (_crossings(source, marks, length) for source in (run, ghost))
    laps = min(run['result']['completed_laps'] + 1, ghost['result']['completed_laps'])
    sections = []
    for start, end in bounds:
        passages = []
        for lap in range(1, laps + 1):
            crossings = [data.get((lap, mark)) for data in (own, winner) for mark in (start, end)]
            if any(row is None for row in crossings):
                continue
            a, b, c, d = crossings
            wet = [row[2] for row in crossings]
            line_gap = [dist(left[6:], right[6:]) if len(left) == len(right) == 8 else None
                        for left, right in ((a, c), (b, d))]
            passage = {'lap':lap, 'gap_s':(b[0] - a[0]) - (d[0] - c[0]), 'matched_wetness':_comparable_wetness(wet),
                       'own_exit_s':b[0], 'winner_exit_s':d[0],
                       'own_entry':a[1:6], 'own_exit':b[1:6], 'winner_entry':c[1:6], 'winner_exit':d[1:6],
                       'line_gap_m':line_gap}
            if control_reference:
                points = []
                for station in probes[start, end]:
                    left, right = own.get((lap, station)), winner.get((lap, station))
                    if left and right and _comparable_wetness([left[2], right[2]]):
                        points.append({'station_m':station, 'baseline':left[1:6], 'winner':right[1:6],
                                       'line_gap_m':dist(left[6:], right[6:])})
                passage['control_reference'] = points
            passages.append(passage)
        if passages:
            sections.append({'station_m':[start, end], 'gap_s':sum(row['gap_s'] for row in passages),
                             'matched_passages':sum(row['matched_wetness'] for row in passages), 'laps':passages})
    if not sections:
        return None
    return {'sections':sections, 'largest_sections':sorted(sections, key=lambda row:-row['gap_s']),
            'columns':['speed_mps','wetness','throttle','brake','steer']}
