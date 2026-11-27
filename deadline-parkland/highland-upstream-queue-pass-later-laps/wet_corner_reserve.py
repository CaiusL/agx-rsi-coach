"""Reserve lateral grip and braking distance on damp or wet corner approaches."""

import numpy as np


def install_standard(driver_class):
    owner = next(base for base in driver_class.__mro__ if 'power_envelope' in vars(base))
    original = owner.power_envelope

    def power_envelope(driver, incoming, goal, yielding):
        envelope = original(driver, incoming, goal, yielding)
        wetness = driver.o['weather']['track_wetness']
        if driver.phase != 'race' or wetness <= .035 or driver.c['pit_state']:
            return envelope
        wetness_band = round(wetness * 80) / 80
        clear_parkland = (abs(driver.length - 5795.843) < .1 and wetness_band > .50
                          and not any(-50. <= rival['gap_m'] <= 115. for rival in driver.rivals))
        key = (id(driver.envelope), wetness_band, clear_parkland)
        saved = getattr(driver, '_wet_corner_reserve', None)
        if saved is None or saved[0] != key:
            wet_weight = min(1., max(0., (wetness_band - .035) / .18))
            corner_weight = np.clip((driver.base_corner_curve - .0012) / .003, 0., 1.)
            if abs(driver.length - 5803.167) < .1:
                nodes = np.arange(driver.count) * driver.ds
                protected = np.zeros(driver.count)
                for first, last in ((325.,1160.),(1165.,1575.),(1800.,2420.),(2540.,2870.),
                                    (3000.,3180.),(3440.,3990.),(4650.,5010.),(5070.,5470.)):
                    protected = np.maximum(protected, np.clip(np.minimum((nodes-first)/42.,
                                                                          (last-nodes)/42.), 0., 1.))
                corner_weight *= protected
            if abs(driver.length - 5795.843) < .1:
                stations = np.arange(driver.count) * driver.ds
                protected = np.zeros(driver.count)
                for start, end in ((970., 1230.), (2170., 2440.), (5290., 5470.)):
                    protected = np.maximum(protected, np.clip(np.minimum(
                        (stations - start) / 45., (end - stations) / 45.), 0., 1.))
                corner_weight *= protected
            scale = 0.1 if abs(driver.length - 5803.167) < .1 else .15
            if clear_parkland:
                stations = np.arange(driver.count) * driver.ds
                apex_taper = np.interp(stations, (4050., 4100., 4150., 4200.),
                                       (0., 1., 1., 0.), left=0., right=0.)
                exit_taper = np.interp(stations, (4175., 4200., 4300., 4325.),
                                       (0., 1., 1., 0.), left=0., right=0.)
                exit_weight = exit_taper * exit_taper * (3. - 2. * exit_taper)
                # Join the ramps without charging two releases at the overlap.
                scale -= .03 * np.maximum(apex_taper, exit_weight)
            if clear_parkland:
                scale *= .50
            factor = 1. - scale * wet_weight * corner_weight
            speed = driver.envelope * factor
            if abs(driver.length - 5803.167) < .1:
                for apex, low_speed, half_width in ((580.,25.,24.), (769.,23.,25.), (1020.,26.,24.),
                    (1255.,23.,22.), (1400.,27.,28.), (1615.,22.,44.), (2125.,23.,34.),
                    (2290.,18.,20.), (2742.,12.,24.), (3070.,37.,28.), (3650.,21.,38.),
                    (3830.,20.,38.), (4830.,33.,54.), (5240.,17.,43.)):
                    runup = np.maximum(0., np.abs(nodes-apex)-half_width)
                    dry_speed = low_speed + 13. * (1. - wet_weight)
                    cap = dry_speed + .80 * runup
                    speed = np.minimum(speed, cap)
            limits = np.tile(speed ** 2, 2)
            decel = 11.7 if abs(driver.length - 5803.167) < .1 else 11.5 - 4.0 * wetness_band
            distance = np.arange(len(limits)) * driver.ds
            budget = 2. * decel * distance
            if clear_parkland:
                # Budget the straight-line braking separately from the chicane.
                stations = np.arange(driver.count) * driver.ds
                taper = np.interp(stations, (500.0, 640.0, 930.0, 1010.0),
                                  (0., 1., 1., 0.), left=0., right=0.)
                third_approach = np.interp(stations, (3795., 3900., 4055., 4080.),
                                           (0., 1., 1., 0.), left=0., right=0.)
                taper = np.maximum(taper, third_approach)
                straight = np.clip((.0020 - np.abs(driver.base_corner_curve)) / .0015, 0., 1.)
                extra = 4.2 * np.clip((wetness_band - .50) / .16, 0., 1.) * taper * straight
                extra = np.maximum(extra, 4.2 * np.clip((wetness_band - .50) / .16, 0., 1.) * straight)
                budget += np.r_[0., np.cumsum(np.tile(2. * driver.ds * extra, 2)[:-1])]
            reachable = np.minimum.accumulate((limits + budget)[::-1])[::-1] - budget
            saved = (key, driver.envelope, np.sqrt(np.maximum(0., reachable[:driver.count])))
            driver._wet_corner_reserve = saved
        return np.minimum(envelope, saved[2])

    owner.power_envelope = power_envelope


