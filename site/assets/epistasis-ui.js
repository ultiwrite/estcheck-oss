// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Project EPISTASIS (v0.13.0) Observatory UI & Browser WebCrypto Ledger #10 Verifier.

(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function badgeColor(verdict) {
    if (verdict === "SUPPORTED") return "background:#dcfce7;color:#14532d;border:1px solid #86efac";
    if (verdict === "FALSIFIED") return "background:#fee2e2;color:#7f1d1d;border:1px solid #fca5a5";
    return "background:#fef3c7;color:#78350f;border:1px solid #fcd34d";
  }

  function renderKpis(data) {
    var grid = document.getElementById("ep-kpi-grid");
    if (!grid) return;
    var f = data.funnel || {};
    var tot = data.fresh_cohort_totals || {};
    var vc = data.verdict_counts || {};
    var dev = data.dev_corpus_comparison || {};
    var cards = [
      ["Discovered (NCBI)", String(f.discovered_candidates || 0), "OA MA metadata"],
      ["Fresh S3 Bundles", String(f.xml_acquired || 0), "Disjoint from v0.12.0"],
      ["Supplements Fetched", String(f.supp_files_downloaded || 0), ".csv/.xlsx/.docx/.pdf"],
      ["Fresh Yield (XML+Supp)", String(f.combined_reconstructible_articles || 0) + "/" + String(f.xml_parsed || 0), String(tot.syntheses_analyzed || 0) + " syntheses analyzed"],
      ["Dev Cache Lift", String(dev.v012_strict_articles || 85) + " \u2192 " + String(dev.v013_multiscale_articles || 0), String(dev.yield_ratio_dev || 0) + "x articles"],
      ["H_E1\u2013H_E10 Verdicts", (vc.SUPPORTED || 0) + "S / " + (vc.FALSIFIED || 0) + "F / " + (vc.INCONCLUSIVE || 0) + "I", "BH-FDR \u03b1 = 0.05"],
    ];
    grid.innerHTML = cards.map(function (c) {
      return (
        '<div style="border:1px solid var(--border);background:var(--surface);padding:14px">' +
        '<div style="font-size:0.75rem;color:var(--muted);text-transform:uppercase;letter-spacing:0.04em">' + esc(c[0]) + '</div>' +
        '<div class="mono" style="font-size:1.35rem;font-weight:700;margin:4px 0">' + esc(c[1]) + '</div>' +
        '<div style="font-size:0.78rem;color:var(--muted)">' + esc(c[2]) + '</div>' +
        '</div>'
      );
    }).join("");
  }

  function renderFunnel(data) {
    var el = document.getElementById("ep-funnel-grid");
    if (!el) return;
    var f = data.funnel || {};
    var items = [
      ["Discovered", f.discovered_candidates],
      ["Excluded (Dev Overlap)", f.excluded_in_dev_cache],
      ["Selected Held-Out", f.selected_heldout_pmcids],
      ["XML Parsed", f.xml_parsed],
      ["XML Multi-Scale Hit", f.xml_multiscale_reconstructible_articles],
      ["Supp Files Downloaded", f.supp_files_downloaded],
      ["Supp Hit Articles", f.supp_reconstructible_articles],
      ["Combined Hit Articles", f.combined_reconstructible_articles],
      ["Syntheses Extracted", f.total_syntheses_extracted],
      ["DOI-Linked Rows", f.study_rows_doi_linked],
      ["Retraction-Linked", f.retraction_linked_syntheses],
      ["Zenodo Downloaded", f.zenodo_files_downloaded],
    ];
    el.innerHTML = items.map(function (it) {
      return (
        '<div style="border:1px solid var(--border);padding:8px 10px;background:var(--bg)">' +
        '<div style="font-size:0.74rem;color:var(--muted)">' + esc(it[0]) + '</div>' +
        '<div class="mono" style="font-size:1.05rem;font-weight:600">' + esc(it[1] == null ? "0" : it[1]) + '</div>' +
        '</div>'
      );
    }).join("");
  }

  function renderHypotheses(data) {
    var body = document.getElementById("ep-hyp-body");
    if (!body) return;
    var hs = data.hypotheses || [];
    body.innerHTML = hs.map(function (h) {
      return (
        '<tr style="border-bottom:1px solid var(--border);vertical-align:top">' +
        '<td class="mono" style="padding:8px;font-weight:700;white-space:nowrap">' + esc(h.id) + '</td>' +
        '<td style="padding:8px;min-width:200px">' + esc(h.title) + '</td>' +
        '<td style="padding:8px;min-width:240px">' + esc(h.observed_summary) + '</td>' +
        '<td class="mono" style="padding:8px;white-space:nowrap">' + esc(h.raw_p_display) + '</td>' +
        '<td class="mono" style="padding:8px;white-space:nowrap">' + esc(h.bh_q_display) + '</td>' +
        '<td style="padding:8px;white-space:nowrap"><span class="mono" style="padding:2px 7px;border-radius:3px;font-size:0.75rem;font-weight:600;' + badgeColor(h.verdict) + '">' + esc(h.verdict) + '</span></td>' +
        '</tr>'
      );
    }).join("");
  }

  function renderDict(id, obj) {
    var el = document.getElementById(id);
    if (!el) return;
    var keys = Object.keys(obj || {}).sort(function (a, b) { return (obj[b] || 0) - (obj[a] || 0); });
    if (!keys.length) {
      el.textContent = "None recorded.";
      return;
    }
    el.innerHTML = keys.map(function (k) {
      return '<div style="display:flex;justify-content:space-between;border-bottom:1px dashed var(--border);padding:2px 0"><span>' + esc(k) + '</span><strong>' + esc(obj[k]) + '</strong></div>';
    }).join("");
  }

  async function verifyLedger() {
    var out = document.getElementById("ep-verify-status");
    if (!out) return;
    out.textContent = "Verifying /data/epistasis-ledger-export.json via WebCrypto Ed25519...";
    try {
      var resL = await fetch("/data/epistasis-ledger-export.json");
      var resK = await fetch("/data/epistasis_public_key.pem");
      if (!resL.ok || !resK.ok) {
        out.textContent = "Ledger #10 export pending release publication.";
        return;
      }
      var ledger = await resL.json();
      var pem = await resK.text();
      if (window.EstCheckVerifier && typeof window.EstCheckVerifier.verifyFullExport === "function") {
        var obsCount = (ledger.observations || []).length;
        var ver = await window.EstCheckVerifier.verifyFullExport(ledger, pem, Math.max(0, obsCount - 1), null);
        out.style.color = ver.ok ? "#115e49" : "#b91c1c";
        out.textContent = ver.ok
          ? "VERIFIED OK \u2014 " + (ver.records_authenticated || obsCount) + "/" + (ver.record_count || obsCount) + " signed Ed25519 records + intact SHA-256 chain (key_id " + (ver.key_id || "\u2014") + ")"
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
    var btn = document.getElementById("btn-verify-ep-ledger");
    if (btn) btn.addEventListener("click", verifyLedger);

    fetch("/data/epistasis_research.json")
      .then(function (r) { return r.json(); })
      .then(function (data) {
        renderKpis(data);
        renderFunnel(data);
        renderHypotheses(data);
        var tot = data.fresh_cohort_totals || {};
        renderDict("ep-scale-dist", Object.assign({}, tot.scale_distribution, tot.provenance_distribution));
        renderDict("ep-mers-dist", tot.mers_status_counts);
      })
      .catch(function (err) {
        var el = document.getElementById("ep-funnel-grid");
        if (el) el.textContent = "Failed to load epistasis_research.json: " + String(err);
      });
  });
})();
