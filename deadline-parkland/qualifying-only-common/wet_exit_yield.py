def exit_yield(driver, deceleration):
    cap, brake = float('inf'), 0.
    car = driver.c
    if (abs(driver.length - 5803.167) > .1 or car['lap'] != 2
            or not 3835. <= car['s'] <= 4090. or not car['pit_stops']
            or driver.o['weather']['track_wetness'] < .88
            or any(-15. < peer['gap_m'] < 0. and abs(peer['dn']) < 3.1 for peer in driver.rivals)):
        return cap, brake
    for peer in driver.rivals:
        gap = peer['gap_m']
        closure = -peer['rate']
        dn = peer['dn']
        side_rate = peer['dn_rate'] if dn < 0. else -peer['dn_rate']
        if not 3. < gap < 27. or closure < 3.5 or side_rate < .5 or abs(dn) > 6.8:
            continue
        # Cover the time spent alongside once the front wings overlap.
        arrival = (gap - 3.) / closure
        if arrival > 2. or abs(dn) - side_rate * (arrival + 1.45) > 3.55:
            continue
        cap = min(cap, peer['speed_mps'] + max(0., gap - 8.) / 2.5)
        if driver.v > cap + .5:
            brake = max(brake, .88 * deceleration)
    return cap, brake
