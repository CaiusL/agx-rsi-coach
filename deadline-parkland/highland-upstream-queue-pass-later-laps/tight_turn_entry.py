"""Reprice dry, high-curvature turns in the braking envelope before turn-in."""
import numpy as np
from formula_pace import prepare_pace as original


def prepare(driver):
    previous = getattr(driver,'envelope',None)
    original(driver)
    if (driver.envelope is previous or driver.phase != 'race'
            or driver.wet >= .065 or not driver.gg_active or driver.c['pit_state']):
        return
    if (driver.c['lap'] < 2
            or any(-60. < peer['gap_m'] < 100. for peer in driver.rivals)):
        return
    curve = np.maximum(np.abs(driver.reference_k), driver.base_corner_curve)
    # Highest lateral demand occurs as the car enters the tight portion.
    severity = np.clip((np.maximum(curve, np.roll(curve, -3)) - .026)/.038,0.,1.)
    if not np.any(severity):
        return
    dry = np.clip((.065 - driver.wet)/.04,0.,1.)
    speed = driver.envelope * (1. - 0.15 * dry * severity)
    brake_budget = 2. * driver.ds * min(15., max(6., .80 * driver.brake_capacity()))
    limits = np.tile(speed**2, 2) + brake_budget * np.arange(2*driver.count)
    allowed = np.minimum.accumulate(limits[::-1])[::-1][:driver.count]
    driver.envelope = np.sqrt(np.maximum(0., allowed - brake_budget*np.arange(driver.count)))
