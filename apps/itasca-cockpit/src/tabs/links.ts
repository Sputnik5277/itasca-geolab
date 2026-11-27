import { esc } from "../shared/dom";
import { IC } from "../shared/icons";
import { isPlainMode } from "../shared/plain";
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
let drawerOpen = false;
let linksDirty = false;
let escBound = false;

const NODE_ROLE: Record<string, string> = {
  host: "role-entry",
  mcp: "role-entry",
  tailscale: "role-core",
  v2_supervisor: "role-core",
  ssh: "role-guard",
  win: "role-core",
  solvers: "role-bridge",
  b9011: "role-bridge",
  b9012: "role-bridge",
  fts: "role-know",
  repos: "role-know",
};

const NODE_PLAIN: Record<string, { title: string; desc: string }> = {
  host: { title: "前台监控界面（Mac 端）", desc: "你当前看到的界面，用来下发指令和看实时结果，不花对话额度。" },
  mcp: { title: "本地调度总台", desc: "负责合并重复请求、做安全检查，把查询分流到两条专线。" },
  tailscale: { title: "加密内网通道", desc: "把 Mac 和算力电脑直连成私密局域网，不绕公网。" },
  v2_supervisor: { title: "计算任务专线 (19080)", desc: "主通道：负责提交计算、查进度、渲染高清图和做结果验证。" },
  ssh: { title: "只读体检专线 (SSH)", desc: "只读旁路：拉取电脑负载、日志、成图和说明书，绝不改动算力电脑。" },
  win: { title: "Windows 算力电脑", desc: "承担主力岩石力学计算、运行程序和存放实验资料。" },
  solvers: { title: "正在运行的计算程序", desc: "当前正在做岩石力学数值计算的后台程序。" },
  b9011: { title: "FLAC3D 连接口 (9011)", desc: "用到连续介质计算时自动开启，平时待机属于正常。" },
  b9012: { title: "PFC3D 连接口 (9012)", desc: "用到颗粒流计算时自动开启，平时待机属于正常。" },
  fts: { title: "本地说明书库（11.5万条）", desc: "离线全文词典，秒查官方命令和过往实战经验。" },
  repos: { title: "主力仿真代码仓", desc: "存放脚本模板、自动检查规则和版本历史。" },
};

const SCENARIO_NODES: Record<LinkScenario, Set<string>> = {
  all: new Set(["host", "mcp", "tailscale", "v2_supervisor", "ssh", "win", "b9011", "b9012", "solvers", "fts", "repos"]),
  v2: new Set(["host", "tailscale", "v2_supervisor", "win", "solvers", "repos"]),
  ssh: new Set(["host", "mcp", "tailscale", "ssh", "win", "fts", "repos"]),
  bridge: new Set(["host", "mcp", "tailscale", "ssh", "win", "b9011", "b9012", "solvers"]),
};

const SCENARIO_META: Array<{ id: LinkScenario; label: string; hint: string }> = [
  { id: "all", label: "全部链路", hint: "双轨并行：19080 执行主轨 + SSH 遥测支轨" },
  { id: "v2", label: "19080 执行流", hint: "宿主 → Tailscale → 19080 Streamable HTTP → 模拟机求解" },
  { id: "ssh", label: "SSH 遥测流", hint: "宿主 → stdio MCP → Tailscale → SSH Mux → 硬件/图件/FTS" },
  { id: "bridge", label: "传统桥接流", hint: "本地探测 9011 FLAC3D / 9012 PFC3D 与求解进程" },
];

const NODE_GRAPH: Record<string, { up: string[]; down: string[] }> = {
  host: { up: [], down: ["mcp", "tailscale"] },
  mcp: { up: ["host"], down: ["tailscale"] },
  tailscale: { up: ["host", "mcp"], down: ["v2_supervisor", "ssh"] },
  v2_supervisor: { up: ["tailscale"], down: ["win"] },
  ssh: { up: ["tailscale"], down: ["win"] },
  win: { up: ["v2_supervisor", "ssh"], down: ["solvers", "b9011", "b9012", "fts", "repos"] },
  solvers: { up: ["win"], down: [] },
  b9011: { up: ["win"], down: ["solvers"] },
  b9012: { up: ["win"], down: ["solvers"] },
  fts: { up: ["win"], down: [] },
  repos: { up: ["win"], down: [] },
};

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
    subtitle: `v${local.mcp_version || "5.5.0"} · ${local.transport || "stdio"}`,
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

