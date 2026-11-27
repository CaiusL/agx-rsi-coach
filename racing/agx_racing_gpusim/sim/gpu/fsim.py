"""fsim.py: Python binding (ctypes) for the batched CUDA simulator libfsim_{f32,f64}.so.

Sim(n_slots, cars=[model.Car,...], track=track.Track, precision='f32'|'f64')
  .set_state(i, model.State, env)   host-side init of slot i (or set_states for many)
  .upload() / .download()           copy the host mirror of the state to / from the GPU
  .act (numpy view [n,6]: throttle, brake, steer, ers_mode, aero_mode, override) ; .step(nticks=2)
  .obs() -> [NOBS, n]  ; .cuda_array(name) -> object with __cuda_array_interface__ (zero-copy for torch/cupy)
  .rollout(actions[T,n,6], rec_every) -> [T/rec_every, NOBS, n]
"""
import ctypes as C, os, sys, numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'ref'))
import model as MD

SCAL = ['x', 'y', 'yaw', 'vx', 'vy', 'r', 'delta', 'cut', 'ice', 'soc', 'fuel', 'pu_t', 'xpos', 'ax_f', 'ay_f', 's', 'n', 'lh']
WHEEL = ['ts', 'tc', 'wear', 'disc', 'alpha']; AXLE = ['rh', 'rhv']; ENV = ['wet', 'air', 'trk_t']
INTS = ['gear', 'last_shift', 'tick', 'itrk', 'cp']
# Wet model (NOTES section 21): lateral grip x max(wet_floor, 1 - wet_grip * w^wet_pow); longitudinal capacity with
# wet_grip_x. WET_DEFAULT is the calibrated model; pass tune keys wet_grip / wet_pow / wet_floor / wet_grip_x to override
# (wet_grip=0.45, wet_pow=1, wet_floor=0, wet_grip_x=0.45 reproduces the old linear model).
WET_KEYS = ['wet_pow', 'wet_floor', 'wet_grip_x']
WET_OLD = dict(wet_grip=0.45, wet_pow=1.0, wet_floor=0.0, wet_grip_x=0.45)
WET_DEFAULT = dict(wet_grip=0.40, wet_pow=1.0, wet_floor=0.0, wet_grip_x=0.40)  # calibrated, NOTES section 21


def wet_params(T):
    """Wet-model constants for a car's tune dict T (model.Car.T). If the caller set none of the wet keys (T['wet_grip'] is
    model.py's frozen default 0.45 and no other wet key is present) the calibrated WET_DEFAULT is used; otherwise missing
    keys fall back to the old linear model. tune wet_model='old' selects the old model explicitly."""
    if T.get('wet_model') == 'old':
        return dict(WET_OLD)
    if T.get('wet_grip', 0.45) == 0.45 and not any(k in T for k in WET_KEYS):
        return dict(WET_DEFAULT)
    g = T.get('wet_grip', 0.45)
    return dict(wet_grip=g, wet_pow=T.get('wet_pow', 1.0), wet_floor=T.get('wet_floor', 0.0), wet_grip_x=T.get('wet_grip_x', g))
OBS = ['x', 'y', 'yaw', 'vx', 'vy', 'r', 's', 'n', 'gear', 'rpm', 'soc', 'fuel', 'df', 'drag', 'g_long', 'g_lat', 'delta',
       'ts0', 'ts1', 'ts2', 'ts3', 'wear2', 'rh_f', 'rh_r', 'slide_f', 'slide_r']


def carp_type(R):
    f = [(k, R) for k in 'm_dry wf_dry ballast wb tf tr r_roll bias duct rad level fuel0'.split()]
    f += [('gears', R * 8), ('p_start', R * 4), ('camber', R * 4), ('toe', R * 4), ('k_series', R * 2), ('k_roll', R * 2),
          ('rc', R * 2), ('rh_static', R * 2), ('zeta', R)]
    f += [(k, R * 2) for k in 'fz0 mu0 sens c1 c2 cy ey relax'.split()]
    f += [(k, R) for k in 'cza_fw cza_rw grip_c t_opt wear_c heat_c Iw_over_r2 Ic'.split()]
    f += [(k, R) for k in 'rho lhv mux mu_scale k_scale mu_f mu_r k_f k_r lt_lag wet_grip shift_up_thr shift_down_rpm rpm_max'.split()]
    f += [(k, C.c_int) for k in 'shift_interval use_meff lat_priority cut_ramp lift_regen fuel_per_throttle'.split()]
    f += [(k, R) for k in ['wet_pow', 'wet_floor', 'wet_grip_x']]
    return type('CarP', (C.Structure,), {'_fields_': f})


