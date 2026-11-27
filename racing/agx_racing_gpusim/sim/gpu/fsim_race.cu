// fsim_race.cu: multi-car race worlds on top of fsim.cu physics. One thread per car, C cars per world, a block holds
// whole worlds so cars of a world can exchange state through shared memory each tick (contact).
// Race rules (sporting doc + recordings): lap counting at the control line, finish after laps_total, absolute clock end,
// stall = < 10 m net progress in any 30 s window (exempt first 10 s and in pit), pit pass = deterministic 35.766 s
// from entry to exit (verified on 62 stops) with tyre reset 72/68 C, wear 0, new compound; wetness grip through S.wet.
// Contact: car-car overlap of 5.45 x 1.9 m boxes approximated by discs along the body axis, inelastic impulse
// (restitution 0.2), [ASSUMED: platform contact model unknown, contact events only give relative speed].
#include "fsim.cu"

struct RaceP {
  int C, laps_total; R_ pit_entry_s, pit_exit_s, pit_pass_s, pit_main_len, pit_speed, end_time_s, restitution;
};
struct RaceS {
  int *lap, *status, *pit_state, *compound, *pit_req, *pit_cmp, *pit_stops, *ncomp_mask;
  R_ *dist, *pit_t, *ring, *finish_t, *t_race;  // ring [30*n]
};
// status: 1 racing, 2 finished, 4 stalled
#ifndef LB_RACE
#define LB_RACE 1
#endif
#ifndef RB
#define RB 320
#endif
__global__ void __launch_bounds__(RB, LB_RACE) k_race(int n, const CarP* cps, Trk T, const R_* trk_s, St S, RaceS Q, RaceP RP, const R_* act, int nticks) {
  extern __shared__ unsigned char sh_[];
  R_* sh = (R_*)sh_;
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  int lt = threadIdx.x, C = RP.C;
  bool live = i < n;
  const CarP* PP = cps + (live ? S.cp[i] : 0);
#define P (*PP)
  Act A; int preq = 0, pcmp = -1;
  if (live) { A = load_act(act, i); preq = Q.pit_req[i]; pcmp = Q.pit_cmp[i]; }
  LocalCar L; St Sl; if (live) loc_load(L, Sl, S, i, n);
  for (int t = 0; t < nticks; t++) {
    bool on_track = live && Q.status[i] == 1 && Q.pit_state[i] == 0;
    R_ s_old = live ? Sl.s[0] : 0;
    if (on_track) tick1(P, T, trk_s, Sl, 0, 1, A, R_(1.0 / 60.0), 2);
    if (live && Q.status[i] == 1 && Q.pit_state[i] != 0) {  // in the pit lane: scripted pass
      R_ dt = R_(1.0 / 60.0);
      Q.pit_t[i] += dt;
      Q.dist[i] += RP.pit_main_len / RP.pit_pass_s * dt;
      Sl.tick[0] += 1;
      if (Q.pit_t[i] >= RP.pit_pass_s) {
        Q.pit_state[i] = 0; Q.pit_stops[i] += 1;
        int c = Q.pit_cmp[i] >= 0 ? Q.pit_cmp[i] : Q.compound[i];
        Q.compound[i] = c; Q.ncomp_mask[i] |= 1 << c;
        Sl.cp[0] = (Sl.cp[0] / 3) * 3 + c; PP = cps + Sl.cp[0];  // car params are stored per (design, compound)
        for (int k = 0; k < 4; k++) { Sl.ts[k] = 72; Sl.tc[k] = 68; Sl.wear[k] = 0; }
        // place at pit exit on the centerline, heading along the track, at pit speed
        int j = int(RP.pit_exit_s / T.L * T.n) % T.n, j2 = (j + 1) % T.n;
        Sl.x[0] = T.x[j]; Sl.y[0] = T.y[j]; Sl.yaw[0] = atan2(T.y[j2] - T.y[j], T.x[j2] - T.x[j]);
        Sl.vx[0] = RP.pit_speed; Sl.vy[0] = 0; Sl.r[0] = 0; Sl.itrk[0] = j; Sl.s[0] = trk_s[j]; Sl.nn[0] = 0;
        s_old = Sl.s[0];
      }
    }
    if (live && Q.status[i] == 1) {
      Q.t_race[i] += R_(1.0 / 60.0);
      if (Q.pit_state[i] == 0) {
        R_ s1 = Sl.s[0], ds = s1 - s_old;
        if (ds < -T.L / 2) ds += T.L; if (ds > T.L / 2) ds -= T.L;
        Q.dist[i] += ds;
        if (Q.dist[i] >= R_(Q.lap[i] + 1) * T.L) {  // completed laps from cumulative distance (grid starts behind the line)
          Q.lap[i] += 1;
          if (Q.lap[i] >= RP.laps_total) { Q.status[i] = 2; Q.finish_t[i] = Q.t_race[i]; }
        }
        // pit entry crossing
        R_ a0 = s_old - RP.pit_entry_s, a1 = s1 - RP.pit_entry_s;
        if (preq && a0 < 0 && a1 >= 0 && ds > 0 && Q.status[i] == 1) { Q.pit_state[i] = 1; Q.pit_t[i] = 0; Q.pit_cmp[i] = pcmp; }
      }
      // stall ring: one sample per second
      int tk = Sl.tick[0];
      if (tk % 60 == 0) {
        int slot = (tk / 60) % 30;
        R_ old = Q.ring[slot * n + i];
        if (Q.t_race[i] > 40 && Q.pit_state[i] == 0 && Q.dist[i] - old < 10) Q.status[i] = 4;
        Q.ring[slot * n + i] = Q.pit_state[i] ? R_(-1e9) : Q.dist[i];
      }
      if (Q.t_race[i] >= RP.end_time_s && Q.status[i] == 1) Q.status[i] = 3;  // running at the deadline
    }
    // ---- contact within the world
    R_* me = sh + lt * 7;
    if (live) { me[0] = Sl.x[0]; me[1] = Sl.y[0]; me[2] = Sl.yaw[0]; me[3] = (Q.status[i] == 1 && Q.pit_state[i] == 0) ? 1 : 0; me[4] = 0; me[5] = Sl.vx[0]; me[6] = Sl.vy[0]; }
    __syncthreads();
    if (live && me[3] > 0) {
      int w0 = lt - (lt % C);
      R_ ci = cos(me[2]), si = sin(me[2]);
      R_ vxw = Sl.vx[0] * ci - Sl.vy[0] * si, vyw = Sl.vx[0] * si + Sl.vy[0] * ci;
      for (int c = 0; c < C; c++) {
        int o = w0 + c; if (o == lt) continue;
        R_* ot = sh + o * 7; if (ot[3] <= 0) continue;
        { R_ cdx = me[0] - ot[0], cdy = me[1] - ot[1]; if (cdx * cdx + cdy * cdy > R_(36)) continue; }  // discs reach at most 5.5 m: exact early-out
        R_ co = cos(ot[2]), so = sin(ot[2]);
        // three discs per car (radius 0.95 m) at -1.8, 0, +1.8 m along the body
        for (int a = -1; a <= 1; a++) for (int b = -1; b <= 1; b++) {
          R_ px = me[0] + a * R_(1.8) * ci, py = me[1] + a * R_(1.8) * si;
          R_ qx = ot[0] + b * R_(1.8) * co, qy = ot[1] + b * R_(1.8) * so;
          R_ dx = px - qx, dy = py - qy, d = sqrt(dx * dx + dy * dy);
          if (d < R_(1.9) && d > R_(1e-3)) {
            R_ nx = dx / d, ny = dy / d;
            R_ ovx = ot[5] * co - ot[6] * so, ovy = ot[5] * so + ot[6] * co;
            R_ vn = (vxw - ovx) * nx + (vyw - ovy) * ny;
            if (vn < 0) { R_ jn = -(1 + RP.restitution) * vn / 2; vxw += jn * nx; vyw += jn * ny; }
            R_ push = (R_(1.9) - d) / 2; Sl.x[0] += push * nx; Sl.y[0] += push * ny;
            me[4] = 1;
          }
        }
      }
      Sl.vx[0] = vxw * ci + vyw * si; Sl.vy[0] = -vxw * si + vyw * ci;
    }
    __syncthreads();
  }
  if (live) loc_store(L, S, i, n);
}

#undef P
extern "C" {
int fs_race_step(void* h, const void* RQ, const void* RPp, int nticks, int block) {
  Sim* s = (Sim*)h;
  RaceS Q = *(const RaceS*)RQ; RaceP RP = *(const RaceP*)RPp;
  k_race<<<(s->n + block - 1) / block, block, sizeof(R_) * 7 * block>>>(s->n, s->d_cp, s->T, s->d_ts, s->S, Q, RP, s->d_act, nticks);
  return (int)cudaGetLastError();
}
int fs_racep_size() { return sizeof(RaceP); }
}
