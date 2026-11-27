# Itasca Cockpit (`itasca-cockpit` v5.5.0)

> Antigravity MCP App 插件：0-Token 只读监控 Windows 模拟机（`win@100.68.108.108`）的五维实景驾驶舱。
> 状态：`live verified`（2026-11-27，Mac Mini + 模拟机双轨 `19080` + `SSH` + Mac M5 131 图无损/ROI 画廊实机门禁与双端热重载通过，`appBuildId=1902f75a`）。

## 五维结构与目录边界

- 入口与服务端：[bin/server.mjs](bin/server.mjs) 暴露 **8 个 MCP 工具**（`open_itasca_cockpit`、`cockpit_host_status`、`cockpit_list_cases`、`cockpit_get_plot_image`（支持 `source="case" | "roadmap" | "theory" | "gallery"`；其中 `gallery` 走 Mac 本地四重白名单只读 `~/Documents/itasca-visual-gallery/assets/<asset_file>`（0 SSH），支持 `<=680 KB` 原图无损直出、无损 WebP、`2600px` 高清 WebP 及 `crop` 视口 ROI 原像素无损贴片，内置 Mac 版本化 LRU 缓存）、`cockpit_get_plot_thumbs`（单次最多 8 张批量缩略图 + Mac 本地 gallery 直读 + 双路径 `< 1 MiB` 聚合预算与 `deferred` 续排）、`cockpit_search_fts`、`cockpit_parity_evolution`（支持可选 `{ pool?: "M1".."M7" }` 钻取，只读拼合 Mac M5 永久画廊 131 项与模拟机 6 池共 336 项资产）及 app-only `cockpit_trace_timeline`（叠加 `lineage-events.jsonl` 9 类小循环事件锚点，并复用 `_open_v2_db_ro` 纯内存按 `job_id` + `trace_id` 回填 `v2-workflow.sqlite3` 失败原因与 `<job_id>.console.log` 尾行）），联动 Mac 直连 `100.68.108.108:19080/health`（`server_epoch_ms` 跨机时钟校准）+ 代际隔离 SSH `ControlMaster` + `singleflight` + `itasca_geolab` 统一只读调度，并由 4 个领域模块支撑：[bin/trace-timeline.mjs](bin/trace-timeline.mjs)（多级 Agent 轨迹瀑布、纵向 Git 轨道式叙事分叉图 Story View 与甘特图双态切换、中文科研人话翻译与同类碎步聚类 `clusterNarrativeSpans`、固定督察识别 `isGuardianLane`、分级 `220KB` 预算裁切与全量 `gen_metadata` TTFT/Tokens/Wall 聚合）、[bin/asset-lineage.mjs](bin/asset-lineage.mjs)（7 模块资产血缘、`lineage-events.jsonl` **9 类事件**确定性回放、三段因果血缘链、旧案 `v1 mtime 近似·待回填` 灰标与返工失效）、[bin/run-provenance.mjs](bin/run-provenance.mjs)（`(case_id, run_id)` C1 原地 upsert 防轮询污染、区间并集与 `Paired/Unpaired` 分层）与 [bin/promotion-gate.mjs](bin/promotion-gate.mjs)（4 态 `PROMOTED/HELD/WATCH/DEMOTED` 统一门禁：RSI + PPC `last_promotion.case_pid`/`grade_C_missing_calibrate` + `ERRATA` 显式 `evidence_tier` + `presets` + `contrast` + 账本）。
- 前端 FSD 切片（严禁跨 Tab 导入）：
  - `src/ui.ts`：统一 Tab 注册表（`ALL_TABS`）与跨 Tab 回调注入（含 `4·知识库` 静息态 7 池拉取、`1·脉搏` 静息首屏资产成长摘要卡与顶栏单一全局白话开关联动）。
  - `src/shared/{types,dom,rpc,store,plot-cache,poll,icons,compare-viewer,parity-utils,plain}.ts`：共享协议（内置 4 槽全局优先级信号量）、精确 `mtime_ns:bytes` 与 `source`（`case|roadmap|theory|gallery`）及 `crop` 隔离 LRU 图缓存、动态滚动容器 `IntersectionObserver`、熔断轮询、灯箱光标锚定 1×–6× 缩放/防鬼影拖拽/视口 ROI 原像素无损贴片、5 模式同屏对比器、对标容差辅助与单遍最长优先可逆白话引擎（无导读提示栏，豁免原始报错框/日志/文件路径）。
  - `src/tabs/{pulse,cases,parity,fts,links}.ts`：`1·脉搏`（含静息首屏「资产成长 & 白盒状态摘要卡」7 池直达条 + 默认纵向 Git 轨道式中文科研叙事图：轨 0 主控总脑 / 轨 1 永久锁常驻督察 `sim_verifier` / 轨 2–3 普通执行员、降模告警徽章、同批连败防切空轮、点击节点行内原位展开原因与日志/原始命令抽屉）/ `2·算例`（含三段因果血缘与 M1–M7 `writeback_receipts` 抽屉 + 第 2/3 棒透明卡片双态渲染）/ `3·对标` / `4·知识库`（静息态常驻 M1–M7 四阶段色带与中文子池名资产目录 + M5 永久视觉画廊 131 张缩略图/「看图」直通灯箱与 5 模式对比器 + 快捷词，输词秒切 FTS5）/ `5·链路`（标准模板 2：4 格 KPI + 5 色角色图例 + 3 层端子/分叉流向拓扑 + 上下游跳转滑出抽屉，统一跟随顶栏全局白话开关）。
