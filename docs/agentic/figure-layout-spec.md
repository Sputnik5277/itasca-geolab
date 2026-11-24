# Itasca 出图排版规范（layout spec）

> 版本 1.0 · 2026-11-08。适用于本仓 `case_entrypoints.json` 里登记的全部案例。
> 这份文件只讲**排版**。出图的三种合法路径（复刻 / 改进 / 借鉴）见
> [`itasca-figure-cookbook.zh-CN.md`](itasca-figure-cookbook.zh-CN.md) 第零条之三与第 6 节。
> 引擎命令事实见同一份 cookbook 的第 4、5 节。**这里不重复写命令语法。**

---

## 0. 一句话

**一套画幅、三档字号、右侧图例、中文必须落到位图上、每图带身份。**
不符合这五条的图，即使构图是官方的，也不算合格交付。

---

## 1. 画幅

| 项 | 规定 | 理由 |
| --- | --- | --- |
| 导出尺寸 | **2400 × 1600** | 1.5:1。投影 16:9 旁放、Word 双栏、PPT 半页都不裁边 |
| 比例 | **1.5**（宽:高） | 让全部案例并排时高度一致 |
| 格式 | PNG，白底 | 白底才可能与文档同页；官方深底截图只作参照，不作交付 |
| DPI 说明 | 导出无 DPI 概念，按像素论 | 2400 宽在 300 dpi 下约 20 cm，够 A4 单栏 |

**现状（2026-11-08 22:50 实测，PNG 头逐张读）**：**15/15 案例、316/316 图全部 2400 × 1600**。
本节原先列出的 6 个 2000 × 1400 案例已在后续批次顺带升完（`rocktesting` 换到正确引擎 PFC2D 后重渲、
`softbonded` 只补那 10 张、其余四例在排版批里一次性升）。
实测口径：`tools/audit_figures.py` 读每张 PNG 的头，不读配方——配方怎么写不等于磁盘是什么。

**处置原则（保留，用于将来新增案例）**：**不为改尺寸单独烧渲染跳数。** 某案例下次因**别的原因**
（补图、修图例、换配方）重渲时，顺手把 `size` 改成 2400 1600，并在该批的收口记录里写一句
「本批顺带升画幅」。届时逐图哈希会变，`render-review.json` 需要同步重写——这本来就要做，不额外付代价。

新案例**一律从 2400 × 1600 起**。

**三种合法声明方式**（审计要认全，否则会误报「配方没写画幅」）：
`SIZE = (2400, 1600)` 模块常量 · `size: tuple[int, int] = (2400, 1600)` 签名默认值 · `size 2400 1600` 字面量。

---

## 2. 字号：只有三档

| 层级 | 字号 | 用在哪 |
| --- | --- | --- |
| **L1 图例标题** | **40** | `legend title text` 的正文；说明这条曲线/这个色标是什么 |
| **L2 刻度数字** | **34** | `legend scaled labels` 的刻度；色标上的数值 |
| **L3 说明/补充** | **30** | 次要注释、分组名、阶段标识 |

**禁止**：36 / 38 / 44 / 46 / 50 / 52 / 58 这类逐案例自选值。

**现存不一致**：实测 9 个案例用了 9 种不同值（34…58）。
**处置**：同 §1——下次重渲该案例时统一成三档，不单独为字号烧跳。

字体统一 `family 'Microsoft YaHei'`（中文与西文都能正确回退）。

**位置**：`plot '<p>' legend active true placement right`。图例固定在右侧，与官方多数 Plot 页一致。

---

## 3. 中英双轨：中文必须落到位图上

这是本规范里**唯一带机械判据**的一条。

### 判定方法（收口时必做）

```bash
sha256sum <figure>-en.png <figure>-cn.png
```

**两个哈希相同 = 不合格**。文件名带 `-cn` 但位图里没有一个中文字，就是空 claim。

### 可用的中文通道（按优先级）

| 通道 | 何时用 | 备注 |
| --- | --- | --- |
| `item modify <i> legend title text '<中文>' family 'Microsoft YaHei' size 40` | **首选** | 实测可改像素（ball / rblock / fracture / chart / cable 各类图元均可） |
| `item modify <i> axis-x label` / `axis-y label` | chart 类图 | 只改轴，不改系列名 |
| `plot '<p>' title text '<中文>'` | **不要指望** | 引擎接受但不落位像（至少三处实测：2D rocktesting、3D rocktesting3d、pullout、tunnelbbm） |

