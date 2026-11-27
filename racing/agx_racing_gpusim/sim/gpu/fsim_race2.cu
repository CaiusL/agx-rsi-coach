// fsim_race2.cu: warp-packed, persistent race kernel + on-GPU observation builder + CUDA graph.
// Layout: worlds of C <= 16 cars packed inside warps (32/C worlds per warp; spare lanes idle). Cars of one world
// exchange positions/velocities with warp shuffles, so there is no __syncthreads at all. One launch runs D decisions
// (2 ticks each) with actions from a device buffer act[D][n][6]; race bookkeeping lives in registers for the launch.
// Physics, race rules and contact arithmetic are identical to k_race (fsim_race.cu), so results match bit for bit.
#include "fsim_race.cu"
#include <cuda_fp16.h>
#ifdef OBS_HALF
typedef __half OBS_T;
#define TO_OBS(v) __float2half((float)(v))
#else
typedef R_ OBS_T;
#define TO_OBS(v) (v)
#endif

struct Trk2 { const R_ *kappa, *wl, *wr, *hdg, *zone; };
#define NOBS2 (50 + 24 * 5 + 9 * 5)  // self 50, preview 24 x 5, rivals 9 x 5 (gap, dn, speed, lap, present)

#ifndef LB_R2
#define LB_R2 4
#endif
__global__ void __launch_bounds__(128, LB_R2) k_race2(int nw, const CarP* cps, Trk T, Trk2 T2, const R_* trk_s, St S, RaceS Q, RaceP RP,
                                                     const R_* act, int D, OBS_T* obs2) {
  const int C = RP.C, wpw = 32 / C;
  int gt = blockIdx.x * blockDim.x + threadIdx.x, lane = threadIdx.x & 31, warp = gt >> 5;
  int sub = lane / C, car = lane % C, base = sub * C;
  int world = warp * wpw + sub;
  bool live = sub < wpw && world < nw;
  int n = nw * C, i = live ? world * C + car : 0;
  const unsigned FULL = 0xffffffffu;
  const CarP* PP = cps + S.cp[i];
#define P (*PP)
  int status = 0, pit_state = 0, lap = 0, compound = 0, pit_stops = 0, mask = 0, pit_cmp = -1, preq = 0, pcmp = -1;
  R_ dist = 0, pit_t = 0, t_race = 0, finish_t = 0;
  LocalCar L; St Sl;
  loc_load(L, Sl, S, i, n);
  if (live) {
    status = Q.status[i]; pit_state = Q.pit_state[i]; lap = Q.lap[i]; compound = Q.compound[i]; pit_stops = Q.pit_stops[i];
    mask = Q.ncomp_mask[i]; pit_cmp = Q.pit_cmp[i]; preq = Q.pit_req[i]; pcmp = Q.pit_cmp[i];
    dist = Q.dist[i]; pit_t = Q.pit_t[i]; t_race = Q.t_race[i]; finish_t = Q.finish_t[i];
  } else status = 0;
  for (int d = 0; d < D; d++) {
    Act A = load_act(act + (size_t)d * n * 6, i);
    for (int tt = 0; tt < 2; tt++) {
      bool on_track = live && status == 1 && pit_state == 0;
      R_ s_old = Sl.s[0];
      if (on_track) tick1(P, T, trk_s, Sl, 0, 1, A, R_(1.0 / 60.0), 2);
      if (live && status == 1 && pit_state != 0) {
        R_ dt = R_(1.0 / 60.0);
        pit_t += dt; dist += RP.pit_main_len / RP.pit_pass_s * dt; Sl.tick[0] += 1;
        if (pit_t >= RP.pit_pass_s) {
          pit_state = 0; pit_stops += 1;
          int c = pit_cmp >= 0 ? pit_cmp : compound;
          compound = c; mask |= 1 << c;
          Sl.cp[0] = (Sl.cp[0] / 3) * 3 + c; PP = cps + Sl.cp[0];
          for (int k = 0; k < 4; k++) { Sl.ts[k] = 72; Sl.tc[k] = 68; Sl.wear[k] = 0; }
          int j = int(RP.pit_exit_s / T.L * T.n) % T.n, j2 = (j + 1) % T.n;
          Sl.x[0] = T.x[j]; Sl.y[0] = T.y[j]; Sl.yaw[0] = atan2(T.y[j2] - T.y[j], T.x[j2] - T.x[j]);
          Sl.vx[0] = RP.pit_speed; Sl.vy[0] = 0; Sl.r[0] = 0; Sl.itrk[0] = j; Sl.s[0] = trk_s[j]; Sl.nn[0] = 0;
          s_old = Sl.s[0];
        }
      }
      if (live && status == 1) {
        t_race += R_(1.0 / 60.0);
        if (pit_state == 0) {
          R_ s1 = Sl.s[0], ds = s1 - s_old;
          if (ds < -T.L / 2) ds += T.L; if (ds > T.L / 2) ds -= T.L;
          dist += ds;
          if (dist >= R_(lap + 1) * T.L) { lap += 1; if (lap >= RP.laps_total) { status = 2; finish_t = t_race; } }
          R_ a0 = s_old - RP.pit_entry_s, a1 = s1 - RP.pit_entry_s;
          if (preq && a0 < 0 && a1 >= 0 && ds > 0 && status == 1) { pit_state = 1; pit_t = 0; pit_cmp = pcmp; }
        }
        int tk = Sl.tick[0];
        if (tk % 60 == 0) {
          int slot = (tk / 60) % 30;
          R_ old = Q.ring[slot * n + i];
          if (t_race > 40 && pit_state == 0 && dist - old < 10) status = 4;
          Q.ring[slot * n + i] = pit_state ? R_(-1e9) : dist;
        }
        if (t_race >= RP.end_time_s && status == 1) status = 3;
      }
      // ---- contact through warp shuffles (snapshot after physics, as in k_race)
      R_ mx = Sl.x[0], my = Sl.y[0], myaw = Sl.yaw[0], mvx = Sl.vx[0], mvy = Sl.vy[0];
      R_ mact = (live && status == 1 && pit_state == 0) ? R_(1) : R_(0);
      R_ ci = cos(myaw), si = sin(myaw);
      R_ vxw = mvx * ci - mvy * si, vyw = mvx * si + mvy * ci;
      R_ px0 = mx, py0 = my;
      for (int c = 0; c < C; c++) {
        int src = base + c; if (src > 31) src = 31;
        R_ ox = __shfl_sync(FULL, mx, src), oy = __shfl_sync(FULL, my, src), oyaw = __shfl_sync(FULL, myaw, src);
        R_ ovx_ = __shfl_sync(FULL, mvx, src), ovy_ = __shfl_sync(FULL, mvy, src), oact = __shfl_sync(FULL, mact, src);
        if (!(mact > 0) || c == car || !(oact > 0)) continue;
        { R_ cdx = mx - ox, cdy = my - oy; if (cdx * cdx + cdy * cdy > R_(36)) continue; }
        R_ co = cos(oyaw), so = sin(oyaw);
        for (int a = -1; a <= 1; a++) for (int b = -1; b <= 1; b++) {
          R_ px = mx + a * R_(1.8) * ci, py = my + a * R_(1.8) * si;
          R_ qx = ox + b * R_(1.8) * co, qy = oy + b * R_(1.8) * so;
          R_ dx = px - qx, dy = py - qy, dd = sqrt(dx * dx + dy * dy);
          if (dd < R_(1.9) && dd > R_(1e-3)) {
            R_ nx = dx / dd, ny = dy / dd;
            R_ ovx = ovx_ * co - ovy_ * so, ovy = ovx_ * so + ovy_ * co;
            R_ vn = (vxw - ovx) * nx + (vyw - ovy) * ny;
            if (vn < 0) { R_ jn = -(1 + RP.restitution) * vn / 2; vxw += jn * nx; vyw += jn * ny; }
            R_ push = (R_(1.9) - dd) / 2; px0 += push * nx; py0 += push * ny;
          }
        }
      }
      if (mact > 0) { Sl.x[0] = px0; Sl.y[0] = py0; Sl.vx[0] = vxw * ci + vyw * si; Sl.vy[0] = -vxw * si + vyw * ci; }
    }
  }
  // ---- observation (fixed layout, see race.py OBS2_NAMES), built on the GPU, feature-major [NOBS2][n]
  if (obs2) {
    R_ me_dist = dist, me_n = Sl.nn[0], me_v = sqrt(Sl.vx[0] * Sl.vx[0] + Sl.vy[0] * Sl.vy[0]);
    R_ act_me = (live && status == 1) ? R_(1) : R_(0);
    R_ me_lap = R_(lap);
    OBS_T* o = obs2 + i;
#define OO(k) o[(size_t)(k) * n]
#define SETO(k, v) (OO(k) = TO_OBS(v))
    // gather the world: rank (running order) and rivals within 400 m sorted by |shortest signed modular gap|
    R_ rg[9], rdn[9], rv[9], rlap[9]; int nr = 0; int ahead = 0;
    for (int c = 0; c < C; c++) {
      int src = base + c; if (src > 31) src = 31;
      R_ od = __shfl_sync(FULL, me_dist, src), on = __shfl_sync(FULL, me_n, src), ov = __shfl_sync(FULL, me_v, src);
      R_ oa = __shfl_sync(FULL, act_me, src), ol = __shfl_sync(FULL, me_lap, src);
      if (!live || c == car) continue;
      if (od > me_dist || (od == me_dist && c < car)) ahead++;
      if (!(oa > 0)) continue;
      R_ gap = fmod(od - me_dist + T.L / 2, T.L); if (gap < 0) gap += T.L; gap -= T.L / 2;
      if (fabs(gap) > R_(400)) continue;
      // insertion into the sorted list (at most 9)
      int pos = nr < 9 ? nr : 9;
      while (pos > 0 && fabs(rg[pos - 1]) > fabs(gap)) { if (pos < 9) { rg[pos] = rg[pos - 1]; rdn[pos] = rdn[pos - 1]; rv[pos] = rv[pos - 1]; rlap[pos] = rlap[pos - 1]; } pos--; }
      if (pos < 9) { rg[pos] = gap; rdn[pos] = on - me_n; rv[pos] = ov; rlap[pos] = ol; if (nr < 9) nr++; }
    }
    if (live) {
      int j = Sl.itrk[0] % T.n; if (j < 0) j += T.n;
      R_ he = Sl.yaw[0] - T2.hdg[j]; he = atan2(sin(he), cos(he));
      // platform-style longitudinal helper fields (same formulas as ref/closed_loop.py build_obs)
      int gear = Sl.gear[0]; R_ Gr = P.gears[gear - 1];
      R_ vpos = fmax(Sl.vx[0], R_(0));
      R_ rpm_e = fmax(vpos / P.r_roll * Gr * R_(60) / R_(2 * M_PI), R_(7500));
      R_ v_e = rpm_e * R_(2 * M_PI) / R_(60) * P.r_roll / Gr;
      R_ q = (rpm_e - R_(12500)) / R_(3500); R_ p_ice = R_(833333.3333) * (R_(0.486) - R_(0.034) * q * q) * R_(0.965);
      const R_ tk[7] = {0, 290, 337.5, 340, 345, 355, 500}; const R_ tn[7] = {350000, 350000, 112500, 100000, 0, 0, 0};
      R_ taper = interp(vpos * R_(3.6), tk, tn, 7);
      R_ df0 = fmax(p_ice - P.level * R_(70000) / R_(0.965), R_(0)) / v_e, df1 = fmax(p_ice, R_(0)) / v_e;
      R_ df2 = fmax(p_ice + R_(0.5) * taper * R_(0.93605), R_(0)) / v_e, df3 = fmax(p_ice + taper * R_(0.93605), R_(0)) / v_e;
      R_ m = P.m_dry + Sl.fuel[0];
      R_ meff = m + P.Iw_over_r2 + P.Ic * Gr * Gr / (P.r_roll * P.r_roll);
      const R_ bx[5] = {0, 200, 450, 950, 1250}; const R_ by[5] = {R_(0.6) / R_(0.85), 1, 1, 1, R_(0.45) / R_(0.85)};
      R_ frm = R_(0.25) * (interp(Sl.disc[0], bx, by, 5) + interp(Sl.disc[1], bx, by, 5) + interp(Sl.disc[2], bx, by, 5) + interp(Sl.disc[3], bx, by, 5));
      R_ v[50] = {dist, Sl.s[0], me_n, he, Sl.vx[0], Sl.vy[0], Sl.r[0], me_v, R_(gear), L.obs[9], Sl.soc[0], Sl.fuel[0],
                  Sl.ts[0], Sl.ts[1], Sl.ts[2], Sl.ts[3], Sl.wear[0], Sl.wear[1], Sl.wear[2], Sl.wear[3], Sl.delta[0],
                  R_(lap), R_(pit_state), R_(compound), R_(status), R_(pit_stops), L.obs[12], L.obs[13], L.obs[14], L.obs[15],
                  Sl.disc[0], Sl.disc[1], Sl.disc[2], Sl.disc[3], Sl.pu_t[0], Sl.x[0], Sl.y[0], Sl.yaw[0],
                  df0, df1, df2, df3, meff, R_(0.012) * (m * R_(9.80665) + L.obs[12]), R_(56000) * frm, L.obs[24], L.obs[25],
                  Sl.rh[0] * 1000, Sl.rh[1] * 1000, R_(ahead + 1)};
      for (int k = 0; k < 50; k++) SETO(k, v[k]);
      for (int k = 1; k <= 24; k++) {
        R_ ss = fmod(Sl.s[0] + R_(15 * k), T.L);
        int qq = int(ss / T.L * T.n) % T.n;
        SETO(50 + (k - 1) * 5 + 0, T2.kappa[qq]); SETO(50 + (k - 1) * 5 + 1, T.grade[qq]); SETO(50 + (k - 1) * 5 + 2, T2.wl[qq]);
        SETO(50 + (k - 1) * 5 + 3, T2.wr[qq]); SETO(50 + (k - 1) * 5 + 4, T2.zone[qq]);
      }
      for (int r = 0; r < 9; r++) {
        int b0 = 170 + r * 5; bool h = r < nr;
        SETO(b0, h ? rg[r] : R_(0)); SETO(b0 + 1, h ? rdn[r] : R_(0)); SETO(b0 + 2, h ? rv[r] : R_(0)); SETO(b0 + 3, h ? rlap[r] : R_(0)); SETO(b0 + 4, h ? R_(1) : R_(0));
      }
    }
#undef OO
#undef SETO
  }
  if (live) {
    loc_store(L, S, i, n, obs2 == nullptr);  // the obs2 tensor supersedes the 24-channel obs when requested
    Q.status[i] = status; Q.pit_state[i] = pit_state; Q.lap[i] = lap; Q.compound[i] = compound; Q.pit_stops[i] = pit_stops;
    Q.ncomp_mask[i] = mask; Q.pit_cmp[i] = pit_cmp; Q.dist[i] = dist; Q.pit_t[i] = pit_t; Q.t_race[i] = t_race; Q.finish_t[i] = finish_t;
  }
#undef P
}

