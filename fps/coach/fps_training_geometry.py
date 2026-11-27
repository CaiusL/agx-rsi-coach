"""Height-aware reference geometry for local training, not native AGX collision.

Public floor candidates and height-bounded cover contours cannot certify engine
traversability. Unknown floor remains unknown; distinct floors never merge.
"""
from collections import defaultdict
from functools import lru_cache
import math


def inside(point, polygon):
    x, y = point[:2]; result = False
    for a, b in zip(polygon, polygon[1:]+polygon[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:
            result = not result
    return result


def segment_distance(point, a, b):
    delta = [y-x for x, y in zip(a, b)]; norm = sum(x*x for x in delta)
    t = max(0., min(1., sum((p-x)*d for p, x, d in zip(point, a, delta))/norm)) if norm else 0.
    return math.dist(point, [x+t*d for x, d in zip(a, delta)])


def expanded_inside(point, polygon, radius):
    return inside(point, polygon) or any(segment_distance(point[:2], a, b) < radius
                                        for a, b in zip(polygon, polygon[1:]+polygon[:1]))


class Cover:
    def __init__(self, contours):
        self.rows = []
        self.bins = defaultdict(set)
        for row in contours:
            polygon = row.get('polygon_xy') or []
            if len(polygon) < 3:
                continue
            z = row.get('height_range_m') or [-10000., 10000.]
            bounds = [min(p[0] for p in polygon), min(p[1] for p in polygon),
                      max(p[0] for p in polygon), max(p[1] for p in polygon)]
            index = len(self.rows); self.rows.append((polygon, z, bounds))
            for x in range(math.floor(bounds[0]/4), math.floor(bounds[2]/4)+1):
                for y in range(math.floor(bounds[1]/4), math.floor(bounds[3]/4)+1):
                    self.bins[x, y].add(index)

    def candidates(self, a, b, radius=0.):
        found = set()
        for x in range(math.floor((min(a[0], b[0])-radius)/4), math.floor((max(a[0], b[0])+radius)/4)+1):
            for y in range(math.floor((min(a[1], b[1])-radius)/4), math.floor((max(a[1], b[1])+radius)/4)+1):
                found.update(self.bins.get((x, y), ()))
        return [self.rows[i] for i in sorted(found)]

    @lru_cache(maxsize=32768)
    def clear_body(self, point, radius=.24, height=1.72):
        for polygon, z, _ in self.candidates(point, point, radius):
            if z[1] > point[2]+.05 and z[0] < point[2]+height and expanded_inside(point, polygon, radius):
                return False
        return True

    def sweep(self, a, b, radius=.24, height=1.72):
        count = max(1, math.ceil(math.dist(a, b)/max(.08, radius*.75)))
        obstacles = self.candidates(a, b, radius)
        for i in range(1, count+1):
            p = tuple(x+(y-x)*i/count for x, y in zip(a, b))
            for polygon, z, _ in obstacles:
                if z[1] > p[2]+.05 and z[0] < p[2]+height and expanded_inside(p, polygon, radius):
                    return False
        return True

    def visible(self, a, b):
        # Intersect a sight segment with each height-bounded polygon prism.
        dx, dy, dz = (b[i]-a[i] for i in range(3))
        for polygon, z, _ in self.candidates(a, b):
            times = [0., 1.]
            for p, q in zip(polygon, polygon[1:]+polygon[:1]):
                ex, ey = q[0]-p[0], q[1]-p[1]
                cross = dx*ey-dy*ex
                if abs(cross) < 1e-10:
                    continue
                ux, uy = p[0]-a[0], p[1]-a[1]
                t, u = (ux*ey-uy*ex)/cross, (ux*dy-uy*dx)/cross
                if 0 <= t <= 1 and 0 <= u <= 1:
                    times.append(t)
            if abs(dz) > 1e-10:
                times.extend(t for t in ((z[0]-a[2])/dz, (z[1]-a[2])/dz) if 0 <= t <= 1)
            times = sorted(times)
            for lo, hi in zip(times, times[1:]):
                t = (lo+hi)/2; p = (a[0]+dx*t, a[1]+dy*t)
                if z[0] < a[2]+dz*t < z[1] and inside(p, polygon):
                    return False
        return True


def body_overlap(a, b, radius=.24, height=1.72, other_height=1.72):
    return a[2] < b[2]+other_height and b[2] < a[2]+height and math.dist(a[:2], b[:2]) < 2*radius


def smoke_blocks(a, b, center, radius=4.5):
    return segment_distance(center, a, b) < radius


def flash_exposure(eye, yaw, position, cover=None, radius=30.):
    distance = math.dist(eye, position)
    if distance >= radius or (cover is not None and not cover.visible(eye, position)):
        return 0.
    bearing = math.atan2(-(position[1]-eye[1]), position[0]-eye[0])
    facing = max(.08, math.cos(bearing-yaw))
    return max(0., 1-distance/radius)*facing
