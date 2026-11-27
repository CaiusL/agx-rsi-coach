import numpy as np


def budget_for(driver, fixed, measured):
    original = 2. * driver.ds * fixed
    car = driver.c
    water = driver.o['weather']['track_wetness']
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or not driver.gg_active or car['pit_state'] or water <= .21
            or driver.rivals
            or driver.o['phase_tick'] - getattr(driver, 'crossover_last_visible_car', -720) < 720):
        return original
    if not hasattr(driver, 'extra_measured_braking_room'):
        axis = np.arange(driver.count) * driver.ds
        room = np.ones(driver.count)
        for begin, end in ((2505., 2885.), (4965., 5345.)):
            taper = np.clip(np.minimum((axis - begin + 40.) / 40., (end + 40. - axis) / 40.), 0., 1.)
            room *= 1. - taper * taper * (3. - 2. * taper)
        driver.extra_measured_braking_room = room
        reserve = np.interp(axis, [3200., 3275., 3780., 3835.], [0., 1., 1., 0.], left=0., right=0.)
        fast_turn = np.interp(axis, [4450., 4565., 4950., 5010.], [0., 1., 1., 0.], left=0., right=0.)
        protected = np.maximum(fast_turn, reserve)
        driver.pooled_third_s = protected * protected * (3. - 2. * protected)
    curve = driver.base_corner_curve
    curvature = np.maximum.reduce((curve, .95 * np.roll(curve, -2), .85 * np.roll(curve, -5)))
    straight = np.clip((.006 - curvature) / .0049, 0., 1.)
    room = np.minimum(driver.left - driver.safe_line, driver.right + driver.safe_line)
    width = np.clip((np.minimum(room, np.roll(room, -4)) - 2.0) / 1.65, 0., 1.)
    front = max(0., min(1., (min(car['tyre_temp_c'][:2]) - 43.) / 12.))
    wet = max(0., min(1., (water - .21) / .19))
    available = np.minimum(.96 * measured, 2. * driver.ds * 20.)
    fade = max(0., min(1., (water - .84) / .10))
    room = driver.extra_measured_braking_room * (1. - fade * driver.pooled_third_s)
    adjusted = original + wet * front * width * straight * room * np.maximum(0., available - original)
    medium = max(0., min(1., (water - .22) / .12, (.84 - water) / .10))
    if medium:
        if not hasattr(driver, 'final_variable_braking_zone'):
            axis = np.arange(driver.count) * driver.ds
            taper = np.interp(axis, [4940., 5020., 5160., 5220.], [0.,1.,1.,0.])
            driver.final_variable_braking_zone = taper * taper * (3. - 2. * taper)
        support = 0.76 * medium * front * straight * width * driver.final_variable_braking_zone
        plan = np.minimum(.98 * measured, 2. * driver.ds * 20.)
        adjusted += support * np.maximum(0., plan - adjusted)
    return adjusted


def wet_envelope(driver, squared, fixed, measured):
    brake = budget_for(driver,fixed,measured)
    car = driver.c
    water = driver.o['weather']['track_wetness']
    if (abs(driver.length-5803.167)>.1 or driver.phase!='race' or water<=.82
            or car['pit_state'] or car['pit_stops'] or not driver.gg_active or driver.rivals
            or driver.o['phase_tick']-getattr(driver,'crossover_last_visible_car',-720)<720):
        return squared, brake
    if not hasattr(driver,'soaked_exit_shape'):
        axis = np.arange(driver.count)*driver.ds
        stages = ((640., 700., 995., 1075.), (1400., 1490., 1740., 1840.),
                  (2205., 2270., 2430., 2490.), (2735., 2810., 3150., 3260.),
                  (3750., 3850., 4080., 4160.), (4730., 4800., 4950., 4985.),
                  (5255., 5340., 5500., 5620.))
        support=np.zeros(driver.count)
        for first,full,release,last in stages:
            ramp=np.interp(axis,(first,full,release,last),(0.,1.,1.,0.))
            support=np.maximum(support,ramp*ramp*(3.-2.*ramp))
        driver.soaked_exit_shape=support
    velocity=np.sqrt(squared)
    offered=np.minimum(velocity*(1.+0.11),78.)
    curve=driver.base_corner_curve
    next_curve=np.maximum.reduce((curve,.98*np.roll(curve,-2),.92*np.roll(curve,-5)))
    modes=(np.asarray(driver.p['xmode'])>.5).astype(int)
    grip=driver.capability_at('ay',offered,modes)
    cap=np.sqrt(.88*grip/np.maximum(next_curve,1.e-7))
    lane_margin=np.minimum(driver.left-driver.safe_line,driver.right+driver.safe_line)
    track=np.clip((np.minimum(lane_margin,np.roll(lane_margin,-5))-2.55)/1.15,0.,1.)
    rising=np.clip((np.roll(velocity,-5)-velocity)/3.,0.,1.)
    warm=min(1.,max(0.,(min(car['tyre_temp_c'][:2])-48.)/9.))
    wet=min(1.,(water-.82)/.09)
    extra=np.maximum(0.,np.minimum(offered,cap)-velocity)
    pace=velocity+wet*warm*track*rising*driver.soaked_exit_shape*extra
    return pace**2,brake
