// fsim.cu: batched AGX Formula simulator on the GPU. One thread = one car slot (world x car).
// Physics is a line-by-line port of sim/ref/model.py (tick() + substep()); REAL selects float or double.
// Layout: structure of arrays, slot-major (index = field*n + slot is NOT used; each field is its own array).
// Build: nvcc -O3 -arch=sm_120 -shared -Xcompiler -fPIC -DREAL=float  fsim.cu -o libfsim_f32.so
//        nvcc -O3 -arch=sm_120 -shared -Xcompiler -fPIC -DREAL=double fsim.cu -o libfsim_f64.so
#include <cuda_runtime.h>
#include <math.h>
#include <stdio.h>
#ifndef REAL
#define REAL float
#endif
typedef REAL R_;
#define G0 R_(9.80665)

// ---------------- per-design constants (built in Python from model.Car, so both sims share them)
struct CarP {
  R_ m_dry, wf_dry, ballast, wb, tf, tr, r_roll, bias, duct, rad, level, fuel0;
  R_ gears[8];
  R_ p_start[4], camber[4], toe[4];
  R_ k_series[2], k_roll[2], rc[2], rh_static[2], zeta;
  R_ fz0[2], mu0[2], sens[2], c1[2], c2[2], cy[2], ey[2], relax[2];
  R_ cza_fw, cza_rw, grip_c, t_opt, wear_c, heat_c, Iw_over_r2, Ic;
  // tune
  R_ rho, lhv, mux, mu_scale, k_scale, mu_f, mu_r, k_f, k_r, lt_lag, wet_grip, shift_up_thr, shift_down_rpm, rpm_max;
  int shift_interval, use_meff, lat_priority, cut_ramp, lift_regen, fuel_per_throttle;
  // wet model (section 21): lateral grip x max(wet_floor, 1 - wet_grip * w^wet_pow); longitudinal capacity uses
  // wet_grip_x in place of wet_grip. Defaults reproduce the old linear model (1 - 0.45 w on both axes).
  R_ wet_pow, wet_floor, wet_grip_x;
};

// ---------------- track (one per library instance; all worlds share it)
struct Trk {
  int n; R_ L;
  const R_ *x, *y, *grade, *kv, *bank;
  int nz; R_ za[16], zb[16];
  int win;
};

// registry constants used by the model (values from sim/registry.json)
#define C_BODY_CZA R_(0.1)
#define C_BODY_CDA R_(0.478)
#define C_DUCT_CDA R_(0.02)
#define C_COOL_CDA R_(0.145)
#define C_COOL_EXP R_(1.25)
#define C_FL_REF R_(0.96)
#define C_FL_SHARE R_(0.42)
#define C_FL_SHARE_RAKE R_(-0.0015)
#define C_FL_GAIN R_(0.01)
#define C_FL_IND R_(0.04)
#define C_FL_HREF_F R_(28.0)
#define C_FL_STALL_EXP R_(2.5)
#define C_FL_STALL_H R_(0.018)
#define C_FW_K R_(0.14)
#define C_FW_PX R_(0.035)
#define C_FW_PZ R_(0.04)
#define C_RAKE_GAIN R_(0.004)
#define C_RAKE_REF R_(34.0)
#define C_RAKE_STALL R_(90.0)
#define C_RW_K R_(0.39)
#define C_RW_PX R_(0.035)
#define C_RW_PZ R_(0.05)
#define C_XF R_(0.3)
#define C_XR R_(0.13)
#define C_XT R_(0.4)

struct St {  // pointers to SoA state
  R_ *x, *y, *yaw, *vx, *vy, *r, *delta, *cut, *ice, *soc, *fuel, *pu_t, *xpos, *ax_f, *ay_f, *s, *nn, *lh;  // lh: energy harvested into the battery this lap (J)
  R_ *ts, *tc, *wear, *disc, *alpha;  // [4*n] wheel-major: k*n + i
  R_ *rh, *rhv;                        // [2*n]
  int *gear, *last_shift, *tick, *itrk, *cp;  // cp = car-param index
  R_ *wet, *air, *trk_t;
  R_ *obs;  // [NOBS*n]
};
#define NOBS 26
#ifndef RECHARGE_CAP_J
#define RECHARGE_CAP_J R_(8.5e6)   // 8.5 MJ per lap on all three tracks (kit design_limits)
#endif

__device__ __forceinline__ R_ eta_ice(R_ rpm) { R_ q = (rpm - R_(12500)) / R_(3500); return R_(0.486) - R_(0.034) * q * q; }
__device__ __forceinline__ R_ clampr(R_ v, R_ a, R_ b) { return v < a ? a : (v > b ? b : v); }
__device__ __forceinline__ R_ sgn(R_ v) { return v > 0 ? R_(1) : (v < 0 ? R_(-1) : R_(0)); }
__device__ R_ interp(R_ x, const R_* xs, const R_* ys, int n) {
  if (x <= xs[0]) return ys[0];
  if (x >= xs[n - 1]) return ys[n - 1];
  int k = 0; while (x > xs[k + 1]) k++;
  return ys[k] + (ys[k + 1] - ys[k]) * (x - xs[k]) / (xs[k + 1] - xs[k]);
}

