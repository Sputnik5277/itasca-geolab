const STATE_PRIORITY = {
  DEMOTED: 0,
  HELD: 1,
  WATCH: 2,
  PROMOTED: 3,
};

function normalizeCaseToken(raw) {
  return String(raw || "")
    .trim()
    .replace(/^urn:itasca:(?:case|work):/i, "")
    .toLowerCase();
}

function normalizeParentRefs(rawParent) {
  const out = [];
  const list = Array.isArray(rawParent) ? rawParent : [rawParent];
  for (const p of list) {
    if (!p) continue;
    for (const part of String(p).split(",")) {
      const tok = normalizeCaseToken(part);
      if (tok) out.push(tok);
    }
  }
  return out;
}

function isCaseVetoed(caseRef, vetoTokens, parentRefs = []) {
  const tok = normalizeCaseToken(caseRef);
  if (vetoTokens.size === 0) return false;
  if (tok && vetoTokens.has(tok)) return true;
  for (const parentTok of normalizeParentRefs(parentRefs)) {
    if (vetoTokens.has(parentTok)) return true;
  }
  return false;
}

function mapStageTokenToState(rawStage, rawTier = "") {
  const st = String(rawStage || "").trim().toUpperCase();
  const tier = String(rawTier || "").trim().toUpperCase();
  if (st === "DEMOTED" || st === "REJECTED" || st === "REVOKED" || tier === "DEMOTED") return "DEMOTED";
  if (st === "PROMOTED" || st === "SILVER" || st === "GOLD" || st === "VERIFIED" || st === "ACCEPTED" || tier === "SILVER" || tier === "GOLD") return "PROMOTED";
  if (st === "WATCH" || st === "PROVISIONAL" || tier === "WATCH") return "WATCH";
  return "HELD";
}

