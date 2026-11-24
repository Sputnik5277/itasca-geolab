# GUI 出图手册 · 复用现有版式（Itasca PFC / FLAC3D）

> **适用范围**：这是 `lu/main` fork 的分支本地文档。样图路径相对
> `D:/CodexSidecars/work/<case>/evidence/`，只有产出这些图的那台机器能直接打开；
> 换机器时把路径当「该案例的 evidence 目录」来读，文件名本身是稳定的。
> 命令链部分与机器无关，可直接套用。
> 正文里标注为「官方教程截图」的两张（SRM / Rock Testing）不是本机渲染产物。

> 生成时间 2026-11-08 13:1x（本地 UTC+8）
> 实测基线：本分支 `lu/main`，13 案例 accepted / 202 图（2026-11-08 实测）。
> 测试：`tests/` 收集 **923** 例；仓库根目录整体 `pytest` 收集 **1350**，多出的 427 例来自 `itasca-mcp-bridge/tests/`。
> 图式库：`figure-archetypes.md`（人读 113 行）· `.json`（机器读，50 条）
> 图式库统计（现查，非记忆）：来源 **15**（13 已收口案例 + SRM + Rock Testing）· 官方 Plot **50** · 版式 **22** · 含 chart 的 Plot **22**（chart 系列合计 70 条）

---

> **「GUI 出图」是什么形态**：本手册的命令链就是 PFC/FLAC3D **GUI 的 Plot 命令语法**，
> 既能在 GUI 命令窗里逐条手工粘贴执行，也能通过 MCP 桥（`it.command`）在同一个引擎里跑。
> 两者的构图结果一致；走桥的好处是有 preflight 门禁与 receipt 哈希可查。

## 0. 三分钟上手

新项目要出图，**不要从零发明图语**。四步：

```
① 查库选版式   → figure-archetypes.md 第二节（按图元构成归类）
② 抄已跑通的链 → recipes/<case>.py 里对应的函数，不要自己发明命令顺序
③ 换物理量     → 自己的属性名 / 表名 / history 名 / 轴标签（见 §4 对照表）
④ 声明来源     → 复刻？改进？借鉴？每张图各自写（见 §6）
```

**三条合法路径（第三条 2026-11-08 已由 owner 确认为生效规则）**

| 路径 | 什么时候走 |
| --- | --- |
| **复刻** | 官方 `.prj` 有对应 Plot → 默认走这条，`copy` 官方 Plot 再改文字 |
| **改进** | 官方有图但有缺陷（缺单位 / 图例失效 / 乱码 / 机位遮挡）→ 先 100% 复刻，再逐条写改了什么、依据是什么 |
| **借鉴** | 官方**没有**对应 Plot（或官方那张是空图不可用）→ 声明「版式借自 `<案例>/<Plot>`」，四要素写全 |

**唯一禁止的**：不看任何官方图，自己按「应该长什么样」画。

---

## 1. 能出什么：22 种版式总表

状态图例：

- ✅ **本机有成图 + 可直接抄的链**
- ⚠️ 官方有图，但**本机成图是重建的**（不是 copy 官方）
- ❌ **缺口**：官方有图，本机没出（见 §11）
- 🚫 **不要借**：空图或官方内部模板页

样图路径均为 `D:/CodexSidecars/work/<case>/evidence/<文件名>`，括号里是代表 Plot。