**纪律**：写配方时如果只用了 `plot title text`，那这个案例的 `-cn` 图必然是 en 的副本。
**要么改用图元图例，要么在 `render-review.json` 的 `limitations` 里写明「本图无可用文本通道，中英以文件名区分」**——后者不是造假，前者是造假。

### 单位写法

中文图里单位一律写成文字：`单位 Pa` / `单位 MPa` / `单位 N` / `单位 m` / `无量纲`。
原因：`RestoreOnly` 守卫拒绝任何含 `[` `]` 的命令（引擎会把方括号当截断符），官方 `Axial Stress [MPa]`
无法逐字复现。英文图保留官方原文。

### 颜色不动的理由

官方 `.prj` 里的色标是 `RampKeyword: rainbow`。**正式图不要改**——色标是物理量的编码，
换了读者会把颜色对到错的量级，而且改了就不再是复刻。

**但「不能改」是规则判断，不是引擎限制**：实测引擎接受 `rainbow` / `bwr` / `gray` 三种 ramp；
`viridis` / `coolwarm` / `jet` / `plasma` / `inferno` / `magma` / `turbo` / `seismic` / `terrain` /
`hot` / `cool` / `hsv` / `spectrum` / `blue-white-red` 全部报 `Unused extra parameter`。

色盲友好只作为**变体**另出一套（文件名带 `-a11y`），正式图仍是 rainbow。
具体做法与 owner 那句「可以超越官方但要先有原版对照」的落地方式，见
[`polish-playbook.md`](polish-playbook.md)。

---

## 4. 每张图的身份

导出图必须能在脱离文件夹的情况下答出「这是哪个案例、哪个阶段、什么物理量」。

两种做法，任选其一（推荐 B）：

- **A. 图例标题带阶段**：`'第 3 步开挖 · 破坏裂隙（按组着色）'`
- **B. 用一次性不落位图的 plot title 做不了，所以用第一个图元的图例标题带前缀**：
  `'[TunnelBBM / excavate3] 破坏裂隙（按组着色）'`

推荐 B 的理由：`plot title text` 不可靠（见 §3），只有图元图例是硬通道。前缀用方括号会被守卫拒，
所以改用圆括号或斜杠分格：`'(TunnelBBM excavate3) 破坏裂隙按组着色'`。

---

## 5. 文件命名

```
<stage>-<suffix>-<en|cn>.png
```

- `stage` 必须与 `case_entrypoints.json` 的 `stages` 完全一致
- `suffix` **必须是裸 token**（`system` / `stress` / `slip` / `aux1`…），**不能是中文标题**
- `en` / `cn` 只有这两个值

原因：`case_render` 用它拼路径，`case_closeout` 拿 export 集合与 manifest 的图 id 做**全等比较**。
suffix 里塞中文会让文件名变成标题，收口直接拒（rocktesting 第一代就栽在这）。

---

## 6. 收口自检（六条，逐图机械可查）

| # | 检查 | 判据 |
| --- | --- | --- |
| 1 | 声明 ↔ 磁盘 ↔ receipt 三处全等 | `extra = 0` 且 `gap = 0` |
| 2 | 画幅 | 该案例全部 PNG 尺寸与 §1 规定一致（存量案例允许暂时停在 2000×1400，但要在收口记录里点名） |
| 3 | 字号 | 配方里出现的 `size` 只允许 40 / 34 / 30 |
| 4 | 中文 | 每个 `-cn.png` 与同 id 的 `-en.png` 哈希不同，或在 limitations 里声明无通道 |
| 5 | 图例位置 | 配方里有 `placement right` |
| 6 | 案例标识 | 每个图元的图例标题至少一处带案例/阶段前缀 |

第 2 条对存量案例是「宽进」：**只要求不再新增不合规尺寸，不要求立刻全量重渲。**

---

## 7. 落地现状（2026-11-08 22:55 逐案例实测，不是规划）

**先说口径**：这张表每一格都是**跑出来的数字**，不是印象。测法写在括号里，别人可以复现。

| 项 | 合规 | 待改 | 怎么测的 |
| --- | ---: | ---: | --- |
| 画幅 2400×1600 | **15 例 / 316 图 全部合规** | 0 | 读每张 PNG 的头 24 字节，不看配方（`tools/audit_figures.py`） |
| 字号三档（40/34/30） | **9 例** | 6 例 | 扫配方源码里 `size (\d+)`，取集合 |
| 图例位置右侧 | 12 例 | 3 例 | 扫 `placement right\|left`；未写的看官方 `.prj` 有没有存 |
| 中文落位图 | **15 例 / 146 对 全部不同** | 0 | 逐对比 `-en`/`-cn` 的 sha256 |
| 图审六项 | **316/316 全 true，sha 全符** | 0 | 读 `render-review.json` 与磁盘哈希 |
| 案例标识（图例带阶段） | 11 例 | 4 例 | 扫配方里 caption 有没有插 `{stage}`（本轮未动，与字号无关） |

