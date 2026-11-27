def available(driver, budget, speed, error, yielding, guard_braking):
    car = driver.c
    if (yielding or guard_braking or driver.rivals or abs(car['vy']) >= .72
            or abs(car['g_lat']) >= .38 or error >= .65
            or driver.o['phase_tick'] - getattr(driver, 'crossover_last_visible_car', -720) < 720):
        return budget
    bend = max(abs(driver.at(driver.base_corner_curve,car['s']+speed*t))
               for t in (0., .14, .28))
    straight = max(0., min(1., (.006-bend)/.0045))
    fade = max(0., min(1., (5160.-car['s'])/76.))
    wet = driver.o['weather']['track_wetness']
    soaked = max(0.,min(1.,(wet-.82)/.09)) if not car['pit_stops'] else 0.
    measured = min(10.4 + .8*soaked, (.74 + .075*soaked)*driver.brake_capacity())
    return budget + straight*fade*max(0., measured-budget)
