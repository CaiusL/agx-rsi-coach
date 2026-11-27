APEX = 22.5
import math


def first_bend(driver, acceleration, yielding, guard):
    car = driver.c
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or driver.o['weather']['track_wetness'] < .89 or car['lap'] != 2
            or not 1260. <= car['s'] <= 1450. or car['pit_state'] or yielding or guard
            or driver.mode != 'PASS' or abs(driver.offset) < 1.3 or not driver.gg_active
            or any(-26. < r['gap_m'] < 0. and abs(r['dn']) < 3.4 for r in driver.rivals)):
        return acceleration
    tick = driver.o['tick']
    closing = any(0. < rival['gap_m'] < 88. and rival['rate'] < -9.5
                  and rival['gap_m'] + 2.1 * rival['rate'] < 28.
                  for rival in driver.rivals)
    if closing:
        driver.wet_first_pass_busy_until = tick + 360
    if tick < getattr(driver, 'wet_first_pass_busy_until', 0):
        return acceleration
    remaining = max(0., 1399. - car['s'] - .20 * driver.v)
    brake = min(6., .68 * driver.brake_capacity())
    speed = math.sqrt(APEX ** 2 + 2. * brake * remaining)
    if driver.v <= speed + .2:
        return acceleration
    blend = min(1., (car['s'] - 1260.) / 30., (1450. - car['s']) / 22.)
    return acceleration + blend * min(0., 2.5 * (speed - driver.v) - acceleration)


def second_bend(driver, acceleration, yielding, guard):
    original = first_bend(driver, acceleration, yielding, guard)
    car = driver.c
    water = driver.o['weather']['track_wetness']
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or car['lap'] != 3 or not 2130. <= car['s'] <= 2310.
            or not driver.gg_active or water < .89 or car['pit_state'] or guard or yielding
            or min(car['tyre_temp_c'][:2]) > 55.5
            or any(-28. < r['gap_m'] < 28. for r in driver.rivals)):
        return original
    remaining = max(0., 2274. - car['s'] - .22 * driver.v)
    available = min(5.4, .70 * driver.brake_capacity())
    arrival = math.sqrt(18.8 ** 2 + 2. * available * remaining)
    if driver.v < arrival + .28:
        return original
    blend = min(1., (car['s'] - 2130.) / 38., (2310. - car['s']) / 19.)
    return original + blend * min(0., 2.55 * (arrival - driver.v) - original)


def hold_braking(driver, acceleration, yielding, guard):
    race_start = driver.o['tick'] - driver.o['phase_tick']
    if getattr(driver, 'wet_pass_replan_after', 0) <= race_start:
        return acceleration
    original = second_bend(driver, acceleration, yielding, guard)
    car = driver.c
    water = driver.o['weather']['track_wetness']
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or car['lap'] != 3 or not 3740. <= car['s'] <= 3885.
            or not driver.gg_active or water < .89 or car['pit_state'] or guard or yielding
            or min(car['tyre_temp_c'][:2]) > 54.
            or any(-30. < r['gap_m'] < 30. for r in driver.rivals)):
        return original
    remaining = max(0., 3820. - car['s'] - .24 * driver.v)
    available = min(5.3, .68 * driver.brake_capacity())
    arrival = math.sqrt(21.80 ** 2 + 2. * available * remaining)
    if driver.v < arrival + .25:
        return original
    blend = min(1., (car['s'] - 3740.) / 28., (3885. - car['s']) / 20.)
    return original + blend * min(0., 2.55 * (arrival - driver.v) - original)
