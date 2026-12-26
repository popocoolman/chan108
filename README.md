# chan-fusion —— 纯K线缠论个股分析

将两个开源缠论项目的**个股分析能力**取长补短、融合为一个只做K线结构分析的独立项目：
以 `chan.py` 的严格结构引擎为骨架，以 `czsc` 的量化笔力度、多笔形态、决策区域与量价/指标信号为血肉，
对给定个股输出 **位置 / 类型 / 机会 / 风险** 四维结构报告。

> 本项目的分析对象只有 K 线（OHLCV），不接入交易执行、不生成实盘委托指令。
> 报告中的价位均为**结构参考位**，不构成任何交易建议。
>
> 文中出现的 `.audit/...` 为本地审计/验证记录（未随仓库公开），仅供开发时自查；公开文档与截图见下文「108 课原文」与「界面截图」。

## 融合来源

| 能力 | 来自 | 说明 |
| --- | --- | --- |
| 包含关系处理、分型、笔（严格笔/缺口成笔/端点峰值校验） | chan.py | `ChanEngine.feed` 严格因果逐根推进 |
| 线段（特征序列分型，含缺口/非缺口、左侧线段处理） | chan.py | `build_segments` |
| 中枢（ZG/ZD/GG/DD/ZZ，扩展合并、中枢内线段判定） | chan.py | `build_pivots` |
| 笔级别 / 线段级别 1、1p、2、2s、3a、3b 买卖点 | chan.py | `build_bs_points` + 力度背驰 |
| 线段支撑/压力趋势线 | chan.py | `TrendLine`（当前线段内外两侧） |
| 笔的量化力度：SNR、R²、斜率、角度、加速度、MACD 面积/峰值 | czsc | `Bi` 属性 + 14 种力度因子 |
| 笔背驰、MACD 面积背驰、底部/顶部背驰 | czsc | `zdy_macd_bc` / `tas_macd_bc` 移植 |
| 笔结束辅助（三连阳/阴、长影线、MACD 收敛、快速反向突破） | czsc | `cxt_bi_end_V230104/224/312/815` 移植 |
| 均线辅助二买/二卖、三买/三卖、强笔浅回撤趋势跟随 | czsc | `cxt_second_bs_V230320`、`cxt_third_bs_V230318`、`cxt_bs_V240526/527` 移植 |
| 三笔/五笔/七笔形态、区间震荡、中枢形态/空间、双中枢、对称中枢 | czsc | `cxt_three/five/seven_bi`、`cxt_range_oscillation`、`zdy_zs*`、`cxt_double_zs`、`byi_symmetry_zs` 移植 |
| 决策区域（分型区域、高低点档位、放量笔） | czsc | `cxt_decision_V240526/612/613/614` 移植 |
| 量价（梯量/缩量、高量柱/低量柱、窗口能量分层） | czsc | `vol_ti_suo`、`vol_gao_di`、`vol_window` 移植 |
| 指标状态（DIF 三层、BOLL 斐波那契强弱、KDJ 极值、RSI 超买超卖、TD9/TD13） | czsc + chan.py | `tas_dif_layer`、`tas_boll_power`、`tas_kdj_evc`、`tas_rsi_base`、`Demark` |
| 支撑压力（分型密集、关键重叠K线、顺畅笔分型、筹码峰、AMV、缺口） | czsc + chan.py | 统一聚类为支撑/压力带 |
| 筹码分布（三角形分布、POC、获利盘、70%集中度） | czsc | `chip_distribution_triangle` |
| 多级别共振（中枢重叠、区间套、大中枢小停顿、MACD 共振） | czsc + chan.py | `resampler` 重采样后多级别联立 |

所有 czsc 信号均为 Rust 源码语义的 Python 移植（`crates/czsc-signals/src/*.rs`），
并在 `signals.py` 中注明对应的上游函数名；`structure.py` 中的多笔形态函数同样注明来源。

## 目录结构

```
chan_fusion/
├── chan_fusion/
│   ├── config.py            # ChanConfig / BSPointConfig（安全强类型配置，替代 chan.py 的 exec 配置）
│   ├── loaders.py           # 通达信本地 .day / CSV / AkShare 数据加载
│   ├── pytdx_loader.py      # pytdx 联网行情：一服务器一线程、800根/页翻页取尽全历史、批量并行
│   ├── cli.py               # 命令行：analyze 单股分析（多级别递归链）/ scan 批量扫描
│   ├── core/                # 纯结构引擎
│   │   ├── enums.py         # Freq / BspType / TrendRegime / SignalCategory ...
│   │   ├── models.py        # RawBar / MergedBar / FX / Bi / Seg / ZS / BSPoint / 报告模型
│   │   ├── indicators.py    # MACD/BOLL/RSI/KDJ/CCI/ATR/TNR/Demark/筹码/AMV/曲率
│   │   ├── engine.py        # ChanEngine（feed 逐根因果 + finalize 构建全结构）
│   │   ├── resampler.py     # 多周期K线合成（A股交易时段）
│   │   ├── data_quality.py  # K线质量/活跃度检查
│   │   └── time_utils.py
│   └── analyzers/           # 个股分析层
│       ├── context.py       # AnalysisContext：统一只读视图 + 缓存（筹码/支撑压力）
│       ├── position.py      # 【维度1 位置】
│       ├── structure.py     # 【维度2 类型】+ 多笔形态移植
│       ├── signals.py       # 信号提取（chan.py BSP + czsc 信号移植）
│       ├── opportunity.py   # 【维度3 机会】
│       ├── risk.py          # 【维度4 风险】
│       ├── propagation.py   # 小→大逐级传导 / 大→小约束 / 区间套确认
│       ├── recursive.py     # 递归构造链：次级别线段→父级笔/段/中枢（含前/尾段回退与覆盖统计）
│       ├── parent_child.py  # 父级—次级递归校验（次级别走势类型/背驰/中枢构成/区间套）
│       ├── level_influence.py # 六级别父级—次级互相影响（约束/联动/区间套链/小转大）
│       ├── associativity.py # 第33/36课 结合律动态重组（候选枚举+统一校验+统一评分选优）
│       ├── multi_level.py   # 多级别联立报告（传导链+约束+共振+快照）
│       ├── scoring.py       # 综合倾向、净分、完全分类边界
│       ├── formatter.py     # Markdown / 文本报告
│       └── analyzer.py      # StockAnalyzer 总入口
├── tests/                   # 基于真实通达信日线 + 真实1分钟数据的验证
│   └── data/sh600519_1m.csv # 真实1分钟行情快照（TDX，2400根/10交易日）
└── pyproject.toml
```

## 108 课原文（Markdown）

`docs/108/` 收录《缠中说禅：教你炒股票 108 课》全文，按原课程编号拆成 `lesson-001.md` … `lesson-108.md`，
目录见 [docs/108/README.md](docs/108/README.md)。每课保留原博客发布时间；PDF 页码、水印已清理，
段落重新排版，正文文字未改动；整理脚本为 `tools/export_lessons_md.py`。
原文版权归缠中说禅（李彪）所有，仅供学习研究，可与下文「108课原文规则实现」逐条对照。

## 界面截图

Web 面板为零额外依赖（Python 标准库 HTTP 服务 + 原生 Canvas，无外部 CDN），
启动：`python web/server.py --port 8765 --open`。截图为本地页面，行情来自 pytdx 真实数据（截至 2026-12-24）。

![日线交易决策 + 父子双图（sz002565）](docs/screenshots/web-trade-view.png)

*图 1：日线交易决策面板 + 日线 / 60 分钟父子双图（sz002565，默认加载页）*

![右侧结构卡片](docs/screenshots/web-sidebar-cards.png)

*图 2：右侧结构卡片——递归构造链、结合律动态重组（默认分解 / 候选 / 重组结果 / 替代候选）*

![单级别视图](docs/screenshots/web-single-level.png)

*图 3：单级别视图——分型 / 笔 / 线段 / 中枢 / 买卖点叠加层、成交量与 MACD，右侧为结合律重组卡片*

![次级周期切换为 30 分钟](docs/screenshots/web-child-30m.png)

*图 4：次级周期切换为 30 分钟（第 61/89 课示例口径），父子双图联动缩放*

## 四维分析口径

1. **位置（Position）**：现价相对当前中枢（above_gg / above_zg / upper_half / lower_half / below_zd / below_dd）、
   相对当前线段与趋势线、相对未完成笔；价格/EMA20乖离分位、DIF 三层、BOLL 位置与强弱、
   筹码获利盘/POC/集中度、AMV 资金成本、多源合成的支撑/压力带与盈亏空间比、未回补缺口。
2. **类型（Type）**：走势类型（上涨趋势/下跌趋势/中枢盘整/对称中枢震荡/单边上涨/单边下跌/转折博弈/结构不足）、
   线段内中枢数、三笔/五笔/七笔形态、区间震荡、中枢形态与空间、笔通道、顶底重合、均线排列/粘合、
   BOLL 状态、曲率、TNR、波动率分位、阴跌/小阳趋势、最后一笔的量化质量。
3. **机会（Opportunity）**：汇总多头结构信号（BSP、背驰、笔结束、二/三买辅助、形态、量价、突破等），
   按「结构强度×0.80 + 多类别共振(上限16) + 走势类型倾斜 + 环境修正」综合评分；给出核心驱动、结构参考区、防守位、目标位与盈亏比。
4. **风险（Risk）**：汇总方向性空头/警示信号（卖点、顶背驰、破位、形态等），按与机会完全对称的公式
   「结构强度×0.80 + 多类别共振(上限16) − 走势类型倾斜 − 环境修正」评分；给出风险评分/等级、首要风险、失效位与重绘风险标记。
   - **同源对称、不重复扣分**：机会评分不再二次乘 `risk_score`；`net_score = 机会评分 − 风险评分`。
   - **不确定性单列**：虚拟笔/线段未确认/数据质量等 `structure_risk`、`data_risk` 提示保留在风险清单中展示，
     但不计入方向性风险评分与共振加成；`warning` 方向信号按 0.85 折价计分。
   - **环境修正对称**：BOLL 2.764σ 极值、RSI6 极值、筹码获利盘、中枢 DD/GG 位置等合成 [-12,12] 的 `context_bias`，
     机会加 `+bias`、风险加 `-bias`，同一环境条件只修正一次。

另输出 **完全分类边界**（中枢/笔/线段/买点/缺口/失效位对应的上下边界条件）与 **多级别共振**（区间套、中枢重叠等）。

## 多周期共同分析（1m / 5m / 15m / 30m / 60m / 日线）——双向逐级影响

缠论的多级别不是"各周期并行打分"，而是**双向逐级影响**：
**小→大**：1m 的转折逐级传导到 5m → 15m → 30m → 60m → 日线（小级别K线合成大级别K线，大级别未完成笔随小级别实时更新）；
**大→小**：大级别的方向、中枢、买卖点约束小级别（区间套定位、大级别空头时小级别多头只按反弹对待）。

