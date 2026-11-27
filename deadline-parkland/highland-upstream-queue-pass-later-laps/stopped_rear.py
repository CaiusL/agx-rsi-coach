"""Forecast a rear pass during the braking approach to a stopped group."""
import math


def clip(value, low, high):
    return max(low, min(high, value))


def catch(driver, peer, goal, first):
    """Check whether braking through the bend brings a rear car alongside."""
    position = driver.s
    speed = driver.v
    measured = driver.c['n'] - driver.lane(position, driver.offset, 0.)
    decel = min(16., max(4., .75 * driver.brake_capacity()))
    gap = peer['gap_m']
    other_speed = peer['speed_mps']
    for step in range(1, 33):
        seconds = .25 * step
        next_position = position + speed * .25
        target = min(driver.pace(next_position + speed * .45) * .85,
                     math.sqrt(2. * decel * max(0., driver.s + first - next_position - 10.)))
        next_speed = clip(target, max(0., speed - decel * .25), speed + .5)
        position += .125 * (speed + next_speed)
        speed = next_speed
        other_position = driver.s + gap + other_speed * seconds
        maximum_position = other_position + .5 * max(0., min(peer['acceleration'], 2.)) * min(seconds, 1.) * seconds
        reach = 8. + .14 * max(speed, other_speed)
        if maximum_position < position - reach or other_position > position + reach:
            continue
        own_lane = driver.lane(position, goal, seconds) + measured * max(0., 1. - seconds / .8)
        other_lane = driver.rival_lane(peer, other_position, seconds)
        observed_lane = driver.c['n'] + peer['dn']
        lo, hi = sorted((other_lane, observed_lane))
        if lo - 3.3 < own_lane < hi + 3.3:
            return True
    return False


def reserve(driver, group, goal, first):
    """Let the closing car through on its measured side before committing across."""
    prior = getattr(driver, 'block_rear_reserve', None)
    if prior is None and driver.wet > .10:
        return None
    members = {r['seat'] for r in group}
    peers = [r for r in driver.rivals if r['seat'] not in members and not r.get('merging')]
    peer = next((r for r in peers if prior and r['seat'] == prior[0] and r['gap_m'] < 15.), None)
    if peer is None:
        driver.block_rear_reserve = None
        if driver.v < 8. or first < 45.:
            return None
        peer = min((r for r in peers if -280. < r['gap_m'] < -20.
                    and r['speed_mps'] > max(15., driver.v * .90)
                    and catch(driver, r, goal, first)), key=lambda r: -r['gap_m'], default=None)
        if peer is None:
            return None
        side = -1. if peer['dn'] > 0. else 1.
    else:
        side = prior[1]

    observed = driver.c['n'] + peer['dn']
    ahead = driver.s + max(9., .55 * driver.v)
    peer_station = driver.s + peer['gap_m'] + .55 * peer['speed_mps']
    predicted = driver.rival_lane(peer, peer_station, .55)
    outer = max(observed, predicted) if side > 0. else min(observed, predicted)
    low, high = driver.bounds(ahead)
    desired = clip(outer + side * 4.6, low + .30, high - .30)
    if side * (desired - outer) < 3.25:
        return None
    for other in peers:
        if other['seat'] == peer['seat'] or not -13. < other['gap_m'] < 25.:
            continue
        station = driver.s + other['gap_m'] + other['speed_mps'] * .55
        if abs(desired - driver.rival_lane(other, station, .55)) < 3.2:
            return None
    driver.block_rear_reserve = (peer['seat'], side)
    driver.diagnostic['block_rear_yield'] = [peer['seat'], desired]
    return desired - driver.at(driver.safe_line, ahead)
