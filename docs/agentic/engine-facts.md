# 引擎事实（Itasca 9.00.184 实测）

> 从 `itasca-case-loop` 技能迁出（2026-11-09）。这些是**引擎本身的行为**，
> 不随我们的代码变化。查图元属性/语法时先看这里，不要凭记忆试命令。

### 第三条路：借鉴（无官方 Plot 时唯一合法路径）

**owner 2026-11-08 确认生效。** 完整正文在项目侧 `D:/CodexSidecars/work/PROMPT-B-RULE-BORROW.md`，
技能里只固化判据。

**四要素必须写全，缺一条即不合规**（写两处：配方源码注释 + `render-review.json` 的
`official_composition.note`）：

```
借用：<来源案例>/<Plot 名>
借的要素：<图元数 / 图元族 / 机位或视角 / 轴标签 / 图例位置 / 中文排版，逐项列出>
本项目的物理量：<换成了什么>
依据：<为什么这个版式适合本项目的物理量>
```

**优先级**：

1. 官方**有**对应 Plot → **必须复刻**，不许跳过它去借别的案例
2. 官方有该 Plot 但**不可用**（空图 `0 图元`、图例失效）→ 可借鉴，但要在 `limitations` 写明原因
3. 官方**完全没有** → 借鉴是唯一合法路径

**一个案例里可以混用**（有的图复刻、有的图借鉴），但**每张图各自声明**，不许整案一句。

**借鉴之后还能改**，但要按「改进」的规矩：先做到与来源版式一致，再逐条说明改了什么。

### 美化（owner 2026-11-08 明确鼓励，但有硬前置）

owner 原话：**「针对配色和 plot 显示我们可以超越官方甚至美化都是鼓励的，但是必须有原版对照的基础上
进一步美化和超越。」**

三条硬前置，缺一条就不算美化：

1. **先归档原版**：`cp -a evidence/*.png evidence/_baseline-official-<date>/`，零成本、零跳数。
   原图不进仓库，git 里没有可回滚的版本，所以**必须自己存**。
2. **只改这四类**：画幅（2000×1400 → 2400×1600）、字号（40/34/30 三档）、图例位置（右侧）、
   逐图元标题（带案例+阶段前缀）。**构图 / 图元数 / 机位 / Range / 色标一律不动。**
3. **改完在 `limitations` 写清四件事**：原版在哪、改了什么、**没改什么**、为什么。

**色标的真相**（实测，不是规则判断）：引擎接受 `rainbow` / `bwr` / `gray` 三种 ramp；
`viridis` / `coolwarm` / `jet` / `plasma` / `inferno` / `turbo` / `seismic` / `hsv` 等 13 个名字
全部报 `Unused extra parameter`。**正式图保持官方 rainbow**（色标是物理量的编码），
色盲友好只作为 `-a11y` 变体另出。

完整操作手册：仓库 `docs/agentic/polish-playbook.md`；规格见 `docs/agentic/figure-layout-spec.md`。

**三条反例**：

| 反例 | 问题 |
| --- | --- |
| 「大概参考了官方的风格」 | 没指名到 `<案例>/<Plot>`，等于没借 |
| 只写来源、不写要素 | 说不出借的是图元数还是机位还是轴标签，无法核对 |
| 借了版式但物理量没解释 | 图元数对上了但画的东西不是一回事，等于套壳 |

**收口怎么核**：`official_composition` 这一项在有官方 Plot 时是「与官方构图一致」；
借用图改成核两件事——① 来源 Plot 在 `figure-archetypes.json` 里查得到；
② 声明的「借的要素」与该 Plot 的真实构成**不矛盾**。**做不到这两条，这张图过不了收口。**

### 出图 plot 的使用方法（复刻时的操作顺序）

```
1. 解 .prj 的 HiddenPlots            -> 图元数 / Series / 颜色 / 轴 / 机位
2. 官方 Plot 名 copy 到目标名        -> 构图、机位、色标一次性继承
3. 只改必须改的（图例文字、中文轴）  -> 一次改一个，导探针图亲眼看
4. 官方无对应图的补充图              -> 必须标 C 级推断，不许冒充官方
```

**`copy` 优先于重建。** 官方 `.prj` 里的 Plot 已经带好了 `ContourName` / `AttrComboName` / `Range`，`copy` 一次全继承；自己 `item create` 重建等于把官方已经调好的东西重做一遍，还容易漏。

### 所有案例完成后必须回看（owner 明确要求）

每批案例跑完，做一次**全库出图审计**，落成文档：