| # | 版式（图元构成） | 代表 Plot | 本机样图 | 可抄配方（文件:行） | 状态 |
| --- | --- | --- | --- | --- | --- |
| 1 | `chart` | softbonded·`triax`（1 图元 5 series）/ bondedassembly·`stresses` / fragmentation·`wall forces` | `softbonded/evidence/triax-overlay-stress-strain-cn.png`、`bondedassembly/evidence/final1-stresses-cn.png`、`fragmentation/evidence/case2-wall-forces-cn.png` | `recipes/softbonded.py:97-135`（E/D）· `recipes/bondedassembly.py:81-87`（B） | ✅ |
| 2 | `geometry,ball` | rockslide·`slope`/`Perspective_10`/`Perspective_20` · restitution·`system` · bondedassembly·`the_system` | `rockslide/…/collapse-10-official-cn.png`、`restitution/…/final-system-cn.png`、`bondedassembly/…/balls-system-cn.png` | `recipes/common.py:20-50`（A） | ✅ |
| 3 | `ball,geometry` | sleevedtriaxial·`Displacements`/`ContactForces` · shearpull·`Blocks` | `sleevedtriaxial/…/ucs-displacements-cn.png`、`ucs-contact-forces-cn.png` | `recipes/sleevedtriaxial.py:37-53`（A） | ✅ |
| 4 | `ball` | tunnelbbm·`disp` · bondedassembly·`force_chains` | `tunnelbbm/…/excavate1-disp-cn.png`、`bondedassembly/…/final2-force-chains-cn.png` | `recipes/tunnelbbm.py`（走 `common` 的 A）· `recipes/bondedassembly.py`（A） | ✅ |
| 5 | `ball,ball,ball` | tunnelbbm·`geometry` · buttress·`the_system` | `tunnelbbm/…/BBM_Geometry-geometry-cn.png`、`buttress/…/buttress_failing-system-cn.png` | `common.py`（A）· `recipes/buttress.py:28-42` | ✅ |
| 6 | `ball,ball` | tunnelbbm·`stress` · bondedassembly·`forces`（右半是平移副本） | `tunnelbbm/…/excavate1-stress-cn.png`、`bondedassembly/…/final1-forces-cn.png` | `common.py:20-50`（A） | ✅ |
| 7 | `ball,chart` | slidingwedge·`the_system` · granulometry·`system` | `slidingwedge/…/ini-system-cn.png`、`granulometry/…/sample-psd-cn.png` | `recipes/slidingwedge.py:22-32` · `recipes/granulometry.py:26-33` | ✅ |
| 8 | `ball,unknown` | arraystrength·`system1`/`system2` | `arraystrength/…/as-ball-cn.png` | `recipes/arraystrength.py:46-63`（C，重建） | ⚠️ |
| 9 | `empty` | restitution·`Plot05`（HiddenPlots）/`Plot06`（Plots） | 无 | — | 🚫 |
| 10 | `ball×12` | rockslide·`templates` | 无 | — | 🚫 官方内部模板页 |
| 11 | `ball,fracture` | tunnelbbm·`slip` | 无 | — | ❌ |
| 12 | `chart,fracture×4` | tunnelbbm·`failure`（chart + 4 层裂隙，官方自身图元混排） | 无 | — | ❌ |
| 13 | `ball×4` | tunnelbbm·`fragment`（四步开挖碎块） | `tunnelbbm/…/excavate1-fragment-cn.png` | `common.py:32-36`（按已完成步数开关图例） | ✅ |
| 14 | `unknown,ball,geometry,ball,geometry` | pullout·`Grout Stress`（锚索灌浆应力 + 两套平移模型） | `pullout/…/pullout1-grout-cn.png` | `recipes/pullout.py:33-38`（A + 透明 F） | ✅ |
| 15 | `ball,geometry,unknown,ball,geometry` | pullout·`Axial Force` | 无 | — | ❌ |
| 16 | `geometry,ball,ball,ball,geometry,unknown` | softbonded·`system`（官方最复杂的系统图） | 无 | — | ❌ |
| 17 | `ball,geometry,geometry` | sleevedtriaxial·`ModelGeometry`（试样 + 套筒两层几何） | `sleevedtriaxial/…/ucs-geometry-cn.png` | `recipes/sleevedtriaxial.py:37-53` | ✅ |
| 18 | `chart,geometry,ball` | sleevedtriaxial·`TestResults` | `sleevedtriaxial/…/ucs-test-results-cn.png` | `recipes/sleevedtriaxial.py:37-53`（B） | ✅ |
| 19 | `geometry,ball,ball,fracture` | fragmentation·`system`（碎块化终态） | `fragmentation/…/case2-system-cn.png` | `recipes/fragmentation.py:47-71`（B） | ✅ |
| 20 | `geometry,ball,geometry` | bondedassembly·`the_system2` | `bondedassembly/…/initial-system2-cn.png` | `recipes/bondedassembly.py:73-87` | ✅ |
| 21 | `ball,ball,fracture` | SRM·`system`（完整 + 预制裂隙并列） | `work/prompt-c-refs/p3d-tuto-srm-all.png`（**官方教程截图，非本机生成**） | — | ⚠️ 只有官方截图 |
| 22 | `chart,ball,fracture` | Rock Testing·`system`（单轴压缩主图） | `work/prompt-c-refs/p3d-tuto-rocktest-fj-ucs.png`（**官方教程截图**） | — | ⚠️ 只有官方截图 |

**合计（逐行数出来的，不是估的）**：本机已复刻成图、可直接抄链 **13 种**（✅ 第 1–7、13、14、17–20 行）；有官方图但本机成图只能算借用或截图 **3 种**（⚠️ 第 8 行重建、第 21/22 行只有官方教程截图）；缺口 **4 种**（❌ 第 11、12、15、16 行）；**不要借** 2 种（🚫 第 9/10 行，空图与官方内部模板页）。合计 22。

---

## 2. 怎么选：按「我要展示什么」倒查

| 我想展示 | 版式 | 抄哪张 | 说明 |
| --- | --- | --- | --- |
| 应力-应变 / 力-位移 / 时间过程曲线 | `chart` | softbonded·`triax`（多 series 叠加）、bondedassembly·`stresses`（3 条主应力） | 曲线在 `.prj` 里已带颜色与线型，copy 最省 |
| 试样 + 边界盒 | `geometry,ball` | bondedassembly·`the_system` | 官方机位已调好，不要自己算 |
| 试样 + 套筒 / 双层几何 | `ball,geometry` / `ball,geometry,geometry` | sleevedtriaxial·`ModelGeometry` | 套筒类实验的标准页 |
| 只要一层球按某个量着色 | `ball` | restitution·`system` 的重建链（C） | 官方那张若是单色重建，用矢量着色 |
| 三层球（实体 / 接触 / 属性） | `ball,ball,ball` | buttress·`the_system` | 图元 1/2/3 顺序是引擎顺序，需从 `.prj` 对 |
| 两套模型并列对照（如"线性力 vs 胶结力"） | `ball,ball` | bondedassembly·`forces` | 右边那套是**平移副本**，copy 自动继承偏移 |
| 模型 + 同页曲线 | `ball,chart` | slidingwedge·`the_system`、granulometry·`system` | 左右分栏由官方定 |
| 试样 + 裂隙网络 | `ball,fracture` | tunnelbbm·`slip`（缺口） | 本机没有成图，借用时要核对 fracture 图元数 |
| 曲线 + 多层裂隙对照 | `chart,fracture×4` | tunnelbbm·`failure`（缺口） | 官方这张图元混排、标签叠压，属"官方缺陷" |
| 碎块化终态 | `geometry,ball,ball,fracture` | fragmentation·`system` | 球按碎块编号着色 |
| 结构单元（锚索 / 锚杆）在块体内部 | `unknown,ball,geometry,…` | pullout·`Grout Stress` | 必须调 `transparency`，见 §3.6 |
| 力链 | `ball`（力链页） | bondedassembly·`force_chains` | 图元名由引擎给 `Contact force` 类标题 |
| 位移云图 | `ball,geometry` | sleevedtriaxial·`Displacements` | |
| 接触力矢量 | `ball,geometry` | sleevedtriaxial·`ContactForces` | 官方是真矢量图元，重建通常做不到同样密度 |
| 速度 / 位移大小（无官方图时） | `ball` | restitution 重建链（C） | 必须声明借鉴 |

