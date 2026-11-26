import { esc } from "../shared/dom";
import { IC } from "../shared/icons";
import type { PollController } from "../shared/poll";
import { store } from "../shared/store";
import { formatClock, getResourceData, type TabId } from "../shared/types";

type NodeTone = "ok" | "warn" | "fault" | "standby" | "unreachable";
type LinkScenario = "all" | "v2" | "ssh" | "bridge";

interface TopoNodeInfo {
  id: string;
  step: string;
  stage: "mac" | "transport" | "remote";
  title: string;
  subtitle: string;
  metric: string;
  ioIn: string;
  ioOut: string;
  tone: NodeTone;
  badge: string;
  details: Array<[string, string]>;
  error?: string;
  action?: { label: string; kind: "tab" | "case" | "refresh"; target?: string };
}

interface LinksCallbacks {
  onRefresh: () => void;
  onSwitchTab: (t: TabId) => void;
  onOpenCase: (caseId: string) => void;
  pollCtrl: PollController | null;
}

let cbs: LinksCallbacks = {
  onRefresh: () => {},
  onSwitchTab: () => {},
  onOpenCase: () => {},
  pollCtrl: null,
};

let freshnessTimer: number | null = null;
let lastAutoErrorHop = "";
let userPickedLinkNode = false;

const SCENARIO_NODES: Record<LinkScenario, Set<string>> = {
  all: new Set(["host", "mcp", "tailscale", "v2_supervisor", "ssh", "win", "b9011", "b9012", "solvers", "fts", "repos"]),
  v2: new Set(["host", "tailscale", "v2_supervisor", "win", "solvers", "repos"]),
  ssh: new Set(["host", "mcp", "tailscale", "ssh", "win", "fts", "repos"]),
  bridge: new Set(["host", "mcp", "tailscale", "ssh", "win", "b9011", "b9012", "solvers"]),
};

const SCENARIO_META: Array<{ id: LinkScenario; label: string; hint: string }> = [
  { id: "all", label: "全景双轨", hint: "同时显示 19080 执行主链 + SSH 遥测支链的双向调用流" },
  { id: "v2", label: "仿真执行流 (19080)", hint: "① 宿主 → ③ Tailscale → ④A 19080 Streamable HTTP → ⑤ 模拟机求解/CAS" },
  { id: "ssh", label: "遥测审图流 (SSH)", hint: "① 宿主 → ② stdio MCP → ③ Tailscale → ④B SSH Mux 只读 → ⑤ 硬件/图件/FTS" },
  { id: "bridge", label: "传统桥接流 (9011/9012)", hint: "本地环回探测 9011 FLAC3D / 9012 PFC3D /health 与求解器进程" },
];

export function bindLinksCallbacks(next: LinksCallbacks) {
  cbs = next;
}

function toneDotClass(tone: NodeTone): string {
  if (tone === "ok") return "ok";
  if (tone === "warn") return "warn";
  if (tone === "fault") return "err";
  return "";
}

function toneEdgeColor(tone: NodeTone): string {
  if (tone === "ok") return "var(--ok)";
  if (tone === "warn") return "var(--warn)";
  if (tone === "fault") return "var(--err)";
  return "var(--fg3)";
}

