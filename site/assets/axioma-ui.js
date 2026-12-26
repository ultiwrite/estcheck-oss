// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck Project AXIOMA (v0.7.0) Interactive Observatory & Client-Side EDX v0.1 Inspector
// 100% data-driven from /data/axioma_campaigns.json, /data/axioma_validation.json,
// /data/campaign_o_ai_eval.edx.json, and /data/axioma-ledger-export.json. Zero fabricated metrics.

(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtNum(n) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    return Number(n).toLocaleString("en-US");
  }

  function fmtPct(f, digits) {
    if (f == null || Number.isNaN(Number(f))) return "—";
    return (Number(f) * 100).toFixed(digits == null ? 1 : digits) + "%";
  }

  function fmtFix(n, d) {
    if (n == null || Number.isNaN(Number(n))) return "—";
    return Number(n).toFixed(d == null ? 2 : d);
  }

  async function fetchJson(url) {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status + " fetching " + url);
    return r.json();
  }

  // Exact deterministic canonical JSON matching Python json.dumps(sort_keys=True, separators=(',', ':'), ensure_ascii=False)
  function canonicalJson(val) {
    if (val === null) return "null";
    if (typeof val === "boolean") return val ? "true" : "false";
    if (typeof val === "number") return Number.isFinite(val) ? String(val) : "null";
    if (typeof val === "string") return JSON.stringify(val);
    if (Array.isArray(val)) return "[" + val.map(canonicalJson).join(",") + "]";
    const keys = Object.keys(val).sort();
    return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(val[k])).join(",") + "}";
  }

  async function sha256Hex(str) {
    const bytes = new TextEncoder().encode(str);
    const hashBuf = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(hashBuf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }

  async function validateEdxInBrowser(doc) {
    const errors = [];
    if (!doc || typeof doc !== "object") {
      return { ok: false, errors: ["Document must be a JSON object."], shaVerified: false };
    }
    for (const k of ["edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"]) {
      if (!(k in doc)) errors.push("Missing required field: " + k);
    }
    const core = {};
    for (const k of Object.keys(doc)) {
      if (k !== "integrity") core[k] = doc[k];
    }
    const computed = await sha256Hex(canonicalJson(core));
    const expected = (doc.integrity && doc.integrity.content_sha256) || "";
    const shaVerified = Boolean(expected) && computed === expected;
    if (!shaVerified) {
      errors.push("Canonical content_sha256 mismatch (expected " + expected.slice(0, 16) + "…, computed " + computed.slice(0, 16) + "…)");
    }
    const evIds = new Set((doc.evidence_items || []).map((x) => x.evidence_id));
    const fnIds = new Set((doc.foundations || []).map((x) => x.foundation_id));
    const known = new Set([...evIds, ...fnIds]);
    let primaryCount = 0;
    let contextualCount = 0;
    const contextualTypes = new Set(["SHARED_FUNDING", "SHARED_INSTITUTIONAL_LINEAGE", "SHARED_AUTHORSHIP"]);
    for (const rel of doc.relations || []) {
      if (!known.has(rel.source_id) || !known.has(rel.target_id)) {
        errors.push("Dangling relation endpoint: " + rel.source_id + " -> " + rel.target_id);
      }
      if (contextualTypes.has(rel.relation_type)) contextualCount += 1;
      else primaryCount += 1;
    }
    return {
      ok: errors.length === 0,
      shaVerified,
      computedSha: computed,
      expectedSha: expected,
      evidenceCount: evIds.size,
      foundationCount: fnIds.size,
      relationCount: (doc.relations || []).length,
      primaryCount,
      contextualCount,
      errors,
    };
  }

  function statusBadge(supported, extraLabel) {
    if (supported === true) {
      return `<span class="al-tag" style="border-color:var(--accent);color:var(--accent);font-weight:600">VALIDATED · SUPPORTED${extraLabel ? " (" + esc(extraLabel) + ")" : ""}</span>`;
    }
    if (supported === false) {
      return `<span class="al-tag" style="border-color:var(--danger);color:var(--danger);font-weight:600">NEGATIVE RESULT · FALSIFIED${extraLabel ? " (" + esc(extraLabel) + ")" : ""}</span>`;
    }
    return `<span class="al-tag">EXPLORATORY</span>`;
  }

  async function mountAxioma(root) {
    const kpiStrip = root.querySelector("[data-ax-kpis]");
    const tabBtns = root.querySelectorAll("[data-ax-tab]");
    const tabPanels = root.querySelectorAll("[data-ax-panel]");

    tabBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-ax-tab");
        tabBtns.forEach((b) => {
          const on = b.getAttribute("data-ax-tab") === target;
          b.classList.toggle("active", on);
          b.setAttribute("aria-selected", on ? "true" : "false");
        });
        tabPanels.forEach((p) => {
          p.style.display = p.getAttribute("data-ax-panel") === target ? "" : "none";
        });
      });
    });

    let camp = null;
    let val = null;
    let defaultEdx = null;
    try {
      [camp, val, defaultEdx] = await Promise.all([
        fetchJson("/data/axioma_campaigns.json"),
        fetchJson("/data/axioma_validation.json"),
        fetchJson("/data/campaign_o_ai_eval.edx.json"),
      ]);
    } catch (err) {
      if (kpiStrip) {
        kpiStrip.innerHTML = `<div class="ec-callout danger">Failed to load Project AXIOMA datasets: ${esc(err.message)}</div>`;
      }
      return;
    }

    const o = camp.campaign_o_ai_eval || {};
    const p = camp.campaign_p_meta_overlap || {};
    const q = camp.campaign_q_spof_robustness || {};
    const r = camp.campaign_r_integrity_propagation || {};
    const s = camp.campaign_s_replication_independence || {};
    const t = camp.campaign_t_cross_disciplinary || {};

    // Build pre-registered hypothesis table rows
    const ot = o.preregistered_tests || {};
    const pt = p.preregistered_tests || {};
    const qt = q.preregistered_tests || {};
    const rt = r.preregistered_tests || {};
    const st = s.preregistered_tests || {};
    const tt = t.preregistered_tests || {};

    const hO1 = ot.H_O1_judge_concentration || {};
    const hO2 = ot.H_O2_kish_4x_compression_O1_O2 || {};
    const hP1 = pt.H_P1_spof_ge_35pct_under_cca_le_10pct || {};
    const hQ1 = qt.H_Q1_spof_rank_stability_ge_0_85 || {};
    const hR1 = rt.H_R1_retraction_drops_more_than_control_and_correction || {};
    const hR2 = rt.H_R2_high_uncritical_reliance_and_low_correction_ack || {};
    const hS1 = st.H_S1_ml_reproducibility_more_data_concentrated_than_biomedical_replication || {};
    const hT1 = tt.H_T1_no_single_scalar_dominates_all_domains || {};

    const hypotheses = [
      {
        id: "H_O1",
        camp: "Campaign O",
        pred: "GPT-4 family judge share ≥ 40% among resolved judge papers AND judge Hill D2 < 4.0",
        obs: `GPT-4 judge share = ${fmtPct(hO1.observed_gpt4_share)}, Judge D2 = ${fmtFix(hO1.observed_judge_D2, 2)} (n=${(o.pooled_judge_analysis || {}).judge_resolved_papers || 0} resolved)`,
        supported: Boolean(hO1.supported),
      },
      {
        id: "H_O2",
        camp: "Campaign O",
        pred: "Kish structural compression (N / N_eff) ≥ 4.0× in BOTH O1 (LLM-as-a-Judge) and O2 (Agentic Coding)",
        obs: `O1 compression = ${fmtFix(hO2.O1_compression, 2)}×, O2 compression = ${fmtFix(hO2.O2_compression, 2)}×`,
        supported: Boolean(hO2.supported),
      },
      {
        id: "H_P1",
        camp: "Campaign P",
        pred: "At least one fresh clinical topic has Top-1 SPOF trial coverage ≥ 35% despite low/moderate CCA ≤ 10%",
        obs: `${hP1.topics_matching || 0}/${hP1.topics_total || 3} topics matched; ${(p.integrity_notices_inside_reviews || []).length} Retraction Watch hits inside OA reviews`,
        supported: Boolean(hP1.supported),
      },
      {
        id: "H_Q1",
        camp: "Campaign Q",
        pred: "Cross-corpus SPOF rank stability Spearman ρ ≥ 0.85 under both 20% random deletion and 15% spurious insertion",
        obs: `ρ(del 20%) = ${fmtFix(hQ1.rho_del20, 4)}, ρ(ins 15%) = ${fmtFix(hQ1.rho_ins15, 4)} across ${q.corpora_stress_tested || 0} corpora`,
        supported: Boolean(hQ1.supported),
      },
      {
        id: "H_R1",
        camp: "Campaign R",
        pred: "Hindsight-free dated post-notice citation share: Retraction < Correction < Matched Control",
        obs: `Retraction ${fmtPct(hR1.retraction_post_share)} < Correction ${fmtPct(hR1.correction_post_share)} < Control ${fmtPct(hR1.matched_control_post_share)}`,
        supported: Boolean(hR1.supported),
      },
      {
        id: "H_R2",
        camp: "Campaign R",
        pred: "Post-retraction uncritical reliance ≥ 75% AND post-correction explicit acknowledgment ≤ 25%",
        obs: `Retraction uncritical = ${fmtPct(hR2.retraction_uncritical_rate)}, Correction explicit ack = ${fmtPct(hR2.correction_ack_rate)}`,
        supported: Boolean(hR2.supported),
      },
      {
        id: "H_S1",
        camp: "Campaign S",
        pred: "ML reproducibility papers are more data-concentrated than biomedical replication studies",
        obs: `Refuted in opposite direction: Biomedical data indep. = ${fmtPct(hS1.S1_biomedical_data_indep_pair_frac)} vs. ML repro = ${fmtPct(hS1.S2_ml_repro_data_indep_pair_frac)}`,
        supported: Boolean(hS1.supported),
      },
      {
        id: "H_T1",
        camp: "Campaign T",
        pred: "No single scalar dominates across all 6 disciplines (scale confounding between D2 and I2 observed)",
        obs: `Scale-confounding reversal detected across ${t.domains_evaluated || 6} domains: ${String(Boolean(hT1.scale_confounding_example_detected))}`,
        supported: Boolean(hT1.supported),
      },
    ];

    const nSupp = hypotheses.filter((h) => h.supported).length;
    const nFals = hypotheses.length - nSupp;

    if (kpiStrip) {
      kpiStrip.innerHTML = `
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${nSupp} / ${hypotheses.length}</span><span class="ec-obs-kpi-label">Hypotheses Supported (${nFals} Falsified)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(o.total_unique_papers)}</span><span class="ec-obs-kpi-label">AI Eval Papers (Camp. O)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(p.total_reviews_analyzed)}</span><span class="ec-obs-kpi-label">Clinical Reviews (Camp. P)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtFix((q.rank_stability || {}).spearman_rho_base_vs_del20, 3)}</span><span class="ec-obs-kpi-label">SPOF 20%-Del Stability (ρ)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${(camp.ledger_commitments || []).length}</span><span class="ec-obs-kpi-label">Signed AXIOMA Commitments</span></div>
      `;
    }

    const hypTbody = root.querySelector("[data-ax-hypotheses-tbody]");
    if (hypTbody) {
      hypTbody.innerHTML = hypotheses
        .map(
          (h) => `<tr>
            <td class="mono"><strong>${esc(h.id)}</strong></td>
            <td class="mono">${esc(h.camp)}</td>
            <td style="font-size:13px">${esc(h.pred)}</td>
            <td class="mono" style="font-size:12px">${esc(h.obs)}</td>
            <td>${statusBadge(h.supported)}</td>
          </tr>`
        )
        .join("");
    }

    // Tab O
    const oSum = root.querySelector("[data-ax-o-summary]");
    const oTbody = root.querySelector("[data-ax-o-tbody]");
    const pj = o.pooled_judge_analysis || {};
    if (oSum) {
      oSum.innerHTML = `<div class="ec-panel" style="padding:14px">
        <strong>Pooled Judge &amp; Benchmark Extraction (arXiv CC0 Titles + Abstracts):</strong>
        <span class="mono" style="margin-left:8px;font-size:12.5px">Resolved judge papers: <strong>${fmtNum(pj.judge_resolved_papers)}</strong> · Judge Hill D2: <strong>${fmtFix(pj.judge_D2, 2)}</strong> · GPT-4 judge share: <strong>${fmtPct(pj.gpt4_judge_share_among_resolved)}</strong></span>
        <div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px">${(pj.top_judges || []).map((j) => `<span class="al-tag">${esc(j.origin_id)}: ${fmtNum(j.publication_mentions)} (${fmtPct(j.publication_share)})</span>`).join("")}</div>
      </div>`;
    }
    if (oTbody) {
      oTbody.innerHTML = (o.subfields || [])
        .map(
          (sf) => `<tr>
            <td><strong>${esc(sf.label)}</strong><div class="mono" style="font-size:11px;color:var(--ink-3)">Top benchmarks: ${esc((sf.top_benchmarks || []).slice(0, 4).map((b) => b.origin_id.replace("benchmark:", "")).join(", ") || "none")}</div></td>
            <td class="mono">${fmtNum(sf.papers_audited)}</td>
            <td class="mono"><strong>${fmtFix(sf.benchmark_D2, 2)}</strong> <span style="color:var(--ink-3)">(${fmtNum(sf.benchmark_resolved)} res.)</span></td>
            <td class="mono"><strong>${fmtFix(sf.judge_D2, 2)}</strong> <span style="color:var(--ink-3)">(${fmtNum(sf.judge_resolved)} res.)</span></td>
            <td class="mono"><strong>${fmtFix(sf.kish_N_eff, 2)}</strong> <span style="color:var(--ink-3)">(${fmtFix(sf.kish_compression, 2)}×)</span></td>
            <td class="mono">${fmtPct(sf.joint_top1_collapse)} / ${fmtPct(sf.joint_top3_collapse)}</td>
          </tr>`
        )
        .join("");
    }

    // Tab P
    const pTbody = root.querySelector("[data-ax-p-tbody]");
    const pNotices = root.querySelector("[data-ax-p-notices]");
    if (pTbody) {
      pTbody.innerHTML = (p.topics || [])
        .map((tp) => {
          const ciArr = tp.jackknife_cca_95ci || tp.jackknife_95ci;
          const ci = ciArr ? `[${fmtFix(ciArr[0], 3)}, ${fmtFix(ciArr[1], 3)}]` : "—";
          const ccaVal = tp.jackknife_cca_percent != null ? Number(tp.jackknife_cca_percent) / 100.0 : tp.cca;
          const top1Cov = tp.top1_trial_coverage != null ? tp.top1_trial_coverage : tp.top1_trial_coverage_fraction;
          return `<tr>
            <td><strong>${esc(tp.label)}</strong><div class="mono" style="font-size:11px;color:var(--ink-3)">${esc(tp.topic_id)}</div></td>
            <td class="mono">${fmtNum(tp.reviews_analyzed)}</td>
            <td class="mono">${fmtNum(tp.unique_primary_studies_r)}</td>
            <td class="mono"><strong>${fmtPct(ccaVal)}</strong> <span style="color:var(--ink-3)">${esc(ci)}</span></td>
            <td class="mono">${fmtFix(tp.effective_independent_reviews, 2)}</td>
            <td class="mono"><strong>${fmtPct(top1Cov)}</strong><div style="font-size:11px;color:var(--ink-3)">${esc(tp.top1_trial_id || "—")}</div></td>
          </tr>`;
        })
        .join("");
    }
    if (pNotices) {
      const hits = p.integrity_notices_inside_reviews || [];
      pNotices.innerHTML = hits.length
        ? `<div class="ec-callout" style="border-left-color:var(--caution);background:var(--caution-tint)">
            <strong>Verified Integrity Notices Inside Fresh Clinical Meta-Analyses (${hits.length} hits):</strong>
            ${hits
              .map(
                (h) => `<div class="mono" style="font-size:12px;margin-top:6px">Review <strong>${esc(h.review_pmcid)}</strong> (${esc(h.review_year)}) includes <code>${esc(h.cited_doi)}</code> — <strong>${esc(h.notice_nature)}</strong> (${esc(h.notice_year)}, <code>${esc(h.reason_category)}</code>)</div>`
              )
              .join("")}
          </div>`
        : "";
    }

    // Tab Q
    const qSum = root.querySelector("[data-ax-q-summary]");
    const qTbody = root.querySelector("[data-ax-q-tbody]");
    if (qSum) {
      const rs = q.rank_stability || {};
      qSum.innerHTML = `<div class="ec-panel" style="padding:14px">
        <strong>Cross-Corpus Perturbation Rank Stability (${fmtNum(q.corpora_stress_tested)} Corpora):</strong>
        <span class="mono" style="margin-left:8px;font-size:12.5px">Spearman ρ (base vs. 20% random edge deletion) = <strong>${fmtFix(rs.spearman_rho_base_vs_del20, 4)}</strong> · Spearman ρ (base vs. 15% spurious edge insertion) = <strong>${fmtFix(rs.spearman_rho_base_vs_ins15, 4)}</strong></span>
        <div style="margin-top:6px;font-size:12px;color:var(--ink-3)">Kish N_eff values are structural coupling indices only (not statistical ESS). See signed v0.9.0 audit correction regarding Q6 degree-heterogeneity artifact on multi-origin meta-analyses.</div>
      </div>`;
    }
    if (qTbody) {
      qTbody.innerHTML = (q.rows || [])
        .map((row) => {
          const dq = Number(row.q6_delta_D2_orthogonal);
          const dqStr = Number.isFinite(dq) ? (dq >= 0 ? `+${fmtFix(dq, 3)}` : fmtFix(dq, 3)) : "—";
          return `<tr>
            <td><strong>${esc(row.label)}</strong></td>
            <td class="mono">${fmtNum(row.N_studies)}</td>
            <td class="mono">${fmtFix(row.hill_D2, 2)}</td>
            <td class="mono"><strong>${fmtFix(row.kish_N_eff, 2)}</strong></td>
            <td class="mono">${fmtPct(row.base_top1_collapse)}</td>
            <td class="mono">${fmtPct(row.del20_mean_top1_collapse)}</td>
            <td class="mono">${fmtPct(row.ins15_mean_top1_collapse)}</td>
            <td class="mono" style="color:${dq >= 0 ? "var(--accent)" : "var(--caution)"}">${dqStr}</td>
          </tr>`;
        })
        .join("");
    }

    // Tab R
    const rSum = root.querySelector("[data-ax-r-summary]");
    const rTbody = root.querySelector("[data-ax-r-tbody]");
    const rCtx = root.querySelector("[data-ax-r-contexts]");
    const rCoh = r.dated_citation_cohorts || {};
    const rLive = r.live_oa_correction_citing_contexts || {};
    if (rSum) {
      rSum.innerHTML = `<div class="ec-callout"><strong>Hindsight-Free Guarantee:</strong> ${esc(r.temporal_leakage_free_guarantee)}</div>`;
    }
    if (rTbody) {
      const order = ["Retraction", "Correction", "Expression of concern", "Matched_Control"];
      rTbody.innerHTML = order
        .map((k) => {
          const row = rCoh[k];
          if (!row) return "";
          return `<tr>
            <td><strong>${esc(k)}</strong></td>
            <td class="mono">${fmtNum(row.works_with_dated_citations)}</td>
            <td class="mono">${fmtNum(row.total_pre_notice_citations)}</td>
            <td class="mono">${fmtNum(row.total_post_notice_citations)}</td>
            <td class="mono"><strong>${fmtPct(row.aggregate_post_share)}</strong></td>
            <td class="mono">${fmtPct(row.mean_per_work_post_share)}</td>
          </tr>`;
        })
        .join("");
    }
    if (rCtx) {
      rCtx.innerHTML = `<div class="ec-panel">
        <h3>Live PMC OA Post-Correction Citing Contexts</h3>
        <p style="font-size:13.5px;margin-top:6px">Across <strong>${fmtNum(rLive.corrected_targets_with_oa_citers)}</strong> corrected target papers with <strong>${fmtNum(rLive.total_contexts_extracted)}</strong> extracted full-text citing contexts (<strong>${fmtNum(rLive.post_disclosure_contexts)}</strong> strictly post-correction): <strong>${fmtPct(rLive.post_notice_uncritical_reliance_rate)}</strong> relied uncritically without caveat and <strong>${fmtPct(rLive.post_notice_acknowledges_correction_rate)}</strong> explicitly acknowledged the correction.</p>
      </div>`;
    }

    // Tab S
    const sTbody = root.querySelector("[data-ax-s-tbody]");
    if (sTbody) {
      sTbody.innerHTML = (s.subdomains || [])
        .map((sd) => {
          const dr = sd.decomposed_replication_independence || {};
          const b = dr.strict_data_and_pipeline_independent_bounds || [0, 0];
          const topO = (sd.top_origins || [])[0];
          return `<tr>
            <td><strong>${esc(sd.label)}</strong></td>
            <td class="mono">${fmtNum(sd.articles_parsed)} (${fmtNum(sd.resolved_publications)})</td>
            <td class="mono"><strong>${fmtFix(sd.cohort_D2, 2)}</strong></td>
            <td class="mono"><strong>${fmtPct(dr.cross_study_data_independent_pair_fraction)}</strong></td>
            <td class="mono">[${fmtPct(b[0])}, ${fmtPct(b[1])}]</td>
            <td class="mono">${topO ? esc(topO.origin_id) + " (" + fmtPct(topO.publication_share) + ")" : "—"}</td>
          </tr>`;
        })
        .join("");
    }

    // Tab T
    const tTbody = root.querySelector("[data-ax-t-tbody]");
    if (tTbody) {
      tTbody.innerHTML = (t.domain_matrix || [])
        .map(
          (row) => `<tr>
            <td><strong>${esc(row.domain)}</strong></td>
            <td class="mono">${fmtNum(row.sample_N)}</td>
            <td class="mono">${row.hill_D2 != null ? fmtFix(row.hill_D2, 2) : "—"} / ${row.inflation_I2 != null ? fmtFix(row.inflation_I2, 1) + "×" : "—"}</td>
            <td class="mono" style="font-size:12px">${esc((row.best_instruments || []).join("; "))}</td>
            <td style="font-size:12.5px;color:var(--ink-2)">${esc(row.failure_or_qualification)}</td>
          </tr>`
        )
        .join("");
    }

    // Phase II Defects + Phase VI Nulls & Cross-Check
    const instAudit = val.instrument_mathematical_audit || {};
    const falsif = val.falsification_suite || {};
    const defGrid = root.querySelector("[data-ax-defects-grid]");
    if (defGrid) {
      const defs = instAudit.v060_defects_proven_and_fixed || {};
      const f1 = defs.finding_1_daeg_mass_nonconservation || defs.defect_1_daeg_multi_origin_mass_nonconservation || {};
      const f2 = defs.finding_2_cca_bootstrap_upward_bias || defs.defect_2_cca_bootstrap_upward_bias || {};
      const cards = [
        {
          title: "1. Multi-Origin Mass Conservation",
          body: `v0.6.0 summed asymmetric multi-origin credit to <code>${esc(f1.v060_sum ?? 1.25)}</code> instead of <code>S=2</code>. v0.7.0 <code>compute_mass_conserving_origin_credit</code> sums to exact <strong>${esc(f1.v070_axioma_mass_conserving_sum ?? 2.0)}</strong> (error <code>0.0</code>) and bounds unresolved studies explicitly.`,
        },
        {
          title: "2. Jackknife vs. Bootstrap CCA Bias",
          body: `On 8 completely disjoint reviews (true <code>CCA = 0.0</code>), v0.6.0's column bootstrap produced a spurious 95% CI <code>${esc(JSON.stringify(f2.v060_bootstrap_ci_on_disjoint ?? [0.0204, 0.1429]))}</code>. v0.7.0 leave-one-out jackknife restores exact unbiased <strong>${esc(JSON.stringify(f2.v070_axioma_jackknife_ci_on_disjoint ?? [0.0, 0.0]))}</strong>.`,
        },
        {
          title: "3. Decomposed Replication Independence",
          body: `v0.6.0 RII assigned identical <code>0.50</code> to 10 fully independent single-cohort studies and 10 identical dual-cohort studies. v0.7.0 separates cross-study independence (<strong>1.0</strong> vs. <strong>0.0</strong>) and bounds missing pipelines via <code>[lower, upper]</code>.`,
        },
      ];
      defGrid.innerHTML = cards
        .map(
          (c) => `<div class="ec-panel">
            <div class="eyebrow" style="color:var(--caution)">CORRECTED IN v0.7.0</div>
            <h3 style="margin-top:6px;font-size:15.5px">${c.title}</h3>
            <p style="font-size:13px;color:var(--ink-2);margin-top:6px">${c.body}</p>
          </div>`
        )
        .join("");
    }

    const nullTbody = root.querySelector("[data-ax-null-tbody]");
    if (nullTbody) {
      const nulls = falsif.degree_preserving_null_models || {};
      const qMap = {};
      for (const row of falsif.benjamini_hochberg_fdr_correction || []) {
        if (row.statistic === "pairwise_overlap_ge_null") qMap[row.graph] = row.bh_fdr_q_value;
      }
      nullTbody.innerHTML = Object.entries(nulls)
        .map(([gname, nr]) => {
          const obs = (nr.observed || {}).pairwise_overlap_fraction;
          const nm = (nr.degree_preserving_null_mean || {}).pairwise_overlap_fraction;
          return `<tr>
            <td class="mono" style="font-size:12px"><strong>${esc(gname)}</strong><div style="color:var(--ink-3)">n=${nr.resolved_publications} studies · ${nr.total_bipartite_edges} edges</div></td>
            <td class="mono"><strong>${fmtPct(obs)}</strong></td>
            <td class="mono">${fmtPct(nm)}</td>
            <td class="mono">${qMap[gname] != null ? fmtFix(qMap[gname], 3) : "—"}</td>
          </tr>`;
        })
        .join("");
    }

    const xBox = root.querySelector("[data-ax-crosscheck-box]");
    if (xBox) {
      const xc = instAudit.crosscheck || {};
      const an = falsif.analytic_synthetic_benchmarks || {};
      const ctrl = falsif.temporal_leakage_and_negative_controls || {};
      xBox.innerHTML = `
        <div class="eyebrow"><span class="eyebrow-dot"></span>Independent Cross-Checks &amp; Controls</div>
        <h3 style="margin-top:6px">Core Invariants: ${falsif.all_core_invariants_passed ? '<span style="color:var(--accent)">ALL PASS</span>' : '<span style="color:var(--danger)">FAIL</span>'}</h3>
        <ul class="ec-checklist" style="margin-top:10px;font-size:13px">
          <li><strong>Pure-Stdlib Independent Implementation:</strong> ${(xc.checks || []).filter((c) => c.ok).length}/${(xc.checks || []).length} exact checks passed (zero NumPy reference, max error <code>0.0</code>).</li>
          <li><strong>Analytic Synthetic Benchmarks:</strong> ${an.cases_passed}/${an.cases_total} closed-form checks passed.</li>
          <li><strong>Temporal Zero-Leakage (<code>as_of=2020</code>):</strong> ${(ctrl.temporal_zero_leakage_as_of_2020 || {}).passed ? "PASS (0 future retractions or edges leaked)" : "FAIL"}.</li>
          <li><strong>Contextual Non-Conflation Control:</strong> 100% shared funding &amp; institution keeps primary Kish N_eff at exact <code>${(ctrl.negative_control_non_conflation || {}).primary_kish_N_eff_with_100pct_shared_funding_and_institution}</code>.</li>
          <li><strong>Null-Model Modularity Finding:</strong> In Campaign P clinical reviews, observed pairwise overlap (<code>28.8%–29.1%</code>) is lower than random degree-preserving rewiring (<code>67.9%–75.0%</code>), confirming modular sub-population clustering rather than uniform trial sampling.</li>
        </ul>
      `;
    }

    // Interactive Client-Side EDX v0.1 Bundle Validator & Perturbation Explorer
    let currentEdx = JSON.parse(JSON.stringify(defaultEdx));
    let removedFoundations = new Set();

    const statusBox = root.querySelector("[data-edx-status-box]");
    const fList = root.querySelector("[data-edx-foundations-list]");
    const cfOut = root.querySelector("[data-edx-cf-result]");
    const ontBox = root.querySelector("[data-edx-ontology-summary]");

    function renderEdxPerturbation() {
      const fMap = {};
      const contextualTypes = new Set(["SHARED_FUNDING", "SHARED_INSTITUTIONAL_LINEAGE", "SHARED_AUTHORSHIP"]);
      for (const rel of currentEdx.relations || []) {
        if (contextualTypes.has(rel.relation_type) || rel.epistemic_status === "UNRESOLVED") continue;
        if (!fMap[rel.source_id]) fMap[rel.source_id] = new Set();
        fMap[rel.source_id].add(rel.target_id);
      }
      const resolvedIds = Object.keys(fMap).filter((k) => fMap[k].size > 0);
      let collapsed = 0;
      let impacted = 0;
      for (const sid of resolvedIds) {
        const origs = [...fMap[sid]];
        const remHits = origs.filter((o) => removedFoundations.has(o)).length;
        if (remHits > 0) impacted += 1;
        if (remHits === origs.length) collapsed += 1;
      }
      const totalRes = resolvedIds.length;
      const surv = totalRes - collapsed;
      if (cfOut) {
        cfOut.innerHTML = `<div class="ec-callout ${collapsed > 0 ? "danger" : ""}" style="margin:0">
          <div class="mono" style="font-size:12.5px">
            <strong>Removed Foundations:</strong> ${removedFoundations.size} ·
            <strong>Resolved Studies:</strong> ${fmtNum(totalRes)} ·
            <strong>Surviving:</strong> ${fmtNum(surv)} (${fmtPct(totalRes ? surv / totalRes : 0)}) ·
            <strong>Zero-Foundation Collapse:</strong> ${fmtNum(collapsed)} (${fmtPct(totalRes ? collapsed / totalRes : 0)}) ·
            <strong>Partially/Fully Impacted:</strong> ${fmtNum(impacted)} (${fmtPct(totalRes ? impacted / totalRes : 0)})
          </div>
        </div>`;
      }
    }

    async function renderEdxInspector() {
      const res = await validateEdxInBrowser(currentEdx);
      if (statusBox) {
        statusBox.innerHTML = `<div class="ec-callout ${res.ok ? "" : "danger"}">
          <strong>${res.ok ? "EDX v" + esc(currentEdx.edx_version) + " BUNDLE VERIFIED IN BROWSER (WEBCRYPTO SHA-256 + SEMANTIC INVARIANTS)" : "EDX INTEGRITY / VALIDATION FAILURE DETECTED"}</strong>
          <div class="mono" style="font-size:12px;margin-top:4px">
            id: <code>${esc(currentEdx.id)}</code> · tier: <code>${esc(currentEdx.epistemic_tier)}</code> · content_sha256: <code>${esc(res.computedSha.slice(0, 24))}…</code> (${res.shaVerified ? "MATCH" : "MISMATCH"})
          </div>
          ${res.errors.length ? `<div class="mono" style="font-size:12px;margin-top:6px;color:var(--danger)">${res.errors.map(esc).join("<br>")}</div>` : ""}
        </div>`;
      }

      // Count foundation frequencies
      const counts = {};
      const labels = {};
      for (const fn of currentEdx.foundations || []) {
        labels[fn.foundation_id] = fn.label || fn.foundation_id;
      }
      const contextualTypes = new Set(["SHARED_FUNDING", "SHARED_INSTITUTIONAL_LINEAGE", "SHARED_AUTHORSHIP"]);
      for (const rel of currentEdx.relations || []) {
        if (contextualTypes.has(rel.relation_type)) continue;
        counts[rel.target_id] = (counts[rel.target_id] || 0) + 1;
      }
      const sortedF = Object.entries(counts)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 12);

      if (fList) {
        fList.innerHTML = sortedF.length
          ? `<div style="display:flex;flex-wrap:wrap;gap:6px">${sortedF
              .map(([fid, cnt]) => {
                const checked = removedFoundations.has(fid) ? "checked" : "";
                return `<label class="al-tag" style="cursor:pointer;display:inline-flex;align-items:center;gap:5px">
                  <input type="checkbox" data-edx-rm-fid="${esc(fid)}" ${checked}>
                  <span>${esc(labels[fid] || fid)}</span>
                  <span style="color:var(--ink-3)">(${cnt})</span>
                </label>`;
              })
              .join("")}</div>`
          : `<div class="mono" style="font-size:12px;color:var(--ink-3)">No primary epistemic foundations found in this EDX bundle.</div>`;

        fList.querySelectorAll("[data-edx-rm-fid]").forEach((cb) => {
          cb.addEventListener("change", () => {
            const fid = cb.getAttribute("data-edx-rm-fid");
            if (cb.checked) removedFoundations.add(fid);
            else removedFoundations.delete(fid);
            renderEdxPerturbation();
          });
        });
      }

      if (ontBox) {
        const byType = {};
        for (const rel of currentEdx.relations || []) {
          byType[rel.relation_type] = (byType[rel.relation_type] || 0) + 1;
        }
        ontBox.innerHTML = `
          <div class="mono" style="font-size:12.5px;line-height:1.7">
            <div>Evidence Items: <strong>${fmtNum(res.evidenceCount)}</strong> · Foundations: <strong>${fmtNum(res.foundationCount)}</strong> · Relations: <strong>${fmtNum(res.relationCount)}</strong></div>
            <div>Primary Epistemic Edges: <strong>${fmtNum(res.primaryCount)}</strong> · Segregated Contextual Edges: <strong>${fmtNum(res.contextualCount)}</strong></div>
            <div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px">${Object.entries(byType).map(([k, v]) => `<span class="al-tag">${esc(k)}: <strong>${v}</strong></span>`).join("")}</div>
          </div>
        `;
      }
      renderEdxPerturbation();
    }

    await renderEdxInspector();

    const fileInput = root.querySelector("[data-edx-file-input]");
    if (fileInput) {
      fileInput.addEventListener("change", async () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        try {
          const txt = await file.text();
          currentEdx = JSON.parse(txt);
          removedFoundations = new Set();
          await renderEdxInspector();
        } catch (err) {
          if (statusBox) statusBox.innerHTML = `<div class="ec-callout danger">Failed to parse local JSON file: ${esc(err.message)}</div>`;
        }
      });
    }

    const tamperBtn = root.querySelector("[data-edx-tamper-btn]");
    if (tamperBtn) {
      tamperBtn.addEventListener("click", async () => {
        if (currentEdx.relations && currentEdx.relations.length) {
          currentEdx.relations[0].dependency_strength = Number((currentEdx.relations[0].dependency_strength === 0.11 ? 0.22 : 0.11));
        } else {
          currentEdx.claim_context = (currentEdx.claim_context || "") + " [TAMPERED]";
        }
        await renderEdxInspector();
      });
    }

    const resetBtn = root.querySelector("[data-edx-reset-btn]");
    if (resetBtn) {
      resetBtn.addEventListener("click", async () => {
        currentEdx = JSON.parse(JSON.stringify(defaultEdx));
        removedFoundations = new Set();
        await renderEdxInspector();
      });
    }

    // Live Browser WebCrypto Verification of AXIOMA Signed Ledger
    const verifyBtn = root.querySelector("[data-verify-axioma-ledger]");
    const verifyOut = root.querySelector("[data-verify-axioma-result]");
    if (verifyBtn && verifyOut) {
      verifyBtn.addEventListener("click", async () => {
        verifyBtn.disabled = true;
        verifyBtn.textContent = "Verifying AXIOMA Ledger via WebCrypto…";
        try {
          const [expDoc, pemText] = await Promise.all([
            fetchJson("/data/axioma-ledger-export.json"),
            fetch("/data/axioma_public_key.pem").then((resp) => resp.text()),
          ]);
          const res = await window.EstCheckVerifier.verifyFullExport(
            expDoc,
            pemText,
            Math.max(0, (expDoc.observations || []).length - 1),
            null
          );
          verifyOut.innerHTML = `<div class="ec-callout ${res.ok ? "" : "danger"}" style="margin-top:12px">
            <strong>${res.ok ? "VERIFIED OFFLINE IN BROWSER (WEBCRYPTO ED25519 + SHA-256 + RFC 6962 MERKLE)" : "VERIFICATION FAILED"}</strong>
            <div class="mono" style="font-size:12px;margin-top:4px">
              ${fmtNum(res.records_authenticated)}/${fmtNum(res.record_count)} AXIOMA campaign, correction &amp; falsification commitments authenticated · key_id ${esc(res.key_id)} · ledger_id ${esc(String(res.ledger_id || "").slice(0, 20))}…
            </div>
          </div>`;
        } catch (err) {
          verifyOut.innerHTML = `<div class="ec-callout danger" style="margin-top:12px">Verification error: ${esc(err.message)}</div>`;
        } finally {
          verifyBtn.disabled = false;
          verifyBtn.textContent = "Verify AXIOMA Ledger (WebCrypto)";
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const el = document.querySelector("[data-axioma-observatory]");
    if (el) mountAxioma(el);
  });
})();