__device__ void project(const Trk& T, R_ x, R_ y, int& hint, R_& s, R_& nn) {
  int n = T.n, best = 0; R_ bd = R_(1e30);
  if (hint < 0) { for (int k = 0; k < n; k++) { R_ dx = T.x[k] - x, dy = T.y[k] - y, d = dx * dx + dy * dy; if (d < bd) { bd = d; best = k; } } }
  else if (T.win < 0) {  // local descent from the hint (same minimum as the window search when the distance is unimodal locally)
    auto D = [&](int k) { k = (k % n + n) % n; R_ dx = __ldg(T.x + k) - x, dy = __ldg(T.y + k) - y; return dx * dx + dy * dy; };
    best = hint; bd = D(best);
    for (int it = 0; it < 64; it++) { R_ dn = D(best + 1); if (dn < bd) { bd = dn; best++; } else break; }
    for (int it = 0; it < 64; it++) { R_ dp = D(best - 1); if (dp < bd) { bd = dp; best--; } else break; }
    best = (best % n + n) % n;
  }
  else { for (int o = -T.win; o <= T.win; o++) { int k = ((hint + o) % n + n) % n; R_ dx = T.x[k] - x, dy = T.y[k] - y, d = dx * dx + dy * dy; if (d < bd) { bd = d; best = k; } } }
  int i = best, j = (i + 1) % n;
  R_ ex = T.x[j] - T.x[i], ey = T.y[j] - T.y[i], seg = sqrt(ex * ex + ey * ey);
  R_ u = ((x - T.x[i]) * ex + (y - T.y[i]) * ey) / (seg * seg);
  if (u < 0) { j = i; i = (i - 1 + n) % n; ex = T.x[j] - T.x[i]; ey = T.y[j] - T.y[i]; seg = sqrt(ex * ex + ey * ey); u = ((x - T.x[i]) * ex + (y - T.y[i]) * ey) / (seg * seg); }
  u = clampr(u, 0, 1);
  R_ px = T.x[i] + u * ex, py = T.y[i] + u * ey;
  nn = (-(x - px) * ey + (y - py) * ex) / seg;
  hint = i;
  s = u * seg;  // caller adds s_i
}

__device__ R_ zone_remaining(const Trk& T, R_ s) {
  for (int k = 0; k < T.nz; k++) {
    R_ a = T.za[k], b = T.zb[k];
    if (a <= b && a <= s && s < b) return b - s;
    if (a > b && (s >= a || s < b)) { R_ d = fmod(b - s, T.L); if (d < 0) d += T.L; return d; }
  }
  return 0;
}

struct Act { R_ th, br, steer; int mode, aero, boost; };

