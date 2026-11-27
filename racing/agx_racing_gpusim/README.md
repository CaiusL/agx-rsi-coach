# AGX 赛车 GPU 模拟器（2026-11-14 版）

这是为 agx.cool 赛车比赛（规则 rsi-racing-4.4）自建的批量 GPU 模拟器。一张卡可以同时跑十万场 10 车比赛，用于强化学习、搜索和策略评测。

- 物理按官方公布的车辆模型（147 个参数）实现，未公布的部分用线上公开回放拟合。
- 赛道几何、维修区、发车格、每条赛道的轮胎配方和胎压/外倾限制，都取自官方工具包 `agx-racing-kit.zip`。
- **它不是官方比赛引擎**（平台不提供引擎），结果和线上会有偏差，见文末"已知差距"。

## 1. 环境要求

| 项目 | 要求 |
|---|---|
| 显卡 | NVIDIA，算力 7.5 及以上（T4、30/40 系、A100、H100、B200/B300、RTX PRO 6000 等） |
| CUDA | 带 `nvcc` 的 CUDA Toolkit。CUDA 13 支持 sm_75–sm_120；V100（sm_70）需要 CUDA 12.x |
| Python | 3.10 及以上，装好 `numpy` |
| 系统 | Linux x86_64 |

不需要 PyTorch。想把观测直接交给 PyTorch / CuPy，也可以零拷贝使用（见第 5 节）。

## 2. 安装

```bash
tar xzf agx_racing_gpusim_20261114.tar.gz
cd agx_racing_gpusim
python3 -m pip install numpy
bash sim/gpu/build.sh            # 默认只为本机显卡编译，约 30 秒
```

`build.sh` 的编译目标由环境变量 `ARCH` 决定：

| 写法 | 含义 |
|---|---|
| `ARCH=native`（默认） | 自动探测本机 0 号卡的算力，只编这一种，最快 |
| `ARCH=all` | 编出本机 nvcc 支持的全部架构，再附一份 PTX 给未来的新卡，约 3–4 分钟；编好的库可以拷到别的机器直接用 |
| `ARCH="80 90"` | 手动列出架构 |

编译生成 8 个 `.so`，都放在 `sim/gpu/` 下。

## 3. 换卡后先跑自检

```bash
python3 sim/gpu/selftest.py
```

自检在三条赛道上各跑 40 辆车 10 秒，检查四项：没有 NaN；车都动起来了；FP32 和 FP64 结果一致（位置差 < 0.1 m）；重置后状态能精确恢复。最后一行打印 `SELFTEST PASS` 就说明可以用。

## 4. 快速上手

```bash
python3 example_race.py parkland 256     # 赛道名，世界数
```

这个例子在林苑赛道上开 256 场 10 车比赛：所有车从官方发车格静止起步，用一个简单的"按弯道曲率限速 + 沿中心线转向"控制器开完 4 圈。看懂它就基本会用了。核心几行如下：

```python
from track import Track
from race import RaceSim, OBS2_NAMES
import model as MD

T = Track('parkland')                                  # parkland / highland / crossover
sim = RaceSim(NW, 10, MD.STARTER_DESIGN, T, 4, 'f32')  # NW 场比赛，每场 10 辆车，4 圈
# ……用 sim.set_state(k, state, env) 摆好每辆车，见 example_race.py
sim.upload(); sim.push_race(); sim.snapshot()

while racing:
    obs = sim.obs2()                  # [n, 215] 观测
    sim.host['act'][:] = policy(obs)  # [n, 6] 动作
    sim.race_step(2)                  # 推进一个 30 Hz 决策（2 个 60 Hz 物理步）
```

车辆编号：第 `w` 场比赛的第 `j` 辆车是 `k = w * 10 + j`。

## 5. 接口说明

### 5.1 创建

`RaceSim(nw, C, design, track, laps_total=4, precision='f32', tune=None)`

| 参数 | 说明 |
|---|---|
| `nw` | 世界（比赛）数 |
| `C` | 每场车数，≤ 16；正式比赛是 10，排位单车用 1 |
| `design` | 赛车设计书（dict，格式同官方 `design.json` 里的 `design`）。`MD.STARTER_DESIGN` 是官方示例车的设计 |
| `track` | `Track('parkland' / 'highland' / 'crossover')` |
| `precision` | `'f32'`：快，训练用；`'f64'`：只作校验，消费级卡上很慢 |
| `tune` | 可选的模型参数覆盖，一般不用填 |