本项目按此语义实现：

- **逐级递归合成**：`1m→5m→15m→30m→60m→1d` 每一级都由**上一级**合成（`resample_bars`，A股时段感知），
  并保留**进行中的大级别K线**（`drop_unfinished=False`），因此小级别最新走势会实时改变大级别最后一根K线与未完成笔；
  快照用 `last_bar_complete` 标明该级最后一根K线是"完整"还是"进行中"。
- **小→大逐级传导**（`propagation_chain`）：对每对相邻级别判定小级别的新鲜转折信号（BSP/背驰/笔结束）
  是否已传导到大级别（大级别未完成笔已转向 / 大级别同步出现同向信号），给出传导深度 `transmission_depth`
  （自最小级别起连续同向确认的级数）与 `小转大预警`（最小级别转折 + 最大级别当前笔力度衰减）。
- **大→小约束**（`top_down_constraints`）：最大级别的走势类型/倾向/中枢位置/当前笔方向，对每个小级别给出
  `restrict_long / support_long / neutral` 约束（如"日线空头延伸：1m 多头信号仅按反弹对待（逆大级别）"）；
  同时给出与上一级"顺/逆"关系。
- **区间套定位**（`qjt_confirmations`）：大级别新鲜买卖点是否得到更小级别同向信号确认（"区间套确认"）或待确认。
- 另含：多级别倾向排列、多级别中枢重叠（最大公共重叠区间）、中枢嵌套、大中枢小停顿、MACD 零轴共振、每级快照。
- **日线补充**：1m 数据通常只有数周，直接由分钟合成的日线样本不足；可用 `extra_level_bars={Freq.D: 日线bars}`
  （或 CLI `--daily-tdx sh600519`）注入本地通达信真实日线长历史，实现 `1m/5m/15m/30m/60m/1d` 六级共同分析。
- **数据来源**：
  - `load_tdx_minute(code, freq="1m"|"5m")` 读取本地通达信 `minline/*.lc1`、`fzline/*.lc5`（本地仅存 1m/5m，15m/30m/60m 由重采样得到）；
  - CSV（`--csv` + `--freq 1m`，列 `dt/open/high/low/close/volume/amount`）；
  - AkShare（`--akshare` + `--freq 5m` 等，需网络）。

```python
from chan_fusion import Freq, StockAnalyzer, dataframe_to_bars, load_csv, load_tdx_day

mdf = load_csv("sh600519_1m.csv", freq="1m", symbol="sh600519")
ddf = load_tdx_day("sh600519", last_n=500)
report = StockAnalyzer().analyze_df(
    mdf, symbol="sh600519", freq="1m", multi_level=True,
    levels=["1m", "5m", "15m", "30m", "60m", "1d"],
    extra_level_bars={Freq.D: dataframe_to_bars(ddf, freq=Freq.D, symbol="sh600519")},
)
ml = report.multi_level
print(ml.composite_view)          # 综合多级别结论
print(ml.propagation_chain)       # 小→大逐级传导链
print(ml.top_down_constraints)    # 大→小约束
print(ml.qjt_confirmations)       # 区间套确认/待确认
```

```bash
python -m chan_fusion.cli analyze --csv sh600519_1m.csv --symbol sh600519 --freq 1m \
    --last 0 --levels 1m,5m,15m,30m,60m,1d --daily-tdx sh600519 --multi-level --out report.md
```

> 与源项目对照（实际代码核对）：
> - `chan.py`：`CChan(lv_list=[...])` 提供多级别加载与父子K线对齐（`sup_kl/sub_kl_list`），
>   `quick_guide.md`「更新小级别触发大级别重算」+ `Debug/strategy_demo3.py` 给出"1m 合成 5m、小级别更新后重载快照重算全部级别"的机制；
>   区间套只在 README 以自定义策略示例说明（用 `chan[lv+1]` 取次级别买卖点），开源仓库中没有内建跨级别信号或自动递归传导。
> - `czsc`：`CzscSignals::update_signals → advance_kas` 用 `BarGenerator` 逐级合成高周期并只对 `changed_freqs` 增量 `CZSC.update_bar`
>   （含未完成K线更新），实现小→大；大→小由跨级别联立信号实现：`cxt_zhong_shu_gong_zhen_V221221`（大小级别中枢共振）、
>   `cat_macd_V230518/520`（高低级别 MACD 联立）、`cxt_intraday_V230701`（30m 日内走势分类）、`zdy_vibrate_V230406`（大级别中枢+小级别停顿）。
> - 两者都没有完整的"双向逐级影响引擎"（逐级传导判定 + 小转大预警 + 大级别约束量化 + 区间套自动确认）；本项目在融合层补齐。

## 日线交易决策视图（trade_view，交易员视角）

面向实际交易决策，回答三个问题：**日线最新 K 线处于日线缠论结构的哪一段**、**空仓现在是否值得买（在哪买、止损/目标/盈亏比）**、**持仓该持有/减仓/卖出（守哪、破哪清仓）**；并用 60 分钟子级与周/月辅助做父子联合判断。实现位于 `chan_fusion/analyzers/trade_view.py`（`build_trade_view`，契约见 `.audit/trade_view_design.md`），Web 顶部「日线交易决策」面板与 `GET /api/trade_view` 即其入口。

- **结构定位与父子联合**：`structure_now` 给出阶段（底部构造中/下跌段中/下跌段反弹中/中枢震荡中/上升段中/上升段中的回调/顶部构造中）、最新笔/线段/中枢/分型、近端背驰与买卖点（陈旧信号按 `as_of` 过滤，不混入 2011/2015 旧买点）；`joint` 汇总日线父级 + 60m 子级（确认/未确认/背离）+ 周/月辅助（仅作参考，不覆盖日线结论），并给出**关键失效位**（低于现价，跌破结构转弱）或**关键转强位**（高于现价，站上视为下跌/调整结束）。
- **空仓决策**：`worth_buying=yes/conditional/no` 与 `verdict=buy_now/buy_on_pullback/wait_confirm/avoid`；计划给出入场区、止损、目标（≤3 个，由近到远升序；排除 60m 等子级位，上限现价 1.6 倍）、盈亏比、触发条件与失效条件。**不追高**：现价高于入场区上沿 1% 以上只给 `buy_on_pullback`（等回踩确认），不给 `buy_now`；`buy_now` 必须现价在入场区内且未跌破失效位。下跌段出现底背驰/一买时不直接 `avoid`，降级为 `wait_confirm`（低点当天等确认），风险分仍如实反映大级别偏空。
- **持仓决策**：`hold/reduce/sell/stop_out/take_profit`；`defend` 为近端防守位（优先近端 3–5 日低点/分型，避免把远端笔低点当防守位）、`hard_stop` 为清仓位；卖出触发按「跌破/反抽」给出具体价位，成本分档（有持仓成本时）给出减仓/清仓/止盈建议。
- **验证**：`tests/test_trade_view.py`（合成 K 线不变量 + 真实关键时点回归）；历史时点回放统计见 `.audit/trade_view_validation.md`（4 标的、2024-01 起每 5 个交易日、后续 5/10/20 日收益）；Web 联调与截图见 `.audit/web_trade_view.md`。
- **回放验证结论（冻结版 `c0e7965b`，4 标的 896 个时点）**：32 个关键时点 0 违规（12/12 期望通过，含 002565 10-28 底背驰降级 wait_confirm、12-03/10-30 回踩区与止损收窄、002104 12-15 由 sell 降为 reduce、601318 12-24 buy_now 区间含现价）；全量 896 行中 62 行（6.9%）非关键时点残留（59 行「跌破 — 清仓」占位 + 3 行月线 ZG 过远）、41 行 invalidation 与结构方向相反，均不影响关键/当前时点，列为下一轮文案与取位健壮性修复；陈旧信号检查通过（无 2015 旧买点混入近端决策）。统计校正信号：`buy_on_pullback` 最健康（A 20 日 +3.40%/胜率 54.8%；B +3.24%/50.0%）；`buy_now` 偏负（A -0.85%/32.2%；B -2.45%/28.1%，92%~98% 发生在 bottoming，`rr<1.5` 最差）；`sell` 5 日略优但 20 日不输持有（多例卖在起涨前）；`avoid` 是短期风控（`downtrend_bounce` 有效）。下一轮优先：bottoming 收紧/禁用 `buy_now`、`sell` 仅在破位/下跌段确认、回踩区上沿不写「已进入回踩区」。

Web 页面默认加载即调用 `GET /api/trade_view?symbol=sz002565&freq=1d&child=60m`（日线全历史；60m 按当前线段/笔起点前推 20 根日线 buffer 的按需窗口取数，30m 可选辅助；周/月由日线重采样），复用日线+60m 双图；旧 `/api/chart`、`/api/parent_child` 保持兼容。

### 纯决策 API：`GET /api/decision`（decision-api/v1）

程序化调用入口：直接输入代码 → 服务端加载最新 K 线（日线全量 + 60m/30m 按需窗口 + 周/月重采样）→ 返回 ①结构定位 ②空仓视角 ③持仓视角 ④父子联合。与 `/api/trade_view` 同一计算路径，但默认**不带 chart 序列化负载**（响应约 50KB vs 1.7MB），适合程序化/自动化调用。

- 请求：`GET /api/decision?symbol=002565[&refresh=1][&chart=1][&child=60m][&child_aux=30m|none][&child_last=N][&aux_last=N]`；`refresh=1` 跳过 pytdx 15 秒缓存强制拉取最新 K 线；`chart=1` 附带日线+子级图表序列化（体积大，一般不用）。
- 响应：`{ok, version, symbol, freq, freq_zh, as_of, refreshed, decision, trade_view, meta:{timings, data_sources, lightweight, module_ready, ...}}`；`decision` 内即四模块：`structure`（结构定位，= `structure_now`）、`empty_position`（空仓视角：worth_buying/verdict/score/plan）、`holding`（持仓视角：action/defend/hard_stop/sell_triggers）、`joint`（父子联合：alignment_zh/conclusion/keys），另有 `headline`、`risk_notes`、`window`。`trade_view` 为完整原始视图（含全部字段，便于扩展取用）。
- 错误：`freq≠1d` 返回 400 与中文提示（决策 API 仅支持日线父级）；代码无数据返回 400。

## 108课原文规则实现（读原文后的校验与补全）

通读《缠中说禅：教你炒股票108课》后，对原项目逐条校验并补齐以下原文结构规则（`chan_fusion/analyzers/chan_rules.py`）：

