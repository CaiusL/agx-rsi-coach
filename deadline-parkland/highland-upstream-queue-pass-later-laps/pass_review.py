"""Shared tactical continuation and return for a voluntary pass."""
import math

def clip(value, lower, upper):
    return max(lower, min(upper, value))


def reconsider_pass(driver, rival):
    """Use the same progress forecast that ranks an initial move."""
    key = (rival["seat"], driver.goal < 0.)
    previous_key, previous_gap, votes = driver.pass_review
    gap = rival["gap_m"]
    if (previous_key != key or abs(driver.goal - driver.offset) > .25
            or abs(gap) < 12. or gap <= previous_gap or rival["rate"] <= 0.
            or rival.get("merging") or driver.c["front_sliding"] or driver.c["rear_sliding"]):
        driver.pass_review = (key, gap, 0)
        return False
    endpoint, hold, back = pass_times(driver)
    preferred = hold is not None and back is not None and back + .10 < hold
    if preferred:
        diagnostic = driver.diagnostic
        driver.diagnostic = {}
        try:
            stop_cap, _ = driver.longitudinal_guard(driver.goal)
        finally:
            driver.diagnostic = diagnostic
        if math.isfinite(stop_cap):
            scale = max(driver.v, 20.)
            hold_now = driver.path_value(driver.goal)[1] - driver.approach_loss(rival, driver.goal) / scale
            follow_now = driver.path_value(0.)[1] - driver.approach_loss(rival, 0.) / scale
            preferred = follow_now > hold_now + .05
    votes = votes + 1 if preferred else 0
    driver.pass_review = (key, gap, votes)
    driver.diagnostic.update(pass_plan_end_m=endpoint, pass_hold_s=hold,
                             pass_follow_s=back, pass_return_votes=votes)
    return votes >= 2


def return_path_clear(driver):
    """Check the swept return corridor from the current measured lane."""
    car = driver.c
    if car["front_sliding"] or car["rear_sliding"]:
        return False
    measured_offset = car["n"] - driver.at(driver.safe_line, driver.s)
    horizon = max(abs(measured_offset), abs(driver.offset)) / 1.5 + .5
    braking = 30. * (1. - .45 * driver.wet)
    for peer in driver.rivals:
        gap = peer["gap_m"]
        if abs(gap) < 12. and abs(peer["dn"]) < 4.:
            driver.diagnostic["pass_return_blocker"] = peer["seat"]
            return False
        for step in range(math.ceil(horizon / .1) + 1):
            seconds = min(horizon, step * .1)
            own_station = driver.s + driver.progress * seconds
            low, high = driver.bounds(own_station)
            offset = measured_offset + clip(-measured_offset, -1.5 * seconds, 1.5 * seconds)
            measured_lane = clip(driver.at(driver.safe_line, own_station) + offset, low, high)
            reference = driver.lane(own_station, 0., seconds)
            min_lane, max_lane = sorted((reference, measured_lane))
            rival_speed = peer["speed_mps"]
            if gap > 0.:
                # Cover both coasting and braking ahead during the return.
                stop = min(seconds, rival_speed / braking)
                first = driver.s + gap + rival_speed * stop - .5 * braking * stop * stop
                last = driver.s + gap + max(rival_speed, driver.progress + peer["rate"]) * seconds
            else:
                first = driver.s + gap + rival_speed * seconds
                last = (driver.s + gap + max(rival_speed, driver.progress + peer["rate"]) * seconds
                        + .5 * max(0., peer["acceleration"]) * seconds * seconds)
            longitudinal = 7.2 + .1 * max(driver.progress, rival_speed)
            if first > own_station + longitudinal or last < own_station - longitudinal:
                continue
            near = clip(own_station, first, last)
            for station in (max(first, own_station - longitudinal), near, min(last, own_station + longitudinal)):
                other_lane = driver.rival_lane(peer, station, seconds)
                if min_lane - 2.7 < other_lane < max_lane + 2.7:
                    driver.diagnostic["pass_return_blocker"] = peer["seat"]
                    return False
    return True


