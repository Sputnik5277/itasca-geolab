# Itasca Cockpit (`itasca-cockpit` v5.4.2)

Antigravity MCP App 五维实时驾驶舱（7 MCP 工具：Mac 中控 0-Token 只读监控模拟机算力脉搏 / L1 锁 / 默认纵向 Git 轨道式叙事分叉图（Story View + 甘特切换）、全量 TTFT/Tokens 聚合与 Mac↔Win 时钟校准 / 7 模块资产血缘、`lineage-events.jsonl` 9 类事件三段因果回放与第 2/3 棒透明卡片（含 `source="theory"` M2 理论图预览）/ 静息首屏资产成长与白盒状态摘要卡 / FLOW-01/02 双母版与自适应拓展算例路线图预览 / 双态 7 池常驻资产目录 + 四态 `promotion_gate`（RSI·PPC·ERRATA·presets·contrast）与 `(case_id, run_id)` C1 跨 Run 留痕对比 / 115K+ FTS5 检索 / `19080` + `SSH` 双向链路拓扑）。

## 安装与构建（Mac Mini）

```bash
cd /Users/l/.gemini/config/plugins/itasca-cockpit
npm ci
npm run build:ui
```

## 验收门禁与单元测试

```bash
/Users/l/.local/bin/node --test tests/m*.test.mjs  # 64 项单元测试
npm run verify:cockpit                             # Live 实机全套门禁 (G1 + G2A + G2B + G3_G5)
npm run verify:cockpit:offline                     # 离线 Mock 门禁（含第 2/3 棒点亮态 Fixture & 7 池）
node scripts/verify-cockpit.mjs --self-test        # 5 组红绿变异体自检
```

## 可选环境变量

- `ITASCA_SIM_SSH`：模拟机 SSH 目标（默认 `win@100.68.108.108`）
- `ITASCA_SIM_SSH_KEY`：SSH 私钥路径（默认 `/Users/l/.ssh/id_ed25519_win`）
- `ITASCA_SIM_PY`：模拟机只读 Python 解释器路径
- `ITASCA_V2_HEALTH_URL`：`geolab_v2` Streamable HTTP `/health` 探测地址（默认 `http://<host>:19080/health`）
- `ITASCA_GALLERY_REGISTRY`：Mac 本机 M5 永久视觉画廊 `registry.json` 路径覆写（默认 `~/Documents/itasca-visual-gallery/registry.json`）

更多工程红线与热重载命令见 [AGENTS.md](AGENTS.md)。