| 原文课程 | 规则 | 实现与输出 |
| --- | --- | --- |
| 第91课 笔定理 | 当下必落在确定方向笔中，位置只有「分型构造中(0) / 分型确认延伸中(1)」，四状态 `(1,1)/(1,0)/(-1,1)/(-1,0)` 且转移受限 | `compute_bi_state`、`bi_state_relation`；写入 `TypeReport.bi_state`、多级别 `bi_state_relations` 与「笔状态表里关系」表；跨级别过滤（未病/欲病/已病） |
| 第18/20课 中枢与趋势 | 趋势中枢间不得有任何瞬间波动重叠；中枢中心定理二（后GG<前DD 下跌延续、后DD>前GG 上涨延续、波动重叠则形成高级别中枢） | `classify_regime` 按定理二严格判定趋势；`zs_relation` 输出 `TypeReport.zs_relation` |
| 第33课 中枢延伸 | 延伸不能超过5段（6段延伸+形成3段=9段）即构成更大级别中枢 | `ZS.extension_count / is_level_upgraded / upgrade_bounds()`；`TypeReport.zs_level_upgrade` 与分类边界 |
| 第92课 中枢震荡监视器 | 震荡中轴 Z=(ZD+ZG)/2，次级震荡中轴 Zn；Zn 在 Z 上偏强、下偏弱；Zn 超越 A/B 关注变盘；超过9个 Zn 次级别升级 | `zs_monitor`；`PositionReport.pivot_monitor` 与中枢震荡强弱信号 |
| 第77课 缺口 | 缺口分类：未回补=突破性(强势)；回补后创新高/新低=中继性(平势)；回补后不创新高/低=衰竭性(弱势)；盘整内=普通缺口 | `classify_gaps`；`PositionReport.gap_classification` 与突破/衰竭缺口信号 |
| 第38-40课 同级别分解 | 走势分解为同级别 Ai，Ai 与 Ai+2 比较盘整背驰；盘整背驰按方向机械买卖；Ai+3 与前高/前低关系决定持有/观望；A0+…+At=B1+B2 换档 | `same_level_decomposition`；`TypeReport.same_level_decomposition` 与同级别分解背驰信号 |
| 第27/37/53课 背驰 | 第一类买卖点区分「趋势背驰 / 盘整背驰」；趋势背驰须至少两个同向不重叠中枢且 c 段创新高/新低；盘整背驰为第一个中枢后的背驰 | `build_bs_points` 写入 `BSPoint.divergence_kind / zs_cnt_before`；信号描述、评分与元数据区分 |
| 第29课 背驰-转折定理 | 背驰后三种演化：仅触及最后中枢DD→最后中枢级别扩展；回到中枢→更大级别盘整；形成反向新中枢/三买三卖→反趋势 | `classify_divergence_evolution`；`TypeReport.divergence_evolution` 与分类边界 |
| 第61课 区间套 | 大级别背驰段逐级进入次级别定位；小级别必须创新高/新低；力度扩张则背驰段不成立 | `build_top_down` 区间套判定输出「确认 / 待确认 / 不成立」 |
| 第89/90/99课 中阴阶段 | 背驰后必先形成次级别中枢；中阴中枢落在前走势最后中枢内为健康、回到更早中枢为不健康；低级别中阴看高2~3级 BOLL 收口；超强区域转向辅助 | `classify_zhongyin`、`boll_bandwidth_percentile`；`TypeReport.zhongyin_state`、多级别 `zhongyin_hint` |
| 第82课 分型力度 | 第三根跌破第一根底=最强；第二根长上影/长阴且第三根不能收在第二根区间一半=力度较大；含包含关系=犹豫 | `_build_fx` 力度分级与 `FX.power_reason` |
| 第78课 线段标准化 | 线段极值不在端点时，按端点标准化为无内部结构的基本部件 | `Seg.raw_high / raw_low / extremum_at_endpoint` |
| 第44课 小背驰-大转折 | 小级别背驰引发大级别转折的必要条件：大级别最后次级别中枢出现第三类买卖点 | `small_to_large_warning` 中给出必要条件是否满足 |
| 第103课 防狼术 | MACD 黄白线（DIF/DEA）均在0轴下方为空头主导，必须回避 | `chan_macd_zero_below / chan_macd_zero_above` 信号 |
| 第24/25课 标准背驰 | 趋势背驰以「C段MACD柱子面积 < A段面积」比较，且B段中枢应把黄白线回拉到0轴附近 | 背驰默认 `macd_algo=full_area`（全段同向柱面积）；第1类买卖点 `features.macd_zero_pullback / dif_pullback_ratio`，报告标注“黄白线回拉0轴/回拉不足”并微调评分 |
| 第33课 中枢升级生效 | 9段延伸构成更大级别中枢后，位置/走势类型按升级后区间判定 | `ZS.effective_zd/zg/zz`；位置中枢区域、距ZD/ZG、走势类型（9段升级后按更大级别中枢盘整）均生效，并输出 `chan_zs_level_upgrade` 信号 |
| 第33/36课 多义性与结合律 | 中枢延伸多义性；a、c可吸收为相邻中枢波动；A、B连接段可为缺口；不同级别显微镜释义 | `multi_interpretation` 输出到类型报告与 Web（结合律重排/级别释义/延伸边界） |
| 第40课 同级别分解自动换档 | 最近3段以上线段被上一级别递归线段覆盖（A0+…+At=B1+B2）时切换分解级别 | `same_level_decomposition` 自动换档到递归线段（保留本级别分解摘要） |
| 第92课 楔型监视 | Zn连续抬高但未突破B(ZG)为上升楔型诱多，连续走低未破A(ZD)为下降楔型诱空 | `zs_monitor.wedge` 与 `chan_zs_wedge_up / chan_zs_wedge_down` 信号 |
| 第101课 中阴后一二类失效 | 中阴状态结束后只存在第三类买卖点与中枢震荡买卖点，不再存在第一、二类买卖点 | 中阴中枢后出现同向三买/三卖即判定中阴结束；此后的一/二类买卖点在报告中降级标注并折价；回测默认过滤（`filter_post_zhongyin`） |
| 第46课 每日走势分类 | 一天4小时=8根30分钟K线；3根相邻30分钟重叠为日中枢；8根内形成1个/2个/没有中枢；两中枢不重叠时第4/5根30分钟为单边区间；按收盘相对中枢与当日高低点定强弱；没有中枢=最强单边 | `classify_daily_from_30m`、`classify_day_bars`；`AnalysisReport.daily_from_30m`（最新交易日分类 + 近期表）；CLI `--multi-level`、Web 日线图与父子联立报告（含 Web 默认 1d/30m 视图）自动用 30 分钟K线计算 |
| 第93课 笔状态(1,0)/(-1,0)与力度 | 当下必在确定方向笔中；(1,0) 表示向上笔结束、分型构造中；之后只有两种选择：转折为反向 (1,1) 或延续为向下笔；比较区间上下两段同向笔力度给见顶/见底信号 | `classify_bi_state_10`（依托第91课笔状态表里关系）；`lesson_rules.bi_state_10`；回测可选过滤 (1,0) 买点（`--lesson-filter 93`） |
| 第106课 均线系统轮动 | 均线 5/13/21/34/55/89/144/233；按本次反弹（低点）以来未曾攻克的最小周期均线分 9 类；第9类最强（不一定在所有均线之上）；长期均线 89/144 判牛熊 | `classify_ma_rotation`（9类 + 锚定低点 + 各均线站上状态 + 长期均线）；`lesson_rules.ma_rotation`；回测可选过滤第7类买点（`--lesson-filter 106`） |
| 第107课 趋势形成与反转 | 上升趋势形成=第一中枢后出现第三类买点并形成非背驰类向上；下降趋势反之；未扭转前可持有，扭转（反向第三类买卖点/背驰）即“被反回来” | `classify_trend_formation`（上升/下降、有效趋势 `active`、`ended_by/superseded`）；`lesson_rules.trend_formation`；回测可选过滤上升趋势中的买点（`--lesson-filter 107`） |
| 第108课 底部/顶部构造 | 第一类买点→所引发中枢→首个第三类买卖点前为底部构造；先三卖=构造失败、先三买=构造完成；底分型区间 [low, high]：收盘破 low 失败、站住 high 成功，区间内不买 | `classify_bottom_construction`、`classify_top_construction`、`classify_bottom_top`；`lesson_rules.bottom_top` |
| 第102/108课 月线级别 | 高级别需要长历史，600根日线重采样月线样本不足 | CLI `--tdx ... --multi-level` 通过 pytdx 直接获取真实周/月线（600周/240月），多级别报告包含 1M 走势演化 |

> 中枢合并模式：默认 `zs_combine_mode="zs"`（与 chan.py 一致，按 ZG/ZD 重叠合并）；
> 若需严格按第20课定理二把「波动区间重叠但中枢区间不重叠」也合并为高级别中枢，
> 可配置 `ChanConfig.from_dict({"zs_combine_mode": "peak"})`。

## 安装与使用

要求 Python ≥ 3.11，依赖 `numpy`、`pandas`（可选 `akshare`、`pytest`）。

```bash
cd chan_fusion
pip install -e .            # 或直接以 PYTHONPATH 方式运行
```

### Python API

```python
from chan_fusion import StockAnalyzer, load_tdx_day

df = load_tdx_day("sh600519", last_n=600)          # 读取本地通达信真实日线
report = StockAnalyzer().analyze_df(
    df, symbol="sh600519", freq="1d", multi_level=True
)
print(report.to_markdown())                         # 或 report.to_text() / report.to_dict()
```

也可以直接传入 `RawBar` 序列：

```python
from chan_fusion import StockAnalyzer, dataframe_to_bars

bars = dataframe_to_bars(df, freq="1d", symbol="sh600519")
report = StockAnalyzer().analyze(bars, symbol="sh600519", freq="1d")
```

配置覆盖（避免 chan.py 的 `exec` 配置方式）：

```python
from chan_fusion import ChanConfig, StockAnalyzer

cfg = ChanConfig.from_dict({"bi_strict": True, "divergence_rate-buy": 0.85, "zs_combine": True})
analyzer = StockAnalyzer(config=cfg)
```

### 命令行

```bash
# 单股分析（本地通达信 / CSV / AkShare）
python -m chan_fusion.cli analyze --tdx sh600519 --last 600 --multi-level
python -m chan_fusion.cli analyze --tdx sh600519 --multi-level --out report.md
python -m chan_fusion.cli analyze --csv kline.csv --symbol 600519 --freq 1d --json
python -m chan_fusion.cli analyze --akshare 600519 --last 500

# 分钟级：1m/5m/15m/30m/60m/1d 六级共同分析（日线由本地通达信补充长历史）
python -m chan_fusion.cli analyze --csv sh600519_1m.csv --symbol sh600519 --freq 1m \
    --last 0 --levels 1m,5m,15m,30m,60m,1d --daily-tdx sh600519 --multi-level --out report.md
python -m chan_fusion.cli analyze --tdx-minute sh600519 --freq 1m --last 0 --multi-level

# 批量扫描本地通达信日线（仅股票：沪市 60/68，深市 00/30）
python -m chan_fusion.cli scan --last 400 --min-bars 120 --workers 4 --top 30
python -m chan_fusion.cli scan --limit 200 --sort opportunity --out scan.csv
```

