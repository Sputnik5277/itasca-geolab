# Itasca Cockpit (`itasca-cockpit` v5.3.0)

> Antigravity MCP App 插件：0-Token 只读监控 Windows 模拟机（`win@100.68.108.108`）的五维实景驾驶舱。
> 状态：`live verified`（2026-11-25，Mac Mini + 模拟机双轨 `19080` + `SSH` 实机门禁与热重载通过）。

## 五维结构与目录边界

- 入口与服务端：[bin/server.mjs](bin/server.mjs)（MCP stdio + Mac 直连 `100.68.108.108:19080/health` Streamable HTTP 主控探针 + 代际隔离 SSH `ControlMaster` + `singleflight` + 60s 非阻塞 Tailscale 缓存 + `itasca-geolab` `bridge_capabilities.py` `/health` 协商 + `itasca_geolab` 统一只读 FTS/调度器）。
- 前端 FSD 切片（严禁跨 Tab 导入）：
  - `src/ui.ts`：统一 Tab 注册表（`ALL_TABS`）与跨 Tab 回调注入。
  - `src/shared/{types,dom,rpc,store,plot-cache,poll,icons,compare-viewer}.ts`：共享协议（内置 4 槽全局优先级信号量）、精确 `mtime_ns:bytes` LRU 图缓存、熔断轮询、5 模式同屏对比器。
  - `src/tabs/{pulse,cases,parity,fts,links}.ts`：`1·脉搏` / `2·算例` / `3·对标` / `4·知识库` / `5·链路`。
- 构建与产物：[src/build-ui.mjs](src/build-ui.mjs) 通过 `esbuild` 内联全部 CSS/JS 与 [assets/logo.svg](assets/logo.svg) 到单文件 [dist/app.html](dist/app.html)（`< 10 MiB`，零外链）。
- 共享数据面（2026-11-25 源码实证）：模拟机主力仓 `D:\CodexSidecars\itasca-geolab` 与 `D:\CodexSidecars\itasca-mcp` 共用 `_state\active_owner.lock`、`local-overlay\knowledge\knowledge_fts_v2.sqlite3` 与 `own-library`。

## 常用命令

```bash
npm run build:ui                              # 打包 dist/app.html
npm run verify:cockpit                        # Live 全套门禁（G1 + G2A + G2B + G3_G5 双视口/300px/故障注入）
npm run verify:cockpit:offline                # 离线 Mock 门禁
node scripts/verify-cockpit.mjs --self-test   # 4 组红绿变异体自检
```

热重载 MCP（改完服务端或 `dist/app.html` 后执行）：
```bash
curl -sS -X POST "http://${ANTIGRAVITY_LS_ADDRESS}/exa.language_server_pb.LanguageServerService/RefreshMcpServers" \
  -H "Content-Type: application/json" -H "x-codeium-csrf-token: ${ANTIGRAVITY_CSRF_TOKEN}" \
  -d '{"serverName":"itasca-cockpit_cockpit"}'
```

## 硬红线（由 `scripts/verify-cockpit.mjs` 机械门禁强制执行）

1. **模拟机 100% 只读**：所有远端命令必须带 `python -B -X utf8 -` 与 `git --no-optional-locks`，严禁在模拟机写文件或启停求解器/桥接服务。
2. **严格默认 CSP**：禁止任何 `http(s)://` 外链脚本、样式或字体；并发在途 `tools/call <= 4`，单次结果 `< 1 MiB`。
3. **Apple GPU 动效白名单**：`src/build-ui.mjs` 中所有 `transition` 仅允许 `opacity` / `transform` / `clip-path` / `stroke-dashoffset` / `background-color` / `color` / `border-color` / `visibility` / `none`。
4. **工程洁净**：全部源码与产物必须 `CRLF=0`（LF only）；严禁改动 `/Users/l/.gemini/config/mcp_config.json`；表面对比度通过 `--surface-canvas/--surface-card/--surface-sub` 分层实现（禁改 `body` 背景色以保 Light/宿主门禁）；每改 `src/` 必重跑 `verify:cockpit` 并热重载。
