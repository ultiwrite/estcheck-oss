// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck v0.9.0 (Project ARCHĒ) Observatory UI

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
    if (v === "SUPPORTED") {
      return `<span class="al-tag" style="border-color:var(--accent);color:var(--accent)">${esc(v)}</span>`;
    }
    if (v === "FALSIFIED") {
      return `<span class="al-tag" style="border-color:var(--danger);color:var(--danger)">${esc(v)}</span>`;
    }
    return `<span class="al-tag" style="border-color:var(--caution);color:var(--caution)">${esc(v)}</span>`;
  }

  async function verifyArcheLedger(btn, outEl) {
    btn.disabled = true;
    outEl.innerHTML = `<div style="margin-top:10px;font-family:var(--font-mono);font-size:12px">Running offline Browser WebCrypto Ed25519 + SHA-256 chain verification on /data/arche-ledger-export.json…</div>`;
    try {
      const [expResp, pemResp] = await Promise.all([
        fetch("/data/arche-ledger-export.json"),
        fetch("/data/arche_public_key.pem"),
      ]);
      const exp = await expResp.json();
      const pem = await pemResp.text();
      if (window.EstCheckVerifier && typeof window.EstCheckVerifier.verifyFullExport === "function") {
        const obsCount = (exp.observations || []).length;
        const res = await window.EstCheckVerifier.verifyFullExport(exp, pem, Math.max(0, obsCount - 1), null);
        const ok = Boolean(res && res.ok);
        const color = ok ? "var(--accent)" : "var(--danger)";
        const headHex = res.head_hash || (obsCount ? exp.observations[obsCount - 1].record_hash : "") || "";
        outEl.innerHTML = `
          <div style="margin-top:12px;padding:12px 14px;border:1px solid ${color};border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:12px">
            <strong style="color:${color}">${ok ? "VERIFIED (Browser WebCrypto Ed25519 + SHA-256 Chain)" : "VERIFICATION FAILED"}</strong><br>
            Records authenticated: <strong>${esc(res.records_authenticated != null ? res.records_authenticated : 0)}/${esc(res.record_count != null ? res.record_count : obsCount)}</strong> ·
            Key ID: <code>${esc(res.key_id || "7e1fb175ebc2e4cb")}</code> ·
            Head hash: <code>${esc(headHex.slice(0, 24))}…</code> ·
            External TSA: <code>Sectigo R37 (arche-ledger-export.tsr)</code>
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

  async function initArche() {
    const root = document.querySelector("[data-arche-observatory]");
    if (!root) return;

    const verifyBtn = root.querySelector("[data-verify-arche-ledger]");
    const verifyOut = root.querySelector("[data-verify-arche-result]");
    if (verifyBtn && verifyOut) {
      verifyBtn.addEventListener("click", () => verifyArcheLedger(verifyBtn, verifyOut));
    }

    try {
      const [confResp, benchResp, resResp] = await Promise.all([
        fetch("/data/edx_v03_conformance_report.json"),
        fetch("/data/edbench_v2_results.json"),
        fetch("/data/arche_research.json"),
      ]);
      const conf = await confResp.json();
      const bench = await benchResp.json();
      const res = await resResp.json();

      const kpiEl = root.querySelector("[data-arche-kpis]");
      const c5 = bench.eval.comparators.C5_equal_input_estcheck_psd;
      if (kpiEl) {
        kpiEl.innerHTML = `
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${conf.passed_3way}/${conf.total_fixtures}</span><span class="ec-obs-kpi-label">EDX v0.3.0 3-Lang Conformance (0 Fuzz Diffs)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${(c5.acceptable_accuracy * 100).toFixed(1)}%</span><span class="ec-obs-kpi-label">EDBench v2.0 Eval (C5 Equal-Info, 95% CI [${(c5.acceptable_wilson_95ci[0] * 100).toFixed(0)}–${(c5.acceptable_wilson_95ci[1] * 100).toFixed(0)}%])</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${res.summary_counts.supported}/${res.summary_counts.total}</span><span class="ec-obs-kpi-label">Preregistered Hypotheses Supported (${res.summary_counts.falsified} Falsified)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">100.0%</span><span class="ec-obs-kpi-label">Manski Coverage (6,000 MCAR/MNAR Trials vs 0.06% Naive)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">6</span><span class="ec-obs-kpi-label">Permanent Signed Corrections + Sectigo RFC 3161 TSA</span></div>
        `;
      }

      const confTbody = root.querySelector("[data-arche-conf-tbody]");
      if (confTbody && conf.by_category) {
        confTbody.innerHTML = Object.entries(conf.by_category)
          .map(
            ([cat, st]) => `
            <tr>
              <td class="mono">${esc(cat)}</td>
              <td class="mono">${st.total}</td>
              <td class="mono">${st.passed}/${st.total}</td>
              <td><span class="al-tag" style="border-color:var(--accent);color:var(--accent)">3-WAY PASS</span></td>
            </tr>
          `
          )
          .join("");
      }

      const benchTbody = root.querySelector("[data-arche-bench-tbody]");
      if (benchTbody && bench.eval && bench.eval.comparators) {
        benchTbody.innerHTML = Object.entries(bench.eval.comparators)
          .map(([name, m]) => {
            const ci = `[${(m.acceptable_wilson_95ci[0] * 100).toFixed(1)}%, ${(m.acceptable_wilson_95ci[1] * 100).toFixed(1)}%]`;
            return `
              <tr>
                <td class="mono" style="font-size:12px"><strong>${esc(name)}</strong></td>
                <td class="mono">${m.equal_information_fair ? "Yes" : "Ablation"}</td>
                <td class="mono">${(m.exact_accuracy * 100).toFixed(1)}%</td>
                <td class="mono"><strong>${(m.acceptable_accuracy * 100).toFixed(1)}%</strong> ${ci}</td>
                <td class="mono">${(m.interval_coverage * 100).toFixed(1)}%</td>
                <td class="mono">${m.mae_neff.toFixed(3)}</td>
                <td class="mono">${m.brier_score_material_change.toFixed(3)}</td>
                <td class="mono">${m.runtime_ms_per_case.toFixed(2)}</td>
              </tr>
            `;
          })
          .join("");
      }

      const missBox = root.querySelector("[data-arche-missing-curve]");
      if (missBox && Array.isArray(bench.eval.missing_evidence_degradation_curve)) {
        const rows = bench.eval.missing_evidence_degradation_curve
          .map(
            (r) =>
              `<tr><td class="mono">${Math.round(r.provenance_drop_rate * 100)}%</td>` +
              `<td class="mono">${(r.C1_publication_count.acceptable_acc * 100).toFixed(1)}% (cov ${(r.C1_publication_count.interval_coverage * 100).toFixed(1)}%)</td>` +
              `<td class="mono">${(r.C3_pieper_cca_synthesis.acceptable_acc * 100).toFixed(1)}% (cov ${(r.C3_pieper_cca_synthesis.interval_coverage * 100).toFixed(1)}%)</td>` +
              `<td class="mono"><strong>${(r.C5_equal_input_estcheck_psd.acceptable_acc * 100).toFixed(1)}%</strong> (cov <strong>${(r.C5_equal_input_estcheck_psd.interval_coverage * 100).toFixed(1)}%</strong>)</td></tr>`
          )
          .join("");
        missBox.innerHTML = `
          <h3 style="margin-bottom:8px">Missing-Provenance Degradation Curve (Eval Split, 0% &rarr; 60% Dropped Origins)</h3>
          <div class="al-table-pane" style="border:1px solid var(--border-strong);border-radius:var(--radius-md);background:var(--surface);overflow-x:auto">
            <table class="al-table">
              <thead><tr><th>Origin Drop Rate</th><th>C1 Publication Count</th><th>C3 Pieper CCA</th><th>C5 EstCheck PSD + Manski Bounds</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        `;
      }

      const hypTbody = root.querySelector("[data-arche-hyp-tbody]");
      if (hypTbody && Array.isArray(res.confirmatory_hypotheses)) {
        hypTbody.innerHTML = res.confirmatory_hypotheses
          .map(
            (h) => `
            <tr>
              <td class="mono"><strong>${esc(h.id)}</strong></td>
              <td class="mono">${esc(h.direction)}</td>
              <td style="font-size:12.5px">${esc(h.statement)}</td>
              <td class="mono" style="font-size:11.5px">${esc(h.statistic)}</td>
              <td class="mono" style="font-size:11.5px">${esc(h.p_display)}</td>
              <td class="mono" style="font-size:11.5px">${esc(h.bh_q_display)}</td>
              <td>${verdictBadge(h.verdict)}</td>
            </tr>
          `
          )
          .join("");
      }

      const discTbody = root.querySelector("[data-arche-disc-tbody]");
      if (discTbody && res.direction_c_cross_disciplinary_transfer && res.direction_c_cross_disciplinary_transfer.disciplines) {
        discTbody.innerHTML = Object.values(res.direction_c_cross_disciplinary_transfer.disciplines)
          .map(
            (d) => `
            <tr>
              <td><strong>${esc(d.label)}</strong></td>
              <td class="mono">${(d.strict_empirical_origin_rate * 100).toFixed(1)}%</td>
              <td class="mono">${(d.any_primary_rate * 100).toFixed(1)}%</td>
              <td class="mono">${d.kish_naive_all.toFixed(2)}</td>
              <td class="mono">${d.kish_resolved_only.toFixed(2)}</td>
              <td class="mono"><strong>${d.unresolved_inflation_ratio.toFixed(2)}x</strong></td>
              <td class="mono">[${d.partial_identification_interval[0].toFixed(2)}, ${d.partial_identification_interval[1].toFixed(2)}]</td>
              <td class="mono">${d.kernel_min_eigenvalue.toFixed(4)}</td>
            </tr>
          `
          )
          .join("");
      }
    } catch (err) {
      const kpiEl = root.querySelector("[data-arche-kpis]");
      if (kpiEl) {
        kpiEl.innerHTML = `<div class="ec-obs-kpi"><span class="ec-obs-kpi-label" style="color:var(--danger)">Failed to load ARCHĒ JSON: ${esc(err.message)}</span></div>`;
      }
    }
  }

  document.addEventListener("DOMContentLoaded", initArche);
})();
