import {
  buildFatalErrorCardHtml,
  buildStaleBarHtml,
  esc,
  showToast,
  stageBadge,
} from "../shared/dom";
import { IC } from "../shared/icons";
import { attachContext, callCockpitTool } from "../shared/rpc";
import { isParityErrorPass } from "../shared/parity-utils";
import { store } from "../shared/store";
import {
  type ParitySortKey,
  type PromotionGateState,
  getResourceData,
  getResourceError,
  getResourceTsLabel,
  toError,
  toLoading,
  toReady,
} from "../shared/types";

let onOpenCaseCb: ((caseId: string) => void) | null = null;
let onParityUpdatedCb: (() => void) | null = null;
let showAllParityRows = false;
let showAllTrigs = false;
let showAllIncs = false;
let showAllCfcs = false;
let showAllPromoItems = false;
let selectedDiffCaseId = "";
let promoFilterState: "ALL" | PromotionGateState = "ALL";
let expandedAuditSig = "";
let expandedInterceptKey = "";

export function bindParityNavigation(onOpenCase: (caseId: string) => void, onUpdated?: () => void) {
  onOpenCaseCb = onOpenCase;
  if (onUpdated) onParityUpdatedCb = onUpdated;
}

export async function fetchParityEvolution(manual = false) {
  if (store.parityInFlight) {
    if (manual) showToast("对标数据正在刷新中…");
    return;
  }
  store.parityInFlight = true;
  store.parity = toLoading(store.parity);
  if (!getResourceData(store.parity)) renderParityView();
  try {
    const data = await callCockpitTool("cockpit_parity_evolution", {});
    if (data?.ok) {
      store.parity = toReady(data);
    } else {
      const msg = data?.error || "对标矩阵读取失败";
      store.parity = toError(store.parity, msg);
      if (manual) showToast(msg);
    }
  } catch (e: any) {
    const msg = e?.message || "对标探针失败";
    store.parity = toError(store.parity, msg);
    if (manual) showToast(msg);
  } finally {
    store.parityInFlight = false;
    renderParityView();
    onParityUpdatedCb?.();
  }
}