function renderNodeCard(
  n: TopoNodeInfo,
  selectedId: string,
  activeSet: Set<string>,
  liveIds: Set<string>,
  isTerminal = false,
): string {
  const active = n.id === selectedId;
  const isLiveStage = liveIds.has(n.id);
  const dimmed = !active && !activeSet.has(n.id);
  const roleCls = NODE_ROLE[n.id] || "role-core";
  const plain = isPlainMode() ? NODE_PLAIN[n.id] : null;
  const displayTitle = plain ? plain.title : n.title;
  const displayDesc = plain ? plain.desc : n.subtitle;
  const noPlainAttr = plain ? ` data-no-plain="1"` : "";
  return `<button type="button" class="sw-card topo-node ${roleCls}${isTerminal ? " sw-terminal" : ""} tone-${n.tone}${active ? " active" : ""}${isLiveStage ? " topo-live-stage" : ""}${dimmed ? " topo-dim" : ""}" data-node-id="${esc(n.id)}" aria-pressed="${active}">
    <div class="sw-card-top">
      <span class="sw-code">${esc(n.step)}</span>
      <span class="sw-meta-r">
        <span class="dot sm ${isLiveStage ? "live" : toneDotClass(n.tone)}"></span>
        <span class="topo-badge tone-${n.tone}">${esc(n.badge)}</span>
        ${isLiveStage ? `<span class="topo-live-pill">活跃</span>` : ""}
        <span class="sw-stats" title="${esc(n.metric)}">${esc(n.metric)}</span>
      </span>
    </div>
    <div class="sw-title"${noPlainAttr}>${esc(displayTitle)}</div>
    <div class="sw-desc"${noPlainAttr}>${esc(displayDesc)}</div>
    <div class="sw-flow">
      <span class="sw-flow-in" title="调入/请求">← ${esc(n.ioIn)}</span>
      <span class="sw-flow-out" title="调出/回流">→ ${esc(n.ioOut)}</span>
    </div>
  </button>`;
}