def checked_return(driver):
    """Keep the existing guard in charge throughout a requested return."""
    driver.diagnostic["pass_return_status"] = "blocked"
    if not return_path_clear(driver):
        if driver.mode == "RESET_ATTACK":
            driver.goal = driver.offset
        return
    driver.mode, driver.goal = "RESET_ATTACK", 0.
    driver.target_car = None
    driver.diagnostic["pass_return_status"] = "moving"
    reference = clip(driver.at(driver.safe_line, driver.s), *driver.bounds(driver.s))
    if abs(driver.offset) <= .05 and abs(driver.c["n"] - reference) <= .4:
        driver.voluntary_pass = driver.pass_return = False
        driver.pass_review = (None, 0., 0)
        driver.cooldown = driver.o["tick"] + 120
        driver.diagnostic["pass_return_status"] = "settled"

from crossover_warm_pass import wet_pass_replan


from stopped_corridor import corridor as stopped_corridor

def tactics(self):
    if self.phase == 'race' and not self.c['pit_state']:
        goal = stopped_corridor(self, None)
        if goal is not None:
            self.block_return = True
            self.goal, self.mode, self.target_car = goal, 'PASS', None
            self.voluntary_pass = self.pass_return = False
            self.chasing = False
            return
        if getattr(self, 'block_return', False):
            self.chasing = False
            self.target_car = None
            if return_path_clear(self):
                self.goal = 0.
            else:
                self.goal = self.offset
            self.mode = 'PASS'
            if abs(self.offset) < .1 and self.tracking_error() < .4:
                self.block_return = False
            else:
                return
    o, c = self.o, self.c
    self.chasing = False
    if c['pit_state'] or o['phase'] != 'race':
        self.voluntary_pass = self.pass_return = False
        self.pass_review = (None, 0., 0)
        self.goal, self.target_car, self.mode = 0., None, 'PIT' if c['pit_state'] else 'LINE'
        self.defender = None
        return
    # Keep the existing grid-departure path through its 330m transition.
    # Voluntary overtaking must not bypass the launch lane reservation.
    # traffic_path and all existing stopping/road/pit guards still run.
    if c['lap'] == 0 and self.s < 330:
        self.goal, self.target_car, self.mode = 0., None, 'GRID_LAUNCH'
        self.defender = None
        return
    defended = next((r for r in self.rivals if r['seat'] == self.defender), None)
    if c['lap'] >= 1 and defended and defended['gap_m'] > 12:
        # The opponent has cleared our front axle. Remember the lost
        # defence, without a second defensive move across its occupied side.
        self.counter_car, self.counter_until = defended['seat'], o['tick']+600
        self.defender = None
    chase = min((r for r in self.rivals if 35 < r['gap_m'] < 280 and not r.get('merging')),
                key=lambda r:r['gap_m'], default=None)
    if c['lap'] >= 1 and chase and not self.queue_context():
        advantage, window, _ = self.opportunity(chase)
        self.chasing = advantage > 1.5 and window != 'NONE'
        self.attack_window = window
    merges = [r for r in self.rivals if r.get('merging') and 0 < r['gap_m'] < 260]
    if self.gg_active and merges:
        exit_s = self.p['pit_exit_s']
        lo, hi = self.bounds(exit_s)
        base = self.at(self.safe_line, exit_s)
        # The public exit rejoins at the centre. Reserve an independent
        # on-track corridor before the kinematic transit ends; do not bet
        # on passing the merge point at one precise future instant.
        if lo <= -3.1 and all(not (-15 < r['gap_m'] < 15 and r['dn'] < -1.9) for r in self.rivals):
            self.goal, self.mode = -3.1-base, 'PASS_PIT_EXIT'
            self.target_car = min(merges, key=lambda r:r['gap_m'])['seat']
            self.voluntary_pass = self.pass_return = False
            return
    if self.pass_return:
        checked_return(self)
        return
    marked = next((r for r in self.rivals if r['seat'] == self.target_car), None)
    pursuit_lease = bool(marked and self.pursuit_car == marked['seat'] and self.s < self.pursuit_until
                         and self.mode == 'PASS' and self.defender is None and not marked.get('merging'))
    if self.target_car is not None and (not marked or marked['gap_m'] < -12 or (marked['gap_m'] > 120 and not self.approach_conflict(marked) and not self.committed_close(marked) and not pursuit_lease)):
        if self.voluntary_pass and self.mode == 'PASS':
            self.pass_return = True
            checked_return(self)
            return
        self.target_car, self.goal, self.mode = None, 0., 'CLEAR'
    if o['tick'] < self.next_tactic:
        return
    self.next_tactic = o['tick']+12
    if abs(self.length-5795.843)<=.1 and 920.<=c['s']<=1250. and self.wet<=.05:
        if c['s']<=970. and sum(0.<r['gap_m']<75. for r in self.rivals)>=2:
            self.parkland_queue_exit = self.s + 1250. - c['s']
        if (self.s <= getattr(self,'parkland_queue_exit',-1.)
                and self.queue_context() and not any(-12.<r['gap_m']<9. for r in self.rivals)):
            # Hold the reference lane through a bunched approach while neither side is occupied.
            self.target_car, self.goal, self.mode = None, 0., 'DRAFT'
            self.diagnostic['parkland_traffic_release'] = True
            return
    # Stage beside a near-stationary queue before the following cap stops us.
    if (self.wet >= .65 and self.v < 36. and self.defender is None
            and not c['front_sliding'] and not c['rear_sliding']):
        stopped = [r for r in self.rivals if 12. < r['gap_m'] < 100.
                   and r['speed_mps'] < 4. and not r.get('merging')]
        if stopped:
            block = min(stopped, key=lambda r: r['gap_m'])
            anchor = self.s + block['gap_m']
            eta = clip(block['gap_m']/max(self.v, 6.), .8, 5.)
            centre = self.rival_lane(block, anchor, eta)
            if abs(self.at(self.safe_line, anchor)-centre) < 3.2:
                options = []
                for side in (-1., 1.):
                    offset = centre + side*4.65 - self.at(self.safe_line, anchor)
                    if abs(offset-self.offset) > 1.5*eta:
                        continue
                    room = float('inf')
                    for distance in (0., 6., 13.):
                        station = anchor + distance
                        lo, hi = self.bounds(station)
                        path = self.at(self.safe_line, station) + offset
                        room = min(room, path-lo, hi-path)
                    if room < .25:
                        continue
                    for peer in self.rivals:
                        if peer.get('merging'):
                            continue
                        other = self.s+peer['gap_m']+peer['speed_mps']*eta
                        if abs(other-anchor) < 26.:
                            path = self.lane(other, offset, eta)
                            room = min(room, abs(path-self.rival_lane(peer, other, eta))-3.1)
                    _, _, risk = self.path_value(offset)
                    if room >= .25 and risk < 10.:
                        options.append((room-.1*abs(offset-self.offset), offset))
                if options:
                    _, self.goal = max(options)
                    self.target_car, self.mode = block['seat'], 'PASS'
                    self.voluntary_pass = False
                    self.pass_gap, self.pass_progress_tick = block['gap_m'], o['tick']
                    self.diagnostic['slow_queue_pass'] = True
                    return
    if self.target_car is not None and marked:
        wet_pass_replan(self, marked)
        voluntary = self.voluntary_pass and self.mode == 'PASS' and self.defender is None
        if voluntary and reconsider_pass(self, marked):
            self.pass_return = True
            checked_return(self)
            return
        # Return to the best line when a clear leader escapes.
        if (c['lap'] >= 1 and self.mode == 'PASS' and marked['gap_m'] > 60 and not self.committed_close(marked)
                and self.catch_window(marked) is None and not self.approach_conflict(marked) and not pursuit_lease
                and self.path_value(0.)[2] < 10):
            self.target_car,self.goal,self.mode=None,0.,'DRAFT'
            self.cooldown=o['tick']+120
            self.diagnostic['unreachable_attack_aborted']=True
            return
        if marked['gap_m'] < self.pass_gap-2:
            self.pass_gap, self.pass_progress_tick = marked['gap_m'], o['tick']
        stalled = o['tick']-self.pass_progress_tick > 12*60 and abs(marked['gap_m']) >= 12
        qualified = self.committed_close(marked) and (c['aid_available'] or c['override_available'] and c['ers_soc_mj']>.1)
        if stalled and not qualified:
            if voluntary:
                self.pass_return = True
                checked_return(self)
                return
            self.target_car, self.goal, self.mode = None, 0., 'RESET_ATTACK'
            self.cooldown = o['tick']+120
            return
        if self.path_value(self.goal)[2] < 10 or abs(marked['gap_m']) < 12:
            return
        if voluntary:
            self.pass_return = True
            checked_return(self)
            return
        self.target_car, self.cooldown = None, o['tick']+120
    self.goal, self.mode = 0., 'LINE'
    front = min((r for r in self.rivals if 0 < r['gap_m'] < 100 or self.approach_conflict(r)), key=lambda r: r['gap_m'], default=None)
    if (front and abs(self.length - 5795.843) < .1 and self.phase == 'race'
            and o['tick'] >= self.cooldown and 25. <= self.v <= 75.
            and not c['pit_state'] and not c['front_sliding'] and not c['rear_sliding']
            and o['tick'] - getattr(self, 'pack_probe_tick', -60) >= 30):
        pack = [r for r in self.rivals if 12. < r['gap_m'] < 105. and not r.get('merging')]
        if len(pack) >= 2 and self.v + 3. > min(r['speed_mps'] for r in pack):
            self.pack_probe_tick = o['tick']
            endpoint = self.s + min(310., max(165., self.v * 5.))
            other_decel = 30. * (1. - .45 * self.wet)
            own_decel = min(20., .65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1. - .45 * self.wet)
            if self.gg_active:
                own_decel = min(own_decel, max(.5, .70 * self.brake_capacity()))
            drive = clip((c['drive_force_n'][2] - c['drag_n'] - c['rolling_resistance_n'])
                         / c['effective_mass_kg'], .5, 10.)
            frames = forecast_rivals(self, other_decel)
            def arrival(offset):
                settle = max(.5, abs(offset-self.offset)/1.5)
                envelope = self.prospective_corridor(offset) if self.gg_active else self.envelope
                return time_to_station(self, endpoint, envelope, frames, offset,
                                       settle, drive, own_decel, other_decel, .45)
            follow = arrival(0.)
            base = self.at(self.safe_line, self.s + self.v)
            center = c['n'] + front['dn']
            routes = []
            for side in (-1., 1.):
                lane = center + 3.55 * side
                lo, hi = self.bounds(self.s + self.v)
                offset = lane - base
                if lo + .35 < lane < hi - .35 and self.path_value(offset)[2] == 0.:
                    finish = arrival(offset)
                    if finish is not None:
                        routes.append((finish, offset))
            if follow is not None and routes and min(routes)[0] < follow - .65:
                finish, self.goal = min(routes)
                self.target_car, self.mode = front['seat'], 'PASS'
                self.voluntary_pass = True
                self.pass_review = (None, 0., 0)
                self.attack_window = 'STRAIGHT'
                self.pass_gap, self.pass_progress_tick = front['gap_m'], o['tick']
                self.diagnostic['early_pack_time_gain_s'] = follow - finish
                return
    if front and o['tick'] >= self.cooldown:
        advantage, window, reachable = self.opportunity(front)
        staging = self.approach_conflict(front)
        self.diagnostic['approach_staging'] = staging
        possible = c['lap'] < 1 or staging or self.catch_window(front) is not None
        self.diagnostic['pass_reachable'] = possible
        if possible and (staging or reachable and advantage > .6) and not front.get('merging'):
            current = self.path_value(0)
            stations = [self.s+self.progress*t for t in (.7, 1.4, 2.2)]
            low = max(self.bounds(x)[0]-self.at(self.safe_line,x) for x in stations)
            high = min(self.bounds(x)[1]-self.at(self.safe_line,x) for x in stations)
            base = 0.
            options = []
            # Leave tracking tolerance outside the unchanged 2.7 m safety
            # guard. A nominal 2.85 m separation rarely clears it in a bend.
            separation = 3.35 if c['lap'] >= 1 else 2.85
            for offset in (front['offset']-separation, front['offset']+separation):
                projected = (c['lap'] >= 1 and staging and self.wet < .5 and self.defender is None
                             and not c['front_sliding'] and not c['rear_sliding'])
                if not low-base <= offset <= high-base and not projected:
                    continue
                cap, score, risk = self.path_value(offset)
                if risk < 10:
                    loss=self.approach_loss(front,offset) if projected else 0.
                    score-=loss/max(self.v,20.)
                    options.append((score, cap, offset, risk, loss))
            if options:
                score, cap, offset, risk, loss = max(options)
                self.diagnostic['approach_progress_deficit_m'] = float(loss)
                worthwhile=True
                if projected:
                    stay=current[1]-self.approach_loss(front,0.)/max(self.v,20.)
                    worthwhile=score>stay
                    self.diagnostic.update(approach_stay_utility=float(stay),
                        approach_selected_utility=float(score),
                        staging_rejected_no_progress_gain=not worthwhile)
                if worthwhile and (staging or cap > current[0]+.5 or current[2] > risk+1 or
                        (self.gg_active and window != 'NONE' and advantage > 1.5
                         and front['gap_m'] < 90 and score > current[1]-.2)):
                    # Start changing lane before the same-lane stopping cap
                    # forces a queue; waiting for a cap advantage is circular.
                    self.target_car, self.goal, self.mode = front['seat'], offset, 'PASS'
                    self.voluntary_pass = True
                    self.pass_review = (None, 0., 0)
                    self.attack_window = window
                    self.pass_gap, self.pass_progress_tick = front['gap_m'], o['tick']
                    zone = self.pursuit_zone(front)
                    if zone is not None:
                        _, distance, wait, span = zone
                        self.pursuit_car = front['seat']
                        self.pursuit_until = self.s+distance+wait+min(span,400.)
                    return
        self.mode = 'DRAFT'
        if front['gap_m'] > 12+.18*self.progress and abs(front['offset']) < 2.5 and all(abs(row[1]) < .002 for row in o['preview']['rows'][:8]):
            self.goal = front['offset']
    previous = next((r for r in self.rivals if r['seat'] == self.defender), None)
    if not previous or previous['gap_m'] > 12 or previous['gap_m'] < -100:
        self.defender = None
    if self.defender is not None:
        self.goal, self.mode = self.defence_goal, 'DEFEND'
        return
    rear = max((r for r in self.rivals if -65 < r['gap_m'] < -12 and r['rate'] > .5), key=lambda r: r['gap_m'], default=None)
    if rear and not self.queue_context() and self.wet < .5 and o['tick']-self.pit_exit_tick > 300 and all(abs(r['gap_m']) > 12 for r in self.rivals) and all(abs(row[1]) < .002 for row in o['preview']['rows'][:6]):
        corner = next((row for row in o['preview']['rows'] if abs(row[1]) > .002), None)
        if corner:
            self.defender = rear['seat']
            self.goal = self.defence_goal = math.copysign(1.7, corner[1])
            self.mode = 'DEFEND'