---

## 3. 怎么抄：五条母链 + 一条辅助链

**所有链的共同形状**（这是 `RestoreOnly` 的白名单，不是风格建议）：

```
每条命令都以 plot 开头 · 单行 · 无分号 ; · 无方括号 [ ]
```

违反任一条 → 渲染入口立刻抛 `ValueError: Render recipes may issue one literal Plot command only`
（`case_render.py` 的 `RestoreOnly.command`）。

下面每条链都来自**已 accepted 的配方**，不是文档抄来的。

### 3.1 母链 A：copy 官方图 + 只改图例（最省，优先用）

出处 `recipes/common.py:20-50`（`diag_official_copy`，rockslide / tunnelbbm 共用）。

```python
plot '<新名>' delete                                   # 已存在则先删（失败容错）
plot '<官方名>' copy '<新名>'                            # 构图 / 机位 / 色标 / 范围一次继承
plot '<新名>' item modify <i> legend active on title active true text '<中文标签>' family 'Microsoft YaHei' size 36
plot '<新名>' item modify <i> legend count active off    # 关掉假的 Contacts (0) 类计数
plot '<新名>' item modify <i> legend scaled labels active true size 34 labels-maximum 7   # 数值型
plot '<新名>' item modify <i> legend named label active false                            # 类别型（geometry / fragment）
plot '<新名>' export bitmap filename '<out.png>' size 2400 1600
```

要点：

- `<i>` 是**引擎的图元序号（1 起）**，顺序来自 `.prj`，不是自己猜的。官方 `stress` 页是 1=最小主应力、2=最大主应力；`slope` 类页的球图元是 **2** 不是 1。
- 类别型图元（块编号、碎块编号）要把 `named label` 关掉，否则会枚举几百个编号把画面撑烂。
- 数值型图元把 `count` 关掉、`scaled labels` 打开 —— 这是修「图例失效」的标准动作。

### 3.2 母链 B：copy 官方图 + 只改轴（chart 类）

出处 `recipes/bondedassembly.py:81-87`、`recipes/fragmentation.py:57-71`、`recipes/sleevedtriaxial.py:48-53`。

```python
plot '<新名>' delete
plot '<官方名>' copy '<新名>'
plot '<新名>' background 'white'
plot '<新名>' title text '<标题>'
plot '<新名>' item modify 1 axis-x label '<X 名 单位>'
plot '<新名>' item modify 1 axis-y label '<Y 名 单位>'
plot '<新名>' export bitmap filename '<out.png>' size 2000 1400
```

要点：

- **官方固定轴不要动**。`sleevedtriaxial·TestResults` 的 X 0–1.8 % / Y 0–3.5e6 Pa 是官方写死的，改了就不再可比。
- 是否写死可以从 `.prj` 解码得到（`itasca_official_plots` 的 `axis_x_fixed` / `axis_y_fixed`）。
- `plot '<p>' title text '<s>'` 合法；`plot '<p>' title '<s>'` 被拒（softbonded 配方第 22 行记录的引擎事实）。

### 3.3 母链 C：重建 —— 一层球按矢量/标量着色

出处 `recipes/restitution.py` 的 `diag_restitution_system`（无官方图可 copy 时的标准做法）。

```python
plot create '<新名>'
plot '<新名>' clear
plot '<新名>' background 'white'
plot '<新名>' legend active true placement right
plot '<新名>' item create ball color-by vector-attribute 'velocity' quantity mag color-options scaled ramp rainbow minimum automatic maximum automatic legend active on
plot '<新名>' item modify 1 legend title text '<标签>' family 'Microsoft YaHei' size 46
plot '<新名>' item modify 1 legend scaled labels active on size 34 labels-maximum 6
plot '<新名>' view center (x,y,z)
plot '<新名>' view eye (x,y,z)
plot '<新名>' view distance <d>
plot '<新名>' export bitmap filename '<out.png>' size 2400 1600
```

要点：

- **`color-options` 绝不能落在命令末尾**（详见 §5 附录 6.1），后面必须还有 `legend active on` 之类子句。
- 量程显式写 `minimum automatic maximum automatic`，否则自动量程可能不触发，图例两端都读 0。
- 机位要照官方图（`figure-archetypes.json` 的 `camera_eye`），不要凭空给。
- 这类图属于**借鉴**，必须声明（§6）。

### 3.4 母链 D：chart 绑 history

出处 `recipes/softbonded.py:123-135`（`SINGLE` 全表都用这条）+ `recipes/bondedassembly.py`（`stresses` 走 copy）。