__device__ void substep(const CarP& P, const Trk& T, const R_* trk_s, St S, int i, int n, const Act& A, R_ h, R_* out) {
  R_ th = A.th, br = A.br;
  R_ fuel = S.fuel[i];
  R_ m = P.m_dry + fuel;
  R_ f = (P.m_dry * P.wf_dry + fuel * (R_(1) - R_(0.52))) / m;
  R_ hcg = (R_(748) * R_(0.272) + P.ballast * R_(0.09) + fuel * R_(0.255)) / m;
  R_ a_cg = P.wb * (1 - f), b_cg = P.wb * f;
  R_ vx = S.vx[i], vy = S.vy[i], r = S.r[i];
  R_ v = sqrt(vx * vx + vy * vy);
  // track
  int hint = S.itrk[i]; R_ su, nn;
  project(T, S.x[i], S.y[i], hint, su, nn);
  S.itrk[i] = hint;
  R_ s = fmod(trk_s[hint] + su, T.L);
  if (S.s[i] - s > T.L / 2) S.lh[i] = 0;  // crossed the control line: new lap, harvest allowance resets
  S.s[i] = s; S.nn[i] = nn;
  R_ grade = T.grade[hint], bank = T.bank[hint];
  R_ av = clampr(v * v * T.kv[hint], R_(-3.0), R_(8.0));
  // active aero
  bool want_x = A.aero == 1 && br < R_(0.05) && zone_remaining(T, s) > R_(45);
  R_ xpos = clampr(S.xpos[i] + (want_x ? R_(1) : R_(-1)) * h / C_XT, 0, 1);
  S.xpos[i] = xpos;
  // aero
  R_ rh0 = S.rh[i], rh1 = S.rh[n + i];
  R_ fw = P.cza_fw * (1 - xpos * (1 - C_XF)), rw = P.cza_rw * (1 - xpos * (1 - C_XR));
  R_ hf_mm = rh0 * 1000, rake_mm = (rh1 - rh0) * 1000;
  R_ fl = C_FL_REF * (1 + C_FL_GAIN * (C_FL_HREF_F - hf_mm)) * (1 + C_RAKE_GAIN * (rake_mm - C_RAKE_REF));
  if (rh0 < C_FL_STALL_H) fl *= pow(fmax(rh0, R_(0)) / C_FL_STALL_H, C_FL_STALL_EXP);
  if (rake_mm > C_RAKE_STALL) fl *= fmax(R_(0), 1 - (rake_mm - C_RAKE_STALL) / R_(30));
  fl = fmax(fl, R_(0));
  R_ cza = C_BODY_CZA + fw + rw + fl;
  R_ prof_f = C_FW_PZ + xpos * (C_FW_PX - C_FW_PZ), prof_r = C_RW_PZ + xpos * (C_RW_PX - C_RW_PZ);
  R_ cda = C_BODY_CDA + prof_f + C_FW_K * fw * fw + prof_r + C_RW_K * rw * rw + C_COOL_CDA * pow(P.rad, C_COOL_EXP) + C_DUCT_CDA * P.duct
           + C_FL_IND * (fl / C_FL_REF) * (fl / C_FL_REF);
  R_ q = R_(0.5) * P.rho * v * v;
  R_ share = C_FL_SHARE + C_FL_SHARE_RAKE * (rake_mm - C_RAKE_REF);
  R_ df_f = q * (fw + share * fl + R_(0.5) * C_BODY_CZA);
  R_ df = q * cza, drag = q * cda, df_r = df - df_f;
  // loads
  R_ wfs = m * (G0 + av) * f, wrs = m * (G0 + av) * (1 - f);
  R_ k_lt = h / (P.lt_lag + h);
  R_ dlong = m * S.ax_f[i] * hcg / P.wb + drag * R_(0.45) / P.wb;
  R_ Ff = wfs + df_f - dlong, Fr = wrs + df_r + dlong;
  R_ ayf = S.ay_f[i];
  R_ may = m * ayf, mf = m * f, mr = m * (1 - f);
  R_ hrc = (P.rc[0] * b_cg + P.rc[1] * a_cg) / P.wb;
  R_ ksum = P.k_roll[0] + P.k_roll[1];
  R_ dlf = (mf * ayf * P.rc[0] + may * (hcg - hrc) * (P.k_roll[0] / ksum)) / P.tf;
  R_ dlr = (mr * ayf * P.rc[1] + may * (hcg - hrc) * (P.k_roll[1] / ksum)) / P.tr;
  R_ fz[4] = {Ff / 2 - dlf, Ff / 2 + dlf, Fr / 2 - dlr, Fr / 2 + dlr};
  for (int k = 0; k < 4; k++) fz[k] = fmax(fz[k], R_(10));
  // ride height (per-axle heave)
  {
    R_ m0 = P.m_dry + P.fuel0, f0 = (P.m_dry * P.wf_dry + P.fuel0 * R_(0.48)) / m0;
    R_ ld[2] = {Ff - m0 * G0 * f0, Fr - m0 * G0 * (1 - f0)};
    R_ max_[2] = {mf - 2 * R_(24), mr - 2 * R_(26)};
    for (int k = 0; k < 2; k++) {
      R_ kax = 2 * P.k_series[k];
      R_ c = 2 * P.zeta * sqrt(kax * max_[k]);
      R_ disp = P.rh_static[k] - S.rh[k * n + i];
      R_ acc = (ld[k] - kax * disp - c * (-S.rhv[k * n + i])) / max_[k];
      S.rhv[k * n + i] -= acc * h;
      S.rh[k * n + i] += S.rhv[k * n + i] * h;
    }
  }
  // grip factors; wet model [ID section 21]: g_y = max(floor, 1 - a w^p) on mu, g_x/g_y extra on the Fx capacity
  R_ wet = S.wet[i];
  R_ wl = (P.wet_pow == R_(1) || wet <= R_(0)) ? wet : pow(wet, P.wet_pow);
  R_ g_y = fmax(P.wet_floor, 1 - P.wet_grip * wl);
  R_ g_xr = P.wet_grip_x == P.wet_grip ? R_(1) : fmax(P.wet_floor, 1 - P.wet_grip_x * wl) / g_y;  // Fx / Fy wet ratio
  R_ grip = P.grip_c * P.mu_scale * g_y;
  R_ gf[4], pres[4];
  for (int k = 0; k < 4; k++) {
    R_ ts = S.ts[k * n + i], tc = S.tc[k * n + i], wr = S.wear[k * n + i];
    R_ dT = ts - P.t_opt, w = dT < 0 ? R_(45) : R_(40);
    R_ win = fmax(R_(0.45), 1 - R_(0.5) * (dT / w) * (dT / w));
    R_ cl0 = fmax(R_(0), wr - R_(0.8)) / R_(0.2);
    R_ wearf = 1 - R_(0.05) * wr - R_(0.4) * cl0 * cl0;
    pres[k] = P.p_start[k] + R_(0.13) * (tc - R_(70));
    R_ presf = 1 - R_(0.01) * fabs(pres[k] - R_(29));
    gf[k] = grip * win * wearf * presf;
  }
  // wheel kinematics
  R_ xw[4] = {a_cg, a_cg, -b_cg, -b_cg}, yw[4] = {P.tf / 2, -P.tf / 2, P.tr / 2, -P.tr / 2};
  R_ d0 = S.delta[i], dw[4] = {0, 0, 0, 0};
  if (fabs(d0) > R_(1e-6)) {
    R_ ad = fabs(d0), rr = P.wb / tan(ad);
    R_ din = atan(P.wb / fmax(rr - P.tf / 2, R_(0.5))), dout = atan(P.wb / (rr + P.tf / 2));
    R_ ack = R_(0.6);
    R_ dl = d0 > 0 ? (ad + ack * (din - ad)) : (ad + ack * (dout - ad));
    R_ dr = d0 > 0 ? (ad + ack * (dout - ad)) : (ad + ack * (din - ad));
    R_ sg = d0 > 0 ? R_(1) : R_(-1);
    dw[0] = sg * dl; dw[1] = sg * dr;
  }
  R_ al[4], vxw[4];
  for (int k = 0; k < 4; k++) {
    dw[k] -= P.toe[k];
    vxw[k] = vx - r * yw[k];
    R_ vyw = vy + r * xw[k];
    R_ a = dw[k] - atan2(vyw, fmax(vxw[k], R_(1)));
    R_ relax = P.relax[k >> 1];
    R_ g = fmin(R_(1), fmax(fabs(vxw[k]), R_(1)) * h / relax);
    R_ aa = S.alpha[k * n + i];
    aa += (a - aa) * g;
    S.alpha[k * n + i] = aa; al[k] = aa;
  }
  // tyre lateral
  R_ mu[4], fy0[4];
  for (int k = 0; k < 4; k++) {
    int ax = k >> 1;
    R_ m_ = P.mu0[ax] * (1 - P.sens[ax] * (fz[k] - P.fz0[ax]) / P.fz0[ax]);
    m_ = fmax(m_, R_(0.3)) * gf[k] * (ax == 0 ? P.mu_f : P.mu_r);
    mu[k] = m_;
    R_ D = m_ * fz[k];
    R_ K = P.c1[ax] * P.fz0[ax] * sin(2 * atan(fz[k] / (P.c2[ax] * P.fz0[ax]))) * P.k_scale * (ax == 0 ? P.k_f : P.k_r) * (1 + R_(0.012) * (pres[k] - R_(29)));
    R_ B = K / (P.cy[ax] * D), Ba = B * al[k];
    fy0[k] = D * sin(P.cy[ax] * atan(Ba - P.ey[ax] * (Ba - atan(Ba))));
  }
  // powertrain
  int gear = S.gear[i];
  R_ v_kph = vx * R_(3.6);
  R_ rpm = fmax(vx, R_(0)) / P.r_roll * P.gears[gear - 1] * R_(60) / R_(2 * M_PI);
  R_ rpm_e = fmax(rpm, R_(7500));
  R_ ice = S.ice[i];
  R_ tau = th > ice ? R_(0.1) : R_(0.35);
  ice += (th - ice) * h / (tau + h);
  R_ derate = fmin(R_(0.35), fmax(R_(0), (S.pu_t[i] - R_(108)) * R_(0.03)));
  const R_ p_fuel_max = R_(3000e6) / R_(3600);
  R_ p_ice = ice * p_fuel_max * eta_ice(rpm_e) * (1 - derate);
  const R_ tk[7] = {0, 290, 337.5, 340, 345, 355, 500};
  const R_ tn[7] = {350000, 350000, 112500, 100000, 0, 0, 0};
  const R_ to[7] = {350000, 350000, 350000, 300000, 200000, 0, 0};
  R_ taper = interp(v_kph, tk, A.boost ? to : tn, 7);
  R_ p_e = 0;
  if (A.mode == 3) p_e = th * taper;
  else if (A.mode == 2) p_e = R_(0.5) * th * taper;
  else if (A.mode == 0 && th > 0) p_e = -th * P.level * R_(70000);
#ifndef NO_HARVEST_CAP
  // [ASSUMED fix 2026-11-13] harvest under throttle cannot exceed what the engine delivers (else the drive force goes
  // negative and a car at the 7500 rpm clutch floor with throttle 0.45 / ERS 0 cannot launch: selftest finding)
  if (p_e < 0) p_e = fmax(p_e, -p_ice * R_(0.965) * R_(0.965));
#endif
  if (p_e > 0 && S.soc[i] <= 0) p_e = 0;
  const bool harv_full = S.lh[i] >= RECHARGE_CAP_J;   // per-lap recharge limit (kit design_limits.recharge_limit_mj)
  if (harv_full && p_e < 0) p_e = 0;
  R_ p_wheel = p_ice * R_(0.965) + (p_e > 0 ? p_e * R_(0.93605) : p_e / R_(0.965));
  R_ cut = S.cut[i];
  if (cut > 0) { p_wheel = fmin(p_wheel, R_(0)); cut -= h; if (P.cut_ramp) ice = 0; }
  S.cut[i] = cut; S.ice[i] = ice;
  R_ f_drive = p_wheel / (rpm_e * R_(2 * M_PI) / R_(60) * P.r_roll / P.gears[gear - 1]);
  if (vx < R_(30)) { R_ ml = m + (P.use_meff ? P.Iw_over_r2 + P.Ic * P.gears[gear - 1] * P.gears[gear - 1] / (P.r_roll * P.r_roll) : R_(0)); f_drive = fmin(f_drive, R_(1.2) * G0 * ml); }
  // brakes
  const R_ bx[5] = {0, 200, 450, 950, 1250};
  const R_ by[5] = {R_(0.6) / R_(0.85), 1, 1, 1, R_(0.45) / R_(0.85)};
  R_ frt[4], fb[4];
  R_ fbt = br * R_(56000);
  for (int k = 0; k < 4; k++) {
    frt[k] = interp(S.disc[k * n + i], bx, by, 5);
    fb[k] = (k < 2 ? P.bias / 2 : (1 - P.bias) / 2) * fbt * frt[k];
  }
  R_ p_regen = 0;
  if (br > 0) p_regen = fmin(P.level * R_(70000), (fb[2] + fb[3]) * fmax(vx, R_(0)));
  if (harv_full) p_regen = 0;
  else if (th <= 0 && P.lift_regen && A.mode == 0) {
    R_ fl_ = R_(0.04) * P.level * G0 * m;
    p_regen = fmin(P.level * R_(70000), fl_ * fmax(vx, R_(0)));
    fb[2] += fl_ / 2; fb[3] += fl_ / 2;
  }
  R_ fx[4], u[4]; int slide = 0;  // bit0 front, bit1 rear: Fx saturated or lateral use > 0.98 (closed_loop definition)
  for (int k = 0; k < 4; k++) {
    R_ dem = (k >= 2 ? f_drive / 2 : R_(0)) - fb[k] * sgn(vx);
    R_ cap = mu[k] * R_(1.05) * fz[k] * P.mux * g_xr;
    if (P.lat_priority) { R_ uu = fmin(fabs(fy0[k]) / fmax(mu[k] * fz[k], R_(1)), R_(1)); cap = cap * sqrt(fmax(R_(0), 1 - uu * uu)) + 1; }
    R_ ratio = fabs(dem) / fmax(cap, R_(1));
    R_ over = fmax(ratio - 1, R_(0));
    R_ loss = (dem < 0 ? R_(0.12) : R_(0.07)) * fmin(over / R_(0.25), R_(1));
    fx[k] = ratio > 1 ? sgn(dem) * cap * (1 - loss) : dem;
    if (ratio > 1 || fabs(fy0[k]) / fmax(mu[k] * fz[k], R_(1)) > R_(0.98)) slide |= (k < 2 ? 1 : 2);
    u[k] = fmin(fabs(fx[k]) / fmax(cap, R_(1)), R_(1));
  }
  R_ fy[4];
  for (int k = 0; k < 4; k++) fy[k] = P.lat_priority ? fy0[k] : fy0[k] * sqrt(fmax(R_(0), 1 - u[k] * u[k]));
  // body
  R_ Fx = 0, Fy = 0, Mz = 0;
  for (int k = 0; k < 4; k++) {
    R_ cd = cos(dw[k]), sd = sin(dw[k]);
    R_ fxb = fx[k] * cd - fy[k] * sd, fyb = fx[k] * sd + fy[k] * cd;
    Fx += fxb; Fy += fyb; Mz += xw[k] * fyb - yw[k] * fxb;
  }
  R_ f_roll = R_(0.012) * (m * G0 + df) * (vx > R_(0.5) ? R_(1) : vx / R_(0.5));
  Fx += -drag * (vx > 0 ? R_(1) : R_(-1)) - f_roll - m * G0 * grade;
  Fy += -m * G0 * sin(bank);
  R_ meff = m + (P.use_meff ? P.Iw_over_r2 + P.Ic * P.gears[gear - 1] * P.gears[gear - 1] / (P.r_roll * P.r_roll) : R_(0));
  R_ ax = Fx / meff, ay = Fy / m;
  R_ Iz = m * R_(1.15) * R_(1.15);
  R_ nvx = vx + (ax + r * vy) * h, nvy = vy + (ay - r * vx) * h, nr = r + Mz / Iz * h;
  if (nvx < 0 && th == 0) nvx = 0;
  R_ yaw = S.yaw[i] + nr * h;
  S.vx[i] = nvx; S.vy[i] = nvy; S.r[i] = nr; S.yaw[i] = yaw;
  S.x[i] += (nvx * cos(yaw) - nvy * sin(yaw)) * h;
  S.y[i] += (nvx * sin(yaw) + nvy * cos(yaw)) * h;
  S.ax_f[i] += (ax - S.ax_f[i]) * k_lt;
  S.ay_f[i] += (ay - ayf) * k_lt;
  // energy
  R_ p_batt = (p_e > 0 ? p_e / R_(0.97) : p_e * R_(0.97)) - p_regen * R_(0.97);
  S.soc[i] = clampr(S.soc[i] - p_batt * h / R_(1e6), 0, 4);
  S.lh[i] += ((p_e < 0 ? -p_e * R_(0.97) : R_(0)) + p_regen * R_(0.97)) * h;
  R_ fr_rate = (P.fuel_per_throttle ? th : ice) * p_fuel_max / P.lhv;
  S.fuel[i] = fmax(fuel - fr_rate * h, R_(0));
  R_ air = S.air[i], ttrk = S.trk_t[i];
  R_ q_pu = R_(0.37) * p_fuel_max * ice * (1 - eta_ice(rpm_e));
  R_ q_rad = R_(1500) * pow(P.rad, R_(0.85)) * (1 + v / 70) * (S.pu_t[i] - air);
  S.pu_t[i] += (q_pu - q_rad) * h / R_(120000);
  // tyre thermal / wear, discs
  R_ pslip[4], pbrake[4];
  for (int k = 0; k < 4; k++) {
    R_ vsy = fabs(fmax(vxw[k], R_(0)) * tan(al[k]));
    R_ slip_x = u[k] > R_(0.999) ? R_(0.25) : R_(0.08) * u[k];
    pslip[k] = fabs(fy[k]) * vsy + fabs(fx[k]) * slip_x * fmax(vx, R_(0));
    pbrake[k] = fb[k] * frt[k] * fmax(vx, R_(0));
  }
  if (br > 0) { R_ sr = pbrake[2] + pbrake[3]; R_ fac = fmax(R_(0), 1 - p_regen / fmax(sr, R_(1))); pbrake[2] *= fac; pbrake[3] *= fac; }
  R_ hd = (R_(14) + R_(0.35) * v) * (P.duct / R_(0.5));
  for (int k = 0; k < 4; k++) {
    R_ ar = k < 2 ? R_(1) : R_(1.3392857142857142), rs = k < 2 ? R_(1) : R_(0.78);
    R_ ts = S.ts[k * n + i], tc = S.tc[k * n + i], dsc = S.disc[k * n + i];
    R_ below = fmax(R_(0), R_(29) - pres[k]);
    R_ exc = fmax(R_(0), fabs(P.camber[k]) * R_(180.0 / M_PI) - R_(2.5));
    R_ qq = R_(1.0) * P.heat_c * rs * (1 + R_(0.05) * below) * (1 + R_(0.1) * exc) * pslip[k];
    R_ q_roll = R_(0.012) * fz[k] * v;
    R_ hs = (R_(15) + R_(0.5) * v) * ar, hc = (R_(40) + R_(1.0) * v) * ar, gsc = R_(90) * ar, gtr = R_(25) * ar;
    R_ d_s = (R_(0.7) * qq - hs * (ts - air) - gsc * (ts - tc) - gtr * (ts - ttrk)) / (R_(5500) * ar);
    R_ d_c = ((1 - R_(0.7)) * qq + q_roll + gsc * (ts - tc) - hc * (tc - air) + R_(0.9) * (dsc - tc)) / (R_(26000) * ar);
    R_ ot = fmax(R_(0), ts - (P.t_opt + R_(12)));
    R_ wm = P.wear_c * (1 + R_(0.06) * below) * (1 + R_(0.1) * exc) * (1 + (ot / 20) * (ot / 20));
    R_ nts = ts + d_s * h, ntc = tc + d_c * h;
    S.ts[k * n + i] = nts; S.tc[k * n + i] = ntc;
    S.wear[k * n + i] += wm * pslip[k] / R_(26e6) * h;
    R_ dc = k < 2 ? R_(2800) : R_(2100);
    S.disc[k * n + i] = dsc + (pbrake[k] - hd * (dsc - air) - R_(0.9) * (dsc - ntc)) / dc * h;
  }
  out[0] = df; out[1] = drag; out[2] = rpm; out[3] = ax; out[4] = ay; out[5] = R_(slide & 1); out[6] = R_((slide >> 1) & 1);
}

