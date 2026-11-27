"""race.py: Python side of the GPU race worlds (fsim_race.cu). RaceSim(nw, C, designs, track, laps_total)."""
import ctypes as C, os, sys, json, numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '..', 'ref'))
import fsim, model as MD
COMPS = ['soft', 'medium', 'hard']


class RaceSim(fsim.Sim):
    def __init__(self, nw, ncar, design, track, laps_total=4, precision='f32', tune=None, win=-1):
        cars = []
        for cmp in COMPS:
            d = json.loads(json.dumps(design)); d['tyres']['start_compound'] = cmp
            cars.append(MD.Car(d, track.id, tune))
        self.base_cars = cars
        fsim_lib = os.environ.get('FSIM_RACE_LIB', ('libfsimrace2_%s.so' if os.environ.get('FSIM_RACE2', '1') == '1' else 'libfsimrace_%s.so') % precision)
        # reuse Sim init with the race library
        self._libname = fsim_lib
        super().__init__(nw * ncar, cars, track, precision, win)
        self.nw, self.C = nw, ncar
        n = self.n; dt = self.dt
        names_i = ['lap', 'status', 'pit_state', 'compound', 'pit_req', 'pit_cmp', 'pit_stops', 'ncomp_mask']
        names_r = ['dist', 'pit_t', 'ring', 'finish_t', 't_race']
        L = self.lib; L.fs_malloc.restype = C.c_void_p
        self.rq = {}
        for nm in names_i + names_r:
            cnt = 30 * n if nm == 'ring' else n
            arr = np.zeros(cnt, np.int32 if nm in names_i else dt)
            self.rq[nm] = [arr, C.c_void_p(L.fs_malloc(C.c_size_t(arr.nbytes)))]
        self.names_i, self.names_r = names_i, names_r
        R = self.R
        fields = [(k, C.c_void_p) for k in names_i + names_r]
        self.RQT = type('RaceS', (C.Structure,), {'_fields_': fields})
        self.RPT = type('RaceP', (C.Structure,), {'_fields_': [('C', C.c_int), ('laps_total', C.c_int)] + [(k, R) for k in
                        'pit_entry_s pit_exit_s pit_pass_s pit_main_len pit_speed end_time_s restitution'.split()]})
        assert C.sizeof(self.RPT) == L.fs_racep_size()
        p = track.pit
        T_trig = 7200 * 4 / (np.floor(305000 / track.L) + 1)
        self.r2 = None
        if os.environ.get('FSIM_RACE2', '1') == '1':
            self._init_race2(track)
        self.rp = self.RPT(ncar, laps_total, p['entry_s'], p['exit_s'], 35.766, p['main_length_between_m'], p['speed_limit_kph'] / 3.6, T_trig + 120, 0.2)

    def push_race(self):
        for nm, (a, d) in self.rq.items(): self.lib.fs_h2d(d, a.ctypes.data_as(C.c_void_p), C.c_size_t(a.nbytes))

    def pull_race(self):
        self.lib.fs_sync()
        for nm, (a, d) in self.rq.items(): self.lib.fs_d2h(a.ctypes.data_as(C.c_void_p), d, C.c_size_t(a.nbytes))

    def _init_race2(self, track):
        L = self.lib; L.fs_race2_create.restype = C.c_void_p; L.fs_race2_obs.restype = C.c_void_p
        zone = np.array([1.0 if track.in_aero_zone(x) else 0.0 for x in track.s])
        arrs = [np.ascontiguousarray(a, np.float64) for a in (track.kappa, track.wl, track.wr, track.hdg, zone)]
        self._keep2 = arrs
        self.r2 = C.c_void_p(L.fs_race2_create(self.h, len(track.s), *[a.ctypes.data_as(C.POINTER(C.c_double)) for a in arrs]))
        self.nobs2 = L.fs_nobs2(); self.obs2_ptr = L.fs_race2_obs(self.r2)
        self.obs2_dt = np.float16 if L.fs_obs2_bytes() == 2 else self.dt

    def _q(self):
        return self.RQT(*[self.rq[k][1] for k in self.names_i + self.names_r])

    def race2_step(self, D=1, d_act=None, obs=True, stream=None):
        """D decisions (2 ticks each) in one launch; actions from d_act (device ptr to [D,n,6]) or the act buffer (D=1)."""
        q = self._q()   # host struct of fixed device pointers; nothing synchronises with the host
        if isinstance(d_act, int): d_act = C.c_void_p(d_act)
        if isinstance(stream, int): stream = C.c_void_p(stream)
        return self.lib.fs_race2_step(self.h, self.r2, C.byref(q), C.byref(self.rp), d_act, D, int(obs), stream)

    def race2_graph(self, D=1, d_act=None, obs=True):
        self._gq = self._q()
        return self.lib.fs_race2_graph(self.h, self.r2, C.byref(self._gq), C.byref(self.rp), d_act, D, int(obs))

    def cuda_array_race(self, nm):
        """Zero-copy view of a race bookkeeping array (lap, status, pit_state, compound, pit_req, pit_cmp, pit_stops,
        ncomp_mask, dist, pit_t, ring[30*n], finish_t, t_race). Writing pit_req / pit_cmp from the GPU replaces set_pit_requests."""
        a, d = self.rq[nm]
        return fsim.CudaArr(d.value, a.shape, a.dtype)

    def obs2(self):
        self.lib.fs_sync(); a = np.zeros((self.nobs2, self.n), self.obs2_dt)
        self.lib.fs_d2h(a.ctypes.data_as(C.c_void_p), C.c_void_p(self.obs2_ptr), C.c_size_t(a.nbytes)); return a.T  # [n, NOBS2] view

    def obs2_cuda(self):
        return fsim.CudaArr(self.obs2_ptr, (self.nobs2, self.n), self.obs2_dt)  # feature-major; use .T in torch

    def race_step(self, nticks=2):
        self._copy('act', True)
        if self.r2 is not None and nticks == 2:
            return self.race2_step(1)
        q = self.RQT(*[self.rq[k][1] for k in self.names_i + self.names_r])
        return self.lib.fs_race_step(self.h, C.byref(q), C.byref(self.rp), nticks, int(os.environ.get('FSIM_RACE_BLOCK', 16 * self.C)))

    def set_pit_requests(self, req, cmp):
        """Drivers' pit_request (bool per car) and pit_compound ('soft'/'medium'/'hard'/None per car).
        A None compound keeps the previous target (sporting G11-G12); targets are fixed by the kernel at the entry line."""
        a = self.rq['pit_req'][0]; b = self.rq['pit_cmp'][0]
        for i, (r, c) in enumerate(zip(req, cmp)):
            a[i] = 1 if r else 0
            if c is not None: b[i] = COMPS.index(c)
        for nm in ('pit_req', 'pit_cmp'):
            arr, d = self.rq[nm]; self.lib.fs_h2d(d, arr.ctypes.data_as(C.c_void_p), C.c_size_t(arr.nbytes))

    # ---------- batched GPU reset
    def snapshot(self):
        """Store the current device state of every world as the reset template (call after set-up + push_race)."""
        L = self.lib; L.fs_snapshot.restype = C.c_void_p; L.fs_bufR.restype = C.c_void_p; L.fs_bufI.restype = C.c_void_p
        n = self.n; nr = n * (18 + 4 * 5 + 2 * 2 + 3 + self.nobs)
        bufs = [(L.fs_bufR(self.h), nr, 0), (L.fs_bufI(self.h), n * 5, 1)]
        for nm in self.names_i: bufs.append((self.rq[nm][1].value, n, 1))
        for nm in self.names_r: bufs.append((self.rq[nm][1].value, 30 * n if nm == 'ring' else n, 0))
        P = (C.c_void_p * len(bufs))(*[b[0] for b in bufs]); Ls = (C.c_size_t * len(bufs))(*[b[1] for b in bufs]); I = (C.c_int * len(bufs))(*[b[2] for b in bufs])
        self.snap = C.c_void_p(L.fs_snapshot(len(bufs), P, Ls, I))
        self.wmask_d = C.c_void_p(L.fs_malloc(C.c_size_t(4 * self.nw)))

    def reset_worlds(self, mask=None, d_mask=None, stream=None):
        """Restore worlds to the snapshot: mask = numpy bool/int per world, or d_mask = device int32 pointer [nw]."""
        if d_mask is None:
            m = np.ascontiguousarray(np.asarray(mask, np.int32)); self.lib.fs_h2d(self.wmask_d, m.ctypes.data_as(C.c_void_p), C.c_size_t(m.nbytes)); d_mask = self.wmask_d
        if isinstance(d_mask, int): d_mask = C.c_void_p(d_mask)
        if isinstance(stream, int): stream = C.c_void_p(stream)
        return self.lib.fs_reset_worlds(self.snap, self.n, self.C, d_mask, stream)


OBS2_NAMES = (['dist', 's', 'n', 'heading_error', 'vx', 'vy', 'yaw_rate', 'speed', 'gear', 'rpm', 'soc', 'fuel',
               'ts0', 'ts1', 'ts2', 'ts3', 'wear0', 'wear1', 'wear2', 'wear3', 'steer', 'lap', 'pit_state', 'compound',
               'status', 'pit_stops', 'downforce', 'drag', 'g_long', 'g_lat', 'disc0', 'disc1', 'disc2', 'disc3', 'pu_t',
               'x', 'y', 'yaw', 'drive_force0', 'drive_force1', 'drive_force2', 'drive_force3', 'effective_mass',
               'rolling_resistance', 'brake_force_max', 'front_sliding', 'rear_sliding', 'rh_f_mm', 'rh_r_mm', 'position']
              + ['pv%d_%s' % (k, c) for k in range(1, 25) for c in ('curv', 'grade', 'wl', 'wr', 'zone')]
              + ['rv%d_%s' % (r, c) for r in range(9) for c in ('gap', 'dn', 'speed', 'lap', 'present')])