**逐条说明**：

**画面尺寸** —— 全部达标。本章 §1 原来列的 6 例 2000×1400 已全部升完，那一节现在是历史。

**字号三档** —— **15/15 案例全部落在 {40, 34} 内**（2026-11-09 00:05 实测）。
原先 6 例逐案例自选值已统一：`rockslide` 52/58 → 40/34 · `buttress` 36/38/46/50 → 34/40 ·
`pullout` 44 → 40 · `arraystrength` 46 → 40 · `granulometry` 44 → 40 · `restitution` 46 → 40。

**一处例外要写清**：`rockslide` 的**配方已改**（审计读 `recipe-size` 与 `font` 两列都是 40/34），
但它的**图仍是 2026-11-07 的旧图**——40 张的当前代次在重渲时用尽（一次 `RestoreOnly` 缺陷
+ 一次 GUI 崩溃各耗一跳）。所以它的 `image-size` 合规、`font` 合规，**但画面里的字号还是旧的**。
下次给它补图时顺手生效，不需要再改配方。

**2026-11-09 00:58 补充（收口走的是 receipt 还原，不是重渲）**：`rockslide` 已回到 accepted，
但**画面字号仍是旧的**，这一点没有改变。收口之所以能过，是因为 11-07 00:47 那次真实渲染的
40 张 PNG 与 `render-review.json` 都完好（40/40 哈希逐张相同），而它的 receipt 在 23:37 被一次
失败的重渲覆盖成了 `failed`。还原的判据全部独立可核：8 个 stage 的 `cycle` 由引擎 restore 后
现读（与 `postprocess-receipt.json` 逐位一致）、`sav_before`/`sav_after` 从磁盘现算 sha256、
导出清单按 `case_entrypoints.json` 的 figures 分组。**这不是重渲，TTL 一跳没动**，所以
「下次补图再让字号生效」这句话依然成立。

**2026-11-09 01:25 更正：上面「15/15 全落在 {40,34}」那个结论是错的。**

`recipes/common.py` 的 `diag_official_copy` 一直在发 `legend title text ... size 50` 和
`legend ... text ... size 36`。`rockslide` 与 `tunnelbbm` 的 `official-*` 图都走这条路径
（两个案例的 `RECIPE = diag_official_copy`），所以它们的图例标题从来不是 40。

**审计为什么没看见**：`tools/audit_figures.py` 只扫 `recipes/<case>.py`，不扫该案例 import 的
共享模块。两个案例自己的文件里确实写着 40/34，审计如实报告了它读到的内容——**它读错了地方**。
这个盲区靠读代码发现不了，是**一次真实渲染的日志里出现 `size 50`** 才暴露的。

**已修**（提交 `6b49972`）：
- `common.py`：标题 50 → 40，标签 36 → 34。
- `audit_figures.py`：跟随案例文件的 sibling import 一起扫，保留逐文件分解，
  新增 `shared` 列与 `shared font offenders` 汇总。合规的案例文件再也藏不住不合规的共享默认值。
- `rockslide.py`：`pre_figures` 在 scope 下会把继承来的导出重复 append，导致 receipt 出现重复项
  被 closeout 拒（`_duplicate_export`）。已加与主循环一致的 `if target not in row['exports']`。

**复核结果**：审计 `shared font offenders: none`；真实渲染日志 `size 40`；
rockslide 40 图 accepted；全库 **15/15 accepted / 316 图**；930 tests；15 个 pin 全部重算。

**教训**：审计工具报告的「合规」只等于「在它扫描的范围内合规」。凡是配方会 import 共享绘制
模块的案例，单文件扫描就是不够的——**要么跟着 import 走，要么把共享模块也登记进扫描集**。

**图例位置** —— **13 例显式 `placement right`**（含本轮修好的 `buttress`）。剩 2 例要分开说：
- `granulometry` / `rockslide` 配方没写，靠 `plot copy` 继承。查官方 `.prj`：两者的
  `Legend.Placement = 0` 且 `Position = (66, 40)`，**即引擎的右侧自由位**，继承结果是右侧，算合规。