__device__ void tick1(const CarP& P, const Trk& T, const R_* trk_s, St S, int i, int n, const Act& A, R_ dt_tick, int substeps) {
  // auto shift [ID]
  int tk = S.tick[i];
  if (tk - S.last_shift[i] >= P.shift_interval) {
    R_ vx = S.vx[i];
    int b = 1;
    if (A.th > P.shift_up_thr) {
      R_ best = R_(-1e30);
      for (int g = 0; g < 8; g++) {
        R_ rpm = vx / P.r_roll * P.gears[g] * R_(60) / R_(2 * M_PI);
        R_ e = rpm > P.rpm_max ? R_(-9) : eta_ice(rpm);
        if (e > best) { best = e; b = g + 1; }
      }
    } else {
      for (int g = 0; g < 8; g++) { R_ rpm = vx / P.r_roll * P.gears[g] * R_(60) / R_(2 * M_PI); if (rpm >= P.shift_down_rpm) b = g + 1; }
    }
    if (b != S.gear[i]) { S.gear[i] = b; S.last_shift[i] = tk; S.cut[i] = R_(0.05); }
  }
  R_ h = dt_tick / substeps;
  R_ out[7];
  for (int k = 0; k < substeps; k++) {
    R_ tgt = A.steer * R_(0.3), rate = R_(1.6) * h, d = S.delta[i];
    d += clampr(tgt - d, -rate, rate);
    S.delta[i] = d;
    substep(P, T, trk_s, S, i, n, A, h, out);
  }
  S.tick[i] = tk + 1;
  R_* o = S.obs;
  o[0 * n + i] = S.x[i]; o[1 * n + i] = S.y[i]; o[2 * n + i] = S.yaw[i]; o[3 * n + i] = S.vx[i]; o[4 * n + i] = S.vy[i];
  o[5 * n + i] = S.r[i]; o[6 * n + i] = S.s[i]; o[7 * n + i] = S.nn[i]; o[8 * n + i] = R_(S.gear[i]); o[9 * n + i] = out[2];
  o[10 * n + i] = S.soc[i]; o[11 * n + i] = S.fuel[i]; o[12 * n + i] = out[0]; o[13 * n + i] = out[1];
  o[14 * n + i] = out[3] / G0; o[15 * n + i] = out[4] / G0; o[16 * n + i] = S.delta[i];
  for (int k = 0; k < 4; k++) { o[(17 + k) * n + i] = S.ts[k * n + i]; }
  o[21 * n + i] = S.wear[2 * n + i]; o[22 * n + i] = S.rh[i]; o[23 * n + i] = S.rh[n + i];
  o[24 * n + i] = out[5]; o[25 * n + i] = out[6];
}