function buildTopoModel(link: any): {
  overallTone: NodeTone;
  overallLabel: string;
  overallSub: string;
  nodes: TopoNodeInfo[];
  byId: Record<string, TopoNodeInfo>;
  edges: { macToTs: NodeTone; tsToSsh: NodeTone; v2ToWin: NodeTone; sshToWin: NodeTone; winToRemote: NodeTone };
  sshEdgeLabel: string;
  v2EdgeLabel: string;
  tsEdgeLabel: string;
} {
  const local = link?.local || {};
  const ts = local.tailscale || {};
  const v2 = local.v2_supervisor || {};
  const ssh = local.ssh || {};
  const remote = link?.remote || { reachable: false };
  const reachable = Boolean(remote?.reachable);
  const mcpFailed = link?.error_hop === "mcp_stdio";

  const hostNode: TopoNodeInfo = {
    id: "host",
    step: "①",
    stage: "mac",
    title: local.host_name || "Antigravity 宿主",
    subtitle: "MCP App 安全沙箱",
    metric: store.canContext ? "Context ✓" : "App-Only",
    ioIn: "用户操作 / 轮询",
    ioOut: "tools/call RPC",
    tone: "ok",
    badge: "在线",
    details: [
      ["步骤定位", "① 请求起点与渲染终点（0-Token 侧栏/全页视图）"],
      ["宿主能力", store.canContext ? "支持 updateModelContext 回传" : "仅侧栏展示（无回传权限）"],
      ["资源协议", "ui://itasca-cockpit/app.html · 严格默认 CSP"],
      ["并发护栏", "全局 4 槽优先级信号量 · 零外链"],
    ],
  };

  const mcpNode: TopoNodeInfo = {
    id: "mcp",
    step: "②",
    stage: "mac",
    title: `${local.mcp_name || "itasca-cockpit"} MCP`,
    subtitle: `v${local.mcp_version || "5.4.2"} · ${local.transport || "stdio"}`,
    metric: local.pid ? `PID ${local.pid}` : "本地桥接",
    ioIn: "stdio JSON-RPC",
    ioOut: "singleflight 分发",
    tone: mcpFailed ? "fault" : "ok",
    badge: mcpFailed ? "RPC 异常" : "活跃",
    error: mcpFailed ? String(link?.error_msg || "MCP stdio 通信中断") : "",
    details: [
      ["步骤定位", "② 本机调度枢纽：并发去重、路径白名单校验、并行探测 19080+Tailscale+SSH"],
      ["传输通道", local.transport || "stdio JSON-RPC 2.0"],
      ["本机 PID", local.pid ? String(local.pid) : "未回报"],
      ["只读护栏", "singleflight + python -B + 禁 .. 路径穿越"],
    ],
    action: { label: "立即复检", kind: "refresh" },
  };

  const tsState = String(ts.state || "unavailable");
  let tsTone: NodeTone = "standby";
  if (tsState === "direct") tsTone = "ok";
  else if (tsState === "derp") tsTone = "warn";
  else if (tsState === "offline") tsTone = reachable ? "warn" : "fault";
  else tsTone = "standby";

  const tsNode: TopoNodeInfo = {
    id: "tailscale",
    step: "③",
    stage: "transport",
    title: "Tailscale 隧道",
    subtitle: ts.cur_addr ? `P2P ${ts.cur_addr}` : ts.relay ? `区域 ${ts.relay}` : ts.peer_name || "本机路由层",
    metric: typeof ts.probe_ms === "number" && ts.probe_ms > 0 ? `${ts.probe_ms}ms · 缓存${ts.cache_age_s ?? 0}s` : ts.label || "未知",
    ioIn: "WireGuard 加密",
    ioOut: ts.cur_addr ? "局域网 P2P 直达" : ts.relay && tsState === "derp" ? `DERP ${ts.relay} 转发` : "组网路由",
    tone: tsTone,
    badge: ts.label || "待测",
    error: ts.error && tsState === "unavailable" ? `本机 CLI 状态：${ts.error}（不覆盖 SSH 实测结果）` : "",
    details: [
      ["步骤定位", "③ 跨机虚拟加密网卡：同时承载 19080 HTTP 与 SSH 流量"],
      ["判定语义", tsState === "direct" ? "Active + CurAddr 非空 → 局域网/P2P 直连" : tsState === "derp" ? `Active 且无 CurAddr → DERP (${ts.relay}) 中继` : tsState === "standby" ? "控制面在线、数据面待机" : ts.label || "CLI 不可用"],
      ["本机 / 对端 IP", `${ts.self_ip || "未知"} → ${ts.peer_name || "100.68.108.108"}`],
      ["归属 DERP / 缓存", `${ts.relay || "无"} · 60s 非阻塞缓存 (${ts.cache_age_s ?? 0}s)`],
    ],
  };

  const v2St = String(v2.status || "disabled");
  const v2Tone: NodeTone = mcpFailed
    ? "unreachable"
    : v2St === "online"
      ? "ok"
      : v2St === "auth_required"
        ? "warn"
        : v2St === "offline"
          ? "fault"
          : "standby";
  const v2Badge = mcpFailed
    ? "上游中断"
    : v2St === "online"
      ? "主控在线"
      : v2St === "auth_required"
        ? "受鉴权/未验身"
        : v2St === "offline"
          ? "离线"
          : "未启用";
  const v2Tools = Number(v2.tools_count || 7);
  const v2Node: TopoNodeInfo = {
    id: "v2_supervisor",
    step: "④A",
    stage: "transport",
    title: "19080 Streamable HTTP",
    subtitle: v2St === "online"
      ? `Session ${v2.session_id ?? 1} · PID ${v2.pid ?? "?"} · ${v2Tools} 原语`
      : v2St === "auth_required"
        ? "HTTP 401/403 · 需鉴权（身份未校验）"
        : v2St === "offline"
          ? "geolab_v2 主控不可达"
          : "未配置 19080 探针",
    metric: typeof v2.ms === "number" && v2.ms > 0 ? `${v2.ms}ms · SSE/HTTP v2` : v2Badge,
    ioIn: `HTTP /mcp (${v2Tools}原语)`,
    ioOut: v2St === "online" ? `Job/CAS · ${v2.ms}ms` : "等待恢复",
    tone: v2Tone,
    badge: v2Badge,
    error: (v2St === "offline" || v2St === "auth_required") && !mcpFailed ? String(v2.error || "19080 /health 不可达") : "",
    details: [
      ["步骤定位", "④A 主控执行通道：Antigravity 经 Tailscale 直连模拟机 Session 1，不走 SSH"],
      ["端点地址", v2.url || "http://100.68.108.108:19080/health"],
      ["服务 / 传输", `${v2.service || "itasca-geolab-v2-supervisor"} · ${v2.transport || "streamable_http_v2"}`],
      ["Session / PID", v2.pid ? `Session ${v2.session_id ?? 1} · PID ${v2.pid}` : "未在线"],
      ["挂载原语 / 密钥代次", v2.tools_count ? `${v2.tools_count} 原语${v2.active_kid ? ` · ${v2.active_kid}` : ""}` : "--"],
      ["Mac↔Win 时钟偏移", typeof v2.clock_offset_ms === "number" ? `Δt ${v2.clock_offset_ms >= 0 ? "+" : ""}${v2.clock_offset_ms} ms` : "待 19080 重启启用 server_epoch_ms"],
      ["正交定界", v2.ok && !ssh.ok ? "19080 主控正常 — 业务执行不受 SSH 断链影响" : "Mac 直连 Tailscale 穿透（0 SSH 往返）"],
    ],
    action: { label: "立即复检", kind: "refresh" },
  };

  const sshOk = Boolean(ssh.ok);
  const sshEff = String(ssh.mux_effective || "mux");
  let sshTone: NodeTone = "ok";
  let sshBadge = "Mux 复用";
  if (mcpFailed) {
    sshTone = "unreachable";
    sshBadge = "上游中断";
  } else if (!sshOk) {
    sshTone = "fault";
    sshBadge = "断链";
  } else if (sshEff === "fallback_direct") {
    sshTone = "warn";
    sshBadge = "降级直连";
  } else if (sshEff === "direct") {
    sshBadge = "直连";
  }

  const sshNode: TopoNodeInfo = {
    id: "ssh",
    step: "④B",
    stage: "transport",
    title: "SSH ControlMaster",
    subtitle: `${ssh.target || "win@100.68.108.108"}`,
    metric: ssh.rtt_ms ? `${ssh.rtt_ms}ms · ${ssh.attempts || 1}次` : sshBadge,
    ioIn: "stdin python -B",
    ioOut: sshOk ? `JSON/图件 · ${ssh.rtt_ms || 0}ms` : "连接中断",
    tone: sshTone,
    badge: sshBadge,
    error: !sshOk && !mcpFailed ? String(ssh.error || "SSH 连接失败") : "",
    details: [
      ["步骤定位", "④B 驾驶舱只读遥测通道：拉取硬件/日志/压缩成图/FTS，代际隔离防误杀兄弟探针"],
      ["目标主机", ssh.target || "win@100.68.108.108"],
      ["密钥文件", ssh.key_name || "id_ed25519_win"],
      ["请求模式 / 实际模式", `${ssh.mux_requested || "mux"} / ${sshEff}`],
      ["往返耗时 (RTT)", ssh.rtt_ms ? `${ssh.rtt_ms} ms（尝试 ${ssh.attempts || 1} 次）` : "--"],
      ["只读隔离", "python -B -X utf8 - · 零写盘"],
    ],
    action: { label: "立即复检", kind: "refresh" },
  };

  const makeUnreachable = (id: string, title: string, subtitle: string): TopoNodeInfo => ({
    id,
    step: "⑤",
    stage: "remote",
    title,
    subtitle,
    metric: "上游中断",
    ioIn: "未到达",
    ioOut: "已截断",
    tone: "unreachable",
    badge: "不可达",
    error: mcpFailed ? "上游 MCP stdio 通道中断" : "上游 SSH 隧道中断，无法采集远端节点状态",
    details: [
      ["当前状态", "不可达（上游断链隔离，未展示过期假绿灯）"],
      ["排障建议", "先检查上游标红节点的报错信息"],
    ],
    action: { label: "重新探测链路", kind: "refresh" },
  });

  let remoteNodes: TopoNodeInfo[];
  let winToRemoteTone: NodeTone = "unreachable";

  if (!reachable) {
    remoteNodes = [
      makeUnreachable("win", "模拟机 Win", "等待 SSH 恢复"),
      makeUnreachable("b9011", "9011 FLAC3D", "桥接端口"),
      makeUnreachable("b9012", "9012 PFC3D", "桥接端口"),
      makeUnreachable("solvers", "求解器 & L1 锁", "Itasca 计算面"),
      makeUnreachable("fts", "FTS 全库知识库", "只读 SQLite"),
      makeUnreachable("repos", "双仓代码对齐", "geolab / itasca-mcp"),
    ];
  } else {
    const spans = remote.spans_ms || {};
    const b9011 = remote.bridges?.["9011"] || { product: "FLAC3D", status: "standby" };
    const b9012 = remote.bridges?.["9012"] || { product: "PFC3D", status: "standby" };
    const lock = remote.lock || { locked: false };
    const fts = remote.fts || { ok: false, rows: 0, gb: 0 };
    const geo = remote.repos?.geolab || {};
    const mcpRepo = remote.repos?.itasca_mcp || {};

    const bridgeTone = (st: string): NodeTone => (st === "online" ? "ok" : st === "fault" ? "fault" : "standby");
    const bridgeBadge = (st: string): string => (st === "online" ? "在线" : st === "fault" ? "挂起故障" : "按需待机");

    const winNode: TopoNodeInfo = {
      id: "win",
      step: "⑤",
      stage: "remote",
      title: `模拟机 ${remote.host_label || "Win"}`,
      subtitle: `后端 ${remote.sys_backend || "win32"}`,
      metric: remote.py_total_ms != null ? `Py ${remote.py_total_ms}ms` : "已连通",
      ioIn: "Win32 / 并发5路",
      ioOut: `遥测 ${remote.py_total_ms ?? "--"}ms`,
      tone: remote.sys_probe_ok === false ? "warn" : "ok",
      badge: remote.sys_probe_ok === false ? "遥测降级" : "在线",
      error: remote.sys_probe_err || "",
      details: [
        ["远端 Python 总耗时", remote.py_total_ms != null ? `${remote.py_total_ms} ms（5 路并行子探针）` : "--"],
        ["系统遥测引擎", remote.sys_backend || "win32"],
        ["Win32 采集耗时", spans.w32_ms != null ? `${spans.w32_ms} ms` : "--"],
        ["活跃 MCP 进程数", String(remote.mcps_count ?? 0)],
      ],
      action: { label: "查看 1·脉搏", kind: "tab", target: "pulse" },
    };

    const makeBridgeInfo = (id: string, port: string, b: any): TopoNodeInfo => {
      const st = String(b.status || "standby");
      const verTag = b.bridge_version ? `v${String(b.bridge_version).replace(/^v/i, "")}` : "";
      return {
        id,
        step: "⑤",
        stage: "remote",
        title: `${port} ${b.product || b.default_label || ""}`.trim(),
        subtitle: st === "online"
          ? `HTTP /health 200${verTag ? ` · ${verTag}` : ""}`
          : st === "fault"
            ? (b.pid ? `PID ${b.pid} 桥接无响应` : "端口监听但 /health 无响应")
            : b.proc_present
              ? "GUI 未启动（v1 包装待命）"
              : "未启动（空闲正常）",
        metric: b.ms != null ? `${b.ms}ms` : bridgeBadge(st),
        ioIn: `GET :${port}/health`,
        ioOut: st === "online" ? `${verTag || "200"} 能力协商` : st === "fault" ? "超时无响应" : "按需待机",
        tone: bridgeTone(st),
        badge: bridgeBadge(st),
        error: st === "fault" ? String(b.error || `127.0.0.1:${port} TCP 已通但 /health 不可达`) : "",
        details: [
          ["监听端口", `127.0.0.1:${port}`],
          ["识别引擎", b.product || b.default_label || "未知"],
          ["桥接版本 / 实例纪元", verTag || b.instance_id ? `${verTag || "unknown"}${b.instance_id ? ` · ${b.instance_id}` : ""}` : "待在线协商"],
          ["进程状态", b.proc_present ? `v1 MCP 包装 PID ${b.pid ?? "?"}${b.mem_mb != null ? ` · ${b.mem_mb} MB` : ""}（${st === "online" ? "已连桥接" : st === "fault" ? "桥接无响应" : "待命未连 GUI"}）` : b.pid ? `PID ${b.pid}` : "无常驻桥接进程（按需拉起）"],
          ["探针耗时", b.ms != null ? `${b.ms} ms${b.tcp_ms != null ? ` (TCP ${b.tcp_ms}ms)` : ""}` : "--"],
          ["能力协商", Array.isArray(b.capabilities) && b.capabilities.length ? b.capabilities.join(", ") : "待在线协商"],
        ],
      };
    };

    const lockCase = lock.locked && lock.scope ? String(lock.scope).split("/").pop() || "" : "";
    const solverNode: TopoNodeInfo = {
      id: "solvers",
      step: "⑤",
      stage: "remote",
      title: "求解器 & L1 锁",
      subtitle: lock.locked ? `${lockCase.split("_")[0] || "已持锁"} · 剩 ${Math.round(lock.rem_min || 0)}m` : "L1 写入锁空闲",
      metric: remote.solvers_count ? `${remote.solvers_count} 求解 · ${remote.solvers_gb}G` : "0 求解器",
      ioIn: "Console/GUI 进程",
      ioOut: lock.locked ? `持锁 ${Math.round(lock.rem_min || 0)}m` : "空闲可写",
      tone: lock.locked ? "warn" : "ok",
      badge: remote.solvers_count ? "计算中" : lock.locked ? "已持锁" : "空闲",
      details: [
        ["求解器数量 / 内存", `${remote.solvers_count ?? 0} 个 · ${remote.solvers_gb ?? 0} GB`],
        ["L1 锁状态", lock.locked ? `由 ${lock.owner || "未知"} 持有` : "空闲可写"],
        ["锁作用域", lock.scope || "无"],
        ["剩余租期", lock.locked ? `${lock.rem_min} / ${lock.ttl_min} min` : "--"],
      ],
      action: lockCase ? { label: `跳 2·算例 (${lockCase.split("_")[0]})`, kind: "case", target: lockCase } : { label: "查看 2·算例", kind: "tab", target: "cases" },
    };

    const ftsRowsK = fts.rows ? `${(fts.rows / 1000).toFixed(1)}K` : "";
    const ftsNode: TopoNodeInfo = {
      id: "fts",
      step: "⑤",
      stage: "remote",
      title: ftsRowsK ? `FTS ${ftsRowsK} 知识库` : "FTS 知识库",
      subtitle: fts.ok ? `${ftsRowsK || "0"} 条 · ${fts.gb} GB` : "SQLite 只读异常",
      metric: fts.ms != null ? `${fts.ms}ms` : fts.ok ? "就绪" : "异常",
      ioIn: "SQLite mode=ro",
      ioOut: fts.ok ? `BM25 ${fts.ms ?? "--"}ms` : "读取异常",
      tone: fts.ok ? "ok" : "warn",
      badge: fts.ok ? "只读就绪" : "降级",
      error: fts.ok ? "" : String(fts.error || "知识库不可读"),
      details: [
        ["索引条目 / 体积", `${Number(fts.rows || 0).toLocaleString()} 条 · ${fts.gb || 0} GB`],
        ["只读探活耗时", fts.ms != null ? `${fts.ms} ms` : "--"],
        ["数据库路径", fts.path || "--"],
      ],
      action: { label: "打开 4·知识库", kind: "tab", target: "fts" },
    };

    const geoOk = Boolean(geo.exists && geo.ok !== false && !geo.error);
    const mcpOk = Boolean(mcpRepo.exists && mcpRepo.ok !== false && !mcpRepo.error);
    const repoErrs = [geo.error ? `geolab: ${geo.error}` : "", mcpRepo.error ? `itasca-mcp: ${mcpRepo.error}` : ""].filter(Boolean).join(" | ");
    const bothRepos = geoOk && mcpOk;
    const reposNode: TopoNodeInfo = {
      id: "repos",
      step: "⑤",
      stage: "remote",
      title: "双仓代码对齐",
      subtitle: geoOk ? `主仓 ${geo.head || "?"} · 读仓 ${mcpRepo.head || "?"}` : repoErrs ? "Git 探针异常" : `仅读仓 ${mcpRepo.head || "?"}`,
      metric: geo.ms != null ? `${geo.ms}ms` : "已核",
      ioIn: "git --no-opt-locks",
      ioOut: bothRepos ? `SHA ${geo.head || "?"}` : "仓状态告警",
      tone: bothRepos ? "ok" : "warn",
      badge: repoErrs ? "探针异常" : bothRepos ? "双仓就绪" : "单仓",
      error: repoErrs,
      details: [
        ["活跃主力仓 (itasca-geolab)", geoOk ? `${geo.branch || "main"} @ ${geo.head || "?"} (${geo.dirty || 0} dirty)` : geo.error ? `探针异常：${geo.error}` : "未检出"],
        ["主力仓最新提交", geo.subject || "--"],
        ["驾驶舱读仓 (itasca-mcp)", mcpOk ? `${mcpRepo.branch || "lu/main"} @ ${mcpRepo.head || "?"} (${mcpRepo.dirty || 0} dirty)` : mcpRepo.error ? `探针异常：${mcpRepo.error}` : "未检出"],
        ["读仓最新提交", mcpRepo.subject || "--"],
        ["共享数据面（已实证）", "itasca-geolab 与 itasca-mcp 共用 _state/active_owner.lock、local-overlay/knowledge 与 own-library"],
      ],
      action: { label: "查看 3·对标", kind: "tab", target: "parity" },
    };

    remoteNodes = [
      winNode,
      makeBridgeInfo("b9011", "9011", b9011),
      makeBridgeInfo("b9012", "9012", b9012),
      solverNode,
      ftsNode,
      reposNode,
    ];
    winToRemoteTone =
      b9011.status === "fault" || b9012.status === "fault"
        ? "fault"
        : !fts.ok || remote.sys_probe_ok === false
          ? "warn"
          : "ok";
  }

  const nodes = [hostNode, mcpNode, tsNode, v2Node, sshNode, ...remoteNodes];
  const byId: Record<string, TopoNodeInfo> = {};
  for (const n of nodes) byId[n.id] = n;

  const overall = String(link?.overall || "ok");
  const overallTone: NodeTone = overall === "fault" ? "fault" : overall === "degraded" ? "warn" : "ok";
  const overallLabel =
    overall === "fault"
      ? "链路中断"
      : overall === "degraded"
        ? "链路降级告警"
        : "全链通路正常";
  const v2Summary = v2St === "online" ? `19080 ${v2.ms}ms` : v2St === "offline" ? "19080 离线" : "";
  const overallSub =
    link?.error_msg ||
    (reachable
      ? `Tailscale ${ts.label || "已检"}${v2Summary ? ` · ${v2Summary}` : ""} · SSH ${sshBadge} ${ssh.rtt_ms || 0}ms · 远端 Py ${remote.py_total_ms ?? "--"}ms`
      : "等待模拟机连通");

  return {
    overallTone,
    overallLabel,
    overallSub,
    nodes,
    byId,
    edges: {
      macToTs: mcpFailed ? "fault" : "ok",
      tsToSsh: mcpFailed ? "unreachable" : tsTone === "fault" ? "fault" : tsTone === "warn" ? "warn" : "ok",
      v2ToWin: v2Tone,
      sshToWin: sshTone,
      winToRemote: winToRemoteTone,
    },
    tsEdgeLabel: ts.cur_addr ? "LAN P2P" : ts.relay && tsState === "derp" ? `DERP ${ts.relay}` : ts.label || "路由",
    v2EdgeLabel: v2St === "online" ? `HTTP ${v2.ms}ms` : v2Badge,
    v2ToolsCount: v2Tools,
    sshEdgeLabel: sshOk ? `${sshBadge} · ${ssh.rtt_ms || 0}ms` : mcpFailed ? "上游中断" : "SSH 断开",
  };
}

