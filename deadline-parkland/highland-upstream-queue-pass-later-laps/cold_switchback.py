def brake_budget(driver):
    car = driver.c
    station = car['s']
    base = 4.7
    if (station >= 3545. or driver.v < 32. or car['front_sliding'] or car['rear_sliding']
            or abs(car['heading_error']) > .09 or abs(car['vy']) > .70
            or driver.tracking_error() > .68
            or any(-34. < peer['gap_m'] < 116. for peer in driver.rivals)):
        return base
    capacity = max(1., driver.capability_at('ay', driver.v, car['aero_mode']))
    lateral = abs(car['g_lat']) * 9.80665 / capacity
    room = max(0., min(1., (.79 - lateral) / .41))
    fade = min(1., max(0., (station - 3150.) / 115.), (3545. - station) / 85.)
    deceleration = min(8.1, .72 * driver.brake_capacity())
    return base + room * fade * max(0., deceleration - base)



def first_s_apex(driver):
    car = driver.c
    initial = 20.5
    if (car['front_sliding'] or car['rear_sliding'] or abs(car['heading_error'])>.105
            or abs(car['vy'])>.80 or driver.tracking_error()>.75
            or any(-12.<r['gap_m']<40. and abs(r['dn'])<3.1 for r in driver.rivals)):
        return initial
    grip = driver.capability_at('ay',24.,car['aero_mode'])
    capacity_limit = 27.5
    for station in (1390.,1404.,1418.,1431.):
        ahead = driver.s+station-car['s']
        curve = max(1.e-6,abs(driver.at(driver.base_corner_curve,ahead)))
        low,high = driver.bounds(ahead)
        line = driver.at(driver.safe_line,ahead)+driver.offset
        if min(high-line,line-low)<.88:
            return initial
        capacity_limit = min(capacity_limit, (.79*grip/curve)**.5)
    return max(initial,capacity_limit)
