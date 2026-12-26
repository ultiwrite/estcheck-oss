// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck v0.8.0 (Project THEOREMA) Observatory UI
// Renders Campaigns U-Z, §2 Scientific Integrity Reconciliation (THEOREMA-RECON-1..4),
// 3-language EDX v0.2.0 conformance matrix, EDBench v1.0 4-paradigm evaluation,
// clean-env reproduction receipt, and live Browser WebCrypto verification of
// /data/theorema-ledger-export.json.

(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function verdictBadge(verdict) {
    const v = String(verdict || "").toUpperCase();
    if (v === "SUPPORTED" || v === "VALIDATED") {
      return `<span class="al-tag" style="border-color:var(--accent);color:var(--accent)">${esc(v)}</span>`;
    }
    if (v === "FALSIFIED" || v === "NEGATIVE RESULT") {
      return `<span class="al-tag" style="border-color:var(--danger);color:var(--danger)">${esc(v)}</span>`;
    }
    return `<span class="al-tag" style="border-color:var(--caution);color:var(--caution)">${esc(v)}</span>`;
  }

  async function verifyTheoremaLedger(btn, outEl) {
    btn.disabled = true;
    outEl.innerHTML = `<div style="margin-top:10px;font-family:var(--font-mono);font-size:12px">Running offline WebCrypto Ed25519 + SHA-256 chain verification on /data/theorema-ledger-export.json…</div>`;
    try {
      const [expResp, pemResp] = await Promise.all([
        fetch("/data/theorema-ledger-export.json"),
        fetch("/data/theorema_public_key.pem"),
      ]);
      const exp = await expResp.json();
      const pem = await pemResp.text();
      if (window.EstCheckVerifier && typeof window.EstCheckVerifier.verifyFullExport === "function") {
        const obsCount = (exp.observations || []).length;
        const res = await window.EstCheckVerifier.verifyFullExport(exp, pem, Math.max(0, obsCount - 1), null);
        const ok = Boolean(res && res.ok);
        const color = ok ? "var(--accent)" : "var(--danger)";
        const headHex = (res.head_hash || (exp.observations && exp.observations.length ? exp.observations[exp.observations.length - 1].record_hash : "") || "");
        outEl.innerHTML = `
          <div style="margin-top:12px;padding:12px 14px;border:1px solid ${color};border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:12px">
            <strong style="color:${color}">${ok ? "VERIFIED (Browser WebCrypto Ed25519 + SHA-256 Chain)" : "VERIFICATION FAILED"}</strong><br>
            Records authenticated: <strong>${esc(res.records_authenticated != null ? res.records_authenticated : 0)}/${esc(res.record_count != null ? res.record_count : obsCount)}</strong> ·
            Key ID: <code>${esc(res.key_id || "—")}</code> ·
            Head hash: <code>${esc(headHex.slice(0, 24))}…</code>
          </div>
        `;
      } else {
        throw new Error("EstCheckVerifier.verifyFullExport not loaded");
      }
    } catch (err) {
      outEl.innerHTML = `<div style="margin-top:10px;color:var(--danger);font-family:var(--font-mono);font-size:12px">Verification error: ${esc(err.message)}</div>`;
    } finally {
      btn.disabled = false;
    }
  }

  async function initTheorema() {
    const root = document.querySelector("[data-theorema-observatory]");
    if (!root) return;

    const verifyBtn = root.querySelector("[data-verify-theorema-ledger]");
    const verifyOut = root.querySelector("[data-verify-theorema-result]");
    if (verifyBtn && verifyOut) {
      verifyBtn.addEventListener("click", () => verifyTheoremaLedger(verifyBtn, verifyOut));
    }

    try {
      const [campResp, confResp, benchResp, reproResp] = await Promise.all([
        fetch("/data/theorema_campaigns.json"),
        fetch("/data/edx_conformance_report.json"),
        fetch("/data/edbench_results.json"),
        fetch("/data/clean_reproduction_receipt.json").catch(() => null),
      ]);
      const camp = await campResp.json();
      const conf = await confResp.json();
      const bench = await benchResp.json();
      const repro = reproResp && reproResp.ok ? await reproResp.json() : null;

      const cU = camp.campaign_u_synthesis_laundering;
      const cV = camp.campaign_v_benchmark_and_dataset_ancestry;
      const cW = camp.campaign_w_expanded_integrity_propagation;
      const cX = camp.campaign_x_counterfactual_model_resilience;
      const cY = camp.campaign_y_edbench_ai_synthesis;
      const cZ = camp.campaign_z_cross_domain_transfer;

      // 1. KPI strip
      const kpiEl = root.querySelector("[data-th-kpis]");
      if (kpiEl) {
        kpiEl.innerHTML = `
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${conf.fixtures_passed}/${conf.fixtures_total}</span><span class="ec-obs-kpi-label">EDX v0.2 3-Lang Conformance (Py/JS/Go)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">-${cV.v1_ai_benchmark_inheritance.ancestry_d2_compression_pct}% / -${cV.v2_biomedical_dataset_ancestry.ancestry_d2_compression_pct}%</span><span class="ec-obs-kpi-label">Ancestry D2 Drop (AI / Biomed)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${cW.cohorts.retractions.median_post_to_pre_ratio} vs ${cW.cohorts.matched_controls.median_post_to_pre_ratio}</span><span class="ec-obs-kpi-label">Post/Pre Rate (Retr. vs Ctrl)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${(cY.paradigm_summary.theorema_dependency_graph_reasoning.exact_accuracy * 100).toFixed(0)}% vs ${(cY.paradigm_summary.conventional_pub_count.exact_accuracy * 100).toFixed(0)}%</span><span class="ec-obs-kpi-label">EDBench Eval (Graph vs Count)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${(camp.ledger_commitments || []).length}</span><span class="ec-obs-kpi-label">Signed THEOREMA Ledger Records</span></div>
        `;
      }

      // 2. Scientific Integrity Reconciliation table (THEOREMA-RECON-1..4)
      const reconTbody = root.querySelector("[data-th-recon-tbody]");
      if (reconTbody && camp.v080_integrity_reconciliation) {
        reconTbody.innerHTML = (camp.v080_integrity_reconciliation.findings || [])
          .map(
            (f) => `
          <tr>
            <td class="mono" style="white-space:nowrap"><strong>${esc(f.id)}</strong><br><span style="font-size:11px;color:var(--ink-3)">${esc(f.severity)}</span></td>
            <td>${esc(f.target)}</td>
            <td>${esc(f.defect_identified)}</td>
            <td>${esc(f.remediation)}</td>
          </tr>
        `
          )
          .join("");
      }

      // 3. Pre-Registered Hypotheses Table (Campaigns U-Z)
      const hypTbody = root.querySelector("[data-th-hypotheses-tbody]");
      if (hypTbody) {
        const rows = [
          {
            id: "H_U1",
            camp: "Campaign U · Synthesis Laundering",
            pred: ">=25% of subsequent clinical reviews recycle >=75% primary studies",
            obs: `${cU.high_overlap_subsequent_count}/${cU.subsequent_reviews_evaluated} (${(cU.high_overlap_subsequent_fraction * 100).toFixed(1)}%) recycled >=75%; ${cU.legitimate_incremental_subsequent_count}/${cU.subsequent_reviews_evaluated} (${(cU.legitimate_incremental_subsequent_fraction * 100).toFixed(1)}%) were legitimate incremental syntheses`,
            verdict: cU.verdict,
          },
          {
            id: "H_V1",
            camp: "Campaign V · Benchmark & Dataset Ancestry",
            pred: "Root-ancestor collapse compresses Hill D2 by >=20% (AI) and >=10% (Biomed)",
            obs: `AI: ${cV.v1_ai_benchmark_inheritance.nominal_hill_D2.toFixed(2)} -> ${cV.v1_ai_benchmark_inheritance.ancestor_hill_D2.toFixed(2)} (-${cV.v1_ai_benchmark_inheritance.ancestry_d2_compression_pct}%, richness ${cV.v1_ai_benchmark_inheritance.nominal_richness_S}->${cV.v1_ai_benchmark_inheritance.ancestor_richness_S}); Biomed: ${cV.v2_biomedical_dataset_ancestry.nominal_hill_D2.toFixed(2)} -> ${cV.v2_biomedical_dataset_ancestry.ancestor_hill_D2.toFixed(2)} (-${cV.v2_biomedical_dataset_ancestry.ancestry_d2_compression_pct}%)`,
            verdict: cV.verdict,
          },
          {
            id: "H_W1",
            camp: "Campaign W · Retraction vs. EoC vs. Correction",
            pred: "Retractions drop vs Controls (q<0.05) AND >=50% accrue >=5 cites at t+2",
            obs: `Retraction vs Control BH q=${cW.hypotheses.H_W1.retraction_vs_control_bh_q} (ratio ${cW.cohorts.retractions.median_post_to_pre_ratio} vs ${cW.cohorts.matched_controls.median_post_to_pre_ratio}, EoC=${cW.cohorts.expressions_of_concern.median_post_to_pre_ratio}), BUT only ${(cW.hypotheses.H_W1.persistent_retracted_ge5_fraction * 100).toFixed(1)}% had >=5 post-cites (below 50% threshold)`,
            verdict: cW.hypotheses.H_W1.verdict,
          },
          {
            id: "H_W2",
            camp: "Campaign W · Persistence Predictors",
            pred: "Pre-notice velocity or lag positively correlates (rho > 0.25) with post-notice cites",
            obs: `Pre-notice velocity Spearman rho=${cW.hypotheses.H_W2.spearman_rho_pre_velocity} (p=${cW.hypotheses.H_W2.p_velocity}); lag-to-notice rho=${cW.hypotheses.H_W2.spearman_rho_lag} (p=${cW.hypotheses.H_W2.p_lag})`,
            verdict: cW.hypotheses.H_W2.verdict,
          },
          {
            id: "H_X1",
            camp: "Campaign X · 4-Model Resilience Bounds",
            pred: "Effective Hill D2 varies >=1.5x across competing dependency specifications",
            obs: `Observed max/min D2 ratio = ${cX.max_to_min_d2_ratio}x across M1..M4 (fragility measures structural concentration, NOT scientific falsity)`,
            verdict: cX.verdict,
          },
          {
            id: "H_Y1",
            camp: "Campaign Y · EDBench v1.0 AI Synthesis (n=50)",
            pred: "Dependency-graph reasoning cuts false-independence >=50pp & beats direct EDX >=5pp",
            obs: `False-independence reduced by ${cY.false_independence_reduction_pp}pp (100% -> 5%); exact accuracy 98% vs 90% direct EDX (+${cY.accuracy_gain_over_direct_edx_pp}pp), 0% contextual conflation, 0% hindsight leakage, 1 disclosed E9 out-of-registry miss`,
            verdict: cY.verdict,
          },
          {
            id: "H_Z1",
            camp: "Campaign Z · Cross-Domain Transfer",
            pred: "No single universal scalar remains valid across all 6 scientific domains",
            obs: `Falsified universal-scalar premise across 6 domains x 6 instruments (single_universal_scalar_sufficient = false)`,
            verdict: cZ.verdict,
          },
        ];
        hypTbody.innerHTML = rows
          .map(
            (r) => `
          <tr>
            <td class="mono"><strong>${esc(r.id)}</strong></td>
            <td>${esc(r.camp)}</td>
            <td>${esc(r.pred)}</td>
            <td>${esc(r.obs)}</td>
            <td>${verdictBadge(r.verdict)}</td>
          </tr>
        `
          )
          .join("");
      }

      // 4. Campaign W cohort comparison table
      const wTbody = root.querySelector("[data-th-w-tbody]");
      if (wTbody) {
        const entries = [
          ["Retractions (dated)", cW.cohorts.retractions],
          ["Expressions of Concern (dated)", cW.cohorts.expressions_of_concern],
          ["Corrections / Errata (dated)", cW.cohorts.corrections],
          ["Matched Non-Retracted Controls", cW.cohorts.matched_controls],
        ];
        wTbody.innerHTML = entries
          .map(
            ([lbl, c]) => `
          <tr>
            <td><strong>${esc(lbl)}</strong></td>
            <td class="mono">${esc(c.n)}</td>
            <td class="mono">${esc(c.median_post_to_pre_ratio)}</td>
            <td class="mono">[${esc((c.iqr_post_to_pre_ratio || []).join(", "))}]</td>
            <td class="mono">${esc(c.median_strict_post_t_plus_2_citations)}</td>
            <td class="mono">${((c.persistent_reliance_ge5_fraction || 0) * 100).toFixed(1)}%</td>
          </tr>
        `
          )
          .join("");
      }

      // 5. EDBench v1.0 4-paradigm comparison table
      const bTbody = root.querySelector("[data-th-edbench-tbody]");
      if (bTbody && bench.eval) {
        const res = bench.eval.results;
        bTbody.innerHTML = Object.keys(res)
          .map((k) => {
            const r = res[k];
            return `
            <tr>
              <td class="mono"><strong>${esc(k)}</strong></td>
              <td class="mono">${(r.exact_accuracy * 100).toFixed(1)}% (${r.exact_hits}/${r.cases_evaluated})</td>
              <td class="mono">${r.effective_independence_mae.toFixed(3)}</td>
              <td class="mono">${(r.false_independence_rate * 100).toFixed(1)}%</td>
              <td class="mono">${(r.contextual_conflation_rate * 100).toFixed(1)}%</td>
              <td class="mono">${(r.hindsight_leakage_rate * 100).toFixed(1)}%</td>
              <td class="mono">${(r.unresolved_overconfidence_rate * 100).toFixed(1)}%</td>
            </tr>
          `;
          })
          .join("");
      }

      // 6. 3-Language EDX v0.2.0 Conformance summary
      const confBox = root.querySelector("[data-th-conformance-summary]");
      if (confBox) {
        confBox.innerHTML = `
          <div class="ec-rule-grid">
            <div class="ec-rule-item">
              <span class="ec-rule-num">FIXTURE MATRIX</span>
              <h3>${conf.fixtures_passed} / ${conf.fixtures_total} 3-Way Agree</h3>
              <p>Python (<code>estcheck.aletheia.edx</code>), zero-dep Node 22 ESM (<code>packages/edx-js</code>), and zero-dep Go 1.24 stdlib (<code>packages/edx-go</code>) agree on validity, all 14 error codes, and <code>edx-jcs-v1</code> SHA-256.</p>
            </div>
            <div class="ec-rule-item">
              <span class="ec-rule-num">LIVE CAMPAIGN O (v0.1)</span>
              <h3>Bit-Exact SHA-256 Match</h3>
              <p class="mono" style="font-size:11.5px;word-break:break-all">${esc(conf.live_campaign_o_3way.sha256)}</p>
            </div>
            <div class="ec-rule-item">
              <span class="ec-rule-num">v0.1 → v0.2 MIGRATION</span>
              <h3>Python &amp; JS Bit-Exact</h3>
              <p class="mono" style="font-size:11.5px;word-break:break-all">${esc(conf.migrated_v02_sha256)}</p>
            </div>
          </div>
        `;
      }

      // 7. Cross-Domain Transfer Matrix (Campaign Z)
      const zTbody = root.querySelector("[data-th-z-tbody]");
      if (zTbody) {
        zTbody.innerHTML = (cZ.transfer_matrix || [])
          .map(
            (row) => `
          <tr>
            <td><strong>${esc(row.domain)}</strong></td>
            <td class="mono" style="font-size:11.5px">${esc(row.hill_D2)}</td>
            <td class="mono" style="font-size:11.5px">${esc(row.kish_structural_neff)}</td>
            <td class="mono" style="font-size:11.5px">${esc(row.jackknife_cca)}</td>
            <td class="mono" style="font-size:11.5px">${esc(row.ancestry_compression)}</td>
            <td class="mono" style="font-size:11.5px">${esc(row.post_notice_decay)}</td>
            <td class="mono" style="font-size:11.5px">${esc(row.plausible_graph_bounds)}</td>
          </tr>
        `
          )
          .join("");
      }

      // 8. Clean-Environment Reproduction Receipt
      const reproTbody = root.querySelector("[data-th-repro-tbody]");
      if (reproTbody && repro) {
        reproTbody.innerHTML = (repro.checks || [])
          .map(
            (c) => `
          <tr>
            <td class="mono"><strong>${esc(c.id)}</strong></td>
            <td>${verdictBadge(c.passed ? "SUPPORTED" : "FALSIFIED")}</td>
            <td class="mono" style="font-size:11.5px">${esc(JSON.stringify(c).slice(0, 180))}…</td>
          </tr>
        `
          )
          .join("");
      }
    } catch (err) {
      console.error("THEOREMA observatory load error:", err);
    }
  }

  document.addEventListener("DOMContentLoaded", initTheorema);
})();
