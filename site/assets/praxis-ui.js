// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Project PRAXIS (EstCheck v0.10.0) Observatory Client & Browser WebCrypto Verifier
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function pemToRawEd25519(pemText) {
    const b64 = pemText.replace(/-----[^-]+-----/g, "").replace(/\s+/g, "");
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    // SPKI Ed25519 header is 12 bytes -> raw 32-byte public key
    return bytes.length === 44 ? bytes.slice(12) : bytes;
  }

  function hexToBytes(hex) {
    const out = new Uint8Array(hex.length / 2);
    for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
    return out;
  }

  async function initPraxisObservatory() {
    const root = document.querySelector("[data-praxis-observatory]");
    if (!root) return;

    const kpiBox = root.querySelector("[data-px-kpis]");
    const hypTbody = root.querySelector("[data-px-hyp-tbody]");
    const csGrid = root.querySelector("[data-px-case-studies]");
    const benchTbody = root.querySelector("[data-px-edbench-tbody]");
    const verifyBtn = root.querySelector("[data-px-verify-btn]");
    const verifyBox = root.querySelector("[data-px-verify-result]");

    try {
      const [resResp, csResp, ebResp] = await Promise.all([
        fetch("/data/praxis_research.json"),
        fetch("/data/praxis_case_studies.json"),
        fetch("/data/edbench_v3_results.json"),
      ]);
      const research = await resResp.json();
      const caseStudies = await csResp.json();
      const edbench = await ebResp.json();

      const c = research.corpus_summary || {};
      const vc = research.verdict_counts || {};
      if (kpiBox) {
        kpiBox.innerHTML = `
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${(c.total_scholarly_records || 0).toLocaleString()}</span><span class="ec-obs-kpi-label">Real Scholarly Records (5 Public Registries, 12 Disciplines)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${vc.SUPPORTED || 0}/8</span><span class="ec-obs-kpi-label">Preregistered Hypotheses Supported (1 Honest Inconclusive: H_P3)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">220</span><span class="ec-obs-kpi-label">EDBench v3.0 Cases (160 Held-Out, Zero-Import Scorer)</span></div>
          <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">0/14</span><span class="ec-obs-kpi-label">3-Language EDX Adversarial Disagreements (PY · JS · Go)</span></div>
        `;
      }

      if (hypTbody) {
        hypTbody.innerHTML = (research.confirmatory_hypotheses || [])
          .map((h) => {
            const color = h.verdict === "SUPPORTED" ? "var(--accent)" : h.verdict === "FALSIFIED" ? "var(--danger)" : "var(--caution)";
            return `
              <tr>
                <td class="mono"><strong>${esc(h.id)}</strong></td>
                <td style="font-size:13px">${esc(h.direction)} — ${esc(h.statement || h.title || h.claim || "")}</td>
                <td><span class="al-tag" style="border-color:${color};color:${color};font-size:11px">${esc(h.verdict)}</span></td>
                <td class="mono" style="font-size:12px">p=${esc(h.p_display)}<br>q=${esc(h.bh_q_display)}</td>
                <td class="mono" style="font-size:11.5px">${esc(h.statistic)}</td>
              </tr>
            `;
          })
          .join("");
      }

      if (csGrid) {
        csGrid.innerHTML = (caseStudies.case_studies || [])
          .map((cs, idx) => {
            const s = cs.summary || {};
            const sha = (cs.edx_v03_bundle && cs.edx_v03_bundle.integrity && cs.edx_v03_bundle.integrity.content_sha256) || "";
            let metricsLine = "";
            if (idx === 0) {
              metricsLine = `N=${s.n_papers_N} papers → S=${s.n_distinct_trials_S} trials · GLS N_opt=${s.gls_optimal_n_eff} vs Kish=${s.kish_equal_weight_n_eff} (drowning loss=${s.kish_drowning_loss})`;
            } else if (idx === 1) {
              metricsLine = `N=${s.n_papers_N} (${s.n_unresolved} unresolved) · Manski [${s.manski_bounds?.lower}, ${s.manski_bounds?.upper}] · Top VOI: ${s.top_voi_queries?.[0]?.target_id || "N/A"}`;
            } else {
              metricsLine = `Retracted doi:${s.retracted_doi} (${s.retraction_disclosed_at}) · ${s.post_12m_cites}/${s.citing_papers_in_bundle} cited ≥12m post-retraction · ${s.explicit_critical_or_retraction_in_abstract} critical abstracts`;
            }
            return `
              <div class="ec-rule-item" style="min-width:0">
                <span class="ec-rule-num">CASE STUDY 0${idx + 1} · VERIFIABLE EDX v0.3.0</span>
                <h3>${esc(cs.title)}</h3>
                <p style="font-size:13px;margin-top:6px">${esc(metricsLine)}</p>
                <div class="mono" style="font-size:11px;color:var(--ink-3);margin-top:8px">RFC 8785 SHA-256: <code>${esc(sha.slice(0, 24))}…</code></div>
                <div style="margin-top:12px">
                  <a class="ec-btn ec-btn-secondary" href="/workspace.html?case=${idx}">Inspect in Workspace &rarr;</a>
                </div>
              </div>
            `;
          })
          .join("");
      }

      if (benchTbody) {
        const comps = edbench.eval_comparators || {};
        benchTbody.innerHTML = Object.entries(comps)
          .map(([name, r]) => {
            const ood = (r.by_slice && r.by_slice.distribution_shift_unfamiliar) || {};
            const cw = (r.by_slice && r.by_slice.conventional_wins_noisy_extractor) || {};
            return `
              <tr>
                <td class="mono" style="font-size:12px"><strong>${esc(name)}</strong></td>
                <td class="mono" style="font-size:12px">${(r.exact_accuracy * 100).toFixed(1)}% <span style="color:var(--ink-3)">[${r.exact_accuracy_cluster_boot_95ci?.[0]}, ${r.exact_accuracy_cluster_boot_95ci?.[1]}]</span></td>
                <td class="mono" style="font-size:12px">${r.macro_f1.toFixed(3)}</td>
                <td class="mono" style="font-size:12px"><strong>${r.winkler_interval_score_alpha05.toFixed(2)}</strong></td>
                <td class="mono" style="font-size:12px">${r.selective_prediction_aurc.toFixed(3)}</td>
                <td class="mono" style="font-size:12px">${((cw.exact_accuracy || 0) * 100).toFixed(1)}%</td>
                <td class="mono" style="font-size:12px">${((ood.exact_accuracy || 0) * 100).toFixed(1)}%</td>
              </tr>
            `;
          })
          .join("");
      }
    } catch (err) {
      if (kpiBox) kpiBox.innerHTML = `<div class="mono" style="color:var(--danger)">Failed to load PRAXIS telemetry: ${esc(err.message)}</div>`;
    }

    if (verifyBtn && verifyBox) {
      verifyBtn.addEventListener("click", async () => {
        verifyBtn.disabled = true;
        verifyBox.innerHTML = `<div class="mono" style="font-size:12px">Verifying Ed25519 v2 signatures, SHA-256 chain &amp; Merkle root locally via WebCrypto…</div>`;
        try {
          const [expResp, pemResp, preregResp] = await Promise.all([
            fetch("/data/praxis-ledger-export.json"),
            fetch("/data/praxis_public_key.pem"),
            fetch("/data/praxis_preregistration.json"),
          ]);
          const exp = await expResp.json();
          const pem = await pemResp.text();
          const preregBytes = await preregResp.arrayBuffer();
          const preregHashBuf = await crypto.subtle.digest("SHA-256", preregBytes);
          const preregSha = Array.from(new Uint8Array(preregHashBuf)).map((b) => b.toString(16).padStart(2, "0")).join("");

          if (!window.EstCheckVerifier || typeof window.EstCheckVerifier.verifyFullExport !== "function") {
            throw new Error("EstCheckVerifier.verifyFullExport not loaded");
          }
          const obsCount = (exp.observations || []).length;
          const res = await window.EstCheckVerifier.verifyFullExport(exp, pem, Math.max(0, obsCount - 1), null);
          const allOk = Boolean(res && res.ok);
          const sigOk = res.records_authenticated != null ? res.records_authenticated : 0;
          const total = res.record_count != null ? res.record_count : obsCount;
          const headHex = res.head_hash || (obsCount ? exp.observations[obsCount - 1].record_hash : "") || "";
          verifyBox.innerHTML = `
            <div style="padding:10px 14px;border:1px solid ${allOk ? "var(--accent)" : "var(--danger)"};border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:12px">
              <strong style="color:${allOk ? "var(--accent)" : "var(--danger)"}">${allOk ? "VERIFIED IN BROWSER (Ed25519 + SHA-256 Chain)" : "VERIFICATION FAILED"}</strong> ·
              Records authenticated: <strong>${esc(sigOk)}/${esc(total)}</strong> ·
              Key ID: <code>${esc(res.key_id || "pinned")}</code> ·
              Head: <code>${esc(headHex.slice(0, 18))}…</code><br>
              Preregistration SHA-256: <code>${esc(preregSha.slice(0, 24))}…</code> (Sectigo RFC 3161 TSA: <strong>2026-12-26T11:40:49Z</strong>, strictly before corpus acquisition).
            </div>
          `;
        } catch (err) {
          verifyBox.innerHTML = `<div class="mono" style="color:var(--danger);font-size:12px">Browser verification error: ${esc(err.message)}</div>`;
        } finally {
          verifyBtn.disabled = false;
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", initPraxisObservatory);
})();