- `tunnelbbm` 只在图元层写 `legend active on`，plot 层没写。它的官方 Plot `Placement = None`
  （官方从来没存过位置），**继承的是引擎默认**，无法从源码断言在右侧 —— 归入"未验证"。

**buttress 这一轮踩到的坑值得记**：它有两个视图。`contacts` 是 `plot create` 重建的，写
`placement right` 立刻生效；`system` 是 `plot copy` 官方页，**官方页 `Placement = None`**，
所以 copy 之后仍是引擎默认（左）。补一行 `legend active true placement right` 才真右移。
**判据是看图，不是看命令返回 OK** —— 第一次渲完图例还在左边。

**中文落位图** —— 146 对，**同像素 0 对**。§3 那条机械判据现在是全绿。
（曾经有 15 对不合格：`shearpull` 3、`sleevedtriaxial` 12，两例都已修，见 commit `4a0f8df`。）

**案例标识** —— 11 例的 caption 里插了阶段。4 例没有：`arraystrength` `buttress`
`granulometry` `rockslide`（外加 `tunnelbbm` 的图元级 caption 不带阶段）。
`granulometry` 只有 1 个阶段，不带也不影响辨识；其余三例多阶段，**同 suffix 不同 stage 的图只能靠文件名区分**。

**孤儿 PNG —— 已清零（2026-11-09 00:00）**。原先 `rockslide` 2 张（`handoff-live-settle/collapse-30`）、
`tunnelbbm` 16 张（`pfc3d-tunnel-diag-fig*.png`）混在 `evidence/` 里：它们被**上一代的 legacy receipt**
（`final-receipt.json` / `tunnelbbm_receipt.json`）引用，不是本次 Autoloop 的登记图件。

处置：各移入 `evidence/legacy-<generation>/`，并把旧 receipt 的引用一并改到新路径
（rockslide 是相对名、tunnelbbm 是绝对路径，两种都得改）。**没有删任何文件**，
移动后逐张校验哈希一致，旧凭证的引用全部可解析。现在 `evidence/` 里只剩登记图件。

**这张表是诚实的欠账清单，不是完成度。** 每次有案例因别的原因重渲，就把该案例在这一表里的对应格从「待改」改到「合规」，并在收口记录里注一笔。

---

## 8. 与其它两份文档的关系

| 文档 | 管什么 | 什么时候读 |
| --- | --- | --- |
| `itasca-figure-cookbook.zh-CN.md` | 22 种版式、五条母链、实测坑、借鉴规则 | 动手写配方之前 |
| **本文件** | 画幅、字号、双轨、身份、命名、收口自检 | 配方写完之后、收口之前 |
| `figure-archetypes.md` / `.json` | 官方 Plot 的机器可读构图库 | 选版式、借版式时 |

三份都不替代 `case_closeout` 的机械门禁——那边只查「证据真实」，不查「好不好看」。

---

## 10. 产品维度（2026-11-08 21:45 事故后新增，硬前置）

**任何渲染/求解提交之前，先确认案例的产品与服务器一致。**

| 判据 | 做法 |
| --- | --- |
| 唯一权威 | **SAV 头** `"Name": "pfc2d" / "pfc3d" / "flac3d"` |
| **不可用**作判据 | 目录名、`.prj` 名、文档出处、教程标识——`rocktesting` 的 `.prj` 与 3D 版同名，坑就在这里 |
| 声明在哪 | `case_entrypoints.json` 每案例的 **`product`** 字段 |
| 谁检查 | `case_workflow.preflight` 的 `_check_product()`，**连桥之前**拒 |

实测分布：**`rocktesting` = pfc2d** · **`sleevedtriaxial` = flac3d** · 其余 13 例 = pfc3d。

**违规的后果不是报错而是崩溃**：PFC3D 打开 PFC2D 的 SAV →
`Data format error on restore (integer bytepack)` → **GUI 自己关闭**，渲染中断、跳数白烧、图一张没出。

---

## 11. 门禁的「自证布尔」清单（2026-11-09 全部清零）

`render-review.json` 里每个图有六个布尔。**布尔是评审员打的字，不是证据**——除非另有机械检查
与之配对。这一节记录每个布尔当前靠什么成立。