function computeLiveActiveStage(link: any): { liveIds: Set<string>; defaultFocusId: string; stageLabel: string } {
  const v2St = String(link?.local?.v2_supervisor?.status || "disabled");
  const v2Online = v2St === "online";
  const rem = link?.remote;
  const reachable = Boolean(rem?.reachable);
  const solversN = reachable ? Number(rem?.solvers_count || 0) : 0;
  const locked = reachable && Boolean(rem?.lock?.locked);
  const casesFresh = store.cases.status === "ready" && Date.now() - store.cases.fetchedAt < 30_000;
  const casesData = casesFresh ? getResourceData(store.cases) : null;
  const v2Jobs: any[] = casesFresh && Array.isArray(casesData?.v2_jobs) ? casesData.v2_jobs : [];
  const hasRunningV2 = v2Jobs.some((j) => String(j?.status || "").toUpperCase() === "RUNNING");
  const al = casesData?.detail?.asset_lineage;
  const alTag = al?.active_module_label ? ` · ${al.active_module_label}` : "";

  const liveIds = new Set<string>();
  if (link?.error_hop) {
    return { liveIds, defaultFocusId: v2Online ? "v2_supervisor" : "ssh", stageLabel: "检测到异常断点（已定位）" };
  }
  if (solversN > 0) {
    if (v2Online) liveIds.add("v2_supervisor");
    liveIds.add("solvers");
    return { liveIds, defaultFocusId: "solvers", stageLabel: `活跃：${solversN} 个求解器运行中${alTag}` };
  }
  if (locked || hasRunningV2) {
    if (v2Online) liveIds.add("v2_supervisor");
    liveIds.add("solvers");
    const lockScope = rem?.lock?.scope ? String(rem.lock.scope).split("/").pop()?.split("_")[0] || "" : "";
    return {
      liveIds,
      defaultFocusId: v2Online ? "v2_supervisor" : "solvers",
      stageLabel: `活跃：${v2Online ? "19080 主控链" : "执行面"}${lockScope ? ` · ${lockScope} 持锁` : " · 作业执行中"}${alTag}`,
    };
  }
  return {
    liveIds,
    defaultFocusId: v2Online ? "v2_supervisor" : "ssh",
    stageLabel: al?.active_module_label ? `空闲待命 · 最近阶段 ${al.active_module_label}${al.rework_count ? ` (返工×${al.rework_count})` : ""}` : "空闲待命",
  };
}

