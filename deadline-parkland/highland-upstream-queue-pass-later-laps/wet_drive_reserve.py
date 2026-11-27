import math


def release(driver, throttle, target, brake, ers, yielding, guard):
    car = driver.c
    speed = driver.v
    water = driver.o['weather']['track_wetness']
    prior = .60 * throttle
    if (driver.phase != 'race' or water <= .26 or driver.rivals or car['pit_state'] or yielding or guard
            or driver.o['phase_tick']-getattr(driver,'crossover_last_visible_car',-720)<720
            or car['front_sliding'] or brake > 0. or not driver.gg_active or target < speed+1.2
            or not 19. <= speed <= 76. or abs(car['heading_error']) >= .12 or abs(car['vy']) >= .87):
        return prior
    rear_axle = driver.p['cold_caps'][car['compound']]['b']
    rear_slip = abs(math.atan2(car['vy'] - rear_axle * car['yaw_rate'], car['vx']))
    if rear_slip >= .039 or driver.tracking_error() >= .62:
        return prior
    drift = car['vx']*math.sin(car['heading_error']) + car['vy']*math.cos(car['heading_error'])
    demand = abs(car['g_lat']) * 9.80665
    clearance = float('inf')
    for seconds in (0., .15, .33, .54):
        station = driver.s + speed * seconds
        curve = abs(driver.at(driver.base_corner_curve, station))
        demand = max(demand, curve * speed * speed)
        low, high = driver.bounds(station, 0.)
        position = car['n'] + drift * seconds
        clearance = min(clearance, position-low, high-position)
    capacity = max(.1, driver.capability_at('ay', speed, car['aero_mode']))
    reserve = min(1., max(0., (.81 - demand/capacity) / .32))
    space = min(1., max(0., (clearance - 2.25) / 1.55))
    settled = min(1., max(0., (.039 - rear_slip) / .021))
    return throttle * (.60 + .28 * reserve * space * settled)
