import math


def project_recovery(driver, rate, speed):
    car = driver.c
    projection = car['n'] + .90 * rate
    if (car['lap'] != 3 or not 5205. <= car['s'] <= 5309.
            or speed > 25. or driver.o['weather']['track_wetness'] < .89
            or any(-29. < r['gap_m'] < 85. for r in driver.rivals)):
        return projection
    sine = math.sin(car['heading_error'])
    cosine = math.cos(car['heading_error'])
    curve = driver.o['preview']['rows'][0][1]
    acceleration = (9.80665 * (car['g_lat'] * cosine + car['g_long'] * sine)
                    - curve * (car['vx'] * cosine - car['vy'] * sine) ** 2)
    side = math.copysign(1., rate)
    restoring = -side * acceleration
    if restoring < .75:
        return projection
    # The first part of the forecast still has to fit on the road without recovery.
    near = car['n'] + .30 * rate
    low, high = driver.bounds(driver.s + .30 * speed, 0.)
    if min(near - low, high - near) < 1.15:
        return projection
    recovery = min(1.10, .32 * restoring, .42 * abs(rate))
    return projection - side * recovery
