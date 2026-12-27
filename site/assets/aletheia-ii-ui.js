// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Project ALETHEIA II Observatory UI & Live WebCrypto Ed25519 Verification
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function kpi(label, val, sub) {
    return `<div style="border:1px solid var(--border);background:var(--surface);padding:12px 14px">
      <div class="mono" style="font-size:0.72rem;color:var(--muted);text-transform:uppercase">${esc(label)}</div>
      <div style="font-size:1.35rem;font-weight:700;margin-top:4px">${esc(val)}</div>
      <div style="font-size:0.78rem;color:var(--muted);margin-top:2px">${esc(sub)}</div>
    </div>`;
  }

  async function init() {
    let res, snapDoc, edb;
    try {
      const [resR, snapR, edbR] = await Promise.all([
        fetch("/data/aletheia_ii_research.json"),
        fetch("/data/aletheia_ii_temporal_snapshots.json"),
        fetch("/data/edbench_v5_results.json"),
      ]);
      if (!resR.ok || !snapR.ok || !edbR.ok) {
        throw new Error(`HTTP ${resR.status}/${snapR.status}/${edbR.status}`);
      }
      [res, snapDoc, edb] = await Promise.all([resR.json(), snapR.json(), edbR.json()]);
    } catch (err) {
      const grid = document.getElementById("a2-kpi-grid");
      if (grid) grid.innerHTML = `<div style="color:#b91c1c;padding:12px">Failed to load ALETHEIA II observatory data (${esc(err.message || err)}).</div>`;
      return;
    }
    const ct = res.corpus_totals || {};

    document.getElementById("a2-kpi-grid").innerHTML =
      kpi("RW Notices", (ct.rw_notices || 0).toLocaleString(), `${(ct.rw_retractions || 0).toLocaleString()} Ret · ${(ct.rw_eocs || 0).toLocaleString()} EoC`) +
      kpi("G1 Reviews", (ct.g1_reviews || 0).toLocaleString(), `${(ct.g1_post_notice || 0).toLocaleString()} post-notice`) +
      kpi("G2 Citation Edges", (ct.g2_edges || 0).toLocaleString(), `${(ct.broader_ref_edges || 0).toLocaleString()} broader refs`) +
      kpi("Reconstructed MAs", (ct.meta_reconstructed || 0).toLocaleString(), `${ct.meta_retraction_affected || 0} retracted row(s) in table`) +
      kpi("Matched Controls", (ct.matched_controls || 0).toLocaleString(), "Same-G1 nonretracted pairs");

    const ah = res.v011_audit_headline || {};
    document.getElementById("a2-audit-summary").innerHTML =
      `An independent 6-axis audit of <code>v0.11.0</code> showed that ordinary downstream papers citing a review omit matched <strong>nonretracted</strong> primary studies at <strong>${(100 * (ah.matched_control_omit_rate || 0)).toFixed(2)}%</strong> vs <strong>${(100 * (ah.retracted_omit_rate || 0)).toFixed(2)}%</strong> for retracted primaries (diff <code>${(ah.risk_difference_pp || 0).toFixed(2)} pp</code>, Fisher <code>p=${ah.fisher_p ? ah.fisher_p.toFixed(4) : "—"}</code>). Additionally, <strong>${ah.g1_pre_notice_count || 6}/10</strong> G1 reviews were published before G0's retraction notice, and seed clustering reduced H_A4's effective sample size to <code>N_eff=${ah.h_a4_n_eff || 75}</code> (<code>DEFF=${ah.h_a4_deff || 2}</code>). Conversely, <code>chain_01 (PMC8380115)</code> contained the retracted Surgisphere NEJM paper (n=89,105) inside a quantitative <code>&lt;table-wrap&gt;</code> mislabeled as <code>passing_background</code>.`;

    const vcColor = {
      SUPPORTED: "#115e49",
      FALSIFIED: "#b91c1c",
      PRACTICALLY_NEGLIGIBLE: "#b45309",
      INCONCLUSIVE: "#4b5563",
    };
    document.getElementById("a2-hyp-tbody").innerHTML = (res.hypotheses || []).map((h) => `
      <tr style="border-bottom:1px solid var(--border)">
        <td class="mono" style="padding:8px;font-weight:700">${esc(h.id)}</td>
        <td style="padding:8px">${esc(h.title)}</td>
        <td style="padding:8px;font-size:0.8rem">${esc(h.observed_summary)}</td>
        <td class="mono" style="padding:8px">${esc(h.raw_p_display)}</td>
        <td class="mono" style="padding:8px">${esc(h.bh_q_display)}</td>
        <td class="mono" style="padding:8px;font-weight:700;color:${vcColor[h.verdict] || "#141513"}">${esc(h.verdict)}</td>
      </tr>`).join("");

    // Temporal slider
    const snaps = snapDoc.snapshots || [];
    const slider = document.getElementById("a2-temp-slider");
    slider.max = String(Math.max(0, snaps.length - 1));
    slider.value = slider.max;
    function renderSnap() {
      const s = snaps[Number(slider.value)];
      if (!s) return;
      document.getElementById("a2-temp-label").textContent = s.cutoff_date;
      const st = s.reconstruction_states || {};
      document.getElementById("a2-temp-detail").innerHTML =
        `<div class="mono" style="font-size:0.83rem">
          Cumulative RW retractions: <strong>${s.cumulative_rw_retractions.toLocaleString()}</strong> ·
          EoCs: <strong>${s.cumulative_rw_eocs.toLocaleString()}</strong> ·
          Published G1 reviews: <strong>${s.cumulative_g1_reviews.toLocaleString()}</strong>
          (exposed at cutoff: <strong>${s.cumulative_g1_citing_retracted_at_cutoff.toLocaleString()}</strong>, EoC: <strong>${(s.cumulative_g1_citing_eoc_at_cutoff || 0).toLocaleString()}</strong>, post-notice at pub: <strong>${s.cumulative_g1_post_notice_at_publication.toLocaleString()}</strong>) ·
          Cumulative G2 edges: <strong>${s.cumulative_g2_edges.toLocaleString()}</strong><br>
          Reconstructed syntheses published: <strong>${s.reconstructed_syntheses_published}</strong> —
          UNFLAGGED: <strong>${st.UNFLAGGED || 0}</strong> ·
          EOC_CAUTION: <strong>${st.EOC_CAUTION || 0}</strong> ·
          AFFECTED_ROBUST: <strong>${st.AFFECTED_ROBUST || 0}</strong> ·
          AFFECTED_MATERIAL: <strong>${st.AFFECTED_MATERIAL || 0}</strong> ·
          SIGNIFICANCE_FLIPPED: <strong>${st.SIGNIFICANCE_FLIPPED || 0}</strong> ·
          ALL_STUDIES_REMOVED: <strong>${st.ALL_STUDIES_REMOVED || 0}</strong>
        </div>`;
    }
    slider.addEventListener("input", renderSnap);
    renderSnap();

    document.getElementById("a2-edb5-note").textContent = edb.honest_note || "";
    document.getElementById("a2-edb5-tbody").innerHTML = Object.entries(edb.baselines || {}).map(([name, b]) => `
      <tr style="border-bottom:1px solid var(--border)">
        <td class="mono" style="padding:8px">${esc(name)}</td>
        <td class="mono" style="padding:8px">${b.exact_correct}</td>
        <td class="mono" style="padding:8px">${b.total}</td>
        <td class="mono" style="padding:8px"><strong>${(100 * b.accuracy).toFixed(2)}%</strong></td>
      </tr>`).join("");

    // Live browser WebCrypto Ed25519 verification button
    document.getElementById("btn-verify-a2-ledger").addEventListener("click", async () => {
      const status = document.getElementById("a2-verify-status");
      status.textContent = "Verifying /data/aletheia-ii-ledger-export.json via WebCrypto Ed25519...";
      try {
        const [expR, keyR] = await Promise.all([
          fetch("/data/aletheia-ii-ledger-export.json"),
          fetch("/data/aletheia_ii_public_key.pem"),
        ]);
        const expText = await expR.text();
        const keyPem = await keyR.text();
        const expJson = JSON.parse(expText);
        if (window.EstCheckVerifier && typeof window.EstCheckVerifier.verifyFullExport === "function") {
          const obsCount = (expJson.observations || []).length;
          const out = await window.EstCheckVerifier.verifyFullExport(expJson, keyPem, Math.max(0, obsCount - 1), null);
          status.style.color = out.ok ? "#115e49" : "#b91c1c";
          status.textContent = out.ok
            ? `VERIFIED OK — ${out.records_authenticated || 0}/${out.record_count || obsCount} signed Ed25519 records + intact SHA-256 chain (key_id ${out.key_id || "—"})`
            : `VERIFICATION FAILED: ${JSON.stringify(out)}`;
        } else {
          status.textContent = "Verifier script not loaded.";
        }
      } catch (err) {
        status.style.color = "#b91c1c";
        status.textContent = `Verification error: ${err.message}`;
      }
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