struct Race2 { Trk2 T2; R_* bufs; OBS_T* obs2; cudaGraphExec_t gexec; cudaStream_t st; int has_graph; };
extern "C" {
int fs_nobs2() { return NOBS2; }
int fs_obs2_bytes() { return sizeof(OBS_T); }
void* fs_race2_create(void* h, int ntrk, const double* kappa, const double* wl, const double* wr, const double* hdg, const double* zone) {
  Sim* s = (Sim*)h; Race2* r = new Race2();
  cudaMalloc(&r->bufs, sizeof(R_) * ntrk * 5);
  const double* src[5] = {kappa, wl, wr, hdg, zone};
  R_* tmp = new R_[ntrk];
  for (int k = 0; k < 5; k++) { for (int q = 0; q < ntrk; q++) tmp[q] = (R_)src[k][q]; cudaMemcpy(r->bufs + k * ntrk, tmp, sizeof(R_) * ntrk, cudaMemcpyHostToDevice); }
  delete[] tmp;
  r->T2.kappa = r->bufs; r->T2.wl = r->bufs + ntrk; r->T2.wr = r->bufs + 2 * ntrk; r->T2.hdg = r->bufs + 3 * ntrk; r->T2.zone = r->bufs + 4 * ntrk;
  cudaMalloc(&r->obs2, sizeof(OBS_T) * (size_t)s->n * NOBS2); cudaMemset(r->obs2, 0, sizeof(OBS_T) * (size_t)s->n * NOBS2);
  cudaStreamCreate(&r->st); r->has_graph = 0;
  return r;
}
void* fs_race2_obs(void* r) { return ((Race2*)r)->obs2; }
static void launch2(Sim* s, Race2* r, const RaceS& Q, const RaceP& RP, const void* act, int D, int nobs, cudaStream_t st) {
  int nw = s->n / RP.C, wpw = 32 / RP.C, warps = (nw + wpw - 1) / wpw, threads = warps * 32, bs = 128;
  k_race2<<<(threads + bs - 1) / bs, bs, 0, st>>>(nw, s->d_cp, s->T, r->T2, s->d_ts, s->S, Q, RP, (const R_*)(act ? act : s->d_act), D, nobs ? r->obs2 : nullptr);
}
int fs_race2_step(void* h, void* rr, const void* RQ, const void* RPp, const void* d_act, int D, int nobs, void* stream) {
  launch2((Sim*)h, (Race2*)rr, *(const RaceS*)RQ, *(const RaceP*)RPp, d_act, D, nobs, (cudaStream_t)stream);
  return (int)cudaGetLastError();
}
// capture one D-decision launch (fixed buffers) into a CUDA graph; replay with fs_race2_graph_launch
int fs_race2_graph(void* h, void* rr, const void* RQ, const void* RPp, const void* d_act, int D, int nobs) {
  Race2* r = (Race2*)rr; cudaGraph_t g;
  cudaStreamBeginCapture(r->st, cudaStreamCaptureModeGlobal);
  launch2((Sim*)h, r, *(const RaceS*)RQ, *(const RaceP*)RPp, d_act, D, nobs, r->st);
  cudaStreamEndCapture(r->st, &g);
  if (r->has_graph) cudaGraphExecDestroy(r->gexec);
  int e = (int)cudaGraphInstantiate(&r->gexec, g, 0); cudaGraphDestroy(g); r->has_graph = 1; return e;
}
int fs_race2_graph_launch(void* rr) { Race2* r = (Race2*)rr; int e = (int)cudaGraphLaunch(r->gexec, r->st); return e; }
int fs_stream_sync(void* rr) { return (int)cudaStreamSynchronize(((Race2*)rr)->st); }
}