function resolveDefaultNodeId(link: any, byId: Record<string, TopoNodeInfo>, stageDefaultId: string): string {
  const hopMap: Record<string, string> = {
    mcp_stdio: "mcp",
    tailscale: "tailscale",
    v2_supervisor: "v2_supervisor",
    ssh_tunnel: "ssh",
    bridge_9011: "b9011",
    bridge_9012: "b9012",
    win_sys: "win",
    fts_db: "fts",
  };
  const errHop = String(link?.error_hop || "");
  if (errHop !== lastAutoErrorHop) {
    lastAutoErrorHop = errHop;
    if (errHop && hopMap[errHop] && byId[hopMap[errHop]]) {
      userPickedLinkNode = false;
      return hopMap[errHop];
    }
  }
  if (userPickedLinkNode && store.selectedLinkNode && byId[store.selectedLinkNode]) return store.selectedLinkNode;
  if (errHop && hopMap[errHop] && byId[hopMap[errHop]]) return hopMap[errHop];
  if (stageDefaultId && byId[stageDefaultId]) return stageDefaultId;
  return "v2_supervisor";
}

function renderNodeCard(n: TopoNodeInfo, selectedId: string, activeSet: Set<string>, liveIds: Set<string>): string {
  const active = n.id === selectedId;
  const isLiveStage = liveIds.has(n.id);
  const dimmed = !active && !activeSet.has(n.id);
  return `<button type="button" class="topo-node tone-${n.tone}${active ? " active" : ""}${isLiveStage ? " topo-live-stage" : ""}${dimmed ? " topo-dim" : ""}" data-node-id="${esc(n.id)}" aria-pressed="${active}">
    <div class="topo-node-top">
      <span class="topo-node-title"><span class="topo-step mono">${esc(n.step)}</span><span class="dot sm ${isLiveStage ? "live" : toneDotClass(n.tone)}"></span><span class="topo-node-name truncate" title="${esc(n.title)}">${esc(n.title)}</span></span>
      <span class="inline-pills">${isLiveStage ? `<span class="topo-live-pill">活跃</span>` : ""}<span class="topo-badge tone-${n.tone}">${esc(n.badge)}</span></span>
    </div>
    <div class="topo-node-sub truncate" title="${esc(n.subtitle)}">${esc(n.subtitle)}</div>
    <div class="topo-io mono">
      <span class="topo-io-in" title="调入/请求">↓ ${esc(n.ioIn)}</span>
      <span class="topo-io-out" title="调出/回流">↑ ${esc(n.ioOut)}</span>
    </div>
    <div class="topo-node-metric mono">${esc(n.metric)}</div>
  </button>`;
}