安装后也可直接使用 `chan-fusion` 命令。

> `--tdx ... --multi-level`（日线/周线基础周期、联网数据源）会额外通过 pytdx 获取真实周线（600根）与月线（240根），
> 解决 600 根日线重采样月线样本不足的问题，使多级别联立包含 `1M`（第102/108课从月线看中期演化）。
> 本地数据源（`--data-source local`）不联网，仍只按重采样构建高级别。

### Web 可视化（K线 + 缠论结构 + 父级/次级双图）

`web/` 目录提供一个零额外依赖（Python 标准库 HTTP 服务 + 原生 Canvas，无外部 CDN）的可视化页面：

```bash
cd chan_fusion
python web/server.py --port 8765 --open     # 或浏览器打开 http://127.0.0.1:8765/
```

页面能力：
- **父子级别双图（默认开启）**：上方父级别（默认日线，pytdx 全量行情），下方次级别（默认 **60 分钟**，按相邻递归阶梯 `1d←60m←30m←15m←5m←1m`；可在顶部「次级周期」切换为 1m/5m/15m/30m/60m/日线/周线/月线，选 30 分钟等非相邻周期时走**显式次级别即时递归**，兼容第61/89课“日线次级别取30分钟”的示例口径，父级全历史保留），
  父级别图用绿色区间高亮当前选中的父级别买卖点对应的笔/线段范围，次级别图自动缩放到该区间并标注次级别背驰/买卖点；
  右侧「父级—次级递归」卡片显示联动结论、父级别买卖点列表（可点击切换/在父图上点买卖点标记切换）、次级别背驰与确认状态、递归链；
  右侧「六级别父级—次级互相影响」卡片同时展示 1m/5m/15m/30m/60m/日线 各级别状态、相邻父子级别约束与联动、区间套链、小转大与大→小约束；
- **K线主图**：蜡烛图（红涨绿跌）+ 成交量 + MACD(12,26,9)（单级别模式），支持滚轮缩放、拖拽平移、双击/按钮重置、十字光标与悬浮明细；
- **缠论叠加层**（均可勾选开关）：分型（顶/底及力度）、笔（虚拟笔虚线）、线段（未确认虚线）、
  笔级/线段级中枢（ZG/ZD 区间 + DD/GG 虚线 + 段数标签）、买卖点（B1/B2/B3a…、S1/S2/S3b…，线段级带圆环，同K线多信号自动错开）、线段支撑/压力趋势线；
- **数据与周期**：股票代码输入/本地通达信代码联想；所有周期优先通过 **pytdx** 联网获取真实行情
  （1m/5m/15m/30m/60m/日/周/月），失败时回退本地通达信日线/分钟或 `sh600519` 真实 1 分钟快照；
- **交易时段每 1 分钟自动刷新**：`GET /api/session` 返回 A 股交易时段状态（周一至周五 09:25-11:30 / 13:00-15:00 为交易中）；顶部「自动刷新」状态按钮在交易中每 60 秒以 `refresh=1` 重新拉取最新 K 线（`/api/trade_view`、`/api/parent_child`、`/api/chart` 均支持 `refresh=1` 跳过 pytdx 15 秒缓存与 300 秒服务端多级别缓存）并重算缠论结构，原地更新图表（保留缩放/拖动位置，贴右端时随新 K 线右移）、交易决策面板与右侧结构卡片；非交易时段暂停；连续 3 次 `as_of` 未变（节假日/数据源未更新）自动退避为 5 分钟；点击按钮可开关（localStorage 记忆）。
- **右侧面板**：综合倾向、机会/风险评分条、结构元素计数、父级—次级递归、最新笔/线段/中枢/分型/买卖点、
  最新信号与完全分类边界；点击快捷股票芯片即可切换。
- **108课规则状态卡片**（结构信息）：展示第91课笔状态与下一步、第20课中枢关系、第33课中枢延伸/9段升级（升级后按 `effective_zd/zg` 区间显示）、
  第38-40课同级别分解（当前级别/自动换档与规则）、第33/36课走势多义性（结合律重排/级别释义/延伸边界）、第29课背驰后演化、
  第89/90/99课中阴阶段、第92课中枢震荡监视器（Z/Zn/楔型）、第77课缺口分类；买卖点悬浮/明细标注“黄白线回拉0轴/未回拉0轴”。
- **原文规则状态卡片（第46/93/106/107/108课）**：汇总展示第106课均线轮动分类（9类/锚定低点/长期均线）、第93课笔状态与两段力度比较、第107课上升/下降趋势形成与“被反回来”状态、第108课底部/顶部构造（路径、分型区间、应对）、第46课当日30分钟走势分类与近期表；
  结构信息卡片同时加一行“原文规则要点”摘要。
  `/api/chart` 与 `/api/parent_child` 的 `report` 载荷同步包含 `structure`、`pivot_monitor`、`gap_classification`、`pivot_level_upgraded`，
  以及 `lesson_rules`、`daily_from_30m`；中枢载荷包含 `effective_zd/zg` 与 `upgrade_bounds`，买卖点载荷包含 `features`。
- **日线交易决策（trade_view，交易员视角，页面第一屏）**：顶部「日线交易决策」面板——结论徽标（空仓：值得买入/条件买入/等待确认/回避；持仓：继续持有/减仓/卖出/止损）、一句话结论、结构定位与父子联合、空仓与持仓两栏（机会/风险要点、入场/止损/目标/盈亏比/仓位、触发与失效条件、防守位/卖出触发/成本分档）、关键价位与计划细节；对应接口 `GET /api/trade_view?symbol=...&freq=1d&child=60m`（返回 `{ok, symbol, freq, trade_view, chart:{parent,child}, meta:{timings,window,data_sources}}`，日线全历史 + 60m 按需窗口，目标 ≤3s），页面默认加载即渲染该面板与日线+60m 父子图；`trade_view` 契约/规则见 `.audit/trade_view_design.md` 与 README「日线交易决策视图」章节，联调与截图见 `.audit/web_trade_view.md`。
- **本轮新增（递归构建 / 结合律 / 严格二类）**：右侧新增三张卡片——
  「递归构造链（第17/18/61课）」：单级别与父子级别均展示构造口径、各级 `parent←child`、递归覆盖/根数/笔/段/中枢、前尾段回退与覆盖区间；单级别自动按相邻阶梯递归构造（如 `1d←60m←30m←15m←5m←1m`，父级全历史保留），显式次级别（如 `1d←30m`）即时递归并在卡片标注“显式次级别”；
  「结合律动态重组（第33/36课）」：默认分解 vs 重组分解的中枢/标准单元/覆盖/未回补跳空/得分对照，候选列表与选优依据，是否发生重组；
  「严格二类口径（第101课）」：当前 `bsp2_follow_1/bsp2s_follow_2/strict_bsp3` 配置与严格说明；
  画面买卖点标注关联关系（如 `↳ 跟随S1p`、`↳ 关联S1p`）与严格口径信号文案，父子双图 `/api/parent_child` 的父级/次级在递归阶梯内时直接使用递归构造的引擎/上下文/报告。
  接口新增顶层字段 `strict_bsp`、`associativity`、`recursive`（旧键全部保留）；`/api/parent_child` 增加 `child_associativity`、`recursive`、`parent_recursive`；
  所有新字段对旧版服务/旧前端均向后兼容（旧进程未重启时卡片降级提示，不报错）。验证与截图见 `.audit/web_update.md`、`.audit/tmp/webcheck_run9/`。

API：`GET /api/meta`、`GET /api/symbols?q=`、`GET /api/chart?symbol=sh600519&freq=1d&last=600`、
`GET /api/parent_child?symbol=sz002104&parent=1d&child=60m&last=600`（默认相邻次级别 60m；显式 `child=30m` 兼容第61/89课示例口径；Web 默认取最近 600 根，与 CLI `--last 600` 默认一致）。
单级别 `/api/chart` 自动按相邻阶梯递归构造（`1d←60m←30m←15m←5m←1m`，1m 为基部）；仅当次级别数据缺失或链不可用时回退独立构造（`recursive.available=false`）。父子双图会并行拉取 1m/5m/15m/30m/60m/日（周/月按需）并缓存，父级用链内递归结果、子级默认取相邻下一级。

### 父级—次级递归（第17/18/20/24/29/53/61/89/91课）

缠论级别递归的核心：**父级别走势由次级别走势类型构成，次级别背驰/买卖点确认父级别买卖点（区间套）**。
本轮把它从“不同周期独立的可视化近似”升级为**从最低级别向上递归构造**（第17/18/20/24/29/53/61/89/91课）：

- 数据：`chan_fusion/pytdx_loader.py` 通过 pytdx 联网翻页获取真实通达信行情；CLI `--tdx --multi-level` 默认 `--data-source auto`
  （pytdx 优先，失败回退本地 `.day`），联网时用 `fetch_many_pytdx_bars` 并行取 **1m/5m/15m/30m/60m/日/周/月全历史**（1m 翻页取尽，约 2s），
  供递归阶梯使用；旧路径（本地日线/CSV/批量失败）仍按低一级取数回退。
- **递归构造链**（`chan_fusion/analyzers/recursive.py`，`AnalysisReport.recursive`）：
  - 相邻阶梯 `RECURSIVE_LADDER` / `enums.CHILD_FREQ_MAP`：**1m→5m→15m→30m→60m→日线→周线→月线**（每个级别只由相邻下一级递归构造；第61/89课“日线次级别取30分钟”的示例口径保留在 `enums.LESSON_CHILD_FREQ_MAP`，可通过显式 `child=30m` 调用）；
    `build_recursive_chain(engines)` 按阶梯自底向上逐级构造，父级优先使用**链内已递归化的次级别引擎**（如 60m 用 30m 递归后的结果、日线用 60m 递归后的结果），实现真正的逐级传递；若子集数据缺少相邻中间级别，自动回退到已提供级别中低于父级的最高级别（如仅传 5m/30m/1d 时 30m←5m、1d←30m），保持旧调用兼容并在报告注明。
  - `build_recursive_level(parent_engine, child_engine)`：把**次级别递归线段**映射为父级 `RecursiveBi`（`source_seg_idx`、`rec_begin_raw/rec_end_raw`、`recursive=True`），
    再将次级别端点映射到父级真实 K 线，用次级别覆盖的父级区间拼接父级自身的笔（**前段/尾段回退**：覆盖区之前与之后保留父级全历史独立笔），
    然后在拼好的笔序列上重建父级线段/中枢/买卖点（父级原引擎不被修改）。`info.splice` 记录 `recursive_bis / prefix_bis / tail_bis` 与 K 线根数，`info.coverage` 记录递归覆盖比例与起止时间；
    父级全历史始终保留：`coverage`/`parent_coverage` 记录 `bars_total / recursive_bars / recursive_ratio / fallback_bars / parent_self_ratio / start_dt / end_dt / recursive_bi_count / fallback_bi_count / cross_boundary_bis`，`parent_influence` 记录 `child_used / child_freq / child_bar_count / child_seg_total / mapped_child_segs / recursive_bis / fallback_bis / boundary_bis_replaced`。
  - 每级 `coverage.recursive_ratio` 表示次级别数据覆盖到的父级 K 线比例（如日线 600 根只覆盖最近约 2 年，则由 30m 递归覆盖后段、前段回退为日线独立笔）；报告显式列出覆盖%，避免把“部分覆盖”误读为全历史递归。相邻阶梯实测（`sh600519`）：`1d←60m` 仅覆盖最近约 6%（约 372–490 根），其余 93.9% 为日线自身笔回退；`5m←1m` 约 18%；`15m←5m`、`30m←15m`、`60m←30m`、`1w←1d` 约 99.8%–99.95%。即**父级覆盖子级翻页取不到的历史（自身结构回退），子级已有数据再递归影响其覆盖区间**。
  - 报告 `### 递归构造链（第17/18课：次级别走势类型→父级笔/线段/中枢）`：基础级别、构造口径、各级递归覆盖/根数/笔/段/中枢/前尾段回退/覆盖区间、跳过级别与说明；
    同时 `parent_child` 与 `level_influence` 仍按父子级别做次级别走势类型、背驰、中枢构成与区间套校验（第17/18/24/29/53/61课）。