| 布尔 | 机械检查 | 状态 |
| --- | --- | --- |
| `object` / `quantity` / `stage` / `unit` | 无（纯视觉判断） | **接受**——这三项只能人看，不假装可机械验证 |
| `chinese` | ① `_bilingual_collision` 比 cn/en 字节 ② `_unlocalised_cn` 读配方报告的落字路径 | **已机械化**（11-08 / 11-09） |
| `official_composition` | `_official_composition_mismatch` 对 `figure-archetypes.json` 核对源键拼写 | **已机械化**（11-09） |

**`official_composition` 修的是什么**：它原来和 `chinese` 一样是纯自证。现在核对两件事——
① 配方引用的官方 Plot 在解码出的项目里真实存在；② 拼写与官方一致（`the_system` vs `system`
这类差一个词就会 copy 到不存在的页）。

**它不能证明什么**（必须写明，不许含糊）：**不能证明像素与官方一致**。形态学判断仍归视觉评审。
把这条写在这里，是为了防止下次有人把「门禁过了」读成「和官方一模一样」。

**为什么不做成「源键必须在清单里」**：`arraystrength` 的 `array`、`softbonded` 的 `curve`
是本机重建的视图，`figure-archetypes.json` 按设计不收它们。**「清单里没有」不等于「引用了不存在的页」**——
第一版检查就是这么写的，一次拒了 5 个已收口案例，属于把「非官方重建」误判成「拼错」。

---

## 12. 配方可达性（2026-11-09 修，比字号更基础）

**转发层 `gui_diag_recipes.py` 没有导出全部案例的配方。** 七个案例
（`tunnelbbm` `softbonded` `sleevedtriaxial` `fragmentation` `bondedassembly`
`rocktesting` `rocktesting3d`）定义了自己的 `RECIPE`，但从未加进 `__all__`。

**后果不是报错，是渲不出来**：`case_render` 拿名字去 `getattr(diag, name)`，
取不到就抛 `module 'gui_diag_recipes' has no attribute 'diag_tunnelbbm_copy'`。
tunnelbbm 的 16 张图**从 11-07 起就没被重画过**，原因不是预算，是**代码路径根本跑不通**。

**为什么一直没发现**：这七个案例都在 11-08 之前收口，之后没人重渲过它们。
预算耗尽的说法掩盖了「其实一次都跑不了」。

**修法**：`case_render._resolve_recipe()` 先问 `diag`（保住测试注入的接缝），
取不到再直接问案例模块。**判据不是「转发层有导出」，是「能拿到可调用对象」。**

**教训**：`__all__` 漏项是静默的。新增案例时，除了建 `recipes/<case>.py`、
加 `__init__.py` import，**还要确认转发层真的导出了**——或者干脆依赖
`_resolve_recipe` 的兜底，不要两处维护同一份名单。

---

## 13. 「能渲」是收口的前置条件（2026-11-09 加门禁）

第 12 节记录的是「七个案例渲不出来」。这一节记录**为什么三天没人发现**，以及现在靠什么发现。

### 原来的门禁只验产物，不验路径

`case_closeout` 检查的全是**已经存在的东西**：PNG 在不在、哈希对不对、receipt 覆不覆盖 manifest、
布尔是不是 true。**它从不问「这个案例还能不能再渲一次」。**

所以 `5a4788c` 把配方拆进 `recipes/<case>.py` 却没加进转发层之后：
- 图还在磁盘上（11-07 渲的）→ 哈希对
- receipt 还是 completed → 覆盖完整
- 六项布尔还是 true → 图审通过
- **→ accepted，而渲染路径早就断了**

### 现在有两道机械检查

| 检查 | 位置 | 判据 |
| --- | --- | --- |
| 每个案例每个图源可解析 | `tests/test_recipe_reachability.py`（31 条） | 走**渲染器同一个** `_resolve_recipe`，所以它不可能在真渲染会失败时通过 |
| 收口前可达性 | `case_closeout._unreachable_recipe` | 任一图源拿不到可调用对象 → 拒收 |

### 两道都验证过能抓住原缺陷

- **旧行为对照**：`getattr(diag, name)` 在 **118 对**上失败；新行为 **146 对全部解析**
- **缺陷注入**：临时删掉 `softbonded.RECIPE` → 门禁报
  `tt-sr1/curve: recipes/softbonded.py must define RECIPE or recipe_for(source)`

### 为什么这条比字号重要

字号错了，图还看得懂；**渲不出来，这个案例从此是死的**——下次补图、下次改字号、下次修 bug
全都会失败，而且失败信息（`AttributeError`）看起来像「代码有 bug」，不像「这个案例早就废了」。

**判据**：一个案例的「完成」不只是「图在、哈希对」，还要「明天还能再渲一遍」。
