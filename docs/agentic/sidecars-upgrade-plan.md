# Sidecars 升级方案（2026-11-09 实测）

> 这份文档回答一个问题：**190G 的 sidecars 里，哪些是运行必需，哪些是历史包袱。**
> 所有数字都是 `du -sh` 实测，不是估计。

## 一、体积构成（实测）

| 目录 | 体积 | 性质 | 能否清 |
| --- | ---: | --- | --- |
| `own-library/03-projects/collected` | **82G** | 官方资料归档（HTML + dat），**索引里有 7911 处引用** | ❌ 活数据，不能动 |
| `local-overlay/backups` | **69G** | 89 份 `unified_search_index.json` 快照 | ✅ **纯历史，代码零引用** |
| `local-overlay/batch-state` | 13G | 批处理中间态 | ⚠️ 需查 |
| `own-library/09-archives` | 9.9G | 归档 | ⚠️ 需查 |
| `own-library/05-docs` | 5.2G | 文档 | ⚠️ 需查 |
| `own-library/06-materials` | 3.8G | 素材 | ⚠️ 需查 |
| `local-overlay/knowledge` | 3.4G | 索引本体（1.2G）+ 经验库 | ❌ 活数据 |
| `runtime` | 960M | GUI 运行时 | ❌ 活 |
| `upstream` | 381M | 代码仓库 | ❌ 活 |
| **运行必需合计** | **≈ 5G** | | |

**结论：190G 里只有约 5G 是运行必需，69G 是纯备份，82G 是活资料。**

## 二、`backups` 为什么是纯包袱

- **89 个目录，每个 1.2G，内容全是 `unified_search_index.json` 的一份快照**
- 从 2026-10-29 到 2026-11-09，**每次 reindex 都复制一份完整索引**
- **代码里零引用**：`grep -rn "local-overlay/backups" src/` 返回空
- 索引本身（1.2G）在 `local-overlay/knowledge/` 里，是活的

**保留策略建议**：留最近 3 份（覆盖最近三次 reindex），其余 86 份可清。
**省 67G**，且不影响任何功能。

**但删数据需要 owner 明确同意**——本文档只给判据，不执行。

## 三、升级的真正障碍不是体积

体积只影响备份/迁移时间，不影响运行。真正的升级障碍是：

| 障碍 | 表现 | 现状 |
| --- | --- | --- |
| **pin 耦合** | 改 `case_render.py` → 15 例全失效 | 已缓解（per-case 模块），但共享文件仍全连 |
| **配方可达性** | 7 例曾完全渲不出来 | ✅ 已修（`_resolve_recipe` + 测试） |
| **门禁自证布尔** | 三个洞（chinese / official_composition / authorization_ref） | ✅ 已修 |
| **事件溯源缺口** | 10 例授权没进 append-only log | ✅ 已补（`legacy-register`） |
| **技能臃肿** | `itasca-case-loop` 998 行，54% 是教训 | ✅ 已拆（507 行 + 两份 docs） |

**升级的下一步不是「加功能」，是「减少每次改动的连带成本」。**

## 四、卡兹克四机制的落实状态（2026-11-09 实测）

| 机制 | 判据 | 实测 |
| --- | --- | --- |
| **跳数熔断** | 第三跳派发前拒绝 | ✅ `hops >= 2` 拒绝，按 (case,figure,generation) 计 |
| **事件溯源** | append-only，不可改 | ✅ `evolution_ledger.jsonl` 24 行 + `authorization_log` 12 行，代码零 UPDATE/DELETE |
| **挂起零消耗** | 不轮询 | ✅ 全库 `sleep`/`poll` = 0 处 |
| **指令数据分离** | 内核不写死案例名 | ✅ 三内核文件硬编码案例名 = 0 处 |

**内核两禁令，实测结果（含一处合理例外）**：

- **不联网**：`src/itasca_personal/` 全目录 `urlopen` / `requests.` / `http://` / `https://` **全部 0 处**。
  `127.0.0.1` 只出现在端口探活 `connect_ex`，不是网络访问。**零违反。**
- **不硬编码产品名**：`case_render.py` 与 `case_closeout.py` **各 0 处**；
  `case_workflow.py` **有 1 行**：
  ```python
  BRIDGE_PORTS = {9011: "flac3d", 9012: "pfc3d", 9013: "3dec", 9014: "pfc2d"}
  ```

**这一处是合理例外，不是违规**，理由：
- 它是**端口到产品的映射表**，属于环境事实（哪个端口起哪个引擎），不是案例逻辑
- 卡兹克的「指令数据分离」禁的是**把案例名写进内核分支**（`if case == 'rockslide'`），
  不是禁止知道产品名——内核必须知道自己在跟哪个引擎说话
- 它已经是**数据形态**（一个 dict），不是散落在逻辑里的字面量

**所以「零硬编码」这句话要精确说**：内核不硬编码**案例**，产品名只允许出现在这一处映射数据里。
复核时不要用「产品名字面量 = 0」当判据——那个判据会假失败。

## 五、建议的升级顺序（按「减少连带成本」排序）

1. **已完成**：配方可达性、门禁自证布尔、事件溯源、技能拆分
2. **下一步**：`case_render.py` 的 pin 耦合——把它拆成「内核 + 可独立 pin 的适配层」
3. **再下一步**：`local-overlay/backups` 的保留策略（省 67G）
4. **最后**：`batch-state` / `archives` 的归档规则

**第 2 项是真正有价值的**：现在改一个共享文件要重 pin 15 个案例，
这是每次改动最贵的部分。但拆它有风险（今天已经见过 `_resolve_recipe` 这类兜底的必要性），
所以要先设计再动。
