"""model.py: reference AGX Formula single-car model (published registry + data-identified mechanics).

One call of `substep` = one physics substep (default 1/120 s = 60 Hz tick / 2 substeps, as published).
The driver action is applied per 60 Hz tick (`tick`), held between 30 Hz decisions by the caller.
Wheel order: 0 LF, 1 RF, 2 LR, 3 RR. Body frame x forward, y left, yaw counter-clockwise.

Every block is tagged: [PUB] published formula/value, [ID] identified from recordings (see NOTES.md),
[ASSUMED] our choice where the docs give a parameter but no equation.
"""
import json, math, os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REG = json.load(open(os.path.join(HERE, '..', 'registry.json')))
G = 9.80665
LAUNCH_PHASE_TICKS = 4 * 60
COMPOUND_ALLOC = {'parkland': {'hard': 'C3', 'medium': 'C4', 'soft': 'C5'},
                  'highland': {'hard': 'C2', 'medium': 'C3', 'soft': 'C4'},
                  'crossover': {'hard': 'C1', 'medium': 'C2', 'soft': 'C3'}}
TAPER_KPH = np.array([0., 290., 337.5, 340., 345., 355., 500.])
TAPER_NORMAL = np.array([350000., 350000., 112500., 100000., 0., 0., 0.])        # mechanics.npz [PUB]
TAPER_OVERRIDE = np.array([350000., 350000., 350000., 300000., 200000., 0., 0.])
ERS_DEPLOY_MIN_KPH = 50.0    # [ID] public ERS power and state of charge during launch
LIFT_RECOVERY_PEDAL_THRESHOLD = 0.02  # [ID] lift harvest applies in all ERS modes

STARTER_DESIGN = {"aero": {"front_wing": 20.0, "rear_wing": 22.0}, "ride_height_mm": {"front": 40.0, "rear": 75.0},
                  "suspension": {"spring_front_n_per_mm": 180.0, "spring_rear_n_per_mm": 150.0, "arb_front": 5,
                                 "arb_rear": 5, "damping": "medium", "camber_front_deg": -2.5, "camber_rear_deg": -1.5,
                                 "toe_front_deg": 0.05, "toe_rear_deg": 0.2},
                  "mass": {"ballast_kg": 40.0, "weight_front_pct": 45.0},
                  "gearbox": {"ratios": [4.1, 2.95, 2.3, 1.9, 1.62, 1.38, 1.18, 1.0], "final_drive": 5.4},
                  "brakes": {"bias_front_pct": 59.0, "duct": 0.6}, "cooling": {"radiator_opening": 0.7},
                  "power_unit": {"fuel_load_kg": 12.0, "ers_harvest_level": 5},
                  "tyres": {"start_compound": "soft", "pressure_front_psi": 29.0, "pressure_rear_psi": 28.0}}

# Per-track air density [ID parkland 1.168 (an_aero2); others UNVERIFIED]: ISA at mean centerline altitude,
# scaled by parkland's fit/ISA ratio (1.168 / 1.1617).
TRACK_MEAN_Z = {'parkland': 187.9, 'highland': 409.0, 'crossover': 45.6}


def rho_for(track_id, air_c=24.0):
    isa = lambda h, t: 101325 * (1 - 2.25577e-5 * h) ** 5.25588 / (287.05 * (t + 273.15))
    return 1.168 / isa(TRACK_MEAN_Z['parkland'], 24.0) * isa(TRACK_MEAN_Z[track_id], air_c)


# Tunable / identified constants (defaults = current best; calibration scripts override them)
DEFAULT_TUNE = dict(
    rho=1.168,                 # [ID] air density at parkland (an_aero2)
    lhv=40.0e6,                # [ID] inferred from steady-throttle public fuel use
    fuel_per_throttle=True,    # fuel flow follows throttle, not the lagged ICE fraction
    mu_scale=1.0,              # global grip scale (calibration knob)
    k_scale=1.0,               # cornering stiffness scale (calibration knob)
    mu_f=1.0, mu_r=1.0, k_f=1.0, k_r=1.0,   # per-axle scales [ID x7c]
    mux=0.9,                   # nominal longitudinal capacity scale on top of mu
    mux_wet_drive=1.17,        # [ID] AGX wet, low lateral load, driven rear tyres
    traffic_aero_scale=0.13,   # [ID] effective wake and tow on public replay frames
    launch_pedal_gain=1.55,    # [ID] torque limit at partial pedal in verified race starts
    wet_launch_capacity_gain=0.55, # [ID] extra wet rear drive capacity at high launch pedal
    brake_regen_force_fraction=0.5, # [ID] effective extra rear brake torque from regenerative braking
    lift_engine_drag_g=0.16,   # [ID] rear driveline drag fitted on dry and wet coast transitions
    comb='lat_priority',       # [ID x7b] lateral force not reduced by Fx; Fx limited by the remaining ellipse
    cut_ramp=False,            # ICE fraction restarts through the turbo lag after a shift cut
    lt_lag=0.05,               # [PUB] chassis.load_transfer_lag_s
    sens_form='linear',        # load sensitivity form
    wet_grip=0.45,             # [ASSUMED] grip x (1 - wet_grip*wetness) (starter driver uses the same factor)
    use_meff=True,             # longitudinal inertia includes rotating parts [ID from obs example]
    shift_up_thr=0.02,         # [ID] an_pt_gear4
    shift_down_rpm=9000.0,     # [ID]
    shift_interval_ticks=15,   # [ID] = pu.shift_min_interval_s 0.25
    rpm_max=15000.0,           # [ID]
    lift_regen=True,
)


