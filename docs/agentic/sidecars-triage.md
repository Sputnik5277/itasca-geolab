# Sidecars 分诊：哪些留、哪些移（2026-11-09 实测）

> 回答三个问题：**哪些适合留在 sidecars？哪些该移到隔壁？留在这里是否影响稳定性、运行、检索？**
> 所有判断都有实测依据，不是估计。

## 一、先说结论

| 目录 | 体积 | 运行必需 | 在索引里 | 处置 |
| --- | ---: | --- | --- | --- |
| `upstream/` | 381M | ✅ 代码本体 | — | **留** |
| `runtime/` | 960M | ✅ GUI 运行时 | — | **留** |
| `local-overlay/knowledge/` | 3.4G | ✅ 索引 + 经验库 | ✅ 43 条 | **留** |
| `own-library/` | 102G | ⚠️ 部分 | ✅ 9061 条 | **留**（见 §3） |
| `local-overlay/batch-state/` | 13G | ⚠️ 仅 11 个 txn 文件 | ❌ | **可移 archive/**（见 §4） |
| `local-overlay/backups/` | **69G** | ❌ 零引用 | ❌ | **可移**（见 §2） |
| `worktrees/` | 88M | ❌ | ❌ | 可移 |
| `work/` | 41M | ⚠️ 案例证据 | ❌ | **留**（案例产物） |

**合计可移：约 82G。运行必需合计：约 5G。**

## 二、`local-overlay/backups` 69G —— 明确可移

### 它是什么

89 个目录，每个 1.2G，**内容全是 `unified_search_index.json` 的一份快照**。
从 2026-10-29 到 2026-11-09，每次 reindex 复制一份完整索引。

### 三个判据（全部实测）

| 判据 | 结果 |
| --- | --- |
| 代码引用 | `grep -rn "local-overlay/backups" src/` → **零** |
| 在索引根里 | 索引 `roots` 只有 6 个，**不含 backups** |
| 索引内容提及 | `grep -c "local-overlay/backups" unified_search_index.json` → **2 处**（是路径字符串，不是条目） |

### 是否影响稳定性 / 运行 / 检索

- **稳定性**：不影响。没有任何代码路径读它。
- **运行**：不影响。不加载、不扫描。
- **检索**：不影响。不在 `roots` 里，不进索引。

**唯一影响是磁盘占用和备份时间。**

### 建议操作

```bash
# 1. 先确认当前索引是好的（这是回滚基准）
ls -la local-overlay/knowledge/unified_search_index.json

# 2. 建隔壁归档目录
mkdir -p "D:/CodexSidecars-archive/backups-20261109"

# 3. 保留最近 3 份，其余移走（不删，可逆）
cd local-overlay/backups
ls -1t | tail -n +4 | while read d; do
  mv "$d" "D:/CodexSidecars-archive/backups-20261109/"
done

# 4. 核对
du -sh local-overlay/backups "D:/CodexSidecars-archive/backups-20261109"
```

**为什么「移」不「删」**：这 69G 是唯一能让索引回到任意历史状态的东西。
虽然当前不需要，但删了不可逆。移到隔壁盘，需要时移回来。

## 三、`own-library` 102G —— 不能移，但可分层

### 它是什么

| 子目录 | 体积 | 索引条目 | 性质 |
| --- | ---: | ---: | --- |
| `03-projects/collected` | 82G | 9061 | **官方资料归档**（3dec 45G / flac3d 34G / udec 2.5G / pfc 814M） |
| `09-archives` | 9.9G | — | 归档 |
| `05-docs` | 5.2G | — | 文档 |
| `06-materials` | 3.8G | — | 素材 |
| `07-repositories` | 479M | — | 仓库镜像 |

### 为什么不能移

**`own-library` 在索引 `roots` 里，9061 条条目。** 移走 = 检索立刻少 9061 条。

而且 `collected` 里的 `SRC-xxx/payload/` 是官方 HTML + dat 原文——
**「先读官方文件再动命令」这条铁律的原料就在这**。

### 是否影响稳定性 / 运行 / 检索

- **稳定性**：不影响（只读）
- **运行**：不影响（不常驻内存）
- **检索**：**直接决定**。移走就少 9061 条

### 建议

**不动。** 但可以问一个问题：`collected` 里 82G 有多少是**当前用不到的产品**？
（3dec 45G + flac3d 34G = 79G，而当前 15 个案例里只有 `sleevedtriaxial` 用 FLAC3D，3DEC 一个都没有）

**如果近期不做 3DEC/FLAC3D 案例**，可以把这两个产品的 `collected` 移走，检索会少相应条目。
**但这需要你判断「近期做什么」**，我不替你决定。

## 四、`local-overlay/batch-state` 13G —— 可移 archive，但要小心

### 它是什么

- 顶层 **11 个 `txn-*.json`**（活跃事务日志）
- `archive/` **11 个文件，3.5G**（已终结的事务）

### 代码怎么用它

```python
# index.py:52
BATCH_STATE_DIR = BASE_DIR / "batch-state"
# index.py:1005
recovered = recover_pending_locked(INDEX_PATH, BATCH_STATE_DIR)
```

`recover_pending_locked` 的文档字符串明确写着：

> May finalize active root journals only (including archiving validated terminal roots);
> **never opens archived history** or replaces an index.

### 判断

- **顶层 11 个 txn**：崩溃恢复要读，**不能移**
- **`archive/` 3.5G**：文档明说「never opens」，**可移**

### 建议操作

```bash
mkdir -p "D:/CodexSidecars-archive/batch-state-archive-20261109"
mv local-overlay/batch-state/archive/* "D:/CodexSidecars-archive/batch-state-archive-20261109/"
```

**省 3.5G。** 但注意：如果将来要查「某次批处理当时做了什么」，档案在隔壁盘。

## 五、`worktrees` 88M —— 可移

`git worktree` 的残留。`git worktree list` 确认没有活跃的再移：

```bash
cd upstream && git worktree list
```

如果只有主工作树，`worktrees/` 可以整个移走。

## 六、一个必须说清的运行成本

**索引 1.15GB，加载 6.36 秒**（102468 条目，实测）。

这不是「体积大所以慢」——**是条目多所以慢**。移走 `backups` 不会让它变快（backups 不在索引里）。
**要让它变快，只能减少索引条目**，也就是减少 `roots` 或减少 `collected` 里的产品。

**当前 6.36 秒是否可以接受？** 取决于索引多久加载一次。
如果每次 MCP 启动加载一次，6 秒可接受；如果每次查询都加载，那才是问题。

## 七、按风险排序的操作建议

| 顺序 | 操作 | 省 | 风险 |
| --- | --- | ---: | --- |
| 1 | `backups` 移走（留最近 3 份） | 67G | **零**（代码零引用、不在索引） |
| 2 | `batch-state/archive` 移走 | 3.5G | **低**（文档明说不读） |
| 3 | `worktrees` 移走 | 88M | **低**（先 `git worktree list` 确认） |
| 4 | `collected` 里 3dec/flac3d 移走 | 79G | **中**（检索少条目，需你判断近期做不做这两个产品） |

**前 3 项合计省 70G，风险接近零。第 4 项省 79G 但要你定方向。**

**所有操作都是「移」不是「删」**——移到隔壁盘，需要时移回来。