- 分析：`chan_fusion/analyzers/parent_child.py` 对父级别每笔/线段/中枢/买卖点：
  1. 统计该区间内次级别 K线/笔/线段/中枢，判断次级别走势类型（第17/18/53课）；
  2. 在父级别笔/线段区间内比较次级别同向走势的 MACD 面积与新高低点，判定次级别趋势背驰/盘整背驰/笔背驰/力度扩张（第24/29/37/61课）；
  3. 检查次级别同向买卖点是否在父级别买卖点附近出现，给出「区间套成立 / 待确认 / 力度扩张确认偏弱 / 次级别数据未覆盖」（第61课）；
  4. 统计父级别中枢区间内的次级别中枢/线段（父级别中枢的次级别构成，第17/18课）；
  5. 父/子笔状态表里关系联立（第91课）与递归链（周线→日线→60分钟→30分钟→15分钟→5分钟→1分钟 相邻阶梯；显式次级别如 30m 时在报告标注）。
- CLI 报告（`--multi-level`）在「五、多级别联立」下输出 `### 父级—次级递归（父级 1d / 次级 60m）`（相邻默认；显式次级别如 30m 时标注），
  包含联动结论、父/子笔状态、父级别买卖点×次级别背驰确认表、父级别笔/线段内部次级别结构表、中枢递归与递归链；
  `AnalysisReport.parent_child` 与 `AnalysisReport.recursive` 同步进入 JSON 输出。`--multi-level` 的阶梯/基础级别用最近 `--last` 根 K 线，
  其余级别用全历史；缺相邻中间级别时自动回退到已提供级别中低于父级的最高级别；完全无次级别数据时递归优雅降级（`mode=independent`），不影响旧输出。

### 六级别父级—次级互相影响（1m / 5m / 15m / 30m / 60m / 日线）

在父子递归基础上，`chan_fusion/analyzers/level_influence.py` 把六个级别放进同一张互相影响网络（`AnalysisReport.level_influence`）：

- **父级 → 次级约束（大→小）**：父级走势类型/笔状态/中枢位置对每个次级别给出 `support_long / restrict_long / turning / neutral` 约束
  （如父级向上延伸时次级别回调按回踩对待；父级向下延伸时次级别反弹仅按反弹对待；父级中枢震荡时次级别按震荡/第三类买卖点处理）。
- **次级 → 父级影响（小→大）**：逐对分析父级别笔/线段/中枢/买卖点内部的次级别结构、次级别背驰（趋势/盘整/笔背驰/力度扩张）
  与次级别同向买卖点，输出「区间套确认 / 待确认 / 确认偏弱 / 数据未覆盖」。
- **六级别区间套链**：以聚焦级别（日线）最近买卖点为锚，向下逐级检查 60m→30m→15m→5m→1m 的背驰与买卖点，
  给出 `区间套逐级确认(N级)` / `区间套部分确认` / `次级别力度扩张，背驰段不成立` / `待确认`。
- **小转大（第44课）**：最小级别新鲜转折信号（买卖点或分型构造）+ 聚焦级别当前笔力度衰减，并校验必要条件
  （聚焦级别最后次级别中枢出现第三类买卖点）；未满足时只作预警。
- **第102/91课一致性**：检查父/子笔状态表里关系——父级分型构造但次级别仍沿原方向延伸→“高级别转折尚未从低级别开始”；
  次级别先转向→“低级别先动，父级将转分型构造”。
- **递归构成校验（第17/18课）**：每对父子级别检查父级别中枢区间内是否包含次级别中枢/线段（父中枢由次级别走势类型重叠构成）。
- **进入评分**：上述互相影响产生的信号（区间套确认、父子确认偏弱、逆父级反弹、顺父级回踩买点、六级别区间套确认、小转大观察等）
  以 `MTF_RESONANCE` 类别并入机会/风险/倾向评分（仍保持同源对称评分口径）。

CLI `--tdx ... --multi-level` 对日线会通过 pytdx 同时获取 1m/5m/15m/30m/60m 真实分钟数据，报告中输出
`### 多级别父级—次级互相影响（1m→5m→15m→30m→60m→1d）`，包含级别状态表、父子约束与联动表、区间套链、小转大、大→小约束与递归构成校验。
Web 默认同时拉取六级别并通过「次级周期」选择器切换父/子双图组合（父级 1d 默认次级 60m，选 30m/15m/5m/1m 等非相邻周期时走显式次级别即时递归；单级别图自动按相邻阶梯递归构造）。

## 数据源

- **pytdx 联网真实行情**（`pytdx_loader.py`）：参考 `tools/tdx_yalibi_model.py` 的 pytdx 用法重写数据层，CLI `--tdx` 与 Web 默认优先使用，无网络时回退本地数据。安装：`pip install pytdx`（或 `pip install -e ".[pytdx]"`）。
  - **一台 TDX 服务器一个专属线程**：`_ServerWorker` 线程内创建/连接/取数/断开 `TdxHq_API`（pytdx 的 socket 有线程亲和性）；任务经队列分发到多台可用服务器并行；坏机（连接失败或返回 None）自动退役换机，传输异常同线程重连重试一次。
  - **1 分钟翻页取尽历史**：按 800 根/页向后翻页（`start=0,800,1600,…`），短页或空页即停；其余周期同样翻页取全量。旧接口 `fetch_pytdx_bars(symbol, freq=Freq.D, last_n=600, use_cache=True)` 完全兼容；新增 `full=False`（或 `last_n<=0`/`None`）取该周期全部可得历史，新增 `fetch_many_pytdx_bars(tasks, use_cache=True, max_workers=None, full=False, hosts=None)` 并行批量取数（返回与 tasks 等长同序）。
  - **实测可得历史**（`sz002104`，2026-12-24 收盘后，首选服务器 `175.6.5.136`，run3）：1m **21600** 根（2026-08-13 09:31~12-24 15:00，27 页+1 空页，1.78s）；5m 23760 根（2024-12-11 起，30 页，1.54s）；15m 7920 根（10 页，0.54s）；30m 3960 根（5 页，0.34s）；60m 1980 根（3 页，0.22s）；日线 4779 根（2007-01-10 起，6 页，0.39s）；周线 1010 根（2 页，0.17s）；月线 239 根（1 页，0.13s，已修复 `Freq.parse("1M")` 被误解析为 1 分钟的问题）。串行 8 周期合计 5.12s（run1 4.60s / run2 5.38s）；8 任务并行 `fetch_many_pytdx_bars` 2.23s（约 2.3x；run1 1.99s / run2 2.34s）；CLI 计划（8 周期全量 + 日线 600 根）并行 2.31s（run1 2.18s / run2 2.30s）。
  - **服务器历史深度差异**：各 TDX 服务器保留的分钟历史不完全相同——实测 1m 有 21600（175）与 22800（182.131.3.240）两种，5m 23760/23856，15m 7840–7920（120/175），30m 3920–3960（113/175），60m 1960–1980（113/120/175）；日/周/月线各机一致。并行批量取数落到哪台机，对应周期条数就可能有上述差异，属数据源客观差异，不是缓存截断；报告按实际取到的 K 线显示起止范围。
  - **相邻阶梯全量实测**（`sh600519`，2026-12-25 本轮递归验证）：1d **6070** 根（2014 前起）> 5m **23952** > 1m **22560** > 15m **7996** > 30m **3952** > 60m **1980**；各周期在翻页上限内取全量，数据条数取决于 TDX 服务器保留深度（60m 上限约 2000 根、1m 约 90 交易日），因此“日线>60m>30m>15m>5m>1m”并非严格单调。系统按“父级全历史保留（未覆盖段父级自身笔回退）+ 子级已有数据递归影响覆盖区间”处理：`1d←60m` 递归覆盖约 6%（约 372–490 根）、其余 93.9% 为日线自身回退；`5m←1m` 约 18%，其余相邻级 99.8%–99.95%；覆盖率随 `coverage`/`parent_coverage`/`parent_influence` 字段透明输出。
  - 缓存：键 `(canonical, label, 0 if full else last_n)`，`full`/`last_n<=0` 共用键 0 且与正 `last_n` 完全隔离（先取 600 再取 full 不会被截断），TTL 15s。
- **通达信本地日线**（`load_tdx_day`）：读取 `Vipdoc/{sh,sz}/lday/*.day` 二进制真实行情，
  默认目录 `D:\Program Files\guoxinzq`（可用 `--tdx-dir` 或环境变量覆盖）。
- **通达信本地分钟**（`load_tdx_minute`）：读取 `minline/*.lc1`（1分钟）与 `fzline/*.lc5`（5分钟），
  15m/30m/60m 由 `resample_bars` 合成；本机若未下载分钟数据，目录为空时会报文件不存在。
- **CSV**（`load_csv`）：列名自动识别 `dt/date/日期`、`open/开盘` 等常见别名，支持分钟与日线。
- **AkShare**（`fetch_akshare`）：可选依赖，日线及 1/5/15/30/60 分钟（需网络），仅作为数据获取隔离层，核心分析不依赖网络。

> 通达信本地日线为**不复权**数据，除权除息会造成结构跳变；
> 数据质量检查会在报告中提示异常波动 K 线，请结合复权数据判断。

## 因果性保证

- 引擎 `feed(bar)` 逐根推进，指标、包含关系、分型、笔均在当前 K 线内完成计算，不读取未来数据；
- 所有分型/笔/线段/中枢/买卖点只使用截至当前 bar 的信息；
- 测试 `test_truncation_invariance_no_lookahead` 验证：截断未来 K 线不会改变已确认笔。

## 回测评估（backtesting/）