```python
plot create '<t>'
plot '<t>' background 'white'
plot '<t>' title text '<标题>'
plot '<t>' item create chart-history history 's_zz' history 's_xx' history 's_yy' vs 'e_zz'
plot '<t>' item modify 1 axis-x label '<X>'
plot '<t>' item modify 1 axis-y label '<Y>'
plot '<t>' item modify 1 axis-x log off minimum automatic maximum automatic
plot '<t>' item modify 1 axis-y minimum automatic maximum automatic
plot '<t>' item modify 1 legend active on
plot '<t>' export bitmap filename '<out.png>' size 2000 1400
```

要点：

- **history 必须用名字绑，不能用 ID** —— 用 ID 会**静默得到一个空曲线**（不报错）。
- 多个 history 并列 = 多条曲线，同一个 item 内。
- `vs '<横轴 history 名>'` 决定横轴取哪条 history，不是轴标签。

### 3.5 母链 E：chart 绑 table（多 series）

出处 `recipes/softbonded.py:109-135`（官方 `triax` 页 = **1 个 chart 图元 + 5 个 Series**，解码所得）。

```python
plot create '<t>'
plot '<t>' background 'white'
plot '<t>' title text '<标题>'
plot '<t>' item create chart-table table '<表1>' style line name '<图例1>'
plot '<t>' item modify 1 table '<表2>' style line name '<图例2>'
plot '<t>' item modify 1 table '<表3>' style line name '<图例3>'
plot '<t>' item modify 1 axis-x label '<X>'
plot '<t>' item modify 1 axis-y label '<Y>'
plot '<t>' item modify 1 axis-x log off minimum automatic maximum automatic
plot '<t>' item modify 1 axis-y minimum automatic maximum automatic
plot '<t>' item modify 1 legend active on
plot '<t>' export bitmap filename '<out.png>' size 2000 1400
```

要点（这是本手册最容易传错的一条）：

- 官方 PlotPage 是**一个 chart 图元里装 5 条 Series**（SoftBonded `triax`，解码结果），所以正确形状是「1 个 item + N 个有名字的 series」，**不是 N 个 item**。
- 每条 series 必须**有自己的 `name`**；没有名字的多表塞进同一 item 会合并成一个填充多边形（见 §5 第 5 条）。
- `style line` 在 create 时给；**颜色和线宽不能通过 `item modify` 改**，用的是引擎自带调色板（配方注释里写死了这条实测事实）。
- 数据来自 `table`，来自 `history` 请走母链 D，不要混。

### 3.6 辅助链 F：让里面的东西看得见（透明 / 剖面 / 范围）

出处 `recipes/pullout.py:34-35`、`recipes/buttress.py:71-85`。

```python
plot '<新名>' item modify 2 transparency 92          # 块体透明，锚索才露出来
plot '<新名>' item modify 4 transparency 92          # 官方页里第二个块体图元
plot '<新名>' item create contact
plot '<新名>' item modify 2 color-by vector-attribute 'force' quantity mag
plot '<新名>' item modify 2 range group 'glued'      # 组名必须带引号！
```

**排查顺序**（`D:/CodexSidecars/work` 侧长期规则）：物体不显示时先怀疑**遮挡**（透明 → `cut active on` + `cut origin` + `cut normal` → 换机位），再怀疑属性。

---

## 4. 怎么改：换物理量的对照表

| 要换的 | 怎么换 | 实测约束 |
| --- | --- | --- |
| 球/接触的着色量 | `color-by vector-attribute '<attr>' quantity mag` | 已实测可用：`velocity`、`displacement`、`force`。其它名字用 `item create` 探测（`item create` 不被门禁拦） |
| 标量着色 | 用 `color-by` 的标量通路（关键字是 **`numeric-attribute`**，`scalar-attribute` 不存在） | 2026-11-07 实测 |
| 结构单元（锚索/锚杆）着色 | `item create structure-cable contour grout-stress`（**create 时给**） | 事后 `item modify ... color-by` 报 `Unused extra parameter 6`；`item modify ... contour name` 报 `Bad conversion of parameter 7` |
| 曲线数据（有 table） | `table '<表名>'` | 名字必须存在，写错 → 空曲线 |
| 曲线数据（有 history） | `history '<history 名>' ... vs '<x history 名>'` | ID 会静默空图 |
| 轴标签 | `item modify <i> axis-x label '<中文>'` / `axis-y label '<中文>'` | 中文可写；**不能含 `[` `]` `;`** |
| 单位 | 用文字：`单位 Pa`、`单位 MPa`、`无量纲` | 官方 `Axial Stress [MPa]` 无法逐字复现（方括号被门禁拒） |
| 标题 | `plot '<p>' title text '<标题>'` | 同上，且 `plot title` 对非 ASCII + 括号会报 `Bad conversion of parameter number 4`（shearpull 2026-11-07 实测） |
| 图例字号/字体 | `item modify <i> legend title text '<t>' family 'Microsoft YaHei' size <40\|34\|30>` | **三档制**，见 [`figure-layout-spec.md`](figure-layout-spec.md) §2。此前的 34–58 混用是欠账 |
| 配色（ramp） | `color-options scaled ramp <rainbow\|bwr\|gray>` | 引擎只认这三个；其余 13 个名字全部 `Unused extra parameter`。**正式图保持官方 rainbow**，只做无障碍变体时才换，见 [`polish-playbook.md`](polish-playbook.md) §4.1 |
| 逐图元标题（美化） | `item modify <i> legend title text '(Case stage) 物理量 单位'` | 美化前必须先把官方原版归档到 `evidence/_baseline-official-<date>/` |
| 图例位置 | `plot '<p>' legend active true placement right\|left` | |
| 机位 | `view center (x,y,z)` / `view eye (x,y,z)` / `view distance <d>` | 官方机位读 `figure-archetypes.json` 的 `camera_eye` |
| 背景 | `plot '<p>' background 'white'` | 官方多数是深色，本机统一白底 |

