# Itasca Cockpit (`itasca-cockpit` v5.4.3)

> Antigravity MCP App 插件：0-Token 只读监控 Windows 模拟机（`win@100.68.108.108`）的五维实景驾驶舱。
> 状态：`live verified`（2026-11-26，Mac Mini + 模拟机双轨 `19080` + `SSH` 实机门禁与热重载通过）。

## 五维结构与目录边界

- 入口与服务端：[bin/server.mjs](bin/server.mjs) 暴露 **7 个 MCP 工具**（`open_itasca_cockpit`、`cockpit_host_status`、`cockpit_list_cases`、`cockpit_get_plot_image`（支持 `source="case" | "roadmap" | "theory"` 算例/路线图/M2 理论图白名单预览）、`cockpit_search_fts`、`cockpit_parity_evolution`（支持可选 `{ pool?: "M1".."M7" }` 钻取，只读拼合 Mac M5 永久画廊与模拟机 6 池共 289 项资产）及 app-only `cockpit_trace_timeline`（叠加 `lineage-events.jsonl` 9 类小循环事件锚点，并复用 `_open_v2_db_ro` 纯内存按 `job_id` + `trace_id` 回填 `v2-workflow.sqlite3` 失败原因与 `<job_id>.console.log` 尾行）），联动 Mac 直连 `100.68.108.108:19080/health`（`server_epoch_ms` 跨机时钟校准）+ 代际隔离 SSH `ControlMaster` + `singleflight` + `itasca_geolab` 统一只读调度，并由 4 个领域模块支撑：[bin/trace-timeline.mjs](bin/trace-timeline.mjs)（多级 Agent 轨迹瀑布、纵向 Git 轨道式叙事分叉图 Story View 与甘特图双态切换、中文科研人话翻译与同类碎步聚类 `clusterNarrativeSpans`、固定督察识别 `isGuardianLane`、分级 `220KB` 预算裁切与全量 `gen_metadata` TTFT/Tokens/Wall 聚合）、[bin/asset-lineage.mjs](bin/asset-lineage.mjs)（7 模块资产血缘、`lineage-events.jsonl` **9 类事件**确定性回放、三段因果血缘链、旧案 `v1 mtime 近似·待回填` 灰标与返工失效）、[bin/run-provenance.mjs](bin/run-provenance.mjs)（`(case_id, run_id)` C1 原地 upsert 防轮询污染、区间并集与 `Paired/Unpaired` 分层）与 [bin/promotion-gate.mjs](bin/promotion-gate.mjs)（4 态 `PROMOTED/HELD/WATCH/DEMOTED` 统一门禁：RSI + PPC `last_promotion.case_pid`/`grade_C_missing_calibrate` + `ERRATA` 显式 `evidence_tier` + `presets` + `contrast` + 账本）。
- 前端 FSD 切片（严禁跨 Tab 导入）：
  - `src/ui.ts`：统一 Tab 注册表（`ALL_TABS`）与跨 Tab 回调注入（含 `4·知识库` 静息态 7 池拉取与 `1·脉搏` 静息首屏资产成长摘要卡）。
  - `src/shared/{types,dom,rpc,store,plot-cache,poll,icons,compare-viewer,parity-utils}.ts`：共享协议（内置 4 槽全局优先级信号量）、精确 `mtime_ns:bytes` 与 `source`（`case|roadmap|theory`）隔离 LRU 图缓存、熔断轮询、5 模式同屏对比器与对标容差辅助。
  - `src/tabs/{pulse,cases,parity,fts,links}.ts`：`1·脉搏`（含静息首屏「资产成长 & 白盒状态摘要卡」7 池直达条 + 默认纵向 Git 轨道式中文科研叙事图：轨 0 主控总脑 / 轨 1 永久锁常驻督察 `sim_verifier` / 轨 2–3 普通执行员、降模告警徽章、同批连败防切空轮、点击节点行内原位展开原因与日志/原始命令抽屉）/ `2·算例`（含三段因果血缘与 M1–M7 `writeback_receipts` 抽屉 + 第 2/3 棒透明卡片双态渲染）/ `3·对标` / `4·知识库`（静息态常驻双态 7 池资产目录 + 快捷词，输词秒切 FTS5）/ `5·链路`。
- 测试集与留痕面：`tests/m{1..9}-*.test.mjs`（81 项 M1–M9 单元测试）；持久化 Run Provenance 快照仅落盘于 Mac 本地 `~/.gemini/antigravity/itasca-cockpit/provenance/`。
- 构建与产物：[src/build-ui.mjs](src/build-ui.mjs) 通过 `esbuild` 内联全部 CSS/JS 与 [assets/logo.svg](assets/logo.svg) 到单文件 [dist/app.html](dist/app.html)（`< 10 MiB`，零外链）。
- 共享数据面（2026-11-25 源码实证）：模拟机主力仓 `D:\CodexSidecars\itasca-geolab` 与 `D:\CodexSidecars\itasca-mcp` 共用 `_state\active_owner.lock`、`local-overlay\knowledge\knowledge_fts_v2.sqlite3` 与 `own-library`。

## 常用命令

```bash
npm run build:ui                              # 打包 dist/app.html
/Users/l/.local/bin/node --test tests/m*.test.mjs  # M1–M9 单元测试 (81 项)
npm run verify:cockpit                        # Live 全套门禁（G1 + G2A + G2B + G3_G5 双视口/300px/故障注入）
npm run verify:cockpit:offline                # 离线 Mock 门禁（含第 2/3 棒点亮态 Fixture & 7 池）
node scripts/verify-cockpit.mjs --self-test   # 5 组红绿变异体自检
```

热重载 MCP（改完服务端或 `dist/app.html` 后执行）：
```bash
curl -sS -X POST "http://${ANTIGRAVITY_LS_ADDRESS}/exa.language_server_pb.LanguageServerService/RefreshMcpServers" \
  -H "Content-Type: application/json" -H "x-codeium-csrf-token: ${ANTIGRAVITY_CSRF_TOKEN}" \
  -d '{"serverName":"itasca-cockpit_cockpit"}'
```

## 硬红线（由 `scripts/verify-cockpit.mjs` 机械门禁强制执行）

1. **模拟机 100% 只读**：所有远端命令必须带 `python -B -X utf8 -` 与 `git --no-optional-locks`，`v2-workflow.sqlite3` 仅走纯内存 `sqlite3.deserialize` + 已提交 WAL 帧回放、`knowledge_fts_v2.sqlite3` 无 `-shm` 时强制 `mode=ro&immutable=1`（严禁在模拟机创建 `-shm`/写文件或启停求解器/桥接服务）；持久化 Run Provenance 快照仅写 Mac 本地 `~/.gemini/antigravity/itasca-cockpit/provenance/`，保持模拟机零写入。
2. **严格默认 CSP**：禁止任何 `http(s)://` 外链脚本、样式或字体；并发在途 `tools/call <= 4`，单次结果 `< 1 MiB`。
3. **Apple GPU 动效白名单**：`src/build-ui.mjs` 中所有 `transition` 仅允许 `opacity` / `transform` / `clip-path` / `stroke-dashoffset` / `background-color` / `color` / `border-color` / `visibility` / `none`。
4. **工程洁净**：全部源码与产物必须 `CRLF=0`（LF only）；严禁改动 `/Users/l/.gemini/config/mcp_config.json`；表面对比度通过 `--surface-canvas/--surface-card/--surface-sub` 分层实现（禁改 `body` 背景色以保 Light/宿主门禁）；每改 `src/` 必重跑 `verify:cockpit` 并热重载。
