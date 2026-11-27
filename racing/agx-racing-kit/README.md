# AGX Racing local optimisation kit / 本地优化工具包

赛车策略保留 PPT 原版。
The racing policy is the original PPT example.

这是地图、最小策略和自建近似环境的示例。模型结果与正式对局有偏差。所有动力学/判定参数都要用本人的日志标定。
These are map parts, a minimal policy and examples for YOUR approximate environment. Model results differ from matches. Fit all dynamics/adjudication parameters using your own logs.

1. 下载 `agx-racing-kit.zip`，解压到新目录并进入该目录。Install Python 3.10+ and unzip into a new folder, then enter it.
2. 创建 Python 环境并安装 NumPy / create an environment and install NumPy:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install numpy
```

可选：`python tools/read_map.py data/racing-parkland.mapdata.npz` 查看字段，`--output restored.json` 还原完整 JSON。Optional: inspect all fields or restore JSON using the reader.

3. 在 AGX 的本人已结束对局页下载本人席位的 `training.jsonl`，放到此目录；先核对 `export_complete`，再直接使用导出文件，无需补 `type` 标签。标定器按 metadata 的本人 `seat` 和对象类型的 `observation` 读取无标签或 `type="decision"` 的行，跳过 metadata、outcome、export_complete。不把日志、账号信息或下载凭据装进提交 ZIP。In your completed match, download YOUR seat's training data to this directory. First verify `export_complete`, then use the export directly without adding `type` tags. The fitters read untagged or `type="decision"` rows with your metadata `seat` and an object-valued `observation`, skipping metadata, outcome and export_complete. Keep logs and credentials out of the submission.
4. 标定 / calibrate:

```sh
python calibrate/fit.py training.jsonl --game racing --output fitted.json
```

输出是有效观测包络，不是确定的物理规律。按赛道、天气与轮胎条件分别采样；留出后续对局验证。空值表示缺对应动作/运动样本，需补采样或填入自己估计的正数。手动在 `fitted.json` 的 `parameters` 里补入 `safety_margin_m`（你选择的几何边距，米 / chosen geometric margin in metres），并记录你的依据。FPS 的反应时间和赛车的安全边距不由这个简单拟合器识别。
Fits are effective observed envelopes, not identified physics. Separate tracks, weather and tyres and keep held-out matches. Null means missing samples: collect suitable actions or add your own positive estimate. Add `safety_margin_m`（你选择的几何边距，米 / chosen geometric margin in metres） to `parameters` in `fitted.json`, documenting your choice. This fitter does not identify reaction time or safety margins.

5. 运行本地近似环境 / run your local approximation:

```sh
python sim/optimize.py data/racing-parkland.mapdata.npz --params fitted.json --output profile.npz
```

FPS：搜索双方路线/站位，可改成简化自博弈。赛车：搜索行车线/速度表，输出近似时间和能耗。优化完把选中的行为写回 `agent/agent.py`；赛车可将 `profile.npz` 放到 `data/`，从 `weights/profile.npz` 加载速度表。`sim/` 输出不会自动改变策略或平台分数。
FPS searches both sides' routes/positions and can be extended for simplified self-play. Racing searches lines/speeds and estimates time/energy. Transfer chosen behaviour into `agent/agent.py`; racing can copy `profile.npz` to `data/` and load the table from `weights/profile.npz`. Simulator output does not automatically modify the policy or a match score.

6. 打包最小策略和所有地图 / pack the agent and maps:

```sh
python tools/pack.py --output submission.zip
```

`tools/pack.py` 只收集 `agent/*.py`、根设计书 `agent/design.json` 和 `data/*.npz`；写入 ZIP 根目录 `agent.py`、赛车 `design.json`、`weights/*.mapdata.npz`。不会放入 JSON 地图、日志、文档、环境代码或目录条目。ZIP ≤64 MiB、≤64 条目，每份源文件 ≤256 KiB、源文件合计 ≤1 MiB、NPZ 和展开张量各合计 ≤64 MiB。打包器检查常用约束，最终仍以平台准入为准。
The packer collects only `agent/*.py`, `agent/design.json` and `data/*.npz`. It writes root `agent.py`, racing `design.json`, and `weights/*.mapdata.npz`, with no explicit directories. ZIP ≤64 MiB/64 entries; each source ≤256 KiB, combined source ≤1 MiB; NPZ and tensor bytes each ≤64 MiB. It checks common limits; platform admission remains authoritative.

7. 在对应比赛的 Agent 提交页上传 `submission.zip`、发布版本并更新报名版本。看后续本人对局日志，重新标定/优化。
Upload `submission.zip` on the contest Agent submission page, publish the version and update the enrolled version. Repeat calibration using your later match logs.

`init(context)` 从 `context['weights_dir']` 给出的提交根目录定位 `weights/`，用 `np.load(..., allow_pickle=False)`；`act(observation)` 使用已加载数据。所附策略保持上述母版；地图加载与优化结果由学生自行接入。不要在策略里导入 `sim` 或 `calibrate`。
`init(context)` locates `weights/` under the submitted root given by `context['weights_dir']` and uses `allow_pickle=False`; `act(observation)` uses the loaded data. The supplied policy preserves the template above; connect map loading and optimisation results yourself. Do not import `sim` or `calibrate` from the submitted policy.

## 湿地标定示例 / Wet calibration example

`calibrate/wet-training.sample.jsonl` 是一段真实湿地本人观察的脱敏摘录，只留本人位置、前视坡度/曲率、速度、时间、轮胎标签与路面湿度，不含账号、设计书、动作或其它车。它用于演示格式与流程。请换成自己同赛道、同轮胎的湿地或半湿地 training.jsonl；样例不覆盖干地，不能推出干地响应。
The included sample is a sanitized excerpt of real owned wet-match observations: only own position, preview grade/curvature, speed, time, tyre label and wetness, without accounts, designs, actions or rivals. Replace it with your own wet/damp log for the same track and tyres; it cannot identify dry response.

```sh
python calibrate/fit_wet.py calibrate/wet-training.sample.jsonl --output wet-fitted.json
python sim/optimize.py data/racing-parkland.mapdata.npz --params fitted.json --wet-params wet-fitted.json --track-wetness 0.8 --compound soft --output wet-profile.npz
```

先按上文生成 fitted.json、补齐自己的正数估计和 safety_margin_m。第二条命令仅用湿地曲线替换 lateral；其它参数仍来自你自己的标定或估计。把示例日志路径换为 training.jsonl 即可拟合自己的数据。
First generate fitted.json as above and fill missing positive estimates and safety_margin_m. The second command replaces only lateral using the wet curve; other values remain your own fits/estimates. Substitute training.jsonl to fit your own observations.

拟合按赛道长度和胎种分层、再按 track_wetness 分箱；用连续三次本人 XY 位置的外接圆曲率和中间时刻速度计算 v²|κ|，取每箱经验分位数。第一行 preview 在前方 15 m，不能冒充当前位置曲率。本例以横向需求 m/s² 作为有效抓地代理，不能识别真正轮胎摩擦极限。bin-width、min-samples、quantile、min-speed（默认 10 m/s，排除起步/停车片段）和代码中的运动筛选均为可修改的教学采样选择，不是比赛阈值。
The fitter separates track lengths and compounds, bins track_wetness, and takes a sample quantile of v²|κ| from three consecutive own XY positions and the middle speed. The first preview row is 15 m ahead and cannot stand for current curvature. Lateral demand in m/s² is an effective-grip proxy, not an identified tyre friction limit. Bin width, sample minimum, quantile, minimum speed (10 m/s by default to omit launch/stop manoeuvres) and motion filters are editable educational sampling choices, not match thresholds.

输出记录每箱样本数、湿度覆盖与 lateral_mps2；sim 只在有两个以上支持点的湿度区间内线性插值，越界报错，不外推到干地。曲线可能不单调：速度选择、行车线、载荷、温度、磨耗、滑移和碰撞会混杂结果，湿度与抓地的因果关系不能由单局识别。按赛道、轮胎、设计和车况分层，多采几局并留出完整对局验证；不要把单局曲线当成通用规律。样例没有任何引擎真实系数；starter 中的教学估计保持原样。
Output records counts, wetness coverage and lateral_mps2. sim interpolates only within a range supported by at least two points and rejects extrapolation, including dry weather. Curves can be nonmonotonic: speed choice, line, load, temperature, wear, slip and collisions confound observations, so one match cannot identify causal grip response. Separate tracks, tyres, designs and car states, collect more matches and hold out whole matches. These are student empirical values, not engine coefficients; starter teaching estimates are unchanged.


## 地图数据能做什么：赛车

用 `centerline` 的中心线、左右半宽和 `curvature_1pm` 离线优化行车线、速度曲线、弯道入弯限速和刹车点。质点近似下 `v_corner = sqrt(a_lat/abs(curvature))`，制动前向约束用 `v² <= v_corner² + 2*a_brake*distance`；这里的 `a_lat`、制动、加速、速度上限和能量消耗率都需要由你用本人 `training.jsonl` 标定，不是平台模型参数。

`sim/optimize.py` 在赛道宽度内搜索九条平滑横向偏移线，重新计算曲率，再循环传播加速/制动约束，给出近似单圈时间和能耗。安全边距由你选择并用日志检查，不能当成正式越界阈值。最优结果写到 `profile.npz`；读懂后将速度表或横向目标接入自己的 `agent.py`。示例 a 已演示在 `init(context)` 加载地图，在 `act()` 使用按曲率估计的入弯速度。

`pit.entry_s/exit_s`、车道、维修格和限速用于估计到站距离、进站窗口与路线；结合本人圈速、轮胎变化、油量和公开赛制要求比较早停/晚停。`design_limits` 提供每条赛道的轮胎配置、胎压和外倾约束、回收限制；检查 `effective_pressure_floor_psi`，并同时遵守设计书的其他公开规则。扇区/路肩的 authored station 标记与 `length_m` 可能不同；观察 `s` 使用 `length_m` 环绕，别把官方长度直接当作该坐标的周期。

NPZ 与 JSON 一一对应，另有 `centerline` 矩阵、UTF-8 字节数组 `centerline_columns_utf8` 和 `track_length_m`。文字和完整结构存于 `structure_utf8`，数值存于 `i/f/b` 池。只用 `allow_pickle=False` 加载。提交包用 `weights/*.mapdata.npz`，普通 JSON 留在本地。

这是你自己的近似质点环境，忽略真实车辆的许多作用，局部最优不等于比赛最优。用本人日志按赛道、天气和轮胎条件分别校准并留出验证对局，在本地优化完再提交；平台不会提供比赛引擎供本地运行。

## 坡度、海拔与横坡

`centerline` 约每 2 m 一行，已经包含以下三列。`grade_dz_ds` 是几何纵坡（海拔对水平路程的变化率，无量纲，上坡为正）；`z_m` 是海拔（米，与 `self.z` 同一坐标基准，不是离地高度）；`bank_rad` 是横坡角（弧度，右侧路缘更高为正）。

对齐前方路况时，先按 `preview.columns` 找到 `distance_m` 的列索引 `j`，再用 `(self.s + preview.rows[i][j]) % length_m` 找到地图位置，再沿 `s_m` 插值。不要把第一行当成当前位置：它在前方 15 m，之后每 15 m 一行，共 24 行。`preview.columns` 给出列名，宜按名称取列。

`preview.rows.grade` 与 `grade_dz_ds` 描述同一条路的纵坡；观察中的是平滑后的坡度表示（坡角的正弦），不会逐点等于几何导数。公开对照图直接取自一段真实对局的本人观察，未覆盖的位置没有观测点。可用本人日志拟合自己的近似，不把该对照当成完整重建公式。`z_m` 和 `bank_rad` 没有对应的 preview 列；海拔可与本人当前位置的 `self.z` 对照，横坡是地图额外提供的几何量。曲率、左右半宽分别对应同名的 `curvature_1pm`、`half_width_left_m`、`half_width_right_m`；先按前视距离对齐再比较。

[真实观测坡度对照图](/docs/img/racing-grade-comparison.svg)（Parkland，湿地片段；蓝线为地图几何坡度，橙点为实际 preview.grade）。来源：体育规则「可运行的车手合同」的 preview.rows 字段表与「阶段、进站与模型边界」。

## 公开湿地规则速查

以下仅集中已有公开规则；湿度到抓地力的响应须用本人日志拟合，不提供完整动力学曲线。

- **weather / forecast**：weather 每拍更新；forecast 是排位前冻结快照。condition 为 dry/damp/wet；rain_probability（雨险）、rain_intensity（雨强）、track_wetness（路面湿度）均为 0..1，air_temp_c 与 track_temp_c 为摄氏度；不披露未来天气抽样。 来源：[体育规则 · 可运行的车手合同：观测字段](/docs/racing-sporting.zh.md)。

- **condition**：track_wetness ≥0.5 为 wet；>0.05 且 <0.5 为 damp，否则 dry。下雨和路面达到 wet 是不同条件。 来源：[体育规则 · 可运行的车手合同：观测示例说明](/docs/racing-sporting.zh.md)。

- **Low Grip**：low_grip_wetness = 0.5。达到此湿度禁用电能超越资格；damp 或单纯降雨不禁用。安全车、进站、故障与退赛限制仍适用。 来源：[体育规则 · 可运行的车手合同：电能超越模式](/docs/racing-sporting.zh.md)。

- **rain_design**：仅赛前冻结雨险严格大于 40% 时才能启用预提交的 rain_design；没有备用设计则保留原车。它是完整独立设计书，design 和 rain_design 均须通过本站校验并在初始化前封存。 来源：[体育规则 · 比赛流程与实施状态；封存与设计书](/docs/racing-sporting.zh.md)。

- **湿地豁免 / Wet waiver**：只有正赛期间 condition 为 wet（track_wetness ≥0.5）才锁存湿地豁免；damp、排位下雨与预报均不够。否则必须实际使用至少两个不同干胎键：换胎或请求本身不算，装胎后在赛道向前行驶即计入，无需完整一圈或额外最小距离。 来源：[体育规则 · 阶段、进站与模型边界：湿地豁免](/docs/racing-sporting.zh.md)。

- **轮胎选择 / Tyre selection**：pit_compound 仍只允许 soft / medium / hard / null，按 tyres.allocation 的本站映射选胎；没有单独的 wet 动作枚举。null 保留既有目标；尚无目标才用当前胎种。 来源：[体育规则 · 可运行的车手合同：动作表；阶段、进站与模型边界](/docs/racing-sporting.zh.md)。

- **进站请求 / Pit requests**：入站前 pit_request 不锁存：false 会取消，需保持 true 到入口。过入口时冻结本次胎种，后续请求不能取消或改变已开始的服务。 来源：[体育规则 · 阶段、进站与模型边界：进站请求](/docs/racing-sporting.zh.md)。

- **维修区 / Pit transit**：进站不是瞬移。平台接管限速通行和停车换胎，静止服务 2.4 秒；仍须提交合法动作，但油门、刹车和转向不控制该通行。不加油。 来源：[体育规则 · 比赛流程与实施状态；阶段、进站与模型边界](/docs/racing-sporting.zh.md)。

- **停站完成 / Completed stops**：完成通行并换胎、到达出口才增加 self.pit_stops；服务结束但尚未出站不算。换上新胎的磨耗为零。本站胎种映射不是有限套数库存，没有额外耗尽门或共享维修格排队。 来源：[体育规则 · 阶段、进站与模型边界：停站计数与换胎](/docs/racing-sporting.zh.md)。

## What map data can do: racing

Use `centerline`, left/right half-widths and `curvature_1pm` to optimise a racing line, speed profile, corner entry speeds and braking points offline. A particle approximation uses `v_corner = sqrt(a_lat/abs(curvature))` and the braking approach constraint `v² <= v_corner² + 2*a_brake*distance`. Fit lateral acceleration, braking, acceleration, speed cap and energy use with YOUR `training.jsonl`; they are your model parameters.

`sim/optimize.py` searches nine smooth lateral offset lines within the road width, recomputes curvature and propagates circular acceleration/braking constraints. It reports estimated lap time and energy use. Choose and validate your own safety margin; it is not a match penalty threshold. Results are written to `profile.npz`; adapt the speed table or lateral targets into your own `agent.py`. The supplied policy is the original PPT example; connect your map and speed profile in `init(context)`/`act()` yourself.

Use `pit.entry_s/exit_s`, lane, boxes and speed limit to estimate approach distance, pit windows and routes. Compare early/late stops using your own lap times, tyre/fuel changes and the published sporting rules. `design_limits` gives track tyre allocation, pressure/camber constraints and recharge limits. Check `effective_pressure_floor_psi` together with the other public design rules. Authored sector/kerb station labels can differ from `length_m`; observation `s` wraps at `length_m`, so do not substitute the official circuit length as its coordinate period.

NPZ represents the complete JSON, plus a `centerline` matrix, UTF-8 `centerline_columns_utf8` bytes and `track_length_m`. Names/structure use `structure_utf8`; values use `i/f/b` pools. Load with `allow_pickle=False`. Submit `weights/*.mapdata.npz`; keep ordinary JSON locally.

Your particle environment is approximate and omits many vehicle effects. A local optimum is not a match optimum. Calibrate separately by track, weather and tyres, retain held-out matches, optimise locally and submit. The platform does not provide its match engine for local execution.

## Grade, elevation and banking

`centerline` already contains these three columns at approximately 2 m spacing. `grade_dz_ds` is geometric longitudinal grade (elevation change per horizontal distance, dimensionless, positive uphill). `z_m` is elevation in metres in the same coordinate frame as `self.z`, not height above the road. `bank_rad` is banking in radians, positive when the right road edge is higher.

Find the `distance_m` column index `j` in `preview.columns`. Align row `i` to `(self.s + preview.rows[i][j]) % length_m`, then interpolate along `s_m`. The first row is 15 m ahead, not at the car; there are 24 rows spaced 15 m apart. Read column indices from `preview.columns`.

`preview.rows.grade` and `grade_dz_ds` describe the same road's longitudinal slope. The observation uses a smoothed slope representation (sine of the slope angle), so it does not equal the geometric derivative point by point. The comparison plots actual observations from one real match excerpt; uncovered positions have no observation points. Fit your own approximation from your logs rather than treating this comparison as a complete reconstruction formula. Neither `z_m` nor `bank_rad` has a preview column: compare elevation with your current `self.z`; banking is additional map geometry. Curvature and left/right half-widths correspond to the identically named `curvature_1pm`, `half_width_left_m` and `half_width_right_m` columns after distance alignment.

[Measured grade comparison](/docs/img/racing-grade-comparison.svg) (Parkland wet excerpt: blue map geometry, orange actual preview.grade). Source: Sporting rules, “Executable driver contract”, preview.rows field table, and “Phases, pits and model boundaries”.

## Published wet-weather rules

This collects existing public rules. Fit wetness-to-effective-grip response from your own logs; no complete dynamics curve is supplied.

- **forecast**: weather updates each tick; forecast is the frozen pre-qualifying snapshot. condition is dry/damp/wet; rain_probability, rain_intensity and track_wetness are in 0..1; air_temp_c and track_temp_c are Celsius. Future weather draws are not disclosed. Source: [Sporting rules · Executable driver contract: observation fields](/docs/racing-sporting.en.md).

- **condition**: track_wetness ≥0.5 is wet; above 0.05 and below 0.5 is damp; otherwise dry. Rain and a wet track are different conditions. Source: [Sporting rules · Executable driver contract: observation example](/docs/racing-sporting.en.md).

- **Low Grip**: low_grip_wetness = 0.5 disables electrical overtake eligibility at that wetness. Damp conditions or rain alone do not disable it. Safety-car, pit, fault and retirement restrictions still apply. Source: [Sporting rules · Executable driver contract: electrical overtake mode](/docs/racing-sporting.en.md).

- **rain_design**: Only a frozen pre-race rain probability strictly above 40% can enable the pre-submitted rain_design. Without an alternate, keep the original car. Both complete independent books must pass event checks and be sealed before initialization. Source: [Sporting rules · Race flow and implementation status; sealing and design books](/docs/racing-sporting.en.md).

- **Wet waiver**: Only condition wet during the race (track_wetness ≥0.5) latches the wet waiver. Damp, qualifying rain and forecasts do not suffice. Otherwise actually use at least two distinct dry-compound keys: a request or tyre change alone does not count; forward on-track progress after fitting does, without a full lap or extra minimum distance. Source: [Sporting rules · Phases, pits and model boundaries: wet waiver](/docs/racing-sporting.en.md).

- **Tyre selection**: pit_compound remains soft / medium / hard / null, using the event mapping in tyres.allocation; there is no separate wet action enum. Null retains the stored target; use the current compound only if no target exists. Source: [Sporting rules · Executable driver contract: action table; Phases, pits and model boundaries](/docs/racing-sporting.en.md).

- **Pit requests**: pit_request is not latched before entry: false cancels it, so hold true until entry. Entry freezes the compound for this stop; later requests cannot cancel or change service already in progress. Source: [Sporting rules · Phases, pits and model boundaries: pit requests](/docs/racing-sporting.en.md).

- **Pit transit**: A pit stop is not a teleport. The platform manages speed-limited transit and tyre service, with 2.4 seconds stationary; actions must remain legal, but throttle, brake and steering do not control transit. There is no refuelling. Source: [Sporting rules · Race flow and implementation status; Phases, pits and model boundaries](/docs/racing-sporting.en.md).

- **Completed stops**: self.pit_stops increments at exit after transit and tyre replacement; ending service before exit is insufficient. Fresh tyres have zero wear. Event compound mappings are not finite set inventories; there is no additional exhaustion gate or shared pit-box queue. Source: [Sporting rules · Phases, pits and model boundaries: stop counting and tyre replacement](/docs/racing-sporting.en.md).