---

## 5. 五条必写进「坑」的实测记录

每条都给：**什么时候踩的 → 报什么错 / 什么症状 → 正解**。

### 坑 1 · 标题里不能有分号 `;`

- **时间**：2026-11-08，Fragmentation 首轮渲染。
- **报错**：`ValueError: Render recipes may issue one literal Plot command only`（`case_render.py` 的 `RestoreOnly`）。
- **原因**：Itasca 把 `;` 当注释起点，门禁直接拒含分号的整条命令。
- **正解**：标签改措辞（用 `；` 也不行，中文分号是另一个字符但**不要赌**，直接拆成两句或用逗号）。

### 坑 2 · 不能有方括号 `[` `]`

- **时间**：2026-11-08，SoftBonded（官方轴标签就是 `Axial Stress [MPa]`）。
- **报错**：同一条 `ValueError`（方括号与分号同属一个守卫）。
- **正解**：单位写成文字 `轴向应力 单位 Pa`；并在 `limitations` 里写明「官方方括号无法逐字复现，单位改文字表示」。

### 坑 3 · 配方必须**在 `main()` 里 import**（模块缓存）

- **时间**：2026-11-08，Fragmentation（**新建**入口也踩了，不只是改旧配方）。
- **症状**：改完代码，**同一个错误原样重现第二次**；日志里的命令跟文件内容对不上。
- **原因**：MCP 进程持有 `recipes/<case>` 的旧副本；模块级 import + `importlib.reload` 拿到的还是 reload 之前的函数对象。
- **正解**：

```python
def main():
    import itasca_personal.recipes.fragmentation as recipe_module
    importlib.reload(recipe_module)
    shim = DiagShim(recipe_module.diag_fragmentation_official_copy)   # 在 main() 里取
    # 再加一条业务守卫，比 reload 更可靠：
    for _suffix, cn, en in recipe_module.PLOTS.values():
        if ';' in cn or ';' in en:
            raise RuntimeError('Stale fragmentation recipe: caption still carries a semicolon')
```

- **判断信号**：改完代码同一错误复现第二次 = 缓存，不是改错了。

### 坑 4 · `copy` 之前必须 `project restore`

- **时间**：bondedassembly / sleevedtriaxial 入口在 2026-11-05~08 就写死了这个顺序（`render_sleeved.py` 头部 1–8 行有明确说明）。
- **症状**：直接 `model restore <sav>` 后 `plot '<官方名>' copy ...` 无源可拷——官方 Plot 存在 `.prj` 里，**SAV 里没有**。
- **正确顺序**（顺序不可换）：

```
project restore '<官方 .prj>'      # 把官方 Plot 带进会话
model restore '<stage>.sav>'       # 在官方 Plot 之下加载分支状态
```

- `model restore` 会**保留**已加载的 Plot，所以先 project 后 model 是对的；反过来不行。

### 坑 5 · `chart-table` 多表塞进一个 item 会变成一块填充多边形

- **时间**：2026-11-08，SoftBonded `triax` 叠图。
- **症状**：想要 5 条曲线，画出来是**一个填充面**（或整片色块），不报错。
- **原因**：同一个 chart item 里没有独立 `name` 的表被合并绘制。
- **正解**：照 §3.5，**每条曲线一个 `series`（都在同一个 item 里，各有自己的 `name`）**——第一条在 create 时给 `style line name`，后续用 `item modify 1 table '<表>' style line name '<图例>'`。
- **顺带纠正一个常见误传**：这条坑江湖上常写成「每曲线一个 item」。那是反的——官方 `triax` 页本身就是 **1 个图元 + 5 个 series**（从 `.prj` 解码所得），拆成 5 个 item 反而复现不出那张叠图。真正会出问题的是**没给 `name` 的表**：它们会被并成一块填充面。

### 附录 · 另外三条（同样实测，容易被漏）

**6.1 `color-options` 不能落在命令末尾**（2026-11-07，ArrayStrength）
作为最后一个子句时，引擎**静默丢弃**前面的 `color-by`，图元退回单色。
一眼可判的信号：引擎回执里的图元名。成功是 `Ball displacement_mag`；失败是光秃秃的 `Ball`。

**6.2 `contour` 与 `color-options` 互斥**（2026-11-07，shearpull）
`item create structure-hybrid contour force-axial color-options ...` → 被引擎拒。
规则：`ball`/`contact`/`rblock` 走 `color-by`（**要** `color-options`）；`structure-*` 走 `contour`（**不要**）。

**6.3 图例关键字按图元族不同**（2026-11-07 引擎逐条实测）

| 图元族 | 着色通路 | legend 支持 |
| --- | --- | --- |
| `ball`/`contact`/`rblock` | `color-by <type>-attribute` | `active` `title` `count` `scaled labels` |
| `structure-cable`/`structure-beam` | `contour <attr>` | 只有 `active` `title`（无 count / scaled） |
| `structure-hybrid` | `contour <attr>` | `active` `title` **`labels`** `labels-maximum` |

不要照抄别的图元的写法；查不到就**用引擎报错当文档**（参数校验会列出该图元的合法关键字集）。

---

## 6. 第三条合法路径：借鉴（2026-11-08 已生效，不是提案）

### 6.1 什么时候可以借

