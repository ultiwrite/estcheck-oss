// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function badge(verdict) {
    const v = String(verdict || "");
    if (v === "SUPPORTED") return `<span style="color:#115e49;font-weight:700">${esc(v)}</span>`;
    if (v === "FALSIFIED" || v === "PARTIALLY_REFUTED") return `<span style="color:#8a2c2c;font-weight:700">${esc(v)}</span>`;
    return `<span style="color:#b45309;font-weight:700">${esc(v)}</span>`;
  }

  async function init() {
    try {
      const [rr, er, ir] = await Promise.all([
        fetch("/data/anagnorisis_research.json"),
        fetch("/data/edbench_v4_results.json"),
        fetch("/data/anagnorisis_indirect_chains.json"),
      ]);
      const research = await rr.json();
      const edb = await er.json();
      const ind = await ir.json();

      if (ind.summary) {
        document.getElementById("kpi-indirect").textContent =
          `${ind.summary.g2_indirect_without_g0_count}/${ind.summary.g2_candidates_checked}`;
      }

      const hyps = research.hypotheses || [];
      document.getElementById("hyp-table-body").innerHTML = hyps
        .map(
          (h) =>
            `<tr style="border-bottom:1px solid var(--border)">` +
            `<td style="padding:8px"><code>${esc(h.id)}</code></td>` +
            `<td style="padding:8px">${esc(h.title)}</td>` +
            `<td style="padding:8px">${esc(h.observed_summary)}</td>` +
            `<td style="padding:8px;font-family:var(--font-mono)">${esc(h.raw_p_display)}</td>` +
            `<td style="padding:8px;font-family:var(--font-mono)">${esc(h.bh_q_display)}</td>` +
            `<td style="padding:8px">${badge(h.verdict)}</td></tr>`
        )
        .join("");

      const bmap = edb.baselines_eval_sealed || {};
      document.getElementById("edbv4-table-body").innerHTML = Object.entries(bmap)
        .map(
          ([k, m]) =>
            `<tr style="border-bottom:1px solid var(--border)">` +
            `<td style="padding:8px"><code>${esc(k)}</code></td>` +
            `<td style="padding:8px">${m.point_accuracy_within_0_5.toFixed(3)}</td>` +
            `<td style="padding:8px">${m.probabilistic_interval_metrics.winkler_score_0_05.toFixed(3)}</td>` +
            `<td style="padding:8px">${m.partial_identification_set_metrics.mean_hausdorff_distance.toFixed(3)}</td>` +
            `<td style="padding:8px">${m.retraction_temporal_gate_accuracy.toFixed(3)}</td>` +
            `<td style="padding:8px">${m.multilingual_9lang_accuracy.toFixed(3)}</td></tr>`
        )
        .join("");
    } catch (err) {
      document.getElementById("hyp-table-body").innerHTML =
        `<tr><td colspan="6" style="padding:10px">Error loading data: ${esc(err)}</td></tr>`;
    }

    const btn = document.getElementById("btn-verify-anag");
    const out = document.getElementById("verify-anag-out");
    if (btn && out) {
      btn.addEventListener("click", async () => {
        out.textContent = "Verifying Ed25519 signatures and RFC 6962 proofs in browser WebCrypto...";
        try {
          const [lr, kr] = await Promise.all([
            fetch("/data/anagnorisis-ledger-export.json"),
            fetch("/data/anagnorisis_public_key.pem"),
          ]);
          const ledgerDoc = await lr.json();
          const pem = await kr.text();
          if (!window.EstCheckVerifier || typeof window.EstCheckVerifier.verifyFullExport !== "function") {
            throw new Error("EstCheckVerifier.verifyFullExport not loaded");
          }
          const obsCount = (ledgerDoc.observations || []).length;
          const res = await window.EstCheckVerifier.verifyFullExport(ledgerDoc, pem, Math.max(0, obsCount - 1), null);
          out.textContent = JSON.stringify(res, null, 2);
        } catch (err) {
          out.textContent = "Verification error: " + String(err);
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