/** Real 2-track vertical SVG flow pipe rendered in narrow/split panes (<820px) and within stages. */
function renderVerticalPipe(tone: NodeTone, inLabel: string, outLabel: string, dimmed = false): string {
  const isLive = tone === "ok" || tone === "warn";
  const isFault = tone === "fault";
  const reqColor = isFault ? "var(--err)" : isLive ? "var(--accent)" : "var(--fg3)";
  const resColor = isFault ? "var(--err)" : isLive ? toneEdgeColor(tone) : "var(--fg3)";
  return `<div class="topo-vpipe${dimmed ? " topo-dim" : ""}" aria-hidden="true">
    <svg class="topo-vpipe-svg" viewBox="0 0 42 36">
      <line x1="13" y1="2" x2="13" y2="29" stroke="${reqColor}" stroke-opacity="0.24" stroke-width="2"/>
      <line x1="13" y1="2" x2="13" y2="29" stroke="${reqColor}" stroke-width="2" stroke-dasharray="5 5" class="${isLive ? "topo-flow-down" : ""}"/>
      <polygon points="9,26 17,26 13,34" fill="${reqColor}"/>
      <line x1="29" y1="34" x2="29" y2="7" stroke="${resColor}" stroke-opacity="0.24" stroke-width="2"/>
      <line x1="29" y1="34" x2="29" y2="7" stroke="${resColor}" stroke-width="2" stroke-dasharray="5 5" class="${isLive ? "topo-flow-up" : ""}"/>
      <polygon points="25,10 33,10 29,2" fill="${resColor}"/>
      ${isFault ? `<circle cx="21" cy="18" r="5" fill="var(--err)"/><line x1="18.5" y1="15.5" x2="23.5" y2="20.5" stroke="#fff" stroke-width="1.6"/><line x1="23.5" y1="15.5" x2="18.5" y2="20.5" stroke="#fff" stroke-width="1.6"/>` : ""}
    </svg>
    <div class="topo-vpipe-txt mono">
      <span class="topo-vpipe-in">调入 ↓ ${esc(inLabel)}</span>
      <span class="topo-vpipe-out tone-${tone}">回流 ↑ ${esc(outLabel)}</span>
    </div>
  </div>`;
}