| 情况 | 走哪条 |
| --- | --- |
| 官方有对应 Plot 且可用 | **必须复刻**，不许跳过它去借别的案例 |
| 官方有该 Plot 但不可用（空图 0 图元、图例失效、机位遮挡无法修复） | 可借鉴，但必须在 `limitations` 写明「官方有这张但不可用，原因：…」 |
| 官方**完全没有** | 借鉴是唯一合法路径 |

一个案例里可以混用（有的复刻、有的借鉴），但**每张图各自声明**，不许整案只写一句。

### 6.2 四要素（缺一条即不合规）

写两处：**① 配方源码里一行注释 ② `render-review.json` 的图审说明字段**。

```
借用：<来源案例>/<Plot 名>
借的要素：<图元数 / 图元族 / 机位或视角 / 轴标签 / 图例位置 / 中文排版，逐项列出>
本项目的物理量：<换成了什么>
依据：<为什么这个版式适合本项目的物理量>
```

三条反例（会被判不合规）：

| 反例 | 问题 |
| --- | --- |
| 「大概参考了官方的风格」 | 没指名到 `<案例>/<Plot>`，等于没借 |
| 只写来源、不写要素 | 说不出借的是图元数还是机位还是轴标签，无法核对 |
| 借了版式但物理量没解释 | 图元数对上了但画的东西不是一回事，等于套壳 |

借鉴之后还能改，但要按**改进**的规矩：先与来源版式一致，再逐条说明改了什么。

### 6.3 收口怎么核 —— 规则已生效，但工具侧还没落地（如实说明）

**规则要求**：`official_composition` 这一项改成核两件事——① 声明的来源 Plot 在 `figure-archetypes.json` 里查得到；② 声明的「借的要素」与该 Plot 的真实构成不矛盾。

**实测现状（2026-11-08 读源确认）**：

- `case_closeout.py:53` 对 `official_composition` 只做**布尔检查**（`is True`），**没有**去读 `figure-archetypes.json`，也没有比对图元构成。
- `figure-archetypes.json` 的副本就在本目录（同一份数据也留在产图机的 `work/prompt-c-refs/`）；`src/`、`tests/` 里对 `archetype` 的检索命中为 0，即**没有任何代码读它**。
- 现有 `render-review.json` 的字段是平级的 `note` / `official_composition_note`（arraystrength、shearpull 用的是后者），**没有** `official_composition.note` 这个嵌套对象。

**因此现在的正确做法**：

1. 声明照 §6.2 写进**实际存在的字段**（`official_composition_note` 或 `note`），不要发明嵌套对象（写了也没人读）。
2. `official_composition` 仍填 `true`，但在说明字段里**逐项列出**借的要素。
3. **自动核验还没实现**。要让"工具核两件事"真正成立，需要：把 `figure-archetypes.json` 搬进仓库（例如 `src/itasca_personal/` 或 `docs/`）+ 在 `case_closeout` 里加一步比对。**这件事尚未做，别把它当成已完成的能力。**

---

## 7. 增量渲染：补一张图只烧一跳

**问题（已解决）**：`render_case` 原本每次渲染**全部**登记图件，`preflight` 也为全部预留跳数。
所以补 1 张图 = 重渲整套 = 把整套 TTL 再烧一遍；只要有一张已 exhausted，整个提交被拒。

**机制**：案例自己的 `evidence/render-scope.json`：

```json
{"only": ["final-rest-coeff-en", "final-rest-coeff-cn"]}
```

- 门禁（`case_workflow.preflight`）与渲染器（`case_render.render_case`）**读同一个文件**，预留跳数与实际渲的图集永远一致。
- 范围外的 stage **完全不 restore 模型**；纯落在范围外的图，其已接受的 exports 从上一份 receipt 结转。
- 合并后的 receipt **仍覆盖全部登记图件**，`case_closeout` 的全等比较才过。
- 渲完自动归档成 `render-scope-consumed.json`，并删除 `render-scope.json`（防止下次全量渲染被误缩窄）。
- 范围内 stage 若上一份 receipt 没有该行 → **直接报错**（不许凭空补行）。

**顺序**：

```
改配方 → 同步 pin → 写 render-scope.json → 跑渲染 → 逐张看图 → closeout
```

**边界**：`renew` 只用于「图画错了要换代次」；**新加一张图用 scope 即可，不要 renew**。
改配方必须先同步 `case_entrypoints.json` 的 pinned 哈希，否则 preflight 报 `Reviewed entry/helper changed`。

---

## 8. 反面教材：空图不是版式

`restitution` 的 `Plot05`（HiddenPlots）与 `Plot06`（Plots）都是 **0 图元**——官方自己带的空页。
图式库里已标 **`do not copy this`**。

- 不要把它当版式模板。
- 如果你要出"恢复系数 vs 阻尼比"这类图，正版坐标系是 `restitution·rest_coeff`（X `Critical Damping Ratio [-]` / Y `Restitution Coefficient [-]`，3 series，两轴全自动）。

---

## 9. 新项目从零到出图的完整 checklist

