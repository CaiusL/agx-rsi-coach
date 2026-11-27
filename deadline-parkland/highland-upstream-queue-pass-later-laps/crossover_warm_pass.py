"""Reconsider a settled wet Crossover pass when the projected gain is material."""


def wet_pass_replan(driver, lead):
    car = driver.c
    if (driver.phase != 'race' or abs(driver.length - 5803.167) > .1
            or car['lap'] != 2 or not 1320. <= car['s'] <= 2000.
            or driver.o['weather']['track_wetness'] < .89 or driver.mode != 'PASS'
            or car['pit_state'] or car['front_sliding'] or car['rear_sliding']
            or min(car['tyre_temp_c'][:2]) < 54.5
            or not 16. < lead['gap_m'] < 92. or lead.get('merging')
            or abs(car['heading_error']) > .13
            or driver.o['tick'] < getattr(driver, 'wet_pass_replan_after', 0)
            or any(-18. < rival['gap_m'] < 13. for rival in driver.rivals)):
        return

    goal = driver.goal
    station = driver.s + max(10., driver.progress * .65)
    lower, upper = driver.bounds(station)
    reference = driver.at(driver.safe_line, station)
    speed_limit = driver.path_value(goal)[0]
    best = goal
    best_loss = driver.approach_loss(lead, goal) - 12.
    for lane in (-4.2, -3., 0., 3., 4.2):
        wanted = min(upper, max(lower, lane)) - reference
        wanted = goal + .62 * (wanted - goal)
        if abs(wanted - driver.offset) > 5.4:
            continue
        cap, _, risk = driver.path_value(wanted)
        if risk >= 10. or cap < speed_limit - .35:
            continue
        loss = driver.approach_loss(lead, wanted) + 1.75 * abs(wanted - driver.offset)
        if loss < best_loss:
            best, best_loss = wanted, loss
    if best != goal:
        driver.goal = best
        driver.wet_pass_replan_after = driver.o['tick'] + 160
        driver.diagnostic['wet_pass_replanned_progress_m'] = best_loss
