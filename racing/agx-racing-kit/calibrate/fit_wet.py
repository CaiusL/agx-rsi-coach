"""Fit a student's wetness -> observed lateral-acceleration envelope.

Uses only the student's own positions, speeds, weather and tyre labels.
No example coefficient is a match-engine parameter.
"""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path

import numpy as np


def fit(path, *, bin_width=0.05, min_samples=20, quantile=0.9, min_speed=10.0):
    """Group corner samples by track, tyre and track wetness.

    Three consecutive observed XY positions define a circumcircle curvature at
    the middle observation. Its speed squared times absolute curvature is an
    effective lateral-demand proxy, not an identified tyre-friction limit.

    Args:
        path: Student JSONL export, or the included sanitized observation excerpt.
        bin_width: Student-selected wetness bin width, in (0, 1].
        min_samples: Minimum accepted corner samples per bin.
        quantile: Student-selected envelope quantile, in (0, 1].
        min_speed: Student-selected minimum speed to omit launch/stop manoeuvres.

    Returns:
        JSON-compatible grouped empirical curves with counts and coverage.
    """
    if not 0 < bin_width <= 1 or not 0 < quantile <= 1 or min_samples < 3 or not math.isfinite(min_speed) or min_speed <= 0:
        raise ValueError('Invalid bin width, quantile or minimum sample count')
    histories, bins = defaultdict(list), defaultdict(list)
    decisions = samples_read = 0
    export_seat = None
    with Path(path).open() as stream:
        for line in stream:
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            if row.get('type') == 'metadata':
                export_seat = row.get('seat')
                continue
            if (row.get('type', 'decision') != 'decision'
                    or type(row.get('seat')) is not int or row['seat'] < 0
                    or (export_seat is not None and row['seat'] != export_seat)
                    or not isinstance(row.get('observation'), dict)):
                continue
            samples_read += 1
            o = row.get('observation', {})
            car = o.get('self', {})
            key = (row.get('leg', 0), row.get('seat', 0), o.get('phase'),
                   o.get('track_length_m'), car.get('compound'))
            history = histories[key]
            values = [o.get('time'), car.get('x'), car.get('y'), car.get('speed_mps'),
                      o.get('weather', {}).get('track_wetness'), o.get('track_length_m')]
            if (row.get('fault') or car.get('pit_state', 0) != 0
                    or car.get('status', 'racing') != 'racing'
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in values)
                    or not 0 <= values[4] <= 1 or values[5] <= 0):
                history.clear()
                continue
            decisions += 1
            # Sampling choices for this educational fitter, not sporting limits.
            sample = (values[0], np.array(values[1:3]), values[3], values[4])
            if history and not 0 < sample[0]-history[-1][0] < 1:
                history.clear()
            history.append(sample)
            if len(history) < 3:
                continue
            first, middle, last = history[-3:]
            del history[:-2]
            a, b = middle[1]-first[1], last[1]-middle[1]
            lengths = (np.linalg.norm(a), np.linalg.norm(b), np.linalg.norm(a+b))
            if min(lengths) <= 0.01 or middle[2] < min_speed:
                continue
            curvature = 2*abs(a[0]*b[1]-a[1]*b[0])/math.prod(lengths)
            if curvature < 0.0001:
                continue
            lateral = middle[2]**2*curvature
            group = (values[5], str(car.get('compound', 'unknown')))
            index = min(int(middle[3]/bin_width), math.ceil(1/bin_width)-1)
            bins[group, index].append((middle[3], lateral))
    grouped = defaultdict(list)
    for (group, index), samples in sorted(bins.items()):
        if len(samples) < min_samples:
            continue
        wetness, lateral = np.asarray(samples).T
        grouped[group].append(dict(wetness=float(np.median(wetness)),
            wetness_min=float(wetness.min()), wetness_max=float(wetness.max()),
            bin=[index*bin_width, min(1, (index+1)*bin_width)], samples=len(samples),
            lateral_mps2=float(np.quantile(lateral, quantile))))
    curves = [dict(track_length_m=length, compound=compound, points=points)
              for (length, compound), points in sorted(grouped.items())]
    if samples_read == 0:
        raise ValueError('No decision samples; use your seat\'s training.jsonl with an object observation '
                         '(type="decision" or no type). / 未读到决策样本：请核对本人 seat 与对象类型的 observation')
    if not curves:
        raise ValueError('No supported corner bins; collect more own observations or inspect sampling choices')
    return dict(schema_version='student-wet-envelope-v1', approximation=True,
        proxy='speed_mps squared times observed XY path curvature; lateral demand in m/s^2',
        choices=dict(bin_width=bin_width, min_samples=min_samples, quantile=quantile, min_speed=min_speed),
        decisions=decisions, curves=curves,
        note='Student empirical envelopes, not engine coefficients or proven grip limits. '
             'Speed choice, line, tyres, load and damage confound this fit. '
             'No dry or out-of-range extrapolation; validate on held-out matches.')


def lateral_at(fitted, track_length_m, compound, wetness):
    """Interpolate one supported student curve, refusing extrapolation."""
    if type(wetness) not in (int, float) or not math.isfinite(wetness) or not 0 <= wetness <= 1:
        raise ValueError('Supply track wetness in [0, 1]')
    curves = [c for c in fitted['curves'] if c['compound'] == compound
              and abs(c['track_length_m']-track_length_m) < 1]
    if len(curves) != 1:
        raise ValueError('Select a single matching track and compound curve')
    points = curves[0]['points']
    if len(points) < 2 or not points[0]['wetness'] <= wetness <= points[-1]['wetness']:
        raise ValueError('Wetness outside supported interpolation range; collect more own logs')
    return float(np.interp(wetness, [p['wetness'] for p in points],
                           [p['lateral_mps2'] for p in points]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('training', type=Path)
    parser.add_argument('--output', type=Path, default=Path('wet-fitted.json'))
    parser.add_argument('--bin-width', type=float, default=0.05)
    parser.add_argument('--min-samples', type=int, default=20)
    parser.add_argument('--quantile', type=float, default=0.9)
    parser.add_argument('--min-speed', type=float, default=10.0)
    args = parser.parse_args()
    try:
        result = fit(args.training, bin_width=args.bin_width,
                     min_samples=args.min_samples, quantile=args.quantile, min_speed=args.min_speed)
    except ValueError as error:
        parser.error(str(error))
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(json.dumps(result, allow_nan=False))