// ---- register/L1-resident copy of one car's state; tick1 then runs on it with n = 1, i = 0
struct LocalCar { R_ sc[18]; R_ w[20]; R_ ax[4]; R_ env[3]; R_ obs[NOBS]; int iv[5]; };
__device__ __forceinline__ void loc_load(LocalCar& L, St& Sl, const St& S, int i, int n) {
  R_* gsc[18] = {S.x, S.y, S.yaw, S.vx, S.vy, S.r, S.delta, S.cut, S.ice, S.soc, S.fuel, S.pu_t, S.xpos, S.ax_f, S.ay_f, S.s, S.nn, S.lh};
  R_* gw[5] = {S.ts, S.tc, S.wear, S.disc, S.alpha};
  int* gi[5] = {S.gear, S.last_shift, S.tick, S.itrk, S.cp};
#pragma unroll
  for (int k = 0; k < 18; k++) L.sc[k] = gsc[k][i];
#pragma unroll
  for (int a = 0; a < 5; a++)
#pragma unroll
    for (int k = 0; k < 4; k++) L.w[a * 4 + k] = gw[a][k * n + i];
#pragma unroll
  for (int k = 0; k < 2; k++) { L.ax[k] = S.rh[k * n + i]; L.ax[2 + k] = S.rhv[k * n + i]; }
  L.env[0] = S.wet[i]; L.env[1] = S.air[i]; L.env[2] = S.trk_t[i];
#pragma unroll
  for (int k = 0; k < 5; k++) L.iv[k] = gi[k][i];
  Sl.x = &L.sc[0]; Sl.y = &L.sc[1]; Sl.yaw = &L.sc[2]; Sl.vx = &L.sc[3]; Sl.vy = &L.sc[4]; Sl.r = &L.sc[5]; Sl.delta = &L.sc[6];
  Sl.cut = &L.sc[7]; Sl.ice = &L.sc[8]; Sl.soc = &L.sc[9]; Sl.fuel = &L.sc[10]; Sl.pu_t = &L.sc[11]; Sl.xpos = &L.sc[12];
  Sl.ax_f = &L.sc[13]; Sl.ay_f = &L.sc[14]; Sl.s = &L.sc[15]; Sl.nn = &L.sc[16]; Sl.lh = &L.sc[17];
  Sl.ts = &L.w[0]; Sl.tc = &L.w[4]; Sl.wear = &L.w[8]; Sl.disc = &L.w[12]; Sl.alpha = &L.w[16];
  Sl.rh = &L.ax[0]; Sl.rhv = &L.ax[2]; Sl.wet = &L.env[0]; Sl.air = &L.env[1]; Sl.trk_t = &L.env[2]; Sl.obs = L.obs;
  Sl.gear = &L.iv[0]; Sl.last_shift = &L.iv[1]; Sl.tick = &L.iv[2]; Sl.itrk = &L.iv[3]; Sl.cp = &L.iv[4];
}
__device__ __forceinline__ void loc_store(const LocalCar& L, const St& S, int i, int n, bool wobs = true) {
  R_* gsc[18] = {S.x, S.y, S.yaw, S.vx, S.vy, S.r, S.delta, S.cut, S.ice, S.soc, S.fuel, S.pu_t, S.xpos, S.ax_f, S.ay_f, S.s, S.nn, S.lh};
  R_* gw[5] = {S.ts, S.tc, S.wear, S.disc, S.alpha};
  int* gi[5] = {S.gear, S.last_shift, S.tick, S.itrk, S.cp};
#pragma unroll
  for (int k = 0; k < 18; k++) gsc[k][i] = L.sc[k];
#pragma unroll
  for (int a = 0; a < 5; a++)
#pragma unroll
    for (int k = 0; k < 4; k++) gw[a][k * n + i] = L.w[a * 4 + k];
#pragma unroll
  for (int k = 0; k < 2; k++) { S.rh[k * n + i] = L.ax[k]; S.rhv[k * n + i] = L.ax[2 + k]; }
#pragma unroll
  for (int k = 0; k < 5; k++) gi[k][i] = L.iv[k];
  if (wobs) {
#pragma unroll
    for (int k = 0; k < NOBS; k++) S.obs[k * n + i] = L.obs[k];
  }
}