def pack_car(CP, car):
    T = car.T; p = CP()
    for k in 'm_dry wf_dry ballast wb tf tr r_roll bias duct rad level fuel0'.split():
        setattr(p, k, float(getattr(car, k)))
    for k, v in (('gears', car.gears), ('p_start', car.p_start), ('camber', car.camber), ('toe', car.toe),
                 ('k_series', car.k_series), ('k_roll', car.k_roll), ('rc', car.rc), ('rh_static', car.rh_static)):
        arr = getattr(p, k)
        for i, x in enumerate(v): arr[i] = float(x)
    p.zeta = car.zeta
    for k in 'fz0 mu0 sens c1 c2'.split():
        arr = getattr(p, k); arr[0] = car.ty[0][k]; arr[1] = car.ty[2][k]
    p.cy[0], p.cy[1] = car.ty[0]['cy'], car.ty[2]['cy']; p.ey[0], p.ey[1] = car.ty[0]['ey'], car.ty[2]['ey']
    p.relax[0], p.relax[1] = car.relax[0], car.relax[2]
    for k in 'cza_fw cza_rw grip_c t_opt wear_c heat_c Iw_over_r2 Ic'.split():
        setattr(p, k, float(getattr(car, k)))
    for k in 'rho lhv mux mu_scale k_scale mu_f mu_r k_f k_r lt_lag shift_up_thr shift_down_rpm rpm_max'.split():
        setattr(p, k, float(T[k]))
    p.shift_interval = int(T['shift_interval_ticks']); p.use_meff = int(bool(T['use_meff']))
    p.lat_priority = int(T['comb'] == 'lat_priority'); p.cut_ramp = int(bool(T['cut_ramp']))
    p.lift_regen = int(bool(T['lift_regen'])); p.fuel_per_throttle = int(bool(T['fuel_per_throttle']))
    for k, v in wet_params(T).items(): setattr(p, k, float(v))
    return p


class CudaArr:
    def __init__(self, ptr, shape, dtype):
        self.__cuda_array_interface__ = dict(shape=tuple(shape), typestr=np.dtype(dtype).str, data=(ptr, False), version=3)


