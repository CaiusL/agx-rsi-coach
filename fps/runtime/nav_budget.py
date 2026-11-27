"""Cooperative geometry planning with the original checked-clearance semantics.

Only completed sweeps certify a connection. A budget exhaustion is an explicit
request to resume later; it never means that a connection is clear or blocked.
The public Geometry base remains byte-identical so its checked graph keeps its
existing identity binding.
"""
import math
from time import perf_counter

from nav_geometry import Geometry as _PublicGeometry


class PlanningPending(Exception):
    """The next own decision may resume this incomplete public geometry query."""


class Geometry(_PublicGeometry):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._planning_remaining = None
        self._planning_token = None
        self._clear_pending = {}
        self.planning_yields = 0
        self.planning_completed = 0

    def begin_budget(self, seconds=.002, *, token=None):
        """Grant query time shared by all geometry sweeps in one decision.

        Time spent outside clear() does not consume this allowance. Otherwise
        a route-search prefix can use the whole deadline before any geometry
        work, causing the same incomplete route to starve forever. Repeating
        the same non-None token cannot renew an exhausted allowance. One
        indivisible floor/body operation may overrun it.
        """
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError('A nonnegative finite geometry budget is required')
        if token is not None and token == self._planning_token and self._planning_remaining is not None:
            return
        self._planning_token = token
        self._planning_remaining = seconds

    def end_budget(self):
        self._planning_remaining = None

    def limit_budget(self, seconds):
        """Tighten the remaining allowance for optional work without renewing it."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError('A nonnegative finite geometry budget is required')
        if self._planning_remaining is not None:
            self._planning_remaining = min(self._planning_remaining, seconds)

    def clear(self, a, b, radius=.3, height=1.8, max_step=.46, max_drop=1.):
        if self._planning_remaining is None:
            return super().clear(a, b, radius, height, max_step, max_drop)
        if not self.ready:
            return False
        a, b = tuple(map(float, a)), tuple(map(float, b))
        key = (a, b, radius, height, max_step, max_drop)
        if key in self._clear_cache:
            return self._clear_cache[key]
        if self._planning_remaining <= 0:
            self.planning_yields += 1
            raise PlanningPending('Public geometry planning allowance exhausted')
        pending = self._clear_pending.get(key)
        if pending is None:
            # Only a small number of concurrent own-pose queries need survive
            # across decisions; stale moving-pose tasks cannot grow forever.
            if len(self._clear_pending) >= 256:
                self._clear_pending.pop(next(iter(self._clear_pending)))
            pending = self._sweep(a, b, radius, height, max_step, max_drop)
            self._clear_pending[key] = pending
        started = perf_counter()
        allowance = self._planning_remaining
        first = True
        try:
            while True:
                # A positive grant always advances one primitive even if this
                # process was descheduled immediately after starting its timer.
                if not first and perf_counter()-started >= allowance:
                    self.planning_yields += 1
                    raise PlanningPending('Public geometry planning allowance exhausted')
                first = False
                try:
                    next(pending)
                except StopIteration as complete:
                    self._clear_pending.pop(key, None)
                    if len(self._clear_cache) > 65536:
                        self._clear_cache.clear()
                    self._clear_cache[key] = bool(complete.value)
                    self.planning_completed += 1
                    return self._clear_cache[key]
        finally:
            self._planning_remaining = max(0., allowance-max(0.,perf_counter()-started))

    def _sweep(self, a, b, radius, height, max_step, max_drop):
        """Exact original sweep, yielding after each floor/body primitive."""
        length = math.hypot(b[0]-a[0], b[1]-a[1])
        count = max(1, int(math.ceil(length/.4)))
        z = self.floor(a[0], a[1], a[2], max_up=max_step, max_down=max_drop)
        yield
        if z is None:
            return False
        end = self.floor(b[0], b[1], b[2], max_up=max_step, max_down=max_drop)
        yield
        if end is None:
            return False
        for i in range(count+1):
            t = i/count
            x, y = a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t
            floor = self.floor(x, y, z, max_up=max_step, max_down=max_drop)
            yield
            if floor is None:
                return False
            support = [floor]
            for dx, dy in ((radius, 0), (-radius, 0), (0, radius), (0, -radius),
                           (radius, radius), (radius, -radius), (-radius, radius), (-radius, -radius)):
                f = self.floor(x+dx, y+dy, floor, max_up=max_step, max_down=.15)
                yield
                if f is not None:
                    support.append(f)
            z = max(support)
            body_clear = self._body_clear((x, y, z), radius, height)
            yield
            if not body_clear:
                return False
        return abs(z-end) <= max_step+.1

    def planning_report(self):
        return {'yielded_queries': self.planning_yields, 'completed_queries': self.planning_completed,
                'pending_queries': len(self._clear_pending)}