__device__ __forceinline__ Act load_act(const R_* a, int i) {
  Act A; A.th = a[6 * i]; A.br = a[6 * i + 1]; A.steer = a[6 * i + 2];
  A.mode = int(a[6 * i + 3]); A.aero = int(a[6 * i + 4]); A.boost = int(a[6 * i + 5]); return A;
}

// RL step: same action held for `nticks` 60 Hz ticks (2 = one 30 Hz decision)
#ifndef LB_MIN
#define LB_MIN 1
#endif
__global__ void __launch_bounds__(128, LB_MIN) k_step(int n, const CarP* cps, Trk T, const R_* trk_s, St S, const R_* act, int nticks, int substeps) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n) return;
#ifdef PREF
  const CarP& P = cps[S.cp[i]];
#else
  CarP P = cps[S.cp[i]];
#endif
  Act A = load_act(act, i);
#ifdef LOCALST
  LocalCar L; St Sl; loc_load(L, Sl, S, i, n);
  for (int t = 0; t < nticks; t++) tick1(P, T, trk_s, Sl, 0, 1, A, R_(1.0 / 60.0), substeps);
  loc_store(L, S, i, n);
#else
  for (int t = 0; t < nticks; t++) tick1(P, T, trk_s, S, i, n, A, R_(1.0 / 60.0), substeps);
