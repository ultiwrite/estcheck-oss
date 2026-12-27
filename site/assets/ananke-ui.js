// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Project ANANKE (v0.14.0) Observatory UI & Browser WebCrypto Ledger #11 Verifier.

(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function badgeStyle(verdict) {
    if (verdict === "SUPPORTED") return "background:#dcfce7;color:#14532d;border:1px solid #86efac";
    if (verdict === "FALSIFIED") return "background:#fee2e2;color:#7f1d1d;border:1px solid #fca5a5";
    if (verdict === "PROSPECTIVE_LOCKED_PENDING_FUTURE_OUTCOMES") return "background:#e0e7ff;color:#1e3a8a;border:1px solid #a5b4fc";
    return "background:#fef3c7;color:#78350f;border:1px solid #fcd34d";
  }

  function renderKpis(data) {
    var grid = document.getElementById("ak-kpi-grid");
    if (!grid) return;
    var co = data.cohorts || {};
    var nat = co.natural_fresh || {};
    var ret = co.retraction_enriched || {};
    var vc = data.verdict_counts || {};
    var idb = data.identity_benchmark || {};
    var ext = data.external_baselines || {};
    var cards = [
      ["Natural Candidates", String(nat.candidate_ids_disjoint || 0), String(nat.xml_acquired || 0) + " disjoint S3 XMLs + " + String(nat.supps_downloaded || 0) + " supps"],
      ["Genuine Nat. Tables", String(nat.genuine_primary_study_syntheses || 0), String(nat.unique_genuine_articles || 0) + " unique PMCIDs"],
      ["Retraction-Enriched", String(ret.xml_parsed || 0) + " XMLs", String(ret.pooled_flagged_rows_total || 0) + " pooled flagged rows"],
      ["Identity Bench FMR", ((idb.false_merge_rate || 0) * 100).toFixed(1) + "%", "Recall " + ((idb.tp_recall || 0) * 100).toFixed(0) + "% (40 hard negs)"],
      ["External Parity", String(ext.checks_passed || 0) + "/" + String(ext.checks_total || 0), "statsmodels + metafor + CR2"],
      ["H_AK1–H_AK12", (vc.SUPPORTED || 0) + "S / " + (vc.FALSIFIED || 0) + "F / " + (vc.INCONCLUSIVE || 0) + "I / " + (vc.PROSPECTIVE_LOCKED_PENDING_FUTURE_OUTCOMES || 0) + "P", "BH-FDR α = 0.05"],
    ];
    grid.innerHTML = cards.map(function (c) {
      return (
        '<div style="border:1px solid var(--border);background:var(--surface);padding:14px">' +
        '<div style="font-size:0.74rem;color:var(--muted);text-transform:uppercase;letter-spacing:0.04em">' + esc(c[0]) + '</div>' +
        '<div class="mono" style="font-size:1.3rem;font-weight:700;margin:4px 0">' + esc(c[1]) + '</div>' +
        '<div style="font-size:0.78rem;color:var(--muted)">' + esc(c[2]) + '</div>' +
        '</div>'
      );
    }).join("");
  }

  function renderHypotheses(data) {
    var body = document.getElementById("ak-hyp-body");
    if (!body) return;
    var hs = data.hypotheses || [];
    body.innerHTML = hs.map(function (h) {
      return (
        '<tr style="border-bottom:1px solid var(--border);vertical-align:top">' +
        '<td class="mono" style="padding:8px;font-weight:700;white-space:nowrap">' + esc(h.id) + '</td>' +
        '<td class="mono" style="padding:8px;font-size:0.76rem;color:var(--muted)">' + esc(h.cohort) + '</td>' +
        '<td style="padding:8px;min-width:240px">' + esc(h.observed_summary) + '</td>' +
        '<td class="mono" style="padding:8px;white-space:nowrap">' + esc(h.raw_p_display) + '</td>' +
        '<td class="mono" style="padding:8px;white-space:nowrap">' + esc(h.bh_q_display) + '</td>' +
        '<td style="padding:8px;white-space:nowrap"><span class="mono" style="padding:2px 7px;border-radius:3px;font-size:0.72rem;font-weight:600;' + badgeStyle(h.verdict) + '">' + esc(h.verdict) + '</span></td>' +
        '</tr>'
      );
    }).join("");
  }

  function renderBoxes(data) {
    var extBox = document.getElementById("ak-baselines-box");
    if (extBox) {
      var ext = data.external_baselines || {};
      var adv = data.adversarial_v2_summary || {};
      var ns = (adv.null_summary_alpha_05 || {});
      var cr2 = ns["CR2-RVE"] || {};
      var dl = ns["DL"] || {};
      var reml = ns["REML"] || {};
      extBox.innerHTML =
        "<p style='margin:0 0 6px'><strong>statsmodels " + esc(ext.statsmodels_version || "—") + " + metafor dat.bcg + Bell–McCaffrey CR2:</strong> " + esc(ext.checks_passed || 0) + "/" + esc(ext.checks_total || 0) + " checks passed.</p>" +
        "<p style='margin:0 0 6px'><strong>16-Scenario Adversarial v2 (all " + esc(adv.n_null_scenarios || 13) + " null scenarios):</strong> CR2-RVE median FPR=" + esc(cr2.median_fpr) + ", worst=" + esc(cr2.worst_fpr) + " vs REML worst=" + esc(reml.worst_fpr) + ", DL worst=" + esc(dl.worst_fpr) + ".</p>" +
        "<p style='margin:0;color:var(--muted)'>Note: Software cross-checks do not constitute independent third-party human reproduction (EXTERNALLY_REPRODUCED = 0).</p>";
    }
    var coBox = document.getElementById("ak-cohorts-box");
    if (coBox) {
      var co = data.cohorts || {};
      var nf = co.natural_fresh || {};
      var rt = co.retraction_enriched || {};
      var ne = co.natural_experiments || {};
      var hr = co.historical_reanalysis_aletheia_ii || {};
      coBox.innerHTML =
        "<div><strong>Natural fresh (disjoint):</strong> " + esc(nf.xml_parsed || 0) + " parsed → " + esc(nf.genuine_primary_study_syntheses || 0) + " genuine tables</div>" +
        "<div><strong>Retraction-enriched (non-prevalence):</strong> " + esc(rt.xml_parsed || 0) + " parsed → " + esc(rt.rw_xref_table_hits || 0) + " RW &lt;xref&gt; hits, " + esc(rt.pooled_flagged_rows_total || 0) + " pooled flagged rows</div>" +
        "<div><strong>Natural experiments:</strong> " + esc(ne.xml_parsed || 0) + " updated/corrigendum XMLs (" + esc(ne.paired_orig_updated_aligned || 0) + " aligned pairs)</div>" +
        "<div><strong>Historical ALETHEIA II reanalysis:</strong> " + esc(hr.xml_parsed || 0) + " parsed → " + esc(hr.genuine_syntheses || 0) + " genuine tables</div>";
    }
    var tsaEl = document.getElementById("ak-tsa-meta");
    if (tsaEl) {
      var ptsa = data.prospective_registry_tsa || {};
      tsaEl.textContent = "Preregistration TSA: " + (data.preregistration_tsa_utc || "—") +
        " | Prospective Registry TSA (H_AK12): " + (ptsa.time_stamp_text || "—") +
        " (SHA-256 " + String(ptsa.target_sha256 || "").slice(0, 16) + "...)";
    }
  }

  async function verifyLedger() {
    var out = document.getElementById("ak-verify-status");
    if (!out) return;
    out.style.color = "var(--muted)";
    out.textContent = "Verifying /data/ananke-ledger-export.json via WebCrypto Ed25519...";
    try {
      var resL = await fetch("/data/ananke-ledger-export.json");
      var resK = await fetch("/data/ananke_public_key.pem");
      if (!resL.ok || !resK.ok) {
        out.textContent = "Ledger #11 export pending release publication.";
        return;
      }
      var ledger = await resL.json();
      var pem = await resK.text();
      if (window.EstCheckVerifier && typeof window.EstCheckVerifier.verifyFullExport === "function") {
        var obsCount = (ledger.observations || []).length;
        var ver = await window.EstCheckVerifier.verifyFullExport(ledger, pem, Math.max(0, obsCount - 1), null);
        out.style.color = ver.ok ? "#115e49" : "#b91c1c";
        out.textContent = ver.ok
          ? "VERIFIED OK — " + (ver.records_authenticated || obsCount) + "/" + (ver.record_count || obsCount) + " signed Ed25519 records + intact SHA-256 chain (key_id " + (ver.key_id || "—") + ")"
          : "VERIFICATION FAILED: " + JSON.stringify(ver);
      } else {
        out.textContent = "Verifier script not loaded.";
      }
    } catch (err) {
      out.style.color = "#b91c1c";
      out.textContent = "Verification error: " + String(err);
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    var btn = document.getElementById("btn-verify-ak-ledger");
    if (btn) btn.addEventListener("click", verifyLedger);

    fetch("/data/ananke_research.json")
      .then(function (r) { return r.json(); })
      .then(function (data) {
        renderKpis(data);
        renderHypotheses(data);
        renderBoxes(data);
        verifyLedger();
      })
      .catch(function (err) {
        var el = document.getElementById("ak-kpi-grid");
        if (el) el.textContent = "Failed to load ananke_research.json: " + String(err);
      });
  });
})();