```
□ 1. 解 .prj：itasca_official_plots(prj_path) → 每个 Plot 的图元数 / 族 / chart 系列 / 轴原文 / 是否固定 / 机位
       （两种存储布局都要读：HiddenPlots 的 Buf 与 Plots 的内联对象；只读一种会漏整批案例）
□ 2. 查图式库 figure-archetypes.md 第二节，选版式；确认这个版式本机有没有 ✅ 可抄的链
□ 3. 打号：在 case_entrypoints.json 登记 stage 列表与 figure id（id = <stage>-<后缀>-<en|cn>）
□ 4. 写 recipes/<case>.py：figures(stage) + RECIPE + 母链实现，配方里逐条写「版本来源」
□ 5. 写渲染入口 render_<case>.py：main() 里 reload + 业务守卫 + project restore 后调用 render_case
□ 6. 登记 + pin：pinned 里放自己的 recipes/<case>.py + common.py + case_render.py + gui_diag_recipes.py
□ 7. 跑渲染（首次全量）→ 逐张 Read 亲眼看（object / quantity / stage / unit / chinese / official_composition）
□ 8. 写 render-review.json（每张 sha256 + 六项布尔 + 说明）与 physical-acceptance.json
□ 9. 补图用 render-scope.json，不要 renew
□ 10. case_closeout → accepted；更新 OB 笔记 + experience（必须含渲染入口文件名）+ 索引
□ 11. 关 GUI，9011–9016 全 CLOSED；删探针图与临时脚本
```

---

## 10. 本机实证索引（照这张表去找原文件）

| 母链 | 出处文件（仓库内） | 验证它的案例 |
| --- | --- | --- |
| A copy + 图例 | `src/itasca_personal/recipes/common.py:20-50` | rockslide / tunnelbbm |
| A 变体（类别型） | `recipes/buttress.py:28-42` | buttress |
| A 变体（同名 plot 双图元） | `recipes/granulometry.py:26-33`、`recipes/slidingwedge.py:22-32` | granulometry / slidingwedge |
| B copy + 轴 | `recipes/bondedassembly.py:73-87`、`recipes/fragmentation.py:47-71`、`recipes/sleevedtriaxial.py:37-53` | bondedassembly / fragmentation / sleevedtriaxial |
| C 重建着色 | `recipes/restitution.py`（`diag_restitution_system`）、`recipes/arraystrength.py:46-63` | restitution / arraystrength |
| D chart-history | `recipes/softbonded.py:123-135` | softbonded（10 个 stage） |
| E chart-table 多 series | `recipes/softbonded.py:109-135` | softbonded（triax-overlay） |
| F 透明 / 剖面 / range | `recipes/pullout.py:33-38`、`recipes/buttress.py:71-85` | pullout / buttress |
| 速度视图（官方机位 + 计算机位） | `recipes/rockslide.py`（`diag_rockslide_velocity_3d` + `pre_figures`） | rockslide |
| 门户 / 路由 | `src/itasca_personal/case_render.py`、`case_workflow.py`、`render_scope.py` | 全部 13 例 |

---

## 11. 已知缺口与下一步（诚实清单，不是待办装饰）

**A. 4 种官方版式 —— 2026-11-08 已全部出图**

| 版式 | 官方来源 | 状态 | 图件 |
| --- | --- | --- | --- |
| `ball,fracture` | tunnelbbm·`slip` | ✅ 已出 | excavate1..4 中英 8 张 |
| `chart,fracture×4` | tunnelbbm·`failure` | ✅ 已出（**Y 量程非官方**，见下） | excavate1..4 中英 8 张 |
| `ball,geometry,unknown,ball,geometry` | pullout·`Axial Force` | ✅ 已出 | pullout1..3 中英 6 张 |
| `geometry,ball,ball,ball,geometry,unknown` | softbonded·`system` | ✅ 已出 | tt-sr1 / ucs-sr1 / triax-overlay 中英 6 张 |

同批还补了 5 种官方 chart 版式（`softbonded` 的 `poiss` / `emod_secant` / `aratio` /
`strain` / `stress`，共 24 张）和 2 种 `shearpull` chart（`Shear` / `Pullout`，共 6 张）。

**四条实测事实（写新图前必读）**

1. **不同官方 Plot 的图元编号不可互推**。`pullout` 的 `Grout Stress` 页 2/5 号是 RBlock，
   `Axial Force` 页 2/5 号是**两根锚索**。照抄编号去设透明度，导出就是「只有坐标轴的空图」。
2. **`plot <t> title text <s>` 会被引擎接受，但不会落进导出位图**（实测日志可见命令，图上无标题，
   en/cn 逐字节相同）。要造成可见的中文轨道，必须改**图元图例**：
   `item modify <i> legend title text '<中文>'`。
3. **对小范围过滤的官方页，`Contacts (0)` 是空图信号**。tunnelbbm 的 `slip` 在 BBM_Equil 导出
   正是 `No objects fit the plot criteria / Contacts (0)`；挂图前必须逐阶段核对命中数
   （excavate1 起为 751 / 2031 / 3138 / 8569）。
4. **`plot '<p>' item list` 不是合法命令**（报 `Bad conversion of parameter number 4`）。
   查图元只能靠解码 `.prj` 或目视导出图。

**A-1. 一处官方与复刻的偏差，必须知道**
`tunnelbbm·failure` 的 chart 在官方 `.prj` 里把 Y 轴写死为 `0..3e7`；`copy` 到本机后导出图
自动量程成了 `x 1e-7`。即**图元数与 series 绑定是官方的，Y 量程不是**。完全复刻需要显式
`axis-y minimum 0 maximum 30000000`，那属于「改进」，得在 limitations 声明后才做。

**B. 2 种只有官方教程截图**（SRM / Rock Testing），不是本机渲染产物——手册里已如实标注，勿当"本机样图"引用。

**C. 1 种是重建不是复刻**（arraystrength 的 `ball,unknown`）：官方 `system1`/`system2` 只有单个纯色球图元 + 坐标轴，官方正文也只给两张几何草图，所以本机成图是**声明的增量**，不能当官方图引用。