function renderInlineArrow(label: string, tone: NodeTone, dimmed = false): string {
  const stroke = toneEdgeColor(tone);
  return `<div class="sw-inline-arrow${dimmed ? " topo-dim" : ""}" aria-hidden="true">
    <svg class="sw-arrow-h" viewBox="0 0 64 20">
      <line x1="2" y1="10" x2="54" y2="10" stroke="${stroke}" stroke-width="2" stroke-dasharray="5 4" class="${tone === "ok" || tone === "warn" ? "topo-flow-fwd" : ""}"/>
      <polygon points="52,5 62,10 52,15" fill="${stroke}"/>
    </svg>
    <svg class="sw-arrow-v" viewBox="0 0 20 30">
      <line x1="10" y1="2" x2="10" y2="21" stroke="${stroke}" stroke-width="2" stroke-dasharray="4 4" class="${tone === "ok" || tone === "warn" ? "topo-flow-down" : ""}"/>
      <polygon points="5,19 15,19 10,28" fill="${stroke}"/>
    </svg>
    <span class="sw-arrow-pill mono tone-${tone}">${esc(label)}</span>
  </div>`;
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

export function renderLinksView(force = false) {
  const pane = document.getElementById("pane-links");
  if (!pane) return;
  if (!force && store.tab !== "links" && pane.innerHTML) {
    linksDirty = true;
    return;
  }
  linksDirty = false;
  const prevScrollTop = pane.scrollTop;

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
  const plainOn = isPlainMode();
  const selPlain = plainOn ? NODE_PLAIN[sel.id] : null;

  const hostN = m.byId.host;
  const mcpN = m.byId.mcp;
  const tsN = m.byId.tailscale;
  const v2N = m.byId.v2_supervisor;
  const sshN = m.byId.ssh;
  const winN = m.byId.win;
  const remChildren = m.nodes.filter((n) => n.stage === "remote" && n.id !== "win");

  const okCount = m.nodes.filter((n) => n.tone === "ok").length;
  const faultCount = m.nodes.filter((n) => n.tone === "fault").length;
  const v2Dim = scenario === "ssh" || scenario === "bridge";
  const sshDim = scenario === "v2";
  const mcpDim = scenario === "v2";

  const actionBtn = sel.action
    ? `<button type="button" class="btn-action" id="btn-topo-node-act">${esc(sel.action.label)} →</button>`
    : "";

  const nodeLabel = (id: string) => {
    const nd = m.byId[id];
    if (!nd) return id;
    const p = plainOn ? NODE_PLAIN[id] : null;
    return `${nd.step} ${p ? p.title : nd.title}`;
  };
  const rel = NODE_GRAPH[sel.id] || { up: [], down: [] };
  const jumpHtml = (rel.up.length || rel.down.length)
    ? `<div class="drawer-jumps">
        ${rel.up.map((id) => `<button type="button" class="drawer-jump-btn jump-up" data-jump-node="${esc(id)}"${plainOn ? ` data-no-plain="1"` : ""}>← ${esc(nodeLabel(id))}</button>`).join("")}
        ${rel.down.map((id) => `<button type="button" class="drawer-jump-btn jump-dn" data-jump-node="${esc(id)}"${plainOn ? ` data-no-plain="1"` : ""}>→ ${esc(nodeLabel(id))}</button>`).join("")}
      </div>`
    : "";

  pane.innerHTML = `<div class="topo-shell${isStale ? " topo-stale" : ""}">
    <div class="card glass topo-summary tone-${m.overallTone}">
      <div class="topo-sum-left">
        <span class="dot ${toneDotClass(m.overallTone)}"></span>
        <div class="topo-sum-txt">
          <div class="topo-sum-title">${esc(m.overallLabel)}</div>
          <div class="topo-sum-sub small">${esc(m.overallSub)}</div>
        </div>
      </div>
      <div class="topo-sum-right">
        <span class="${pillCls}" id="topo-fresh-pill">${esc(freshTxt)}</span>
        <span class="mono muted small">${store.linkUpdatedAt ? esc(formatClock(store.linkUpdatedAt)) : "--:--:--"}</span>
        <button type="button" class="btn-primary" id="btn-links-recheck" aria-busy="${store.hostInFlight}">${store.hostInFlight ? "检测中…" : "立即复检"}</button>
      </div>
    </div>

    <div class="sw-kpis" aria-label="链路核心指标">
      <div class="sw-kpi"><span class="sw-kpi-k">在线节点</span><span class="sw-kpi-v mono ${faultCount ? "c-err" : "c-ok"}">${okCount}/${m.nodes.length}</span></div>
      <div class="sw-kpi"><span class="sw-kpi-k">19080 主轨</span><span class="sw-kpi-v mono">${esc(v2N?.metric || "--")}</span></div>
      <div class="sw-kpi"><span class="sw-kpi-k">SSH 遥测</span><span class="sw-kpi-v mono">${esc(sshN?.metric || "--")}</span></div>
      <div class="sw-kpi"><span class="sw-kpi-k">当前环节</span><span class="sw-kpi-v">${esc(liveStage.stageLabel)}</span></div>
    </div>

    <div class="sw-toolbar">
      <div class="chain-bar" role="group" aria-label="链路聚焦">
        ${SCENARIO_META.map((sc) => `<button type="button" class="chain-btn${scenario === sc.id ? " active" : ""}" data-link-scenario="${sc.id}" aria-pressed="${scenario === sc.id}">${esc(sc.label)}</button>`).join("")}
      </div>
      <div class="sw-legend" aria-label="节点角色图例">
        <span><i class="leg-sw role-entry"></i>入口</span>
        <span><i class="leg-sw role-core"></i>主干</span>
        <span><i class="leg-sw role-guard"></i>只读守卫</span>
        <span><i class="leg-sw role-bridge"></i>桥接执行</span>
        <span><i class="leg-sw role-know"></i>知识存储</span>
      </div>
    </div>
    <div class="small muted" style="margin:-4px 2px 2px">${esc(scMeta.hint)} · 点击任意卡片查看上下游与详情抽屉</div>

    <section class="sw-lane">
      <div class="sw-lane-hd">
        <h2 class="sw-lane-title">泳道 1 · Mac 中控与入口面</h2>
        <span class="sw-lane-sub">请求接收 → 边界准入 → 并发分发</span>
      </div>
      <div class="sw-pair-flow">
        ${hostN ? renderNodeCard(hostN, selId, activeSet, liveStage.liveIds) : ""}
        ${renderInlineArrow("stdio / RPC", mcpN?.tone || "ok", mcpDim)}
        ${mcpN ? renderNodeCard(mcpN, selId, activeSet, liveStage.liveIds) : ""}
      </div>
    </section>

    <div class="sw-interlane">
      ${renderVerticalPipe(m.edges.macToTs, "stdio / 出站 Mesh", m.tsEdgeLabel, false)}
    </div>

    <section class="sw-lane">
      <div class="sw-lane-hd">
        <h2 class="sw-lane-title">泳道 2 · 跨机双轨传输面</h2>
        <span class="sw-lane-sub">WireGuard 加密端子 → 19080 执行主轨 + SSH 只读遥测支轨</span>
      </div>
      ${tsN ? renderNodeCard(tsN, selId, activeSet, liveStage.liveIds, true) : ""}
      <div class="sw-fork-bar" aria-hidden="true">
        <span class="sw-fork-leg${v2Dim ? " topo-dim" : ""}">↓ 执行主轨 · 19080 HTTP</span>
        <span class="sw-fork-leg${sshDim ? " topo-dim" : ""}">↓ 只读旁路 · SSH Mux</span>
      </div>
      <div class="sw-dual-grid">
        ${v2N ? renderNodeCard(v2N, selId, activeSet, liveStage.liveIds) : ""}
        ${sshN ? renderNodeCard(sshN, selId, activeSet, liveStage.liveIds) : ""}
      </div>
    </section>

    <div class="sw-interlane">
      ${renderVerticalPipe(m.edges.v2ToWin, `19080 HTTP (${m.v2ToolsCount}原语)`, m.v2EdgeLabel, v2Dim)}
      ${renderVerticalPipe(m.edges.sshToWin, "SSH python -B", m.sshEdgeLabel, sshDim)}
    </div>

    <section class="sw-lane">
      <div class="sw-lane-hd">
        <h2 class="sw-lane-title">泳道 3 · 模拟机执行、桥接与存储面</h2>
        <span class="sw-lane-sub">Windows 算力端子 → 求解进程 · 端口桥接 · 知识库与代码仓</span>
      </div>
      ${winN ? renderNodeCard(winN, selId, activeSet, liveStage.liveIds, true) : ""}
      <div class="sw-fork-bar" aria-hidden="true">
        <span class="sw-fork-leg">↓ 本机任务调度 · 桥接端口 · 只读存储分发</span>
      </div>
      <div class="sw-grid">
        ${remChildren.map((n) => renderNodeCard(n, selId, activeSet, liveStage.liveIds)).join("")}
      </div>
    </section>
  </div>`;

  const backdrop = document.getElementById("links-drawer-backdrop");
  const drawer = document.getElementById("topo-inspector");
  const justOpenedDrawer = drawerOpen && !wasDrawerOpen;
  wasDrawerOpen = drawerOpen;
  const nextDrawerSig = drawerOpen
    ? JSON.stringify([sel.id, sel.step, sel.tone, sel.badge, sel.title, sel.subtitle, sel.error || "", sel.ioIn, sel.ioOut, sel.details, plainOn, Boolean(actionBtn)])
    : "closed";
  if (drawer) {
    if (!drawerOpen) {
      lastDrawerSig = "closed";
    } else if (nextDrawerSig !== lastDrawerSig) {
      const prevDrScroll = drawer.scrollTop;
      const drNoPlain = selPlain ? ` data-no-plain="1"` : "";
      drawer.innerHTML = `
      <div class="drawer-head">
        <span class="sec-title" id="links-drawer-title">
          <span class="topo-step mono">${esc(sel.step)}</span>
          <span class="dot sm ${toneDotClass(sel.tone)}"></span>
          <span${drNoPlain}>${esc(selPlain ? selPlain.title : sel.title)}</span>
          <span class="topo-badge tone-${sel.tone}">${esc(sel.badge)}</span>
        </span>
        <button type="button" class="drawer-close" id="btn-drawer-close">✕ 关闭</button>
      </div>
      <div class="small muted"${drNoPlain}>${esc(selPlain ? selPlain.desc : sel.subtitle)}</div>
      ${jumpHtml}
      ${sel.error ? `<div class="topo-err-box mono small" data-no-plain="1">${esc(sel.error)}</div>` : ""}
      <div class="topo-kv-grid">
        <div class="topo-kv"><span class="muted small">调入 / 请求 (IN)</span><span class="mono small topo-kv-val">← ${esc(sel.ioIn)}</span></div>
        <div class="topo-kv"><span class="muted small">调出 / 回流 (OUT)</span><span class="mono small topo-kv-val">→ ${esc(sel.ioOut)}</span></div>
        ${sel.details.map(([k, v]) => {
          const keepRaw = /[A-Za-z]:\\|\/[A-Za-z0-9_.-]+\/|https?:\/\/|ui:\/\/|\.(?:py|mjs|ts|js|json|sqlite3?|log|html)\b/i.test(v);
          return `<div class="topo-kv"><span class="muted small">${esc(k)}</span><span class="mono small topo-kv-val"${keepRaw ? ` data-no-plain="1"` : ""}>${esc(v)}</span></div>`;
        }).join("")}
      </div>
      ${actionBtn ? `<div style="margin-top:4px">${actionBtn}</div>` : ""}
    `;
      lastDrawerSig = nextDrawerSig;
      if (prevDrScroll > 0 && !justOpenedDrawer) drawer.scrollTop = prevDrScroll;
    }
    drawer.hidden = false;
    drawer.classList.toggle("open", drawerOpen);
    drawer.setAttribute("aria-hidden", String(!drawerOpen));
  }
  if (backdrop) {
    backdrop.hidden = !drawerOpen;
    backdrop.classList.toggle("open", drawerOpen);
  }

  const closeDrawer = () => {
    if (!drawerOpen) return;
    drawerOpen = false;
    wasDrawerOpen = false;
    lastDrawerSig = "closed";
    const bd = document.getElementById("links-drawer-backdrop");
    if (bd) {
      bd.classList.remove("open");
      bd.hidden = true;
    }
    const dr = document.getElementById("topo-inspector");
    if (dr) {
      dr.classList.remove("open");
      dr.setAttribute("aria-hidden", "true");
    }
    pane.querySelector<HTMLElement>(`.topo-node[data-node-id="${CSS.escape(store.selectedLinkNode || "")}"]`)?.focus({ preventScroll: true });
  };

  if (!escBound) {
    escBound = true;
    window.addEventListener("keydown", (e) => {
      if (store.tab !== "links" || !drawerOpen) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeDrawer();
      } else if (e.key === "Tab") {
        const dr = document.getElementById("topo-inspector");
        if (!dr) return;
        const focusables = Array.from(
          dr.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input:not([disabled]), [tabindex]:not([tabindex="-1"])'),
        ).filter((el) => el.offsetParent !== null);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && (document.activeElement === first || !dr.contains(document.activeElement))) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (document.activeElement === last || !dr.contains(document.activeElement))) {
          e.preventDefault();
          first.focus();
        }
      }
    });
  }

  document.getElementById("btn-links-recheck")?.addEventListener("click", () => cbs.onRefresh());
  if (backdrop) backdrop.onclick = closeDrawer;
  const closeBtn = document.getElementById("btn-drawer-close");
  if (closeBtn) closeBtn.onclick = closeDrawer;
  drawer?.querySelectorAll<HTMLButtonElement>("[data-jump-node]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.dataset.jumpNode || "";
      if (!targetId || !m.byId[targetId]) return;
      userPickedLinkNode = true;
      store.selectedLinkNode = targetId;
      drawerOpen = true;
      renderLinksView(true);
    });
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-link-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.linkScenario = (btn.dataset.linkScenario as LinkScenario) || "all";
      renderLinksView(true);
    });
  });
  pane.querySelectorAll<HTMLButtonElement>(".topo-node").forEach((btn) => {
    btn.addEventListener("click", () => {
      userPickedLinkNode = true;
      store.selectedLinkNode = btn.dataset.nodeId || "v2_supervisor";
      drawerOpen = true;
      renderLinksView(true);
    });
  });
  const nodeActBtn = document.getElementById("btn-topo-node-act");
  if (nodeActBtn) {
    nodeActBtn.onclick = () => {
      if (!sel.action) return;
      closeDrawer();
      if (sel.action.kind === "refresh") cbs.onRefresh();
      else if (sel.action.kind === "tab" && sel.action.target) cbs.onSwitchTab(sel.action.target as TabId);
      else if (sel.action.kind === "case" && sel.action.target) cbs.onOpenCase(sel.action.target);
    };
  }
  if (prevScrollTop > 0) pane.scrollTop = prevScrollTop;
  if (justOpenedDrawer) {
    document.getElementById("btn-drawer-close")?.focus({ preventScroll: true });
  } else if (restoreFocusSel && !drawerOpen) {
    try {
      pane.querySelector<HTMLElement>(restoreFocusSel)?.focus({ preventScroll: true });
    } catch {}
  }
}

let lastDrawerSig = "";
let wasDrawerOpen = false;

export function isLinksDrawerOpen(): boolean {
  return drawerOpen;
}

export function closeLinksDrawer() {
  if (!drawerOpen) return;
  drawerOpen = false;
  wasDrawerOpen = false;
  lastDrawerSig = "";
  const bd = document.getElementById("links-drawer-backdrop");
  if (bd) {
    bd.classList.remove("open");
    bd.hidden = true;
  }
  const dr = document.getElementById("topo-inspector");
  if (dr) {
    dr.classList.remove("open");
    dr.hidden = true;
    dr.setAttribute("aria-hidden", "true");
  }
}

export function onLinksTabActivated() {
  renderLinksView(true);
  if (freshnessTimer === null) {
    freshnessTimer = window.setInterval(() => {
      if (store.tab === "links" && store.link) updateLinksFreshnessDom();
    }, 15_000);
  }
}