`backtesting/` 把缠论买卖点放回真实行情与真实交易约束下，用**实际买卖盈亏**检验 108 课实现质量。
撮合/费用/绩效模块直接复用 `C:\HighSpeedEditionQT\quant_system` 中已实现的框架：

- `backtesting/qfnative/`（复制自 quant_system）：Rust 撮合内核 `quantframe_core.dll` + `_ffi.py`/`_ffi_ext.py`/`backtest.py`，
  以及纯 Python 绩效指标 `metrics.py`（最大回撤、年化、夏普、索提诺、卡玛、逐笔盈亏、胜率、盈亏比）；
- `backtesting/signals.py`：**逐 bar 因果回放** `ChanEngine.feed + finalize`，只使用截至当前 bar 的结构，
  记录买卖点首次可见的 `signal_bar`（而非原始转折 `raw_bar`），并统计重绘率/确认延迟；
- `backtesting/engine.py`：`signal_bar` 收盘确认 → **下一根 K 线开盘成交**；A 股多头、整手 100 股、T+1、
  涨跌停/资金不足拒单、单笔最多成交量 25%、1 tick 滑点、佣金/印花税/过户费；支持卖出信号平仓、止损/止盈/最长持有、
  信号时效过滤（确认延迟/价格偏离）；默认纳入笔级+线段级确认买卖点；
- `backtesting/evaluate.py`：事件研究（信号次日开盘后 1/3/5/10/20 根方向收益、相对无条件基准的 edge）、
  按买卖点类型/级别/背驰类型的盈亏归因、跨标的总汇总；
- `backtesting/report.py` + `cli.py`：生成 Markdown/JSON 报告。

```bash
cd chan_fusion
# 多标的 pytdx 真实日线回测（600根）
python -m backtesting.cli run --symbols sh600519,sz002104,sz000001,sh601318,sz000858 \
    --freq 1d --last 600 --source pytdx \
    --out backtesting/backtest_report.md --json backtesting/backtest_result.json

# 本地通达信前 30 只真实日线扫描
python -m backtesting.cli run --scan-local 30 --last 600 \
    --out backtesting/backtest_local30.md --json backtesting/backtest_local30.json

# 对照实验：止损 8% / 信号确认 3 根 / 指定买入类型
python -m backtesting.cli run --scan-local 30 --last 600 --stop-loss 0.08 --out backtesting/backtest_local30_sl8.md
python -m backtesting.cli run --scan-local 30 --last 600 --confirm-bars 3 --out backtesting/backtest_local30_cb3.md

# 第106/107/93课买点过滤（回测校正推荐：106 最稳健，107+106 开发样本提升更大；默认关闭）
python -m backtesting.cli run --scan-local 30 --last 600 --lesson-filter 106 --out backtesting/backtest_local30_lf106.md
python -m backtesting.cli run --scan-local 30 --last 600 --lesson-filter 107+106 --out backtesting/backtest_local30_lf107_106.md

# 108课交易程序（默认 --exec-mode chan：第24课提前确认一买入场 + 结构止损 + 同级别卖点）
python -m backtesting.cli run --scan-local 30 --last 600 --exec-mode chan --out backtesting/backtest_local30_chan.md
# 复现旧口径基线（确认笔 + confirm_bars 入场、任意卖点平仓、无结构止损）
python -m backtesting.cli run --scan-local 30 --last 600 --exec-mode legacy --out backtesting/backtest_local30_legacy.md
```

### 各类买卖点复现（仿图口径）

回测报告第四节按 108 课原文把买卖点拆成 16 类逐类复现（参照用户提供的回测统计表格式）：

- 买点：`一类买点`（T1，向下离开段背驰转折；趋势/盘整背驰按有无中枢由 `divergence_kind` 细分）、`类一类买点`（T1P，无中枢回退的盘整背驰）、`二类买点`（T2）、`类二类买点`（T2S）、
  `三类买点`（T3A，离开中枢回抽不破 ZG）、`类三类买点`（T3B，突破后回抽确认）；
- 卖点：对称的 `一类卖点 / 类一类卖点 / 二类卖点 / 类二类卖点 / 三类卖点 / 类三类卖点`；
- 背驰子集：`下跌盘整背驰 / 下跌趋势背驰 / 上涨盘整背驰 / 上涨趋势背驰`（一类/类一类买卖点中按 `divergence_kind` 细分）。

统计口径：每个因果确认信号**独立**开一笔交易；买点做多，卖点按方向调整（卖后下跌为盈利，卖后大涨亏损可超过 100%）；
`signal_bar` 次日开盘成交，之后首个可交易反向买卖点次日开盘平仓，否则持有至 `--eval-horizon`（默认 60）根收盘；
每笔按 `--type-notional`（默认 10 万）折算盈亏，扣除佣金/印花税/过户费与 1 tick 滑点。
报告输出仿图列：`成功 / 失败 / 胜率 / 盈利 / 亏损 / 净利润 / 回吐比例 / 平均盈利 / 平均亏损 / 盈亏比`，
另附 `平均MFE / 平均MAE / MFE-MAE比值 / 笔级与线段级拆分`，用于衡量“潜在收益/潜在风险”。

原文核对与回测校正（本轮）：
- 已实现：分型/笔/线段（特征序列+缺口）/中枢/三类买卖点（1/1p/2/2s/3a/3b）/趋势与盘整背驰/区间套/同级别分解（含自动换档）/中阴/笔状态表里关系/小转大/六级别父级—次级互相影响/走势多义性与结合律/9段中枢升级生效/楔型监视；第46课每日30分钟走势分类、第93课笔状态(1,0)与两段力度比较、第106课均线轮动9类与长期均线、第107课趋势形成与“被反回来”、第108课底部/顶部构造（分型区间+所引发中枢首个三类买卖点）。
- 校正①（第24/25课 背驰口径）：标准背驰由“MACD峰值比较”改为原文的“C段MACD柱子面积 < A段面积”（`macd_algo=full_area`），并记录B段中枢是否把黄白线回拉0轴（`macd_zero_pullback / dif_pullback_ratio`）。
  - 30 只本地通达信日线（600根）：平均收益 **+2.30% → +2.42%**（56→60 笔，盈亏比 2.15）；8 只 pytdx 日线：+5.10% → +5.09%（基本持平）。
- 校正②（第101课 中阴结束后一二类失效）：中阴中枢后出现同向第三类买卖点即判定中阴结束；此后的一/二类买卖点在报告中降级并折价，回测默认过滤（`filter_post_zhongyin=True`）。
  - 30 只本地：**+2.42% → +2.47%**（60→59 笔，胜率 35.6%，盈亏比 **2.19**）；8 只 pytdx：不变（+5.09%）。
- 校正③（确认与时效，延续上轮）：信号连续可见 3 根再入场（`confirm_bars=3`）显著优于 1 根（本轮对照：30 只 `cb1` 为 -1.70%、66 笔；8 只 `cb1` 为 +1.33%、27 笔）；确认 BSP 重绘率约 36.4%（30 只）/30.2%（8 只）。
- 校正④（第106/107/93课 买点过滤，回测校正 2026-12）：把三条原文规则做成纯因果买点过滤器 `--lesson-filter`（`106`/`107`/`93`/`107+106`/`all`；仅拦买点，被拦买点在后续 K 线也不补发；默认关闭以保持基线可复现）。以下组合级结果为**旧宽松二类口径**下的测算（日线600根，`confirm_bars=3`，基准：30只本地 -0.37%、30只另一批 -11.30%、120只留出 +26.57%）；严格二类口径（legacy 执行口径）三组样本 + pooled180 重跑见下方 legacy 块（`.audit/bt_strict_lesson.json`）；chan 执行口径下叠加 `107+106` 见“108课交易程序”块：
  - 30 只本地：基线 **+2.47%** → `106` **+3.92%**、`107` +3.86%、`107+106` **+5.24%**、`all` +5.24%；
  - 30 只另一批：基线 **-6.56%** → `106` -4.98%、`107` -4.98%、`107+106` **-3.59%**、`all` -3.59%；
  - 120 只留出：基线 **-3.04%** → `106` **-1.39%**、`107` -3.44%、`107+106` -2.21%、`all` -2.21%；
  - 三组样本中 `106`（均线轮动第7类暂不买）的均值/中位数/最优单笔/最大回撤全部改善，最稳健；`107+106` 在两组开发样本提升更大且三组均值/中位/回撤同样全部改善；`107` 单独在留出样本均值略降（中位/回撤仍改善）；`93` 拦下的 (1,0) 买点在现有样本中均已过期未成交，组合级无影响，保留为结构纪律。
  - 推荐：稳健用 `--lesson-filter 106`，追求开发样本弹性用 `--lesson-filter 107+106`；两者均只在买点层面做过滤，不改变卖点与持仓逻辑。
- **108课交易程序（`exec_mode="chan"`，当前默认执行口径**，诊断→实现→验证详见 `.audit/bt_chan_program.md`、`.audit/bt_chan_eval.json`）：
  - 交易员视角病因（旧口径 local30 逐笔诊断）：22/22 笔入场价高于买点价、均值 **+4.52%**（叠加 `confirm_bars=3` 约 12 根后才入场），赢家均值 +3.50% 被溢价吃光；无结构止损（14/30 未平仓、最差 -34%）；平均持有 96.5 根、S3a 出场 10 笔均值 **-7.07%**；笔级/线段级买卖点混用；T2/T2S/T3A/T3B/T1P 全做（B3a 入场 2 笔均值 -23.05%）；背驰确认等「下一笔成立」才发信号。对应违反第41课（买点买、不追涨）、第45/52课（操作级别固定）、第29/41课（买点失败就走）、第54课（宁愿卖早，决不卖晚）、第53/27课（第一类买点最佳、盘整背驰只适用周线以上）、第24课（柱子缩短+已出现面积×2 提前确认）。
  - 规则：① 只用笔级买卖点交易（同级别）；② 只做一买 T1（第53课；T1P 无中枢回退不做）；③ 第24课提前确认入场：未完成笔上 T1 成立 + 笔跨度 ≥ `bi_min_merged_len`（次级别走势成形）+ `divergence_rate ≤ 0.5`（面积×2 < A 段）+ 当根 MACD 绿柱缩短且未创新低 → 当根收盘确认 `B1e`、次日开盘入场；④ 结构止损：`stop_price`=买点笔低点，盘中跌破且 T+1 允许 → 次日开盘离场（`struct_stop`）；⑤ 同级别卖点离场：入场后**新形成**的笔级确认卖点（S1/S1p/S2/S2s/S3a/S3b）次日开盘离场（`chan_sell_confirm=1`，不按过期/偏离丢弃）；⑥ chan 模式不设旧 8% 偏离上限（实证强反弹 bar 高溢价反而是确认信号）；`filter_post_zhongyin=True` 保留，`--lesson-filter` 可叠加。
  - 结果（严格默认 `ChanConfig()`，日线 600 根，含费用/滑点/T+1/整手/Rust 撮合）：

