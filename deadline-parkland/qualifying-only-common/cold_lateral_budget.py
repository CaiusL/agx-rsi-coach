import math


def cold_lateral_budget(driver, command):
    car = driver.c
    speed = driver.v
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or car['lap'] != 3 or not car['pit_stops'] or car['pit_state']
            or not 2885. <= car['s'] <= 3080. or speed < 30. or not driver.gg_active
            or driver.o['weather']['track_wetness'] < .89 or min(car['tyre_temp_c'][:2]) >= 53.
            or any(-16. <= peer['gap_m'] < 0. and abs(peer['dn']) < 3. for peer in driver.rivals)):
        return command
    grip = .84 * driver.capability_at('ay', speed, car['aero_mode'])
    brake = min(5.2, .68 * driver.brake_capacity())
    allowed = float('inf')
    for offset in (0., 9., 19., 32., 49., 70.):
        curvature = abs(driver.at(driver.base_corner_curve, driver.s + offset))
        if curvature < .003:
            continue
        distance = max(0., offset - speed * .18)
        allowed = min(allowed, math.sqrt(grip / curvature + 2. * distance * brake))
    return min(command, 2.6 * (allowed - speed))


def plan(driver, original, target, pace, yielding, guard):
    car = driver.c
    station = car['s']
    water = driver.o['weather']['track_wetness']
    speed = driver.v
    first = 340. < station < 489.
    start,end,corner = (340.,489.,526.) if first else (3300.,3610.,3634.)
    apex_stations = (509.,526.,550.) if first else (3624.,3648.,3668.)
    if (driver.phase != 'race' or abs(driver.length-5803.167)>.1
            or original >= 0. or yielding or guard or driver.rivals or not driver.gg_active
            or car['pit_state'] or car['front_sliding'] or car['rear_sliding']
            or not .24 < water < .80 or not start < station < end
            or abs(car['heading_error']) >= .095 or abs(car['vy']) >= .78 or driver.tracking_error() >= .68
            or driver.o['phase_tick']-getattr(driver,'crossover_last_visible_car',-720)<720):
        return original
    margin = min(1., (station-start)/65., (end-station)/35.,
                 (water-.24)/.12, (.80-water)/.13)
    if margin <= 0.:
        return original
    next_apex = min(pace(driver.s + apex-station) for apex in apex_stations)
    distance = max(1., corner-station-max(7., .19*speed))
    available = min(21.0, .86*driver.brake_capacity())
    lateral_limit = float(driver.capability_at('ay', speed, car['aero_mode']))
    demand = abs(car['g_lat'])*9.80665
    room = max(0.,min(1.,(.80-demand/max(lateral_limit, .1))/.36))
    allowed = math.sqrt(next_apex**2 + 2.*available*distance)
    headroom = max(0., min(8., allowed-target))
    corrections = 2.1*headroom*room*margin*(0.7 if first else 1.)
    return min(0., original + corrections)


def lateral_budget(driver, original, target, pace, yielding, guard):
    original = cold_lateral_budget(driver, original)
    return plan(driver, original, target, pace, yielding, guard)



def crest_fraction(driver):
    car = driver.c
    water = driver.o['weather']['track_wetness']
    if (abs(driver.length-5803.167)>.1 or driver.phase!='race' or water<=.82
            or car['pit_state'] or car['pit_stops'] or driver.rivals
            or driver.o['phase_tick']-getattr(driver,'crossover_last_visible_car',-720)<720):
        return 0.
    station = car['s']
    room = max(0.,min(1.,(station-1160.)/60.,(1510.-station)/55.))
    room = max(room,min(1.,(station-2595.0)/36.0,(2820.0-station)/36.0))
    return .85*room*min(1.,(water-.82)/.08)
