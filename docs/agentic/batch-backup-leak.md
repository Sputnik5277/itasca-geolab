# `before-*.json` 泄漏：成因、方案、取舍（2026-11-09）

## 一、问题

每次批处理索引，`batch_store.py` 会写一份 `before-<txn>.json`——**索引的完整快照，1.1 GB**。
事务提交后，`_archive_terminal()` 把 `txn-<txn>.json` 移进 `archive/`，
但**备份文件留在原地，永不清除**。

实测：11 个孤儿共 **8.7 GB**，最早 2026-10-31，全部对应已归档事务。

## 二、为什么它不会被自动回收

```python
def _archive_terminal(path):
    """Caller holds shared lock and has validated terminal status; move bytes."""
    destination = _archive_destination(path)
    destination.parent.mkdir(exist_ok=True)
    # Same-filesystem atomic rename; no decode, serialization or backup removal.
    os.replace(path, destination)
```

那句注释是**有意的**：归档时不碰备份，避免在只持共享锁的状态下多做一次写操作。

问题在于**没有别的地方接手清理**。`grep -n "unlink\|remove" batch_store.py` → 零命中。

## 三、备份到底什么时候需要

只有一个读取点，在 `_recover_locked()`：

```python
backup = state / journal["backup"]["file"]
backup_ok = backup.parent == state and _file_digest(backup.read_bytes()) == journal["before_file_digest"]
if not backup_ok:
    raise RecoveryConflict("missing or inconsistent exact-before backup")
```

而 `_recover_locked` 遍历的是 `_journals(index, state, **include_archived=False**)`。

**所以：只有「活跃 `txn-*.json` 对应的备份」会被读。已归档事务的备份永远读不到。**

两个真实入口都传 `include_archived=False`：

| 行 | 入口 |
| --- | --- |
| 273 | `recover_pending_locked(index_path, state_dir)` |
| 300 | `store.recover(...)` |

## 四、三个方案

### 方案 A：归档时顺带清备份（推荐）

在 `_archive_terminal()` 里，journal 已解码在手，直接删它引用的备份。

```python
def _archive_terminal(path, journal=None):
    destination = _archive_destination(path)
    destination.parent.mkdir(exist_ok=True)
    os.replace(path, destination)
    _sync_dir(destination.parent)
    _sync_dir(path.parent)
    # The journal named its own backup; once the journal is terminal and
    # archived, recovery (include_archived=False) can never read it again.
    if journal is not None:
        backup = path.parent / journal["backup"]["file"]
        if backup.parent == path.parent:
            backup.unlink(missing_ok=True)
```

**优点**：清理与归档同一事务边界，不会出现「journal 走了、备份还在」的中间态。
**代价**：`_archive_terminal` 有三个调用点（113 / 131 / 215），要各自传 journal。
**风险**：低——删除条件是「journal 已 terminal + 已归档」，正是备份不再被读的时刻。

### 方案 B：启动时扫孤儿（更保守）

在 `recover_pending_locked` 里，列 `before-*.json`，把没有同名活跃 `txn-*.json` 的删掉。

**优点**：只读一次目录，不动归档逻辑，实现最少。
**代价**：删的时候事务已经结束很久，如果删错了无法回滚。
**风险**：中——「同名活跃 txn」这个判断如果写错，会删掉正在用的备份。

### 方案 C：不删，改成硬链接

`before-*.json` 用 `os.link(index, backup)` 建硬链接，而不是复制 1.1 GB。

**优点**：省空间且保留完整语义，恢复读到的字节一模一样。
**代价**：**不行**。备份必须在索引被替换前捕获旧内容，硬链接指向同一个 inode，
索引一改备份跟着变，等于没有备份。要做只能靠 reflink/快照，NTFS 上不稳定。

**结论：排除。**

## 五、我的建议

**方案 A**。理由：

1. 它把清理放在**语义正确的位置**——归档是「这事务结束了，归档走」，
   备份是这事务的一部分，一起走才完整
2. 消除的是**中间态**：不会出现「journal 已归档但备份还在」这种半清理状态
3. 风险最低：删除条件由代码本身保证（已 terminal、已归档、恢复不读归档）

**同时补一条测试**：跑一个真实批处理，断言归档后 `before-*.json` 不存在。
没有测试的话，这个修复会和原来一样——写了但没人守。

## 六、为什么之前没发现

三个原因叠加：

- **注释写着 "no backup removal"**，读代码的人会以为「不删是设计」，不去追后续
- **清理缺失是静默的**：不报错、不影响功能，只是磁盘慢慢变大
- **没有测试断言「归档后目录应该干净」**

和今天另外两个缺陷（七个案例渲不出来、授权引用可编造）是同一个模式：
**代码做了它说的事，但没人检查它说的事是否完整。**

## 七、当前状态

- 11 个孤儿已移到 `D:/CodexSidecars-archive/batch-before-snapshots-20261109/`（8.7 GB）
- 配对完整（11 个 `before-` 对 11 个 `txn-`，无差异）
- `batch-state/` 现在 8 KB
- **根因未修**——下次批处理还会漏
