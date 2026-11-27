import numpy as np


def approach(driver, squared, line, opening=None):
    if opening is not None:
        return first_clear(driver, squared, line, opening)
    original = driver.cold_first_direction_change
    protected = np.minimum(squared, original ** 2)
    car = driver.c
    if (car['lap'] != 3 or not car['pit_stops'] or not driver.gg_active
            or min(car['tyre_temp_c'][:2]) < 51.5
            or driver.o['weather']['track_wetness'] < .90
            or not (1760. < car['s'] < 2085. or 2380. < car['s'] < 2715.)
            or any(-36. < r['gap_m'] < 128. for r in driver.rivals)):
        return protected
    if not hasattr(driver, 'wet_last_approaches'):
        axis = np.arange(driver.count) * driver.ds
        regions = []
        for station, apex, brake_from, full_at, fade_at in (
                (2085., 22., 1910., 1975., 2055.),
                (2715., 15., 2490., 2545., 2665.)):
            blend = np.interp(axis, (brake_from, full_at, fade_at, station), (0., 1., 1., 0.))
            distance = np.maximum(0., station - axis - 5.)
            regions.append((apex, distance, blend * blend * (3. - 2. * blend)))
        driver.wet_last_approaches = regions
    brake = min(10., .73 * driver.brake_capacity())
    speed = np.minimum(original + 6., 74.)
    aero = (np.asarray(driver.p['xmode']) > .5).astype(int)
    grip = driver.capability_at('ay', speed, aero)
    curve = np.maximum(driver.base_corner_curve, .90 * np.roll(driver.base_corner_curve, -3))
    corner_limit = np.sqrt(.88 * grip / np.maximum(curve, 1.e-7))
    margin = np.minimum(driver.left - line, driver.right + line)
    room = np.clip((margin - 2.45) / 1.25, 0., 1.)
    allowed = original.copy()
    for apex, distance, weight in driver.wet_last_approaches:
        reach = np.sqrt(apex ** 2 + 2. * brake * distance)
        offer = np.minimum(speed, np.minimum(reach, corner_limit))
        allowed += weight * room * np.maximum(0., offer - original)
    return np.minimum(squared, allowed ** 2)


def first_clear(driver, squared, line, original):
    car = driver.c
    if (car['front_sliding'] or car['rear_sliding'] or car['pit_state'] or driver.rivals
            or not driver.gg_active or abs(car['heading_error']) >= .10
            or abs(car['vy']) >= .9 or not 265. < car['s'] < 720.):
        return np.minimum(squared, original**2)
    if not hasattr(driver,'clear_first_s_room'):
        nodes = np.arange(driver.count)*driver.ds
        gain = np.interp(nodes, (300.,390.,545.,630.,715.), (0.,1.,1.,.35,0.), left=0., right=0.)
        driver.clear_first_s_room = gain*gain*(3.-2.*gain)
    tested = np.minimum(original+6.6,75.)
    mode = (np.asarray(driver.p['xmode'])>.5).astype(int)
    lateral = driver.capability_at('ay', tested, mode)
    curve = np.maximum(driver.base_corner_curve,.93*np.roll(driver.base_corner_curve,-4))
    reachable = np.sqrt(.88*lateral/np.maximum(curve,1.e-7))
    room = np.minimum(driver.left-line,driver.right+line)
    width = np.clip((np.minimum(room,np.roll(room,-4))-2.7)/1.1,0.,1.)
    warm = min(1.,max(0.,(min(car['tyre_temp_c'][:2])-51.)/7.))
    rise = np.maximum(0., np.minimum(tested,reachable)-original)
    limit = original+warm*width*driver.clear_first_s_room*rise
    return np.minimum(squared,limit**2)
