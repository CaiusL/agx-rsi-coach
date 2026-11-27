def lookahead(driver, speed, yielding):
    car = driver.c
    race_start = driver.o['tick'] - driver.o['phase_tick']
    if car['pit_state'] and car['lap'] <= 1:
        driver.early_wet_service = race_start
    if (getattr(driver, 'early_wet_service', None) == race_start
            and (driver.rivals or driver.o['phase_tick']
                 - getattr(driver, 'crossover_last_visible_car', -720) < 720)):
        return .30
    if (car['lap'] == 0 and 1010. <= car['s'] <= 1310.
            and driver.o['weather']['track_wetness'] >= .87
            and (driver.rivals or driver.o['phase_tick']
                 - getattr(driver, 'crossover_last_visible_car', -720) < 720)):
        return .30
    car = driver.c
    wet = driver.o['weather']['track_wetness']
    if (wet < .20 or car['s'] < 350. or car['pit_state'] or yielding
            or (car['lap'] == 1 and car['s'] < 850.) or speed < 27.
            or not driver.gg_active or car['front_sliding'] or car['rear_sliding']
            or abs(car['heading_error']) > .095 or abs(car['vy']) > .85
            or abs(car['g_lat']) > .68 or driver.tracking_error() > .75
            or any(-42. < r['gap_m'] < max(95., speed * 2.35) for r in driver.rivals)):
        return .30
    current = driver.brake_capacity()
    grip = min(1., max(0., (current - 5.5) / 7.5))
    wetness = min(1., max(0., (wet - .20) / .20))
    return .30 - .19 * grip * wetness