"""Estimate guarded time to the same downstream station for hold and return."""

STEP = .25
HORIZON = 12.
RETURN_COOLDOWN = 2.


def downstream_station(driver, settle):
    distance = min(550., max(180., driver.v * 10.))
    minimum = max(120., driver.v * (settle + RETURN_COOLDOWN + .5))
    peak = low = driver.pace(driver.s)
    braking = False
    for travel in range(15, int(distance) + 1, 15):
        speed = driver.pace(driver.s + travel)
        if braking:
            low = min(low, speed)
            if travel >= minimum and speed >= low + 4.:
                return driver.s + travel
        else:
            peak = max(peak, speed)
            if speed <= peak - 6.:
                braking, low = True, speed
    return None


def forecast_rivals(driver, other_decel):
    """Roll the currently visible field forward within the forecast horizon."""
    peers = [(r, driver.s + r["gap_m"], r["speed_mps"]) for r in driver.rivals
             if -.1 < r["gap_m"] < 400.]
    frames = []
    for index in range(int(HORIZON / STEP)):
        frames.append(peers)
        elapsed = index * STEP
        next_peers = []
        for rival, station, speed in peers:
            recent = clip(rival["acceleration"], -6., 4.) if elapsed < .75 else 0.
            bend_limit = driver.pace(station + speed * STEP)
            change = min(recent, (bend_limit - speed) / STEP)
            following = max(0., speed + STEP * max(-other_decel, change))
            next_peers.append((rival, station + .5 * (speed + following) * STEP, following))
        peers = next_peers
    return frames