### 5.2 摆车和环境

- `MD.new_state(car, x, y, yaw, speed, gear=..., soc=..., t_surf=...)`：生成一辆车的初始状态。
  - `car` 用 `sim.base_cars[i]`：0 软胎、1 中性胎、2 硬胎。
  - 发车位坐标在 `T.raw['start_grid'][j]` 里，有 `x`、`y`、`yaw`。
- `T.project(x, y)` 返回 `(s, n, i)`，再写回 `st.s`、`st.i_trk`。
- `sim.set_state(k, st, dict(wet=湿度0~1, air=气温, trk_t=路面温度))`：设置第 `k` 辆车的状态和环境。
- 比赛记账数组在 `sim.rq[...][0]`，摆车时要设三项：
  - `status`：1 表示比赛中；
  - `pit_cmp`：-1 表示还没选进站胎；
  - `dist`：到起跑线的距离，起跑线后方为负。
- 摆好以后依次调用 `upload()`（状态上传 GPU）、`push_race()`（记账数组上传）、`snapshot()`（存为重置模板）。

### 5.3 动作

`sim.host['act']` 形状为 `[n, 6]`，六列依次是：

| 列 | 含义 | 取值 |
|---|---|---|
| 0 | 油门 | 0–1 |
| 1 | 刹车 | 0–1 |
| 2 | 方向盘 | -1–1，正值向左 |
| 3 | ERS 模式 | 0 回收（电机按油门比例发电）、1 不用电、2 半功率放电、3 全功率放电 |
| 4 | 空气动力模式 | 0 / 1，只在主动空气动力区有效 |
| 5 | 超越辅助 | 0 / 1 |

进站：`sim.set_pit_requests(req_list, compound_list)`，例如 `[True, False, ...]` 和 `['medium', None, ...]`。

### 5.4 推进

- `sim.race_step(2)`：从 `host['act']` 读动作，推进一个决策。简单，但每步都有一次主机到 GPU 的拷贝。
- `sim.race2_step(D, d_act=指针)`：一次推进 `D` 个决策，动作从 GPU 上的 `[D, n, 6]` 数组读，完全不经过主机。这是训练时的最快用法。
- `sim.race2_graph(...)`：把上面的调用录成 CUDA Graph，进一步减少启动开销。

### 5.5 观测

- `sim.obs2()` 返回 `[n, 215]` 的 numpy 数组，列名在 `OBS2_NAMES` 里：
  - 自车 50 项：`dist`、`s`、`n`、`heading_error`、`speed`、`gear`、`rpm`、`soc`、`fuel`、四轮胎温 `ts0-3` 和磨损 `wear0-3`、`lap`、`pit_state`、`compound`、`status`、`pit_stops`、`g_long`、`g_lat`、`x`、`y`、`yaw`、`position` 等；
  - 前方路况 24 行 × 5 列，每 15 m 一行，到 360 m：`pvK_curv`（曲率，向左为正）、`pvK_grade`、`pvK_wl`、`pvK_wr`（左右路宽）、`pvK_zone`（是否主动空气动力区）；
  - 最近 9 辆对手 × 5 列：`rvR_gap`（带符号的绕圈距离）、`rvR_dn`（横向差，向左为正）、`rvR_speed`、`rvR_lap`、`rvR_present`。
- 字段名、单位、正负号约定，和官方示例车手 `agent.py` 用的观测一致。
- `sim.obs2_cuda()` 返回一个支持 `__cuda_array_interface__` 的对象，形状是 `[215, n]`（按特征存放）。可以直接 `torch.as_tensor(sim.obs2_cuda(), device='cuda').T`，零拷贝。
- `sim.cuda_array_race('dist')` 等对比赛记账数组同样零拷贝。

### 5.6 状态读取和重置

- `sim.pull_race()` 之后读 `sim.rq['lap'][0]`、`['status'][0]`、`['finish_t'][0]` 等。`status` 的取值：1 比赛中；2 完赛；3 到达比赛时间上限仍未跑完；4 停滞（开赛 40 秒后，单次决策内前进不足 10 m）。
- `example_race.py` 的简单控制器在高地和立交上开得很慢，4 圈跑不完，最后会是状态 3。这是控制器太保守，不是模拟器的问题。
- `sim.download()` 之后读 `sim.host['x'][0]`、`['vx'][0]` 等物理状态。
- `sim.reset_worlds(mask)`：把 `mask` 为真的世界恢复到 `snapshot()` 时的状态，全程在 GPU 上完成。