KIT_DIR = os.path.join(HERE, '..', '..', 'docs', 'kit_20261113')


def design_limits(track_id):
    """Official per-track limits (kit mapdata design_limits): tyre_allocation, effective pressure floors, camber limits,
    recharge limit. Falls back to the technical-regs table if the kit file is missing."""
    f = os.path.join(KIT_DIR, 'racing-%s.mapdata.json' % track_id)
    if os.path.exists(f):
        return json.load(open(f))['design_limits']
    return dict(tyre_allocation=COMPOUND_ALLOC[track_id], recharge_limit_mj=8.5)


def check_design(design, track_id):
    """Per-track legality checks from the official limits (pressures >= effective floor, camber >= limit, i.e. not more
    negative). Returns a list of violation strings (empty = legal for these checks)."""
    lim = design_limits(track_id); v = []
    pf = lim.get('effective_pressure_floor_psi', lim.get('pressure_floor_psi', {}))
    t = design['tyres']; s = design['suspension']
    if pf and t['pressure_front_psi'] < pf['front']: v.append('pressure_front %.1f < %.1f' % (t['pressure_front_psi'], pf['front']))
    if pf and t['pressure_rear_psi'] < pf['rear']: v.append('pressure_rear %.1f < %.1f' % (t['pressure_rear_psi'], pf['rear']))
    cl = lim.get('camber_limit_deg', {})
    if cl and s['camber_front_deg'] < cl['front']: v.append('camber_front %.2f < %.2f' % (s['camber_front_deg'], cl['front']))
    if cl and s['camber_rear_deg'] < cl['rear']: v.append('camber_rear %.2f < %.2f' % (s['camber_rear_deg'], cl['rear']))
    return v


def eta_ice(rpm):
    return REG['pu.ice_efficiency_peak'] - REG['pu.ice_efficiency_curvature'] * (
        (rpm - REG['pu.ice_efficiency_peak_rpm']) / REG['pu.ice_efficiency_width_rpm']) ** 2