#endif
}

// Rollout: per-tick actions act[t][i][6] for T ticks; records obs every `rec_every` ticks into rec[t/rec_every][NOBS][n]
__global__ void __launch_bounds__(128, LB_MIN) k_rollout(int n, const CarP* cps, Trk T, const R_* trk_s, St S, const R_* act, int nt, int substeps, R_* rec, int rec_every) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i >= n) return;
#ifdef PREF
  const CarP& P = cps[S.cp[i]];
#else
  CarP P = cps[S.cp[i]];
#endif
  for (int t = 0; t < nt; t++) {
    Act A = load_act(act + (size_t)t * n * 6, i);
    tick1(P, T, trk_s, S, i, n, A, R_(1.0 / 60.0), substeps);
    if (rec && (t + 1) % rec_every == 0) {
      size_t base = (size_t)((t + 1) / rec_every - 1) * NOBS * n;
      for (int k = 0; k < NOBS; k++) rec[base + (size_t)k * n + i] = S.obs[k * n + i];
    }
  }
}

// ---------------- host side: a simple handle with device buffers, exposed through a C API (ctypes)
struct Sim {
  int n, ncp; CarP* d_cp; Trk T; R_ *d_tx, *d_ty, *d_tg, *d_tkv, *d_tb, *d_ts; St S; R_* d_act;
  R_* bufR; int* bufI;
};
#define NR_SCALAR 20
extern "C" {
int fs_real_size() { return sizeof(R_); }
int fs_carp_size() { return sizeof(CarP); }
int fs_nobs() { return NOBS; }
void* fs_create(int n, const void* carps, int ncp, int ntrk, const double* tx, const double* ty, const double* ts_,
                const double* tg, const double* tkv, const double* tb, double L, int nz, const double* za, const double* zb, int win) {
  Sim* s = new Sim(); s->n = n; s->ncp = ncp;
  cudaMalloc(&s->d_cp, sizeof(CarP) * ncp); cudaMemcpy(s->d_cp, carps, sizeof(CarP) * ncp, cudaMemcpyHostToDevice);
  auto up = [&](R_** d, const double* h) { R_* tmp = new R_[ntrk]; for (int k = 0; k < ntrk; k++) tmp[k] = (R_)h[k]; cudaMalloc(d, sizeof(R_) * ntrk); cudaMemcpy(*d, tmp, sizeof(R_) * ntrk, cudaMemcpyHostToDevice); delete[] tmp; };
  up(&s->d_tx, tx); up(&s->d_ty, ty); up(&s->d_ts, ts_); up(&s->d_tg, tg); up(&s->d_tkv, tkv); up(&s->d_tb, tb);
  s->T.n = ntrk; s->T.L = (R_)L; s->T.x = s->d_tx; s->T.y = s->d_ty; s->T.grade = s->d_tg; s->T.kv = s->d_tkv; s->T.bank = s->d_tb;
  s->T.nz = nz; for (int k = 0; k < nz && k < 16; k++) { s->T.za[k] = (R_)za[k]; s->T.zb[k] = (R_)zb[k]; } s->T.win = win;
  // real-valued state: 17 scalars + 4x6 wheel arrays(ts,tc,wear,disc,alpha) + rh,rhv(2 each) + wet,air,trk_t + obs
  size_t nr = (size_t)n * (18 + 4 * 5 + 2 * 2 + 3 + NOBS);
  cudaMalloc(&s->bufR, sizeof(R_) * nr); cudaMemset(s->bufR, 0, sizeof(R_) * nr);
  cudaMalloc(&s->bufI, sizeof(int) * n * 5); cudaMemset(s->bufI, 0, sizeof(int) * n * 5);
  cudaMalloc(&s->d_act, sizeof(R_) * n * 6); cudaMemset(s->d_act, 0, sizeof(R_) * n * 6);
  R_* p = s->bufR; St& S = s->S;
  R_** sc[18] = {&S.x, &S.y, &S.yaw, &S.vx, &S.vy, &S.r, &S.delta, &S.cut, &S.ice, &S.soc, &S.fuel, &S.pu_t, &S.xpos, &S.ax_f, &S.ay_f, &S.s, &S.nn, &S.lh};
  for (int k = 0; k < 18; k++) { *sc[k] = p; p += n; }
  S.ts = p; p += 4 * n; S.tc = p; p += 4 * n; S.wear = p; p += 4 * n; S.disc = p; p += 4 * n; S.alpha = p; p += 4 * n;
  S.rh = p; p += 2 * n; S.rhv = p; p += 2 * n; S.wet = p; p += n; S.air = p; p += n; S.trk_t = p; p += n; S.obs = p; p += NOBS * n;
  int* q = s->bufI; S.gear = q; q += n; S.last_shift = q; q += n; S.tick = q; q += n; S.itrk = q; q += n; S.cp = q; q += n;
  return s;
}
// field pointers for zero-copy access (order documented in fsim.py)
void* fs_ptr(void* h, int which) {
  Sim* s = (Sim*)h; St& S = s->S;
  void* t[] = {S.x, S.y, S.yaw, S.vx, S.vy, S.r, S.delta, S.cut, S.ice, S.soc, S.fuel, S.pu_t, S.xpos, S.ax_f, S.ay_f, S.s, S.nn, S.lh,
               S.ts, S.tc, S.wear, S.disc, S.alpha, S.rh, S.rhv, S.wet, S.air, S.trk_t, S.obs,
               S.gear, S.last_shift, S.tick, S.itrk, S.cp, s->d_act};
  return t[which];
}
int fs_step(void* h, int nticks, int substeps) {
  Sim* s = (Sim*)h; int bs = 128;
  k_step<<<(s->n + bs - 1) / bs, bs>>>(s->n, s->d_cp, s->T, s->d_ts, s->S, s->d_act, nticks, substeps);
  return (int)cudaGetLastError();
}
int fs_rollout(void* h, const void* d_act, int nt, int substeps, void* d_rec, int rec_every) {
  Sim* s = (Sim*)h; int bs = 128;
  k_rollout<<<(s->n + bs - 1) / bs, bs>>>(s->n, s->d_cp, s->T, s->d_ts, s->S, (const R_*)d_act, nt, substeps, (R_*)d_rec, rec_every);
  return (int)cudaGetLastError();
}
int fs_sync() { return (int)cudaDeviceSynchronize(); }
int fs_h2d(void* d, const void* hst, size_t bytes) { return (int)cudaMemcpy(d, hst, bytes, cudaMemcpyHostToDevice); }
int fs_d2h(void* hst, const void* d, size_t bytes) { return (int)cudaMemcpy(hst, d, bytes, cudaMemcpyDeviceToHost); }
void* fs_malloc(size_t bytes) { void* p = 0; cudaMalloc(&p, bytes); return p; }
void fs_free(void* p) { cudaFree(p); }
}
