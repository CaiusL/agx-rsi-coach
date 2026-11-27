"""track.py: public track geometry (tracks_public/<id>.json) -> arrays and fast (x,y)->(s,n) projection.

Centerline is sampled every ~2 m (x, y, z, bank_deg). Heading, plan curvature, grade and vertical curvature are
derived by finite differences on the closed loop. n is positive to the left of the direction of travel.
"""
import json, os
import numpy as np

ROOT = os.environ.get('AGX_RACING_ROOT', os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')))


class Track:
    def __init__(self, tid, root=ROOT):
        t = json.load(open(os.path.join(root, 'tracks_public', tid + '.json')))
        self.raw = t
        self.id = tid
        c = t['centerline']
        self.s = np.array([p['s'] for p in c]); self.x = np.array([p['x'] for p in c])
        self.y = np.array([p['y'] for p in c]); self.z = np.array([p['z'] for p in c])
        self.bank = np.radians(np.array([p.get('bank_deg', 0.0) for p in c]))
        # closed loop length: last point to first point
        self.L = self.s[-1] + np.hypot(self.x[0] - self.x[-1], self.y[0] - self.y[-1])
        n = len(self.s)
        xp, xm = np.roll(self.x, -1), np.roll(self.x, 1)
        yp, ym = np.roll(self.y, -1), np.roll(self.y, 1)
        self.hdg = np.arctan2(yp - ym, xp - xm)
        dh = np.angle(np.exp(1j * (np.roll(self.hdg, -1) - np.roll(self.hdg, 1))))
        ds = np.hypot(xp - xm, yp - ym)
        self.kappa = dh / ds
        zp, zm = np.roll(self.z, -1), np.roll(self.z, 1)
        self.grade = (zp - zm) / ds
        self.kv = (zp - 2 * self.z + zm) / (ds / 2) ** 2          # vertical curvature d2z/ds2 (1/m)
        wl = t['width']['left']; wr = t['width']['right']
        self.wl = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(wl)), wl)
        self.wr = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(wr)), wr)
        self.ds = self.L / n
        # Official kit geometry (docs/kit_20261113/racing-<id>.mapdata.json, agx-racing-mapdata-1) overrides our
        # finite differences: wrap length length_m, heading, curvature, geometric grade dz/ds, bank. Widths and pit are
        # identical to tracks_public; vertical curvature kv stays derived from z (not in the kit).
        kp = os.path.join(root, 'docs', 'kit_20261113', 'racing-%s.mapdata.json' % tid)
        self.kit = None
        if os.path.exists(kp) and os.environ.get('AGX_NO_KIT') != '1':
            k = json.load(open(kp)); c2 = k['centerline']
            g = lambda key: np.array([p[key] for p in c2])
            # kit coordinates differ from tracks_public by up to ~4 cm (median 1.7 cm): the kit is authoritative
            assert len(c2) == n and np.abs(g('x_m') - self.x).max() < 0.1 and np.abs(g('y_m') - self.y).max() < 0.1
            self.s, self.x, self.y, self.z = g('s_m'), g('x_m'), g('y_m'), g('z_m')
            zp, zm = np.roll(self.z, -1), np.roll(self.z, 1)
            dsk = np.hypot(np.roll(self.x, -1) - np.roll(self.x, 1), np.roll(self.y, -1) - np.roll(self.y, 1))
            self.kv = (zp - 2 * self.z + zm) / (dsk / 2) ** 2
            self.L = float(k['length_m']); self.hdg = g('heading_rad'); self.kappa = g('curvature_1pm')
            self.grade = g('grade_dz_ds'); self.bank = g('bank_rad'); self.ds = self.L / n
            self.kit = dict(design_limits=k['design_limits'], timing_lines=k['timing_lines'], official_length_m=k['official_length_m'],
                            sectors=k['sectors'], boundaries=k['boundaries'], kerbs=k['kerbs'])
            # official grid / sectors; grid entries also get the legacy keys (x, y, yaw, s, lateral_m) used by our tests
            self.raw['start_grid'] = [dict(g, x=g['x_m'], y=g['y_m'], yaw=g['heading_rad'], s=g['s_m'], lateral_m=g['n_m']) for g in k['start_grid']]
            self.raw['sectors'] = k['sectors']
            self._kit_pit = k['pit']
        self.aero_zones = [(z['start_s'], z['end_s']) for z in t['active_aero_zones']]
        self.pit = dict(t['pit'], **getattr(self, '_kit_pit', {}))   # official pit (entry/exit s, lane, boxes, 80 kph) wins

    def idx_near(self, x, y, hint=None, win=40):
        if hint is None:
            return int(np.argmin((self.x - x) ** 2 + (self.y - y) ** 2))
        n = len(self.s)
        ii = (np.arange(hint - win, hint + win + 1)) % n
        return int(ii[np.argmin((self.x[ii] - x) ** 2 + (self.y[ii] - y) ** 2)])

    def project(self, x, y, hint=None):
        """Return (s, n, i) with linear interpolation along the nearest segment."""
        i = self.idx_near(x, y, hint)
        n = len(self.s)
        j = (i + 1) % n
        ex, ey = self.x[j] - self.x[i], self.y[j] - self.y[i]
        seg = np.hypot(ex, ey)
        u = ((x - self.x[i]) * ex + (y - self.y[i]) * ey) / seg ** 2
        if u < 0:
            j = i; i = (i - 1) % n
            ex, ey = self.x[j] - self.x[i], self.y[j] - self.y[i]
            seg = np.hypot(ex, ey)
            u = ((x - self.x[i]) * ex + (y - self.y[i]) * ey) / seg ** 2
        u = min(max(u, 0.0), 1.0)
        px, py = self.x[i] + u * ex, self.y[i] + u * ey
        nn = (-(x - px) * ey + (y - py) * ex) / seg
        s = (self.s[i] + u * seg) % self.L
        return s, nn, i

    def at(self, i, key):
        return getattr(self, key)[i % len(self.s)]

    def in_aero_zone(self, s):
        for a, b in self.aero_zones:
            if (a <= b and a <= s < b) or (a > b and (s >= a or s < b)):
                return True
        return False

    def aero_zone_remaining(self, s):
        for a, b in self.aero_zones:
            if a <= b and a <= s < b:
                return b - s
            if a > b and (s >= a or s < b):
                return (b - s) % self.L
        return 0.0