function computeFreshness(linkUpdatedAt: number) {
  const ageSec = linkUpdatedAt ? Math.max(0, Math.round((Date.now() - linkUpdatedAt) / 1000)) : 0;
  const isStale = linkUpdatedAt > 0 && ageSec > 60;
  const circuit = cbs.pollCtrl?.getCircuitState() || "closed";
  const pollOn = Boolean(cbs.pollCtrl?.isEnabled());
  const freshTxt =
    circuit === "open"
      ? `已熔断 · ${ageSec}s 前`
      : pollOn
        ? `自动轮询 · ${ageSec <= 2 ? "刚刚" : `${ageSec}s 前`}`
        : `空闲已暂停 · ${ageSec <= 2 ? "刚刚" : `${ageSec}s 前`}`;
  const pillCls = `pill ${isStale || circuit === "open" ? "p-warn" : "p-muted"} mono`;
  return { isStale, freshTxt, pillCls };
}

function updateLinksFreshnessDom() {
  const pane = document.getElementById("pane-links");
  if (!pane || !store.link) return;
  const { isStale, freshTxt, pillCls } = computeFreshness(store.linkUpdatedAt);
  const pill = document.getElementById("topo-fresh-pill");
  if (pill) {
    pill.textContent = freshTxt;
    pill.className = pillCls;
  }
  const shell = pane.querySelector<HTMLElement>(".topo-shell");
  if (shell) shell.classList.toggle("topo-stale", isStale);
}