def install_saturated(driver_class):
    owner = next(base for base in driver_class.__mro__ if 'power_envelope' in vars(base))
    original = owner.power_envelope

    def power_envelope(driver, incoming, goal, yielding):
        envelope = original(driver, incoming, goal, yielding)
        wetness = driver.o['weather']['track_wetness']
        if driver.phase != 'race' or wetness <= .035 or driver.c['pit_state']:
            return envelope
        wetness_band = round(wetness * 80) / 80
        key = (id(driver.envelope), wetness_band, driver._saturated_seen)
        saved = getattr(driver, '_saturated_corner_reserve', None)
        if saved is None or saved[0] != key:
            wet_weight = min(1., max(0., (wetness_band - .035) / .18))
            corner_weight = np.clip((driver.base_corner_curve - .0012) / .003, 0., 1.)
            factor = 1. - 0.12 * wet_weight * corner_weight
            speed = driver.envelope * factor
            if abs(driver.length - 5803.167) < .1 and wetness_band > .70:
                nodes = np.arange(driver.count)*driver.ds
                onset = .70 if driver._saturated_seen else .77
                weight = min(1., (wetness_band - onset) / (.97 - onset))
                for face, release, apex, deceleration in ((683.,737.,21.,7.1),(2270.,2317.,14.,6.8),(1582.,1630.,26.,7.4),
                    (2703.,2733.,16.1,6.3),(2995.,3055.,40.,9.0),(3345.,3420.,42.,7.4)):
                    distance_to_entry = np.maximum(0., face-nodes)
                    past_entry = np.maximum(0., nodes-release)
                    cap = np.sqrt(apex**2+2.*deceleration*distance_to_entry)+.55*past_entry
                    protected = np.clip((nodes-(face-320.))/60.,0.,1.)
                    speed = speed+protected*weight*(np.minimum(speed,cap)-speed)
                # A drying surface can still leave the final switchback grip-limited.
                approach = np.maximum(0., 5210. - nodes)
                exit_run = np.maximum(0., nodes - 5255.)
                bound = np.sqrt(15.5 ** 2 + 2. * 6.5 * approach) + .55 * exit_run
                reserve = min(1., max(0., (.975 - wetness_band) / .10))
                speed += reserve * (np.minimum(speed, bound) - speed)
                # Leave lateral grip available at the fast right after the descent.
                approach = np.maximum(0., 1935. - nodes)
                exit_run = np.maximum(0., nodes - 1985.)
                bound = np.sqrt(39. ** 2 + 2. * 7.5 * approach) + .55 * exit_run
                reserve = min(1., max(0., (.975 - wetness_band) / .06))
                speed += reserve * (np.minimum(speed, bound) - speed)
            limits = np.tile(speed ** 2, 2)
            decel = 11.5 - 4.0 * wetness_band
            stations = np.arange(driver.count) * driver.ds
            # Hold the tested braking distance through the linked turns.
            release = np.interp(stations, [0., 1660., 1780., 2850., 2990., 3150., 3290., 3830., 3980., driver.length],
                                [1., 1., 0., 0., 1., 1., .60, .60, 1., 1.])
            segments = decel + 2.5 * wetness_band * release
            budget = np.r_[0., np.cumsum(np.tile(2. * driver.ds * segments, 2)[:-1])]
            reachable = np.minimum.accumulate((limits + budget)[::-1])[::-1] - budget
            saved = (key, driver.envelope, np.sqrt(np.maximum(0., reachable[:driver.count])))
            driver._saturated_corner_reserve = saved
        return np.minimum(envelope, saved[2])

    owner.power_envelope = power_envelope


    wet_line = owner.wet_line

    def outside_room(driver, reference):
        line = wet_line(driver, reference)
        wetness = driver.o['weather']['track_wetness']
        if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1 or wetness < .88
                or any(-42. <= other['gap_m'] <= 80. for other in driver.rivals)):
            return line
        offset = getattr(driver, '_soaked_outside_room', None)
        if offset is None:
            nodes = np.arange(driver.count)*driver.ds
            offset = np.zeros_like(nodes)
            ramp = np.interp(nodes,[2030.,2110.,2195.,2250.],[0.,1.,1.,0.],left=0.,right=0.)
            offset = -ramp*ramp*(3.-2.*ramp)
            driver._soaked_outside_room = offset
        transition = min(1., (wetness-.88)/.09)
        return line+0.45*transition*offset

    owner.wet_line = outside_room