- 测试集与留痕面：`tests/m{1..15}-*.test.mjs`（117 项 M1–M15 单元测试，含独立浏览器桥 `bin/web-bridge.mjs`、批量缩略图/单图缩放、UX 发现性、单一全局白话模式、标准模板 2 链路结构门禁，以及 M5 画廊四重安全拦截、聚合 `< 1 MiB` 预算、无损 PNG/WebP 与 ROI 裁切红→绿测试）；持久化 Run Provenance 快照仅落盘于 Mac 本地 `~/.gemini/antigravity/itasca-cockpit/provenance/`。
- 手机端独立入口（2026-11-27 live verified）：[bin/web-bridge.mjs](bin/web-bridge.mjs) 监听 `127.0.0.1:19085`（`launchd` `com.itasca-cockpit.web-bridge` 保活 + 预热 MCP 子进程），经 Tailscale Funnel `:8443`（`https://lmac-mini.tail463092.ts.net:8443`，不动 443 Funnel）对外提供只读 PWA 驾驶舱（`assets/icon-{180,192,512}.png` + Brotli/ETag 304 + `?v=<buildId>` 破缓存 + `visibilitychange`/轮询自动热切与 `frameGen` 防串包 + `innerHTML` 锁高防 5s 回顶）；公网访问强制过 `scrypt` 口令 + 30 天签名 Cookie（`HttpOnly; Secure; SameSite=Lax; Expires` 兼容安卓主屏免登，哈希与密钥存 `~/.gemini/antigravity/itasca-cockpit/web-auth.json`，权限 `0600`）。
- 构建与产物：[src/build-ui.mjs](src/build-ui.mjs) 通过 `esbuild`（含 `@modelcontextprotocol/client` 标准 `sideEffects: false` Tree-Shaking 与无损像素 SVG 合并）内联全部 CSS/JS 与 [assets/logo.svg](assets/logo.svg) 到单文件 [dist/app.html](dist/app.html)（`< 1 MiB` 且保留 `>= 5 KB` 安全余量，零外链）。
- 共享数据面（2026-11-25 源码实证）：模拟机主力仓 `D:\CodexSidecars\itasca-geolab` 与 `D:\CodexSidecars\itasca-mcp` 共用 `_state\active_owner.lock`、`local-overlay\knowledge\knowledge_fts_v2.sqlite3` 与 `own-library`。

## 常用命令

```bash
npm run build:ui                              # 打包 dist/app.html
/Users/l/.local/bin/node --test tests/m*.test.mjs  # M1–M15 单元测试 (117 项)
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
4. **工程洁净**：全部源码与产物必须 `CRLF=0`（LF only）；严禁改动 `/Users/l/.gemini/config/mcp_config.json`；视觉默认对齐版A（Midnight Navy `#020617` + Champagne Gold `#BDA566` 轻玻璃卡片，支持 `data-skin="dark|mist|paper"` 三套版A皮肤切换）；表面对比度通过 `--surface-canvas/--surface-card/--surface-sub` 分层实现（禁改 `data-theme="light"` `--bg` 回退值以保 Light/宿主门禁）；每改 `src/` 必重跑 `verify:cockpit` 并热重载。