export function renderParityView() {
  const pane = document.getElementById("pane-parity");
  if (!pane) return;
  const d = getResourceData(store.parity);
  const err = getResourceError(store.parity);

  if (!d) {
    if (store.parity.status === "fatal_error") {
      pane.innerHTML = buildFatalErrorCardHtml(store.parity.error, "btn-retry-parity");
      document.getElementById("btn-retry-parity")?.addEventListener("click", () => void fetchParityEvolution(true));
    } else {
      pane.innerHTML = `<div class="bento">
        <div class="card span-12"><div class="skel skel-h"></div><div class="skel skel-chart"></div></div>
        <div class="card span-7"><div class="skel skel-h"></div><div class="skel skel-line"></div></div>
        <div class="card span-5"><div class="skel skel-h"></div><div class="skel skel-line"></div></div>
      </div>`;
    }
    return;
  }

  const rows: any[] = [...(d.matrix || [])];
  const k = store.paritySortKey;
  const dir = store.paritySortAsc ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[k], vb = b[k];
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    if (typeof va === "string" || typeof vb === "string") return String(va).localeCompare(String(vb)) * dir;
    return (Number(va) - Number(vb)) * dir;
  });

  const th = (key: ParitySortKey, label: string, right = true, extraCls = "") => {
    const mark = store.paritySortKey === key ? (store.paritySortAsc ? " ▲" : " ▼") : "";
    const ariaSort = store.paritySortKey === key ? (store.paritySortAsc ? "ascending" : "descending") : "none";
    const cls = [right ? "r" : "", "sort-th", extraCls].filter(Boolean).join(" ");
    return `<th class="${cls}" data-sort="${key}" tabindex="0" role="button" aria-sort="${ariaSort}">${label}${mark}</th>`;
  };

  const trigs: any[] = d.trigger_dist || [];
  const maxTrig = Math.max(1, ...trigs.map((t) => Number(t.count || 0)));
  const incs: any[] = d.recent_incidents || [];
  const cfcs: any[] = d.recent_cfcs || [];
  const staleHtml =
    err && store.parity.status === "stale_error"
      ? buildStaleBarHtml(err, getResourceTsLabel(store.parity), "btn-retry-parity-stale")
      : "";

  const matrixTotal = Math.max(rows.length, Number(d.matrix_total || 0));
  const withErr = rows.filter((r) => r.max_err_pct != null && Number.isFinite(Number(r.max_err_pct)));
  const pass2 = withErr.filter((r) => isParityErrorPass(r)).length;
  const measuredTotal = typeof d.matrix_measured_total === "number" ? d.matrix_measured_total : withErr.length;
  const pass2Total = typeof d.matrix_pass2_total === "number" ? d.matrix_pass2_total : pass2;
  const passRate = measuredTotal > 0 ? `${pass2Total}/${measuredTotal}` : "--";

  const coreRows = rows.filter(
    (r) => r.stage === "running" || r.max_err_pct != null || r.peak_mpa != null || /^v0/i.test(String(r.case_id || "")),
  );
  const effectiveCore = coreRows.length > 0 ? coreRows : rows.slice(0, Math.min(5, rows.length));
  const canToggleFold = effectiveCore.length < rows.length;
  const visibleRows = showAllParityRows || !canToggleFold ? rows : effectiveCore;
  const hiddenCnt = rows.length - visibleRows.length;

  pane.innerHTML = `
    ${staleHtml}
    <div class="parity-kpis">
      <div class="hero-card">
        <span class="hero-lbl">${IC.matrix}已纳管算例</span>
        <span class="hero-val mono">${matrixTotal}</span>
        <span class="hero-sub">${matrixTotal > rows.length ? `展示前 ${rows.length} / 共 ${matrixTotal} 案` : "全仓已纳入"}</span>
      </div>
      <div class="hero-card">
        <span class="hero-lbl">${IC.calib}≤2% 标定达标</span>
        <span class="hero-val mono">${passRate}</span>
        <span class="hero-sub">误差硬门禁</span>
      </div>
      <div class="hero-card">
        <span class="hero-lbl">${IC.cfc}CFC 闭环卡</span>
        <span class="hero-val mono">${d.cfc_total ?? 0}</span>
        <span class="hero-sub">错因记录 ${d.incident_total ?? 0} 条</span>
      </div>
    </div>
    <div class="bento">
      <div class="card span-12">
        <div class="sec-row" style="margin-bottom:7px">
          <span class="sec-title">${IC.matrix}跨算例对标矩阵 (${visibleRows.length}/${rows.length})</span>
          <span class="inline-pills">
            ${store.canContext && rows.length ? `<button type="button" class="btn-action" id="btn-attach-parity">↗ 交给对话分析</button>` : ""}
          </span>
        </div>
        <div class="tbl-scroll">
          <table class="tbl mono">
            <thead>
              <tr>
                ${th("case_id", "算例", false)}
                <th class="col-hide-sm">状态</th>
                ${th("peak_mpa", "峰值 MPa")}
                ${th("e_gpa", "模量 GPa", true, "col-hide-md")}
                ${th("tension_pct", "张拉%", true, "col-hide-md")}
                ${th("max_err_pct", "最大误差")}
                ${th("plots", "图件", true, "col-hide-md")}
                <th class="r col-hide-md">CFC</th>
              </tr>
            </thead>
            <tbody>
              ${visibleRows
                .map((r) => {
                  const isPass = isParityErrorPass(r);
                  const errCls = r.max_err_pct == null ? "muted" : isPass ? "c-ok" : r.max_err_pct <= 5.0 ? "c-warn" : "c-err";
                  const cidStr = String(r.case_id || "");
                  return `<tr class="click-row" data-jump="${esc(cidStr)}" tabindex="0" role="button" aria-label="查看算例 ${esc(cidStr)} 详情" title="点击切至 ${esc(cidStr)} 详情">
                  <td class="parity-case-cell"><span class="truncate" style="display:block">${esc(cidStr)}</span></td>
                  <td class="col-hide-sm">${stageBadge(r.stage)}</td>
                  <td class="r">${r.peak_mpa ?? "-"}</td>
                  <td class="r muted col-hide-md">${r.e_gpa ?? "-"}</td>
                  <td class="r col-hide-md">${r.tension_pct != null ? `${r.tension_pct}%` : "-"}</td>
                  <td class="r ${errCls}">${r.max_err_pct != null ? `${r.max_err_pct}%` : "-"}</td>
                  <td class="r muted col-hide-md">${r.plots}</td>
                  <td class="r col-hide-md">${r.has_cfc ? `<span class="c-ok">✓</span>` : `<span class="muted">-</span>`}</td>
                </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
        ${
          canToggleFold
            ? `<button type="button" class="parity-more-btn" id="btn-parity-fold">${showAllParityRows ? `收起无标定模板（仅看核心 ${effectiveCore.length} 案）▴` : `展开其余 ${hiddenCnt} 案（无标定数值）▾`}</button>`
            : ""
        }
      </div>

      <div class="card span-7">
        <div class="sec-row" style="margin-bottom:7px">
          <span class="sec-title">${IC.radar}聚类与 RSI 门禁核验 (${d.incident_total})</span>
        </div>
        ${(() => {
          const sc = d.status_counts && typeof d.status_counts === "object" ? d.status_counts : null;
          const verN = sc ? Number(sc.VERIFIED || 0) : incs.filter((x) => String(x.status || "").toUpperCase() === "VERIFIED").length;
          const candN = sc ? Number(sc.CANDIDATE || 0) : incs.filter((x) => String(x.status || "").toUpperCase() === "CANDIDATE").length;
          const scopeLbl = sc ? `全量 ${d.incident_total} 条` : `近 ${incs.length} 条样本`;
          const ca = d.cluster_audit && typeof d.cluster_audit === "object" ? d.cluster_audit : null;
          const caItems: any[] = Array.isArray(ca?.items) ? ca.items : [];
          const linterPill = ca?.linter_present && ca?.linter_max_rule
            ? `<span class="pill p-ok" title="实测模拟机 rea151_linter.py 最高规则号">Linter 实装 #1–#${esc(ca.linter_max_rule)}</span>`
            : `<span class="pill p-muted" title="未探测到模拟机 rea151_linter.py">Linter 未探测</span>`;
          const importErrPill = ca?.import_error
            ? `<span class="pill p-err" title="${esc(ca.import_error)}">13 签名导入失败</span>`
            : "";
          const ledgerMissing = d.ledger_exists === false;
          const candPill = ledgerMissing
            ? `<span class="pill p-warn" title="未找到模拟机 evolution_ledger.jsonl，无法确认 CANDIDATE 数量">账本缺失</span>`
            : `<span class="pill ${candN > 0 ? "p-warn" : "p-ok"}">CANDIDATE ${candN}</span>`;
          const rec3Short = Array.isArray(ca?.recent3_ids) && ca.recent3_ids.length
            ? `<span class="pill p-muted" title="最新 3 个真实算例：${esc(ca.recent3_ids.join(", "))}">近3案 ${esc(ca.recent3_ids.map((x: string) => String(x).split("_")[0]).join("/"))}</span>`
            : "";
          const expHtml = ca && ca.exp_total > 0
            ? `<span class="pill ${ca.exp_noise > 0 ? "p-muted" : "p-ok"}" title="自动过滤 contract probe / smoke 测试探针，仅统计真实科研经验">经验净度 ${ca.exp_clean}/${ca.exp_total}（滤探针 ${ca.exp_noise}）</span>`
            : "";
          const caListHtml = caItems.length
            ? `<div class="cluster-audit-list">${caItems
                .map((it) => {
                  const isRec = it.verdict === "recurring";
                  const isUnv = it.verdict === "unverified";
                  const pillCls = isRec ? "p-err" : isUnv ? "p-warn" : "p-ok";
                  const pillTxt = isRec ? "仍在复发" : isUnv ? "近3案未读全" : "近3案归零";
                  const hitList: string[] = Array.isArray(it.hits) ? it.hits : [];
                  const tip = hitList.length ? `${hitList.join(" | ")}\n建议：${it.hint || ""}` : String(it.hint || "");
                  const isOpen = expandedAuditSig === String(it.sig || "");
                  const inlineDetail = isOpen
                    ? `<div class="audit-inline-detail small">
                        <div><strong>修复建议：</strong>${esc(it.hint || "查看近 3 案日志核验")}</div>
                        ${hitList.length ? `<div class="mono muted" style="margin-top:3px">命中：${hitList.map((h) => esc(h)).join(" · ")}</div>` : `<div class="muted" style="margin-top:3px">近 3 案未命中该故障签名 (${esc(pillTxt)})</div>`}
                      </div>`
                    : "";
                  return `<button type="button" class="cluster-audit-row clickable-row${isOpen ? " open" : ""}" data-audit-sig="${esc(it.sig)}" aria-expanded="${isOpen}" title="${esc(tip)}">
                    <span class="mono small truncate"><strong>${esc(it.sig)}</strong></span>
                    <span class="inline-pills">
                      <span class="mono small muted">历史 ${it.hist} → 近3案 ${it.recent3}</span>
                      <span class="pill ${pillCls}">${pillTxt}</span>
                      <span class="muted small">${isOpen ? "▾" : "▸"}</span>
                    </span>
                  </button>${inlineDetail}`;
                })
                .join("")}</div>`
            : "";
          const adm = d.admission_summary && typeof d.admission_summary === "object" ? d.admission_summary : null;
          const admHtml = adm
            ? (() => {
                const topHtml = Array.isArray(adm.top_intercepts) && adm.top_intercepts.length
                  ? `<div class="cluster-audit-list" style="margin-top:5px">${adm.top_intercepts
                      .map((it: any) => {
                        const vd = String(it.verdict || "").toUpperCase();
                        const pCls = vd === "DENY" ? "p-err" : vd === "DRYRUN" ? "p-muted" : "p-warn";
                        const ikey = `${it.rule_id}:${vd}`;
                        const isOpen = expandedInterceptKey === ikey;
                        const detailBox = isOpen
                          ? `<div class="audit-inline-detail small">
                              <div><strong>规则：</strong><span class="mono">${esc(it.rule_id)}</span> · 裁决 <strong>${esc(vd)}</strong>（累计 ${esc(it.count)} 次）</div>
                              ${it.sig ? `<div class="muted" style="margin-top:2px">归因分类：${esc(it.sig)}</div>` : ""}
                            </div>`
                          : "";
                        return `<button type="button" class="cluster-audit-row clickable-row${isOpen ? " open" : ""}" data-intercept-key="${esc(ikey)}" aria-expanded="${isOpen}">
                          <span class="mono small truncate"><strong>${esc(it.rule_id)}</strong>${it.sig ? ` <span class="muted">(${esc(it.sig)})</span>` : ""}</span>
                          <span class="inline-pills">
                            <span class="pill ${pCls}">${esc(vd)} ×${esc(it.count)}</span>
                            <span class="muted small">${isOpen ? "▾" : "▸"}</span>
                          </span>
                        </button>${detailBox}`;
                      })
                      .join("")}</div>`
                  : `<div class="small muted" style="margin-top:4px">${adm.log_exists ? "暂无拦截/灰度命中记录" : "尚无 decision_logs.jsonl（首次 V2 准入后自动生成）"}</div>`;
                const autoList: any[] = Array.isArray(adm.auto_rules) ? adm.auto_rules : [];
                const autoHtml = autoList.length
                  ? `<div class="cluster-audit-list" style="margin-top:5px">${autoList
                      .map((ar) => {
                        const st = String(ar.stage || "dryrun").toLowerCase();
                        const cd = Boolean(ar.in_cooldown);
                        const hits = Number(ar.submit_hits || 0);
                        const srcCases = Array.isArray(ar.source_cases) ? ar.source_cases : [];
                        const appr = String(ar.approved_target || "").trim();
                        const badgeCls = cd ? "p-warn" : st === "deny" ? "p-ok" : st === "warn" ? "p-warn" : "p-muted";
                        const badgeTxt = cd
                          ? "COOLDOWN"
                          : st === "deny"
                            ? "AUTO-DENY ✓"
                            : st === "warn"
                              ? `WARN ${hits}/5`
                              : st === "held"
                                ? (appr ? `策略→${appr}` : `HELD ${srcCases.length}/2`)
                                : `DRYRUN ${hits}/3`;
                        const pct = st === "deny"
                          ? 100
                          : st === "warn"
                            ? Math.min(100, Math.round((hits / 5) * 100))
                            : st === "held"
                              ? Math.min(100, Math.round((srcCases.length / 2) * 100))
                              : Math.min(100, Math.round((hits / 3) * 100));
                        return `<div class="cluster-audit-row" title="Cluster ${esc(ar.cluster_sig || "")} · 正式评估 ${esc(ar.formal_evals || 0)} · 失败关联 ${(Number(ar.fail_ratio || 0) * 100).toFixed(0)}%">
                          <span class="mono small truncate"><strong>${esc(ar.rule_id)}</strong></span>
                          <span class="inline-pills" style="min-width:130px;gap:6px">
                            <div class="bar-track" style="width:52px"><div class="bar-fill-gpu bg-ok" style="transform:scaleX(${(pct / 100).toFixed(3)})"></div></div>
                            <span class="pill ${badgeCls}">${esc(badgeTxt)}</span>
                          </span>
                        </div>`;
                      })
                      .join("")}</div>`
                  : "";
                return `<div style="margin-top:8px;padding-top:7px;border-top:1px dashed var(--bd)">
                  <div class="sec-row" style="margin-bottom:4px">
                    <span class="small muted"><strong>② 准入拦截 Admission</strong>（结构化 decision_logs + Wave 4 自动升格机）</span>
                  </div>
                  <div class="rsi-audit-strip">
                    <span class="pill ${adm.deny_cnt > 0 ? "p-err" : "p-ok"}">拦截 DENY ${adm.deny_cnt || 0}</span>
                    <span class="pill ${adm.warn_cnt > 0 ? "p-warn" : "p-muted"}">预警 WARN ${adm.warn_cnt || 0}</span>
                    <span class="pill p-muted" title="仅灰度预览，绝不计入存量复发">灰度 DRYRUN ${adm.dryrun_cnt || 0}</span>
                    <span class="pill p-ok">放行 ALLOW ${adm.allow_cnt || 0}</span>
                  </div>
                  ${autoHtml}
                  ${topHtml}
                </div>`;
              })()
            : "";
          return `<div class="small muted" style="margin-bottom:4px"><strong>① 存量审计 Audit</strong>（13 签名历史日志复发核验）</div>
          <div class="rsi-audit-strip">
            ${linterPill}
            ${importErrPill}
            <span class="pill p-ok">${scopeLbl} · 已核验 ${verN}</span>
            ${candPill}
            ${rec3Short}
            ${expHtml}
          </div>
          ${caListHtml}
          ${admHtml}`;
        })()}
        ${(() => {
          if (!trigs.length) return "";
          const shownTrigs = showAllTrigs || trigs.length <= 4 ? trigs : trigs.slice(0, 4);
          const hidTrigs = trigs.length - shownTrigs.length;
          return `<div class="trig-bars">${shownTrigs
            .map((t) => {
              const pct = Math.round((Number(t.count || 0) / maxTrig) * 100);
              return `<div class="trig-row">
            <span class="mono small truncate" title="${esc(t.trigger)}">${esc(t.trigger)}</span>
            <div class="bar-track" style="flex:1"><div class="bar-fill-gpu bg-warn" style="transform:scaleX(${(pct / 100).toFixed(3)})"></div></div>
            <span class="mono small muted" style="min-width:22px;text-align:right">${t.count}</span>
          </div>`;
            })
            .join("")}</div>${
            trigs.length > 4
              ? `<button type="button" class="parity-more-btn" id="btn-trigs-fold">${showAllTrigs ? "收起触发器分布（仅看 Top 4）▴" : `展开其余 ${hidTrigs} 项触发器 ▾`}</button>`
              : ""
          }`;
        })()}
        <div class="inc-list" style="margin-top:8px">
          ${(() => {
            if (!incs.length) return `<div class="empty-soft">暂无事故记账</div>`;
            const shownIncs = showAllIncs || incs.length <= 2 ? incs : incs.slice(0, 2);
            const hidIncs = incs.length - shownIncs.length;
            return (
              shownIncs
                .map((inc, idx) => {
                  const st = String(inc.status || "").toUpperCase();
                  const stCls = st === "VERIFIED" || st === "ACCEPTED" ? "c-ok" : st === "CANDIDATE" || st === "REVIEWED" ? "c-warn" : "muted";
                  return `<div class="inc-row">
            <div class="sec-row">
              <span class="mono small truncate"><strong>${esc(inc.case_id || inc.trigger)}</strong> <span class="muted">· ${esc(inc.ts)}</span></span>
              <span class="inline-pills inc-meta-actions">
                ${st ? `<span class="mono small ${stCls}" style="font-weight:600">${esc(st)}</span>` : ""}
                <span class="mono small muted inc-trig-txt" title="${esc(inc.trigger)}">${esc(inc.trigger)}</span>
                ${store.canContext ? `<button type="button" class="btn-ghost-xs" data-inc="${idx}">↗ 复盘</button>` : ""}
              </span>
            </div>
            <div class="small muted truncate" title="${esc(inc.problem)}">${esc(inc.problem)}</div>
          </div>`;
                })
                .join("") +
              (incs.length > 2
                ? `<button type="button" class="parity-more-btn" id="btn-incs-fold">${showAllIncs ? "收起事故记账（仅看最新 2 条）▴" : `展开其余 ${hidIncs} 条事故记账 ▾`}</button>`
                : "")
            );
          })()}
        </div>
      </div>

      <div class="card span-5">
        <div class="sec-row" style="margin-bottom:7px">
          <span class="sec-title">${IC.cfc}闭环反馈卡 (CFC)</span>
          <span class="pill p-ok">共 ${d.cfc_total} 张已入库</span>
        </div>
        <div class="inc-list">
          ${(() => {
            if (!cfcs.length) return `<div class="empty-soft">暂无 CFC 反馈卡</div>`;
            const shownCfcs = showAllCfcs || cfcs.length <= 3 ? cfcs : cfcs.slice(0, 3);
            const hidCfcs = cfcs.length - shownCfcs.length;
            return (
              shownCfcs
                .map(
                  (c) => `<div class="inc-row cfc-row">
            <div class="sec-row">
              <span class="mono small truncate" style="font-weight:600">${esc(c.id)}</span>
              <span class="mono small muted">${esc(c.updated)}</span>
            </div>
            <div class="small muted truncate" title="${esc(c.title)}">${esc(c.title)}</div>
          </div>`,
                )
                .join("") +
              (cfcs.length > 3
                ? `<button type="button" class="parity-more-btn" id="btn-cfcs-fold">${showAllCfcs ? "收起 CFC 列表（仅看最新 3 张）▴" : `展开其余 ${hidCfcs} 张 CFC ▾`}</button>`
                : "")
            );
          })()}
        </div>
      </div>

      ${(() => {
        const pg = d.promotion_gate;
        if (!pg || !Array.isArray(pg.items)) return "";
        const cnts = pg.counts || { PROMOTED: 0, HELD: 0, WATCH: 0, DEMOTED: 0 };
        const shownPg = promoFilterState === "ALL" ? pg.items : pg.items.filter((it: any) => it.state === promoFilterState);
        const stateCls = (s: string) => (s === "PROMOTED" ? "p-ok" : s === "DEMOTED" ? "p-err" : s === "WATCH" ? "p-warn" : "p-muted");
        const stateZh = (s: string) => (s === "PROMOTED" ? "PROMOTED 已升格" : s === "DEMOTED" ? "DEMOTED 降级" : s === "WATCH" ? "WATCH 待观察" : "HELD 未升格");
        const filterBtns = (["ALL", "DEMOTED", "HELD", "WATCH", "PROMOTED"] as const)
          .map((st) => {
            const lbl = st === "ALL" ? `全部 ${pg.total || pg.items.length}` : `${st} ${cnts[st] ?? 0}`;
            return `<button type="button" class="v2-filter-btn${promoFilterState === st ? " active" : ""}" data-promo-filter="${st}">${esc(lbl)}</button>`;
          })
          .join("");
        const shownPromoRows = showAllPromoItems || shownPg.length <= 12 ? shownPg : shownPg.slice(0, 12);
        const hidPromo = shownPg.length - shownPromoRows.length;
        return `<div class="card span-12" id="parity-promo-card">
          <div class="sec-row" style="margin-bottom:7px">
            <span class="sec-title">统一晋升门禁四态</span>
            <span class="inline-pills">${filterBtns}</span>
          </div>
          <div class="promo-grid">
            ${shownPromoRows.map((it: any) => `<div class="promo-row">
              <div class="sec-row">
                <span class="mono small truncate"><strong>${esc(it.id)}</strong> <span class="pill p-muted">${esc(it.source)}</span>${it.evidence_tier ? ` <span class="pill p-muted" title="证据层级">${esc(it.evidence_tier)}</span>` : ""}</span>
                <span class="pill ${stateCls(it.state)}">${esc(stateZh(it.state))}</span>
              </div>
              <div class="small muted truncate" title="${esc(it.title)}">${esc(it.title)}</div>
              <div class="small ${it.state === "DEMOTED" ? "c-err" : it.state === "WATCH" ? "c-warn" : "muted"}">${esc(it.reason)}${it.gap ? ` · 缺口：${esc(it.gap)}` : ""}</div>
            </div>`).join("") || `<div class="empty-soft">当前筛选态暂无条目</div>`}
          </div>
          ${shownPg.length > 12 ? `<button type="button" class="parity-more-btn" id="btn-promo-fold" style="margin-top:6px">${showAllPromoItems ? "收起门禁条目（仅看前 12 项）▴" : `展开其余 ${hidPromo} 项门禁条目 ▾`}</button>` : ""}
        </div>`;
      })()}

      ${(() => {
        const ps = d.provenance_summary;
        if (!ps) return "";
        const diffs: any[] = Array.isArray(ps.case_diffs) && ps.case_diffs.length ? ps.case_diffs : (ps.latest_diff ? [ps.latest_diff] : []);
        const diff = (selectedDiffCaseId && diffs.find((x) => x.case_id === selectedDiffCaseId)) || diffs[0] || null;
        const diffSwitchHtml = diffs.length > 1
          ? `<div class="inline-pills" style="margin-bottom:6px;flex-wrap:wrap">${diffs.map((cd) => `<button type="button" class="v2-filter-btn${cd.case_id === diff?.case_id ? " active" : ""}" data-diff-case="${esc(cd.case_id)}">${esc(cd.case_id.split("_")[0])}${cd.baseline_only ? "·基线" : "·N/N-1"}</button>`).join("")}</div>`
          : "";
        const fmtDelta = (v: number | null, unit = "", invertGood = false) => {
          if (v == null || !Number.isFinite(v)) return "";
          const sign = v > 0 ? "+" : "";
          const cls = v === 0 ? "muted" : (invertGood ? v < 0 : v > 0) ? "c-ok" : "c-warn";
          return ` <span class="${cls}">(${sign}${v}${unit})</span>`;
        };
        const diffHtml = diff
          ? `${diffSwitchHtml}<div class="diff-split">
              <div class="diff-col">
                <div class="small" style="font-weight:600;margin-bottom:4px">可比流程效率指标 (${esc(diff.case_id)} · ${diff.baseline_only ? "第1轮基线" : `${esc(diff.run_prev)} → ${esc(diff.run_n)}`})</div>
                <div class="mono small">首过率：<strong>${diff.efficiency.first_pass_rate != null ? `${Math.round(diff.efficiency.first_pass_rate * 100)}%` : "--"}</strong>${fmtDelta(diff.efficiency.first_pass_delta != null ? Math.round(diff.efficiency.first_pass_delta * 100) : null, "%")}</div>
                <div class="mono small">返工次数：<strong>${diff.efficiency.rework_count}</strong>${fmtDelta(diff.efficiency.rework_delta, "", true)}</div>
                <div class="mono small">有效求解占比：<strong>${diff.efficiency.effective_solve_pct != null ? `${diff.efficiency.effective_solve_pct}%` : "--"}</strong>${fmtDelta(diff.efficiency.effective_solve_delta, "%")}</div>
                <div class="mono small">Interval Union 墙钟：<strong>${diff.efficiency.wall_union_s ?? "--"}s</strong></div>
                <div class="mono small">单轮 TTFT / Token：<strong>${diff.efficiency.avg_ttft_s ?? "--"}s / ${diff.efficiency.avg_tokens_per_turn ?? "--"}</strong></div>
              </div>
              <div class="diff-col">
                <div class="small" style="font-weight:600;margin-bottom:4px">算例规模指标（独立拆列防混淆）</div>
                <div class="mono small">复杂度档位：<strong>${esc(diff.scale.complexity)}</strong></div>
                <div class="mono small">颗粒/单元量：<strong>${Number(diff.scale.particles_or_zones || 0).toLocaleString()}</strong>${fmtDelta(diff.scale.particles_delta)}</div>
                <div class="mono small">求解秒数：<strong>${diff.scale.solve_sec ?? "--"}s</strong>${fmtDelta(diff.scale.solve_sec_delta, "s")}</div>
                <div class="mono small">线程 / 工况组：<strong>${diff.scale.threads ?? "--"}t / ${diff.scale.groups_count}组</strong></div>
                <div class="small c-warn" style="margin-top:3px">${esc(diff.scale.comparable_scale_note || "")}</div>
              </div>
            </div>`
          : `<div class="empty-soft">Mac 账本已就绪，首次打开任一算例详情后自动落盘 Run 基线。</div>`;

        const stratRows: any[] = Array.isArray(ps.stratified_matrix) ? ps.stratified_matrix : [];
        const stratHtml = stratRows.length
          ? `<div class="tbl-scroll" style="margin-top:8px"><table class="tbl mono">
              <thead><tr><th>模块</th><th class="col-hide-sm">档位</th><th>模型 · Effort</th><th class="r">配对定性</th><th class="r col-hide-sm">样本</th><th class="r col-hide-md">TTFT/总</th><th class="r">首过%</th></tr></thead>
              <tbody>${stratRows.slice(0, 10).map((r) => {
                const isPaired = r.pairing === "Paired";
                return `<tr>
                  <td>${esc(r.module)}</td>
                  <td class="col-hide-sm">${esc(r.complexity)}</td>
                  <td>${esc(r.model)} (${esc(r.effort || "-")})</td>
                  <td class="r"><span class="pill ${isPaired ? "p-ok" : "p-warn"}" title="${esc(r.confound_warning || "同算例同复杂度配对")}">${isPaired ? "Paired" : "Unpaired (难度混淆)"}</span></td>
                  <td class="r col-hide-sm">${esc(r.samples)}</td>
                  <td class="r col-hide-md">${r.avg_ttft_s ?? "-"} / ${r.avg_llm_total_s ?? "-"}s</td>
                  <td class="r">${r.first_pass_rate != null ? `${Math.round(r.first_pass_rate * 100)}%` : "-"}</td>
                </tr>`;
              }).join("")}</tbody>
            </table></div>`
          : `<div class="small muted" style="margin-top:6px">暂未累积 (模块 × 复杂度 × 模型 × Effort) 分层样本（打开算例后自动按 run_id 累积）</div>`;

        return `<div class="card span-12" id="parity-prov-card">
          <div class="sec-row" style="margin-bottom:7px">
            <span class="sec-title">Run Provenance 跨轮次量化与分层评测</span>
            <span class="inline-pills">
              <span class="pill p-muted">已持久化 ${ps.total_runs || 0} Runs · ${ps.total_cases || 0} 案</span>
              <span class="pill ${ps.paired_count > 0 ? "p-ok" : "p-warn"}">Paired ${ps.paired_count || 0} · Unpaired ${ps.unpaired_count || 0}</span>
            </span>
          </div>
          ${diffHtml}
          ${stratHtml}
        </div>`;
      })()}
    </div>
  `;

  const rerenderPreservingFocus = (focusSelector?: string) => {
    const prevScroll = pane.scrollTop;
    renderParityView();
    pane.scrollTop = prevScroll;
    if (focusSelector) {
      pane.querySelector<HTMLElement>(focusSelector)?.focus({ preventScroll: true });
    }
  };

  document.getElementById("btn-retry-parity-stale")?.addEventListener("click", () => void fetchParityEvolution(true));
  document.getElementById("btn-parity-fold")?.addEventListener("click", () => {
    showAllParityRows = !showAllParityRows;
    rerenderPreservingFocus("#btn-parity-fold");
  });
  document.getElementById("btn-trigs-fold")?.addEventListener("click", () => {
    showAllTrigs = !showAllTrigs;
    rerenderPreservingFocus("#btn-trigs-fold");
  });
  document.getElementById("btn-incs-fold")?.addEventListener("click", () => {
    showAllIncs = !showAllIncs;
    rerenderPreservingFocus("#btn-incs-fold");
  });
  document.getElementById("btn-cfcs-fold")?.addEventListener("click", () => {
    showAllCfcs = !showAllCfcs;
    rerenderPreservingFocus("#btn-cfcs-fold");
  });
  document.getElementById("btn-promo-fold")?.addEventListener("click", () => {
    showAllPromoItems = !showAllPromoItems;
    rerenderPreservingFocus("#btn-promo-fold");
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-promo-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const st = String(btn.dataset.promoFilter || "ALL");
      promoFilterState = st === "PROMOTED" || st === "HELD" || st === "WATCH" || st === "DEMOTED" ? st : "ALL";
      rerenderPreservingFocus(`[data-promo-filter="${CSS.escape(promoFilterState)}"]`);
    });
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-diff-case]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cid = String(btn.dataset.diffCase || "");
      selectedDiffCaseId = cid;
      rerenderPreservingFocus(`[data-diff-case="${CSS.escape(cid)}"]`);
    });
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-audit-sig]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sig = String(btn.dataset.auditSig || "");
      expandedAuditSig = expandedAuditSig === sig ? "" : sig;
      rerenderPreservingFocus(`[data-audit-sig="${CSS.escape(sig)}"]`);
    });
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-intercept-key]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ikey = String(btn.dataset.interceptKey || "");
      expandedInterceptKey = expandedInterceptKey === ikey ? "" : ikey;
      rerenderPreservingFocus(`[data-intercept-key="${CSS.escape(ikey)}"]`);
    });
  });
  pane.querySelectorAll<HTMLElement>(".sort-th").forEach((el) => {
    const triggerSort = () => {
      const sk = el.dataset.sort as ParitySortKey;
      if (store.paritySortKey === sk) store.paritySortAsc = !store.paritySortAsc;
      else {
        store.paritySortKey = sk;
        store.paritySortAsc = sk === "case_id" || sk === "max_err_pct";
      }
      rerenderPreservingFocus(`.sort-th[data-sort="${CSS.escape(sk)}"]`);
    };
    el.addEventListener("click", triggerSort);
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        triggerSort();
      }
    });
  });
  pane.querySelectorAll<HTMLElement>(".click-row").forEach((tr) => {
    const triggerJump = () => {
      const cid = tr.dataset.jump || "";
      if (cid) onOpenCaseCb?.(cid);
    };
    tr.addEventListener("click", triggerJump);
    tr.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        triggerJump();
      }
    });
  });
  document.getElementById("btn-attach-parity")?.addEventListener("click", () => {
    const mdRows = rows
      .map(
        (r) =>
          `| ${r.case_id} | ${r.stage} | ${r.peak_mpa ?? "-"} | ${r.e_gpa ?? "-"} | ${r.tension_pct ?? "-"}% | ${r.max_err_pct ?? "-"}% | ${r.plots} |`,
      )
      .join("\n");
    void attachContext(
      `[Itasca 跨算例横向对标矩阵]\n| 算例 | 状态 | 峰值MPa | 模量GPa | 张拉% | 最大误差% | 图件 |\n|---|---|---:|---:|---:|---:|---:|\n${mdRows}`,
      `跨算例对标表 (${rows.length} 案)`,
    );
  });
  pane.querySelectorAll<HTMLButtonElement>("[data-inc]").forEach((b) => {
    b.addEventListener("click", () => {
      const inc = incs[Number(b.dataset.inc)];
      if (!inc) return;
      void attachContext(
        `[Itasca 自进化错因复盘]\n算例: ${inc.case_id}\n触发类型: ${inc.trigger} (${inc.ts})\n问题: ${inc.problem}`,
        inc.case_id || inc.trigger,
      );
    });
  });
}

export function onParityTabActivated() {
  if (!getResourceData(store.parity)) {
    renderParityView();
    void fetchParityEvolution(false);
  }
}
