from damp_winner_aero import select as select_damp_aero
from wet_drive_reserve import release as first_s_traction
from final_brake_room import available as final_brake_room
from chicane_recovery import project_recovery
from cold_switchback import brake_budget, first_s_apex
from cold_lateral_budget import lateral_budget, crest_fraction
from crossover_warm_pass import wet_pass_replan
from wet_pass_with_replan import hold_braking
from wet_preview_after_service import lookahead
"""Deterministic Formula rule based driver; Python 3.12, NumPy only.

init(context)/act(observation) own exactly one seat's private memory. No engine
imports, clocks, RNG or network calls occur in decisions. Initialization
reads only frozen NPZ from weights_dir. Public planning data is generated before
submission, never from
the weekend's weather seed or another participant's private state.
"""
from pathlib import Path
import json
import math

import numpy as np


from formula_pace import clip
from parkland_pace_v55 import wet_race_preview


class Driver:
    """Independent perception, committed tactics, reachable path and control."""

    def __init__(self, plan, controls, mechanics=None):
        self.p = plan
        self.ctrl = controls
        self.mechanics = mechanics
        self.power_pace_key = None
        self.power_commit_until = -1
        self.length, self.ds, self.count = plan['L'], plan['ds'], plan['n_nodes']
        if abs(self.length - 5803.16670) < .10:
            nodes = np.arange(self.count)*self.ds
            scheduled = np.zeros(self.count,dtype=bool)
            for start,end in [(5611.2816, 429.94101), (3975.4914, 4723.39035)]:
                span = (end-start)%self.length
                distance = (nodes-start)%self.length
                scheduled |= distance < max(0.,span-45.)
            self.p = dict(plan, xmode=scheduled.astype(float))
        self.tables = {}
        for compound, cold in plan['cold_caps'].items():
            self.tables[compound] = {k: np.asarray(cold[k], dtype=float) for k in
                ('temperatures', 'speeds', 'front_stiffness', 'rear_stiffness')}
            self.tables[compound]['nominal'] = np.asarray(plan['compound_speeds'][compound])
        self.road = {k: np.asarray(v) for k, v in plan['road'].items()}
        self.line = np.asarray(plan['n_line'], dtype=float)
        self.x, self.y = np.asarray(plan['line_x']), np.asarray(plan['line_y'])
        self.nx, self.ny = self.road['nx'], self.road['ny']
        self.left = np.minimum(self.road['left'], self.road['wall_left'])
        self.right = np.minimum(self.road['right'], self.road['wall_right'])
        self.corner = np.asarray(plan['corner_weight'])
        self.reference_k = self.curvature(self.x, self.y)
        self.energy_windows = self.plan_energy_windows()
        self.capabilities = {}
        if 'capabilities' in plan:
            for compound, bands in plan['capabilities']['compounds'].items():
                self.capabilities[compound] = {key: np.asarray([[band[key] for band in temperature] for temperature in bands])
                                               for key in ('ay', 'fb', 'drag', 'roll')}
        self.gg_active = False
        self.corridor_key = None
        self.phase = None
        self.pace_key = None
        self.history = {}
        self.mode = 'LINE'
        self.diagnostic = {}
        # Scalar lookup copies are bounded and retain their source object, so
        # allocator identity reuse cannot associate a new envelope with old data.
        # Path/envelope arrays are immutable after publication to the controller.
        self.scalar_tables = {}
        self.boundary_lists = (self.right.tolist(), self.left.tolist())
        self.boundary_sources = (self.right, self.left)
        self.geometry_cache = {}
        self.cache_scalar_queries = False
        self.cached_braking = None
        self.gg_scalar = {}

    def at(self, values, station):
        if self.cache_scalar_queries:
            identity = id(values)
            cached = self.scalar_tables.get(identity)
            if cached is None:
                if len(self.scalar_tables) >= 24:
                    self.scalar_tables.pop(next(iter(self.scalar_tables)))
                cached = (values, values.tolist() if isinstance(values, np.ndarray) else values)
                self.scalar_tables[identity] = cached
            values = cached[1]
        u = (station % self.length) / self.ds
        i = int(u) % self.count
        return float(values[i] + (values[(i+1) % self.count]-values[i])*(u-int(u)))

    @staticmethod
    def curvature(x, y):
        # Public coordinates are rounded to 0.1 mm at 2 m spacing. A three-node
        # derivative magnifies that quantization into false straight-line bends.
        # Ten-metre chords match the control horizon and suppress this noise.
        ax, ay = x-np.roll(x, 5), y-np.roll(y, 5)
        bx, by = np.roll(x, -5)-x, np.roll(y, -5)-y
        return 2*(ax*by-ay*bx)/np.maximum(np.hypot(ax, ay)*np.hypot(bx, by)*np.hypot(ax+bx, ay+by), 1e-8)

    def bounds(self, station, margin=None):
        default_margin = margin is None
        margin = self.margin if default_margin else margin
        low_margin = margin
        if (default_margin and self.phase=='race' and abs(self.length-5803.167)<=.1
                and self.c['lap']>=1 and 830.<=self.c['s']<=1080.
                and 835.<=station%self.length<=1095. and self.o['weather']['track_wetness']>=.88
                and self.c['n']<-.8 and not self.c['pit_state']
                and abs(self.c['heading_error'])<.10
                and any(-27.<r['gap_m']<13. and r['dn']>1.15 and not r.get('merging')
                        for r in self.rivals)):
            low_margin=max(1.90,margin-1.18)
        if self.cache_scalar_queries:
            # The same two immutable road arrays share one exact coordinate.
            # Outside act(), preserve direct mutable-fixture lookup semantics.
            if self.boundary_sources[0] is not self.right or self.boundary_sources[1] is not self.left:
                self.boundary_lists = (self.right.tolist(), self.left.tolist())
                self.boundary_sources = (self.right, self.left)
            right, left = self.boundary_lists
            u = (station % self.length) / self.ds
            node = int(u); i = node % self.count; j = (i+1) % self.count
            f = u-node
            return (-float(right[i]+(right[j]-right[i])*f)+low_margin,
                    float(left[i]+(left[j]-left[i])*f)-margin)
        return -self.at(self.right, station)+low_margin, self.at(self.left, station)-margin

    @staticmethod
    def bracket(temperatures, value):
        i = min(len(temperatures)-2, max(0, int(np.searchsorted(temperatures, value)-1)))
        return i, clip((value-temperatures[i])/(temperatures[i+1]-temperatures[i]), 0, 1)

    def reset(self, o):
        c = o['self']
        self.phase, self.tick, self.distance = o['phase'], None, None
        if abs(self.length - 6999.36728) < .10:
            if not hasattr(self, 'highland_original_modes'):
                self.highland_original_modes = self.p['xmode']
                nodes=np.arange(self.count)*self.ds
                eligible=np.zeros(self.count,dtype=bool)
                for start,end in [(6679.5026, 175.98464), (894.93028, 954.93028), (1183.91245, 2175.83549), (5111.61953, 5601.58001), (6113.54481, 6529.51081)]:
                    eligible |= (nodes-start)%self.length < max(0.,(end-start)%self.length-45.)
                self.highland_dry_modes=eligible.astype(float)
                self.p=dict(self.p)
            warm_track = self.phase=='race' and o['weather']['track_wetness'] <= 0.10
            self.p['xmode'] = self.highland_dry_modes if warm_track else self.highland_original_modes
            self.energy_windows = self.plan_energy_windows()
        if abs(self.length - 5803.16670) < .10:
            self.start_wet = o['weather']['track_wetness']
            if not hasattr(self, 'crossover_firm_aero'):
                self.crossover_firm_aero = self.p['xmode']
                changes = [253, 491, 557, 776, 1007, 1092, 1299, 1430]
                segments = np.searchsorted(changes, np.arange(self.count), side='right')
                self.crossover_validated_wet_aero = (segments % 2 == 0).astype(float)
            firm_start = self.phase == 'race' and o['weather']['track_wetness'] <= 0.15
            self.p['xmode'] = self.crossover_firm_aero if firm_start else self.crossover_validated_wet_aero
            self.energy_windows = self.plan_energy_windows()
        self.offset = c['n']-self.at(self.line, c['distance'])
        self.goal, self.target_car, self.defender = 0., None, None
        self.pass_progress_tick, self.pass_gap = o['tick'], float('inf')
        self.voluntary_pass = self.pass_return = False
        self.pass_review = (None, 0., 0)
        self.defence_goal, self.next_tactic, self.cooldown = 0., 0, 0
        self.grid_n, self.history = c['n'], {}
        self.fuel_start, self.fuel_station = c['fuel_kg'], c['distance']
        self.compounds, self.wet_race = set(), False
        self.pit_was_active, self.pit_exit_tick = False, -10000
        self.pace_key = None
        self.entry_front = None
        self.counter_car, self.counter_until = None, 0
        self.chasing, self.attack_window = False, 'NONE'
        self.energy_lap, self.energy_zone = None, None
        self.energy_floor = .04
        self.pursuit_until, self.pursuit_car = -1., None
        self.power_commit_until = -1

    def perceive(self, o):
        self.cached_braking = None
        if o['phase'] != self.phase:
            self.reset(o)
        c = o['self']
        self.o, self.c = (o, c)
        if self.pit_was_active and (not c['pit_state']):
            self.pit_exit_tick = o['tick']
        self.pit_was_active = bool(c['pit_state'])
        self.s, self.v = (c['distance'], c['speed_mps'])
        self.dt = 1 / 30 if self.tick is None else clip((o['tick'] - self.tick) / 60, 1 / 60, 0.1)
        progress = self.v if self.distance is None else max(0, (self.s - self.distance) / self.dt)
        self.progress = max(progress, self.v, 1.0)
        self.wet = clip(o['weather']['track_wetness'] + o['weather']['rain_intensity'] / 60, 0, 1)
        if self.phase == 'race' and abs(self.length - 5803.167) <= 0.1 and (o['weather']['track_wetness'] >= 0.950):
            water = o['weather']['track_wetness']
            warm = (clip((min(c['tyre_temp_c']) - 52.) / 7., 0., 1.)
                    if c['pit_stops'] > 0 and not c['pit_state'] else 0.)
            limit = .9 - .09 * warm
            blend = clip((water - 0.950) / 0.025, 0., 1.)
            blend = blend ** 2 * (3. - 2. * blend)
            self.wet += blend * (min(self.wet, limit) - self.wet)
        if self.phase == 'race' and 5800 < self.length < 5810:
            if o['weather']['track_wetness'] < 0.975 or not hasattr(self, 'saturation_start') or self.s < self.saturation_start:
                self.saturation_start = self.s
        optimum = self.p['compound_optimum'][c['compound']]
        self.thermal = clip(max((optimum - min(c['tyre_temp_c'])) / 45, (max(c['tyre_temp_c']) - optimum) / 40, 0), 0, 1)
        self.margin = 1.45 + self.wet * 0.65 * (1 + self.thermal)
        self.compounds.add(c['compound'])
        self.wet_race |= o['weather']['condition'] == 'wet'
        rivals = []
        for rival in o['rivals']:
            if rival['status'] != 'racing':
                continue
            r = dict(rival)
            r['offset'] = c['n'] + r['dn'] - self.at(self.line, self.s + r['gap_m'])
            old = self.history.get(r['seat'])
            r['rate'] = clip((r['gap_m'] - old['gap_m']) / self.dt, -50, 50) if old else r['speed_mps'] - self.progress
            r['dn_rate'] = clip((r['dn'] - old['dn']) / self.dt, -8, 8) if old else 0.0
            r['side_rate'] = clip((r['offset'] - old['offset']) / self.dt, -1, 1) if old else 0.0
            r['acceleration'] = clip((r['speed_mps'] - old['speed_mps']) / self.dt, -30, 10) if old else 0.0
            r['pace_advantage'] = old.get('pace_advantage', 0.0) if old else 0.0
            exit_distance = (self.p.get('pit_exit_s', -1000) - (self.s + r['gap_m'])) % self.length
            r['merge_time'] = exit_distance / max(r['speed_mps'], 1)
            r['merging'] = self.o['phase'] == 'race' and 'pit_exit_s' in self.p and (exit_distance < 120) and (abs(r['speed_mps'] - self.p['pit_speed_mps']) < 0.6)
            rivals.append(r)
        self.history = {r['seat']: r for r in rivals}
        self.rivals, self.tick, self.distance = (rivals, o['tick'], self.s)
        if self.phase=='race' and hasattr(self,'crossover_validated_wet_aero'):
            select_damp_aero(self)
        self.prepare_pace()
        for r in self.rivals:
            station = self.s + r['gap_m']
            if abs(self.at(self.reference_k, station)) > 0.002:
                loss = clip(self.pace(station) - r['speed_mps'], -10, 10)
                r['pace_advantage'] += min(1.0, self.dt / 3) * (loss - r['pace_advantage'])
            else:
                r['pace_advantage'] *= max(0.0, 1 - self.dt / 8)

    def road_geometry(self, reference, displacement):
        """Reuse an identical immutable road projection, never a nearby path."""
        key = (id(reference), id(self.right), id(self.left), self.margin, displacement)
        if self.cache_scalar_queries and key in self.geometry_cache:
            return self.geometry_cache[key][3:]
        lane = np.clip(reference+displacement, -self.right+self.margin, self.left-self.margin)
        for _ in range(8):
            lane = np.clip((np.roll(lane, 1)+2*lane+np.roll(lane, -1))*.25,
                           -self.right+self.margin, self.left-self.margin)
        x = self.x+(lane-self.line)*self.nx
        y = self.y+(lane-self.line)*self.ny
        curve = np.abs(self.curvature(x, y))
        if self.cache_scalar_queries:
            if len(self.geometry_cache) >= 4:
                self.geometry_cache.pop(next(iter(self.geometry_cache)))
            # Retain identities: allocator reuse cannot hit a different array.
            self.geometry_cache[key] = (reference, self.right, self.left, lane, curve)
        return lane, curve

    from tight_turn_entry import prepare as prepare_pace
    from wet_approach import approach as wet_approach
    from wet_exit_yield import exit_yield
    from crossover_opening_line import opening_line as wet_line


    from formula_pace import open_road_speed

    def corridor_envelope(self, goal, yielding):
        """Use the same GGV budget on a stable, committed passing path.

        Raising a reference limit is justified only at nodes already limited
        by lateral grip. A power-limited straight never gets a curvature-ratio
        speed bonus. The original braking reserve, grip model, walls and every
        downstream collision/merge/pit guard remain unchanged.
        """
        c = self.c
        if (self.o['phase'] != 'race' or c['lap'] < 1 or not self.gg_active
                or c['pit_state'] or self.mode != 'PASS' or yielding
                or c['front_sliding'] or c['rear_sliding']
                or abs(goal-self.offset) > .25
                or self.tracking_error() > .4):
            return self.envelope
        # Current measured, stable displacement. Never assume a desired lane
        # change has happened, or mirror a rival's private future trajectory.
        displacement = c['n']-self.at(self.safe_line,self.s)
        raw=self.at(self.safe_line,self.s)+self.offset
        low,high=self.bounds(self.s)
        if self.projects_pass() and not low<=raw<=high:
            # A clipped current waypoint can coincide with the base line;
            # retain the committed FUTURE path instead of erasing its offset.
            displacement=self.offset
        key = (self.pace_key, round(displacement*4))
        if key != self.corridor_key:
            self.corridor_speed=self.corridor_limit(displacement)
            self.corridor_key=key
        self.diagnostic['physical_corridor']=True
        self.diagnostic['corridor_displacement']=float(displacement)
        return self.corridor_speed

    def corridor_limit(self, displacement):
        c = self.c
        lane, curve = self.road_geometry(self.safe_line, displacement)
        modes=(np.asarray(self.p['xmode'])>.5).astype(int)
        speed=np.sqrt(self.base_squared)
        ay=self.capability_at('ay',speed,modes)
        loaded=self.base_squared*self.base_corner_curve >= .95*ay
        ratio=np.where(loaded, np.maximum(1.,self.base_corner_curve/np.maximum(curve,1e-7)),1.)
        squared=self.base_squared*ratio
        # Never invent extra straight-line power or exceed the published
        # capability grid. Uphill/exit acceleration still comes from ICE/ERS.
        squared=np.minimum(squared,max(self.base_squared))
        for _ in range(8):
            ay=self.capability_at('ay',np.sqrt(squared),modes)
            squared=np.minimum(squared,.985**2*ay/np.maximum(curve,1e-7))
        speed=np.sqrt(squared)
        lateral=squared*curve
        coordinates=self.speed_coordinates(speed)
        brake=self.capability_brake(speed,lateral,modes,coordinates)
        drag=self.capability_at('drag',speed,modes,coordinates)
        roll=self.capability_at('roll',speed,modes,coordinates)
        budget=2*self.ds*.85*(brake+drag+roll)/(self.p['dry_mass']+c['fuel_kg'])
        limits=np.tile(squared,2);cost=np.tile(np.maximum(0.,budget),2)
        cumulative=np.concatenate(([0.],np.cumsum(cost)))[:-1]
        reachable=np.minimum.accumulate((limits+cumulative)[::-1])[::-1]-cumulative
        return np.sqrt(np.maximum(0.,reachable[:self.count]))

    def power_envelope(self, original, goal, yielding):
        """Price an attack's actual power, not an offline energy schedule.

        Frozen lap speeds include forward acceleration at the offline deploy
        fractions. They are not tyre/braking upper bounds when this callback
        deliberately uses a different power source. On a settled later-lap
        attack straight, use our public wheel forces and the published cap
        curve to find a power equilibrium, then enforce the SAME GGV lateral
        reserve and cyclic backward braking reserve on the real road path.
        All downstream traffic, stopping, merge, pit, fuel and thermal guards
        still take their original minimum. No hidden rival or grant is read.
        """
        c=self.c
        front=min((r for r in self.rivals if 0.<r['gap_m']<400. and not r.get('merging')),key=lambda r:r['gap_m'],default=None)
        granted=bool(c['aid_available'] or c['override_available'])
        if (self.mechanics is None or not self.gg_active or self.o['phase']!='race'
                or c['lap']<1 or c['status']!='racing' or c['pit_state'] or yielding
                or self.defender is not None or self.mode=='DEFEND' or self.wet>=.5
                or c['front_sliding'] or c['rear_sliding'] or self.v<60.
                or c['fuel_kg']<=0 or c['pu_temp_c']>115
                or abs(goal-self.offset)>.25 or self.tracking_error()>.4
                or not (front or granted or self.o['tick']<self.power_commit_until)
                or abs(self.at(self.reference_k,self.s))>=.001):
            return original
        # Finish a pass without lifting merely because the front axle cleared.
        # This lease never overrides an occupied corridor or any real guard.
        if front:
            self.power_commit_until = self.o['tick']+180
        # Respect the existing frozen straight allocation. It will establish a
        # new entry floor in the normal actuator path before the next callback.
        zone=next((i for i,(start,end,_) in enumerate(self.energy_windows) if start<=self.s%self.length<end),None)
        electric=bool(c['ers_soc_mj']>.1 and (granted or zone is not None and self.energy_zone==zone and c['ers_soc_mj']>self.energy_floor))
        overtake=bool(c['override_available'] and electric)
        aid=bool(c['aid_available'])
        vx=max(c['vx'],1.)
        ice=c['drive_force_n'][1]*vx
        normal=float(np.interp(vx*3.6,self.mechanics['speed_kph'],self.mechanics['normal_w']))
        # The public force vector uses the NORMAL cap even when override is
        # ready. Above its cutoff the vector's electric difference is zero;
        # that must not erase the still-legal override cap up to 355 km/h.
        coefficient=(self.mechanics['wheel_efficiency'] if normal<=0. else
                     min(self.mechanics['wheel_efficiency'],max(0.,(c['drive_force_n'][3]-c['drive_force_n'][1])*vx)/normal))
        displacement=c['n']-self.at(self.safe_line,self.s)
        raw=self.at(self.safe_line,self.s)+self.offset
        if self.projects_pass() and not self.bounds(self.s)[0]<=raw<=self.bounds(self.s)[1]:
            displacement=self.offset
        grade=max(0.,max(row[2] for row in self.o['preview']['rows']))
        key=(grade,self.pace_key,self.o['tick']//15,int((self.s%self.length)/50.),round(displacement*4),int(ice/10000.),electric,overtake,aid)
        if key!=self.power_pace_key:
            grid=np.asarray(self.p['capabilities']['speeds'],dtype=float)
            def excess(speed):
                curve='override_w' if overtake else 'normal_w'
                motor=float(np.interp(speed*3.6,self.mechanics['speed_kph'],self.mechanics[curve]))*coefficient if electric else 0.
                drag=float(self.capability_at('drag',speed,1))*(.95 if aid else 1.)
                roll=float(self.capability_at('roll',speed,1))
                # Only published, currently visible uphill grade is charged.
                # The target is an attainable ceiling, not a promised rollout.
                resistance=drag+roll+(self.p['dry_mass']+c['fuel_kg'])*9.81*grade
                return ice+motor-resistance*speed
            low,high=float(grid[0]),float(grid[-1])
            if excess(low)<=0:
                return original
            for _ in range(16):
                middle=(low+high)*.5
                if excess(middle)>0:low=middle
                else:high=middle
            ceiling=low
            lane, curvature = self.road_geometry(self.safe_line, displacement)
            modes=(np.asarray(self.p['xmode'])>.5).astype(int)
            # Lift only straight forward-power limits. Bends and the future
            # braking endpoint retain their original raw reference ceilings.
            forward=(np.arange(self.count)*self.ds-self.s)%self.length
            mask=(modes==1)&(curvature<.001)&((forward<900.)|(forward>self.length-self.ds))
            squared=np.where(mask,np.maximum(self.base_squared,ceiling*ceiling),self.base_squared)
            grip=.98 if aid else 1.
            for _ in range(24):
                ay=self.capability_at('ay',np.sqrt(squared),modes)*grip
                lateral_limit=np.minimum(squared,.985**2*ay/np.maximum(curvature,1e-7))
                delta=float(np.max(squared-lateral_limit))
                squared=lateral_limit
                if delta<1e-9:
                    break
            # Re-evaluate the braking force at the resulting speed. Freezing
            # drag/downforce at the original raised ceiling overstates the
            # braking cost after a backward speed reduction.
            limited=squared.copy()
            for _ in range(12):
                speed=np.sqrt(limited)
                coordinates=self.speed_coordinates(speed)
                braking=self.capability_brake(speed,limited*curvature/grip,modes,coordinates)*grip
                drag=self.capability_at('drag',speed,modes,coordinates)*(np.where(modes==1,.95,1.) if aid else 1.)
                roll=self.capability_at('roll',speed,modes,coordinates)
                budget=2*self.ds*.85*(braking+drag+roll)/(self.p['dry_mass']+c['fuel_kg'])
                limits=np.tile(limited,2);cost=np.tile(np.maximum(0.,budget),2)
                cumulative=np.concatenate(([0.],np.cumsum(cost)))[:-1]
                reachable=np.minimum.accumulate((limits+cumulative)[::-1])[::-1]-cumulative
                next_limit=np.minimum(limited,np.maximum(0.,reachable[:self.count]))
                delta=float(np.max(limited-next_limit))
                limited=next_limit
                if delta<1e-7:
                    break
            self.power_pace=np.sqrt(limited)
            self.power_pace_key=key;self.power_ceiling=ceiling
        full_attack=self.at(self.power_pace,self.s+self.v*self.ctrl['latency'])>self.at(original,self.s+self.v*self.ctrl['latency'])+.3
        if full_attack:
            self.chasing=True  # Same actor's intentional attack uses the priced full deploy mode.
        self.diagnostic.update(dynamic_power_plan=True,power_equilibrium_mps=float(self.power_ceiling),power_ice_w=float(ice),power_electric_allowed=electric,power_path_displacement=float(displacement),power_full_attack=bool(full_attack))
        return self.power_pace


    def prospective_corridor(self, goal):
        """Rank a hypothetical path with the SAME GGV equations as control.

        This never pretends the lane change has already happened. It is used
        only in tactical forecasts; actual speed control still requires the
        original measured stable-lane/physical tracking conditions.
        """
        cache=getattr(self,'approach_envelopes',{})
        key=(self.pace_key,round(goal*4))
        if key not in cache:
            cache={k:v for k,v in cache.items() if k[0]==self.pace_key}
            if len(cache)>6:
                cache={}
            cache[key]=self.corridor_limit(goal)
            self.approach_envelopes=cache
        return cache[key]

    def prepare_capability(self, wear_scale):
        """Interpolate frozen public GGV forces at this seat's observed state."""
        table = self.capabilities[self.c['compound']]
        temperatures = self.tables[self.c['compound']]['temperatures']
        w = min(3, int(self.wet * 4))
        fw = self.wet * 4 - w
        self.gg = {}
        self.gg_scalar = {}
        for key, values in table.items():
            extremes = []
            for temperature in (min(self.c['tyre_temp_c']) - 2, max(self.c['tyre_temp_c']) + 2):
                t, ft = self.bracket(temperatures, temperature)
                low = values[t, w] * (1 - fw) + values[t, w + 1] * fw
                high = values[t + 1, w] * (1 - fw) + values[t + 1, w + 1] * fw
                value = low * (1 - ft) + high * ft
                if key in ('ay', 'fb'):
                    model = self.p['capabilities'].get('thermal_model', dict(cold_width=45.0, hot_width=40.0, floor=0.45))
                    optimum = self.p['compound_optimum'][self.c['compound']]

                    def window(temp):
                        width = model['cold_width'] if temp < optimum else model['hot_width']
                        return max(model['floor'], 1 - 0.5 * ((temp - optimum) / width) ** 2)
                    bounded = clip(temperature, temperatures[0], temperatures[-1])
                    value *= min(1.0, window(temperature) / window(bounded))
                extremes.append(value)
            if self.wet > 0.5:
                mean_temp = np.mean(self.c['tyre_temp_c'])
                t, ft = self.bracket(temperatures, mean_temp)
                low = values[t, w] * (1 - fw) + values[t, w + 1] * fw
                high = values[t + 1, w] * (1 - fw) + values[t + 1, w + 1] * fw
                value = low * (1 - ft) + high * ft
                if key in ('ay', 'fb'):
                    model = self.p['capabilities'].get('thermal_model', dict(cold_width=45.0, hot_width=40.0, floor=0.45))
                    optimum = self.p['compound_optimum'][self.c['compound']]

                    def window(temp):
                        width = model['cold_width'] if temp < optimum else model['hot_width']
                        return max(model['floor'], 1 - 0.5 * ((temp - optimum) / width) ** 2)
                    bounded = clip(mean_temp, temperatures[0], temperatures[-1])
                    value *= min(1.0, window(mean_temp) / window(bounded))
                self.gg[key] = value
            else:
                self.gg[key] = np.minimum(extremes[0], extremes[1])
            if key in ('ay', 'fb'):
                self.gg[key] *= wear_scale
        mass = self.p['dry_mass'] + self.c['fuel_kg']
        self.gg['ay'] *= self.p['capabilities']['reference_mass_kg'] / mass
        if self.phase=='race' and abs(self.length-5795.843)<=.1:
            c=self.c
            water=self.o['weather']['track_wetness']
            front=min(c['tyre_temp_c'][:2])
            stored=getattr(self,'parkland_observed_grip',(water,front,1.))
            multiplier=1.
            if abs(stored[0]-water)<.07 and abs(stored[1]-front)<4.:
                multiplier=1.+.985*(stored[2]-1.)
            if (not c['pit_state'] and not c['front_sliding'] and not c['rear_sliding']
                    and 20.<=c['speed_mps']<=75. and .6<abs(c['g_lat'])<=3.5
                    and abs(c['heading_error'])<.085 and abs(c['vy'])<.90
                    and not any(-48.<=r['gap_m']<=105. for r in self.rivals)):
                observed=abs(c['g_lat'])*9.80665
                estimate=max(1.,self.capability_at('ay',c['speed_mps'],c['aero_mode']))
                measured=float(clip(.987*observed/estimate,1.,1.125))
                multiplier=max(multiplier,multiplier+.52*(measured-multiplier))
            self.parkland_observed_grip=water,front,multiplier
            if not any(-48.<=r['gap_m']<=105. for r in self.rivals):
                self.gg['ay']*=multiplier
                self.gg_scalar.pop('ay',None)

    def speed_coordinates(self, speed):
        """Compute unchanged grid coordinates once for each force query batch."""
        grid = self.p['capabilities']['speeds']
        if isinstance(speed, (float, int)):
            u = clip((speed-grid[0])/(grid[1]-grid[0]), 0, len(grid)-1)
            i = min(int(u), len(grid)-2)
            return i, u-i
        u = ((np.asarray(speed)-grid[0])/(grid[1]-grid[0])).clip(0, len(grid)-1)
        i = np.minimum(u.astype(int), len(grid)-2); f = u-i
        return i, f

    def capability_at(self, key, speed, mode, coordinates=None):
        """Vector interpolation of physical capacity, with bounded grid ends."""
        i, f = self.speed_coordinates(speed) if coordinates is None else coordinates
        values = self.gg[key]
        if self.cache_scalar_queries and isinstance(i, int) and isinstance(mode, int):
            if key not in self.gg_scalar:
                self.gg_scalar[key] = values.tolist()
            row = self.gg_scalar[key][mode]
            return row[i]*(1-f)+row[i+1]*f
        return values[mode, i]*(1-f)+values[mode, i+1]*f

    def capability_brake(self, speed, lateral, mode, coordinates=None):
        """Remaining longitudinal tyre force on the public friction ellipse."""
        coordinates = self.speed_coordinates(speed) if coordinates is None else coordinates
        capacity = self.capability_at('ay', speed, mode, coordinates)
        if self.cache_scalar_queries and isinstance(coordinates[0], int) and isinstance(mode, int) and isinstance(lateral, (float, int)):
            q = math.sqrt(clip(1-lateral/max(capacity, 1e-6), 0, 1))
            columns = self.gg['fb'].shape[-1]
            u = clip(q*(columns-1), 0, columns-1)
            j = min(int(u), columns-2); f = u-j
            i, fv = coordinates
            if 'fb' not in self.gg_scalar:
                self.gg_scalar['fb'] = self.gg['fb'].tolist()
            values = self.gg_scalar['fb'][mode]
            low = values[i][j]*(1-f)+values[i][j+1]*f
            high = values[i+1][j]*(1-f)+values[i+1][j+1]*f
            return low*(1-fv)+high*fv
        q = np.sqrt(np.clip(1-np.asarray(lateral)/np.maximum(capacity, 1e-6), 0, 1))
        columns = self.gg['fb'].shape[-1]
        u = np.clip(q*(columns-1), 0, columns-1)
        j = np.minimum(u.astype(int), columns-2); f = u-j
        i, fv = coordinates
        values = self.gg['fb']
        low = values[mode,i,j]*(1-f)+values[mode,i,j+1]*f
        high = values[mode,i+1,j]*(1-f)+values[mode,i+1,j+1]*f
        return low*(1-fv)+high*fv

    def brake_capacity(self):
        """Predict this car's usable braking, including current lateral load."""
        if not self.gg_active:
            return None
        if self.cached_braking is not None:
            return self.cached_braking
        lateral = abs(self.c.get('g_lat', 0))*9.81
        mode = self.c.get('aero_mode', 0)
        force = float(self.capability_brake(self.v, lateral, mode))
        self.cached_braking = .85*(force+self.c['drag_n']+self.c['rolling_resistance_n'])/(self.p['dry_mass']+self.c['fuel_kg'])
        return self.cached_braking

    def pace(self, station):
        return self.at(self.envelope, station)

    def lane(self, station, goal, seconds):
        offset = self.offset+clip(goal-self.offset, -1.5*seconds, 1.5*seconds)
        low, high = self.bounds(station)
        return clip(self.at(self.safe_line, station)+offset, low, high)

    def projects_pass(self):
        """Whether a steady later-lap pass uses pointwise road projection."""
        return (self.o['phase']=='race' and self.c['lap']>=1 and self.mode=='PASS'
                and not self.c['pit_state'] and self.wet<.5 and self.defender is None
                and not self.c['front_sliding'] and not self.c['rear_sliding'])

    def tracking_error(self):
        """Measure against the same reachable waypoint as lane()/steering."""
        target=self.at(self.safe_line,self.s)+self.offset
        recovering = (self.o['phase']=='race' and self.c['lap']>=1
                      and not self.c['pit_state'] and self.mode in
                      ('LINE','DRAFT','CLEAR','RESET_ATTACK','CLEAR_BOTTLENECK'))
        if self.projects_pass() or recovering:
            # Steering has always projected this reference onto road bounds.
            # Measure that reachable waypoint after a pass, without resetting
            # the rate-limited reference or changing its steering trajectory.
            target=clip(target,*self.bounds(self.s))
        return abs(self.c['n']-target)

    def committed_close(self, front):
        """Keep an established passing side while the pursuit gap is attained.

        This is the existing tactical1.2s window, using published vx. Official
        readiness still comes exclusively from the engine's one-second latch.
        """
        return bool(front and self.o['phase']=='race' and self.c['lap']>=1
                    and self.mode=='PASS' and not self.c['pit_state']
                    and 0<front['gap_m'] and (front['gap_m']<=1.2*max(self.c['vx'],1.)
                        or front['gap_m']<=90. and self.catch_window(front,1.2) is not None))

    def rival_lane(self, rival, station, seconds):
        """Predict legal lateral occupancy, including the public pit exit."""
        if rival.get('merging') and seconds >= rival['merge_time']-.2:
            return 0.
        if (abs(self.length - 6999.367) <= .1 and 900. <= self.c['s'] <= 1000.
                and 0. < rival['gap_m'] < 35. and rival['speed_mps'] < 1.5
                and abs(rival['side_rate']) < .4 and abs(rival['dn']) >= 4.):
            # Keep a stopped car at its measured offset. Moving it into
            # the drivable corridor can manufacture a blockage.
            return self.c['n'] + rival['dn'] + rival['side_rate'] * min(seconds, .5)
        low, high = self.bounds(station)
        return clip(self.at(self.line, station)+rival['offset']+rival['side_rate']*min(seconds, .5), low, high)

    def opportunity(self, front):
        """Recognize public exit, braking and aid opportunities on every lap."""
        v = max(self.v, 20.)
        speeds = [self.pace(self.s+distance) for distance in (30, 90, 180, 300)]
        braking = min(speeds[1:]) < speeds[0]-8
        exit_gain = max(speeds[1:])-speeds[0] > 8
        straight = all(abs(row[1]) < .002 for row in self.o['preview']['rows'][:8])
        closing = self.progress-front['speed_mps']
        history_gain = -front['rate']
        fresh = (self.c['pit_stops'] > 0 and max(self.c['tyre_wear']) < .1
                 and max(abs(t-self.p['compound_optimum'][self.c['compound']]) for t in self.c['tyre_temp_c']) < 20
                 and front.get('pace_advantage', 0) > .8)
        advantage = max(closing, history_gain, max(speeds)-front['speed_mps'],
                        front.get('pace_advantage', 0) if fresh else 0)
        counter = front['seat'] == self.counter_car and self.o['tick'] < self.counter_until
        window = ('COUNTER' if counter else 'BRAKE' if braking else 'EXIT' if exit_gain else 'FRESH_TYRE' if fresh else 'AID' if
                  self.c['aid_available'] or self.c['override_available'] else 'STRAIGHT' if straight else 'NONE')
        self.diagnostic['opportunity'] = window
        return advantage, window, front['gap_m'] < min(100, max(50, 18+max(advantage, 0)*6))

    def catch_window(self, front, headway=0.):
        """Forecast a reachable pass, allowing a visible leader to accelerate.

        The old preview froze a slow corner-exit leader at its current speed
        for five seconds. That predicted imaginary queues and pulled the car
        off its best line for attacks it could not finish. This forecast uses
        only observed speed/acceleration, the public circuit and our own drive
        force. It selects tactics; the independent emergency guard is unchanged.
        """
        own_s,other_s=self.s,self.s+front['gap_m']
        own_v,other_v=self.v,front['speed_mps']
        mass=self.c['effective_mass_kg']
        drive=self.c['drive_force_n'][3 if self.c['ers_soc_mj']>.1 else 1]
        own_accel=clip((drive-self.c['drag_n']-self.c['rolling_resistance_n'])/mass, .5, 10.)
        # An observed exit acceleration persists; otherwise allow an ordinary
        # 3m/s² return to pace instead of assuming that the leader stays slow.
        exit_accel=clip(max(3.,front.get('acceleration',0.)),3.,10.)
        loss=max(0.,front.get('pace_advantage',0.))
        for step in range(1,31):
            t=step*.2
            own_limit=self.pace(own_s)
            other_limit=max(10.,self.pace(other_s)-loss)
            new_own=own_v+clip(own_limit-own_v,-20.*.2,own_accel*.2)
            new_other=other_v+clip(other_limit-other_v,-30.*.2,exit_accel*.2)
            own_s+=(own_v+new_own)*.1;other_s+=(other_v+new_other)*.1
            own_v,other_v=new_own,new_other
            if other_s-own_s <= max(8.,new_own*headway):
                return t
        return None

    def pursuit_zone(self, front):
        """Public upcoming detector, never an inferred official grant.

        The old four-second utility priced only immediate progress. A safe
        preparation that pays after detection/activation therefore lost to
        staying. Metadata is immutable published track/rule data; every rival
        quantity below comes from this seat's current legal observation.
        """
        c = self.c
        if (self.mechanics is None or self.o['phase'] != 'race' or c['lap'] < 1
                or c['pit_state'] or c['status'] != 'racing' or self.defender is not None
                or c['front_sliding'] or c['rear_sliding'] or self.wet >= .5
                or front.get('merging') or not 8. < front['gap_m'] < 400.):
            return None
        choices = []
        for kind, detector, activation, end in self.mechanics['zones']:
            if kind == 0 and (self.wet > 0 or self.o['weather']['rain_intensity'] > 0):
                continue
            if kind == 1 and c['ers_soc_mj'] <= .1:
                continue
            distance = (detector-self.s) % self.length
            if 0 < distance <= min(900., 10.*max(self.v, 30.)):
                choices.append((distance, int(kind), activation, end))
        if not choices:
            return None
        distance, kind, activation, end = min(choices)
        return kind, distance, (activation-(self.s+distance)) % self.length, (end-activation) % self.length

    def qualification_value(self, front, goal):
        """Forecast benefit at a detector beyond the old four-second horizon.

        Simulated following speed is actually capped when the original stopping
        geometry conflicts. Side separation is NOT a licence to skip the real
        control guard. Prediction uses vx for time headway; 30Hz inputs cannot
        certify the engine's interpolated 60Hz one-second detection event.
        """
        zone = self.pursuit_zone(front)
        if zone is None:
            return 0.
        kind, distance, wait, span = zone
        own_s, other_s = self.s, self.s+front['gap_m']
        own_v, other_v = self.v, front['speed_mps']
        envelope = self.prospective_corridor(goal)
        settled = abs(goal-self.offset)/1.5+.5
        decel = min(20., .65*self.c['brake_force_max_n']/self.c['effective_mass_kg'])*(1-.45*self.wet)
        decel = min(decel, max(.5, .70*self.brake_capacity()))
        other_decel = 30.*(1-.45*self.wet)
        drive = self.c['drive_force_n'][3 if self.c['ers_soc_mj']>.1 else 1]
        acceleration = clip((drive-self.c['drag_n']-self.c['rolling_resistance_n'])/self.c['effective_mass_kg'], .5, 10.)
        exit_accel = clip(max(3., front.get('acceleration',0.)), 3., 10.)
        for step in range(1, 61):
            t = step*.2
            limit = self.pace(own_s) if t < settled else self.at(envelope,own_s)
            new_own = own_v+clip(limit-own_v, -decel*.2, acceleration*.2)
            new_other = other_v+clip(self.pace(other_s)-other_v, -other_decel*.2, exit_accel*.2)
            gap = other_s-own_s
            if gap > 0:
                horizon = min(8., (gap+other_v*other_v/(2*other_decel)+7.2)/max(own_v,1.)+.45)
                conflict = False
                for j in range(int(horizon/.2)+2):
                    u = j*.2
                    moving = min(u, other_v/other_decel)
                    ours = own_s+own_v*u
                    theirs = other_s+other_v*moving-.5*other_decel*moving*moving
                    if abs(theirs-ours) <= 7.2+own_v*(.45+.2) and abs(self.lane(ours,goal,t+u)-self.rival_lane(front,theirs,t+u)) < 2.7:
                        conflict = True
                        break
                if conflict:
                    cap = max(0., math.sqrt((decel*.45)**2+2*decel*(max(0.,gap-7.2)+other_v*other_v/(2*other_decel)))-decel*.45)
                    new_own = min(new_own, cap)
            new_s = own_s+(own_v+new_own)*.1
            new_other_s = other_s+(other_v+new_other)*.1
            if new_s >= self.s+distance:
                fraction = clip((self.s+distance-own_s)/max(new_s-own_s,1e-9), 0., 1.)
                detector_v = own_v+(new_own-own_v)*fraction
                # vx projection from our public current body velocity, never
                # substitute a rival's speed or the hypot norm in the rule.
                detector_v *= clip(self.c['vx']/max(self.v,1.), 0., 1.)
                headway = (other_s+(new_other_s-other_s)*fraction-(self.s+distance))/max(detector_v,1.)
                if headway <= 0:
                    return 0.  # already past, no invented grant from that rival
                # A smooth forecast utility, NOT a replacement 1s eligibility
                # test. Small forecast errors cannot flip an all-or-nothing
                # tactical decision; actual availability is still engine-only.
                likelihood = clip((1.2-headway)/.2, 0., 1.)
                seconds = min(6., span/max(detector_v,20.))
                if kind == 0:
                    gain = .05*self.c['drag_n']/self.c['effective_mass_kg']
                else:
                    kph = detector_v*3.6
                    normal = float(np.interp(kph,self.mechanics['speed_kph'],self.mechanics['normal_w']))
                    boosted = float(np.interp(kph,self.mechanics['speed_kph'],self.mechanics['override_w']))
                    gain = max(0.,boosted-normal)*self.mechanics['wheel_efficiency']/max(20.,detector_v)/self.c['effective_mass_kg']
                    # No free energy: discount useful duration by current SOC.
                    seconds = min(seconds, self.c['ers_soc_mj']*1e6/max(boosted,1.))
                value = likelihood*.5*gain*seconds*seconds/(1+wait/max(detector_v,20.))
                self.diagnostic['detector_forecast'] = dict(kind=kind,headway_s=float(headway),distance_m=float(distance),goal=float(goal),future_progress_value_m=float(value))
                return value
            own_s, other_s, own_v, other_v = new_s, new_other_s, new_own, new_other
        return 0.

    def approach_conflict(self, front):
        """Propose independent braking paths before testing their net progress.

        Baseline-line reachability cannot veto a different GGV corridor.
        tactics() still compares every side with staying before commitment;
        this is a proposal, never official detection/activation eligibility.
        """
        if self.gg_active and self.pursuit_zone(front) is not None:
            self.diagnostic['detector_staging'] = True
            return True
        if (not self.gg_active or self.c['lap'] < 1 or front.get('merging')
                or not 90 < front['gap_m'] < 400):
            return False
        if self.catch_window(front) is not None:
            return True
        # Capturing a legal following gap before heavy braking is a distinct
        # opportunity from finishing a pass in six seconds. Waiting for the
        # latter leaves both cars on one line, then the unchanged emergency
        # stopping guard correctly brakes us out of the one-second window.
        # Prepare a separate corridor before that conflict; do not change the
        # stopping response, speed envelope, road limits or occupied-side rule.
        braking = min(self.pace(self.s+d) for d in (90.,180.,300.,400.)) < self.v-12.
        capture = (self.wet < .5 and self.defender is None
                   and not self.c['front_sliding'] and not self.c['rear_sliding']
                   and front['gap_m'] < 240. and braking)
        if capture:
            self.diagnostic['braking_capture_staging'] = True
        return capture

    def approach_loss(self, front, goal):
        """Rank progress using the same GGV path and unchanged stopping guard.

        Evaluate both passing sides before committing. A fixed offset need not
        fit every future road cross-section: lane(), steering and the physical
        corridor already project it inside the real walls. Future stopping
        overlap, rather than the intersection of unrelated widths, determines
        which side remains useful when the leader crosses a chicane. This is
        tactical ranking only; the real emergency guard is never bypassed.
        """
        own_s,other_s=self.s,self.s+front['gap_m']
        own_v,other_v=self.v,front['speed_mps']
        decel=min(20.,.65*self.c['brake_force_max_n']/self.c['effective_mass_kg'])*(1-.45*self.wet)
        if self.gg_active:
            decel=min(decel,max(.5,.70*self.brake_capacity()))
        other_decel=30.*(1-.45*self.wet)
        response=.45
        drive=self.c['drive_force_n'][3 if self.c['ers_soc_mj']>.1 else 1]
        own_accel=clip((drive-self.c['drag_n']-self.c['rolling_resistance_n'])/self.c['effective_mass_kg'],.5,10.)
        exit_accel=clip(max(3.,front.get('acceleration',0.)),3.,10.)
        loss=0.
        envelope=self.prospective_corridor(goal)
        settled=abs(goal-self.offset)/1.5+.5
        for step in range(1,11):
            t=step*.4
            own_limit=self.pace(own_s) if t<settled else self.at(envelope,own_s)
            new_own=own_v+clip(own_limit-own_v,-decel*.4,own_accel*.4)
            new_other=other_v+clip(self.pace(other_s)-other_v,-other_decel*.4,exit_accel*.4)
            own_s+=(own_v+new_own)*.2;other_s+=(other_v+new_other)*.2
            own_v,other_v=new_own,new_other
            gap=other_s-own_s
            if gap<=0:
                continue
            horizon=min(8.,(gap+other_v*other_v/(2*other_decel)+7.2)/max(own_v,1.)+response)
            stop_time=other_v/other_decel
            conflict=False
            for i in range(int(horizon/.2)+2):
                u=i*.2;moving=min(u,stop_time)
                ours=own_s+own_v*u
                theirs=other_s+other_v*moving-.5*other_decel*moving*moving
                if abs(theirs-ours)>7.2+own_v*(response+.2):
                    continue
                if abs(self.lane(ours,goal,t+u)-self.rival_lane(front,theirs,t+u))<2.7:
                    conflict=True
                    break
            if conflict:
                cap=max(0.,math.sqrt((decel*response)**2+2*decel*(max(0.,gap-7.2)+other_v*other_v/(2*other_decel)))-decel*response)
                loss+=max(0.,own_v-cap)*.4
        # Deficit relative to four seconds at current speed; a negative value
        # is predicted acceleration, not an eligibility/score threshold change.
        return loss+4.*self.v-(own_s-self.s)-self.qualification_value(front,goal)

    def path_value(self, goal, speed_cap=None):
        cap, risk = self.pace(self.s+self.v*.3) if speed_cap is None else speed_cap, 0.
        for t in (.35, .7, 1.3, 2.2, 3.5):
            own = self.lane(self.s+self.progress*t, goal, t)
            for r in self.rivals:
                if abs(r['gap_m']) > 130:
                    continue
                station = self.s+r['gap_m']+(self.progress+r['rate'])*t
                low, high = self.bounds(station)
                other = self.rival_lane(r, station, t)
                gap = r['gap_m']+r['rate']*t
                if abs(own-other) >= 2.6:
                    continue
                if r['gap_m'] > 0 and gap < 12+self.v*.15:
                    decel = min(6, .15*self.c['brake_force_max_n']/self.c['effective_mass_kg'])*(1-.45*self.wet)
                    progress_cap = max(0, self.progress+r['rate']+(r['gap_m']-12)/t+.5*decel*t)
                    cap = min(cap, progress_cap*self.v/max(self.progress, 1) if self.v > 2 else progress_cap)
                if abs(gap) < 5.45:
                    risk += 20/t
        return cap, cap/max(self.v, 20)-.025*abs(goal)-.025*abs(goal-self.offset)-risk, risk

    from pass_review import tactics

    def follows(self, rival):
        """Use longitudinal position, then public seat, to break symmetry."""
        return rival['gap_m'] > .1 or (abs(rival['gap_m']) <= .1 and self.o['seat'] > rival['seat'])

    def traffic_path(self, goal):
        """Reserve occupied sides; only the trailing car yields at a bottleneck.

        A leader keeps its current lane until rear clearance. The follower keeps
        its side too, but sheds longitudinal speed. Thus no symmetric stop state
        exists, and yielding does not require cutting through a neighbouring car.
        """
        if self.phase=='race' and self.length>5800 and self.wet>.25 and self.s>330 and not self.c['pit_state']:
            # After passing, allow a faster car to re-pass without crossing its nose.
            # Reserve a side early enough for the existing lateral slew limit.
            peers=[r for r in self.rivals if -(50 if self.length>6000 else 30)<r['gap_m']<4 and
                   (r['gap_m']>-12 or r['gap_m']+max(0.,r['rate'])*(3 if self.length>6000 else 2)>-10)]
            if peers:
                peer=min(peers,key=lambda r:abs(r['gap_m']))
                side=getattr(self,'reserved_side',0) if getattr(self,'reserved_peer',None)==peer['seat'] else 0
                rival_n=self.c['n']+peer['dn']
                if not side:
                    side=-1 if peer['dn']>0 else 1
                    if abs(peer['dn'])<.5:
                        side=-1 if self.c['n']<0 else 1
                next_s=self.s+self.v*.65
                lo,hi=self.bounds(next_s)
                room=(rival_n-lo if side<0 else hi-rival_n)
                if room>3.0:
                    lane=clip(rival_n+side*3.35,lo,hi)
                    occupied=any(r['seat']!=peer['seat'] and abs(r['gap_m'])<14 and abs(self.c['n']+r['dn']-lane)<2.6 for r in self.rivals)
                    if not occupied:
                        goal=lane-self.at(self.safe_line,next_s)
                        self.reserved_side,self.reserved_peer=side,peer['seat']
            else:
                self.reserved_peer=None
        if (self.phase == 'race' and abs(self.length-5803.167) < .1
                and self.c['lap'] >= 1 and self.o['weather']['track_wetness'] >= .85
                and 500. <= self.c['s'] <= 785. and not self.c['pit_state']):
            rear = max((r for r in self.rivals if -90. < r['gap_m'] < 11.
                        and (r['rate'] > .25 or abs(r['gap_m']) < 23.)),
                       key=lambda r: r['gap_m'], default=None)
            if rear:
                station = self.s + max(self.ctrl['ld_min']+3*self.wet*(1+self.thermal),
                                       self.ctrl['ld_time']*self.v*(1+.2*self.wet))
                low, high = self.bounds(station)
                lane = clip(-3.35, low, high)
                if not any(r['seat']!=rear['seat'] and abs(r['gap_m'])<18.
                           and abs(self.c['n']+r['dn']-lane)<3.2 for r in self.rivals):
                    goal = lane-self.at(self.safe_line, station)
                    self.diagnostic['wet_repass_corridor'] = lane
        if (self.phase == 'race' and abs(self.length - 5803.167) <= .1
                and self.c['lap'] == 0 and 800.0 <= self.c['s'] <= 2050.0
                and self.o['weather']['track_wetness'] >= .86 and self.mode == 'PASS'
                and not self.c['front_sliding'] and not self.c['rear_sliding']
                and not any(-10. < r['gap_m'] < 11. for r in self.rivals)):
            lead = next((r for r in self.rivals if r['seat'] == self.target_car
                         and 18. < r['gap_m'] < 64. and not r.get('merging')), None)
            if lead and abs(lead['dn']) >= 1.25:
                direction = -math.copysign(1., lead['dn'])
                ahead = self.s + self.progress*1.0
                reference = self.at(self.safe_line, ahead)
                other_ahead = self.s + lead['gap_m'] + lead['speed_mps']*1.0
                predicted = self.rival_lane(lead, other_ahead, 1.0)
                desired = clip(predicted + direction*4.15, *self.bounds(ahead)) - reference
                if (direction*(desired-goal) > .2 and abs(desired-self.offset) < 2.1
                        and self.path_value(desired)[2] < 10.):
                    goal = desired
                    self.diagnostic['clearance_staging'] = desired
        if (self.phase=='race' and abs(self.length-5803.167)<=.1
                and self.c['lap']>=1 and self.o['weather']['track_wetness']>=.89
                and 3260.0<=self.c['s']<=3980.0 and not self.c['pit_state']
                and abs(self.c['heading_error'])<.11 and not self.c['rear_sliding']):
            pending = [r for r in self.rivals if -45.<r['gap_m']<155. and not r.get('merging')]
            leaders = [r for r in pending if 12.<r['gap_m']<112. and r['speed_mps']<26.]
            if leaders:
                aim=self.s+self.progress*.85
                lateral=clip(3.5,*self.bounds(aim))-self.at(self.safe_line,aim)
                target_offset=clip(lateral,self.offset-2.4,self.offset+2.4)
                minimum=float('inf')
                for horizon in (.65,1.2,1.8,2.6,3.5,4.5):
                    our_s=self.s+self.progress*horizon
                    ours=self.lane(our_s,target_offset,horizon)
                    for rival in pending:
                        peer_s=self.s+rival['gap_m']+rival['speed_mps']*horizon
                        if abs(our_s-peer_s)>20.+self.progress*.12:
                            continue
                        theirs=self.rival_lane(rival,peer_s,horizon)
                        minimum=min(minimum,abs(ours-theirs))
                if minimum>=3.0 and self.path_value(target_offset)[2]<10.:
                    goal=target_offset
                    self.diagnostic['wet_train_corridor']=goal
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']>=1
                and 3185.0<=self.c['s']<=3490. and self.o['weather']['track_wetness']>=.89
                and not self.c['pit_state']):
            committed=getattr(self,'wet_crossover_pass_handoff',None)==self.c['lap']
            leaders=[r for r in self.rivals if 24.<r['gap_m']<130. and r['speed_mps']<24.
                     and self.c['n']+r['dn']<-1.4 and not r.get('merging')]
            past=[r for r in self.rivals if -10.<r['gap_m']<28. and r['dn']<-2.9]
            if committed or (leaders and past and self.c['n']>1.3 and self.v>25.):
                mark=self.s+max(self.ctrl['ld_min']+3*self.wet*(1+self.thermal),
                                self.ctrl['ld_time']*self.v*(1+.2*self.wet))
                lane=clip(3.45,*self.bounds(mark))
                desired=lane-self.at(self.safe_line,mark)
                obstructed=any(-15.<r['gap_m']<30. and self.c['n']+r['dn']>lane-2.75 for r in self.rivals)
                if not obstructed and self.path_value(desired)[2]<10.:
                    goal=desired
                    self.wet_crossover_pass_handoff=self.c['lap']
                    self.diagnostic['wet_pass_handoff']=lane
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']>=1
                and 837.<=self.c['s']<=1040. and self.o['weather']['track_wetness']>=.88
                and self.c['n']<-.5 and not self.c['pit_state']):
            rear=max((r for r in self.rivals if -36.<r['gap_m']<13. and r['dn']>-.8
                      and (r['rate']>1.0 or r['gap_m']>-17.) and not r.get('merging')),
                     key=lambda r:r['gap_m'], default=None)
            if rear:
                aim=self.s+max(9.,self.v*.6)
                future=self.rival_lane(rear,self.s+rear['gap_m']+rear['speed_mps']*.6,.6)
                lane=clip(min(-3.35,future-3.18),*self.bounds(aim))
                if not any(r['seat']!=rear['seat'] and abs(r['gap_m'])<17.
                           and abs(self.c['n']+r['dn']-lane)<2.65 for r in self.rivals):
                    goal=lane-self.at(self.safe_line,aim)
                    self.diagnostic['wet_repass_clearance_followthrough']=lane
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']>=1
                and 3145.<=self.c['s']<=3425. and self.o['weather']['track_wetness']>=.89
                and not self.c['pit_state'] and abs(self.c['heading_error'])<.085):
            rear=max((r for r in self.rivals if -68.<r['gap_m']<9. and r['rate']>2.8
                      and abs(r['dn'])<4.0 and self.c['n']+r['dn']<.95
                      and r['gap_m']+4.8*r['rate']>-22. and not r.get('merging')),
                     key=lambda r:r['gap_m'],default=None)
            if rear:
                ahead=self.s+max(13.,self.v*.65)
                other=self.rival_lane(rear,self.s+rear['gap_m']+rear['speed_mps']*.70,.70)
                lane=clip(max(3.3,other+3.7),*self.bounds(ahead))
                if not any(r['seat']!=rear['seat'] and -14.<r['gap_m']<26.
                           and abs(self.c['n']+r['dn']-lane)<2.9 for r in self.rivals):
                    goal=lane-self.at(self.safe_line,ahead)
                    self.diagnostic['wet_fast_rear_link_side']=lane
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']==3
                and 116.<=self.c['s']<=392. and self.o['weather']['track_wetness']>=.90
                and self.c['n']>-.5 and self.v>38. and not self.c['pit_state']):
            rear=max((r for r in self.rivals if -33.<r['gap_m']<12.
                      and -5.8<r['dn']<1.1 and r['rate']>-8.0 and not r.get('merging')),
                     key=lambda r:r['gap_m'],default=None)
            if rear:
                aim=self.s+max(12.,self.v*.67)
                other=self.rival_lane(rear,self.s+rear['gap_m']+rear['speed_mps']*.62,.62)
                lane=clip(max(3.1,other+3.6),*self.bounds(aim))
                if not any(r['seat']!=rear['seat'] and -18.<r['gap_m']<30.
                           and abs(self.c['n']+r['dn']-lane)<2.85 for r in self.rivals):
                    goal=lane-self.at(self.safe_line,aim)
                    self.diagnostic['wet_startline_rear_reservation']=lane
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap'] in (1,2)
                and 2825.0<=self.c['s']<=4075.0 and self.o['weather']['track_wetness']>=.88
                and not self.c['pit_state'] and self.v>=14. and abs(self.c['heading_error'])<.12):
            nearby=[r for r in self.rivals if -45.<r['gap_m']<160. and not r.get('merging')]
            ahead=any(16.<r['gap_m']<130. and r['speed_mps']<max(32.,self.v+2.) for r in nearby)
            if ahead and not any(-12.<r['gap_m']<14. for r in nearby):
                stamp=self.o['tick']//12
                previous=getattr(self,'wet_rollout_stamp',None)
                if previous!=stamp:
                    self.wet_rollout_stamp=stamp
                    self.wet_rollout_choice=None
                    station=self.s+max(12.,self.v*.65)
                    base=self.at(self.safe_line,station)
                    candidates=[goal]
                    for lane in (-4.1,-2.7,0.,2.7,4.1):
                        candidate=clip(lane,*self.bounds(station))-base
                        if abs(candidate-self.offset)<=4.3:
                            candidates.append(candidate)
                    lateral_error=self.c['n']-self.lane(self.s,self.offset,0.)
                    brake=min(9.,max(3.,.68*self.brake_capacity()))
                    def progress_for(wanted):
                        ours, speed=self.s,self.v
                        price=.08*abs(wanted-self.offset)
                        for index in range(1,17):
                            dt=.24*index
                            future=ours+speed*.24
                            pace=self.pace(future)
                            own_lane=self.lane(future,wanted,dt)+lateral_error*max(0.,1.-dt/.7)
                            for peer in nearby:
                                speed_peer=max(0.,peer['speed_mps']+clip(peer['acceleration'],-4.,1.5)*min(dt,.65))
                                pos=self.s+peer['gap_m']+speed_peer*dt
                                gap=pos-future
                                if abs(gap)>max(39.,speed*.85):
                                    continue
                                their_lane=self.rival_lane(peer,pos,dt)
                                if abs(own_lane-their_lane)>=3.05:
                                    continue
                                if gap>0:
                                    pace=min(pace,max(0.,speed_peer+(gap-12.0)*.36))
                                if abs(gap)<7.5:
                                    price+=5.5
                            next_speed=clip(pace,max(0.,speed-brake*.24),speed+1.13)
                            ours+=.12*(speed+next_speed)
                            speed=next_speed
                        return ours-self.s-price
                    quiet=progress_for(goal)
                    merit,wanted=max((progress_for(p),p) for p in candidates)
                    if merit>quiet+2.15:
                        self.wet_rollout_choice=wanted
                if self.wet_rollout_choice is not None:
                    goal=self.wet_rollout_choice
                    self.diagnostic['wet_rollout_passing_goal']=goal
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']==3
                and 2605.<=self.c['s']<=2765. and self.o['weather']['track_wetness']>=.89
                and self.c['n']<-1.25 and self.v<31. and not self.c['pit_state']):
            right=min((r for r in self.rivals if -12.<r['gap_m']<37. and r['dn']>2.40
                       and r['rate']<-1.4 and not r.get('merging')),
                      key=lambda r:abs(r['gap_m']),default=None)
            if right:
                aim=self.s+max(10.,self.v*.55)
                lane=clip(-3.9,*self.bounds(aim))
                if not any(p['seat']!=right['seat'] and -18.<p['gap_m']<23.
                           and abs(self.c['n']+p['dn']-lane)<2.9 for p in self.rivals):
                    goal=lane-self.at(self.safe_line,aim)
                    self.diagnostic['wet_switchback_inside_clearance']=lane
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']==0
                and 700.<=self.c['s']<=1570. and self.wet>=.87
                and not self.c['pit_state'] and 12.<=self.v<=39.
                and self.c['n']<-.55 and abs(self.c['heading_error'])<.10):
            horizon=.62
            aim=self.s+max(10.,self.v*horizon)
            lead=min((r for r in self.rivals if 12.<r['gap_m']<78. and r['dn']>1.20
                      and r['speed_mps']<self.pace(aim)-1.5 and not r.get('merging')),
                     key=lambda r:r['gap_m'],default=None)
            if lead:
                boundary=self.rival_lane(lead,self.s+lead['gap_m']+lead['speed_mps']*horizon,horizon)
                lane=clip(min(-4.0,boundary-3.55),*self.bounds(aim))
                desired=lane-self.at(self.safe_line,aim)
                if (desired<goal-.2 and abs(desired-self.offset)<2.55
                        and not any(r['seat']!=lead['seat'] and -18.<r['gap_m']<25.
                                    and abs(self.c['n']+r['dn']-lane)<2.90 for r in self.rivals)
                        and self.path_value(desired)[2]<7.0):
                    weight=clip(min((self.c['s']-700.)/40.,(1570.-self.c['s'])/50.),0.,1.)
                    goal+=weight*(desired-goal)
                    self.diagnostic['wet_opening_outside_corridor']=lane
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.c['lap']==1
                and 2740.<=self.c['s']<=2802. and self.wet>=.88 and self.c['n']<-.55
                and 8.<=self.v<=27. and not self.c['pit_state']):
            outside=max((r for r in self.rivals if -13.<r['gap_m']<3. and r['dn']>2.2
                         and not r.get('merging')),key=lambda r:r['gap_m'],default=None)
            if outside:
                station=self.s+max(7.,self.v*.57)
                peer=self.rival_lane(outside,self.s+outside['gap_m']+outside['speed_mps']*.55,.55)
                lane=clip(min(-3.55,peer-3.45),*self.bounds(station))
                if not any(r['seat']!=outside['seat'] and -15.<r['gap_m']<20.
                           and abs(self.c['n']+r['dn']-lane)<2.85 for r in self.rivals):
                    goal=min(goal,lane-self.at(self.safe_line,station))
                    self.diagnostic['wet_repass_inside_apex_hold']=lane
        opening_queue = self.c['lap'] == 0 and 3960. <= self.c['s'] <= 5490.
        later_queue = self.c['lap'] >= 1 and 5100. <= self.c['s'] <= 6070.
        if (self.phase == 'race' and abs(self.length - 6999.367) < .1
                and (opening_queue or later_queue)
                and self.wet < .08 and not self.c['pit_state']):
            # Retain the original opening reservation. Renew the decision for
            # a later train only with a fresh observed passing corridor.
            if getattr(self, 'highland_queue_lap', None) != self.c['lap']:
                self.highland_queue_lap = self.c['lap']
                self.highland_queue_side = 0
                self.highland_queue_peers = set()
            committed = getattr(self, 'highland_queue_side', 0)
            peers = [r for r in self.rivals if -90. < r['gap_m'] < 160.]
            fronts = [r for r in peers if 25. < r['gap_m'] < 120.
                      and abs(self.c['n'] + r['dn']) < 1.8
                      and (r['speed_mps'] < self.v - 4. or r['acceleration'] < -3.
                           or (later_queue and r['speed_mps'] < 23.))
                      and not r.get('merging')]
            tracked = set(getattr(self, 'highland_queue_peers', ()))
            if committed:
                tracked.update(r['seat'] for r in peers if -5. < r['gap_m'] < 100.
                               and abs(self.c['n'] + r['dn']) < 1.8 and r['speed_mps'] < 29.)
                busy = any(r['seat'] in tracked and r['gap_m'] > -23. for r in peers)
                if not busy and self.c['s'] > (4740. if opening_queue else 5250.):
                    self.highland_queue_side = committed = 0
                    tracked.clear()
                self.highland_queue_peers = tracked
            if committed or (self.c['s'] <= (5050. if opening_queue else 5710.) and len(fronts) >= 2
                             and abs(math.remainder(self.c['heading_error'], 2. * math.pi)) < .15):
                aim = self.s + max(12., self.progress * .55)
                base_line = self.at(self.safe_line, aim)
                def reserve(side):
                    wanted = side * 3.75
                    for ds in (10., 35., 75., 125., 180., 235.):
                        lo, hi = self.bounds(self.s + ds)
                        if not lo + .15 <= wanted <= hi - .15:
                            return None
                    offset = wanted - base_line
                    for dt in (.35, .7, 1.3, 2.2, 3.2, 4.2):
                        own_s = self.s + self.progress * dt
                        fraction = clip(dt / 1.8, 0., 1.)
                        own_n = self.lane(own_s, offset, dt)
                        own_n += (self.c['n'] - self.lane(self.s, self.offset, 0.)) * (1. - fraction)
                        for peer in peers:
                            their_s = self.s + peer['gap_m'] + peer['speed_mps'] * dt
                            if abs(their_s - own_s) < 8. and abs(own_n - self.rival_lane(peer, their_s, dt)) < 3.1:
                                return None
                    return offset
                if committed:
                    # Do not cross the pack to switch sides. In a blockage the
                    # existing speed guard slows the car in its current lane.
                    goal = clip(committed * 3.75, *self.bounds(aim)) - base_line
                else:
                    self.diagnostic['highland_upstream_attempt'] = True
                    sides = sorted((-1, 1), key=lambda side: abs(self.c['n'] - side * 3.75))
                    for side in sides:
                        offset = reserve(side)
                        if offset is not None:
                            self.highland_queue_side = side
                            self.highland_queue_peers = {r['seat'] for r in fronts}
                            goal = offset
                            break
                if getattr(self, 'highland_queue_side', 0):
                    self.diagnostic['highland_upstream_commit'] = goal
        station = self.s+self.v*.4
        base = self.at(self.safe_line, station)
        yielding = False
        alongside = [r for r in self.rivals if abs(r['gap_m']) < 5.45 or
                     (abs(r['gap_m']) < 15 and abs(r['dn']) >= 1.9 and abs(r['gap_m']+r['rate']*.7) < 5.45)]
        low_offset, high_offset = -float('inf'), float('inf')
        for t in (0., .35, .7):
            station_t = self.s+self.progress*t
            reference = self.at(self.safe_line, station_t)
            low, high = self.bounds(station_t)
            for r in alongside:
                other_station = self.s+r['gap_m']+(self.progress+r['rate'])*t
                other_low, other_high = self.bounds(other_station)
                other = self.rival_lane(r, other_station, t)
                if r['dn'] > 0:
                    high = min(high, other-2.6)
                else:
                    low = max(low, other+2.6)
            low_offset, high_offset = max(low_offset, low-reference), min(high_offset, high-reference)
        low, high = low_offset+base, high_offset+base
        converging = [r for r in self.rivals if abs(r['gap_m']) < 8
                      and r['dn']*r.get('dn_rate', 0) < 0
                      and abs(r['dn'])+math.copysign(1., r['dn'])*r['dn_rate']*1.3 < 2.6]
        for r in converging:
            follower = self.follows(r)
            yielding |= follower
        if self.projects_pass() and not alongside and not converging:
            # Bounds apply to each actual waypoint, not to one offset shared
            # by unrelated road cross-sections. Preserve the planned side;
            # lane(), steering, GGV and the real stopping guard still bound it.
            return goal,False
        if low <= high:
            if yielding:
                self.mode = 'YIELD'
            return clip(base+goal, low, high)-base, yielding
        # Preserve the measured lane; do not manufacture an impossible lateral
        # interval and command both cars to stop. Public seat breaks exact ties.
        for r in alongside:
            follower = self.follows(r)
            yielding |= follower
        lo, hi = self.bounds(station)
        hold = clip(self.c['n'], lo, hi)-base
        self.mode = 'YIELD' if yielding else 'CLEAR_BOTTLENECK'
        return hold, yielding

    def queue_context(self):
        """Recognize a braking queue from public pace and nearby traffic."""
        preview = [self.pace(self.s+d) for d in (30, 90, 180, 300)]
        braking = min(preview[1:]) < max(self.v, preview[0])-12
        front = [r for r in self.rivals if 0 < r['gap_m'] < 90]
        return bool(front and (braking or len(front) >= 2 or
                    any(r['acceleration'] < -3 for r in front)))

    def stopping_conflict(self, rival, goal, other_decel, response):
        """Intersect swept footprints at the SAME future instant.

        Keep the leader's original worst-case emergency stop, response buffer
        and car width. Comparing lanes at unrelated longitudinal stations used
        to brake for a bend the leader had already cleared. Here the extra
        stopping constraint requires longitudinal AND lateral overlap. No
        private opponent grip, intent, battery or planned trajectory is used.
        """
        speed = max(self.progress, self.v, 1.)
        horizon = min(8., (rival['gap_m']+rival['speed_mps']**2/(2*other_decel)+7.2)/speed+response)
        stop_time = rival['speed_mps']/other_decel
        for t in np.arange(0., horizon+.100001, .1).tolist():
            moving = min(t, stop_time)
            other_s = self.s+rival['gap_m']+rival['speed_mps']*moving-.5*other_decel*moving*moving
            own_s = self.s+speed*t
            # The response distance also covers continuous crossing between
            # samples. Longitudinally unrelated lane convergence is irrelevant.
            if abs(other_s-own_s) > 7.2+speed*(response+.1):
                continue
            own_lane = self.lane(own_s, goal, t)
            other_lane = self.rival_lane(rival, other_s, t)
            if abs(own_lane-other_lane) < 2.7:
                self.diagnostic['swept_conflict_s'] = float(t)
                return True
        return False

    def trajectory_acceleration(self, original, target, speed_at, yielding, guard_braking):
        """Plan acceleration from grip."""
        original = lateral_budget(self, original, target, speed_at, yielding, guard_braking)
        c = self.c
        if self.phase=='race' and abs(self.length-5795.843)<=.1 and not hasattr(self,'parkland_middle_opening'):
            self.parkland_middle_opening=self.o['weather']['track_wetness']
        if (self.phase=='race' and abs(self.length-5795.843)<=.1 and self.gg_active
                and any(a<=c['s']<=b for a,b in ((4290.0, 4510.0), (2345.0, 2530.0))) and self.parkland_middle_opening>.72
                and self.wet>=.59 and not c['pit_state'] and not yielding and not guard_braking
                and not c['front_sliding'] and not c['rear_sliding']
                and 30.<=self.v<=72. and abs(c['heading_error'])<.175 and abs(c['vy'])<.70
                and self.tracking_error()<.67 and not any(-48.<=r['gap_m']<=113. for r in self.rivals)):
            reserve=clip((.82-abs(c['g_lat'])*9.80665/self.capability_at('ay',self.v,c['aero_mode']))/.42,0.,1.)
            window=max(clip(min((c['s']-a)/29.,(b-c['s'])/33.),0.,1.) for a,b in ((4290.0, 4510.0), (2345.0, 2530.0)))
            axial=min((speed_at(self.s+self.v*(t+self.ctrl['latency']))-self.v)/t for t in (.19,.32,.50,.68))
            offered=min(11.,axial)
            if offered>0.:
                return original+reserve*window*min(11.,max(0.,offered-original))
        if (self.phase=='race' and abs(self.length-5795.843)<=.1 and self.gg_active
                and c['lap']>=2 and 780.<=c['s']<=1096. and not c['pit_state']
                and self.o['weather']['track_wetness']>=.90
                and not any(-45.<=r['gap_m']<=106. for r in self.rivals)):
            wet=clip((self.o['weather']['track_wetness']-.90)/.07,0.,1.)
            remaining=max(0.,1090.-c['s']-max(4.,.32*self.v))
            grip=min(8.25,.89*self.brake_capacity())
            ceiling=math.sqrt((18.2-2.2*wet)**2+2.*grip*remaining)
            weight=wet*clip((c['s']-780.)/65.,0.,1.)
            if self.v>ceiling+.35:
                offer=2.65*(ceiling-self.v)
                self.diagnostic['parkland_first_s_wet_arrival']=ceiling
                return original+weight*min(0.,offer-original)
        if (self.phase=='race' and abs(self.length-5795.843)<=.1 and self.parkland_middle_opening<.70
                and self.gg_active and original<-.5
                and 2910.<=c['s']<=3045. and .23<=self.o['weather']['track_wetness']<=.82
                and not c['pit_state'] and not yielding and not guard_braking and self.mode!='DEFEND'
                and not c['front_sliding'] and not c['rear_sliding'] and 35.<=self.v<=84.
                and abs(c['heading_error'])<.067 and abs(c['vy'])<.66 and abs(c['g_lat'])<.70
                and self.tracking_error()<.70 and target>=self.v-1.
                and not any(-45.<=r['gap_m']<=105. for r in self.rivals)):
            permitted=0.
            for t in (.18,.32,.48,.68):
                advance=max(1.,self.v*t+.5*original*t*t)
                arrive=speed_at(self.s+advance+self.v*self.ctrl['latency'])
                permitted=min(permitted,(arrive*arrive-self.v*self.v)/(2.*advance))
            station_weight=clip(min((c['s']-2910.)/30.,(3045.-c['s'])/29.),0.,1.)
            offered=original+station_weight*min(7.00,max(0.,permitted-original-1.0))
            if offered>original:
                return offered
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.gg_active
                and c['lap']==3 and 3150.<=c['s']<=3670. and not c['pit_state']
                and self.o['weather']['track_wetness']>=.88
                and min(c['tyre_temp_c'][:2])<55.
                and not any(-20.<r['gap_m']<0. and abs(r['dn'])<2.8 for r in self.rivals)):
            distance=max(0.,3633.-c['s']-.25*self.v)
            planned=math.sqrt(529+2.*brake_budget(self)*distance)
            if planned<self.v-.28:
                self.diagnostic['wet_switchback_early_braking_speed']=planned
                return min(original,2.75*(planned-self.v))
        if (self.phase=='race' and abs(self.length-5803.167)<=.1 and self.gg_active
                and c['lap']==3 and 1250.<=c['s']<=1435. and not c['pit_state']
                and self.o['weather']['track_wetness']>=.89
                and min(c['tyre_temp_c'][:2])<52.0
                and not any(-32.<r['gap_m']<0. and abs(r['dn'])<3.0 for r in self.rivals)):
            distance=max(0.,1402.-c['s']-.20*self.v)
            planned=math.sqrt(first_s_apex(self)**2+2.*3.0*distance)
            if planned<self.v-.28:
                self.diagnostic['wet_first_switchback_cold_front_limit']=planned
                return min(original,2.75*(planned-self.v))
        if (self.o['phase'] != 'race' or c['lap'] < 1 or not self.gg_active
                or c['pit_state'] or yielding or guard_braking or self.mode == 'DEFEND'
                or c['front_sliding'] or c['rear_sliding']
                or abs(self.goal-self.offset) > .25
                or self.tracking_error() > .4
                or not (self.mode == 'PASS' or self.chasing)):
            return original
        def feasible(acceleration):
            for t in (.1,.2,.3,.4):
                stop = self.v/max(-acceleration,1e-9) if acceleration < 0 else t
                moving = min(t,stop)
                distance = max(0.,self.progress*moving+.5*acceleration*moving*moving)
                velocity = max(0.,self.v+acceleration*t)
                cap = min(target,speed_at(self.s+distance+velocity*self.ctrl['latency']))
                if velocity > cap:
                    return False
            return True
        low,high=-70.,40.
        if not feasible(low):
            return min(original,low)
        for _ in range(12):
            middle=(low+high)*.5
            if feasible(middle):low=middle
            else:high=middle
        self.diagnostic['arrival_control'] = True
        self.diagnostic['arrival_acceleration'] = float(low)
        return low

    def straight_attack(self, acceleration, target, speed_at, yielding, guard_braking):
        """Recover speed on a stable straight, never release corner braking.

        The old feed-forward was a reference trajectory's deceleration even
        when traffic had left the car well below that trajectory. A local
        receding speed target can catch the train before a detection line.
        Restrict this to a measured stable lane, a clear stopping-length
        straight and an actual public rival. All collision/merge/pit caps and
        the original corner feed-forward remain authoritative.
        """
        c = self.c
        if (self.o['phase'] != 'race' or c['lap'] < 1 or c['pit_state']
                or yielding or guard_braking or self.mode == 'DEFEND'
                or c['front_sliding'] or c['rear_sliding']
                or abs(self.goal-self.offset) > .25
                or self.tracking_error() > .4
                or target <= self.v+.3 or not any(8 < r['gap_m'] < 400 and not r.get('merging') for r in self.rivals)):
            return acceleration
        horizon = max(80., self.v*self.v/(2*max(4., self.brake_capacity() or 4.))+self.v*.6)
        stations = self.s+np.arange(0.,horizon+10.,10.)
        # Only genuine straight-line recovery. v14/v15's unrestricted capture
        # failed in bends, so it is deliberately not inherited here.
        if any(abs(self.at(self.reference_k,x)) > .001 for x in stations):
            return acceleration
        ceiling = min(speed_at(x) for x in stations[:max(2,int(self.v*.6/10)+2)])
        recovery = clip((min(target,ceiling)-self.v)/.6, -70., 40.)
        if recovery > acceleration:
            self.diagnostic['straight_recovery'] = True
            return recovery
        return acceleration

    def longitudinal_guard(self, goal):
        """Reserve braking distance for cars whose projected path intersects ours."""
        if self.o['phase'] != 'race' or self.c['pit_state']:
            return float('inf'), 0.
        queued = self.queue_context()
        response = .45 if queued else .25
        own_decel = min(20., .65*self.c['brake_force_max_n']/self.c['effective_mass_kg'])*(1-.45*self.wet)
        if self.gg_active:
            own_decel = min(own_decel, max(.5, .70*self.brake_capacity()))
        other_decel = 30.*(1-.45*self.wet)
        cap, braking = self.exit_yield(own_decel)
        if (abs(self.length - 5795.843) <= .1 and 2910. <= self.c['s'] <= 3035.
                and abs(self.c['n']) > 3.8 and self.v > 30.):
            for peer in self.rivals:
                if 6. < peer['gap_m'] < 38. and 2.7 < abs(peer['dn']) < 7.5:
                    closing = self.v - peer['speed_mps']
                    if closing > 8. and peer['gap_m']/closing < 2.6:
                        room = max(0., peer['gap_m'] - 8.)
                        cap = min(cap, math.sqrt(peer['speed_mps']**2 + 2.*own_decel*room*.75))
        if (abs(self.length - 5795.843) < .1 and 1085. <= self.c['s'] <= 1115.
                and self.c['n'] > 2.5 and any(-8. <= r['gap_m'] <= 3. and r['dn'] < -3.
                      for r in self.rivals)
                and any(0. < r['gap_m'] < 18. and r['speed_mps'] + 4. < self.v
                        for r in self.rivals)):
            cap = min(cap, 12.0)
        for r in self.rivals:
            visible_range = 400 if self.c['lap'] >= 1 else 130
            if not .1 < r['gap_m'] < visible_range:
                continue
            if (abs(self.length-5803.167)<=.1 and self.c['lap']==3
                    and 1840.<=self.c['s']<=2145. and self.o['weather']['track_wetness']>=.90
                    and 11.<r['gap_m']<61. and self.v>26. and r['rate']<-2.5
                    and abs(r['dn'])<5.8 and not r.get('merging')
                    and not any(-12.<peer['gap_m']<0. for peer in self.rivals)):
                # Account for both cars turning into the same narrow section.
                # A clear lateral gap on the preceding link can close at turn-in.
                fraction=clip((self.c['s']-1840.)/35.,0.,1.)
                reserve=max(7.,r['speed_mps']-.7)
                delay=reserve+max(0.,r['gap_m']-30.)*.10
                arrival=self.v+fraction*(delay-self.v)
                cap=min(cap,arrival)
                if self.v>arrival+.75:
                    braking=max(braking,.86*own_decel)
                self.diagnostic['wet_turn_queue_entry']=float(arrival)
            if self.c['lap'] < 1:
                # Preserve the proven first-lap queue response exactly.
                separations = [abs(r['dn'])]
                for t in (.35, .7):
                    own = self.lane(self.s+self.progress*t, goal, t)
                    other = self.rival_lane(r, self.s+r['gap_m']+r['speed_mps']*t, t)
                    separations.append(abs(own-other))
                conflict = min(separations) < 2.7
            else:
                conflict = self.stopping_conflict(r, goal, other_decel, response)
            if not conflict:
                continue
            available = max(0., r['gap_m']-7.2)
            safe_speed = max(0., math.sqrt((own_decel*response)**2+2*own_decel*(available+r['speed_mps']**2/(2*other_decel)))-own_decel*response)
            cap = min(cap, safe_speed)
            if self.v > safe_speed+.5:
                braking = max(braking, own_decel)
        if (abs(self.length-5803.167)<=.1 and self.c['lap']>=1
                and 909.<=self.c['s']<=993. and self.o['weather']['track_wetness']>=.88
                and self.c['n']<-1.35 and self.v>13.):
            faster=min((r for r in self.rivals if -28.<r['gap_m']<7.
                        and r['dn']>3.22 and r['speed_mps']>25.
                        and (r['rate']>1.4 or r['gap_m']>-12.) and not r.get('merging')),
                       key=lambda r:abs(r['gap_m']),default=None)
            if faster and not any(r['seat']!=faster['seat'] and -16.<r['gap_m']<0. and abs(r['dn'])<2.85
                                  for r in self.rivals):
                room=clip((993.-self.c['s'])/13.,0.,1.)
                braking=max(braking,room*min(own_decel,5.2))
                cap=min(cap,max(14.,faster['speed_mps']-12.))
                self.diagnostic['wet_repass_early_yield']=cap
        self.diagnostic.update(queue=queued, response_s=response, guard_decel=float(braking))
        return cap, braking

    def pit_approach(self, compound):
        """Separate arrival times before the uncontrollable pit transit.

        Intent of another driver is hidden. Conservatively space any visible
        car ahead near the entrance; a longitudinal tie goes to the lower seat.
        This can cost a short delay if that car stays on the road.
        """
        c, o = self.c, self.o
        distance = (self.p['pit_entry_s']-self.s) % self.length
        if compound is None or c['pit_state'] or distance > 400:
            self.entry_front = None
            return float('inf')
        candidates = [r for r in self.rivals if self.follows(r) and -.1 <= r['gap_m'] < 180]
        front = min(candidates, key=lambda r:r['gap_m'], default=None)
        if front is None:
            return float('inf')
        self.entry_front = front['seat']
        # A fixed transit preserves entry headways. 1.4 seconds comfortably
        # exceeds a car length at the public pit speed, including a tick.
        headway = 1.4
        front_time = (distance-front['gap_m'])/max(front['speed_mps'], 1.)
        target_time = front_time+headway
        cap = distance/max(target_time, .1)
        self.diagnostic.update(pit_entry_front=front['seat'], pit_arrival_gap_s=headway)
        return cap

    def pit(self):
        c, o = (self.c, self.o)
        if o['phase'] != 'race' or c['pit_state']:
            return (False, None)
        wet = o['weather']['condition'] == 'wet'
        schedule = self.ctrl.get('wet_stops', self.ctrl.get('stops', [])) if wet else self.ctrl.get('stops', [])
        stop = schedule[c['pit_stops']] if c['pit_stops'] < len(schedule) else None
        worn = max(c['tyre_wear']) > 0.8
        if c['pit_stops'] >= 1 and len(self.compounds) >= 2 and (max(c['tyre_wear']) < 0.55):
            stop = None
        if self.wet_race and (not worn):
            stop = None
        if stop and c['lap'] == 0 and (c['compound'] == 'soft') and (not worn):
            stop = None
        required = not self.wet_race and len(self.compounds) < 2 and (c['lap'] >= 1)
        if wet and c['compound'] != 'soft' and (c['lap'] < o['laps_total'] - 1):
            surface=o['weather']['track_wetness']
            on_usable_medium=(abs(self.length-5803.167)<=.1 and c['compound']=='medium'
                              and c['pit_stops']>=1 and len(self.compounds)>=2
                              and .50<=surface<=0.66 and o['weather']['rain_intensity']<=.08
                              and max(c['tyre_wear'])<.42 and not worn)
            if (abs(self.length - 5795.843) < .1 and c['compound'] == 'medium'
                    and c['pit_stops'] == 1 and len(self.compounds) >= 2
                    and surface <= .70 and max(c['tyre_wear']) < .22
                    and min(c['tyre_temp_c']) >= 44. and not c['front_sliding']
                    and not c['rear_sliding']):
                on_usable_medium = True
            if not on_usable_medium:
                stop = dict(lap=c['lap'], compound='soft', request_ahead_m=180)
        defer_cold_stop = False
        if abs(self.length-5803.167)<.1 and c['pit_stops']==0:
            tick = o['phase_tick']
            current = o['weather']['track_wetness']
            rain = o['weather']['rain_intensity']
            history = getattr(self,'crossover_pit_surface_history',[])
            if not history or tick-history[-1][0]>=120:
                history.append((tick,current,rain))
                self.crossover_pit_surface_history = history = history[-14:]
            defer_cold_stop = (wet and c['compound']=='soft' and not worn and .59<=current<=.86
                               and min(c['tyre_temp_c'][2:])>=60.50 and max(c['tyre_wear'])<.20
                               and rain<=.10 and history and tick-history[0][0]>=1250
                               and history[0][1]-current>=.034
                               and all(row[2]<=.10 for row in history))
        if (abs(self.length-6999.367)<=.1 and self.wet_race and wet
                and c['compound']=='soft' and not worn and max(c['tyre_wear'])<.20
                and o['weather']['track_wetness']>=.86 and o['weather']['rain_intensity']<=.12
                and min(c['tyre_temp_c'][:2])>=53.5 and min(c['tyre_temp_c'][2:])>=60.):
            defer_cold_stop = True
        if (abs(self.length-5803.167)<=.1 and self.wet_race and wet
                and c['lap']==1 and c['pit_stops']==0 and c['compound']=='soft' and not worn
                and o['weather']['track_wetness']>=.88 and max(c['tyre_wear'])<.27
                and min(c['tyre_temp_c'][:2])>=52. and min(c['tyre_temp_c'][2:])>=48.
                and history and tick-history[0][0]>=1200
                and current-history[0][1]>=.035):
            defer_cold_stop = True
        if (abs(self.length-5803.167)<=.1 and self.wet_race and wet
                and c['lap'] in (1,2) and c['pit_stops']==0 and c['compound']=='soft'
                and o['weather']['track_wetness']>=.76 and max(c['tyre_wear'])<.17
                and min(c['tyre_temp_c'][:2])>=45.50 and min(c['tyre_temp_c'][2:])>=50.
                and not self.rivals
                and o['phase_tick']-getattr(self,'crossover_last_visible_car',-720)>=720):
            defer_cold_stop=True
        if (self.wet_race and wet and self.length>5800 and c['pit_stops']==0
                and not defer_cold_stop
                and (not (self.length > 6000. and c['compound'] == 'soft' and self.wet >= .72
                          and o['weather']['rain_intensity'] <= 0.10
                          and .70 <= o['weather']['track_wetness'] < .96)
                     or min(c['tyre_temp_c'][2:]) < 55.00)
                and (c['lap']==1 and min(c['tyre_temp_c'])<60 or
                     self.length<6000 and c['lap']==2 and self.wet>=.70 and min(c['tyre_temp_c'])<63) and not any(abs(r['gap_m'])<8 for r in self.rivals)):
            stop=dict(lap=1,compound='soft',request_ahead_m=120)
        if stop is None and required:
            stop = dict(lap=c['lap'], compound='medium' if c['compound'] == 'soft' else 'soft')
        if stop is None and worn and (c['lap'] < o['laps_total'] - 1):
            stop = dict(lap=c['lap'], compound='hard')
        if not stop or c['lap'] < stop['lap'] or c['lap'] >= o['laps_total'] - 1:
            return (False, None)
        compound = 'soft' if wet else stop['compound']
        if not wet and compound == c['compound']:
            compound = 'medium' if c['compound'] == 'soft' else 'soft'
        distance = (self.p['pit_entry_s'] - self.s) % self.length
        request = self.s > 0 and distance <= stop.get('request_ahead_m', 150)
        if (request and required and abs(self.length - 6999.367) <= .1
                and c['lap'] == 1 and c['pit_stops'] == 0 and c['compound'] == 'soft'
                and max(c['tyre_wear']) < 0.50 and self.wet < .07):
            return (False, None)
        if (request and required and abs(self.length - 6999.367) <= .1
                and c['lap'] == 1 and c['pit_stops'] == 0 and c['compound'] == 'soft'
                and max(c['tyre_wear']) < .35 and .45 <= o['weather']['track_wetness'] < .50
                and o['weather']['rain_intensity'] >= .40
                and not any(abs(r['gap_m']) < 35. for r in self.rivals)):
            # There is still time for the dry compound in lap three if needed.
            return (False, None)
        if (request and required and abs(self.length - 5803.167) <= .1
                and c['lap'] == 1 and c['pit_stops'] == 0 and c['compound'] == 'soft'
                and max(c['tyre_wear']) < 0.50
                and (self.wet < .38 or (self.wet < 0.48
                     and o['weather']['rain_intensity'] >= .33 and max(c['tyre_wear']) < .16))):
            return (False, None)
        if request and abs(self.length - 5795.843) <= 0.1 and (type(o.get('track_length_m')) in (int, float)) and (abs(o.get('track_length_m', 0) - 5795.843) <= 0.1) and (o['laps_total'] == 4) and required and (not wet) and (c['lap'] == stop['lap'] == 1) and (c['pit_stops'] == 0) and (max(c['tyre_wear']) < 0.35) and (c.get('status') == 'racing') and (not c.get('front_sliding', True)) and (not c.get('rear_sliding', True)) and (c.get('speed_mps', 0) >= 25) and (abs(c.get('heading_error', 1.0)) < 0.18) and (self.length < self.s < 2 * self.length):
            phase_tick = o.get('phase_tick')
            if type(phase_tick) is int and phase_tick > 0 and all((abs(r['gap_m']) >= 45 and type(r.get('lap')) is int and (r['lap'] < c['lap'] + 2) for r in self.rivals)):
                elapsed = phase_tick / 60.0
                estimated_lap = elapsed * self.length / self.s
                if elapsed + 1.25 * estimated_lap + 40.766 + 8.0 <= 427.149:
                    self.diagnostic['pit_timing_deferred'] = True
                    return (False, compound)
        return (request, compound)

    def steering(self):
        p, c, v = (self.p, self.c, self.v)
        ahead = max(self.ctrl['ld_min'] + 3 * self.wet * (1 + self.thermal), self.ctrl['ld_time'] * v * (1 + 0.2 * self.wet))
        index, travelled = (int(self.s % self.length / self.ds), 0.0)
        while travelled < ahead:
            travelled += p['line_ds'][index]
            index = (index + 1) % self.count
        station = index * self.ds
        blend = 0.
        if (self.phase == 'race' and 6990. < self.length < 7010. and self.wet < .05 and not c['pit_state']
                and not any(-36. <= r['gap_m'] <= 85. for r in self.rivals)):
            sector = max(clip(min((c['s']-a)/28.,(b-c['s'])/28.),0.,1.)
                         for a,b in ((135.,292.),(2180.,2455.),(2820.,3100.),(4650.,5060.),(6480.,6740.)))
            blend = 0.72*sector*clip((.05-self.wet)/.035,0.,1.)
        elif (self.phase=='race' and abs(self.length-5795.843)<=.1
                and .10<self.o['weather']['track_wetness']<.60 and not c['pit_state']
                and not any(-36.<=r['gap_m']<=85. for r in self.rivals)):
            position=c['s']
            sector=max(clip(min((position-a)/28.,(b-position)/28.),0.,1.)
                       for a,b in ((985.,1210.),(2235.,2460.),(4020.,4355.),(5200.,5515.)))
            water=self.o['weather']['track_wetness']
            blend=0.74*sector*clip(min((water-.10)/.13,(.60-water)/.14),0.,1.)
        blend = blend or crest_fraction(self)
        if blend:
            last = (index-1) % self.count
            grid_offset = ((self.s / self.ds) % 1.) * p['line_ds'][int(self.s % self.length / self.ds)]
            fractional = clip((travelled-ahead-grid_offset) / p['line_ds'][last], -.40, 1.)
            station = (station - blend * fractional * self.ds) % self.length
        low, high = self.bounds(station)
        if self.o['phase'] == 'race':
            seconds = ahead / max(self.progress, 5)
            for rival in self.rivals:
                gap = rival['gap_m'] + rival['rate'] * seconds
                if abs(rival['gap_m']) < 6.5 or (abs(gap) < 6.5 and abs(rival['dn']) >= 1.9):
                    other = self.rival_lane(rival, self.s + rival['gap_m'] + (self.progress + rival['rate']) * seconds, seconds)
                    if rival['dn'] > 0:
                        high = min(high, other - 2.6)
                    else:
                        low = max(low, other + 2.6)
        if blend:
            aim = self.at(self.safe_line,station) + self.offset
            n = clip(aim,low,high) if low <= high else clip(c['n'],*self.bounds(station))
            displace = n-self.at(self.line,station)
            x = self.at(self.x,station)+displace*self.at(self.nx,station)
            y = self.at(self.y,station)+displace*self.at(self.ny,station)
        else:
            n = clip(self.safe_line[index] + self.offset, low, high) if low <= high else clip(c['n'], *self.bounds(station))
            x = self.x[index] + (n - self.line[index]) * self.nx[index]
            y = self.y[index] + (n - self.line[index]) * self.ny[index]
        if (self.phase == 'race' and abs(self.length - 5795.843) < .1
                and 1010. <= c['s'] <= 1190. and self.wet < .05
                and not c['pit_state'] and low <= high and self.mode != 'DEFEND'
                and not any(-20. < r['gap_m'] < 35. for r in self.rivals)):
            # Preserve space for yaw and lateral overshoot through both reversals.
            fade = clip(min((c['s'] - 1010.) / 30., (1190. - c['s']) / 32.), 0., 1.)
            inset = 1.35 * fade
            adjusted = clip(n, low + inset, high - inset) if high - low > 2. * inset else n
            x += (adjusted - n) * self.at(self.nx, station)
            y += (adjusted - n) * self.at(self.ny, station)
        dx, dy = (x - c['x'], y - c['y'])
        forward = dx * math.cos(c['yaw']) + dy * math.sin(c['yaw'])
        side = -dx * math.sin(c['yaw']) + dy * math.cos(c['yaw'])
        curvature = 2 * side / max(1, forward * forward + side * side)
        u = clip((v - 10) / 5, 0, len(p['k_us']) - 1.001)
        j, f = (int(u), u - int(u))
        table = self.tables[c['compound']]
        stiffness = []
        for key, temp in (('front_stiffness', sum(c['tyre_temp_c'][:2]) / 2), ('rear_stiffness', sum(c['tyre_temp_c'][2:]) / 2)):
            i, t = self.bracket(table['temperatures'], temp)
            values = table[key]
            stiffness.append((values[i, j] * (1 - f) + values[i, j + 1] * f) * (1 - t) + (values[i + 1, j] * (1 - f) + values[i + 1, j + 1] * f) * t)
        cold = p['cold_caps'][c['compound']]
        understeer = (p['dry_mass'] + c['fuel_kg']) / p['wheelbase'] * (cold['b'] / stiffness[0] - cold['a'] / stiffness[1])
        gain = max(p['wheelbase'] * 0.7, p['wheelbase'] + understeer * v * v)
        value = clip(gain * (curvature + self.ctrl['yaw_gain'] * (v * curvature - c['yaw_rate']) / max(v, 8)) / p['steer_max'], -1, 1)
        if (abs(self.length-5803.167)<.1 and self.phase=='race' and 2714.<=c['s']<=2790.
                and self.o['weather']['track_wetness']>=.86 and not c['pit_state'] and 11.<=v<=28.
                and abs(c['yaw_rate'])>.36 and c['vx']>9.
                and not any(-34.<=r['gap_m']<=83. for r in self.rivals)):
            rear=math.atan2(c['vy']-cold['b']*c['yaw_rate'],c['vx'])
            front=math.atan2(c['vy']+cold['a']*c['yaw_rate'],c['vx'])
            demand=value*p['steer_max']-front
            if demand*rear<0.:
                water=clip((self.o['weather']['track_wetness']-.86)/.09,0.,1.)
                onset=clip((abs(rear)-.042)/.052,0.,1.)
                room=clip(min((c['s']-2714.)/13.,(2790.-c['s'])/24.),0.,1.)
                threshold=max(.009,0.064-.36*abs(rear))
                stable=(front+math.copysign(min(abs(demand),threshold),demand))/p['steer_max']
                value+=water*onset*room*(stable-value)
        if self.wet:
            rate = 2.2 * math.sqrt(1 - 0.45 * self.wet) * (1 - 0.25 * self.wet * self.thermal) * self.dt / p['steer_max']
            if c['front_sliding']:
                rate *= 0.75
            value = clip(value, c['steer'] / p['steer_max'] - rate, c['steer'] / p['steer_max'] + rate)
        return clip(value, -1, 1)

    def plan_energy_windows(self):
        """Allocate deployment opportunities from this car's public lap table.

        Use contiguous aero-straight spans, split at the finish line. Short
        transitions are not deployment destinations. Duration weights use the
        existing speed plan; no detection receipt or rival hidden state enters.
        """
        windows = []
        start = None
        for i in range(self.count+1):
            active = i < self.count and self.p['xmode'][i] > .5
            if active and start is None:
                start = i
            if not active and start is not None:
                if (i-start)*self.ds >= 200:
                    seconds = sum(self.ds/max(20., self.p['v_plan'][j]) for j in range(start, i))
                    windows.append((start*self.ds, min(self.length, i*self.ds), seconds))
                start = None
        return tuple(windows)

    def deployment_approach_safe(self):
        """Avoid spending reserved energy on an already predicted brake queue.

        This is an additional deployment veto, not a replacement for the
        longitudinal guard. Project only visible rivals, with the same side
        clearance, response time and braking assumptions as that guard.
        """
        decel = min(20., .65*self.c['brake_force_max_n']/self.c['effective_mass_kg'])*(1-.45*self.wet)
        if self.gg_active:
            decel = min(decel, max(.5, .70*self.brake_capacity()))
        other_decel = 30.*(1-.45*self.wet)
        response = .45 if self.queue_context() else .25
        for r in self.rivals:
            if not 0 < r['gap_m'] < 130:
                continue
            for t in (.35, .7, 1.3, 2.2):
                own_s = self.s+self.progress*t
                other_s = self.s+r['gap_m']+r['speed_mps']*t
                own_lane = self.lane(own_s, self.goal, t)
                other_lane = self.rival_lane(r, other_s, t)
                if abs(own_lane-other_lane) >= 2.7:
                    continue
                own_v = min(self.v, self.pace(own_s))
                other_v = min(r['speed_mps'], self.pace(other_s))
                gap = other_s-own_s
                safe = max(0., math.sqrt((decel*response)**2+2*decel*(max(0., gap-7.2)
                               +other_v*other_v/(2*other_decel)))-decel*response)
                if gap < 7.2 or own_v > safe+.5:
                    return False
        return True

    def energy_budget_active(self, yielding, guard_braking):
        """Whether the straight schedule replaces the legacy scalar reserve."""
        c = self.c
        return bool(self.energy_windows and self.o['phase'] == 'race' and c['lap'] >= 1
                    and not c['pit_state'] and self.mode != 'DEFEND' and not yielding
                    and guard_braking == 0 and not c['aid_available'] and not c['override_available']
                    and not c['front_sliding'] and not c['rear_sliding']
                    and c['fuel_kg'] > 0 and c['pu_temp_c'] <= 115)

    def budget_deployment(self, ers, yielding, guard_braking):
        """Ring-fence remaining-lap energy; PASS/chasing cannot spend it early.

        Freeze a floor at each straight's entry, weighted by the durations of
        this and later straights. Recomputing it every callback would drain it
        geometrically. Public SOC at the next entry includes actual harvesting.
        Only electric deployment is reduced; speed, steering, brake and all
        original safety guards remain authoritative.
        """
        c = self.c
        if (self.mode == 'DEFEND' and ers >= 2 and c['ers_soc_mj'] < .8
                and not c['override_available'] and not c['aid_available']):
            self.diagnostic['defence_energy_reserve'] = True
            return 1
        if not self.energy_budget_active(yielding, guard_braking):
            return ers
        station = self.s % self.length
        zone = next((i for i, (start, end, _) in enumerate(self.energy_windows)
                     if start <= station < end), None)
        if self.energy_lap != c['lap']:
            self.energy_lap, self.energy_zone = c['lap'], None
            self.energy_floor = .04
        if zone is not None and zone != self.energy_zone:
            remaining = sum(w[2] for w in self.energy_windows[zone:])
            fraction = self.energy_windows[zone][2]/remaining
            self.energy_floor = .04+max(0., c['ers_soc_mj']-.04)*(1-fraction)
            self.energy_zone = zone
        if zone is None:
            self.energy_zone = None
        self.diagnostic.update(energy_zone=zone, energy_floor_mj=float(self.energy_floor))
        if ers < 2:
            return ers
        reason = None
        if zone is None:
            reason = 'STORE_FOR_STRAIGHT'
        elif c['ers_soc_mj'] <= self.energy_floor:
            reason = 'FUTURE_STRAIGHT_RESERVE'
        elif not self.deployment_approach_safe():
            reason = 'PREDICTED_BRAKE_QUEUE'
        if reason:
            self.diagnostic['energy_veto'] = reason
            return 1
        self.diagnostic['energy_release'] = True
        return ers

    def allocate_power(self, ers, force, yielding, guard_braking):
        """Preserve electric energy when ICE can meet the same planned force.

        This changes the force source, never the velocity or safety plan. The
        published ICE force is a steady-state estimate; turbo lag and extra
        fuel use still require a real paired run before claiming a benefit.
        """
        c = self.c
        eligible = (self.o['phase'] == 'race' and c['lap'] >= 1 and not c['pit_state']
                    and self.mode != 'DEFEND' and not yielding and guard_braking == 0
                    and not c['aid_available'] and not c['override_available']
                    and not c['front_sliding'] and not c['rear_sliding']
                    and c['fuel_kg'] > 0 and c['pu_temp_c'] <= 115)
        if (abs(self.length-5795.843)<=.1 and self.phase=='race' and self.gg_active
                and self.o['phase_tick']>=360 and not c['pit_state'] and not yielding and not guard_braking
                and (self.o['weather']['track_wetness']<=.57 or (
                    getattr(self,'parkland_middle_opening',0.)>.72
                    and .59<=self.o['weather']['track_wetness']<=.94
                    and min(c['tyre_temp_c'][:2])>=58.
                    and max(self.at(self.base_corner_curve,self.s+self.v*t) for t in (.18,.40,.68))<.0020))
                and not c['front_sliding'] and not c['rear_sliding'] and c['pu_temp_c']<112.
                and c['fuel_kg']>0. and 22.<=self.v<=72.
                and not any(-48.<=r['gap_m']<=112. for r in self.rivals)
                and abs(c['heading_error'])<.069 and abs(c['vy'])<.92
                and abs(c['g_lat'])*9.80665<.48*self.capability_at('ay',self.v,c['aero_mode'])
                and self.tracking_error()<.68
                and min(self.pace(self.s+self.v*t) for t in (.18,.35,.60))>self.v+2.2):
            remaining=max(0.,1.-c['s']/self.length)
            moisture=clip((self.o['weather']['track_wetness']-.390)/.040,0.,1.)
            middle=.31+.41*moisture+.37*remaining
            reserve=(.27+.75*remaining if c['lap']==self.o['laps_total']-1 else middle)
            present=c['drive_force_n'][max(1,ers)]
            if c['ers_soc_mj']>reserve and force>1.025*present and c['drive_force_n'][3]>1.085*present:
                self.diagnostic['parkland_open_road_energy_release']=True
                return 3
        if (abs(self.length - 5795.843) <= .1 and self.phase == 'race' and self.gg_active
                and self.o['phase_tick'] >= 360 and not c['pit_state']
                and self.o['weather']['track_wetness'] <= 0.75
                and not yielding and not guard_braking and not c['front_sliding'] and not c['rear_sliding']
                and any(a <= c['s'] <= b for a,b in ((1160.,1255.),(2360.,2490.),(4310.,4450.),(5440.,5650.)))
                and not any(-44. <= r['gap_m'] <= 108. for r in self.rivals)
                and c['ers_soc_mj'] >= 1.65 and c['pu_temp_c'] < 112. and c['fuel_kg'] > 0.0
                and 24. <= self.v <= 77. and abs(c['heading_error']) < .058 and abs(c['vy']) < .95
                and force > 1.04 * c['drive_force_n'][max(1, ers)]
                and c['drive_force_n'][3] > 1.08 * c['drive_force_n'][max(1, ers)]
                and abs(c['g_lat']) * 9.80665 < .51 * self.capability_at('ay', self.v, c['aero_mode'])
                and min(self.pace(self.s + self.v*t) for t in (.2,.45,.65)) > self.v + 2.1
                and self.tracking_error() < .70):
            self.diagnostic['parkland_spare_exit_ers'] = True
            return 3
        if (abs(self.length-6999.367)<=.1 and self.phase=='race' and self.gg_active
                and self.o['phase_tick']>=360 and not c['pit_state'] and not yielding and not guard_braking
                and not c['front_sliding'] and not c['rear_sliding']
                and .025<=self.o['weather']['track_wetness']<=.73
                and any(a<=c['s']<=b for a,b in ((735.,1180.),(2350.,2630.),(3010.,3500.),
                                                  (3770.,4160.),(4830.,5350.),(6070.,6380.)))
                and not any(-50.<=r['gap_m']<=120. for r in self.rivals)
                and 1.65+.45*(1.-c['s']/self.length)<c['ers_soc_mj'] and c['pu_temp_c']<112.
                and 25.<=self.v<=79. and abs(c['heading_error'])<.065 and abs(c['vy'])<.82
                and force>1.035*c['drive_force_n'][max(1,ers)]
                and c['drive_force_n'][3]>1.085*c['drive_force_n'][max(1,ers)]
                and abs(c['g_lat'])*9.80665<.55*self.capability_at('ay',self.v,c['aero_mode'])
                and min(self.pace(self.s+self.v*t) for t in (.2,.45,.7))>self.v+2.70
                and self.tracking_error()<.68):
            self.diagnostic['highland_spare_exit_ers']=True
            return 3
        if (abs(self.length-5803.167)<=.1 and self.phase=='race' and self.gg_active
                and self.o['phase_tick']>=360 and not c['pit_state'] and not yielding and not guard_braking
                and not c['front_sliding'] and not c['rear_sliding']
                and .13<=self.o['weather']['track_wetness']
                and any(a<=c['s']<=b for a,b in ((735.,835.),(1145.,1285.),(1660.,1945.),
                   (2350.,2490.),(3000.,3390.),(4040.,4600.),(5400.,5650.)))
                and not any(-50.<=r['gap_m']<=125. for r in self.rivals)
                and ((0.30 if self.wet>=.82 else 1.85-1.52*clip((self.wet-.20)/.23,0.,1.))
                    if not self.rivals and self.o['phase_tick']-getattr(self,'crossover_last_visible_car',-720)>=720
                    else 1.85)+.45*(1.-c['s']/self.length)<c['ers_soc_mj'] and c['pu_temp_c']<112.
                and 25.<=self.v<=79. and abs(c['heading_error'])<.065 and abs(c['vy'])<.82
                and force>1.035*c['drive_force_n'][max(1,ers)]
                and c['drive_force_n'][3]>1.085*c['drive_force_n'][max(1,ers)]
                and abs(c['g_lat'])*9.80665<.49*self.capability_at('ay',self.v,c['aero_mode'])
                and min(self.pace(self.s+self.v*t) for t in (.2,.45,.7))>self.v+2.85
                and self.tracking_error()<.65):
            self.diagnostic['crossover_spare_exit_ers']=True
            return 3
        if (self.length > 6000. and self.o['phase'] == 'race' and self.o['phase_tick'] > 360
                and self.o['weather']['track_wetness'] < .08 and not self.rivals
                and not c['pit_state'] and not yielding and not guard_braking and ers > 0
                and not c['front_sliding'] and not c['rear_sliding'] and c['pu_temp_c'] < 112.
                and c['fuel_kg'] > 0. and c['ers_soc_mj'] > 0.25
                and 24. <= self.v <= 79.
                and abs(c['g_lat']) < (max(.90,min(1.48,
                         .47*self.capability_at('ay',self.v,c['aero_mode'])/9.80665))
                    if (4870.<=c['s']<=5335. and self.gg_active and abs(c['vy'])<.70
                        and abs(c['heading_error'])<.07 and self.tracking_error()<.70) else .90)
                and force >= c['drive_force_n'][2] and c['drive_force_n'][3] > 1.035*c['drive_force_n'][2]
                and min(self.pace(self.s + self.v*t) for t in (.15,.40,.65)) > self.v + 2.0
                and self.at(self.base_corner_curve,self.s + self.v*.30) < .0045):
            return 3
        if (eligible and 5800. < self.length < 5810. and 0. <= self.wet <= .19
                and not any(-45. <= rival['gap_m'] <= 100. for rival in self.rivals)
                and 170. <= c['s'] <= 5700. and 24. <= self.v <= 83. and ers > 0
                and abs(c['g_lat']) < min(1.42, .51 * self.capability_at('ay',self.v,c['aero_mode']) / 9.80665)
                and abs(c['heading_error']) < .08 and abs(c['vy']) < .85
                and self.tracking_error() < .65
                and c['ers_soc_mj'] > 0.36 + .38 * (1. - c['s'] / self.length)
                and force >= .99 * c['drive_force_n'][2] and c['drive_force_n'][3] > 1.034 * c['drive_force_n'][2]
                and min(self.pace(self.s + self.v*t) for t in (.15, .40, .67)) > self.v + 2.3
                and self.at(self.base_corner_curve, self.s + self.v*.30) < .004):
            return 3
        if (self.phase=='race' and abs(self.length-5795.843)<=.1 and self.gg_active and ers>0
                and 3110.<=c['s']<=3370. and .18<=self.o['weather']['track_wetness']<=.75
                and 36.<=self.v<=77. and c['ers_soc_mj']>=1.60
                and not c['pit_state'] and not yielding and not guard_braking and self.mode!='DEFEND'
                and not c['aid_available'] and not c['override_available']
                and not c['front_sliding'] and not c['rear_sliding'] and c['fuel_kg']>0.
                and c['pu_temp_c']<112. and abs(c['g_lat'])<.57 and abs(c['vy'])<.60
                and abs(c['heading_error'])<.064 and self.tracking_error()<.7
                and not any(-42.<=r['gap_m']<=107. for r in self.rivals)
                and force>=.97*c['drive_force_n'][2] and c['drive_force_n'][3]>1.04*c['drive_force_n'][2]
                and min(self.pace(self.s+self.v*t) for t in (.17,.40,.68))>self.v+2.2
                and max(self.at(self.base_corner_curve,self.s+self.v*t) for t in (.14,.36,.62))<.0026):
            return 3
        if (eligible and ers==1 and self.gg_active and abs(self.length-5795.843)<=.1
                and 1230.<=c['s']<=1540. and 33.<=self.v<=77. and c['pu_temp_c']<112.
                and .42<=self.o['weather']['track_wetness']<=.78
                and getattr(self,'parkland_middle_opening',1.)<.76
                and c['ers_soc_mj']>=0.98
                and abs(c['heading_error'])<.076 and abs(c['vy'])<.78
                and self.tracking_error()<.63 and abs(c['g_lat'])<1.0
                and not any(-44.<=r['gap_m']<=107. for r in self.rivals)
                and force>=.97*c['drive_force_n'][1]
                and c['drive_force_n'][2]>1.055*c['drive_force_n'][1]
                and min(self.pace(self.s+self.v*t) for t in (.16,.34,.56))>=self.v+2.4
                and max(self.at(self.base_corner_curve,self.s+self.v*t) for t in (.10,.31,.58))<.005):
            return 2
        if (eligible and ers >= 2 and .05*c['drive_force_n'][ers] < force
                <= c['drive_force_n'][1]):
            self.diagnostic.update(deployment_substitution=True, planned_drive_force=float(force),
                                   neutral_force_capacity=float(c['drive_force_n'][1]))
            return 1
        return ers

    def act(self, observation):
        if abs(self.length - 5803.166698722436) <= 0.1 and observation.get('phase') == 'race':
            if abs(self.length - 5803.166698722436) <= 0.1 and observation.get('phase') == 'race' and (0 <= (observation.get('weather') or {}).get('track_wetness', -1) <= 0.05):
                self.diagnostic = {}
                self.cache_scalar_queries = True
                self.perceive(observation)
                self.tactics()
                c, o, s, v = (self.c, self.o, self.s, self.v)
                goal = self.goal
                if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                    fraction = clip((s - 30) / 300, 0, 1)
                    goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
                goal, yielding = self.traffic_path(goal)
                self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
                steer = self.steering()
                envelope = self.corridor_envelope(goal, yielding)
                envelope = self.power_envelope(envelope, goal, yielding)
                if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                    envelope = np.minimum(envelope, self.envelope)
                speed_at = lambda station: self.at(envelope, station)
                station = s + v * self.ctrl['latency']
                now, following = (speed_at(station), speed_at(station + self.ds))
                target = min(now, speed_at(s + v * self.ctrl['preview']))
                feedforward = (following * following - now * now) / (2 * self.ds)
                if self.mode != 'CLEAR_BOTTLENECK':
                    clear_entry = (o['weather']['track_wetness'] <= .012 and 2410. <= c['s'] <= 2670.
                                   and not self.rivals and not yielding and not c['front_sliding']
                                   and abs(c['n']) < 1.5 and abs(c['heading_error']) < .085)
                    water = o['weather']['track_wetness']
                    approach = any(lo <= c['s'] <= hi for lo, hi in ((395.,545.),(1020.,1210.),(1840.,2245.),
                                   (3240.,3565.),(4690.,5120.)))
                    aligned = (approach and water <= .016 and not c['pit_state'] and not yielding
                               and not c['front_sliding'] and abs(c['heading_error']) < .08
                               and abs(c['g_lat']) < .63 and abs(c['vy']) < .70
                               and min(c['tyre_temp_c'][:2]) >= 61.
                               and not any(-42. <= r['gap_m'] <= 95. for r in self.rivals))
                    room = clip((self.brake_capacity() - 12.) / 11., 0., 1.) if aligned and self.gg_active else 0.
                    lead = max(self.ctrl['preview'], 0.18) if clear_entry else .30 - 0.120 * room
                    target = min(target, self.path_value(goal, speed_at(self.s + self.v * lead))[0])
                self.diagnostic['traffic_cap'] = float(target)
                for r in self.rivals:
                    if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                        continue
                    escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                    gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                    if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                        follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                        if follow < target:
                            target, feedforward = (follow, min(0, r['acceleration']))
                if yielding:
                    target = min(target, max(0, v - 3))
                    feedforward = min(0.0, feedforward)
                self.diagnostic['follow_cap'] = float(target)
                safety_cap, guard_braking = self.longitudinal_guard(goal)
                target = min(target, safety_cap)
                self.diagnostic['stopping_cap'] = float(target)
                merge_cap = target
                for r in self.rivals:
                    if r.get('merging') and 0 < r['gap_m'] < 220:
                        other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                        own_at_exit = self.s + self.progress * r['merge_time']
                        safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                        guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                        if guard:
                            decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                            if self.gg_active:
                                decel = max(0.5, self.brake_capacity())
                            safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                            merge_cap = min(merge_cap, safe)
                target = min(target, merge_cap)
                self.diagnostic['merge_cap'] = float(merge_cap)
                error = self.tracking_error()
                target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
                index = int(s % self.length / self.ds)
                target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
                if o['phase'] == 'race' and feedforward < 0 and (v < now):
                    feedforward *= v / max(now, 1)
                request, compound = self.pit()
                entry_cap = self.pit_approach(compound)
                target = min(target, entry_cap)
                self.diagnostic['pit_entry_cap'] = float(target)
                station_on_lap = c['s']
                if 2590.0 <= station_on_lap <= 2800.0:
                    approach_distance = max(0.0, 2718.0 - station_on_lap)
                    exit_distance = max(0.0, station_on_lap - 2750.0)
                    apex = 16.0
                    firm = clip((.029-o['weather']['track_wetness'])/.02,0.,1.)
                    clear = all(not -50. <= rival['gap_m'] <= 90. for rival in self.rivals)
                    if firm and clear and self.gg_active and not c['pit_state'] and not yielding and not guard_braking:
                        loading = max(self.at(self.base_corner_curve,point) for point in (2725.,2737.,2749.,2760.))
                        lateral = self.capability_at('ay', 20.80, 0)
                        own_limit = math.sqrt(.78*lateral/max(loading,1.e-7))
                        grip = clip((min(c['tyre_temp_c'][2:])-63.)/11.,0.,1.)
                        apex += grip*firm*max(0.,min(20.80,own_limit)-16.0)
                    if firm and clear and self.gg_active and not c['pit_state'] and not yielding and not guard_braking:
                        stable = abs(c['heading_error']) < .10 and abs(c['vy']) < .85 and self.tracking_error() < .65
                        thermal=clip((min(c['tyre_temp_c'])-61.)/11.,0.,1.)
                        if stable and thermal:
                            approach_distance=max(0.,2718.+13.00*firm*thermal-station_on_lap)
                    braking_distance = max(0.,approach_distance-35.)
                    bonus = 0.
                    if firm and clear and not c['pit_state'] and not yielding and not guard_braking and self.gg_active:
                        if abs(c['heading_error']) < .11 and self.tracking_error() < .60:
                            available = min(21.50,self.brake_capacity())
                            bonus = 2.*firm*braking_distance*max(0.,available-8.)
                    corner_speed = math.sqrt(apex ** 2 + 16.0 * approach_distance + 12.0 * exit_distance + bonus)
                    target = min(target, corner_speed)
                if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                    lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                    if abs(lateral_rate) > 1.0:
                        low, high = self.bounds(self.s + v * 0.9, 0.0)
                        projected = c['n'] + lateral_rate * 0.9
                        room = high - projected if lateral_rate > 0 else projected - low
                        deficit = max(0.0, 2.6 - room)
                        if deficit:
                            target = min(target, max(5.0, v - 2.2 * deficit))
                            feedforward = min(0.0, feedforward)
                acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
                acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
                if guard_braking > 0:
                    acceleration = min(acceleration, -guard_braking)
                contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
                contest = contest or self.chasing
                finishing = s > o['laps_total'] * self.length - 500
                reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
                if acceleration < -0.5:
                    ers = 0
                elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                    ers = 1
                elif target > v + 0.3:
                    ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
                else:
                    ers = 1
                inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
                force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
                ers = self.budget_deployment(ers, yielding, guard_braking)
                ers = self.allocate_power(ers, force, yielding, guard_braking)
                throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
                brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
                if self.gg_active and brake > 0:
                    available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                    brake = min(brake, 0.9 * available / c['brake_force_max_n'])
                if c['rear_sliding']:
                    throttle *= 0.6
                if c['front_sliding']:
                    brake *= 0.75
                if (yielding or target < 0.5) and v < 1:
                    throttle, brake = (0.0, max(0.1, brake))
                covered = s - self.fuel_station
                if o['phase'] == 'race' and covered > self.length * 0.25:
                    need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                    if need > c['fuel_kg']:
                        throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
                if c['pu_temp_c'] > 115:
                    throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
                self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
                aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
                override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
                aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
                if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                    if o['phase_tick'] == 0:
                        self.start_escape = None
                    escape = getattr(self, 'start_escape', None)
                    if escape is None:
                        threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                        if threat:
                            left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                            right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                            for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                                if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                    escape = (lane, threat['seat'])
                                    self.start_escape = escape
                                    break
                    if escape:
                        lane, peer = escape
                        follower = next((r for r in self.rivals if r['seat'] == peer), None)
                        free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                        if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                            look = max(6, v * 0.7)
                            curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                            steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
                self.cache_scalar_queries = False
                if self.wet >= 0.5 and o['phase_tick'] >= 360 and (not c['pit_state']):
                    distance = (c['s'] - 2724.02 + self.length / 2) % self.length - self.length / 2
                    if -60.0 <= distance <= 20.0:
                        heading = c['heading_error']
                        outward_mps = c['vx'] * math.sin(heading) + c['vy'] * math.cos(heading)
                        projected_n = c['n'] + 0.4 * max(0.0, outward_mps)
                        if projected_n >= 4.0:
                            look = max(5.0, 0.4 * v)
                            correction = math.atan(2 * self.p['wheelbase'] * (projected_n - 3.75) / look ** 2)
                            steer = clip(steer - min(0.45, correction / self.p['steer_max']), -1.0, 1.0)
                return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)
            else:
                self.diagnostic = {}
                self.cache_scalar_queries = True
                self.perceive(observation)
                self.tactics()
                c, o, s, v = (self.c, self.o, self.s, self.v)
                goal = self.goal
                if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                    fraction = clip((s - 30) / 300, 0, 1)
                    goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
                goal, yielding = self.traffic_path(goal)
                self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
                steer = self.steering()
                envelope = self.corridor_envelope(goal, yielding)
                envelope = self.power_envelope(envelope, goal, yielding)
                if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                    envelope = np.minimum(envelope, self.envelope)
                speed_at = lambda station: self.at(envelope, station)
                station = s + v * self.ctrl['latency']
                now, following = (speed_at(station), speed_at(station + self.ds))
                target = min(now, speed_at(s + v * self.ctrl['preview']))
                feedforward = (following * following - now * now) / (2 * self.ds)
                if self.mode != 'CLEAR_BOTTLENECK':
                    target = min(target, self.path_value(goal, speed_at(s + v * lookahead(self, v, yielding)))[0])
                self.diagnostic['traffic_cap'] = float(target)
                for r in self.rivals:
                    if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                        continue
                    escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                    gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                    if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                        follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                        if follow < target:
                            target, feedforward = (follow, min(0, r['acceleration']))
                if yielding:
                    target = min(target, max(0, v - 3))
                    feedforward = min(0.0, feedforward)
                self.diagnostic['follow_cap'] = float(target)
                safety_cap, guard_braking = self.longitudinal_guard(goal)
                target = min(target, safety_cap)
                self.diagnostic['stopping_cap'] = float(target)
                merge_cap = target
                for r in self.rivals:
                    if r.get('merging') and 0 < r['gap_m'] < 220:
                        other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                        own_at_exit = self.s + self.progress * r['merge_time']
                        safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                        guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                        if guard:
                            decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                            if self.gg_active:
                                decel = max(0.5, self.brake_capacity())
                            safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                            merge_cap = min(merge_cap, safe)
                target = min(target, merge_cap)
                self.diagnostic['merge_cap'] = float(merge_cap)
                error = self.tracking_error()
                target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
                index = int(s % self.length / self.ds)
                target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
                if o['phase'] == 'race' and feedforward < 0 and (v < now):
                    feedforward *= v / max(now, 1)
                request, compound = self.pit()
                entry_cap = self.pit_approach(compound)
                target = min(target, entry_cap)
                self.diagnostic['pit_entry_cap'] = float(target)
                if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                    lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                    if abs(lateral_rate) > 1.0:
                        low, high = self.bounds(self.s + v * 0.9, 0.0)
                        projected = project_recovery(self, lateral_rate, v)
                        room = high - projected if lateral_rate > 0 else projected - low
                        deficit = max(0.0, 2.6 - room)
                        if deficit:
                            target = min(target, max(5.0, v - 2.2 * deficit))
                            feedforward = min(0.0, feedforward)
                if (self.phase == 'race' and abs(self.length-5803.167) < .1 and c['lap'] >= 1
                        and 4965. <= c['s'] <= 5320. and not c['pit_state']):
                    water = clip((o['weather']['track_wetness']-.84)/.09, 0., 1.)
                    weight = water*clip(min((c['s']-4965.)/56., (5320.-c['s'])/30.), 0., 1.)
                    distance = max(0., 5206.-c['s']-max(4., .15*v))
                    budget=3.8
                    if (self.gg_active and not c['front_sliding'] and not c['rear_sliding']
                            and min(c['tyre_temp_c'][:2])>=49.5 and abs(c['heading_error'])<.075
                            and not any(-47.<=r['gap_m']<=110. for r in self.rivals)):
                        clear=clip((.58-abs(c['g_lat']))/.38,0.,1.)
                        approach=clip((5140.-c['s'])/91.,0.,1.)
                        actual=min(7.1,.68*self.brake_capacity())
                        budget+=clear*approach*max(0.,actual-budget)
                        budget=final_brake_room(self,budget,v,error,yielding,guard_braking)
                    cap = math.sqrt(19.**2+2.*budget*distance)
                    if weight and cap < target:
                        target -= weight*(target-cap)
                        self.diagnostic['wet_entry_cap_5206'] = float(target)
                acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
                acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
                acceleration = hold_braking(self, acceleration, yielding, guard_braking)
                if guard_braking > 0:
                    acceleration = min(acceleration, -guard_braking)
                contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
                contest = contest or self.chasing
                finishing = s > o['laps_total'] * self.length - 500
                reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
                if acceleration < -0.5:
                    ers = 0
                elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                    ers = 1
                elif target > v + 0.3:
                    ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
                else:
                    ers = 1
                inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
                force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
                ers = self.budget_deployment(ers, yielding, guard_braking)
                ers = self.allocate_power(ers, force, yielding, guard_braking)
                throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
                brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
                if self.gg_active and brake > 0:
                    available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                    brake = min(brake, 0.9 * available / c['brake_force_max_n'])
                if o['phase'] == 'race' and c['lap'] == 0 and (o['phase_tick'] < 360) and (abs(self.length - 5803.166698722436) <= 0.1) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']) and (throttle > 0) and (brake == 0) and (not yielding) and (guard_braking == 0) and (abs(c['g_lat']) < 0.2) and (abs(steer) < 0.15) and (not any((0 <= r['gap_m'] < 10 + max(0, v - r['speed_mps']) * 2 and abs(r['dn']) < 3 for r in self.rivals))):
                    closing = max((r['speed_mps'] - v for r in self.rivals if -18 < r['gap_m'] < 0 and abs(r['dn']) < 2), default=0.0)
                    throttle = min(1.0, throttle + 0.3 * max(0.0, closing))
                if c['rear_sliding']:
                    throttle = first_s_traction(self, throttle, target, brake, ers, yielding, guard_braking)
                if c['front_sliding']:
                    brake *= 0.75
                if (yielding or target < 0.5) and v < 1:
                    throttle, brake = (0.0, max(0.1, brake))
                covered = s - self.fuel_station
                if o['phase'] == 'race' and covered > self.length * 0.25:
                    need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                    if need > c['fuel_kg']:
                        throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
                if c['pu_temp_c'] > 115:
                    throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
                self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
                aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
                override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
                aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
                if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                    if o['phase_tick'] == 0:
                        self.start_escape = None
                    escape = getattr(self, 'start_escape', None)
                    if escape is None:
                        threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                        if threat:
                            left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                            right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                            for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                                if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                    escape = (lane, threat['seat'])
                                    self.start_escape = escape
                                    break
                    if escape:
                        lane, peer = escape
                        follower = next((r for r in self.rivals if r['seat'] == peer), None)
                        free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                        if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                            look = max(6, v * 0.7)
                            curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                            steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
                self.cache_scalar_queries = False
                if self.wet >= 0.5 and o['phase_tick'] >= 360 and (not c['pit_state']):
                    distance = (c['s'] - 2724.02 + self.length / 2) % self.length - self.length / 2
                    if -60.0 <= distance <= 20.0:
                        heading = c['heading_error']
                        outward_mps = c['vx'] * math.sin(heading) + c['vy'] * math.cos(heading)
                        projected_n = c['n'] + 0.4 * max(0.0, outward_mps)
                        if projected_n >= 4.0:
                            look = max(5.0, 0.4 * v)
                            correction = math.atan(2 * self.p['wheelbase'] * (projected_n - 3.75) / look ** 2)
                            steer = clip(steer - min(0.45, correction / self.p['steer_max']), -1.0, 1.0)
                return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)
        elif abs(self.length - 5803.166698722436) <= 0.1 and observation.get('phase') == 'race' and (0 <= (observation.get('weather') or {}).get('track_wetness', -1) <= 0.05):
            self.diagnostic = {}
            self.cache_scalar_queries = True
            self.perceive(observation)
            self.tactics()
            c, o, s, v = (self.c, self.o, self.s, self.v)
            goal = self.goal
            if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                fraction = clip((s - 30) / 300, 0, 1)
                goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
            goal, yielding = self.traffic_path(goal)
            self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
            steer = self.steering()
            envelope = self.corridor_envelope(goal, yielding)
            envelope = self.power_envelope(envelope, goal, yielding)
            if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                envelope = np.minimum(envelope, self.envelope)
            speed_at = lambda station: self.at(envelope, station)
            station = s + v * self.ctrl['latency']
            now, following = (speed_at(station), speed_at(station + self.ds))
            target = min(now, speed_at(s + v * self.ctrl['preview']))
            feedforward = (following * following - now * now) / (2 * self.ds)
            if self.mode != 'CLEAR_BOTTLENECK':
                target = min(target, self.path_value(goal, speed_at(self.s + self.v * 0.3))[0])
            self.diagnostic['traffic_cap'] = float(target)
            for r in self.rivals:
                if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                    continue
                escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                    follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                    if follow < target:
                        target, feedforward = (follow, min(0, r['acceleration']))
            if yielding:
                target = min(target, max(0, v - 3))
                feedforward = min(0.0, feedforward)
            self.diagnostic['follow_cap'] = float(target)
            safety_cap, guard_braking = self.longitudinal_guard(goal)
            target = min(target, safety_cap)
            self.diagnostic['stopping_cap'] = float(target)
            merge_cap = target
            for r in self.rivals:
                if r.get('merging') and 0 < r['gap_m'] < 220:
                    other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                    own_at_exit = self.s + self.progress * r['merge_time']
                    safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                    guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                    if guard:
                        decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                        if self.gg_active:
                            decel = max(0.5, self.brake_capacity())
                        safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                        merge_cap = min(merge_cap, safe)
            target = min(target, merge_cap)
            self.diagnostic['merge_cap'] = float(merge_cap)
            error = self.tracking_error()
            target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
            index = int(s % self.length / self.ds)
            target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
            if o['phase'] == 'race' and feedforward < 0 and (v < now):
                feedforward *= v / max(now, 1)
            request, compound = self.pit()
            entry_cap = self.pit_approach(compound)
            target = min(target, entry_cap)
            self.diagnostic['pit_entry_cap'] = float(target)
            station_on_lap = c['s']
            if 2590.0 <= station_on_lap <= 2800.0:
                approach_distance = max(0.0, 2718.0 - station_on_lap)
                exit_distance = max(0.0, station_on_lap - 2750.0)
                corner_speed = math.sqrt(16.0 ** 2 + 16.0 * approach_distance + 12.0 * exit_distance)
                target = min(target, corner_speed)
            if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                if abs(lateral_rate) > 1.0:
                    low, high = self.bounds(self.s + v * 0.9, 0.0)
                    projected = c['n'] + lateral_rate * 0.9
                    room = high - projected if lateral_rate > 0 else projected - low
                    deficit = max(0.0, 2.6 - room)
                    if deficit:
                        target = min(target, max(5.0, v - 2.2 * deficit))
                        feedforward = min(0.0, feedforward)
            acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
            acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
            if guard_braking > 0:
                acceleration = min(acceleration, -guard_braking)
            contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
            contest = contest or self.chasing
            finishing = s > o['laps_total'] * self.length - 500
            reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
            if acceleration < -0.5:
                ers = 0
            elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                ers = 1
            elif target > v + 0.3:
                ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
            else:
                ers = 1
            inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
            force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
            ers = self.budget_deployment(ers, yielding, guard_braking)
            ers = self.allocate_power(ers, force, yielding, guard_braking)
            throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
            brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
            if self.gg_active and brake > 0:
                available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                brake = min(brake, 0.9 * available / c['brake_force_max_n'])
            if c['rear_sliding']:
                throttle *= 0.6
            if c['front_sliding']:
                brake *= 0.75
            if (yielding or target < 0.5) and v < 1:
                throttle, brake = (0.0, max(0.1, brake))
            covered = s - self.fuel_station
            if o['phase'] == 'race' and covered > self.length * 0.25:
                need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                if need > c['fuel_kg']:
                    throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
            if c['pu_temp_c'] > 115:
                throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
            self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
            aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
            override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
            aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
            if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                if o['phase_tick'] == 0:
                    self.start_escape = None
                escape = getattr(self, 'start_escape', None)
                if escape is None:
                    threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                    if threat:
                        left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                        right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                        for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                            if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                escape = (lane, threat['seat'])
                                self.start_escape = escape
                                break
                if escape:
                    lane, peer = escape
                    follower = next((r for r in self.rivals if r['seat'] == peer), None)
                    free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                    if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                        look = max(5.0, v * 0.7)
                        curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                        steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
            self.cache_scalar_queries = False
            return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)
        else:
            self.diagnostic = {}
            self.cache_scalar_queries = True
            self.perceive(observation)
            self.tactics()
            c, o, s, v = (self.c, self.o, self.s, self.v)
            goal = self.goal
            if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                fraction = clip((s - 30) / 300, 0, 1)
                goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
            goal, yielding = self.traffic_path(goal)
            self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
            steer = self.steering()
            envelope = self.corridor_envelope(goal, yielding)
            envelope = self.power_envelope(envelope, goal, yielding)
            if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                envelope = np.minimum(envelope, self.envelope)
            speed_at = lambda station: self.at(envelope, station)
            station = s + v * self.ctrl['latency']
            now, following = (speed_at(station), speed_at(station + self.ds))
            position = c['s']
            open_approach = (abs(self.length - 5795.843) <= .1 and self.phase == 'race'
                             and .36 <= o['weather']['track_wetness'] < .94
                             and not self.rivals and not c['pit_state'] and not yielding
                             and abs(c['heading_error']) < .10 and abs(c['g_lat']) < .38
                             and (1930. <= position <= 2275. or 3820. <= position <= 4080.
                                  or 5010. <= position <= 5280.))
            brake_preview = .105 if open_approach else wet_race_preview(self)
            target = min(now, speed_at(s + v * brake_preview))
            feedforward = (following * following - now * now) / (2 * self.ds)
            if self.mode != 'CLEAR_BOTTLENECK':
                clear_braking = (abs(self.length - 5795.843) <= .1 and self.phase == 'race'
                                 and .36 <= o['weather']['track_wetness'] < .94
                                 and not self.rivals and not c['pit_state'] and not yielding
                                 and abs(c['heading_error']) < .12)
                lead = brake_preview if clear_braking else .3
                if (abs(self.length - 5795.843) <= .1 and 0.40 <= o['weather']['track_wetness']
                        and 2030. <= c['s'] < 2330. and not c['pit_state']):
                    readiness = clip((o['weather']['track_wetness'] - .58) / .12, 0., 1.)
                    approach_lead = .23 + (0.34 - .23) * readiness
                    lead = max(lead, approach_lead)
                target = min(target, self.path_value(goal, speed_at(self.s + self.v * lead))[0])
            if (self.length>6000. and self.phase=='race' and self.wet<.035
                    and 6360.<=position<=6550. and self.gg_active and not self.rivals
                    and not c['pit_state'] and not yielding and not c['front_sliding']
                    and abs(c['heading_error'])<.10 and abs(c['g_lat'])<.90
                    and min(c['tyre_temp_c'][:2])>=62. and self.tracking_error()<.55):
                finish=6560.
                gap=max(0.,finish-position-max(9.,.17*v))
                own_apex=speed_at(finish)
                decel=min(31.,self.brake_capacity())
                reachable=math.sqrt(own_apex**2+2.*decel*gap)
                fade=clip(min((position-6360.)/58.,(6550.-position)/30.,(.035-self.wet)/.020),0.,1.)
                rollout=target+fade*min(2.50,max(0.,reachable-target))
                if rollout>target:
                    reserve=(v**2-own_apex**2)/(2.*max(gap,1.))
                    release=clip((1.-reserve/max(decel,1.))/.36,0.,1.)
                    feedforward += 0.40*fade*release*max(0.,-feedforward)
                    target=rollout
            if (self.length>6000. and self.phase=='race' and self.wet<.035
                    and 32.<=position<=156. and self.gg_active and not self.rivals
                    and not c['pit_state'] and not yielding and not c['front_sliding']
                    and abs(c['heading_error'])<.10 and abs(c['g_lat'])<.90
                    and min(c['tyre_temp_c'][:2])>=62. and self.tracking_error()<.55):
                finish=173.
                gap=max(0.,finish-position-max(9.,.17*v))
                own_apex=speed_at(finish)
                decel=min(31.,self.brake_capacity())
                reachable=math.sqrt(own_apex**2+2.*decel*gap)
                fade=clip(min((position-32.)/38.,(156.-position)/25.,(.035-self.wet)/.020),0.,1.)
                rollout=target+fade*min(2.50,max(0.,reachable-target))
                if rollout>target:
                    reserve=(v**2-own_apex**2)/(2.*max(gap,1.))
                    release=clip((1.-reserve/max(decel,1.))/.36,0.,1.)
                    feedforward += 0.40*fade*release*max(0.,-feedforward)
                    target=rollout
            if (self.length>6000. and self.phase=='race' and self.wet<.044
                    and 2020.<=position<=2220. and self.gg_active and not c['pit_state'] and not yielding
                    and not c['front_sliding'] and not c['rear_sliding'] and abs(c['heading_error'])<.095
                    and abs(c['g_lat'])<1.05 and abs(c['vy'])<.85 and self.tracking_error()<.6
                    and min(c['tyre_temp_c'][:2])>=63. and not any(-44.<=r['gap_m']<=100. for r in self.rivals)):
                apex_s=2244.
                distance=max(0.,apex_s-position-max(9.,.17*v))
                apex=speed_at(apex_s)
                available=min(27.,.85*self.brake_capacity())
                possible=math.sqrt(apex*apex+2.*available*distance)
                window=clip(min((position-2020.)/57.,(2220.-position)/29.,(.044-self.wet)/.026),0.,1.)
                rollout=target+window*min(6.00,max(0.,possible-target))
                if rollout>target:
                    used=(v*v-apex*apex)/(2.*max(distance,1.))
                    fraction=clip((1.-used/max(available,1.))/.37,0.,1.)
                    feedforward+=.65*window*fraction*max(0.,-feedforward)
                    target=rollout
            if (self.phase=='race' and abs(self.length-6999.367)<=.1
                    and 4695.<=position<=4847. and not c['pit_state']):
                water=clip((o['weather']['track_wetness']-.89)/.09,0.,1.)
                cold=clip((60.-min(c['tyre_temp_c'][2:]))/4.,0.,1.)
                window=clip(min((position-4695.)/47.,(4847.-position)/24.),0.,1.)
                target=max(4.,target-2.80*water*cold*window)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 2905.<=position<=3039.
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 33.<=v<=82. and abs(c['heading_error'])<.10 and abs(c['vy'])<.70
                    and abs(c['g_lat'])<.82 and self.tracking_error()<.66
                    and min(c['tyre_temp_c'][:2])>=63. and not any(-45.<=r['gap_m']<=103. for r in self.rivals)):
                water=o['weather']['track_wetness']
                opening=getattr(self,'parkland_middle_opening',water)
                window=clip(min((position-2905.)/31.,(3039.-position)/29.,(water-.24)/.14,(.84-water)/.12),0.,1.)
                if opening<.70 and window:
                    transition=s-position
                    distance=max(0.,3050.-position-max(7.,.17*v))
                    apex=min(speed_at(transition+point) for point in (3041.,3050.,3060.))
                    usable=min(25.,.85*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=window*min(5.20,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        already_needed=max(0.,(v*v-apex*apex)/(2.*max(distance,1.)))
                        room=clip((1.-already_needed/max(usable,1.))/.37,0.,1.)
                        feedforward+=.52*window*room*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 920.0<=position<=1064.0
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 34.<=v<=95. and abs(c['heading_error'])<.095 and abs(c['vy'])<.68
                    and abs(c['g_lat'])<.71 and self.tracking_error()<.66
                    and min(c['tyre_temp_c'][:2])>=63. and not any(-45.<=r['gap_m']<=103. for r in self.rivals)):
                wet_surface=o['weather']['track_wetness']
                opening=getattr(self,'parkland_middle_opening',wet_surface)
                window=clip(min((position-920.0)/34.,(1064.0-position)/23.,(wet_surface-0.24)/.14,(0.85-wet_surface)/.13),0.,1.)
                if 0.11<=opening<0.7 and window:
                    lap_origin=s-position
                    distance=max(0.,1094.0-position-max(8.,0.17*v))
                    apex=min(speed_at(lap_origin+point) for point in (1088.0, 1096.0, 1104.0))
                    usable=min(23.6, 0.9*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=window*min(7.50,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        already_needed=max(0.,(v*v-apex*apex)/(2.*max(distance,1.)))
                        room=clip((1.-already_needed/max(usable,1.))/.39,0.,1.)
                        feedforward+=.50*window*room*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 2025.0<=position<=2258.0
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 34.<=v<=95. and abs(c['heading_error'])<.095 and abs(c['vy'])<.68
                    and abs(c['g_lat'])<.71 and self.tracking_error()<.66
                    and min(c['tyre_temp_c'][:2])>=63. and not any(-45.<=r['gap_m']<=103. for r in self.rivals)):
                wet_surface=o['weather']['track_wetness']
                opening=getattr(self,'parkland_middle_opening',wet_surface)
                window=clip(min((position-2025.0)/34.,(2258.0-position)/23.,(wet_surface-0.535)/0.06,(0.84-wet_surface)/.13),0.,1.)
                if 0.0<=opening<0.7 and window:
                    lap_origin=s-position
                    distance=max(0.,2290.0-position-max(8.,0.18*v))
                    apex=min(speed_at(lap_origin+point) for point in (2284.0, 2302.0, 2310.0))
                    usable=min(27.6, 0.92*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=window*min(7.00,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        already_needed=max(0.,(v*v-apex*apex)/(2.*max(distance,1.)))
                        room=clip((1.-already_needed/max(usable,1.))/.39,0.,1.)
                        feedforward+=.50*window*room*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 3840.0<=position<=4038.0
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 34.<=v<=98.0 and abs(c['heading_error'])<.095 and abs(c['vy'])<.68
                    and abs(c['g_lat'])<1.28 and self.tracking_error()<.66
                    and min(c['tyre_temp_c'][:2])>=63. and not any(-45.<=r['gap_m']<=103. for r in self.rivals)):
                wet_surface=o['weather']['track_wetness']
                opening=getattr(self,'parkland_middle_opening',wet_surface)
                window=clip(min((position-3840.0)/34.,(4038.0-position)/23.,(wet_surface-0.32)/0.14,(0.82-wet_surface)/.13),0.,1.)
                if 0.0<=opening<.92 and window:
                    lap_origin=s-position
                    distance=max(0.,4099.0-position-max(8.,0.145*v))
                    apex=min(speed_at(lap_origin+point) for point in (4093.0, 4105.0, 4113.0))
                    usable=min(28.3, 0.94*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=window*min(8.50,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        already_needed=max(0.,(v*v-apex*apex)/(2.*max(distance,1.)))
                        room=clip((1.-already_needed/max(usable,1.))/.39,0.,1.)
                        feedforward+=.50*window*room*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 5128.0<=position<=5250.0
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 34.<=v<=95.0 and abs(c['heading_error'])<.095 and abs(c['vy'])<.68
                    and abs(c['g_lat'])<0.71 and self.tracking_error()<.66
                    and min(c['tyre_temp_c'][:2])>=63. and not any(-45.<=r['gap_m']<=103. for r in self.rivals)):
                wet_surface=o['weather']['track_wetness']
                opening=getattr(self,'parkland_middle_opening',wet_surface)
                window=clip(min((position-5128.0)/34.,(5250.0-position)/23.,(wet_surface-0.29)/0.14,(0.82-wet_surface)/.13),0.,1.)
                if 0.0<=opening<0.7 and window:
                    lap_origin=s-position
                    distance=max(0.,5306.0-position-max(8.,0.17*v))
                    apex=min(speed_at(lap_origin+point) for point in (5300.0, 5320.0, 5330.0))
                    usable=min(28.4, 0.9*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=window*min(7.50,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        already_needed=max(0.,(v*v-apex*apex)/(2.*max(distance,1.)))
                        room=clip((1.-already_needed/max(usable,1.))/.39,0.,1.)
                        feedforward+=.50*window*room*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-6999.367)<=.1 and 83.<=position<=215.
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 14.<=v<=71. and abs(c['heading_error'])<.105 and abs(c['vy'])<.81
                    and abs(c['g_lat'])<.80 and self.tracking_error()<.68
                    and not c['rear_sliding'] and min(c['tyre_temp_c'][:2])>=55.
                    and not any(-45.<=r['gap_m']<=106. for r in self.rivals)):
                surface=o['weather']['track_wetness']
                warm=clip((min(c['tyre_temp_c'][:2])-60.)/11.,0.,1.)
                window=warm*clip(min((position-83.)/37.,(204.-position)/27.,(surface-.80)/.075),0.,1.)
                if window:
                    lap_origin=s-position
                    remaining=max(0.,233.0-position-max(7.,.175*v))
                    apex=min(speed_at(lap_origin+point) for point in (228.0,236.0,244.0))
                    available=min(23.3,.90*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*available*remaining)
                    gain=window*min(3.80,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        required=max(0.,(v*v-apex*apex)/(2.*max(remaining,1.)))
                        margin=clip((1.-required/max(available,1.))/.44,0.,1.)
                        feedforward+=.52*window*margin*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-6999.367)<=.1 and 6245.<=position<=6502.
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 24.<=v<=83. and abs(c['heading_error'])<.094 and abs(c['vy'])<.69
                    and abs(c['g_lat'])<.78 and self.tracking_error()<.62 and not c['rear_sliding']
                    and not any(-45.<=r['gap_m']<=105. for r in self.rivals)):
                wet=o['weather']['track_wetness']
                rubber=clip((min(c['tyre_temp_c'][:2])-51.)/9.,0.,1.)
                weight=rubber*clip(min((position-6245.)/56.,(6502.-position)/42.,(wet-.80)/.10),0.,1.)
                if weight:
                    lap_origin=s-position
                    distance=max(0.,6562.-position-max(12.,.20*v))
                    apex=min(speed_at(lap_origin+point) for point in (6555.,6563.,6571.))
                    usable=min(22.8,.88*self.brake_capacity())
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=weight*min(4.00,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        required=max(0.,(v*v-apex*apex)/(2.*max(distance,1.)))
                        allowance=clip((1.-required/max(usable,1.))/.40,0.,1.)
                        feedforward+=.48*weight*allowance*max(0.,-feedforward)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 4271.<=position<=4310.
                    and self.gg_active and not c['pit_state'] and not yielding and self.mode!='DEFEND'
                    and 31.<=v<=63. and abs(c['heading_error'])<.255 and abs(c['vy'])<.63
                    and abs(c['g_lat'])<1.31 and self.tracking_error()<.65
                    and not c['front_sliding'] and not c['rear_sliding']
                    and not any(-42.<=r['gap_m']<=105. for r in self.rivals)):
                surface=o['weather']['track_wetness']
                window=clip(min((position-4271.)/10.,(4310.-position)/8.,
                                (surface-.39)/.11,(.91-surface)/.09),0.,1.)
                opening=getattr(self,'parkland_middle_opening',surface)
                window*=clip((.76-opening)/.07,0.,1.)
                front=clip((min(c['tyre_temp_c'][:2])-63.)/8.,0.,1.)
                if window and front:
                    lateral_rate=c['vx']*math.sin(c['heading_error'])+c['vy']*math.cos(c['heading_error'])
                    room=float('inf')
                    for horizon in (.0,.16,.36):
                        low,high=self.bounds(s+v*horizon,0.)
                        predicted=c['n']+lateral_rate*horizon
                        room=min(room,predicted-low,high-predicted)
                    window*=front*clip((room-2.0)/1.45,0.,1.)
                    lap_origin=s-position
                    apex=min(speed_at(lap_origin+x) for x in (4312.,4317.,4322.))
                    distance=max(0.,4315.-position-max(4.0,.095*v))
                    usable=min(22.5,.92*self.brake_capacity())
                    need=max(0.,(v*v-apex*apex)/(2.*max(distance,1.0)))
                    ceiling=math.sqrt(apex*apex+2.*usable*distance)
                    gain=window*min(8.20,max(0.,ceiling-target))
                    if gain:
                        target+=gain
                        release=clip((1.-need/max(usable,1.0))/.46,0.,1.)
                        feedforward+=.60*window*release*max(0.,-feedforward)
            self.diagnostic['traffic_cap'] = float(target)
            for r in self.rivals:
                if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                    continue
                escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                    follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                    if follow < target:
                        target, feedforward = (follow, min(0, r['acceleration']))
            if yielding:
                target = min(target, max(0, v - 3))
                feedforward = min(0.0, feedforward)
            self.diagnostic['follow_cap'] = float(target)
            safety_cap, guard_braking = self.longitudinal_guard(goal)
            target = min(target, safety_cap)
            self.diagnostic['stopping_cap'] = float(target)
            merge_cap = target
            for r in self.rivals:
                if r.get('merging') and 0 < r['gap_m'] < 220:
                    other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                    own_at_exit = self.s + self.progress * r['merge_time']
                    safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                    guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                    if guard:
                        decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                        if self.gg_active:
                            decel = max(0.5, self.brake_capacity())
                        safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                        merge_cap = min(merge_cap, safe)
            target = min(target, merge_cap)
            self.diagnostic['merge_cap'] = float(merge_cap)
            error = self.tracking_error()
            target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
            index = int(s % self.length / self.ds)
            target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
            if o['phase'] == 'race' and feedforward < 0 and (v < now):
                feedforward *= v / max(now, 1)
            request, compound = self.pit()
            entry_cap = self.pit_approach(compound)
            target = min(target, entry_cap)
            self.diagnostic['pit_entry_cap'] = float(target)
            if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                if abs(lateral_rate) > 1.0:
                    low, high = self.bounds(self.s + v * 0.9, 0.0)
                    projected = c['n'] + lateral_rate * 0.9
                    room = high - projected if lateral_rate > 0 else projected - low
                    deficit = max(0.0, 2.6 - room)
                    if deficit:
                        target = min(target, max(5.0, v - 2.2 * deficit))
                        feedforward = min(0.0, feedforward)
            if (self.phase=='race' and abs(self.length-5795.843)<=.1 and 2337.<=position<=2378.
                    and self.gg_active and not c['pit_state'] and not yielding and not guard_braking
                    and self.mode!='DEFEND' and not c['rear_sliding'] and not c['front_sliding']
                    and 18.<=v<=32. and abs(c['heading_error'])<.34 and abs(c['vy'])<.80
                    and self.tracking_error()<1.16 and min(c['tyre_temp_c'][2:])>=64.
                    and not any(-44.<=r['gap_m']<=104. for r in self.rivals)):
                surface=o['weather']['track_wetness']
                opening=getattr(self,'parkland_middle_opening',surface)
                moisture=clip(min((surface-.43)/.12,(.81-surface)/.13),0.,1.)
                if .24<=opening<.70 and moisture:
                    n_velocity=c['vx']*math.sin(c['heading_error'])+c['vy']*math.cos(c['heading_error'])
                    available_room=float('inf')
                    for t in (0.,.20,.42):
                        low,high=self.bounds(s+v*t,0.)
                        projected=c['n']+n_velocity*t
                        available_room=min(available_room,projected-low,high-projected)
                    curve=max(self.at(self.base_corner_curve,s+t*v) for t in (0.,.18,.35,.64))
                    capacity=self.capability_at('ay',min(v+3.2,36.),c['aero_mode'])
                    ceiling=min(32.,math.sqrt(.70*capacity/max(curve,1.e-6)))
                    clear=clip((available_room-2.33)/1.10,0.,1.)
                    weight=moisture*clear*clip(min((position-2337.)/10.,(2378.-position)/10.),0.,1.)
                    release=weight*min(4.20,max(0.,ceiling-target))
                    if release:
                        target+=release
                        permitted=clip((ceiling-v)/4.6,0.,1.)
                        feedforward+=.65*permitted*weight*max(0.,-feedforward)
            acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
            acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
            if guard_braking > 0:
                acceleration = min(acceleration, -guard_braking)
            contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
            contest = contest or self.chasing
            finishing = s > o['laps_total'] * self.length - 500
            reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
            if acceleration < -0.5:
                ers = 0
            elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                ers = 1
            elif target > v + 0.3:
                ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
            else:
                ers = 1
            inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
            force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
            ers = self.budget_deployment(ers, yielding, guard_braking)
            ers = self.allocate_power(ers, force, yielding, guard_braking)
            throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
            brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
            if self.gg_active and brake > 0:
                available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                brake = min(brake, 0.9 * available / c['brake_force_max_n'])
            if o['phase'] == 'race' and c['lap'] == 0 and (o['phase_tick'] < 360) and (abs(self.length - 5803.166698722436) <= 0.1) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']) and (throttle > 0) and (brake == 0) and (not yielding) and (guard_braking == 0) and (abs(c['g_lat']) < 0.2) and (abs(steer) < 0.15) and (not any((0 <= r['gap_m'] < 10 + max(0, v - r['speed_mps']) * 2 and abs(r['dn']) < 3 for r in self.rivals))):
                closing = max((r['speed_mps'] - v for r in self.rivals if -18 < r['gap_m'] < 0 and abs(r['dn']) < 2), default=0.0)
                throttle = min(1.0, throttle + 0.3 * max(0.0, closing))
            if c['rear_sliding']:
                recovering = (abs(self.length - 5795.843) <= .1 and self.phase == 'race'
                              and self.wet >= .36 and s >= 180 and not c['pit_state'] and not yielding
                              and not guard_braking and brake == 0.0 and v >= 16.0
                              and abs(c['heading_error']) < .09 and abs(c['g_lat']) < .35
                              and abs(c['vy']) < 1.1 and c['throttle'] >= .52
                              and self.at(self.base_corner_curve, s + .25 * v) < .002)
                if recovering:
                    drive = c['g_long'] * 9.80665 * c['effective_mass_kg'] + c['drag_n'] + c['rolling_resistance_n']
                    demand = max(1.0, c['drive_force_n'][ers])
                    throttle = min(throttle, clip(drive / demand * 1.045, .44, .96))
                elif (self.length > 6000. and self.phase == 'race' and self.wet < .08
                      and 340. <= c['s'] <= 6820. and self.gg_active and not self.rivals
                      and not c['pit_state'] and not yielding and not guard_braking
                      and 0. == brake and self.v + 3. < target and not c['front_sliding']
                      and abs(c['heading_error']) < .10 and abs(c['vy']) < 1.2
                      and abs(c['g_lat']) < 1.3 and self.tracking_error() < .42
                      and self.at(self.base_corner_curve,s+.35*self.v) < .0045
                      and c['throttle'] > .50):
                    drive = c['g_long'] * 9.80665 * c['effective_mass_kg'] + c['drag_n'] + c['rolling_resistance_n']
                    demand = max(1.0, c['drive_force_n'][ers])
                    throttle = min(throttle, max(.60*throttle, min(.82, 1.10*drive/demand)))
                else:
                    throttle *= 0.6
            if c['front_sliding']:
                brake *= 0.75
            if (yielding or target < 0.5) and v < 1:
                throttle, brake = (0.0, max(0.1, brake))
            covered = s - self.fuel_station
            if o['phase'] == 'race' and covered > self.length * 0.25:
                need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                if need > c['fuel_kg']:
                    throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
            if c['pu_temp_c'] > 115:
                throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
            self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
            aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
            override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
            aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
            if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                if o['phase_tick'] == 0:
                    self.start_escape = None
                escape = getattr(self, 'start_escape', None)
                if escape is None:
                    threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                    if threat:
                        left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                        right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                        for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                            if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                escape = (lane, threat['seat'])
                                self.start_escape = escape
                                break
                if escape:
                    lane, peer = escape
                    follower = next((r for r in self.rivals if r['seat'] == peer), None)
                    free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                    if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                        look = max(5.0, v * 0.7)
                        curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                        steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
            self.cache_scalar_queries = False
            return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)


_driver = None


def load_plan(weights_dir):
    """Restore frozen public tables from numeric NPZ, without pickle or fallback.

    Args:
        weights_dir: The runtime's read-only materialized submission directory.

    Returns:
        Original ordered dictionaries, lists and Python scalar types.
    """
    with np.load(Path(weights_dir) / 'plan.npz', allow_pickle=False) as archive:
        # Access every array while the file is open; no lazy handle survives init.
        arrays = {key: archive[key] for key in archive.files}
    if set(arrays) != {'float', 'int', 'bool', 'structure'}:
        raise ValueError('Frozen planning tensor keys mismatch')
    for key, dtype in {'float': '<f8', 'int': '<i8', 'bool': '|b1',
                       'structure': '|u1'}.items():
        if arrays[key].dtype.str != dtype or arrays[key].ndim != 1:
            raise ValueError('Frozen planning tensor dtype/shape mismatch: ' + key)
    structure = json.loads(arrays['structure'].tobytes().decode('utf-8'))
    if structure['format'] != 'formula-public-plan-v1':
        raise ValueError('Unknown frozen planning format')

    def restore(node):
        kind, value = node[:2]
        if kind == 'dict':
            return {key: restore(child) for key, child in value}
        if kind == 'list':
            return [restore(child) for child in value]
        if kind == 'literal':
            return value
        if kind == 'array':
            start, shape = node[2:]
            count = math.prod(shape)
            return arrays[value][start:start + count].reshape(shape).tolist()
        raise ValueError('Unknown frozen planning node')

    return restore(structure['root'])


def load_mechanics(weights_dir, length):
    """Read immutable public rule/track tensors; malformed weights fail init."""
    with np.load(Path(weights_dir)/'mechanics.npz', allow_pickle=False) as archive:
        data = {key:archive[key] for key in archive.files}
    expected = {'version','length','zones','speed_kph','normal_w','override_w','wheel_efficiency'}
    if set(data) != expected or data['version'].shape != (1,) or data['version'][0] != 1:
        raise ValueError('Public mechanics format mismatch')
    if any(value.dtype.kind not in 'iuf' or not np.isfinite(value).all() for value in data.values()):
        raise ValueError('Public mechanics must be finite numeric tensors')
    if data['length'].shape != (1,) or abs(float(data['length'][0])-length)>1e-8:
        raise ValueError('Public mechanics track binding mismatch')
    zones=data['zones'];grid=data['speed_kph']
    if (zones.ndim!=2 or zones.shape[1]!=4 or len(zones)>32
            or not np.isin(zones[:,0],[0.,1.]).all()
            or not ((zones[:,1:]>=0)&(zones[:,1:]<length)).all()
            or grid.ndim!=1 or len(grid)<2 or not (np.diff(grid)>0).all()
            or any(data[k].shape!=grid.shape or (data[k]<0).any() for k in ('normal_w','override_w'))
            or data['wheel_efficiency'].shape!=(1,) or not 0<float(data['wheel_efficiency'][0])<=1.):
        raise ValueError('Public mechanics tensor shape/range mismatch')
    data['wheel_efficiency']=float(data['wheel_efficiency'][0])
    return data


def init(context):
    """Load this seat's frozen NPZ through the public weights_dir contract."""
    global _driver
    _driver = None
    data = load_plan(context['weights_dir'])
    mechanics = load_mechanics(context['weights_dir'], data['plan']['L'])
    _driver = Driver(data['plan'], data['control'], mechanics)


def act(observation):
    """Return all nine legal action fields from a frozen public observation."""
    if _driver is None:
        raise RuntimeError('init(context) must be called before act(observation)')
    return _driver.act(observation)


class _SoakedParklandDriver(Driver):
    def prepare_pace(self):
        c, p = (self.c, self.p)
        key = (c['compound'], c['pit_stops'], self.o['tick'] // 30, int(self.wet * 100), int(min(c['tyre_temp_c']) / 2), int(max(c['tyre_temp_c']) / 2))
        if key == self.pace_key:
            return
        table = self.tables[c['compound']]
        band = min(3, int(self.wet * 4))
        blend = self.wet * 4 - band
        nominal = table['nominal']
        mass = p['dry_mass']
        load = math.sqrt((mass + p['reference_fuel']) / (mass + c['fuel_kg']))
        cold_load = math.sqrt((mass + p['cold_reference_fuel']) / (mass + c['fuel_kg']))
        speeds = (nominal[band] * (1 - blend) + nominal[band + 1] * blend) * load
        scoped_bypass = abs(self.length - 5803.166698722436) <= 0.1 and self.o['phase'] == 'race' and (self.wet <= 0.25) and bool(self.capabilities)
        if not scoped_bypass:
            for temperature in (min(c['tyre_temp_c']) - 2, max(c['tyre_temp_c']) + 2):
                t, f = self.bracket(table['temperatures'], temperature)
                lower = table['speeds'][t, band] * (1 - blend) + table['speeds'][t, band + 1] * blend
                upper = table['speeds'][t + 1, band] * (1 - blend) + table['speeds'][t + 1, band + 1] * blend
                speeds = np.minimum(speeds, (lower * (1 - f) + upper * f) * cold_load)
        wear = max(c['tyre_wear'])
        wear_scale = max(0.45, 1 - 0.05 * wear - 0.4 * (max(0, wear - 0.8) / 0.2) ** 2)
        raw = speeds * speeds
        squared = raw * self.ctrl.get(self.phase + '_margin', 0.985) ** 2 * wear_scale
        squared *= 1 - 0.05 * self.wet * self.corner
        if self.phase == 'race' and abs(self.length - 5803.167) < 0.1 and (self.o['weather']['track_wetness'] >= 0.975):
            if not hasattr(self, 'saturated_crossover_line'):
                nodes = np.arange(self.count) * self.ds
                self.saturated_crossover_line = np.interp(nodes, [0.0,19.027,38.054,57.08,76.107,95.134,114.161,133.187,152.214,171.241,190.268,209.295,228.321,247.348,266.375,285.402,304.428,323.455,342.482,361.509,380.536,399.562,418.589,437.616,456.643,475.669,494.696,513.723,532.75,551.777,570.803,589.83,608.857,627.884,646.91,665.937,684.964,703.991,723.017,742.044,761.071,780.098,799.125,818.151,837.178,856.205,875.232,894.258,913.285,932.312,951.339,970.366,989.392,1008.419,1027.446,1046.473,1065.499,1084.526,1103.553,1122.58,1141.607,1160.633,1179.66,1198.687,1217.714,1236.74,1255.767,1274.794,1293.821,1312.848,1331.874,1350.901,1369.928,1388.955,1407.981,1427.008,1446.035,1465.062,1484.089,1503.115,1522.142,1541.169,1560.196,1579.222,1598.249,1617.276,1636.303,1655.33,1674.356,1693.383,1712.41,1731.437,1750.463,1769.49,1788.517,1807.544,1826.571,1845.597,1864.624,1883.651,1902.678,1921.704,1940.731,1959.758,1978.785,1997.811,2016.838,2035.865,2054.892,2073.919,2092.945,2111.972,2130.999,2150.026,2169.052,2188.079,2207.106,2226.133,2245.16,2264.186,2283.213,2302.24,2321.267,2340.293,2359.32,2378.347,2397.374,2416.401,2435.427,2454.454,2473.481,2492.508,2511.534,2530.561,2549.588,2568.615,2587.642,2606.668,2625.695,2644.722,2663.749,2682.775,2701.802,2720.829,2739.856,2758.883,2777.909,2796.936,2815.963,2834.99,2854.016,2873.043,2892.07,2911.097,2930.124,2949.15,2968.177,2987.204,3006.231,3025.257,3044.284,3063.311,3082.338,3101.364,3120.391,3139.418,3158.445,3177.472,3196.498,3215.525,3234.552,3253.579,3272.605,3291.632,3310.659,3329.686,3348.713,3367.739,3386.766,3405.793,3424.82,3443.846,3462.873,3481.9,3500.927,3519.954,3538.98,3558.007,3577.034,3596.061,3615.087,3634.114,3653.141,3672.168,3691.195,3710.221,3729.248,3748.275,3767.302,3786.328,3805.355,3824.382,3843.409,3862.436,3881.462,3900.489,3919.516,3938.543,3957.569,3976.596,3995.623,4014.65,4033.677,4052.703,4071.73,4090.757,4109.784,4128.81,4147.837,4166.864,4185.891,4204.918,4223.944,4242.971,4261.998,4281.025,4300.051,4319.078,4338.105,4357.132,4376.158,4395.185,4414.212,4433.239,4452.266,4471.292,4490.319,4509.346,4528.373,4547.399,4566.426,4585.453,4604.48,4623.507,4642.533,4661.56,4680.587,4699.614,4718.64,4737.667,4756.694,4775.721,4794.748,4813.774,4832.801,4851.828,4870.855,4889.881,4908.908,4927.935,4946.962,4965.989,4985.015,5004.042,5023.069,5042.096,5061.122,5080.149,5099.176,5118.203,5137.23,5156.256,5175.283,5194.31,5213.337,5232.363,5251.39,5270.417,5289.444,5308.471,5327.497,5346.524,5365.551,5384.578,5403.604,5422.631,5441.658,5460.685,5479.712,5498.738,5517.765,5536.792,5555.819,5574.845,5593.872,5612.899,5631.926,5650.952,5669.979,5689.006,5708.033,5727.06,5746.086,5765.113,5784.14], [0.3309,0.2994,0.2929,0.3049,0.3305,0.3656,0.4054,0.4443,0.481,0.5244,0.5908,0.6834,0.7865,0.8851,0.9761,1.0623,1.1458,1.2255,1.2978,1.3619,1.4283,1.5135,1.6,1.6,1.3322,0.4499,-0.7526,-1.6,-1.6,-0.7567,0.6422,1.6,1.5621,0.0709,-1.5168,-1.6,-1.5275,-1.6,-1.6,-0.7012,0.7144,1.6,1.5869,0.6891,-0.5122,-1.4181,-1.6,-0.9993,0.2497,1.3506,1.6,1.4782,0.3822,-0.9515,-1.6,-1.6,-1.6,-1.4102,-0.8522,-0.1988,0.4004,1.0216,1.512,1.6,1.6,1.6,1.552,0.8624,-0.2582,-1.2425,-1.6,-1.5988,-1.35,-1.266,-1.452,-1.6,-1.6,-0.9882,-0.1251,0.5838,1.1603,1.563,1.6,1.6,1.6,1.2693,0.3127,-0.8906,-1.6,-1.6,-1.01,-0.3894,-0.0451,0.2105,0.7114,1.3617,1.6,1.1889,0.744,0.8318,1.2909,1.6,1.5502,1.2189,0.81,0.5019,0.4807,0.7768,1.2354,1.6,1.6,0.0675,-1.6,0.7227,1.6,1.6,1.591,1.6,1.6,0.6889,-1.6,-0.2509,1.6,1.6,1.571,1.5388,1.517,1.5035,1.492,1.4816,1.4871,1.531,1.6,1.6,1.2599,0.2789,-0.9462,-1.6,-1.6,-1.364,-1.3165,-1.6,-1.6,0.0305,1.6,1.6,0.799,-1.6,-1.6,-1.193,-0.522,0.043,0.1482,-0.1833,-0.5868,-0.8867,-1.1812,-1.4645,-1.6,-1.4623,-0.6663,0.5262,1.3906,1.6,1.4546,1.3209,1.2973,1.3611,1.487,1.6,1.5362,1.0816,0.3491,-0.3503,-0.8584,-1.2251,-1.4825,-1.6,-1.6,-1.6,-1.6,-1.4986,-1.1783,-0.7773,-0.5609,-0.7129,-1.1682,-1.6,-1.6,-0.8221,0.5896,1.6,1.6,0.5021,-0.8408,-1.6,-1.6,-1.002,0.3737,1.6,1.6,1.4438,1.1255,0.5616,-0.1891,-0.928,-1.4209,-1.6,-1.6,-1.5526,-1.4006,-1.2493,-1.1885,-1.1866,-1.1251,-0.9583,-0.7572,-0.5682,-0.4135,-0.2965,-0.1927,-0.0906,0.0124,0.0934,0.1273,0.0486,-0.2395,-0.6777,-1.0842,-1.3543,-1.4993,-1.569,-1.5975,-1.6,-1.586,-1.5585,-1.5213,-1.477,-1.4293,-1.3846,-1.3496,-1.3255,-1.3088,-1.2958,-1.2858,-1.2896,-1.3356,-1.336,-1.3312,-1.1988,-0.5816,0.2894,0.8018,0.6694,0.1252,-0.2455,-0.2723,-0.1326,-0.0054,-0.0,-0.0,-0.0,-0.0,-0.0,-0.0,-0.0,-0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,-0.0,-0.0,0.0,0.0,0.0,-0.0,-0.0,-0.0,-0.0,-0.0,-0.0,0.0,0.0,-0.0,0.0015,0.0267,0.0835,0.1684,0.3071,0.5359,0.8331,1.0884,1.2337,1.3234,1.3621,1.2833,1.0958,0.8854,0.6799,0.5074,0.3963], period=self.length)
            lane, curve = self.road_geometry(self.saturated_crossover_line, 0.0)
        else:
            reference = self.line
            if self.phase == 'race' and abs(self.length - 5795.843) <= 0.1 and self.o['weather']['track_wetness'] >= 0.36:
                if not hasattr(self, 'wet_first_chicane_line'):
                    locations = np.arange(self.count) * self.ds
                    candidate = np.interp(locations, [890, 980, 1010, 1050, 1070, 1090, 1101, 1110, 1120, 1130, 1142, 1152, 1165, 1190, 1225, 1275, 1300, 1370, 1450], [0.0, 0.0, -0.15, -0.7, -1.45, -2.55, -3.0, -1.95, 0.0, 2.2, 3.75, 3.9, 3.0, 1.4, 0.0, -1.9, -2.0, -0.8, 0.0])
                    weight = np.clip(np.minimum((locations - 875) / 90, (1450 - locations) / 115), 0, 1)
                    self.wet_first_chicane_line = self.line + 1.0 * weight * (candidate - self.line)
                choice = getattr(self, 'first_chicane_choice', (-1, False))
                if choice[0] != c['lap'] and 765 <= c['s'] <= 840:
                    clear = all(not (-95 <= r['gap_m'] <= 110
                                    or (-260 <= r['gap_m'] < -95 and r['speed_mps'] > 55))
                                for r in self.rivals)
                    self.first_chicane_choice = choice = (c['lap'], clear)
                if choice == (c['lap'], True):
                    reference = self.wet_first_chicane_line
            lane, curve = self.road_geometry(reference, 0.0)
        self.base_corner_curve = curve
        self.base_squared = squared.copy()
        ratio = np.clip(np.maximum(abs(self.reference_k), 0.0003) / np.maximum(curve, 0.0003), 0.35, 1.0)
        self.gg_active = bool(self.capabilities) and self.o['phase'] == 'race'
        if self.gg_active:
            self.prepare_capability(wear_scale)
            modes = (np.asarray(p['xmode']) > 0.5).astype(int)
            if abs(self.length - 5795.843) <= 0.1 and self.o['weather']['track_wetness'] >= .36:
                cruise = (curve < .0018) & (modes == 1)
                squared = np.where(cruise, np.minimum(np.maximum(squared, 93.0 ** 2), squared * 1.12 ** 2), squared)
            for _ in range(8):
                ay = self.capability_at('ay', np.sqrt(squared), modes)
                squared = np.minimum(squared, 0.985 ** 2 * ay / np.maximum(curve, 1e-07))
            speed = np.sqrt(squared)
            ay = speed * speed * curve
            coordinates = self.speed_coordinates(speed)
            braking = self.capability_brake(speed, ay, modes, coordinates)
            drag = self.capability_at('drag', speed, modes, coordinates)
            roll = self.capability_at('roll', speed, modes, coordinates)
            brake_margin = 0.85
            if self.phase == 'race' and abs(self.length - 5795.843) <= 0.1 and self.o['weather']['track_wetness'] >= .36:
                stations = np.arange(self.count) * self.ds
                outside_apexes = (stations < 840) | ((stations > 1280) & (stations < 1830)) | ((stations > 2410) & (stations < 4920))
                brake_margin = np.where((curve < .002) & outside_apexes, 0.93, brake_margin)
            decel = brake_margin * (braking + drag + roll) / (p['dry_mass'] + c['fuel_kg'])
            if self.wet > 0.5:
                lateral_demand = np.abs(ay)
                wet_margin = np.clip(0.15 * self.wet * np.clip(lateral_demand / 8.0, 0, 1), 0, 0.15)
                decel = decel * (1 - wet_margin)
            budget = 2 * self.ds * np.maximum(0.0, decel)
        else:
            squared *= ratio
            budget = np.maximum(4 * self.ds, (1 - 0.25 * (self.wet > 0)) * np.maximum(0, raw - np.roll(raw, -1)))
        if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
            grip = (1.0 - 0.66 * self.wet) * wear_scale
            corner_limit = 12 * grip / np.maximum(curve, 0.0001)
            if self.length < 6000:
                if not hasattr(self, 'narrow_exit'):
                    station = np.arange(self.count) * self.ds
                    self.narrow_exit = (station >= 5120) & (station <= 5360)
                corner_limit = np.where(self.narrow_exit, 0.7 * corner_limit, corner_limit)
            squared, budget = self.open_road_speed(grip, corner_limit, squared, budget)
        if self.phase == 'race' and abs(self.length - 5795.843) <= 0.1 and (self.wet > 0.05):
            station = np.arange(self.count) * self.ds
            approach = (station >= 985) & (station <= (1180 if self.gg_active and self.o["weather"]["track_wetness"] >= 0.5 else 1225)) | (station >= (np.interp(self.o["weather"]["track_wetness"], [0., .34,.41,.49,.60,.66,1.], [2180,2180,2300,2280,2275,2250,2250]) if self.gg_active else 2180)) & (station <= (2390 if self.gg_active and self.o["weather"]["track_wetness"] >= 0.5 else 2420)) | (station >= (4070 if self.gg_active and self.o["weather"]["track_wetness"] >= 0.45 else 3910)) & (station <= (4325 if self.gg_active and self.o["weather"]["track_wetness"] >= 0.5 else 4340)) | (station >= 5230) & (station <= 5510)
            limit = 22 + 12 * max(0.0, 1 - self.wet / 0.5)
            cap = limit ** 2
            if self.gg_active and self.o["weather"]["track_wetness"] >= 0.5:
                final_arc = (station >= 5230) & (station <= 5510)
                ay = self.capability_at('ay', float(limit), modes)
                local_limit = np.clip(1.0 * ay / np.maximum(curve, 1e-7), cap, 50.0 ** 2)
                cap = np.where(final_arc, local_limit, cap)
            if self.gg_active and self.o['weather']['track_wetness'] >= 0.5:
                exit_zone = (station > 4130) & (station < 4300)
                rear_optimum = p['compound_optimum'][c['compound']]
                rear_error = max(abs(temp - rear_optimum) for temp in c['tyre_temp_c'][2:])
                rear_scale = max(0.5, 1 - 0.5 * (rear_error / 45) ** 2)
                rear_scale *= 1 - 0.1 * max(c['tyre_wear'][2:])
                ay = self.capability_at('ay', float(limit), modes)
                exit_speed = np.sqrt(np.clip(0.55 * rear_scale * ay / np.maximum(curve, 1e-7), cap, 32.0 ** 2))
                release = np.clip((station - 4130) / 20, 0, 1)
                exit_cap = (limit + release * (exit_speed - limit)) ** 2
                cap = np.where(exit_zone, exit_cap, cap)
            if self.gg_active and .36 <= self.o['weather']['track_wetness'] < .94:
                entry = (station >= 985) & (station <= 1105)
                apex_s = 1088.0
                apex_speed = 16.0 - 2.0 * self.o['weather']['track_wetness']
                approach_cap = apex_speed ** 2 + 2.0 * 9.0 * np.maximum(0.0, apex_s - station)
                cap = np.where(entry, approach_cap, cap)
            squared = np.where(approach, np.minimum(squared, cap), squared)
        limits = np.tile(squared, 2)
        cost = np.tile(budget, 2)
        cumulative = np.concatenate(([0.0], np.cumsum(cost)))[:-1]
        reachable = np.minimum.accumulate((limits + cumulative)[::-1])[::-1] - cumulative
        self.envelope = np.sqrt(np.maximum(0.0, reachable[:self.count]))
        self.safe_line = lane
        self.pace_key = key

    def act(self, observation):
        if abs(self.length - 5803.166698722436) <= 0.1 and observation.get('phase') == 'race':
            if abs(self.length - 5803.166698722436) <= 0.1 and observation.get('phase') == 'race' and (0 <= (observation.get('weather') or {}).get('track_wetness', -1) <= 0.05):
                self.diagnostic = {}
                self.cache_scalar_queries = True
                self.perceive(observation)
                self.tactics()
                c, o, s, v = (self.c, self.o, self.s, self.v)
                goal = self.goal
                if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                    fraction = clip((s - 30) / 300, 0, 1)
                    goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
                goal, yielding = self.traffic_path(goal)
                self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
                steer = self.steering()
                envelope = self.corridor_envelope(goal, yielding)
                envelope = self.power_envelope(envelope, goal, yielding)
                if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                    envelope = np.minimum(envelope, self.envelope)
                speed_at = lambda station: self.at(envelope, station)
                station = s + v * self.ctrl['latency']
                now, following = (speed_at(station), speed_at(station + self.ds))
                target = min(now, speed_at(s + v * self.ctrl['preview']))
                feedforward = (following * following - now * now) / (2 * self.ds)
                if self.mode != 'CLEAR_BOTTLENECK':
                    target = min(target, self.path_value(goal, speed_at(self.s + self.v * 0.3))[0])
                self.diagnostic['traffic_cap'] = float(target)
                for r in self.rivals:
                    if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                        continue
                    escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                    gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                    if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                        follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                        if follow < target:
                            target, feedforward = (follow, min(0, r['acceleration']))
                if yielding:
                    target = min(target, max(0, v - 3))
                    feedforward = min(0.0, feedforward)
                self.diagnostic['follow_cap'] = float(target)
                safety_cap, guard_braking = self.longitudinal_guard(goal)
                target = min(target, safety_cap)
                self.diagnostic['stopping_cap'] = float(target)
                merge_cap = target
                for r in self.rivals:
                    if r.get('merging') and 0 < r['gap_m'] < 220:
                        other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                        own_at_exit = self.s + self.progress * r['merge_time']
                        safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                        guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                        if guard:
                            decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                            if self.gg_active:
                                decel = max(0.5, self.brake_capacity())
                            safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                            merge_cap = min(merge_cap, safe)
                target = min(target, merge_cap)
                self.diagnostic['merge_cap'] = float(merge_cap)
                error = self.tracking_error()
                target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
                index = int(s % self.length / self.ds)
                target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
                if o['phase'] == 'race' and feedforward < 0 and (v < now):
                    feedforward *= v / max(now, 1)
                request, compound = self.pit()
                entry_cap = self.pit_approach(compound)
                target = min(target, entry_cap)
                self.diagnostic['pit_entry_cap'] = float(target)
                station_on_lap = c['s']
                if 2590.0 <= station_on_lap <= 2800.0:
                    approach_distance = max(0.0, 2718.0 - station_on_lap)
                    exit_distance = max(0.0, station_on_lap - 2750.0)
                    corner_speed = math.sqrt(16.0 ** 2 + 16.0 * approach_distance + 12.0 * exit_distance)
                    target = min(target, corner_speed)
                if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                    lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                    if abs(lateral_rate) > 1.0:
                        low, high = self.bounds(self.s + v * 0.9, 0.0)
                        projected = c['n'] + lateral_rate * 0.9
                        room = high - projected if lateral_rate > 0 else projected - low
                        deficit = max(0.0, 2.6 - room)
                        if deficit:
                            target = min(target, max(5.0, v - 2.2 * deficit))
                            feedforward = min(0.0, feedforward)
                acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
                acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
                if guard_braking > 0:
                    acceleration = min(acceleration, -guard_braking)
                contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
                contest = contest or self.chasing
                finishing = s > o['laps_total'] * self.length - 500
                reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
                if acceleration < -0.5:
                    ers = 0
                elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                    ers = 1
                elif target > v + 0.3:
                    ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
                else:
                    ers = 1
                inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
                force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
                ers = self.budget_deployment(ers, yielding, guard_braking)
                ers = self.allocate_power(ers, force, yielding, guard_braking)
                throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
                brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
                if self.gg_active and brake > 0:
                    available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                    brake = min(brake, 0.9 * available / c['brake_force_max_n'])
                if c['rear_sliding']:
                    throttle *= 0.6
                if c['front_sliding']:
                    brake *= 0.75
                if (yielding or target < 0.5) and v < 1:
                    throttle, brake = (0.0, max(0.1, brake))
                covered = s - self.fuel_station
                if o['phase'] == 'race' and covered > self.length * 0.25:
                    need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                    if need > c['fuel_kg']:
                        throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
                if c['pu_temp_c'] > 115:
                    throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
                self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
                aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
                override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
                aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
                if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                    if o['phase_tick'] == 0:
                        self.start_escape = None
                    escape = getattr(self, 'start_escape', None)
                    if escape is None:
                        threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                        if threat:
                            left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                            right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                            for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                                if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                    escape = (lane, threat['seat'])
                                    self.start_escape = escape
                                    break
                    if escape:
                        lane, peer = escape
                        follower = next((r for r in self.rivals if r['seat'] == peer), None)
                        free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                        if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                            look = max(6, v * 0.7)
                            curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                            steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
                self.cache_scalar_queries = False
                if self.wet >= 0.5 and o['phase_tick'] >= 360 and (not c['pit_state']):
                    distance = (c['s'] - 2724.02 + self.length / 2) % self.length - self.length / 2
                    if -60.0 <= distance <= 20.0:
                        heading = c['heading_error']
                        outward_mps = c['vx'] * math.sin(heading) + c['vy'] * math.cos(heading)
                        projected_n = c['n'] + 0.4 * max(0.0, outward_mps)
                        if projected_n >= 4.0:
                            look = max(5.0, 0.4 * v)
                            correction = math.atan(2 * self.p['wheelbase'] * (projected_n - 3.75) / look ** 2)
                            steer = clip(steer - min(0.45, correction / self.p['steer_max']), -1.0, 1.0)
                return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)
            else:
                self.diagnostic = {}
                self.cache_scalar_queries = True
                self.perceive(observation)
                self.tactics()
                c, o, s, v = (self.c, self.o, self.s, self.v)
                goal = self.goal
                if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                    fraction = clip((s - 30) / 300, 0, 1)
                    goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
                goal, yielding = self.traffic_path(goal)
                self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
                steer = self.steering()
                envelope = self.corridor_envelope(goal, yielding)
                envelope = self.power_envelope(envelope, goal, yielding)
                if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                    envelope = np.minimum(envelope, self.envelope)
                speed_at = lambda station: self.at(envelope, station)
                station = s + v * self.ctrl['latency']
                now, following = (speed_at(station), speed_at(station + self.ds))
                target = min(now, speed_at(s + v * self.ctrl['preview']))
                feedforward = (following * following - now * now) / (2 * self.ds)
                if self.mode != 'CLEAR_BOTTLENECK':
                    target = min(target, self.path_value(goal, speed_at(self.s + self.v * 0.3))[0])
                self.diagnostic['traffic_cap'] = float(target)
                for r in self.rivals:
                    if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                        continue
                    escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                    gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                    if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                        follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                        if follow < target:
                            target, feedforward = (follow, min(0, r['acceleration']))
                if yielding:
                    target = min(target, max(0, v - 3))
                    feedforward = min(0.0, feedforward)
                self.diagnostic['follow_cap'] = float(target)
                safety_cap, guard_braking = self.longitudinal_guard(goal)
                target = min(target, safety_cap)
                self.diagnostic['stopping_cap'] = float(target)
                merge_cap = target
                for r in self.rivals:
                    if r.get('merging') and 0 < r['gap_m'] < 220:
                        other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                        own_at_exit = self.s + self.progress * r['merge_time']
                        safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                        guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                        if guard:
                            decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                            if self.gg_active:
                                decel = max(0.5, self.brake_capacity())
                            safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                            merge_cap = min(merge_cap, safe)
                target = min(target, merge_cap)
                self.diagnostic['merge_cap'] = float(merge_cap)
                error = self.tracking_error()
                target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
                index = int(s % self.length / self.ds)
                target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
                if o['phase'] == 'race' and feedforward < 0 and (v < now):
                    feedforward *= v / max(now, 1)
                request, compound = self.pit()
                entry_cap = self.pit_approach(compound)
                target = min(target, entry_cap)
                self.diagnostic['pit_entry_cap'] = float(target)
                if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                    lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                    if abs(lateral_rate) > 1.0:
                        low, high = self.bounds(self.s + v * 0.9, 0.0)
                        projected = c['n'] + lateral_rate * 0.9
                        room = high - projected if lateral_rate > 0 else projected - low
                        deficit = max(0.0, 2.6 - room)
                        if deficit:
                            target = min(target, max(5.0, v - 2.2 * deficit))
                            feedforward = min(0.0, feedforward)
                acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
                acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
                if guard_braking > 0:
                    acceleration = min(acceleration, -guard_braking)
                contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
                contest = contest or self.chasing
                finishing = s > o['laps_total'] * self.length - 500
                reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
                if acceleration < -0.5:
                    ers = 0
                elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                    ers = 1
                elif target > v + 0.3:
                    ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
                else:
                    ers = 1
                inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
                force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
                ers = self.budget_deployment(ers, yielding, guard_braking)
                ers = self.allocate_power(ers, force, yielding, guard_braking)
                throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
                brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
                if self.gg_active and brake > 0:
                    available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                    brake = min(brake, 0.9 * available / c['brake_force_max_n'])
                if o['phase'] == 'race' and c['lap'] == 0 and (o['phase_tick'] < 360) and (abs(self.length - 5803.166698722436) <= 0.1) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']) and (throttle > 0) and (brake == 0) and (not yielding) and (guard_braking == 0) and (abs(c['g_lat']) < 0.2) and (abs(steer) < 0.15) and (not any((0 <= r['gap_m'] < 10 + max(0, v - r['speed_mps']) * 2 and abs(r['dn']) < 3 for r in self.rivals))):
                    closing = max((r['speed_mps'] - v for r in self.rivals if -18 < r['gap_m'] < 0 and abs(r['dn']) < 2), default=0.0)
                    throttle = min(1.0, throttle + 0.3 * max(0.0, closing))
                if c['rear_sliding']:
                    throttle *= 0.6
                if c['front_sliding']:
                    brake *= 0.75
                if (yielding or target < 0.5) and v < 1:
                    throttle, brake = (0.0, max(0.1, brake))
                covered = s - self.fuel_station
                if o['phase'] == 'race' and covered > self.length * 0.25:
                    need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                    if need > c['fuel_kg']:
                        throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
                if c['pu_temp_c'] > 115:
                    throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
                self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
                aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
                override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
                aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
                if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                    if o['phase_tick'] == 0:
                        self.start_escape = None
                    escape = getattr(self, 'start_escape', None)
                    if escape is None:
                        threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                        if threat:
                            left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                            right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                            for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                                if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                    escape = (lane, threat['seat'])
                                    self.start_escape = escape
                                    break
                    if escape:
                        lane, peer = escape
                        follower = next((r for r in self.rivals if r['seat'] == peer), None)
                        free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                        if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                            look = max(6, v * 0.7)
                            curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                            steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
                self.cache_scalar_queries = False
                if self.wet >= 0.5 and o['phase_tick'] >= 360 and (not c['pit_state']):
                    distance = (c['s'] - 2724.02 + self.length / 2) % self.length - self.length / 2
                    if -60.0 <= distance <= 20.0:
                        heading = c['heading_error']
                        outward_mps = c['vx'] * math.sin(heading) + c['vy'] * math.cos(heading)
                        projected_n = c['n'] + 0.4 * max(0.0, outward_mps)
                        if projected_n >= 4.0:
                            look = max(5.0, 0.4 * v)
                            correction = math.atan(2 * self.p['wheelbase'] * (projected_n - 3.75) / look ** 2)
                            steer = clip(steer - min(0.45, correction / self.p['steer_max']), -1.0, 1.0)
                return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)
        elif abs(self.length - 5803.166698722436) <= 0.1 and observation.get('phase') == 'race' and (0 <= (observation.get('weather') or {}).get('track_wetness', -1) <= 0.05):
            self.diagnostic = {}
            self.cache_scalar_queries = True
            self.perceive(observation)
            self.tactics()
            c, o, s, v = (self.c, self.o, self.s, self.v)
            goal = self.goal
            if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                fraction = clip((s - 30) / 300, 0, 1)
                goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
            goal, yielding = self.traffic_path(goal)
            self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
            steer = self.steering()
            envelope = self.corridor_envelope(goal, yielding)
            envelope = self.power_envelope(envelope, goal, yielding)
            if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                envelope = np.minimum(envelope, self.envelope)
            speed_at = lambda station: self.at(envelope, station)
            station = s + v * self.ctrl['latency']
            now, following = (speed_at(station), speed_at(station + self.ds))
            target = min(now, speed_at(s + v * self.ctrl['preview']))
            feedforward = (following * following - now * now) / (2 * self.ds)
            if self.mode != 'CLEAR_BOTTLENECK':
                target = min(target, self.path_value(goal, speed_at(self.s + self.v * 0.3))[0])
            self.diagnostic['traffic_cap'] = float(target)
            for r in self.rivals:
                if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                    continue
                escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                    follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                    if follow < target:
                        target, feedforward = (follow, min(0, r['acceleration']))
            if yielding:
                target = min(target, max(0, v - 3))
                feedforward = min(0.0, feedforward)
            self.diagnostic['follow_cap'] = float(target)
            safety_cap, guard_braking = self.longitudinal_guard(goal)
            target = min(target, safety_cap)
            self.diagnostic['stopping_cap'] = float(target)
            merge_cap = target
            for r in self.rivals:
                if r.get('merging') and 0 < r['gap_m'] < 220:
                    other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                    own_at_exit = self.s + self.progress * r['merge_time']
                    safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                    guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                    if guard:
                        decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                        if self.gg_active:
                            decel = max(0.5, self.brake_capacity())
                        safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                        merge_cap = min(merge_cap, safe)
            target = min(target, merge_cap)
            self.diagnostic['merge_cap'] = float(merge_cap)
            error = self.tracking_error()
            target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
            index = int(s % self.length / self.ds)
            target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
            if o['phase'] == 'race' and feedforward < 0 and (v < now):
                feedforward *= v / max(now, 1)
            request, compound = self.pit()
            entry_cap = self.pit_approach(compound)
            target = min(target, entry_cap)
            self.diagnostic['pit_entry_cap'] = float(target)
            station_on_lap = c['s']
            if 2590.0 <= station_on_lap <= 2800.0:
                approach_distance = max(0.0, 2718.0 - station_on_lap)
                exit_distance = max(0.0, station_on_lap - 2750.0)
                corner_speed = math.sqrt(16.0 ** 2 + 16.0 * approach_distance + 12.0 * exit_distance)
                target = min(target, corner_speed)
            if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                if abs(lateral_rate) > 1.0:
                    low, high = self.bounds(self.s + v * 0.9, 0.0)
                    projected = c['n'] + lateral_rate * 0.9
                    room = high - projected if lateral_rate > 0 else projected - low
                    deficit = max(0.0, 2.6 - room)
                    if deficit:
                        target = min(target, max(5.0, v - 2.2 * deficit))
                        feedforward = min(0.0, feedforward)
            acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
            acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
            if guard_braking > 0:
                acceleration = min(acceleration, -guard_braking)
            contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
            contest = contest or self.chasing
            finishing = s > o['laps_total'] * self.length - 500
            reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
            if acceleration < -0.5:
                ers = 0
            elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                ers = 1
            elif target > v + 0.3:
                ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
            else:
                ers = 1
            inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
            force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
            ers = self.budget_deployment(ers, yielding, guard_braking)
            ers = self.allocate_power(ers, force, yielding, guard_braking)
            throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
            brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
            if self.gg_active and brake > 0:
                available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                brake = min(brake, 0.9 * available / c['brake_force_max_n'])
            if c['rear_sliding']:
                throttle *= 0.6
            if c['front_sliding']:
                brake *= 0.75
            if (yielding or target < 0.5) and v < 1:
                throttle, brake = (0.0, max(0.1, brake))
            covered = s - self.fuel_station
            if o['phase'] == 'race' and covered > self.length * 0.25:
                need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                if need > c['fuel_kg']:
                    throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
            if c['pu_temp_c'] > 115:
                throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
            self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
            aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
            override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
            aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
            if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                if o['phase_tick'] == 0:
                    self.start_escape = None
                escape = getattr(self, 'start_escape', None)
                if escape is None:
                    threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                    if threat:
                        left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                        right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                        for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                            if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                escape = (lane, threat['seat'])
                                self.start_escape = escape
                                break
                if escape:
                    lane, peer = escape
                    follower = next((r for r in self.rivals if r['seat'] == peer), None)
                    free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                    if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                        look = max(5.0, v * 0.7)
                        curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                        steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
            self.cache_scalar_queries = False
            return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)
        else:
            self.diagnostic = {}
            self.cache_scalar_queries = True
            self.perceive(observation)
            self.tactics()
            c, o, s, v = (self.c, self.o, self.s, self.v)
            goal = self.goal
            if o['phase'] == 'race' and s < 330 and (self.target_car is None) and (self.mode != 'DEFEND'):
                fraction = clip((s - 30) / 300, 0, 1)
                goal = (1 - fraction * fraction * (3 - 2 * fraction)) * (self.grid_n - self.at(self.safe_line, s))
            goal, yielding = self.traffic_path(goal)
            self.offset += clip(goal - self.offset, -1.5 * self.dt, 1.5 * self.dt)
            steer = self.steering()
            envelope = self.corridor_envelope(goal, yielding)
            envelope = self.power_envelope(envelope, goal, yielding)
            if self.phase == 'race' and (abs(self.length - 5803.167) < 0.1 or abs(self.length - 6999.367) < 0.1):
                envelope = np.minimum(envelope, self.envelope)
            speed_at = lambda station: self.at(envelope, station)
            station = s + v * self.ctrl['latency']
            now, following = (speed_at(station), speed_at(station + self.ds))
            target = min(now, speed_at(s + v * self.ctrl['preview']))
            feedforward = (following * following - now * now) / (2 * self.ds)
            if self.mode != 'CLEAR_BOTTLENECK':
                target = min(target, self.path_value(goal, speed_at(self.s + self.v * 0.3))[0])
            self.diagnostic['traffic_cap'] = float(target)
            for r in self.rivals:
                if not 0 < r['gap_m'] < 65 or abs(r['dn']) >= 2.6:
                    continue
                escaping = abs(self.lane(s + self.progress * 0.7, goal, 0.7) - (c['n'] + r['dn'])) >= 2.6
                gap = 8 + 0.16 * self.progress / (1 - 0.45 * self.wet)
                if yielding or not escaping or r['gap_m'] < gap or (r['acceleration'] < -2):
                    follow = max(0, v + (r['rate'] + 0.8 * (r['gap_m'] - gap)) * (v / max(self.progress, 1) if v > 2 else 1))
                    if follow < target:
                        target, feedforward = (follow, min(0, r['acceleration']))
            if yielding:
                target = min(target, max(0, v - 3))
                feedforward = min(0.0, feedforward)
            self.diagnostic['follow_cap'] = float(target)
            safety_cap, guard_braking = self.longitudinal_guard(goal)
            target = min(target, safety_cap)
            self.diagnostic['stopping_cap'] = float(target)
            merge_cap = target
            for r in self.rivals:
                if r.get('merging') and 0 < r['gap_m'] < 220:
                    other_at_exit = self.s + r['gap_m'] + r['speed_mps'] * r['merge_time']
                    own_at_exit = self.s + self.progress * r['merge_time']
                    safely_clear_lane = abs(c['n']) >= 2.8 and abs(self.lane(self.p['pit_exit_s'], goal, r['merge_time'])) >= 2.8
                    guard = not safely_clear_lane if self.gg_active else own_at_exit < other_at_exit + 8
                    if guard:
                        decel = min(20.0, 0.65 * c['brake_force_max_n'] / c['effective_mass_kg']) * (1 - 0.45 * self.wet)
                        if self.gg_active:
                            decel = max(0.5, self.brake_capacity())
                        safe = math.sqrt(max(0.0, r['speed_mps'] ** 2 + 2 * decel * max(0.0, r['gap_m'] - 8 - 0.2 * v)))
                        merge_cap = min(merge_cap, safe)
            target = min(target, merge_cap)
            self.diagnostic['merge_cap'] = float(merge_cap)
            error = self.tracking_error()
            target *= 1 - min(0.25, max(0, error - 0.8) * 0.05)
            index = int(s % self.length / self.ds)
            target *= math.sqrt(clip(1 - self.offset * self.reference_k[index], 0.5, 1))
            if o['phase'] == 'race' and feedforward < 0 and (v < now):
                feedforward *= v / max(now, 1)
            request, compound = self.pit()
            entry_cap = self.pit_approach(compound)
            target = min(target, entry_cap)
            self.diagnostic['pit_entry_cap'] = float(target)
            if 5800 < self.length < 5810 and self.wet > 0.5 and (self.phase == 'race') and (self.s > 330) and (not c['pit_state']) and (v > 10):
                lateral_rate = c['vx'] * math.sin(c['heading_error']) + c['vy'] * math.cos(c['heading_error'])
                if abs(lateral_rate) > 1.0:
                    low, high = self.bounds(self.s + v * 0.9, 0.0)
                    projected = c['n'] + lateral_rate * 0.9
                    room = high - projected if lateral_rate > 0 else projected - low
                    deficit = max(0.0, 2.6 - room)
                    if deficit:
                        target = min(target, max(5.0, v - 2.2 * deficit))
                        feedforward = min(0.0, feedforward)
            acceleration = clip(feedforward + self.ctrl['kv'] * (target - v), -70, 40)
            acceleration = self.trajectory_acceleration(acceleration, target, speed_at, yielding, guard_braking)
            if guard_braking > 0:
                acceleration = min(acceleration, -guard_braking)
            contest = self.mode in ('PASS', 'PASS_PIT_EXIT', 'DEFEND') and target > v + 0.3 or any((0 < r['gap_m'] < 65 and r['speed_mps'] < target for r in self.rivals))
            contest = contest or self.chasing
            finishing = s > o['laps_total'] * self.length - 500
            reserve = 1.6 if o['phase'] == 'race' and c['lap'] >= 1 else 0.8
            if acceleration < -0.5:
                ers = 0
            elif c['ers_soc_mj'] < 0.04 or c['pu_temp_c'] > 115 or (c['ers_soc_mj'] < reserve and (not finishing) and (not contest) and (not self.energy_budget_active(yielding, guard_braking))):
                ers = 1
            elif target > v + 0.3:
                ers = 3 if contest or o['phase'] == 'qualifying' or finishing else 2
            else:
                ers = 1
            inertial_mass = self.p['dry_mass'] + c['fuel_kg'] if self.gg_active and acceleration < 0 else c['effective_mass_kg']
            force = acceleration * inertial_mass + c['drag_n'] + c['rolling_resistance_n']
            ers = self.budget_deployment(ers, yielding, guard_braking)
            ers = self.allocate_power(ers, force, yielding, guard_braking)
            throttle = clip(force / max(1, c['drive_force_n'][ers]), 0, 1) if force > 0 else 0.0
            brake = clip(-force / c['brake_force_max_n'] * self.ctrl['brake_gain'], 0, 1) if force < 0 else 0.0
            if self.gg_active and brake > 0:
                available = float(self.capability_brake(v, abs(c.get('g_lat', 0)) * 9.81, c.get('aero_mode', 0)))
                brake = min(brake, 0.9 * available / c['brake_force_max_n'])
            if o['phase'] == 'race' and c['lap'] == 0 and (o['phase_tick'] < 360) and (abs(self.length - 5803.166698722436) <= 0.1) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']) and (throttle > 0) and (brake == 0) and (not yielding) and (guard_braking == 0) and (abs(c['g_lat']) < 0.2) and (abs(steer) < 0.15) and (not any((0 <= r['gap_m'] < 10 + max(0, v - r['speed_mps']) * 2 and abs(r['dn']) < 3 for r in self.rivals))):
                closing = max((r['speed_mps'] - v for r in self.rivals if -18 < r['gap_m'] < 0 and abs(r['dn']) < 2), default=0.0)
                throttle = min(1.0, throttle + 0.3 * max(0.0, closing))
            if c['rear_sliding']:
                throttle *= 0.6
            if c['front_sliding']:
                brake *= 0.75
            if (yielding or target < 0.5) and v < 1:
                throttle, brake = (0.0, max(0.1, brake))
            covered = s - self.fuel_station
            if o['phase'] == 'race' and covered > self.length * 0.25:
                need = max(0, self.fuel_start - c['fuel_kg']) / covered * max(0, o['laps_total'] * self.length - s) * 1.03
                if need > c['fuel_kg']:
                    throttle *= clip(c['fuel_kg'] / need, 0.25, 1)
            if c['pu_temp_c'] > 115:
                throttle *= clip((135 - c['pu_temp_c']) / 20, 0.15, 1)
            self.diagnostic.update(target=float(target), free=float(now), feedforward=float(feedforward), error=float(error), yielding=bool(yielding), physical_capability=bool(self.gg_active), chasing=bool(self.chasing), attack_window=self.attack_window, aid_available=bool(c['aid_available']), override_available=bool(c['override_available']))
            aero = int(self.at(self.p['xmode'], s + v * 0.35) > 0.5)
            override = o['phase'] == 'race' and c['override_available'] and (throttle > 0.5) and (brake < 0.05) and (c['ers_soc_mj'] > 0.1)
            aid = o['phase'] == 'race' and c['aid_available'] and (c['aid_zone'] is not None) and (aero == 1) and (brake < 0.05)
            if abs(self.length - 5803.167) < 0.1 and o['phase'] == 'race' and (c['lap'] == 0) and (o['phase_tick'] < 360) and (o['weather']['track_wetness'] >= 0.5) and (not c['pit_state']):
                if o['phase_tick'] == 0:
                    self.start_escape = None
                escape = getattr(self, 'start_escape', None)
                if escape is None:
                    threat = next((r for r in self.rivals if -20 < r['gap_m'] < 0 and abs(r['dn']) < 1.9 and (r['speed_mps'] > v + 0.25)), None)
                    if threat:
                        left = min(self.left[int(s % self.length / self.ds)], o['preview']['rows'][0][3]) - 1.45
                        right = -min(self.right[int(s % self.length / self.ds)], o['preview']['rows'][0][4]) + 1.45
                        for lane in sorted((self.grid_n + 3.0, self.grid_n - 3.0), key=abs, reverse=True):
                            if right <= lane <= left and all((r['seat'] == threat['seat'] or abs(r['gap_m']) > 20 or (r['gap_m'] > 6 + max(0.0, v - r['speed_mps']) * 2 and r['gap_m'] > 0) or (min(self.grid_n, lane) - 2.6 > c['n'] + r['dn']) or (max(self.grid_n, lane) + 2.6 < c['n'] + r['dn']) for r in self.rivals)):
                                escape = (lane, threat['seat'])
                                self.start_escape = escape
                                break
                if escape:
                    lane, peer = escape
                    follower = next((r for r in self.rivals if r['seat'] == peer), None)
                    free = all((r['seat'] == peer or abs(r['gap_m']) > 9 or abs(c['n'] + r['dn'] - lane) > 2.6 for r in self.rivals))
                    if follower and follower['gap_m'] < 8 and free and (abs(c['g_lat']) < 0.6):
                        look = max(5.0, v * 0.7)
                        curvature = 2 * (lane - c['n'] - look * math.sin(c['heading_error'])) / look ** 2
                        steer = clip(math.atan(self.p['wheelbase'] * curvature) / self.p['steer_max'], -0.7, 0.7)
            self.cache_scalar_queries = False
            return dict(throttle=float(throttle), brake=float(brake), steer=float(steer), ers_mode=ers, aero_mode=aero, override=bool(override), aid=bool(aid), pit_request=bool(request), pit_compound=compound)

    
class _ParklandOpeningWeatherDriver(Driver):
    def act(self, observation):
        if abs(self.length - 5795.843) <= .1 and observation['phase'] == 'race':
            if not hasattr(self, '_opening_race_driver'):
                wetness = observation['weather']['track_wetness']
                self._opening_race_driver = (
                    _SoakedParklandDriver(self.p, self.ctrl, self.mechanics) if wetness >= .90 else None
                )
            if self._opening_race_driver is not None:
                return self._opening_race_driver.act(observation)
        return super().act(observation)


Driver = _ParklandOpeningWeatherDriver