export function evaluatePromotionGate({
  incidents = [],
  autoRules = [],
  ppcCards = [],
  errataItems = [],
  presetItems = [],
  contrastItems = [],
  clusterAudit = null,
  closeoutVetoes = [],
} = {}) {
  const vetoTokens = new Set(
    (Array.isArray(closeoutVetoes) ? closeoutVetoes : [])
      .map((x) => normalizeCaseToken(x))
      .filter(Boolean),
  );
  const recurringSigs = new Set();
  const unverifiedSigs = new Set();
  for (const it of Array.isArray(clusterAudit?.items) ? clusterAudit.items : []) {
    const v = String(it?.verdict || "").toLowerCase();
    if (v === "recurring" && it?.sig) {
      recurringSigs.add(String(it.sig).trim().toUpperCase());
    } else if (v === "unverified" && it?.sig) {
      unverifiedSigs.add(String(it.sig).trim().toUpperCase());
    }
  }
  const hasExplicitCoverage = Array.isArray(clusterAudit?.recent3_ids) || clusterAudit?.recent_unreadable != null;
  const auditIncomplete = hasExplicitCoverage && (
    (Array.isArray(clusterAudit?.recent3_ids) && clusterAudit.recent3_ids.length < 3) ||
    Number(clusterAudit?.recent_unreadable || 0) > 0
  );

  const items = [];

  // 1. RSI Auto-Rules (aligned with geolab_v2/rsi_promoter.py L349-L375)
  for (const ar of Array.isArray(autoRules) ? autoRules : []) {
    const rid = String(ar?.rule_id || "").trim();
    if (!rid) continue;
    const st = String(ar?.stage || "dryrun").toLowerCase();
    const hits = Number(ar?.submit_hits || 0);
    const evals = Number(ar?.formal_evals || 0);
    const failRatio = Number(ar?.fail_ratio || 0);
    const inCooldown = Boolean(ar?.in_cooldown);
    const sig = String(ar?.cluster_sig || "");

    let state = "HELD";
    let reason = "";
    let gap = "";

    if (inCooldown) {
      state = "DEMOTED";
      reason = "2 次绕过仍通过 closeout，触发逆向熔断降级并冷却 14 天";
      gap = "待冷却期结束并重新累计有效命中";
    } else if (st === "deny") {
      state = "PROMOTED";
      reason = `正式拦截规则生效（hits=${hits}, fail_ratio=${(failRatio * 100).toFixed(0)}%）`;
      gap = "";
    } else if (st === "warn") {
      state = "WATCH";
      reason = `处于预警观察阶段（hits=${hits}, fail_ratio=${(failRatio * 100).toFixed(0)}%）`;
      const gaps = [];
      if (hits < 5) gaps.push(`warn_hits ${hits}/5`);
      if (failRatio < 0.6) gaps.push(`fail_ratio ${(failRatio * 100).toFixed(0)}%<60%`);
      gap = gaps.length ? `距 AUTO-DENY 缺口：${gaps.join(" · ")}` : "待跨 >=2 算例且无近 7 天绕过";
    } else if (st === "held") {
      const srcCases = Array.isArray(ar?.source_cases) ? ar.source_cases : [];
      const distinctSrc = new Set(
        srcCases
          .map((x) => String(x || "").trim())
          .filter((x) => x && !/^(?:test|smoke|cmp[_-]|mock|demo|tmp|debug)/i.test(x)),
      );
      const approvedTarget = String(ar?.approved_target || "").trim().toLowerCase();
      state = "HELD";
      if (approvedTarget === "dryrun" || approvedTarget === "warn") {
        reason = `策略已审批待下轮升格 (${approvedTarget})`;
        gap = `待下轮 RSI 周期执行 0% holdout 验真后升至 ${approvedTarget}`;
      } else {
        reason = `对照蒸馏挂起待晋升 (stage=held, 独立算例 ${distinctSrc.size}/2)`;
        gap = "距 DRYRUN 缺口：需 >=2 独立非测试算例或 rsi_policy.json approved_held 审批";
      }
    } else {
      state = "HELD";
      reason = `灰度试跑阶段（hits=${hits}, formal_evals=${evals}）`;
      const gaps = [];
      if (hits < 3) gaps.push(`hits ${hits}/3`);
      if (evals < 5) gaps.push(`evals ${evals}/5`);
      gap = gaps.length ? `距 WARN 缺口：${gaps.join(" · ")}` : "待 >=2 独立 trace 零误报核验";
    }

    items.push({
      id: rid,
      source: "rsi",
      title: sig ? `${rid} (${sig})` : rid,
      state,
      reason,
      gap,
      case_id: "",
    });
  }

  // 2. PPC Brick Cards (aligned with itasca_geolab/bricks/promoter.py L126-L181 & Bug #10 case_pid)
  for (const pc of Array.isArray(ppcCards) ? ppcCards : []) {
    const cid = String(pc?.card_id || pc?.paper_id || "").trim();
    if (!cid) continue;
    const evStatus = String(pc?.evidence_status || "extracted_unverified").toLowerCase();
    const caseId = String(pc?.case_id || pc?.last_promotion?.case_pid || "").trim();
    const gcTotal = Number(pc?.grade_c_total || 0);
    const gcCal = Number(pc?.grade_c_calibrated || 0);
    const hasUncalC = gcTotal > 0 && gcCal < gcTotal;
    const isVetoed = isCaseVetoed(caseId, vetoTokens, [pc?.parent_case_id, pc?.derived_from, pc?.base_case_id]);

    let state = "HELD";
    let reason = "";
    let gap = "";

    if (isVetoed) {
      state = "DEMOTED";
      reason = `关联算例 ${caseId} 存在 verifier BLOCKING FAIL 否决，降级撤回`;
      gap = "需重跑修复 BLOCKING FAIL 并重新标定";
    } else if (evStatus === "verified_on_case" && !hasUncalC) {
      state = "PROMOTED";
      reason = gcTotal > 0 ? `已完成实算验证且 Grade-C 全标定 (${gcCal}/${gcTotal})` : "已完成实算验证（无待标定 C 级参数）";
      gap = "";
    } else if (evStatus === "single_case_provisional") {
      state = "WATCH";
      reason = "单算例暂定通过 (single_case_provisional)";
      gap = "缺少 holdout 跨算例复核，暂未升格 verified_on_case";
    } else {
      state = "HELD";
      reason = `未通过实算闭环标定（${evStatus}）`;
      gap = hasUncalC ? `Grade-C 尚余 ${gcTotal - gcCal}/${gcTotal} 个参数未标定` : "缺少算例闭环验证";
    }

    items.push({
      id: cid,
      source: "bricks",
      title: String(pc?.title || cid).slice(0, 72),
      state,
      reason,
      gap,
      case_id: caseId,
    });
  }

  // 2b. Literature Errata (ERRATA-*) with explicit evidence_tier
  for (const er of Array.isArray(errataItems) ? errataItems : []) {
    const eid = String(er?.errata_id || er?.id || "").trim();
    if (!eid) continue;
    const caseId = String(er?.case_id || "").trim();
    const evTier = String(er?.evidence_tier || "unknown").trim();
    const sev = String(er?.severity || "").trim();
    const isVetoed = isCaseVetoed(caseId, vetoTokens, [er?.parent_case_id, er?.derived_from, er?.base_case_id]);
    const baseState = mapStageTokenToState(er?.admission_stage, er?.tier);
    const state = isVetoed ? "DEMOTED" : baseState;
    const reason = isVetoed
      ? `关联算例 ${caseId} 触发 BLOCKING FAIL 否决`
      : `勘误证据层级=${evTier}${sev ? ` · ${sev}` : ""}`;
    const gap = state === "PROMOTED" ? "" : state === "WATCH" ? "待跨算例验证后升格正式拦截规则" : "待补充实算对比证据";
    items.push({
      id: eid,
      source: "errata",
      evidence_tier: evTier,
      severity: sev,
      title: String(er?.title || eid).slice(0, 72),
      state,
      reason,
      gap,
      case_id: caseId,
    });
  }

  // 2c. Study Presets (PRESET-*)
  for (const pr of Array.isArray(presetItems) ? presetItems : []) {
    const pid = String(pr?.preset_id || pr?.id || "").trim();
    if (!pid) continue;
    const caseId = String(pr?.source_case_id || pr?.case_id || "").trim();
    const isVetoed = isCaseVetoed(caseId, vetoTokens, [pr?.parent_case_id, pr?.derived_from, pr?.base_case_id]);
    const state = isVetoed ? "DEMOTED" : mapStageTokenToState(pr?.admission_stage, pr?.tier);
    items.push({
      id: pid,
      source: "presets",
      title: String(pr?.title || pr?.study_preset || pid).slice(0, 72),
      state,
      reason: isVetoed ? `来源算例 ${caseId} 被否决` : `研究母版阶段=${pr?.admission_stage || pr?.tier || "HELD"}`,
      gap: state === "PROMOTED" ? "" : "待第 2 个同族算例复用验证",
      case_id: caseId,
    });
  }

  // 2d. Contrastive Distillations (CONTRAST-*)
  for (const ct of Array.isArray(contrastItems) ? contrastItems : []) {
    const ctid = String(ct?.contrast_id || ct?.id || "").trim();
    if (!ctid) continue;
    const caseId = String(ct?.case_id || "").trim();
    const isVetoed = isCaseVetoed(caseId, vetoTokens, [ct?.parent_case_id, ct?.derived_from, ct?.base_case_id]);
    const state = isVetoed ? "DEMOTED" : mapStageTokenToState(ct?.admission_stage, ct?.tier);
    items.push({
      id: ctid,
      source: "contrast",
      title: String(ct?.title || ctid).slice(0, 72),
      state,
      reason: isVetoed ? `关联算例 ${caseId} 被否决` : `对照蒸馏阶段=${ct?.admission_stage || ct?.tier || "HELD"}`,
      gap: state === "PROMOTED" ? "" : "待关联 RSI 规则灰度命中升级",
      case_id: caseId,
    });
  }

  // 3. Evolution Ledger incidents (cross-checked with cluster_audit recurrence & closeout vetoes)
  for (const inc of Array.isArray(incidents) ? incidents.slice(0, 18) : []) {
    const iid = String(inc?.id || "").trim();
    if (!iid) continue;
    const st = String(inc?.status || "UNKNOWN").toUpperCase();
    const trig = String(inc?.trigger || "");
    const trigUp = trig.toUpperCase();
    const sigText = `${trig} ${inc?.signature || ""} ${inc?.rule_id || ""} ${inc?.title || ""} ${inc?.problem || ""}`.toUpperCase();
    const caseId = String(inc?.case_id || "").trim();
    const matchedSig = Array.from(recurringSigs).find((rs) => sigText.includes(rs)) || "";
    const isRecurring = Boolean(matchedSig);
    const isUnverifiedAudit = unverifiedSigs.has(trigUp) || (matchedSig ? unverifiedSigs.has(matchedSig) : false) || auditIncomplete;
    const isVetoed = isCaseVetoed(caseId, vetoTokens, [inc?.parent_case_id, inc?.derived_from, inc?.base_case_id]);

    let state = "HELD";
    let reason = "";
    let gap = "";

    if (isRecurring || (isVetoed && (st === "VERIFIED" || st === "ACCEPTED"))) {
      state = "DEMOTED";
      reason = isRecurring
        ? `错因 ${matchedSig || trig} 在近 3 案日志中再次复发，已核验状态降级`
        : `关联算例 ${caseId} 触发 BLOCKING FAIL 否决`;
      gap = "需升级机械门禁并消除近 3 案复发";
    } else if ((st === "VERIFIED" || st === "ACCEPTED") && isUnverifiedAudit) {
      state = "WATCH";
      const covN = Array.isArray(clusterAudit?.recent3_ids) ? clusterAudit.recent3_ids.length : 0;
      const unrd = Number(clusterAudit?.recent_unreadable || 0);
      reason = `账本状态 ${st}，近 3 案复发审计未完整覆盖（coverage=${covN}/3, unreadable=${unrd}）`;
      gap = "需补齐近 3 案完整日志复发核验后再升格 PROMOTED";
    } else if (st === "VERIFIED" || st === "ACCEPTED") {
      state = "PROMOTED";
      reason = `账本状态 ${st}，近 3 案零复发`;
      gap = "";
    } else if (st === "CANDIDATE" || st === "REVIEWED") {
      state = "WATCH";
      reason = `账本状态 ${st}，等待下轮真算例验证`;
      gap = "待新算例通过后升级 VERIFIED";
    } else {
      state = "HELD";
      reason = `状态 ${st || "UNKNOWN"}，缺少足够闭环证据`;
      gap = "待补充错因定位与修复验证";
    }

    items.push({
      id: iid,
      source: "ledger",
      title: String(inc?.problem || trig || iid).slice(0, 72),
      state,
      reason,
      gap,
      case_id: caseId,
    });
  }

  items.sort((a, b) => (STATE_PRIORITY[a.state] ?? 9) - (STATE_PRIORITY[b.state] ?? 9));

  const counts = { PROMOTED: 0, HELD: 0, WATCH: 0, DEMOTED: 0 };
  for (const it of items) {
    if (counts[it.state] !== undefined) counts[it.state] += 1;
  }

  return {
    counts,
    total: items.length,
    items: items.slice(0, 64),
  };
}
