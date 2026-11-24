# 在官方对照之上美化的操作手册（polish playbook）

> 版本 1.0 · 2026-11-08。**这是 `figure-layout-spec.md` 的姊妹篇**：
> 那份讲「排版规格」，这份讲「怎么在不破坏官方对照的前提下，把图做得更好看、更好读」。
>
> owner 原话（2026-11-08）：**「针对配色和 plot 显示我们可以超越官方甚至美化都是鼓励的，
> 但是必须有原版对照的基础上进一步美化和超越。」**

---

## 0. 一句话

**先存原版，再动手；每一处改动都要能在原版上指出来。**
没有原版归档的「美化」不叫美化，叫做换了一张图。

---

## 1. 第零步：先把官方原版存下来（不可跳过）

美化前**必须**把当前已接受的、100% 官方构图的那一版整批复制到案例自己的 evidence 下：

```
evidence/_baseline-official-<YYYYMMDD>/
```

**为什么不是 git**：`.png` 不进仓库（太多太大），git 里没有原图可回滚。
**为什么不是「反正能重渲」**：重渲会消耗渲染跳数（每图每代次只有 2 跳），而备份是零成本的。

实测代价：20 张 2000×1400 PNG ≈ 9.4 MB，复制 0.3 秒。

**归档后要在 `render-review.json` 的 `limitations` 里写明这份备份的路径与张数**，
让后来人一眼知道「对照在哪」。

---

## 2. 允许改的四类，逐类给出依据与边界

### 2.1 画幅（允许，鼓励）

| 项 | 做法 |
| --- | --- |
| 现状 | 全库混着 2400×1600（1.5）与 2000×1400（1.43） |
| 目标 | 统一 **2400×1600** |
| 依据 | 并排时高度一致；投影与 Word 双栏不裁边 |
| 边界 | **只改 `export bitmap ... size`，不动构图** |

### 2.2 字号与图例位置（允许，鼓励）

三档：图例标题 **40** / 刻度 **34** / 说明 **30**；`placement right`。
依据：全库现在 34…58 九种值混用，同一页两块图例字号不同是常态。

### 2.3 图元图例标题（允许，鼓励）

每个图元挂一条带**案例+阶段前缀**的标题：`(Case stage) 物理量 单位`。

**这条不只是好看，它是唯一能保证中文落到位图的通道**（见 §3）。

### 2.4 轴标题与单位（允许）

中文图把 `[MPa]` 写成「单位 MPa」，`[-]` 写成「无量纲」——
因为 `RestoreOnly` 守卫拒绝含 `[` `]` 的整条命令。

---

## 3. 必须逐条验证的三件事（都是实测出来的坑）

| 坑 | 实测结论 | 怎么验 |
| --- | --- | --- |
| `plot '<p>' title text '<s>'` 是否落位图 | **因页而异**。tunnelbbm / pullout / sleevedtriaxial / shearpull / rocktesting 上**不落**；bondedassembly 上**落** | **导出两版比 sha256**，相同就是没落上。不要信「命令返回 OK」 |
| 图元编号能不能跨页套用 | **不能**。sleevedtriaxial 三页是 3/2/2；pullout 的 `Axial Force` 2/5 号是锚索、`Grout Stress` 2/5 号是 RBlock | 解码 `.prj` 的 `PlotItems`，按页声明 `ITEM_COUNT` |
| `legend title text` 支持哪些图元 | contact / ball / geometry / chart / fracture / rblock / **structure-hybrid 都支持**（在 **`item create` 行内**给） | `item modify` 形式对 hybrid 可能被拒，`item create` 形式可以 —— **两种形式要分开验** |

---

## 4. 明确不改的三类：改了就越过「复刻」这条线

### 4.1 色标（配色）

| 项 | 结论 |
| --- | --- |
| 官方用什么 | `.prj` 里 `RampKeyword: rainbow` |
| 能不能换 | **引擎能换**（实测接受 `rainbow` / `bwr` / `gray`；`viridis` / `coolwarm` / `jet` / `plasma` / `inferno` / `magma` / `turbo` / `seismic` / `terrain` / `hot` / `cool` / `hsv` / `spectrum` / `blue-white-red` **全部报 `Unused extra parameter`**） |
| 该不该换 | **正式图不换**。色标是物理量的编码，换了读者会把颜色对到错的量级；而且官方用 rainbow，改了就不是复刻 |
| 什么时候可以换 | 只在做**无障碍变体**（色盲友好）时换，**另出一套**，文件名带 `-a11y`，并在 limitations 声明「这是变体，正式图仍是 rainbow」 |

**这一条是 owner 那句话的落点**：「超越官方」不等于「推翻官方的编码方式」。

