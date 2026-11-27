/**
 * Global Plain-Language Mode (白话模式)
 *
 * One-pass, longest-match-first, reversible DOM text + placeholder/title translator.
 * Safety invariants:
 *  - Single-pass alternation regex prevents recursive/cascading re-translation.
 *  - Never mutates raw solver logs, file paths, case IDs, plot filenames, code blocks, input values, or Cmd+K/Help/Toast overlays.
 *  - Tracks original and last-written strings per node/attribute via WeakMaps so live 5s updates never read stale originals
 *    and toggling off restores exact professional terminology 100%.
 */

export const PLAIN_STORAGE_KEY = "itasca_pilot_plain";

// Compact glossary ("W:" = whole-word English boundary); compiled into a one-pass longest-first RegExp.
const PLAIN_GLOSSARY_RAW = `GeoLab M1–M7 闭环链=7道工序进度
v2 事件流确定性回放=全程日志追踪
v1 mtime 近似·待回填=按文件时间估算
常驻督察（sim_verifier）=常驻质检员
sim_verifier 督察日志=质检复核日志
乐高装配与三钩子探针配方=模型装配与监测配方
reproduce · 顶刊复现双轨=论文复现双轨
original · 原创制图轨=原创出图轨
7 池常驻软件定义资产目录=7类已存资料目录
时间包线与有效算力比=耗时与算力效率
Interval Union 墙钟=去重实际总耗时
聚类与 RSI 门禁核验=坑点归纳与规范检查
Wave 4 自动升格机=自动放行规则
MCP 实时链路架构图=双机连线体检图
全量 FTS5 知识库检索=11.5万条说明书查询
Unpaired (难度混淆)=未配对(难度不同)
MCP App 安全沙箱=安全运行沙箱
SSH ControlMaster=SSH 长连接复用
stdio JSON-RPC=本地内部通信
SQLite mode=ro=只读数据库
调入 / 请求 (IN)=收到指令(进)
调出 / 回流 (OUT)=发往下一站(出)
多工况标定对标=多组实验误差对照
统一晋升门禁四态=成品评级状态
第 2/3 棒透明卡片=前置方案与配方卡
搜索 Itasca 命令、报错或论文积木（/）=查命令、报错或论文词（/）
Agent 编排实况=AI 分工协作实况
Run Provenance=运行档案
WritebackReceipt=入库回执
prov:wasDerivedFrom=来源依据
prov:used=所用材料
Intake 命中率=资料复用率
刷新 7 池水位=刷新资料数
已纳管算例=已收录实验
误差硬门禁=误差红线
CFC 闭环卡=跨实验一致度
存量审计 Audit=历史问题排查
准入拦截 Admission=入库安检门
Linter 实装=自动检查上线
v2 作业账本=任务执行记录
三段因果血缘=来龙去脉追踪
标准方法母版=标准流程模板
自适应拓展路线图=扩展步骤图
技术路线图=流程示意图
准静态能比=加载平稳度
机械能分配=能量去向比例
像素差值模式=找不同高亮
进程探针不可用=未读到后台程序
系统探针降级=硬件监控异常
违规降模=误切小模型
时钟未校准=双机时间未对齐
常驻督察=常驻质检员
sim_verifier=质检员
预检门禁=运行前安检
准入决策=放行判定
基线 P50=正常中位耗时
并排 2-up=左右并排
瞬切 Blink=来回闪切
叠影 Onion=透明叠图
卷帘 Swipe=拉帘对比
差值 Diff=差异高亮
有损 JPEG 压缩=压缩预览图
P-Core=性能大核
E-Core=能效小核
拓扑槽位=核心分布
Streamable HTTP=实时长连接
Context ✓=支持对话联动
App-Only=仅界面展示
Span Link=跨步关联
0-Token=零消耗
单脑主控=Mac 总控
SSH 隧道=加密连接
JSON-RPC=通信协议
L1 互斥锁=防冲突锁
L1 锁=防冲突锁
M1 指令母版=①开工任务配方
M2 理论与勘误=②事前理论与避坑
M3 脚本与槽位=③代码积木与反馈
M4 监控与探针=④运行判据与先验
M5 永久视觉画廊=⑤永久图件画廊
M6 经验与对照=⑥事后经验与防错
M7 结案归档=⑦终验收归档
M1 指令=①下任务
M2 理论=②查理论
M3 脚本=③写脚本
M4 监控=④看运行
M5 成图=⑤出图件
M6 经验=⑥存经验
M7 收口=⑦终验收
泳道 1=第 1 段
泳道 2=第 2 段
泳道 3=第 3 段
标定达标=误差达标
标定失败=误差超标
暂无标定=暂无误差对比
无标定=无误差数据
督察否决=质检未过
已督察=质检通过
已结案=已完结
吸收旧砖=复用成品
写回回执=入库凭证
降级直连=普通直连
链路降级=连接变慢
物化条目=已存条目
当前沉淀池=已存资料库
资产血缘=步骤关联
资产池=资料分类
实例纪元=启动编号
密钥代次=认证批次
边界准入=安全检查
并发分发=同时派发
首过率=一次通过率
钉选A=固定图A
取消钉选=取消固定
钉选=固定基准
准静态=加载平稳
求解器=计算程序
主代理=AI 主指挥
叙事图=白话步骤图
甘特图=耗时条图
故事流=白话步骤
泳道=并行时间轴
回跳=退回重做
返工=打回重算
标定=调参对标
原语=标准接口
遥测=监控
门禁=检查
核时=核心·小时
纵横比=宽高比
算例=实验
卷帘=拉帘对比
叠影=透明叠图
闪烁=来回切图
FTS5=全文检索
(stale)=(待重算)
W:AUTO-DENY=自动拦截
W:CANDIDATE=候选中
W:COOLDOWN=冷却中
W:PROMOTED=已定稿
W:DEMOTED=已降级
W:DRYRUN=演练
W:RUNNING=运行中
W:Unpaired=未配对
W:Paired=同题配对
W:WATCH=观察中
W:HELD=暂缓
W:ALLOW=放行
W:DENY=拦截
W:PASS=通过
W:FAIL=失败
W:WARN=警告
W:singleflight=去重合并
W:WireGuard=加密直连
W:Tokens=字数消耗
W:Token=字数消耗
W:Stream=输出耗时
W:TTFT=首字等待
W:Span=执行步
W:BM25=全文匹配
W:Mux=复用通道
W:RSI=规范分
W:CFC=一致度
W:SAV=存档
W:DFN=裂隙网`;

const escRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const parsedEntries = PLAIN_GLOSSARY_RAW.split("\n")
  .map((line) => {
    const idx = line.indexOf("=");
    const rawKey = line.slice(0, idx);
    const word = rawKey.startsWith("W:");
    return { key: word ? rawKey.slice(2) : rawKey, rep: line.slice(idx + 1), word };
  })
  .sort((a, b) => b.key.length - a.key.length);

const PLAIN_MAP = new Map<string, string>(parsedEntries.map((e) => [e.key, e.rep]));
const PLAIN_ONE_PASS_RE = new RegExp(
  parsedEntries.map((e) => (e.word ? `\\b${escRe(e.key)}\\b` : escRe(e.key))).join("|"),
  "g",
);

const PLAIN_TAB_LABELS: Record<string, [string, string]> = {
  pulse: ["脉搏", "进度"],
  cases: ["算例", "实验"],
  parity: ["对标", "横评"],
  fts: ["知识库", "词典"],
  links: ["链路", "连线"],
};

const ATTR_SKIP_SELECTOR =
  "script,style,code,pre,.log-box,.lb-path,.case-name,.plot-fn,.mono-raw,.topo-err-box,#toast,#cmd-modal,#help-modal,[data-no-plain]";
const SKIP_SELECTOR = `input,textarea,select,option,${ATTR_SKIP_SELECTOR}`;

const origTextMap = new WeakMap<Text, string>();
const writtenTextMap = new WeakMap<Text, string>();
const origAttrMap = new WeakMap<Element, Record<string, string>>();
const writtenAttrMap = new WeakMap<Element, Record<string, string>>();

let plainEnabled = false;
let observer: MutationObserver | null = null;
let rafId = 0;
const pendingRoots = new Set<Node>();

export function isPlainMode(): boolean {
  return plainEnabled;
}

export function translatePlainString(input: string): string {
  return input ? input.replace(PLAIN_ONE_PASS_RE, (m) => PLAIN_MAP.get(m) ?? m) : input;
}

function shouldSkipElement(el: Element | null): boolean {
  return !el || Boolean(el.closest(SKIP_SELECTOR));
}

function applyNodePlain(node: Text): void {
  const cur = node.nodeValue;
  if (!cur || !cur.trim() || shouldSkipElement(node.parentElement)) return;
  const lastWritten = writtenTextMap.get(node);
  if (!origTextMap.has(node) || (lastWritten !== undefined && cur !== lastWritten)) origTextMap.set(node, cur);
  const next = translatePlainString(origTextMap.get(node) ?? cur);
  writtenTextMap.set(node, next);
  if (next !== cur) node.nodeValue = next;
}

function restoreNodeOrig(node: Text): void {
  const orig = origTextMap.get(node);
  if (orig === undefined) return;
  if (node.nodeValue === writtenTextMap.get(node) && node.nodeValue !== orig) node.nodeValue = orig;
  origTextMap.delete(node);
  writtenTextMap.delete(node);
}

function syncElementAttrs(el: Element, enabled: boolean): void {
  if (el.closest(ATTR_SKIP_SELECTOR)) return;
  for (const attr of ["placeholder", "title"]) {
    const cur = el.getAttribute(attr);
    if (cur === null || !cur.trim()) continue;
    let oMap = origAttrMap.get(el);
    let wMap = writtenAttrMap.get(el);
    if (enabled) {
      if (!oMap) origAttrMap.set(el, (oMap = {}));
      if (!wMap) writtenAttrMap.set(el, (wMap = {}));
      if (!(attr in oMap) || (wMap[attr] !== undefined && cur !== wMap[attr])) oMap[attr] = cur;
      const next = translatePlainString(oMap[attr]);
      wMap[attr] = next;
      if (next !== cur) el.setAttribute(attr, next);
    } else if (oMap && attr in oMap) {
      if (wMap && cur === wMap[attr] && cur !== oMap[attr]) el.setAttribute(attr, oMap[attr]);
      delete oMap[attr];
      if (wMap) delete wMap[attr];
    }
  }
}

