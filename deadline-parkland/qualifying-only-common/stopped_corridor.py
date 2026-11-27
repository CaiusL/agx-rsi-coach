from stopped_rear import reserve
"""Choose a reachable offset across a compact group of stationary cars."""
from math import ceil


def corridor(driver, prior):
    tick = driver.o['tick']
    if driver.phase != 'race' or driver.c['pit_state']:
        return prior
    remembered = getattr(driver, 'block_seen', {})
    stopped = [r for r in driver.rivals if -10 < r['gap_m'] < 400 and
               r['speed_mps'] < 1 and not r.get('merging')]
    driver.block_seen = {r['seat']: remembered.get(r['seat'], tick) for r in stopped}
    seen = [r for r in stopped if tick - driver.block_seen[r['seat']] >= 24]
    if len(seen) < 2:
        return prior
    first = min(r['gap_m'] for r in seen)
    group = [r for r in seen if r['gap_m'] < first + 18.]
    if len(group) < 2:
        return prior
    anchor = driver.s + first
    members = {r['seat'] for r in group}
    nearest = min(driver.c['n'] + r['dn'] for r in group)
    farthest = max(driver.c['n'] + r['dn'] for r in group)
    for lane in sorted((nearest - 5.1, farthest + 5.1), key=abs):
        offset = lane - driver.at(driver.safe_line, anchor)
        if first > 15 and abs(offset-driver.offset) > 1.5 * first / max(driver.v, 2):
            continue
        for r in group:
            s = driver.s + r['gap_m']
            target = driver.at(driver.safe_line, s) + offset
            low, high = driver.bounds(s)
            if not low+.25 <= target <= high-.25 or abs(target - driver.c['n']-r['dn']) < 3.3:
                break
        else:
            holding = reserve(driver, group, offset, first)
            if holding is not None:
                return holding
            # A quick rear car can intersect the staging path before the blockage.
            horizon = min(8., max(1.,abs(offset-driver.offset)/1.5 + .7))
            for r in driver.rivals:
                if r['seat'] in members or r['gap_m'] >= 0:
                    continue
                for i in range(ceil(horizon/.2)+1):
                    h = min(horizon, i*.2)
                    gap = r['gap_m'] + h*r['rate']
                    if abs(gap) <= 9.+.12*driver.v:
                        own_s = driver.s + h*driver.progress
                        other_s = own_s+gap
                        if abs(driver.lane(own_s,offset,h)-driver.rival_lane(r,other_s,h)) < 3.25:
                            driver.diagnostic['block_rear_veto'] = r['seat']
                            return prior
            driver.diagnostic['block_lane'] = [lane, offset, sorted(members)]
            return offset
    return prior
