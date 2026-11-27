"""Package the existing Parkland guards with independently selected pack logic."""
import argparse
from copy import copy
import io
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'state/training/racing-pace-trials/podium-all-maps'
SAFE = ASSETS / 'qualifying-only-common.zip'
START = ASSETS / 'highland-upstream-queue-pass-later-laps.zip'


def block(source, begin, end):
    assert source.count(begin) == 1, begin
    left = source.index(begin)
    right = source.index(end, left)
    return source[left:right]


def replace_once(source, old, new):
    assert source.count(old) == 1, old
    return source.replace(old, new, 1)


def build(source, output, pack='off', s_bend='off'):
    with ZipFile(source) as candidate, ZipFile(SAFE) as safe, ZipFile(START) as e32:
        out = io.BytesIO()
        with ZipFile(out, 'w') as bundle:
            for member in candidate.infolist():
                name = member.filename
                content = candidate.read(member)
                if name == 'pass_review.py':
                    begin = b"    front = min((r for r in self.rivals if 0 < r['gap_m'] < 100"
                    end = b"    if front and o['tick'] >= self.cooldown:\n"
                    old = block(content, begin, end)
                    pack_source = safe if pack == 'off' else e32
                    new = block(pack_source.read(name), begin, end)
                    if pack in ('lt12', 'lt40', 'medium'):
                        marker = b"and o['tick'] >= self.cooldown and 25. <= self.v <= 75."
                        threshold = b'.40' if pack == 'lt40' else b'.12'
                        gate = b' and self.wet < ' + threshold
                        if pack == 'medium':
                            gate += b" and c['compound'] == 'medium' and c['pit_stops'] > 0"
                        new = replace_once(new, marker, marker + gate)
                    content = replace_once(content, old, new)
                if s_bend == 'off' and name == 'formula_driver.py':
                    begin = b"                and 1010. <= c['s'] <= 1190. and self.wet < .05"
                    end = b"        dx, dy = (x - c['x'], y - c['y'])"
                    variant = e32.read(name)
                    old = block(variant, begin, end)
                    start = variant.rindex(b'\n', 0, variant.index(old) - 1) + 1
                    old = variant[start:variant.index(old)] + old
                    content = replace_once(content, old, b'')
                if s_bend == 'off' and name == 'agent.py':
                    begin = b"        if (_track_id == 'parkland' and observation['phase'] == 'race'\n"
                    end = b'        return action\n'
                    old = block(e32.read(name), begin, end)
                    content = replace_once(content, old, b'')
                if name.endswith('.py'):
                    compile(content, name, 'exec')
                bundle.writestr(copy(member), content)
    Path(output).write_bytes(out.getvalue())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', type=Path, default=START)
    parser.add_argument('--pack', choices=('off', 'e32', 'lt12', 'lt40', 'medium'), default='off')
    parser.add_argument('--s-bend', choices=('on', 'off'), default='off')
    args = parser.parse_args()
    build(args.base, args.output, args.pack, args.s_bend)