class Sim:
    def __init__(self, n, cars, track, precision='f32', win=-1):
        self.lib = L = C.CDLL(os.path.join(HERE, getattr(self, '_libname', None) or 'libfsim_%s.so' % precision))
        self.R = C.c_float if precision == 'f32' else C.c_double
        self.dt = np.float32 if precision == 'f32' else np.float64
        assert L.fs_real_size() == C.sizeof(self.R)
        CP = carp_type(self.R); assert C.sizeof(CP) == L.fs_carp_size(), (C.sizeof(CP), L.fs_carp_size())
        arr = (CP * len(cars))(*[pack_car(CP, c) for c in cars])
        L.fs_create.restype = C.c_void_p; L.fs_ptr.restype = C.c_void_p; L.fs_malloc.restype = C.c_void_p
        d = lambda a: np.ascontiguousarray(a, np.float64).ctypes.data_as(C.POINTER(C.c_double))
        za = np.array([a for a, b in track.aero_zones] + [0.0]); zb = np.array([b for a, b in track.aero_zones] + [0.0])
        self._keep = [np.ascontiguousarray(a, np.float64) for a in (track.x, track.y, track.s, track.grade, track.kv, track.bank, za, zb)]
        k = self._keep
        self.h = C.c_void_p(L.fs_create(n, arr, len(cars), len(track.x), *[x.ctypes.data_as(C.POINTER(C.c_double)) for x in k[:6]],
                                        C.c_double(track.L), len(track.aero_zones), k[6].ctypes.data_as(C.POINTER(C.c_double)),
                                        k[7].ctypes.data_as(C.POINTER(C.c_double)), win))
        self.n = n; self.nobs = L.fs_nobs()
        names = SCAL + WHEEL + AXLE + ENV + ['obs'] + INTS + ['act']
        sizes = [1] * len(SCAL) + [4] * len(WHEEL) + [2] * len(AXLE) + [1] * len(ENV) + [self.nobs] + [1] * len(INTS) + [6]
        self.ptr = {nm: L.fs_ptr(self.h, i) for i, nm in enumerate(names)}
        self.size = dict(zip(names, sizes))
        self.host = {nm: np.zeros((sz, n) if nm != 'act' else (n, 6), np.int32 if nm in INTS else self.dt) for nm, sz in zip(names, sizes)}
        for nm in names:
            self.host[nm] = self.host[nm].reshape(-1, n) if nm not in ('act',) else self.host[nm]
        self.host['itrk'][:] = -1

    def set_state(self, i, st, env, cp=0):
        H = self.host
        m = dict(x=st.x, y=st.y, yaw=st.yaw, vx=st.vx, vy=st.vy, r=st.r, delta=st.delta, cut=st.cut, ice=st.ice, soc=st.soc,
                 fuel=st.fuel, pu_t=st.pu_t, xpos=st.xpos, ax_f=st.ax_f, ay_f=st.ay_f, s=st.s, n=st.n)
        for k, v in m.items(): H[k][0, i] = v
        for k in WHEEL: H[k][:, i] = getattr(st, k)
        for k in AXLE: H[k][:, i] = getattr(st, k)
        H['wet'][0, i] = env.get('wet', 0); H['air'][0, i] = env.get('air', 24); H['trk_t'][0, i] = env.get('trk_t', 30)
        H['gear'][0, i] = st.gear; H['last_shift'][0, i] = st.last_shift; H['tick'][0, i] = st.tick
        H['itrk'][0, i] = -1 if st.i_trk is None else st.i_trk; H['cp'][0, i] = cp

    def _copy(self, nm, to_dev):
        a = self.host[nm]; b = a.nbytes
        f = self.lib.fs_h2d if to_dev else self.lib.fs_d2h
        if to_dev: f(C.c_void_p(self.ptr[nm]), a.ctypes.data_as(C.c_void_p), C.c_size_t(b))
        else: f(a.ctypes.data_as(C.c_void_p), C.c_void_p(self.ptr[nm]), C.c_size_t(b))

    def upload(self):
        for nm in self.host:
            if nm != 'obs': self._copy(nm, True)

    def download(self):
        for nm in self.host: self._copy(nm, False)

    def step(self, nticks=2, substeps=2):
        self._copy('act', True)
        return self.lib.fs_step(self.h, nticks, substeps)

    def obs(self):
        self.lib.fs_sync(); self._copy('obs', False); return self.host['obs']

    def cuda_array(self, nm):
        sz = self.size[nm]
        return CudaArr(self.ptr[nm], (sz, self.n) if nm != 'act' else (self.n, 6), np.int32 if nm in INTS else self.dt)

    def rollout(self, actions, rec_every=1, substeps=2, keep_on_device=False):
        T = actions.shape[0]; a = np.ascontiguousarray(actions, self.dt)
        L = self.lib
        da = C.c_void_p(L.fs_malloc(C.c_size_t(a.nbytes))); L.fs_h2d(da, a.ctypes.data_as(C.c_void_p), C.c_size_t(a.nbytes))
        nrec = T // rec_every
        rec = np.zeros((nrec, self.nobs, self.n), self.dt)
        dr = C.c_void_p(L.fs_malloc(C.c_size_t(max(rec.nbytes, 8))))
        err = L.fs_rollout(self.h, da, T, substeps, dr, rec_every); L.fs_sync()
        L.fs_d2h(rec.ctypes.data_as(C.c_void_p), dr, C.c_size_t(rec.nbytes))
        L.fs_free(da); L.fs_free(dr)
        assert err == 0, err
        return rec