| 样本 | 配置 | 均值 | 超额 | 回撤 | 笔数 | 胜率 | 单笔均值 | 未平仓 |
|---|---|---|---|---|---|---|---|---|
| local30 | **chan** | **+1.27%** | +1.64% | 5.25% | 29 | 27.6% | +0.49% | 1 |
| local30 | chan+107+106 | **+1.96%** | +2.34% | 4.32% | 24 | 29.2% | +1.49% | 1 |
| local30 | legacy | -1.50% | -1.13% | 18.10% | 22 | 36.4% | -3.75% | 14 |
| next30 | **chan** | **-0.96%** | +10.34% | 9.52% | 31 | 19.4% | -1.26% | 2 |
| next30 | chan+107+106 | **-0.56%** | +10.74% | 8.84% | 25 | 16.0% | -1.68% | 3 |
| next30 | legacy | -6.38% | +4.92% | 18.77% | 11 | 36.4% | -0.06% | 14 |
| holdout120 | **chan** | **+2.54%** | -24.04% | 10.64% | 99 | 27.3% | -0.64% | 15 |
| holdout120 | chan+107+106 | **+2.62%** | -23.95% | 8.60% | 82 | 25.6% | -0.77% | 13 |
| holdout120 | legacy | -7.93% | -34.50% | 21.93% | 22 | 36.4% | -4.34% | 57 |
| **pooled180** | **chan** | **+1.74%** | -14.03% | **9.55%** | 159 | 25.8% | -0.55% | **18** |
| **pooled180** | **chan+107+106** | **+1.98%** | -13.79% | **7.93%** | 131 | 24.4% | -0.53% | 17 |
| **pooled180** | legacy | -6.60% | -22.37% | 20.76% | 55 | 36.4% | -3.25% | 85 |

  - 去极值：pooled180 chan 去 top1 均值 **+0.49%**（legacy -7.00%），不依赖单笔大赢家；出场结构：`struct_stop` 109 笔均值 -3.94%（亏损尾部从 -7.9% 锁到 -4% 附近）、`sell_bsp` 23 笔均值 +9.74%（S1 9 笔 +19.43%、S2s 8 笔 +5.36%、S3a 6 笔 +1.06%）；胜率 25.8% 是「止损紧、让利润奔跑」的结构性结果（单笔盈亏比约 4.8）。
  - 仍未解决：绝对收益偏薄（pooled +1.74%，holdout 仍跑输基准 +26.57%）；二类/三类买卖点的精确入场需次级别数据（日线单级别下原型 T2 早期入场胜率仅 4%–14%，暂不做）；第49课中枢震荡差价/同级别分解换档、第38/39课「第三段不创新高即卖」、第41课线段级衰竭过滤（原型 next30 变差，未纳入）仍是后续方向。
- legacy 执行口径回测结果（`--exec-mode legacy`，**严格第101课二类**：`bsp2_follow_1=True`、`bsp2s_follow_2=True`；`confirm_bars=3`、`full_area`、过滤中阴后一二类；保留用于复现历史基线）：
  - 30 只本地通达信日线（600根）：平均收益 **-1.50%**（基准 -0.37%），22 笔，组合最大回撤 28.98%→**20.76%**；
  - 8 只 pytdx 日线（600根）：平均收益 **+1.55%**（基准 +31.87%），6 笔，组合最大回撤 9.29%→**6.77%**；
  - 样本外：另一批 30 只 -6.38%（11 笔）、120 只留出 -7.93%（22 笔）、pooled180 -6.60%（55 笔）；
  - 严格口径使事件数 -61.7%、成交数 -73.6%，回撤明显改善；二/类二买卖点单信号 60 根前瞻改善（local30 全部笔级：B2s +0.68%→**+1.41%**、S2s +1.02%→**+5.22%**、类二合并 +0.84%→**+3.06%**）；均值变差主要来自被删掉的少数 B2/B2s 右尾大牛股（holdout `sz000657` 宽松单笔 +371.59%），截尾/中位数/回撤上严格更稳。详见 `.audit/bt_strict_b2.md`、`.audit/audit_backtest.md`。
  - 旧宽松口径（`bsp2_follow_1=False`、`bsp2s_follow_2=False`，仍可显式配置回退复现）：30 只本地 **+2.47%**（基准 -0.37%，超额 **+2.84%**，59 笔，胜率 35.6%，盈亏比 **2.19**）；8 只 pytdx **+5.09%**（19 笔，盈亏比 **1.16**）；`confirm_bars=1` 为 30 只 -1.70%、8 只 +1.33%。
  - 严格二类口径（legacy 执行）下重跑 `--lesson-filter`（三组样本 + pooled180，`.audit/bt_strict_lesson.json`）：30 只本地 基线 -1.50% → `107` -0.48%、`106` **-0.83%**、`107+106` **+0.12%**（18 笔，胜率 38.9%，回撤 18.10%→14.62%）；30 只另一批 基线 -6.38% → `107` -4.97%、`106` -5.74%、`107+106` **-4.42%**（7 笔，回撤 18.77%→14.46%）；120 只留出 基线 -7.93% → `107` -4.48%、`106` -6.64%、`107+106` **-3.45%**（16 笔，回撤 21.93%→11.96%）；pooled180 基线 -6.60%（55 笔）→ `107` -3.89%（41 笔）、`106` -5.52%（53 笔）、`107+106` **-3.02%**（41 笔，胜率 34.2%，回撤 20.76%→**12.82%**，Sharpe -0.113→-0.072）。三组样本与 pooled 上 `107+106` 的均值/超额/回撤均改善、`107` 次之、`106` 改善较小；`93` 仅减少事件（local30 230→230、holdout120 766→763）未改变成交，`all` 与 `107+106` 完全一致。
- 第24课提前背驰与第17课持有口径（两个**默认关闭**的可选开关，严格默认口径，`.audit/bt_new_switches.json`）：
  - `--early-divergence-exit`（未完成笔 MACD 柱伸长变慢且已出现面积×2 < 前一同向笔面积 → 该 bar 收盘即发 `B1e`/`S1e`，每个未完成笔最多一次）：成交由 55→545 笔（pooled180），pooled180 均值 -6.60%→**+3.12%**（胜率 45.1%，单笔均值 +2.30%，Sharpe -0.113→+0.014），其中 30 只本地 -1.50%→**+7.44%**、120 只留出 -7.93%→**+6.34%**，但 30 只另一批 -6.38%→**-14.13%**（出现 sh600070 -89.6%），pooled 回撤 20.76%→**36.57%**；`B1e` 单笔均值 30 只本地 +1.61%、120 只留出 +4.44%、另一批 -4.33%。结论：提前背驰显著提高信号密度与单笔期望，但回撤与「背了又背」风险大、跨样本不稳定，默认保持关闭；`B1e/S1e` 为独立事件（`confirm_bars=1`，不经 `--lesson-filter`/中阴过滤），与 `107+106` 叠加后 pooled180 仍为 +3.12%（529 笔）。
  - `--eval-hold-until-opposite`（第17课：16 类独立复现持有至反向买卖点/数据末根，不再 60 根强制平仓；仅影响 `type_stats`，组合级不变）：严格默认 pooled180 卖点净利 -164,318→**+1,327,967** 元（S2 单笔 -2.54%→**+7.60%**、S2s -0.75%→**+11.41%**、S3a +2.88%→**+7.83%**），买点净利 +89,474→**-1,627,985** 元（持有穿越下跌）；30 只本地合计 +79,655→**+333,639** 元、120 只留出 -313,740→-538,176 元。结论：按第17课持有至次级别走势完成，卖点的「规避价值」显著为正（60 根截断低估卖点），但买点在该样本区间长期持有亏损扩大，默认保持 60 根口径关闭，可用 `--eval-hold-until-opposite` 切换。
- 仍未完全实现/与原文有差距：
  1. 第33/36课结合律动态重组已落地为候选族（默认/吸收/边界平移/9段拆分/全序列重扫）的启发式选优（`analyzers/associativity.py`，评分选优、平局保默认），非穷举所有可能分解；同级别分解自动换档需上一级别已有≥3段覆盖递归线段（600根日线样本中较少触发，1500根日线的 `sh601318/sh600036` 已实测触发）；
  2. 线段划分的极端古怪图形（第71/78课第二特征序列包含处理等）沿用 chan.py 逻辑，未逐图穷举验证；实时盘口涨跌停/停牌成交仍未覆盖；第27课“盘整背驰买点至少周线以上”未约束；第29课背驰后演化/中阴120根/区间套嵌套/小转大最后中枢/防狼术多周期过滤为近似实现；
  3. 第106课已实现均线轮动9类与长期均线，但原文的“板块强弱指标”需要板块成分/指数数据，本项目仅做个股K线未实现；第46课每日分类依赖 30 分钟K线（`--multi-level` 或 Web 自动获取，纯日线单级别时不输出）；第93课`(1,1)`力度比较已按笔级（同向连续笔合并为一段）计算，线段级保留为 `up_force_seg/down_force_seg` 对照，但 (1,0) 区间与前后两段同向笔的对应仍按最近两段近似；
  4. 回测报告层面：`trade.entry_dt/exit_dt` 为成交 bar 日期 +1 自然日（`entry_bar/exit_bar/entry_signal_dt` 正确，不影响收益）；组合 `strategy_total_return` 含未平仓浮盈亏，而 `trade_stats` 只统计已平仓；`type_stats` 为信号级独立复现口径，与组合状态机口径不可混用（详见 `.audit/audit_backtest.md`）。
  5. 相邻递归阶梯已作为默认（Web 单级别自动构链、父子默认 `1d←60m`），但受免费 TDX 各周期翻页上限约束，数据深度不严格单调（实测 1d 6070 > 5m 23952 > 1m 22560 > 15m 7996 > 30m 3952 > 60m 1980）：`1d←60m` 递归覆盖仅最近约 6%（约 372–490 根），其余 93.9% 由日线自身结构回退；`5m←1m` 覆盖约 18%（1m 约 90 交易日）；更高覆盖需更长分钟历史数据源。父级全历史始终保留、子级只递归影响其覆盖区间，正是本设计对“父级覆盖子级翻页取不到的历史 + 子级已有数据影响父级”的实现口径，覆盖率字段透明呈现；日线次级别取 30 分钟的原文示例口径保留为显式参数（`child=30m`），在 60m 序列缺失时相邻回退仍可用。