class Car:
    """Constants derived from a full design + track + tune."""

    def __init__(self, design=None, track_id='parkland', tune=None):
        d = design or STARTER_DESIGN
        self.d = d
        self.T = {**DEFAULT_TUNE, 'rho': rho_for(track_id), **(tune or {})}
        if tune and 'mux' in tune and 'mux_wet_drive' not in tune:
            self.T['mux_wet_drive'] = tune['mux']
        R = REG
        self.track_id = track_id
        self.wb = 3.4
        self.tf, self.tr = R['chassis.track_front_m'], R['chassis.track_rear_m']
        self.m_dry = R['mass.base_dry_kg'] + d['mass']['ballast_kg']
        self.wf_dry = d['mass']['weight_front_pct'] / 100.0
        self.ballast = d['mass']['ballast_kg']
        self.gears = np.array(d['gearbox']['ratios']) * d['gearbox']['final_drive']
        self.r_roll = R['tyre.rolling_radius_front_rear_m'][1]   # 0.343 [ID an_gear]
        self.bias = d['brakes']['bias_front_pct'] / 100.0
        self.duct = d['brakes']['duct']
        self.rad = d['cooling']['radiator_opening']
        self.level = d['power_unit']['ers_harvest_level']
        self.p_start = np.array([d['tyres']['pressure_front_psi']] * 2 + [d['tyres']['pressure_rear_psi']] * 2, float)
        s = d['suspension']
        self.k_spring = np.array([s['spring_front_n_per_mm'], s['spring_rear_n_per_mm']]) * 1000.0
        self.k_tyre = np.array([R['chassis.tyre_vertical_stiffness_front_n_per_m'],
                                R['chassis.tyre_vertical_stiffness_rear_n_per_m']])
        self.k_series = 1.0 / (1.0 / self.k_spring + 1.0 / self.k_tyre)          # per corner
        self.zeta = dict(zip(['soft', 'medium', 'stiff'], R['chassis.damping_ratio_soft_medium_stiff']))[s['damping']]
        arb = np.array([s['arb_front'], s['arb_rear']]) * R['chassis.arb_stiffness_per_step_nm_per_deg'] * 180 / math.pi
        tw = np.array([self.tf, self.tr])
        self.k_roll = self.k_spring * tw ** 2 / 2 + arb                            # N m / rad per axle
        self.rc = np.array([R['chassis.roll_centre_front_m'], R['chassis.roll_centre_rear_m']])
        self.camber = np.radians([s['camber_front_deg']] * 2 + [s['camber_rear_deg']] * 2)
        self.toe = np.radians([s['toe_front_deg'], -s['toe_front_deg'], s['toe_rear_deg'], -s['toe_rear_deg']])
        self.rh_static = np.array([d['ride_height_mm']['front'], d['ride_height_mm']['rear']]) / 1000.0
        self.fuel0 = d['power_unit']['fuel_load_kg']
        ax = R['tyre.axle_parameters']
        self.ty = [ax['front'], ax['front'], ax['rear'], ax['rear']]
        self.relax = np.array([t['relax'] for t in self.ty])
        a = REG['aero.front_wing_cza_max'] * (1 - (1 - d['aero']['front_wing'] / R['aero.front_wing_peak_deg']) ** 2)
        b = REG['aero.rear_wing_cza_max'] * (1 - (1 - d['aero']['rear_wing'] / R['aero.rear_wing_peak_deg']) ** 2)
        self.cza_fw, self.cza_rw = a, b
        self.set_compound(d['tyres']['start_compound'])
        self.Iw_over_r2 = R['chassis.wheel_inertia_total_kg_m2'] / self.r_roll ** 2
        self.Ic = R['pu.crank_inertia_kg_m2']

    def set_compound(self, key):
        self.compound_key = key
        self.code = design_limits(self.track_id)['tyre_allocation'][key]   # tyre by C number per track (official kit)
        c = REG['tyre.compounds'][self.code]
        self.grip_c, self.t_opt, self.wear_c, self.heat_c = c['grip'], c['t_opt'], c['wear'], c['heat']

    # ---------- mass properties
    def mass_props(self, fuel):
        m = self.m_dry + fuel
        f = (self.m_dry * self.wf_dry + fuel * (1 - REG['mass.fuel_cg_from_front_frac'])) / m
        h = ((REG['mass.base_dry_kg'] * REG['mass.base_cg_height_m'] + self.ballast * REG['mass.ballast_height_m']
              + fuel * REG['mass.fuel_cg_height_m']) / m)
        return m, f, h

    # ---------- aero [PUB formulas, an_aero2 check]
    def aero(self, v, rh_f, rh_r, xpos):
        R = REG
        fw = self.cza_fw * (1 - xpos * (1 - R['aero.xmode_front_wing_cza_factor']))
        rw = self.cza_rw * (1 - xpos * (1 - R['aero.xmode_rear_wing_cza_factor']))
        hf_mm, rake_mm = rh_f * 1000, (rh_r - rh_f) * 1000
        fl = R['aero.floor_cza_ref'] * (1 + R['aero.floor_gain_per_mm'] * (R['aero.floor_ref_ride_height_front_m'] * 1000 - hf_mm)) \
            * (1 + R['aero.rake_gain_per_mm'] * (rake_mm - R['aero.rake_ref_m'] * 1000))
        if rh_f < R['aero.floor_stall_height_m']:
            fl *= max(rh_f, 0.0) / R['aero.floor_stall_height_m'] ** 1 if False else (max(rh_f, 0.0) / R['aero.floor_stall_height_m']) ** R['aero.floor_stall_exponent']
        if rake_mm > R['aero.rake_stall_m'] * 1000:
            fl *= max(0.0, 1 - (rake_mm - R['aero.rake_stall_m'] * 1000) / 30.0)   # [ASSUMED]
        fl = max(fl, 0.0)
        cza = R['aero.body_cza'] + fw + rw + fl
        prof_f = R['aero.front_wing_profile_cda_z'] + xpos * (R['aero.front_wing_profile_cda_x'] - R['aero.front_wing_profile_cda_z'])
        prof_r = R['aero.rear_wing_profile_cda_z'] + xpos * (R['aero.rear_wing_profile_cda_x'] - R['aero.rear_wing_profile_cda_z'])
        cda = (R['aero.body_cda'] + prof_f + R['aero.front_wing_induced_k'] * fw ** 2 + prof_r + R['aero.rear_wing_induced_k'] * rw ** 2
               + R['aero.cooling_cda_max'] * self.rad ** R['aero.cooling_exponent'] + R['aero.brake_duct_cda_max'] * self.duct
               + R['aero.floor_induced_cda'] * (fl / R['aero.floor_cza_ref']) ** 2)
        q = 0.5 * self.T['rho'] * v * v
        share = R['aero.floor_front_share'] + R['aero.floor_front_share_per_mm_rake'] * (rake_mm - R['aero.rake_ref_m'] * 1000)
        front = q * (fw + share * fl + 0.5 * R['aero.body_cza'])
        df = q * cza
        return df, q * cda, front, df - front


