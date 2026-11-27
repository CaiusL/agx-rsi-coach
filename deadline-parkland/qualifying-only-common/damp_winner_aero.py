import numpy as np


def select(driver):
    wet = driver.o['weather']['track_wetness']
    old = driver.p['xmode']
    base = driver.crossover_firm_aero if driver.start_wet <= .15 else driver.crossover_validated_wet_aero
    held = old is getattr(driver, 'crossover_damp_aero', None)
    lo, hi = (.18,.82) if held else (.24,.74)
    usable = (.22 < driver.start_wet < .72 and lo <= wet <= hi and not driver.c['pit_state']
              and not driver.rivals and driver.o['phase_tick']
              - getattr(driver,'crossover_last_visible_car',-720) >= 720)
    if usable:
        if not hasattr(driver,'crossover_damp_aero'):
            station = np.arange(driver.count)*driver.ds
            pattern = base.copy()
            for start,end,mode in ((418.,960.,0.), (3390.,3950.,0.), (3985.,4435.,1.)):
                pattern[(station>=start)&(station<=end)] = mode
            driver.crossover_damp_aero = pattern
        chosen = driver.crossover_damp_aero
    else:
        chosen = base
    if old is not chosen:
        driver.p['xmode'] = chosen
        driver.energy_windows = driver.plan_energy_windows()
        driver.pace_key = None
        driver.corridor_key = None
        driver.power_pace_key = None