**D. 借鉴规则的自动核验未实现**（详见 §6.3）。要落地至少两步：把 `figure-archetypes.json` 搬进仓库 + 在 `case_closeout` 增加"来源 Plot 存在 / 要素不矛盾"的比对。

**E. 图式库里 `unknown` 图元族仍存在，但现在知道它是什么**：`pullout·Axial Force` 与
`softbonded·system` 各有一个 `unknown`，payload 只有 `Axes`——它是**坐标轴三向标示**，
不是力链。解码器按 `payload_keys` 分类，认不出这个键名，属于**工具缺口**（可修：给
`describe_item` 加一条 `Axes` → `axes` 的映射），不是文档缺口。它不影响 `copy`：
官方页里该图元已配置好，复制即继承。

**F. `softbonded` 的 chart 只覆盖三个代表阶段**：官方 11 个 material stage 都有数据（实测 10 条
history 全非空），但全出会新增 112 张图、逐张图审会挤占物理核查，因此只取
`tt-sr1`（直接拉伸）/ `ucs-sr1`（无侧限压缩）/ `triax-overlay`（三轴）三个图族代表阶段，
`aratio` 只挂在三轴。**这是范围缩减，不是「官方就是这样」**，各案例 `OMP-POST-*.md` 第 2 条已写明。

---

## 12. 一句话总结

> 出图不是艺术创作，是**取证**：先解官方 `.prj` 拿到它的构图，再 `copy` 它，只改文字与单位；
> 官方没有时，指名借一个存在的版式并说出借了哪几个要素；补图只渲新图；
> 每一步都留下能被别人复核的路径与哈希。

---

## 附录 A · 样图索引（逐条点开看）

路径均已实测存在（2026-11-08 13:3x 逐条 `isfile` 校验）。
下表路径相对 `D:/CodexSidecars/work/`，是产图机上的 evidence 位置；最后两行在 `prompt-c-refs/` 下，是**官方教程截图**，不是本机渲染产物，也没有随本文件进仓库。

| 文件 | 链接 |
| --- | --- |
| `softbonded/triax-overlay-stress-strain-cn.png` | `pfc3d-softbonded-official-20261108/evidence/triax-overlay-stress-strain-cn.png` |
| `bondedassembly/final1-stresses-cn.png` | `pfc3d-bondedassembly-official-20261108/evidence/final1-stresses-cn.png` |
| `fragmentation/case2-wall-forces-cn.png` | `pfc3d-fragmentation-official-20261108/evidence/case2-wall-forces-cn.png` |
| `rockslide/collapse-10-official-cn.png` | `pfc3d-rockslide-official-20261106/evidence/collapse-10-official-cn.png` |
| `restitution/final-system-cn.png` | `pfc3d-restitution-official-20261107/evidence/final-system-cn.png` |
| `bondedassembly/balls-system-cn.png` | `pfc3d-bondedassembly-official-20261108/evidence/balls-system-cn.png` |
| `sleevedtriaxial/ucs-displacements-cn.png` | `pfc3d-sleevedtriaxial-official-20261108/evidence/ucs-displacements-cn.png` |
| `tunnelbbm/excavate1-disp-cn.png` | `pfc3d-tunnelbbm-official-20261106/evidence/excavate1-disp-cn.png` |
| `bondedassembly/final2-force-chains-cn.png` | `pfc3d-bondedassembly-official-20261108/evidence/final2-force-chains-cn.png` |
| `tunnelbbm/BBM_Geometry-geometry-cn.png` | `pfc3d-tunnelbbm-official-20261106/evidence/BBM_Geometry-geometry-cn.png` |
| `buttress/buttress_failing-system-cn.png` | `pfc3d-buttress-official-20261107/evidence/buttress_failing-system-cn.png` |
| `tunnelbbm/excavate1-stress-cn.png` | `pfc3d-tunnelbbm-official-20261106/evidence/excavate1-stress-cn.png` |
| `bondedassembly/final1-forces-cn.png` | `pfc3d-bondedassembly-official-20261108/evidence/final1-forces-cn.png` |
| `slidingwedge/ini-system-cn.png` | `pfc3d-slidingwedge-official-20261107/evidence/ini-system-cn.png` |
| `granulometry/sample-psd-cn.png` | `pfc3d-granulometry-official-20261107/evidence/sample-psd-cn.png` |
| `arraystrength/as-ball-cn.png` | `pfc3d-arraystrength-official-20261107/evidence/as-ball-cn.png` |
| `tunnelbbm/excavate1-fragment-cn.png` | `pfc3d-tunnelbbm-official-20261106/evidence/excavate1-fragment-cn.png` |
| `pullout/pullout1-grout-cn.png` | `pfc3d-pullout-official-20261107/evidence/pullout1-grout-cn.png` |
| `sleevedtriaxial/ucs-geometry-cn.png` | `pfc3d-sleevedtriaxial-official-20261108/evidence/ucs-geometry-cn.png` |
| `sleevedtriaxial/ucs-test-results-cn.png` | `pfc3d-sleevedtriaxial-official-20261108/evidence/ucs-test-results-cn.png` |
| `fragmentation/case2-system-cn.png` | `pfc3d-fragmentation-official-20261108/evidence/case2-system-cn.png` |
| `bondedassembly/initial-system2-cn.png` | `pfc3d-bondedassembly-official-20261108/evidence/initial-system2-cn.png` |
| `work/prompt-c-refs/p3d-tuto-srm-all.png` | 官方教程截图，不是本机渲染产物 |
| `work/prompt-c-refs/p3d-tuto-rocktest-fj-ucs.png` | 官方教程截图，不是本机渲染产物 |