class State:
    __slots__ = ('x', 'y', 'yaw', 'vx', 'vy', 'r', 'delta', 'gear', 'last_shift', 'cut', 'ice', 'soc', 'fuel',
                 'ts', 'tc', 'wear', 'disc', 'pu_t', 'xpos', 'ax_f', 'ay_f', 'alpha', 'rh', 'rhv', 'tick', 'i_trk',
                 's', 'n', 'lap_harvest', 'out')

    def copy(self):
        o = State()
        for k in self.__slots__:
            v = getattr(self, k)
            setattr(o, k, v.copy() if isinstance(v, np.ndarray) else (dict(v) if isinstance(v, dict) else v))
        return o


def new_state(car, x, y, yaw, v, fuel=None, soc=3.0, gear=1, t_surf=84.0, core_off=-6.3, wear=0.0):
    st = State()
    st.x, st.y, st.yaw, st.vx, st.vy, st.r = x, y, yaw, v, 0.0, 0.0
    st.delta = 0.0; st.gear = gear; st.last_shift = -999; st.cut = 0.0; st.ice = 0.0
    st.soc = soc; st.fuel = car.fuel0 if fuel is None else fuel
    st.ts = np.full(4, float(t_surf)); st.tc = st.ts + core_off; st.wear = np.full(4, float(wear))
    st.disc = np.full(4, REG['brakes.disc_start_c']); st.pu_t = REG['pu.coolant_start_c']
    st.xpos = 0.0; st.ax_f = 0.0; st.ay_f = 0.0; st.alpha = np.zeros(4)
    st.rh = car.rh_static.copy(); st.rhv = np.zeros(2); st.tick = 0; st.i_trk = None; st.s = 0.0; st.n = 0.0
    st.lap_harvest = 0.0; st.out = {}
    return st


def auto_shift(car, st, throttle, v):
    """[ID] an_pt_gear4: 95.5 % frame match on qualifying laps."""
    T = car.T
    if st.tick - st.last_shift < T['shift_interval_ticks']:
        return
    rpm = v / car.r_roll * car.gears * 60 / (2 * math.pi)
    if throttle > T['shift_up_thr']:
        e = eta_ice(rpm); e[rpm > T['rpm_max']] = -9
        b = int(np.argmax(e)) + 1
    else:
        ok = np.where(rpm >= T['shift_down_rpm'])[0]
        b = int(ok[-1]) + 1 if len(ok) else 1
    if b != st.gear:
        st.gear = b; st.last_shift = st.tick; st.cut = REG['pu.shift_torque_cut_s']


def tick(car, trk, st, act, env, dt_tick=1 / 60, substeps=2, delta_override=None):
    """One 60 Hz tick: steering rate limit, auto shift, then `substeps` integration substeps.
    act: dict throttle, brake, steer(-1..1), ers_mode, aero_mode, override(bool).
    env: dict wet, air, trk_t, with optional traffic and race_launch context."""
    v = math.hypot(st.vx, st.vy)
    auto_shift(car, st, act['throttle'], st.vx)
    h = dt_tick / substeps
    for _ in range(substeps):
        if delta_override is not None:
            st.delta = delta_override
        else:
            tgt = act['steer'] * REG['chassis.steer_max_rad']
            rate = REG['chassis.steer_rate_rad_s'] * h
            st.delta += min(max(tgt - st.delta, -rate), rate)
        substep(car, trk, st, act, env, h)
    st.tick += 1


def wet_drive_longitudinal_scale(tune, wetness, lateral_acceleration):
    """Use the measured wet-drive grip where the replay fit is supported."""
    wet_blend = min(1.0, max(0.0, (wetness - 0.50) / 0.12))
    lateral_load_g = abs(lateral_acceleration) / G
    straight_blend = min(1.0, max(0.0, (1.0 - lateral_load_g) / 0.48))
    return tune['mux'] + wet_blend * straight_blend * (tune['mux_wet_drive'] - tune['mux'])


def traffic_aero_factors(track_length, station, x, y, yaw, traffic, scale):
    """Return downforce and drag factors from the strongest forward wake."""
    c, s = math.cos(yaw), math.sin(yaw)
    lateral_sigma = REG['aero.wake_lateral_sigma_m']
    wake = tow = 0.0
    for rival_station, rx, ry in traffic:
        gap = math.remainder(rival_station - station, track_length)
        dx, dy = rx - x, ry - y
        if not 0.0 < gap < 90.0 or dx * c + dy * s <= 0.0:
            continue
        lateral = dy * c - dx * s
        overlap = math.exp(-0.5 * (lateral / lateral_sigma) ** 2)
        wake = max(wake, overlap * math.exp(-gap / REG['aero.wake_decay_length_m']))
        tow = max(tow, overlap * math.exp(-gap / REG['aero.slipstream_decay_length_m']))
    return (1.0 - scale * REG['aero.wake_loss_cap'] * wake,
            1.0 - scale * REG['aero.slipstream_drag_cut_at_0m'] * tow)