### 4.2 构图（图元数 / 顺序 / 机位 / Range）

一律不动。动了就不是复刻，属于「改进」的另一类（比如把 5 图元混排拆成两页）——
那种改动必须在 `limitations` 写明「官方是单页，本机拆成两页，原因：图例叠压」。

### 4.3 数值

不重算、不平滑、不插值。图上读到的数与 SAV 读到的数不一致时，**照实记录差值**，
不靠「看起来差不多」糊过去。

---

## 5. 样板：bondedassembly 这一批（可作为模板）

| 改动 | 官方原版 | 美化后 | 依据 |
| --- | --- | --- | --- |
| 画幅 | 2000×1400 | 2400×1600 | 全库统一 |
| 图元图例 | 无（只靠引擎自带标题） | `(BondedAssembly final1) 测球内的主应力历史` 等 20 条 | 中文落位图 |
| 图例位置 | 默认 | 右侧 | 与多数官方页一致 |
| 字号 | 引擎默认 | 40 | 三档制 |
| **色标** | **rainbow** | **rainbow（未改）** | **§4.1** |
| **构图** | 2 / 3 / 2 / 1 / 1 图元 | **完全相同** | **§4.2** |

原版归档：`evidence/_baseline-official-20261108/`（20 张，9.4 MB）。
收口：`case_closeout` accepted，20 图。

---

## 6. 落地顺序（一步都不能换）

```
1. cp -a evidence/*.png evidence/_baseline-official-<date>/     ← 零成本，先做
2. 改配方（只改 size / legend / placement / font）
3. 同步 pin
4. 写 render-scope.json（**一次把要动的图全放进去**）
5. 渲染 → 逐张看图 → 比 en/cn 哈希
6. 重写 render-review.json（limitations 里写清「原版在哪、改了什么、没改什么、为什么」）
7. case_closeout
```

**第 4 步最容易犯的错**：分批跑。sleevedtriaxial 就是先跑 24 张、再跑 8 张，
结果 32 张全部把两跳预算用完，没有余量了。**一次放全。**

---

## 6.5 一条差点毁掉整批的坑：**产品维度**

2026-11-08 21:45，`rocktesting` 的美化批把 **PFC2D 案例的渲染入口提交到了 PFC3D 的 MCP 桥**。
PFC3D 的 `model restore` 回答：

```
Data format error on restore (integer bytepack) - the data is corrupt or incompatible
```

**GUI 直接自己关掉了**，只写出 1 张图，整批 16 张的 renew 预算全烧光、什么都没得到。

**怎么判产品**（不靠记忆，读 SAV 头）：

```bash
python -c "import re;h=open('work/xxx.sav','rb').read(400).decode('utf-8','replace');print(re.search(chr(34)+r'Name'+chr(34)+r' : '+chr(34)+r'([a-z0-9]+)', h).group(1))"
```

实测 15 个案例：**`rocktesting` = pfc2d**，**`sleevedtriaxial` = flac3d**，其余 13 个 = pfc3d。
**同一案例的目录名、`.prj` 名、文档出处都不能作为判据**——`rocktesting` 的 `.prj` 和 3D 版同名，
它的 `DataFiles2D` 路径才是真线索，而 SAV 头是唯一不会骗人的。

**门禁已补**（`f7d71e7`）：`case_entrypoints.json` 每个案例加 `product` 字段，
`preflight` 拿它和本服务器 bridge 端口映射的产品比对，**不符就在连桥之前拒**。
服务器自己说不清产品时也拒，不让这条检查悄悄变成空操作。

**提交渲染前必须问自己**：`ITASCA_MCP_BRIDGE_URL` 指向的端口，对应的是这个案例的产品吗？

## 7. 还没做的与建议的下一批

| 案例 | 画幅 | 能否美化 | 备注 |
| --- | --- | --- | --- |
| softbonded（54 图） | 2000×1400 | 可以，但 **54 张全部 hop=2 用尽** | 需 renew（要 owner 授权引用） |
| fragmentation（18） | 2000×1400 | 同上，全部用尽 | 需 renew |
| rocktesting（16） | 2000×1400 | 全部用尽 | 需 renew |
| rocktesting3d（14） | 2000×1400 | **还有一跳**（hop=1） | **可直接 scope，不用 renew** |
| slidingwedge（6） | 2400×1600 | 还有一跳 | 画幅已合规，只剩字号/图例 |
| shearpull（6 张 chart） | 2400×1600 | 还有一跳 | 同上 |

**建议顺序**：先做 `rocktesting3d`（唯一还有余量且尺寸不合规的），
其余等 owner 给 renew 授权后批量做。