export function renderLinksView() {
  const pane = document.getElementById("pane-links");
  if (!pane) return;

  // Preserve keyboard focus across re-renders (clicks & freshness refreshes)
  const activeEl = document.activeElement as HTMLElement | null;
  let restoreFocusSel = "";
  if (activeEl && pane.contains(activeEl)) {
    const nid = activeEl.dataset?.nodeId;
    const sc = activeEl.dataset?.linkScenario;
    if (nid) restoreFocusSel = `.topo-node[data-node-id="${nid}"]`;
    else if (sc) restoreFocusSel = `[data-link-scenario="${sc}"]`;
    else if (activeEl.id) restoreFocusSel = `#${activeEl.id}`;
  }

  const link = store.link;
  if (!link) {
    pane.innerHTML = `<div class="topo-shell">
      <div class="card glass sec-row">
        <span class="sec-title">${IC.link}MCP 实时链路架构</span>
        <button type="button" class="btn-ghost-xs" id="btn-links-recheck">立即探测</button>
      </div>
      <div class="card glass empty-soft">正在采集 Mac 本地与模拟机逐跳链路快照…</div>
    </div>`;
    document.getElementById("btn-links-recheck")?.addEventListener("click", () => cbs.onRefresh());
    return;
  }

  const m = buildTopoModel(link);
  const scenario: LinkScenario = store.linkScenario || "all";
  const activeSet = SCENARIO_NODES[scenario] || SCENARIO_NODES.all;
  const scMeta = SCENARIO_META.find((s) => s.id === scenario) || SCENARIO_META[0];

  const { isStale, freshTxt, pillCls } = computeFreshness(store.linkUpdatedAt);

  const liveStage = computeLiveActiveStage(link);
  const selId = resolveDefaultNodeId(link, m.byId, liveStage.defaultFocusId);
  store.selectedLinkNode = selId;
  const sel = m.byId[selId] || m.nodes[0];

  const macNodes = m.nodes.filter((n) => n.stage === "mac");
  const trNodes = m.nodes.filter((n) => n.stage === "transport");
  const remNodes = m.nodes.filter((n) => n.stage === "remote");

  const c1 = toneEdgeColor(m.edges.macToTs);
  const cV2 = toneEdgeColor(m.edges.v2ToWin);
  const c2 = toneEdgeColor(m.edges.sshToWin);
  const live1 = m.edges.macToTs === "ok" || m.edges.macToTs === "warn";
  const liveV2 = m.edges.v2ToWin === "ok" || m.edges.v2ToWin === "warn";
  const live2 = m.edges.sshToWin === "ok" || m.edges.sshToWin === "warn";
  const v2Dim = scenario === "ssh" || scenario === "bridge";
  const sshDim = scenario === "v2";

  const actionBtn = sel.action
    ? `<button type="button" class="btn-action" id="btn-topo-node-act">${esc(sel.action.label)} →</button>`
    : "";

  pane.innerHTML = `<div class="topo-shell${isStale ? " topo-stale" : ""}">
    <div class="card glass topo-summary tone-${m.overallTone}">
      <div class="topo-sum-left">
        <span class="dot ${toneDotClass(m.overallTone)}"></span>
        <div class="topo-sum-txt">
          <div class="topo-sum-title">${esc(m.overallLabel)}</div>
          <div class="topo-sum-sub mono small">${esc(m.overallSub)}</div>
        </div>
      </div>
      <div class="topo-sum-right">
        <span class="${pillCls}" id="topo-fresh-pill">${esc(freshTxt)}</span>
        <span class="mono muted small">${store.linkUpdatedAt ? esc(formatClock(store.linkUpdatedAt)) : "--:--:--"}</span>
        <button type="button" class="btn-primary" id="btn-links-recheck" aria-busy="${store.hostInFlight}">${store.hostInFlight ? "检测中…" : "立即复检"}</button>
      </div>
    </div>

    <div class="card glass topo-canvas-card">
      <div class="sec-row" style="margin-bottom:7px">
        <span class="sec-title">${IC.link}端到端双向调用流（蓝线=调入 Request · 绿线=回流 Response）</span>
        <span class="mono muted small">0 额外 SSH · 断点即停流</span>
      </div>

      <div class="topo-scenarios" role="tablist" aria-label="调用场景追踪">
        ${SCENARIO_META.map((sc) => `<button type="button" class="chip${scenario === sc.id ? " active" : ""}" data-link-scenario="${sc.id}" aria-pressed="${scenario === sc.id}">${esc(sc.label)}</button>`).join("")}
      </div>
      <div class="topo-sc-hint small muted">${esc(liveStage.stageLabel)} · ${esc(scMeta.hint)}</div>

      <div class="topo-diagram">
        <div class="topo-col">
          <div class="topo-col-hd mono small muted">①–② Mac 中控面</div>
          <div class="topo-stack">
            ${renderNodeCard(macNodes[0], selId, activeSet, liveStage.liveIds)}
            ${renderVerticalPipe(m.edges.macToTs, "stdio tools/call", "0-Token JSON", scenario === "v2")}
            ${renderNodeCard(macNodes[1], selId, activeSet, liveStage.liveIds)}
          </div>
        </div>

        <div class="topo-connector" aria-hidden="true">
          <svg class="topo-svg-conn" viewBox="0 0 80 176" preserveAspectRatio="none">
            <path d="M 4 50 C 34 50, 44 36, 74 36" fill="none" stroke="var(--accent)" stroke-opacity="0.22" stroke-width="2"/>
            <path d="M 4 50 C 34 50, 44 36, 74 36" fill="none" stroke="var(--accent)" stroke-width="2" stroke-dasharray="6 6" class="${live1 ? "topo-flow-fwd" : ""}"/>
            <polygon points="71,32 79,36 71,40" fill="var(--accent)"/>
            <path d="M 74 126 C 44 126, 34 114, 4 114" fill="none" stroke="${c1}" stroke-opacity="0.22" stroke-width="2"/>
            <path d="M 74 126 C 44 126, 34 114, 4 114" fill="none" stroke="${c1}" stroke-width="2" stroke-dasharray="6 6" class="${live1 ? "topo-flow-fwd" : ""}"/>
            <polygon points="8,110 0,114 8,118" fill="${c1}"/>
          </svg>
          ${renderVerticalPipe(m.edges.macToTs, "出站 Mesh 隧道", m.tsEdgeLabel, false)}
          <span class="topo-edge-pill mono tone-${m.edges.macToTs}">${esc(m.tsEdgeLabel)}</span>
        </div>

        <div class="topo-col">
          <div class="topo-col-hd mono small muted">③–④ 跨机传输面（双轨）</div>
          <div class="topo-stack">
            ${renderNodeCard(trNodes[0], selId, activeSet, liveStage.liveIds)}
            ${renderVerticalPipe(m.edges.v2ToWin, `HTTP /mcp (${m.v2ToolsCount}原语)`, m.v2EdgeLabel, v2Dim)}
            ${renderNodeCard(trNodes[1], selId, activeSet, liveStage.liveIds)}
            ${renderVerticalPipe(m.edges.sshToWin, "SSH python -B", m.sshEdgeLabel, sshDim)}
            ${renderNodeCard(trNodes[2], selId, activeSet, liveStage.liveIds)}
          </div>
        </div>

        <div class="topo-connector" aria-hidden="true">
          <svg class="topo-svg-conn" viewBox="0 0 80 176" preserveAspectRatio="none">
            <g class="${v2Dim ? "topo-dim" : ""}">
              <path d="M 4 58 C 34 58, 44 42, 74 42" fill="none" stroke="${cV2}" stroke-opacity="0.22" stroke-width="2.2"/>
              <path d="M 4 58 C 34 58, 44 42, 74 42" fill="none" stroke="${cV2}" stroke-width="2.2" stroke-dasharray="6 6" class="${liveV2 ? "topo-flow-fwd" : ""}"/>
              <polygon points="71,38 79,42 71,46" fill="${cV2}"/>
            </g>
            <g class="${sshDim ? "topo-dim" : ""}">
              <path d="M 4 128 C 34 128, 44 114, 74 114" fill="none" stroke="var(--accent)" stroke-opacity="0.22" stroke-width="2"/>
              <path d="M 4 128 C 34 128, 44 114, 74 114" fill="none" stroke="${m.edges.sshToWin === "fault" ? "var(--err)" : "var(--accent)"}" stroke-width="2" stroke-dasharray="6 6" class="${live2 ? "topo-flow-fwd" : ""}"/>
              <polygon points="71,110 79,114 71,118" fill="${m.edges.sshToWin === "fault" ? "var(--err)" : "var(--accent)"}"/>
              <path d="M 74 146 C 44 146, 34 156, 4 156" fill="none" stroke="${c2}" stroke-opacity="0.22" stroke-width="2"/>
              <path d="M 74 146 C 44 146, 34 156, 4 156" fill="none" stroke="${c2}" stroke-width="2" stroke-dasharray="6 6" class="${live2 ? "topo-flow-fwd" : ""}"/>
              <polygon points="8,152 0,156 8,160" fill="${c2}"/>
            </g>
          </svg>
          ${renderVerticalPipe(m.edges.sshToWin === "fault" && m.edges.v2ToWin === "ok" ? "warn" : m.edges.sshToWin, "入站模拟机", m.edges.sshToWin === "ok" ? "6节点并行回流" : m.edges.v2ToWin === "ok" ? "仅19080在线" : "已中断", false)}
          <span class="topo-edge-pill mono tone-${m.edges.v2ToWin}${v2Dim ? " topo-dim" : ""}">${esc(m.v2EdgeLabel)}</span>
          <span class="topo-edge-pill mono tone-${m.edges.sshToWin}${sshDim ? " topo-dim" : ""}">${esc(m.sshEdgeLabel)}</span>
        </div>

        <div class="topo-col topo-col-remote">
          <div class="topo-col-hd mono small muted">⑤ 模拟机执行与存储面</div>
          <div class="topo-remote-grid">
            ${remNodes.map((n) => renderNodeCard(n, selId, activeSet, liveStage.liveIds)).join("")}
          </div>
        </div>
      </div>
    </div>

    <div class="card glass topo-inspector" id="topo-inspector">
      <div class="sec-row" style="margin-bottom:8px">
        <span class="sec-title">
          <span class="topo-step mono">${esc(sel.step)}</span>
          <span class="dot sm ${toneDotClass(sel.tone)}"></span>
          节点详情：${esc(sel.title)}
          <span class="topo-badge tone-${sel.tone}">${esc(sel.badge)}</span>
        </span>
        ${actionBtn}
      </div>
      ${sel.error ? `<div class="topo-err-box mono small">${esc(sel.error)}</div>` : ""}
      <div class="topo-kv-grid">
        <div class="topo-kv"><span class="muted small">调入 / 请求 (IN)</span><span class="mono small topo-kv-val">↓ ${esc(sel.ioIn)}</span></div>
        <div class="topo-kv"><span class="muted small">调出 / 回流 (OUT)</span><span class="mono small topo-kv-val">↑ ${esc(sel.ioOut)}</span></div>
        ${sel.details.map(([k, v]) => `<div class="topo-kv"><span class="muted small">${esc(k)}</span><span class="mono small topo-kv-val">${esc(v)}</span></div>`).join("")}
      </div>
    </div>
  </div>`;

  document.getElementById("btn-links-recheck")?.addEventListener("click", () => cbs.onRefresh());
  pane.querySelectorAll<HTMLButtonElement>("[data-link-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.linkScenario = (btn.dataset.linkScenario as LinkScenario) || "all";
      renderLinksView();
    });
  });
  pane.querySelectorAll<HTMLButtonElement>(".topo-node").forEach((btn) => {
    btn.addEventListener("click", () => {
      userPickedLinkNode = true;
      store.selectedLinkNode = btn.dataset.nodeId || "v2_supervisor";
      renderLinksView();
      if (window.innerWidth < 760) {
        document.getElementById("topo-inspector")?.scrollIntoView({ block: "nearest", behavior: "auto" });
      }
    });
  });
  document.getElementById("btn-topo-node-act")?.addEventListener("click", () => {
    if (!sel.action) return;
    if (sel.action.kind === "refresh") cbs.onRefresh();
    else if (sel.action.kind === "tab" && sel.action.target) cbs.onSwitchTab(sel.action.target as TabId);
    else if (sel.action.kind === "case" && sel.action.target) cbs.onOpenCase(sel.action.target);
  });
  if (restoreFocusSel) {
    try {
      pane.querySelector<HTMLElement>(restoreFocusSel)?.focus({ preventScroll: true });
    } catch {}
  }
}

export function onLinksTabActivated() {
  renderLinksView();
  if (freshnessTimer === null) {
    freshnessTimer = window.setInterval(() => {
      if (store.tab === "links" && store.link) updateLinksFreshnessDom();
    }, 15_000);
  }
}