function walkAttrs(root: Node, enabled: boolean): void {
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  const el = root as Element;
  if (el.closest(ATTR_SKIP_SELECTOR)) return;
  if (el.hasAttribute("placeholder") || el.hasAttribute("title")) syncElementAttrs(el, enabled);
  el.querySelectorAll("[placeholder],[title]").forEach((c) => syncElementAttrs(c, enabled));
}

function walkTextNodes(root: Node, fn: (n: Text) => void): void {
  if (root.nodeType === Node.TEXT_NODE) {
    fn(root as Text);
    return;
  }
  if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE) return;
  if (root.nodeType === Node.ELEMENT_NODE && shouldSkipElement(root as Element)) return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let cur = walker.nextNode();
  while (cur) {
    fn(cur as Text);
    cur = walker.nextNode();
  }
}

function updateTopTabLabels(enabled: boolean): void {
  document.querySelectorAll<HTMLButtonElement>("#top-tabs .tab-btn").forEach((btn) => {
    const pair = PLAIN_TAB_LABELS[btn.dataset.tab || ""];
    if (!pair) return;
    for (let i = btn.childNodes.length - 1; i >= 0; i--) {
      const n = btn.childNodes[i];
      if (n.nodeType === Node.TEXT_NODE && n.nodeValue?.trim()) {
        n.nodeValue = enabled ? pair[1] : pair[0];
        break;
      }
    }
  });
}

function getObservationTargets(): Array<Element | null> {
  return [
    document.querySelector(".panes-stage"),
    document.getElementById("bluf-text"),
    document.getElementById("error-bar"),
    document.getElementById("attached-bar"),
    document.getElementById("lightbox"),
    document.getElementById("topo-inspector"),
  ];
}

function flushPendingTranslations(): void {
  rafId = 0;
  if (!plainEnabled) {
    pendingRoots.clear();
    return;
  }
  const roots = Array.from(pendingRoots);
  pendingRoots.clear();
  observer?.disconnect();
  try {
    for (const r of roots) {
      if ((r as Node).isConnected) {
        walkTextNodes(r, applyNodePlain);
        walkAttrs(r, true);
      }
    }
  } finally {
    startObserver();
  }
}

function startObserver(): void {
  if (!plainEnabled || typeof MutationObserver === "undefined") return;
  if (!observer) {
    observer = new MutationObserver((records) => {
      if (!plainEnabled) return;
      for (const rec of records) {
        if (rec.type === "characterData") pendingRoots.add(rec.target);
        else if (rec.type === "childList") rec.addedNodes.forEach((n) => pendingRoots.add(n));
      }
      if (pendingRoots.size && !rafId) rafId = requestAnimationFrame(flushPendingTranslations);
    });
  }
  const opts: MutationObserverInit = { childList: true, subtree: true, characterData: true };
  for (const t of getObservationTargets()) if (t) observer.observe(t, opts);
}

export function applyPlainMode(
  enabled: boolean,
  persist = true,
  onAfterLayout?: () => void,
  onBeforeWalk?: () => void,
): void {
  plainEnabled = Boolean(enabled);
  const root = document.documentElement;
  if (plainEnabled) root.dataset.plain = "1";
  else root.removeAttribute("data-plain");

  const btn = document.getElementById("btn-plain");
  if (btn) {
    btn.classList.toggle("active", plainEnabled);
    btn.setAttribute("aria-pressed", String(plainEnabled));
  }

  observer?.disconnect();
  if (rafId) {
    cancelAnimationFrame(rafId);
    rafId = 0;
  }
  pendingRoots.clear();

  onBeforeWalk?.();
  updateTopTabLabels(plainEnabled);
  for (const t of [...getObservationTargets(), document.getElementById("top-tabs")]) {
    if (!t) continue;
    if (t.id !== "top-tabs") walkTextNodes(t, plainEnabled ? applyNodePlain : restoreNodeOrig);
    walkAttrs(t, plainEnabled);
  }
  if (plainEnabled) startObserver();

  if (persist) {
    try {
      localStorage.setItem(PLAIN_STORAGE_KEY, plainEnabled ? "1" : "0");
    } catch {}
  }
  if (onAfterLayout) requestAnimationFrame(onAfterLayout);
}

export function readSavedPlainMode(): boolean {
  try {
    const h = window.location.hash.replace(/^#/, "");
    if (h) {
      const p = new URLSearchParams(h).get("plain");
      if (p === "1") return true;
      if (p === "0") return false;
    }
  } catch {}
  try {
    return localStorage.getItem(PLAIN_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}
