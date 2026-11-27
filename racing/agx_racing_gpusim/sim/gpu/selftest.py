"""selftest.py: first thing to run on a new GPU (after build.sh). Loads libfsimrace2_f32/f64, runs 40 solo worlds (C=1, no
contact, so FP32 vs FP64 drift is not amplified by collisions) from the 10 grid slots for 10 s with fixed actions, checks
no NaN/Inf, all cars moved, FP32 vs FP64 drift, observation tensor finite, GPU reset restores state; prints PASS/FAIL."""
import sys, os, numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, '..', 'ref'))
import model as MD
from track import Track
from race import RaceSim
import builtins
ALL_OK = True
for TID in (sys.argv[1:] or ['parkland', 'highland', 'crossover']):
  T = Track(TID); res = {}
  for prec in ('f64', 'f32'):
      sim = RaceSim(40, 1, MD.STARTER_DESIGN, T, 4, prec, dict(mu_f=1.17, mu_r=1.27, k_f=1.06, k_r=0.974)); car = sim.base_cars[0]
      for w in range(4):
          for j in range(10):
              g = T.raw['start_grid'][j]; st = MD.new_state(car, g['x'], g['y'], g['yaw'], 0.0, t_surf=88.0); s, n, i = T.project(st.x, st.y); st.i_trk = i; st.s = s
              k = w * 10 + j; sim.set_state(k, st, dict(wet=0.2 * w, air=24, trk_t=30)); sim.rq['status'][0][k] = 1; sim.rq['pit_cmp'][0][k] = -1; sim.rq['dist'][0][k] = s - T.L
      sim.host['act'][:] = [[0.9 - 0.05 * (k % 10), 0, 0.0, 1 + k % 3, 0, 0] for k in range(sim.n)]
      sim.upload(); sim.push_race(); sim.snapshot(); d0 = sim.rq['dist'][0].copy()
      for _ in range(300): sim.race_step(2)
      sim.download(); sim.pull_race(); o = sim.obs2()
      res[prec] = dict(x=sim.host['x'][0].copy(), v=sim.host['vx'][0].copy(), dist=sim.rq['dist'][0].copy(), obs=o.copy())
      sim.reset_worlds(np.ones(40, np.int32)); sim.pull_race(); res[prec]['reset_ok'] = bool(np.array_equal(sim.rq['dist'][0], d0))
  fin = all(np.isfinite(r[k]).all() for r in res.values() for k in ('x', 'v', 'dist', 'obs'))
  dx = np.abs(res['f32']['x'] - res['f64']['x']).max(); dv = np.abs(res['f32']['v'] - res['f64']['v']).max()
  nmov = int(((res['f64']['dist'] - d0) > 30).sum()); moved = res['f64']['reset_ok'] and res['f32']['reset_ok']
  print('  cars that moved > 30 m: %d / %d' % (nmov, len(d0)))
  print('  min distance after 10 s %.1f m, reset restored: %s' % (res['f64']['dist'].min(), res['f64']['reset_ok'] and res['f32']['reset_ok']))
  ok = fin and moved and nmov == len(d0) and dx < 0.1 and dv < 0.05  # 10 s, cars leave the road straight ahead (no steering): FP32 drift grows on rough off-road grade
  ALL_OK &= ok
  print(TID + ': finite %s, reset ok %s, FP32-FP64 after 10 s: max |dx| %.2e m, |dv| %.2e m/s -> %s' % (fin, moved, dx, dv, 'PASS' if ok else 'FAIL'))

print('SELFTEST', 'PASS' if ALL_OK else 'FAIL')