各类买卖点差异（30 只本地样本，`confirm_bars=3`、全面积背驰、过滤中阴后一二类，信号级独立复现；下列为**旧宽松二类口径**，严格默认口径见其后）：
- `一类买点`：21 笔，胜率 47.6%，净利润 +31,938 元，盈亏比 1.91；
- `类一类买点`：7 笔，胜率 42.9%，净利润 +6,074 元，盈亏比 1.84；
- `二类买点`：34 笔，胜率 41.2%，净利润 -39,967 元，盈亏比 0.93；
- `类二类买点`：47 笔，胜率 40.4%，净利润 +2,019 元，盈亏比 1.50；
- `三类买点`：5 笔，胜率 20.0%，净利润 -21,616 元，盈亏比 0.18；
- `类三类买点`：1 笔，盈利 +7,455 元；
- `下跌盘整背驰`：26 笔，净利润 +35,922 元，盈亏比 1.92；`下跌趋势背驰`：2 笔，+2,090 元；
- 卖点方向：`上涨盘整背驰` 12 笔净利润 +27,504 元（盈亏比 1.88）、`类二类卖点` 51 笔 +33,176 元、`类一类卖点` 1 笔 +29,644 元、`三类卖点` 17 笔 +10,466 元；
  `二类卖点` 39 笔 -67,824 元、`一类卖点` 11 笔 -2,140 元。

严格默认二类口径（同一 30 只本地样本，`.audit/bt_new_switches.json`）：
- 买点：`一类买点` 21 笔，胜率 33.3%，净利润 +13,878 元；`类一类买点` 7 笔，42.9%，+6,074 元；`二类买点` 15 笔，40.0%，-8,753 元；`类二类买点` 14 笔，57.1%，+52,465 元；`三类买点` 5 笔，20.0%，-30,114 元；`类三类买点` 2 笔，50.0%，+3,795 元；
- 卖点方向：`一类卖点` 11 笔，54.5%，-9,003 元；`类一类卖点` 1 笔，100%，+29,644 元；`二类卖点` 10 笔，60.0%，+1,213 元；`类二类卖点` 10 笔，80.0%，+34,675 元；`三类卖点` 17 笔，52.9%，+9,913 元；`类三类卖点` 4 笔，0%，-24,133 元；
- 按第17课 `--eval-hold-until-opposite`（持有至反向买卖点/数据末根，不再 60 根截断）重算同一批事件：30 只本地合计净利润 +79,655→**+333,639** 元（卖点 +42,308→+185,845，其中 S2 单笔 +0.12%→+7.54%、S2s +3.47%→+3.62%）；pooled180 卖点净利 -164,318→**+1,327,967** 元（S2 单笔 -2.54%→+7.60%、S2s -0.75%→+11.41%、S3a +2.88%→+7.83%），但买点因持有穿越下跌 +89,474→-1,627,985 元。

结论：本轮按 108 课原文补齐了数据层（一服务器一线程、1m 翻页全历史）、递归构造（次级别线段→父级笔/线段/中枢）、严格第101课二类买卖点（默认）与第33/36课结合律动态重组（默认参与评分/选优），并用组合级回测做了校正：
- 旧宽松二类口径下当前基线为 30只本地 +2.47%、8只 +5.09%；**严格第101课口径为默认后**，30只本地 -1.50%（22笔）、8只 +1.55%（6笔）、pooled180 -6.60%，回撤与二/类二买卖点单信号前瞻明显改善（S2s +1.02%→+5.22%），但删掉了少数 B2/B2s 右尾大牛股导致均值变差；因此严格口径是“结构与纪律优先”的默认，追求旧收益可显式设 `bsp2_follow_1=False`、`bsp2s_follow_2=False` 回退宽松。
- 旧宽松口径下按第106/107/93课做买点过滤，30只本地基线提升至 **+3.92%（106）/+5.24%（107+106）**，120只留出从 -3.04% 收窄至 **-1.39%（106）**；严格默认三组样本 + pooled180 上 `107+106` 一致改善（30只本地 -1.50%→**+0.12%**、另一批 -6.38%→-4.42%、120只留出 -7.93%→-3.45%、pooled180 -6.60%→**-3.02%**，回撤 20.76%→12.82%），`107` 次之、`106` 改善较小。
- 第24课提前背驰开关（`--early-divergence-exit`，默认关闭）把 pooled180 均值由 -6.60% 提到 **+3.12%**（成交 55→545 笔、单笔 +2.30%），但回撤 20.76%→36.57%、另一批样本 -6.38%→-14.13%，属高弹性高风险研究开关；第17课持有至反向买卖点口径（`--eval-hold-until-opposite`，默认关闭）下 pooled180 卖点规避价值由 -16.4 万元转为 **+132.8 万元**（S2 单笔 -2.54%→+7.60%、S2s -0.75%→+11.41%），说明此前「S2 退出负贡献」主要是 60 根截断所致，但买点长期持有穿越下跌亏损扩大，两开关均保持默认关闭。
- 回测很差的原因定位在**执行层而非结构引擎**：旧口径在买点后约 12 根才入场（均价高出买点 4.52%）、无结构止损、等到 S3a 才卖（-7.07%/笔）、笔级/线段级混用、T2/T2S/T3/T1P 全做。按 108 课重写为 **chan 交易程序**（默认）后：pooled180 **-6.60%→+1.74%**、回撤 **20.76%→9.55%**、去 top1 **-7.00%→+0.49%**、未平仓 85→18，三组样本均大幅减亏（local30 -1.50%→**+1.27%**、next30 -6.38%→**-0.96%**、holdout120 -7.93%→**+2.54%**），叠加 `107+106` 过滤 pooled **+1.98%**、回撤 7.93%。但绝对收益仍薄、holdout 仍跑输基准（+26.57%），二/三类买点的次级别精确入场、中枢震荡差价/同级别分解换档、线段级衰竭过滤仍是后续方向。
- 整体仍跑输买入持有基准（30只基准 -0.37%、8只 +31.87%），报告与回测口径的已知问题见 `.audit/audit_backtest.md`、`.audit/bt_strict_b2.md`、`.audit/bt_chan_program.md`。
- 多级别递归改为相邻阶梯 `1m→5m→15m→30m→60m→日线→周线→月线` 全量落地并设为默认：Web 单级别自动递归构链、父子双图默认 `1d←60m`（显式 `child=30m` 保留第61/89课示例口径），父级全历史保留、子级只递归影响其覆盖区间（`1d←60m` 实测覆盖约 6%、93.9% 日线自身笔回退；`5m←1m` 约 18%；其余相邻级约 99.8%–99.95%），各周期全量取数（实测 `sh600519`：1d 6070、5m 23952、1m 22560、15m 7996、30m 3952、60m 1980）与覆盖率均透明输出；全量测试 115 通过。
该结果仅用于检验 108 课实现，不构成投资建议。

## 测试

```bash
cd chan_fusion
python -m pytest tests -q
```

测试基于真实行情：`tests/data/sh600519_1m.csv` 为真实 1 分钟数据快照（TDX，2400根/10交易日），
用于验证 1m→5m/15m/30m/60m 重采样与多级别联立；日线相关测试使用本机通达信日线（`sh600519` 等），
若本地无通达信数据会自动跳过，可通过环境变量 `CHAN_FUSION_TDX_DIR` 指定数据目录。

当前共 8 个测试文件、115 个用例（约 60 秒）：

| 文件 | 用例数 | 覆盖 |
|---|---|---|
| `tests/test_chan_fusion.py` | 26 | 分型/笔/线段/中枢/缺口/背驰/买卖点/多级别/结构类型/结合律/报告与格式化 |
| `tests/test_pytdx_loader.py` | 28 | 离线假 `TdxHq_API`：一服务器一线程线程亲和、800/页翻页取尽全历史、短页/空页停止、传输异常重试换机、坏机退役、`full` 与 `last_n` 缓存隔离、`fetch_many_pytdx_bars` 严格等长同序、`"1M"`→月线解析（不联网） |
| `tests/test_recursive.py` | 8 | 递归构造链：次级别线段→父级笔/段/中枢/买卖点、前/尾段回退、覆盖后缀与合成数据、与独立构造的差异断言 |
| `tests/test_associativity.py` | 11 | 第33/36课结合律候选（默认/吸收/边界平移/9段拆分/全序列重扫）、统一校验与评分选优、平局保默认、非法候选过滤、真实样本 `sz002104`/`sh600519` 重组触发 |
| `tests/test_strict_bsp.py` | 12 | 严格第101课二类默认与 `from_dict`、跟随有效 B1/B2、破 B1 需盘整背驰、弱破例外、T2S 跟随有效 B2、无目标 B1 不误判、真实 5m 严格 T2 必关联有效 B1、严格/宽松文案 |
| `tests/test_backtesting.py` | 9 | 回测引擎：无未来函数（截断不变性）、成本/滑点/T+1、交易明细与报告字段、报告渲染（宽松 `ChanConfig` 口径）、第17课 `hold_until_opposite` 持有至反向买卖点、第24课提前背驰（MACD 面积×2 边界 + 真实 5m 事件）、第24课提前确认触发 `_early_reversal_trigger`、108课交易程序（真实日线 `B1e` 提前确认入场 + 结构止损 + 同级别卖点 + `legacy` 回退） |
| `tests/test_lesson_filter.py` | 5 | 第106/107/93课因果买点过滤：解析/描述、卖点恒放行、买点硬丢弃不补发、各规则与 `all` 组合、按 bar 缓存状态 |
| `tests/test_trade_view.py` | 16 | 交易决策视图：合成K线（日线+60m+周月）不变量（入场区/止损/目标升序/rr/不追高/防守位<现价/失效位方向/无 None 文案/JSON 可序列化）；真实关键时点回归（002565 10-28/12-03/12-15/12-24、002104 10-28/12-15、600519 12-24、601318 12-24 的结论、失效位与文案一致性）；陈旧信号过滤 |

注：`test_pytdx_loader.py` 完全离线；`test_backtesting.py` 与部分真实行情用例在无本地通达信数据时会跳过。
本轮专项报告：`.audit/audit_signals.md`（信号规则与原文逐课对照）、`.audit/associativity_design.md`（第33/36课结合律设计）、`.audit/data_layer_report.md`（数据层：一服务器一线程/翻页全历史/实测；结构规则审计增量结论已并入该报告与递归/数据层实现）、`.audit/audit_backtest.md` 与 `.audit/bt_strict_b2.md`（回测基线、严格二类校正与回测差异）、`.audit/bt_strict_lesson.json` 与 `.audit/bt_new_switches.json`（严格默认口径下第106/107/93课过滤三组样本+pooled180 消融、第24课提前背驰与第17课持有口径对照）、`.audit/audit_web.md` 与 `.audit/web_update.md`（Web 覆盖与端到端验证）、`.audit/recursive_ladder_report.md`（相邻递归阶梯 `1d←60m←30m←15m←5m←1m`：全量取数、链构造与父级全历史回退、Web/CLI 验证、覆盖率实测与限制）、`.audit/tmp/webcheck_run_final/`（8765 重启后的 20 张截图与结果）、`.audit/trade_view_design.md`（交易决策视图契约）、`.audit/trade_view_validation.md`（交易决策历史时点回放与统计）、`.audit/web_trade_view.md`（交易决策面板联调与截图）。

## 免责声明

本项目仅做纯 K 线缠论结构分析，输出内容为结构状态描述与结构参考位，不构成任何投资建议或交易指令。
