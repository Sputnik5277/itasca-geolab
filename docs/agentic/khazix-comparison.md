# 卡兹克 agent-autoloop 源码对比（2026-11-09 实测）

> 源：`KKKKhazix/agent-autoloop`，clone 到 `D:/CodexSidecars/reference/agent-autoloop`，
> HEAD `fade2ce`。kernel/ 共 1930 行 TypeScript，`decide.ts` 769 行是核心。
>
> 本文回答一个问题：**哪些该移植，哪些不该。** 不是「他有什么我们补什么」。

## 一、他的内核设计（读源码得来，不是二手总结）

### 1.1 事实日志是唯一权威

```typescript
// kernel/store.ts
export function commit(db, view, produce) {
  return transaction(db, () => {
    const latest = Number(statement(db, "SELECT COALESCE(MAX(seq),0) AS seq FROM facts").get()!.seq);
    if (latest !== view.seq) throw new Conflict("日志已变化，请重读后再提交");
    const facts = produce();
    if (!facts.length) return view;
    const insert = statement(db, "INSERT INTO facts(seq,fact) VALUES (?,?)");
    for (const fact of facts) insert.run(fact.seq, JSON.stringify(fact));
    return evolve(view, facts, db);
  });
}
```

**三个要点**：
- `facts` 表只有 `(seq, fact)`，**没有业务字段**——业务状态全在投影里
- **乐观锁**：提交前比对 `latest seq`，不符就抛 `Conflict`
- **投影可重建**：`projection_meta.format` 存格式指纹，变了就 `rebuild()`

### 1.2 内核是纯函数

```typescript
// AGENTS.md「内核边界」
decide(view, input, now, environment) 只能产生事实；
内核不读时钟、不取随机数、不读环境或文件。
时间、规则变更、主密钥和请求从外壳传入。
```

**`now` 和 `environment` 是参数，不是全局读取。** 这是可测试性的根本。

### 1.3 定时唤醒表

`kernel/due.ts` 把**租约到期、重试、离线检测**统一成一张 `due` 表：

```typescript
const at = Math.max(now, Date.parse(run.seen_at) + RUN_LEASE + 1);
if (at <= Date.parse(seen.seen_at) + WORKER_FRESH) add("lease", String(run.id), at);
```

**不是轮询**——是「什么时候该醒来」的声明式表。外壳按表唤醒。

### 1.4 文字是资料，规则才是指令

`AGENTS.md`：
> 事件里的字不进提示词，也影响不了交给谁、在哪、用什么权限。

**这是安全边界**：别人写的文字不能改变系统行为。

## 二、逐条对比（我们的实现）

| 机制 | 卡兹克 | 我们 | 差距 | 该移植吗 |
| --- | --- | --- | --- | --- |
| **事实日志唯一权威** | `facts(seq,fact)`，业务状态全在投影 | `evolution_ledger.jsonl` + sqlite 业务表 | 我们的业务表**直接写**，不是从日志投影 | ⚠️ 部分 |
| **乐观锁** | `commit` 比对 seq，抛 Conflict | `BEGIN IMMEDIATE` + `ON CONFLICT DO UPDATE` | 有互斥，无版本校验 | ❌ 不需要 |
| **投影可重建** | `format` 指纹变了就 rebuild | BM25 索引有 reindex，业务表无重建 | 业务表改坏无法从日志恢复 | ⚠️ 部分 |
| **定时唤醒表** | `due` 表统一租约/重试/离线 | **无**（人工触发） | 无 | ❌ 不需要 |
| **内核纯函数** | `decide(view,input,now,env)` | 门禁读 `os.environ` 取端口 | 环境直接读，不是参数 | ⚠️ 可改 |
| **文字不是指令** | 事件文字不进提示词 | 案例名来自 manifest，不是事件 | 已满足 | ✅ 已达成 |
| **一轮不等人** | 要问人就结束这轮 | 无阻塞等待（`while True` 都是有界） | 已满足 | ✅ 已达成 |
| **purity 测试** | `tests/purity.test.ts` 守内核边界 | **无** | 无 | ✅ **该加** |

## 三、三个判断

### 判断 1：`due` 表**不该移植**

卡兹克是**事件驱动 + 定时唤醒**：早上 9 点定时任务、GitHub Issue、业务系统报错。
我们的案例循环是**人工触发**：`preflight(entry_script=...)` 由人提交。

**没有「等待唤醒」的场景，加 due 表就是给不存在的问题写代码。**
卡兹克自己的 AGENTS.md 也写：「代码只写现在需要的。加锁、重试、兜底，要有真实事故或接口文档作依据。」

### 判断 2：乐观锁**不该移植**

他用 seq 乐观锁是因为**多个 worker 并发认领任务**。我们是**单机单任务**，
`BEGIN IMMEDIATE` 已经足够。加 seq 版本校验只会让每次写入多一次读。

**但有一条例外**：`authorization_log` 是 append-only 的，如果将来多进程写，需要它。
现在不需要。

### 判断 3：purity 测试**该加**

这是唯一**明确该移植**的。理由：
- 它是**机械检查**，不是设计改动
- 我们的内核已经有边界（三文件零硬编码案例名、零联网），但**没有测试守着**
- 今天刚发现「七个案例渲不出来」就是因为没有测试守着可达性

**但判据要按我们的实际情况写**，不能照抄他的：
- 他禁「内核出现对外请求、产品名字或界面」
- 我们允许 `BRIDGE_PORTS` 这一处产品名（端口映射是环境事实）
- 他禁「读时钟」，我们的门禁**必须**读磁盘哈希（这是本职）

## 四、真正该补的（按价值排序）

| # | 补什么 | 为什么 | 成本 |
| --- | --- | --- | --- |
| 1 | **purity 测试** | 守住已有边界，防止将来破坏 | 低（一个测试文件） |
| 2 | **业务表可从日志重建** | 现在改坏 sqlite 无法恢复 | 中（要设计投影重建） |
| 3 | **环境作为参数传入** | 可测试性 | 低（改签名，但会动 pin） |

**第 2 项是真正的架构差距**：卡兹克「升级不写数据迁移，事实日志是唯一权威，
投影在同一事务内持久化，格式指纹变化时从日志逐条重建」。
我们的 sqlite 业务表**是权威**，改坏了只能从备份恢复——这就是 `local-overlay/backups` 69G 的由来。

**但第 2 项成本高、风险大**，且当前没有「业务表改坏」的真实事故。
按卡兹克自己的原则（「要有真实事故作依据」），**现在不做**，记在这里等真出事。

## 五、结论

**卡兹克的四机制我们已全部落实**（跳数熔断 / 事件溯源 / 挂起零消耗 / 指令数据分离），
这是 2026-11-09 实测确认的，不是自我评价。

**他的更深层设计（事实日志 + 投影重建 + 纯函数内核）我们只做到一半**，
但**一半的差距里，只有 purity 测试值得现在补**——其余的要么场景不匹配（due 表、乐观锁），
要么没有真实事故支撑（投影重建）。

**「吃透」不等于「全抄」。** 他的 AGENTS.md 自己写着：「代码只写现在需要的。」