| 审计项 | 判据 |
| --- | --- |
| 每个案例的每张图，能否指到官方对应图 | 有对应 / 官方无此图（标 C） |
| 官方有图但本机没出的 | 列出缺口 |
| 官方图的缺陷清单 | 图例失效、缺单位、机位遮挡、无中文…… |
| 本机改进项 | 逐条写改了什么、依据 |
| 还能怎么优化 | 具体到命令或配方，不写「可以更好」 |

**这份审计是「升级 MCP 与 agent autoloop」的输入**，不是附属品。发现的共性缺陷要回流成：
- 配方改进（`recipes/<case>.py`）
- 关键字矩阵 pattern 补充
- reference 树补项
- 技能条款

### 即插即用（plug-and-play）的含义

新案例接入时必须做到「零猜测接入」：
- 官方源路径、`.dat` 清单、`.prj` 的 Plot 定义 → 全部可自动提取
- 图件配方按 `recipes/<case>.py` 独立，不污染别人
- 判据表 A/B/C 三档，A 级必须能机械比对

**做不到零猜测接入，说明 MCP 还缺能力，要补 MCP，不是硬做案例。**

---


### 第四条：`color-options` 绝不能落在命令末尾（2026-11-07 ArrayStrength 实测）

```
❌ item create ball color-by vector-attribute 'displacement' quantity mag color-options scaled ramp rainbow
✅ item create ball color-by vector-attribute 'displacement' quantity mag color-options scaled ramp rainbow minimum automatic maximum automatic legend active on
```

`color-options` 作为**最后一个子句**时，引擎会**静默丢弃前面的 color-by**，图元退回单色。不报错，只是悄悄不生效——症状是「图例两端都显示 0.00E+00，物体全是同一个颜色」。

**验证信号（一眼可判）**：看引擎回执里的图元名。
- 成功：`Ball displacement_mag`（带属性名后缀）
- 失败：`Ball`（光秃秃）

**配套**：量程要显式写 `minimum automatic maximum automatic`，否则自动量程可能不触发。


### 第五条：`item create contact force` 不是合法关键字

```
❌ plot item create contact force          → Unused extra parameter 6 (force)
✅ plot item create contact color-by vector-attribute 'force' quantity mag ...
```

力的着色靠 `color-by`，不是 create 的参数。


### 第七条：`contour` 与 `color-options` 互斥（2026-11-07 shear_pull 实测）

```
❌ item create structure-hybrid contour force-axial color-options scaled ramp rainbow ...
✅ item create structure-hybrid contour force-axial
✅ item modify 2 legend active on
```

`contour <attr>` 本身就选定了着色方案，**再叠加 `color-options` 会被引擎拒绝**。

**按图元类型区分**：
- `ball` / `contact` / `rblock` 用 **`color-by <type>-attribute`** → **需要** `color-options`
- `structure-*` 用 **`contour <attr>`** → **不需要也不能加** `color-options`

搞混就会白白烧掉一跳。


### 第十三条：`plot title` 拒绝非 ASCII 与括号

```
❌ plot '<t>' title '混合锚索轴力 (N)'
   → Bad conversion of parameter number 4
```

**这个图元类型没有可用的文本注入通路时，就不要硬塞**。
中英区分靠**文件名**，单位靠**图审说明**，并把「en/cn 字节相同」如实写进 limitations。

**不要为了"看起来有中英双轨"而假装做到了。**

---


### 第十四条：动手前查「图元类型 × 关键字」矩阵，不要照抄别的图元

**2026-11-07 的根因教训**：shearpull 烧掉三跳，全是因为「照着 cable 的结论套 hybrid」。

| 图元族 | 着色通路 | 需要 `color-options` | legend 支持 |
| --- | --- | --- | --- |
| `ball` / `contact` / `rblock` | `color-by <type>-attribute` | **需要** | `active` `title` `count` `scaled labels` |
| `structure-cable` / `structure-beam` | `contour <attr>` / `label <attr>` | **不要** | `active` `title`（无 count / scaled） |
| `structure-hybrid` | `contour <attr>` / `label <attr>` | **不要** | `active` `title` **`labels`** `labels-maximum` |

**hybrid 比 cable/beam 多支持 `labels`**——文档没写，实测才有。

**完整矩阵见 pattern**：`pfc3d_plot_item_keyword_matrix_2026`
（`query_pattern('关键字矩阵')` 毫秒级命中）

**开工前 30 秒检查**：
1. 这个图元走哪条着色通路？
2. 走 `color-by` 的话，`color-options` 后面还有子句吗？
3. 要改 legend 的话，查上表而不是照抄
4. 要注入文字？`plot title` 拒绝非 ASCII + 括号，别硬塞