// ---------------- batched reset on the GPU: snapshot all state once, then restore any subset of worlds in place.
// Every state buffer is laid out field-major with blocks that are multiples of n, so slot = element % n.
template <typename X>
__global__ void k_restore(size_t len, int n, int C, const int* wmask, X* dst, const X* src) {
  size_t e = (size_t)blockIdx.x * blockDim.x + threadIdx.x;
  if (e >= len) return;
  int slot = (int)(e % n);
  if (wmask[slot / C]) dst[e] = src[e];
}
struct Snap { int nbuf; void* dst[24]; void* src[24]; size_t len[24]; int isint[24]; };
extern "C" {
// bufs: list of (device ptr, element count, is_int) for every state buffer (sim bufR/bufI and the race arrays)
void* fs_snapshot(int nbuf, void** ptrs, const size_t* lens, const int* isint) {
  Snap* sn = new Snap(); sn->nbuf = nbuf;
  for (int k = 0; k < nbuf; k++) {
    size_t b = lens[k] * (isint[k] ? sizeof(int) : sizeof(R_));
    sn->dst[k] = ptrs[k]; sn->len[k] = lens[k]; sn->isint[k] = isint[k];
    cudaMalloc(&sn->src[k], b); cudaMemcpy(sn->src[k], ptrs[k], b, cudaMemcpyDeviceToDevice);
  }
  return sn;
}
int fs_snapshot_refresh(void* s) { Snap* sn = (Snap*)s; for (int k = 0; k < sn->nbuf; k++) cudaMemcpy(sn->src[k], sn->dst[k], sn->len[k] * (sn->isint[k] ? sizeof(int) : sizeof(R_)), cudaMemcpyDeviceToDevice); return (int)cudaGetLastError(); }
int fs_reset_worlds(void* s, int n, int C, const int* d_wmask, void* stream) {
  Snap* sn = (Snap*)s; cudaStream_t st = (cudaStream_t)stream;
  for (int k = 0; k < sn->nbuf; k++) {
    size_t len = sn->len[k]; int bs = 256; unsigned g = (unsigned)((len + bs - 1) / bs);
    if (sn->isint[k]) k_restore<int><<<g, bs, 0, st>>>(len, n, C, d_wmask, (int*)sn->dst[k], (const int*)sn->src[k]);
    else k_restore<R_><<<g, bs, 0, st>>>(len, n, C, d_wmask, (R_*)sn->dst[k], (const R_*)sn->src[k]);
  }
  return (int)cudaGetLastError();
}
void* fs_bufR(void* h) { return ((Sim*)h)->bufR; }
void* fs_bufI(void* h) { return ((Sim*)h)->bufI; }
}
