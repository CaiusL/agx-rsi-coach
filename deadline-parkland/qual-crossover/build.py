"""Transfer a Crossover qualifying-only grip policy into an e32 descendant."""
import argparse
from copy import copy
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
E32 = ROOT / 'state/training/racing-pace-trials/podium-all-maps/highland-upstream-queue-pass-later-laps.zip'

ANCHOR = b"    key = (qualified_grip, c['compound'],"
HIGHLAND = b"    if qualified_grip and self.gg_active:"
CROSSOVER = b"""    crossover_qualifying = (self.phase == 'qualifying' and abs(self.length - 5803.167) < .1
                            and c['distance'] > 0. and 135. <= c['s'] <= 4775.
                            and min(c['tyre_temp_c']) >= 44.)
    qualified_grip = qualified_grip or crossover_qualifying
"""
RESERVE = b"""    if crossover_qualifying and self.gg_active:
        # Carry braking reserve into both reversals of the tight inner chicane.
        nodes = np.arange(self.count) * self.ds
        reserve = np.interp(nodes, (2570., 2685., 2820., 2910.), (0., 1., 1., 0.), left=0., right=0.)
        squared *= (1. - .12 * reserve) ** 2
"""


def apply(source, guard):
    assert source.count(ANCHOR) == source.count(HIGHLAND) == 1
    crossover = CROSSOVER
    saturated = {'sat93': b'.72', 'sat90': b'.60', 'sat86': b'.44', 'sat82': b'.28',
                 'sat77': b'.08', 'cold90': b'.60'}
    if guard in ('chicane', 'linked', 'nominal', 'cold') or guard in saturated:
        crossover = crossover.replace(b"and min(c['tyre_temp_c']) >= 44.)", b"""and min(c['tyre_temp_c']) >= 44.
                            and not 2560. <= c['s'] <= 2900.)""")
    if guard in ('linked', 'nominal'):
        crossover = crossover.replace(b"135. <= c['s'] <= 4775.", b"(0. <= c['s'] <= 4940. or 5380. <= c['s'])")
        crossover = crossover.replace(b">= 44.", b">= 53.")
    if guard == 'nominal':
        crossover = crossover.replace(b"and c['distance'] > 0.", b"and c['distance'] > 0. and self.wet >= .20")
    protect = RESERVE if guard == 'reserve' else b''
    source = source.replace(ANCHOR, crossover + ANCHOR).replace(
        HIGHLAND, protect + b'    if highland_qualifying and qualified_grip and self.gg_active:')
    if guard in saturated:
        lookup = b"    blend = self.wet * 4 - band"
        assert source.count(lookup) == 1
        ceiling = saturated[guard]
        adjustment = (
            b"\n    if crossover_qualifying and self.wet >= .90 and min(c['tyre_temp_c']) >= 55.:"
            b"\n        blend = min(blend, " + ceiling + b")")
        source = source.replace(lookup, lookup + adjustment)
    if guard in ('cold', 'cold90'):
        anchor = b'    self.base_squared = squared.copy()'
        assert source.count(anchor) == 1
        cold_entry = b"""    if (self.phase == 'qualifying' and abs(self.length - 5803.167) < .1
            and self.wet >= .85 and min(c['tyre_temp_c']) < 48.):
        nodes = np.arange(self.count) * self.ds
        cold_chicane = np.interp(nodes, (2620., 2700., 2730., 2770., 2860.),
                                 (100., 15., 10.5, 10.5, 100.), left=100., right=100.)
        final_chicane = np.interp(nodes, (5080., 5192., 5225., 5295., 5380.),
                                  (100., 16., 13., 13., 100.), left=100., right=100.)
        squared = np.minimum(squared, np.minimum(cold_chicane, final_chicane) ** 2)
"""
        source = source.replace(anchor, cold_entry + anchor)
    return source


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', type=Path, default=E32)
    parser.add_argument('--guard', choices=('probe', 'chicane', 'reserve', 'linked', 'nominal',
                                             'sat93', 'sat90', 'sat86', 'sat82', 'sat77', 'cold', 'cold90'), default='chicane')
    args = parser.parse_args()
    assert args.base.resolve() != args.output.resolve()
    with ZipFile(args.base) as source, ZipFile(args.output, 'w') as bundle:
        for member in source.infolist():
            content = source.read(member)
            if member.filename == 'formula_pace.py':
                content = apply(content, args.guard)
                compile(content, member.filename, 'exec')
            bundle.writestr(copy(member), content)
