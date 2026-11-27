"""example_race.py: minimal use of the GPU race simulator.

Runs NW worlds of 10 cars on one track from the start grid, all cars driven by a simple
speed/steering controller written on the observation tensor, and prints throughput and results.
Usage: python3 example_race.py [parkland|highland|crossover] [NW]
"""
import os, sys, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'sim', 'gpu')); sys.path.insert(0, os.path.join(HERE, 'sim', 'ref'))
import model as MD
from track import Track
from race import RaceSim, OBS2_NAMES

TID = sys.argv[1] if len(sys.argv) > 1 else 'parkland'
NW = int(sys.argv[2]) if len(sys.argv) > 2 else 1024        # worlds; each has C = 10 cars
C, LAPS = 10, 4
IX = {k: i for i, k in enumerate(OBS2_NAMES)}

T = Track(TID)
sim = RaceSim(NW, C, MD.STARTER_DESIGN, T, LAPS, 'f32')
car = sim.base_cars[0]                                       # soft-tyre variant of the starter design

# Place the 10 cars of every world on the official start grid, standing still.
for w in range(NW):
    for j in range(C):
        g = T.raw['start_grid'][j]
        st = MD.new_state(car, g['x'], g['y'], g['yaw'], 0.0, t_surf=88.0)
        s, n, i = T.project(st.x, st.y); st.i_trk = i; st.s = s
        k = w * C + j
        sim.set_state(k, st, dict(wet=0.0, air=24, trk_t=30))  # wet = track wetness 0..1
        sim.rq['status'][0][k] = 1                              # 1 = racing
        sim.rq['pit_cmp'][0][k] = -1
        sim.rq['dist'][0][k] = s - T.L                          # distance to the start line (negative behind it)
sim.upload(); sim.push_race(); sim.snapshot()                 # snapshot = template for reset_worlds()


def policy(o):
    """o: [n, NOBS2] observation. Returns actions [n, 6]: throttle, brake, steer, ers_mode, aero_mode, override."""
    a = np.zeros((len(o), 6), np.float32)
    curv = np.abs(o[:, [IX['pv%d_curv' % k] for k in range(1, 9)]]).max(1)   # max |curvature| 15..120 m ahead
    target = np.minimum(80.0, np.sqrt(9.0 / np.maximum(curv, 1e-3)))        # corner speed from a lateral limit
    err = target - o[:, IX['speed']]
    a[:, 0] = np.clip(0.25 * err, 0, 1)                                       # throttle
    a[:, 1] = np.clip(-0.15 * err, 0, 1)                                      # brake
    turn = 3.4 * o[:, IX['pv1_curv']] - 0.6 * o[:, IX['heading_error']] - 0.04 * o[:, IX['n']]
    a[:, 2] = np.clip(turn / 0.30, -1, 1)                                     # steer, -1..1
    a[:, 3] = 1                                                               # ers_mode 1 (no electric deploy or harvest)
    return a


sim.race2_step(1)                                            # one decision to fill the observation tensor
t0 = time.time(); steps = 0
while steps < 30 * 60 * 15:                                  # at most 15 minutes of race time (30 decisions/s)
    sim.host['act'][:] = policy(sim.obs2().astype(np.float32))
    sim.race_step(2)                                         # 2 physics ticks = one 30 Hz decision
    steps += 1
    if steps % 300 == 0:
        sim.pull_race()
        if (sim.rq['status'][0] != 1).all(): break
wall = time.time() - t0
sim.pull_race()
lap = sim.rq['lap'][0]; status = sim.rq['status'][0]
print('track %s, %d worlds x %d cars, %d decisions in %.1f s -> %.2e car-ticks/s (host-side policy, not the GPU limit)'
      % (TID, NW, C, steps, wall, NW * C * steps * 2 / wall))
print('status counts:', {int(v): int((status == v).sum()) for v in np.unique(status)}, ' laps: min %d max %d' % (lap.min(), lap.max()))