def guarded_speed(driver, goal, station, speed, elapsed, peers, own_decel, other_decel, response):
    """Price predicted following with the same stopping-distance assumptions."""
    cap = float("inf")
    for rival, other_station, other_speed in peers:
        gap = other_station - station
        if gap <= 0.:
            continue
        stop = other_speed / other_decel
        for dt in (0., .5, 1., 1.5, 2., 2.5, 3., 3.5, 4.):
            own_ahead = station + speed * dt
            moving = min(stop, dt)
            other_ahead = other_station + other_speed * moving - .5 * other_decel * moving * moving
            if abs(own_ahead - other_ahead) > 7.2 + speed * (response + .25):
                continue
            own_lane = driver.lane(own_ahead, goal, elapsed + dt)
            other_lane = driver.rival_lane(rival, other_ahead, elapsed + dt)
            if abs(own_lane - other_lane) < 2.7:
                available = max(0., gap - 7.2) + other_speed**2 / (2. * other_decel)
                delay = own_decel * response
                cap = min(cap, math.sqrt(delay**2 + 2. * own_decel * available) - delay)
                break
    return cap


def time_to_station(driver, endpoint, stay, frames, goal, settle, drive, own_decel, other_decel, response):
    station, speed = driver.s, driver.v
    for index, peers in enumerate(frames):
        elapsed = index * STEP
        limit = driver.at(stay, station + speed * .3)
        if goal == 0.:
            blend = min(1., (elapsed + STEP) / settle)
            limit += blend * (driver.pace(station + speed * .3) - limit)
        limit = min(limit, guarded_speed(driver, goal, station, speed, elapsed,
                                         peers, own_decel, other_decel, response))
        following = max(0., speed + clip(limit - speed, -own_decel * STEP, drive * STEP))
        travel = .5 * (speed + following) * STEP
        if station + travel >= endpoint:
            arrival = elapsed + STEP * (endpoint - station) / travel
            # A return is scored as a committed route through the re-entry cooldown.
            return arrival if goal != 0. or arrival >= settle + RETURN_COOLDOWN else None
        station += travel
        speed = following
    return None


def pass_times(driver):
    car = driver.c
    measured = car["n"] - driver.at(driver.safe_line, driver.s)
    settle = max(abs(driver.offset), abs(measured)) / 1.5 + .5
    endpoint = downstream_station(driver, settle)
    if endpoint is None or abs(driver.goal) < .25:
        return endpoint, None, None
    drive = clip((car["drive_force_n"][2] - car["drag_n"] - car["rolling_resistance_n"])
                 / car["effective_mass_kg"], .5, 10.)
    own_decel = min(20., .65 * car["brake_force_max_n"] / car["effective_mass_kg"]) * (1. - .45 * driver.wet)
    if driver.gg_active:
        own_decel = min(own_decel, max(.5, .70 * driver.brake_capacity()))
    other_decel = 30. * (1. - .45 * driver.wet)
    frames = forecast_rivals(driver, other_decel)
    stay = driver.prospective_corridor(driver.goal) if driver.gg_active else driver.envelope
    common = (settle, drive, own_decel, other_decel, .45 if driver.queue_context() else .25)
    hold = time_to_station(driver, endpoint, stay, frames, driver.goal, *common)
    back = time_to_station(driver, endpoint, stay, frames, 0., *common)
    return endpoint, hold, back
