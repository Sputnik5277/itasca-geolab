# Itasca Cockpit (`itasca-cockpit` v5.3.0)

Antigravity MCP App 五维实时驾驶舱（7 MCP 工具：Mac 中控 0-Token 只读监控模拟机算力脉搏 / L1 锁 / 分布式多级 Agent 轨迹瀑布与 Mac↔Win 时钟校准 / 7 模块资产血缘与返工失效 / FLOW-01/02 双母版与自适应拓展算例路线图预览 / 四态 `promotion_gate` 准入与跨 Run 留痕对比 / 115K+ FTS5 检索 / `19080` + `SSH` 双向链路拓扑）。

## 安装与构建（Mac Mini）

```bash
cd /Users/l/.gemini/config/plugins/itasca-cockpit
npm ci
npm run build:ui
```

## 验收门禁与单元测试

```bash
/Users/l/.local/bin/node --test tests/m*.test.mjs  # 40 项 M1–M4 单元测试
npm run verify:cockpit                             # Live 实机全套门禁 (G1 + G2A + G2B + G3_G5)
npm run verify:cockpit:offline                     # 离线 Mock 门禁
node scripts/verify-cockpit.mjs --self-test        # 4 组红绿变异体自检
```

## 可选环境变量

- `ITASCA_SIM_SSH`：模拟机 SSH 目标（默认 `win@100.68.108.108`）
- `ITASCA_SIM_SSH_KEY`：SSH 私钥路径（默认 `/Users/l/.ssh/id_ed25519_win`）
- `ITASCA_SIM_PY`：模拟机只读 Python 解释器路径
- `ITASCA_V2_HEALTH_URL`：`geolab_v2` Streamable HTTP `/health` 探测地址（默认 `http://<host>:19080/health`）

更多工程红线与热重载命令见 [AGENTS.md](AGENTS.md)。