def substep(car, trk, st, act, env, h):
    R = REG; T = car.T
    th, br = act['throttle'], act['brake']
    m, f, hcg = car.mass_props(st.fuel)
    a_cg, b_cg = car.wb * (1 - f), car.wb * f
    vx, vy, r = st.vx, st.vy, st.r
    v = math.hypot(vx, vy)
    vxs = max(vx, 1.0)
    # track lookup (z/grade/bank/vertical curvature)
    s, n, i = trk.project(st.x, st.y, st.i_trk)
    st.i_trk, st.s, st.n = i, s, n
    grade = trk.grade[i]; bank = trk.bank[i]
    av = min(max(v * v * trk.kv[i], R['chassis.vertical_curvature_accel_min']), R['chassis.vertical_curvature_accel_max'])
    # active aero position [PUB 0.4 s switch; X legal only in zone with >45 m left, brake<0.05]
    want_x = act.get('aero_mode', 0) == 1 and br < 0.05 and trk.aero_zone_remaining(s) > 45.0
    st.xpos += (1.0 if want_x else -1.0) * h / R['aero.xmode_switch_time_s']
    st.xpos = min(max(st.xpos, 0.0), 1.0)
    df, drag, df_f, df_r = car.aero(v, st.rh[0], st.rh[1], st.xpos)
    traffic = env.get('traffic')
    if traffic:
        wake, tow = traffic_aero_factors(trk.L, s, st.x, st.y, st.yaw, traffic, T['traffic_aero_scale'])
        df *= wake
        df_f *= wake
        df_r *= wake
        drag *= tow
    # ---------- normal loads
    wf_static = m * (G + av) * f
    wr_static = m * (G + av) * (1 - f)
    k_lt = h / (T['lt_lag'] + h)
    dlong = m * st.ax_f * hcg / car.wb + drag * R['chassis.aero_drag_height_m'] / car.wb
    Ff = wf_static + df_f - dlong
    Fr = wr_static + df_r + dlong
    # lateral transfer: geometric via roll centres + elastic by roll stiffness share [ASSUMED standard]
    may = m * st.ay_f
    mf, mr = m * f, m * (1 - f)
    hrc = (car.rc[0] * b_cg + car.rc[1] * a_cg) / car.wb
    share = car.k_roll / car.k_roll.sum()
    dlat_f = (mf * st.ay_f * car.rc[0] + may * (hcg - hrc) * share[0]) / car.tf
    dlat_r = (mr * st.ay_f * car.rc[1] + may * (hcg - hrc) * share[1]) / car.tr
    fz = np.array([Ff / 2 - dlat_f, Ff / 2 + dlat_f, Fr / 2 - dlat_r, Fr / 2 + dlat_r])
    fz = np.maximum(fz, 10.0)
    # ---------- ride height: per-axle heave mode, series spring+tyre [PUB stiffness/damping, ID check x4]
    kax = 2 * car.k_series
    m_ax = np.array([mf, mr]) - 2 * np.array([R['chassis.unsprung_front_kg'], R['chassis.unsprung_rear_kg']])
    load_dev = np.array([Ff, Fr]) - np.array([car.mass_props(car.fuel0)[0] * G * car.mass_props(car.fuel0)[1],
                                              car.mass_props(car.fuel0)[0] * G * (1 - car.mass_props(car.fuel0)[1])])
    c_ax = 2 * car.zeta * np.sqrt(kax * m_ax)
    disp = car.rh_static - st.rh
    acc = (load_dev - kax * disp - c_ax * (-st.rhv)) / m_ax
    st.rhv = st.rhv - acc * h
    st.rh = st.rh + st.rhv * h
    # ---------- grip factors per wheel
    wetness = env.get('wet', 0.0)
    grip = car.grip_c * T['mu_scale'] * (1 - T['wet_grip'] * wetness)
    dT = st.ts - car.t_opt
    w = np.where(dT < 0, R['tyre.window_half_width_cold_c'], R['tyre.window_half_width_hot_c'])
    win = np.maximum(R['tyre.window_grip_floor'], 1 - 0.5 * (dT / w) ** 2)
    cl = R['tyre.wear_cliff_loss'] * (np.maximum(0, st.wear - R['tyre.wear_cliff_start']) / (1 - R['tyre.wear_cliff_start'])) ** 2
    wearf = 1 - R['tyre.wear_grip_loss_linear'] * st.wear - cl
    pres = car.p_start + 0.13 * (st.tc - R['tyre.pressure_reference_temperature_c'])
    presf = 1 - R['tyre.grip_loss_per_psi'] * np.abs(pres - 29.0)
    gf = grip * win * wearf * presf
    # ---------- wheel kinematics
    xw = np.array([a_cg, a_cg, -b_cg, -b_cg]); yw = np.array([car.tf / 2, -car.tf / 2, car.tr / 2, -car.tr / 2])
    d0 = st.delta
    ack = R['chassis.ackermann_fraction']
    if abs(d0) > 1e-6:
        rr = car.wb / math.tan(abs(d0))
        din = math.atan(car.wb / max(rr - car.tf / 2, 0.5)); dout = math.atan(car.wb / (rr + car.tf / 2))
        dl = (abs(d0) + ack * (din - abs(d0))) if d0 > 0 else (abs(d0) + ack * (dout - abs(d0)))
        dr = (abs(d0) + ack * (dout - abs(d0))) if d0 > 0 else (abs(d0) + ack * (din - abs(d0)))
        sg = 1 if d0 > 0 else -1
        dw = np.array([sg * dl, sg * dr, 0.0, 0.0])
    else:
        dw = np.zeros(4)
    dw = dw + car.toe * np.array([-1, -1, -1, -1])  # toe-in: left wheel points right
    vxw = vx - r * yw; vyw = vy + r * xw
    alpha = dw - np.arctan2(vyw, np.maximum(vxw, 1.0))
    st.alpha += (alpha - st.alpha) * np.minimum(1.0, np.maximum(np.abs(vxw), 1.0) * h / car.relax)
    al = st.alpha
    # ---------- tyre lateral (MF-like) [PUB params, ASSUMED form]
    fz0 = np.array([t['fz0'] for t in car.ty]); mu0 = np.array([t['mu0'] for t in car.ty])
    sens = np.array([t['sens'] for t in car.ty]); c1 = np.array([t['c1'] for t in car.ty])
    c2 = np.array([t['c2'] for t in car.ty]); C = np.array([t['cy'] for t in car.ty]); E = np.array([t['ey'] for t in car.ty])
    if T['sens_form'] == 'linear':
        mu = mu0 * (1 - sens * (fz - fz0) / fz0)
    else:
        mu = mu0 * (fz / fz0) ** (-sens)
    mu = np.maximum(mu, 0.3) * gf * np.array([T['mu_f'], T['mu_f'], T['mu_r'], T['mu_r']])
    D = mu * fz
    K = c1 * fz0 * np.sin(2 * np.arctan(fz / (c2 * fz0))) * T['k_scale'] * np.array([T['k_f'], T['k_f'], T['k_r'], T['k_r']]) * (1 + R['tyre.stiffness_gain_per_psi'] * (pres - 29.0))
    B = K / (C * D)
    Ba = B * al
    fy0 = D * np.sin(C * np.arctan(Ba - E * (Ba - np.arctan(Ba))))
    # ---------- powertrain
    v_kph = vx * 3.6
    rpm = max(vx, 0.0) / car.r_roll * car.gears[st.gear - 1] * 60 / (2 * math.pi)
    rpm_e = max(rpm, R['pu.ice_rpm_min_engaged'])
    tau = R['pu.turbo_response_s'] if th > st.ice else R['pu.turbo_decay_s']
    st.ice += (th - st.ice) * h / (tau + h)
    derate = min(R['pu.derate_max'], max(0.0, (st.pu_t - R['pu.derate_onset_c']) * R['pu.derate_per_k']))
    p_fuel_max = 3000e6 / 3600
    shifting = st.cut > 0.0
    lift_recovery = (T['lift_regen'] and th < LIFT_RECOVERY_PEDAL_THRESHOLD
                     and br < LIFT_RECOVERY_PEDAL_THRESHOLD)
    p_ice = 0.0 if lift_recovery else st.ice * p_fuel_max * eta_ice(rpm_e) * (1 - derate)
    mode = act.get('ers_mode', 1)
    boost = act.get('override', False)
    taper = np.interp(v_kph, TAPER_KPH, TAPER_OVERRIDE if boost else TAPER_NORMAL)
    p_e = 0.0
    if mode == 3:
        p_e = th * taper
    elif mode == 2:
        p_e = 0.5 * th * taper
    elif mode == 0 and th > 0:
        p_e = -th * car.level * R['pu.regen_power_per_level_w']
    if lift_recovery or (p_e > 0 and (shifting or v_kph < ERS_DEPLOY_MIN_KPH or st.soc <= 0.0)):
        p_e = 0.0
    p_wheel = p_ice * R['pu.driveline_efficiency'] + (p_e * 0.93605 if p_e > 0 else p_e / R['pu.driveline_efficiency'])
    if shifting:
        p_wheel = min(p_wheel, 0.0)
        # Clamp subtraction roundoff before it adds another cut substep.
        st.cut = 0.0 if st.cut <= h + 1.e-12 else st.cut - h
        if T['cut_ramp']:
            st.ice = 0.0
    v_e = rpm_e * 2 * math.pi / 60 * car.r_roll / car.gears[st.gear - 1]   # [ID] obs example: drive force uses engine-speed floor (7500 rpm)
    f_drive = p_wheel / v_e
    launch_end_speed = R['pu.launch_end_speed_ms']
    race_launch = env.get('race_launch', False) and 0 <= vx < launch_end_speed
    if vx < launch_end_speed:
        meff_l = m + (car.Iw_over_r2 + car.Ic * car.gears[st.gear - 1] ** 2 / car.r_roll ** 2 if T['use_meff'] else 0.0)
        budget = R['pu.launch_acceleration_limit_g'] * G * meff_l
        if race_launch:
            budget *= min(1.0, T['launch_pedal_gain'] * th)
        f_drive = min(f_drive, budget)
    if lift_recovery and vx > 1.0:
        f_drive -= T['lift_engine_drag_g'] * m * G
    # brakes [PUB capacity 56000 N, ID x4: total incl. regen]
    fr_t = np.interp(st.disc, [0, 200, R['brakes.friction_window_low_c'], R['brakes.friction_window_high_c'], R['brakes.fade_end_c']],
                     [R['brakes.friction_at_0c'], R['brakes.friction_at_200c'], 0.85, 0.85, R['brakes.friction_at_fade_end']]) / 0.85
    fb_tot = br * R['brakes.total_force_capacity_n']
    hydraulic_brake = np.array([car.bias / 2, car.bias / 2, (1 - car.bias) / 2, (1 - car.bias) / 2]) * fb_tot * fr_t
    fb = hydraulic_brake
    regen_capacity = car.level * R['pu.regen_power_per_level_w']
    if lift_recovery:
        f_lift = R['pu.lift_regen_decel_per_level_g'] * car.level * G * m
        p_regen = min(regen_capacity, f_lift * max(vx, 0))
        fb = fb + np.array([0, 0, f_lift / 2, f_lift / 2])
    else:
        p_regen = min(regen_capacity, fb[2:].sum() * max(vx, 0))
    fx_dem = np.array([0.0, 0.0, f_drive / 2, f_drive / 2]) - fb * np.sign(vx)
    if br > 0 and vx > 1.0 and not lift_recovery:
        regen_force_per_wheel = T['brake_regen_force_fraction'] * p_regen / (2.0 * vx)
        fx_dem[2:] -= regen_force_per_wheel
    # combined slip: friction ellipse with saturation loss [PUB loss constants, ASSUMED form]
    cap = mu * R['tyre.mu_x_over_mu_y'] * fz
    if wetness > 0.50 and f_drive > 0 and br <= 0.01:
        drive_scale = wet_drive_longitudinal_scale(T, wetness, st.ay_f)
        cap[:2] *= T['mux']
        cap[2:] *= drive_scale
    else:
        cap *= T['mux']
    if T['comb'] == 'lat_priority':
        cap = cap * np.sqrt(np.maximum(0.0, 1 - np.minimum(np.abs(fy0) / np.maximum(mu * fz, 1.0), 1.0) ** 2)) + 1.0
    if race_launch and wetness > 0 and br <= 0.01 and f_drive > 0:
        high_pedal = min(1.0, max(0.0, (th - 0.48) / 0.30))
        speed_blend = min(1.0, (launch_end_speed - vx) / 6.0)
        cap[2:] *= 1.0 + T['wet_launch_capacity_gain'] * wetness * speed_blend * high_pedal
    ratio = np.abs(fx_dem) / np.maximum(cap, 1.0)
    over = np.maximum(ratio - 1.0, 0.0)
    loss = np.where(fx_dem < 0, R['tyre.lockup_force_loss'], R['tyre.wheelspin_force_loss']) * np.minimum(over / 0.25, 1.0)
    fx = np.where(ratio > 1, np.sign(fx_dem) * cap * (1 - loss), fx_dem)
    u = np.minimum(np.abs(fx) / np.maximum(cap, 1.0), 1.0)
    fy = fy0 if T['comb'] in ('lat_priority', 'independent') else fy0 * np.sqrt(np.maximum(0.0, 1 - u * u))
    # ---------- body forces
    cd, sd = np.cos(dw), np.sin(dw)
    fxb = fx * cd - fy * sd
    fyb = fx * sd + fy * cd
    f_roll = R['chassis.rolling_resistance'] * (m * G + df) * (1 if vx > 0.5 else vx / 0.5)
    Fx = fxb.sum() - drag * (1 if vx > 0 else -1) - f_roll - m * G * grade
    # The kit's signed bank supports turns with the same sign of curvature.
    Fy = fyb.sum() + m * G * math.sin(bank)
    Mz = (xw * fyb - yw * fxb).sum()
    meff = m + (car.Iw_over_r2 + car.Ic * car.gears[st.gear - 1] ** 2 / car.r_roll ** 2 if T['use_meff'] else 0.0)
    ax = Fx / meff; ay = Fy / m
    Iz = m * R['mass.gyration_radius_z_m'] ** 2
    st.vx += (ax + r * vy) * h
    st.vy += (ay - r * vx) * h
    st.r += Mz / Iz * h
    if st.vx < 0 and th == 0:
        st.vx = 0.0
    st.yaw += st.r * h
    st.x += (st.vx * math.cos(st.yaw) - st.vy * math.sin(st.yaw)) * h
    st.y += (st.vx * math.sin(st.yaw) + st.vy * math.cos(st.yaw)) * h
    st.ax_f += (ax - st.ax_f) * k_lt
    st.ay_f += (ay - st.ay_f) * k_lt
    # ---------- energy: battery / fuel / PU temperature
    p_batt = (p_e / R['pu.battery_one_way_efficiency'] if p_e > 0 else p_e * R['pu.battery_one_way_efficiency']) \
        - p_regen * R['pu.battery_one_way_efficiency']
    st.soc = min(max(st.soc - p_batt * h / 1e6, 0.0), 4.0)
    if shifting:
        fuel_rate = q_pu = 0.0
    else:
        effective_pedal = th if T['fuel_per_throttle'] else st.ice
        fuel_rate = effective_pedal * p_fuel_max / T['lhv']
        q_pu = R['pu.coolant_heat_fraction_of_loss'] * p_fuel_max * st.ice * (1 - eta_ice(rpm_e))
    st.fuel = max(st.fuel - fuel_rate * h, 0.0)
    q_rad = R['pu.radiator_w_per_k_at_opening_1'] * car.rad ** 0.85 * (1 + v / 70) * (st.pu_t - env.get('air', 24.0))
    st.pu_t += (q_pu - q_rad) * h / R['pu.thermal_capacity_j_per_k']
    # ---------- tyre thermal / wear (thermal.py structure, published constants) and brake discs
    vsy = np.abs(np.maximum(vxw, 0.0) * np.tan(al))
    slip_x = np.where(u > 0.999, 0.25, 0.08 * u)          # [ASSUMED] slip ratio proxy (no wheel-spin state)
    p_slip = np.abs(fy) * vsy + np.abs(fx) * slip_x * max(vx, 0.0)
    ar = np.array([1, 1, R['tyre.rear_to_front_area_ratio'], R['tyre.rear_to_front_area_ratio']])
    rs = np.array([1, 1, R['tyre.rear_heat_share'], R['tyre.rear_heat_share']])
    below = np.maximum(0.0, 29.0 - pres)
    exc = np.maximum(0.0, np.degrees(np.abs(car.camber)) - 2.5)
    q = R['tyre.slip_heat_gain'] * car.heat_c * rs * (1 + R['tyre.heat_gain_per_psi_below_ref'] * below) * (1 + R['tyre.camber_heat_gain_per_deg'] * exc) * p_slip
    q_roll = R['tyre.rolling_heat_coefficient'] * fz * v
    t_air, t_trk = env.get('air', 24.0), env.get('trk_t', 30.0)
    hs = (R['tyre.surface_convection_w_per_k_at_0'] + R['tyre.surface_convection_w_per_k_per_ms'] * v) * ar
    hc = (R['tyre.core_convection_w_per_k_at_0'] + R['tyre.core_convection_w_per_k_per_ms'] * v) * ar
    gsc = R['tyre.surface_core_conductance_w_per_k'] * ar; gtr = R['tyre.track_conduction_w_per_k'] * ar
    ss = R['tyre.slip_heat_surface_share']
    d_s = (ss * q - hs * (st.ts - t_air) - gsc * (st.ts - st.tc) - gtr * (st.ts - t_trk)) / (R['tyre.heat_capacity_surface_j_per_k'] * ar)
    d_c = ((1 - ss) * q + q_roll + gsc * (st.ts - st.tc) - hc * (st.tc - t_air) + R['tyre.disc_to_core_conductance_w_per_k'] * (st.disc - st.tc)) / (R['tyre.heat_capacity_core_j_per_k'] * ar)
    over_t = np.maximum(0.0, st.ts - (car.t_opt + R['tyre.overheat_wear_onset_c']))
    wm = car.wear_c * (1 + R['tyre.wear_gain_per_psi_below_ref'] * below) * (1 + R['tyre.camber_wear_gain_per_deg'] * exc) * (1 + (over_t / 20) ** 2)
    st.ts = st.ts + d_s * h; st.tc = st.tc + d_c * h
    st.wear = st.wear + wm * p_slip / R['tyre.wear_energy_per_unit_j'] * h
    p_brake = hydraulic_brake * fr_t * max(vx, 0)
    if br > 0 and not lift_recovery:
        p_brake = p_brake.copy(); p_brake[2:] *= max(0.0, 1 - p_regen / max(p_brake[2:].sum(), 1.0))
    hd = (R['brakes.disc_cooling_w_per_k_at_0'] + R['brakes.disc_cooling_w_per_k_per_ms'] * v) * (car.duct / 0.5)
    dc = np.array([R['brakes.disc_heat_capacity_front_j_per_k']] * 2 + [R['brakes.disc_heat_capacity_rear_j_per_k']] * 2)
    st.disc = st.disc + (p_brake - hd * (st.disc - t_air) - R['tyre.disc_to_core_conductance_w_per_k'] * (st.disc - st.tc)) / dc * h
    st.out = dict(df=df, drag=drag, fz=fz, fx=fx, fy=fy, rpm=rpm, p_e=p_e, p_regen=p_regen, ax=ax, ay=ay,
                  p_slip=p_slip, f_drive=f_drive, alpha=al.copy(), u=u,
                  sat_x=ratio > 1, lat_use=np.abs(fy0) / np.maximum(mu * fz, 1.0), meff=meff, m=m, rpm_e=rpm_e, fr_t=fr_t)
