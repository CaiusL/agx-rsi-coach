"""bench_c1.py: race2 throughput for solo worlds (C = 1) and C = 10 at 32k/100k worlds, one decision per launch,
device actions, obs2 on; plus the FP16-obs library. Cars start spread along the track at 50 m/s."""
import sys, os, time, ctypes as C, numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, '..', 'ref'))
import model as MD
from track import Track
from race import RaceSim
T = Track('parkland'); TUNE = dict(mu_f=1.17, mu_r=1.27, k_f=1.06, k_r=0.974)
for ncar in (1, 10):
    for nw in (32768, 102400):
        sim = RaceSim(nw, ncar, MD.STARTER_DESIGN, T, 4, 'f32', TUNE); car = sim.base_cars[0]
        for k in range(min(sim.n, 2000)):
            i = (k * 37) % len(T.s); st = MD.new_state(car, T.x[i], T.y[i], T.hdg[i], 50.0, gear=6); st.i_trk = i; st.s = T.s[i]
            sim.set_state(k, st, dict(wet=0, air=24, trk_t=30)); sim.rq['status'][0][k] = 1; sim.rq['pit_cmp'][0][k] = -1
        m = min(sim.n, 2000)
        for nm in sim.host:
            if nm in ('act', 'obs'): continue
            sim.host[nm][:] = np.tile(sim.host[nm][:, :m], (1, sim.n // m + 1))[:, :sim.n]
        for nm in ('status', 'pit_cmp'): sim.rq[nm][0][:] = np.tile(sim.rq[nm][0][:m], sim.n // m + 1)[:sim.n]
        sim.host['act'][:] = [0.7, 0, 0, 1, 0, 0]
        sim.upload(); sim.push_race()
        A = np.ascontiguousarray(sim.host['act'], sim.dt); da = C.c_void_p(sim.lib.fs_malloc(C.c_size_t(A.nbytes))); sim.lib.fs_h2d(da, A.ctypes.data_as(C.c_void_p), C.c_size_t(A.nbytes))
        sim.race2_step(1, da); sim.lib.fs_sync(); t = time.time(); N = 30
        for _ in range(N): sim.race2_step(1, da)
        sim.lib.fs_sync(); dt = time.time() - t
        print('C=%2d worlds %6d (%7d cars): %.3g car-ticks/s, %.3f ms per decision' % (ncar, nw, sim.n, sim.n * 2 * N / dt, dt / N * 1e3), flush=True)
        del sim