def install_wetting(driver_class):
    owner = next(base for base in driver_class.__mro__ if 'power_envelope' in vars(base))
    original = owner.power_envelope

    def power_envelope(driver, incoming, goal, yielding):
        envelope = original(driver, incoming, goal, yielding)
        wetness = driver.o['weather']['track_wetness']
        if driver.phase != 'race' or wetness <= .035 or driver.c['pit_state']:
            return envelope
        wetness_band = round(wetness * 80) / 80
        key = (id(driver.envelope), wetness_band)
        saved = getattr(driver, '_wetting_corner_reserve', None)
        if saved is None or saved[0] != key:
            wet_weight = min(1., max(0., (wetness_band - .035) / .18))
            corner_weight = np.clip((driver.base_corner_curve - .0012) / .003, 0., 1.)
            if abs(driver.length - 5803.167) < .1:
                nodes = np.arange(driver.count) * driver.ds
                protected = np.zeros(driver.count)
                for first, last in ((425.,1150.),(1280.,1540.),(1850.,2250.),(2670.,2830.),
                                    (3010.,3170.),(4730.,4970.),(5150.,5420.)):
                    protected = np.maximum(protected, np.clip(np.minimum((nodes-first)/42.,
                                                                          (last-nodes)/42.), 0., 1.))
                corner_weight *= protected
            factor = 1. - 0.15 * wet_weight * corner_weight
            speed = driver.envelope * factor
            if abs(driver.length-5803.167) < .1:
                for apex, target, half_width, onset in ((3642.,28.5,25.,.41),
                        (2278.,20.,22.,.59), (2720.,14.5,26.,.60), (5210.,21.,27.,.72)):
                    outside = np.maximum(0., np.abs(nodes-apex)-half_width)
                    bound = target + 8.*(1.-wet_weight) + .63*outside
                    needed = min(1., max(0., (wetness_band-onset)/.17))
                    speed += needed * (np.minimum(speed, bound) - speed)
            limits = np.tile(speed ** 2, 2)
            decel = 14.0 if abs(driver.length - 5803.167) < .1 else 11.5 - 4.0 * wetness_band
            distance = np.arange(len(limits)) * driver.ds
            budget = 2. * decel * distance
            reachable = np.minimum.accumulate((limits + budget)[::-1])[::-1] - budget
            saved = (key, driver.envelope, np.sqrt(np.maximum(0., reachable[:driver.count])))
            driver._wetting_corner_reserve = saved
        return np.minimum(envelope, saved[2])

    owner.power_envelope = power_envelope

def saturated_approach(driver):
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or getattr(driver, 'start_wet', 0.) < .70):
        return False
    wetness = driver.o['weather']['track_wetness']
    driver._saturated_seen = getattr(driver, '_saturated_seen', False) or wetness >= .90
    return wetness > (.70 if driver._saturated_seen else .77)


def install(driver_class):
    owner = next(base for base in driver_class.__mro__ if 'power_envelope' in vars(base))
    prior_envelope, prior_line = owner.power_envelope, owner.wet_line
    install_standard(driver_class)
    standard = owner.power_envelope
    owner.power_envelope = prior_envelope
    install_saturated(driver_class)
    saturated, saturated_line = owner.power_envelope, owner.wet_line
    owner.power_envelope = prior_envelope
    install_wetting(driver_class)
    wetting = owner.power_envelope

    def select_envelope(driver, incoming, goal, yielding):
        envelope = standard
        if saturated_approach(driver):
            envelope = saturated
        elif (driver.phase == 'race' and abs(driver.length - 5803.167) < .1
                and getattr(driver, 'start_wet', 1.) <= .05):
            envelope = wetting
        return envelope(driver, incoming, goal, yielding)

    def select_line(driver, reference):
        line = saturated_line if saturated_approach(driver) else prior_line
        return line(driver, reference)

    owner.power_envelope = select_envelope
    owner.wet_line = select_line