## 6. 性能参考

单张 RTX PRO 6000，FP32，单位为车·tick/秒（1 tick = 1/60 秒）：

| 场景 | 吞吐 |
|---|---|
| 10 车比赛，3.3 万场，每次调用 1 个决策，带观测 | 约 9.3e8 |
| 10 车比赛，10 万场，每次调用 1 个决策，带观测 | 约 9.2e8 |
| 10 车比赛，每次调用 30 个决策（`race2_step(30, d_act=...)`） | 约 6e9 |
| 单车，10 万场，每次调用 1 个决策 | 约 1.6e9 |

测速脚本：`python3 sim/gpu/bench_c1.py`。

`example_race.py` 的控制器是在 CPU 上用 numpy 算的，每步都要把观测拷回主机，所以它的速度不代表 GPU 上限。

## 7. 精度和已知差距

用线上公开回放检验的结果：

| 项目 | 情况 |
|---|---|
| 干地，5 秒后误差 | 位置约 7 m，速度约 1 m/s |
| 干地圈速 | 比线上快约 2% |
| 湿地 | 抓地按 1 − 0.40 × 湿度；各湿度档排位圈速误差约 2% 以内 |
| 轻踩刹车 | 减速偏强，1 秒后速度低约 2 m/s |
| 静止起步 | 加速偏强约 30%，正赛第 1 圈偏差约 3% |
| 胎温 | 比线上高 2–3 °C |
| 高地、立交 | 几何来自官方，但还没有线上回放可以验证物理 |
| 维修区 | 入口到出口 35.767 秒（规则 35.766 秒） |

两处是推断、没有经过平台验证：
- 回收功率不超过发动机输出；
- 前方路况的坡度列用 dz/ds 代替官方未公布的滤波值，差异小于 0.5%。

## 8. 目录

```
agx_racing_gpusim/
├── README.md               本说明
├── example_race.py         上手示例
├── sim/
│   ├── gpu/                CUDA 源码（fsim.cu 单车, fsim_race2.cu 10 车）、Python 绑定（fsim.py, race.py）
│   │                       build.sh 编译脚本, selftest.py 自检, bench_c1.py 测速
│   ├── ref/                车辆参数与赛道读取（model.py, track.py）
│   └── registry.json       官方公布的车辆模型参数表
├── tracks_public/          三条赛道的完整公开数据
└── docs/kit_20261113/      官方工具包里的三条赛道 mapdata
```

想把数据放在别处，可以设环境变量 `AGX_RACING_ROOT`，指向包含 `tracks_public/` 和 `docs/` 的目录。

## Mac CPU incident checks

The NumPy reference model runs on macOS without CUDA. Add `sim/ref` to
the Python module path, create a `RaceRules(track)` instance, and use
`rules.step(car, state, action, environment)` for each 60 Hz physics tick.
It returns whether simulation can continue. For a replay-seeded run, initialize
the rules with `rules.observe(phase_tick, x, y, yaw, distance=distance)` at
the recorded starting pose. Feed earlier observations to seed the stall window.
Set `in_pit=True` on observations during externally managed pit movement.

- Road exit uses the car centre and the public road edges. The lap stays
  invalid after re-entry, and its completed distance still counts.
- Wall checks sweep an approximate three-disc body against the collidable
  polylines in `tracks_public`. The local rollout stops on mapped contact
  with reason `wall_contact`. The public rules leave the impact threshold
  for official damage unspecified.
- Stall checks run during the race after the first ten seconds. A full rolling
  30-second window with less than ten metres of net progress retires the car.
  Pit transit clears that window.

`rules.events` contains the detected events with their phase tick and track
position. A rule report describes the published geometry and the local model.
Replay retirements outside that geometry remain unexplained by the wall check.
[AGX sporting rules](https://agx.cool/docs/racing-sporting.en.md)

Run the CPU rule tests from the simulator directory with
`python3 -m unittest discover -s sim/ref -p 'test_race_rules.py'`.
