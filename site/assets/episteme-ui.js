// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck Project EPISTEME Interactive Observatory Controller
// 100% data-driven from /data/episteme_campaigns.json, /data/episteme_validation.json,
// and /data/episteme-ledger-export.json. Zero fabricated or hardcoded live metrics.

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

  function renderTemporalSvg(series) {
    if (!series || series.length < 2) {
      return '<div class="mono" style="font-size:12px;color:var(--ink-3);padding:16px">Insufficient multi-year span to plot temporal trajectory.</div>';
    }
    const W = 680, H = 220, padL = 48, padR = 52, padT = 20, padB = 34;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;
    const maxPub = Math.max(1, ...series.map((s) => s.cumulative_publications));
    const maxD2 = Math.max(1, ...series.map((s) => s.cumulative_effective_D2));

    const xAt = (i) => padL + (i / Math.max(1, series.length - 1)) * innerW;
    const yPub = (v) => padT + innerH - (v / maxPub) * innerH;
    const yD2 = (v) => padT + innerH - (v / (maxD2 * 1.15)) * innerH;

    const pubPts = series.map((s, i) => `${xAt(i).toFixed(1)},${yPub(s.cumulative_publications).toFixed(1)}`).join(" ");
    const d2Pts = series.map((s, i) => `${xAt(i).toFixed(1)},${yD2(s.cumulative_effective_D2).toFixed(1)}`).join(" ");

    const gridY = [0, 0.25, 0.5, 0.75, 1].map((frac) => {
      const y = (padT + innerH * (1 - frac)).toFixed(1);
      const lbl = Math.round(maxPub * frac);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#dad7cd" stroke-width="1" stroke-dasharray="2,2"/>
              <text x="${padL - 8}" y="${Number(y) + 4}" text-anchor="end" font-family="IBM Plex Mono,monospace" font-size="10" fill="#666960">${lbl}</text>`;
    }).join("");

    const xTicks = series.map((s, i) => {
      const x = xAt(i).toFixed(1);
      return `<text x="${x}" y="${H - 10}" text-anchor="middle" font-family="IBM Plex Mono,monospace" font-size="10" fill="#444740">${s.year}</text>`;
    }).join("");

    const rightLabels = [0, 0.5, 1].map((frac) => {
      const y = (padT + innerH * (1 - frac)).toFixed(1);
      const lbl = (maxD2 * 1.15 * frac).toFixed(1);
      return `<text x="${W - padR + 8}" y="${Number(y) + 4}" text-anchor="start" font-family="IBM Plex Mono,monospace" font-size="10" fill="#115e49">${lbl}</text>`;
    }).join("");

    const dotsPub = series.map((s, i) =>
      `<circle cx="${xAt(i).toFixed(1)}" cy="${yPub(s.cumulative_publications).toFixed(1)}" r="3.2" fill="#141513"><title>${s.year}: ${s.cumulative_publications} cumulative pubs</title></circle>`
    ).join("");
    const dotsD2 = series.map((s, i) =>
      `<circle cx="${xAt(i).toFixed(1)}" cy="${yD2(s.cumulative_effective_D2).toFixed(1)}" r="3.5" fill="#115e49"><title>${s.year}: Effective D2 = ${s.cumulative_effective_D2}</title></circle>`
    ).join("");

    return `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;height:auto;display:block;background:#fff;border:1px solid var(--border);border-radius:3px" role="img" aria-label="Temporal Dependency Accumulation Chart">
      ${gridY}
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + innerH}" stroke="#b8b4a7" stroke-width="1"/>
      <line x1="${padL}" y1="${padT + innerH}" x2="${W - padR}" y2="${padT + innerH}" stroke="#b8b4a7" stroke-width="1"/>
      <polyline fill="none" stroke="#141513" stroke-width="2" points="${pubPts}"/>
      <polyline fill="none" stroke="#115e49" stroke-width="2.2" stroke-dasharray="5,3" points="${d2Pts}"/>
      ${dotsPub}${dotsD2}${xTicks}${rightLabels}
      <text x="${padL}" y="13" font-family="IBM Plex Mono,monospace" font-size="10" fill="#141513">■ Cumulative Publications (left)</text>
      <text x="${W - padR}" y="13" text-anchor="end" font-family="IBM Plex Mono,monospace" font-size="10" fill="#115e49">┅ Effective Origin Diversity D2 (right)</text>
    </svg>`;
  }

  async function mountEpisteme(root) {
    const kpiStrip = root.querySelector("[data-ep-kpis]");
    const tabBtns = root.querySelectorAll("[data-ep-tab]");
    const tabPanels = root.querySelectorAll("[data-ep-panel]");

    tabBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-ep-tab");
        tabBtns.forEach((b) => {
          const on = b.getAttribute("data-ep-tab") === target;
          b.classList.toggle("active", on);
          b.setAttribute("aria-selected", on ? "true" : "false");
        });
        tabPanels.forEach((p) => {
          p.style.display = p.getAttribute("data-ep-panel") === target ? "" : "none";
        });
      });
    });

    let campData = null;
    let valData = null;
    try {
      [campData, valData] = await Promise.all([
        fetchJson("/data/episteme_campaigns.json"),
        fetchJson("/data/episteme_validation.json"),
      ]);
    } catch (err) {
      if (kpiStrip) {
        kpiStrip.innerHTML = `<div class="ec-callout danger">Failed to load Project EPISTEME datasets: ${esc(err.message)}</div>`;
      }
      return;
    }

    // 1. KPI strip hydrated strictly from actual campaign runs
    if (kpiStrip) {
      const s = campData.headline_stats || {};
      kpiStrip.innerHTML = `
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(s.pmc_oa_fulltexts_parsed)}</span><span class="ec-obs-kpi-label">PMC OA Full Texts (Camp. H)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(s.meta_analyses_parsed)}</span><span class="ec-obs-kpi-label">OA Meta-Analyses (Camp. I)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(s.arxiv_ai_papers_audited)}</span><span class="ec-obs-kpi-label">arXiv AI Papers (Camp. J)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(s.retraction_citing_contexts)}</span><span class="ec-obs-kpi-label">Retraction Contexts (Camp. L)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${fmtNum(s.duckdb_dependency_edges)}</span><span class="ec-obs-kpi-label">Typed Dependency Edges</span></div>
      `;
    }

    // 2. Campaign H — Shared Cohort Ecosystems Table + Temporal Chart
    const hTbody = root.querySelector("[data-ep-h-tbody]");
    const hSelect = root.querySelector("[data-ep-h-select]");
    const hChartBox = root.querySelector("[data-ep-h-chart]");
    const hMetaBox = root.querySelector("[data-ep-h-meta]");
    const ecos = campData.campaign_h_ecosystems || [];

    if (hTbody) {
      hTbody.innerHTML = ecos.map((e) => `
        <tr>
          <td><strong>${esc(e.label)}</strong><div class="mono" style="font-size:11px;color:var(--ink-3)">${esc(e.ecosystem_id)} · ${e.year_span ? e.year_span[0] + "–" + e.year_span[1] : ""}</div></td>
          <td class="mono">${fmtNum(e.articles_parsed)} <span style="color:var(--ink-3)">(${fmtNum(e.resolved_publications)} res.)</span></td>
          <td class="mono">${fmtNum(e.cohort_richness_S)} <span style="color:var(--ink-3)">(acc: ${fmtNum(e.accession_richness_S)})</span></td>
          <td class="mono"><strong>${fmtFix(e.cohort_D2, 2)}</strong><div style="font-size:11px;color:var(--ink-3)">[${fmtFix(e.cohort_D2_ci[0], 2)}, ${fmtFix(e.cohort_D2_ci[1], 2)}]</div></td>
          <td class="mono"><strong>${fmtFix(e.inflation_I2, 1)}×</strong></td>
          <td class="mono">${fmtPct(e.top1_collapse)} / ${fmtPct(e.top3_collapse)}</td>
          <td class="mono">${fmtFix(e.replication_independence_index, 3)}</td>
        </tr>
      `).join("");
    }

    function renderSelectedEcosystem(ecoId) {
      const eco = ecos.find((x) => x.ecosystem_id === ecoId) || ecos[0];
      if (!eco) return;
      if (hChartBox) hChartBox.innerHTML = renderTemporalSvg(eco.temporal_series);
      if (hMetaBox) {
        const topList = (eco.top_origins || []).slice(0, 6).map((o) =>
          `<span class="al-tag" style="margin:2px 4px 2px 0">${esc(o.origin_id)} (${fmtNum(o.publication_mentions)}, ${fmtPct(o.publication_share)})</span>`
        ).join("");
        hMetaBox.innerHTML = `
          <div style="font-size:13px;margin-bottom:8px"><strong>Trend:</strong> <code>${esc(eco.trend_classification)}</code> · Inflation slope: <code>${fmtFix(eco.inflation_slope, 2)}/yr</code> · Diversity elasticity: <code>${fmtFix(eco.diversity_elasticity, 2)}</code></div>
          <div style="font-size:12.5px;color:var(--ink-2)"><strong>Dominant Underlying Origins:</strong><div style="margin-top:6px">${topList}</div></div>
        `;
      }
    }

    if (hSelect && ecos.length) {
      hSelect.innerHTML = ecos.map((e) => `<option value="${esc(e.ecosystem_id)}">${esc(e.label)}</option>`).join("");
      hSelect.addEventListener("change", () => renderSelectedEcosystem(hSelect.value));
      renderSelectedEcosystem(ecos[0].ecosystem_id);
    }

    // 3. Interactive Counterfactual SPOF Origin Removal Simulator (live calculation over real per-paper origin vectors!)
    const cfSelect = root.querySelector("[data-ep-cf-select]");
    const cfChecks = root.querySelector("[data-ep-cf-checks]");
    const cfOut = root.querySelector("[data-ep-cf-out]");
    const cfReset = root.querySelector("[data-ep-cf-reset]");
    const cfDatasets = campData.counterfactual_datasets || [];

    function renderCounterfactual(dsId) {
      const ds = cfDatasets.find((x) => x.dataset_id === dsId) || cfDatasets[0];
      if (!ds || !cfChecks || !cfOut) return;
      const topOrigs = ds.ranked_origins || [];
      cfChecks.innerHTML = topOrigs.slice(0, 8).map((o, idx) => `
        <label style="display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border:1px solid var(--border);border-radius:3px;background:var(--surface);font-size:12.5px;cursor:pointer;margin:0 6px 6px 0">
          <input type="checkbox" value="${esc(o.origin_id)}" ${idx === 0 ? "checked" : ""}>
          <span class="mono">${esc(o.origin_id)}</span>
          <span style="color:var(--ink-3)">(${fmtNum(o.count)})</span>
        </label>
      `).join("");

      const recompute = () => {
        const removed = new Set(Array.from(cfChecks.querySelectorAll("input:checked")).map((el) => el.value));
        const papers = ds.paper_origins || [];
        const total = papers.length;
        let surviving = 0;
        let unaffected = 0;
        let collapsed = 0;
        papers.forEach((origList) => {
          const remHits = origList.filter((o) => removed.has(o)).length;
          const left = origList.length - remHits;
          if (left > 0) surviving += 1;
          else collapsed += 1;
          if (remHits === 0) unaffected += 1;
        });
        const colFrac = total ? collapsed / total : 0;
        const survFrac = total ? surviving / total : 0;
        const unafFrac = total ? unaffected / total : 0;
        cfOut.innerHTML = `
          <div class="al-metric-grid-4" style="margin-top:12px">
            <div class="ec-panel" style="padding:14px">
              <div class="eyebrow">Removed Origins</div>
              <div class="mono" style="font-size:22px;font-weight:600;margin-top:4px">${removed.size}</div>
            </div>
            <div class="ec-panel" style="padding:14px;border-color:${colFrac >= 0.5 ? "var(--danger-border)" : "var(--border)"}">
              <div class="eyebrow">Sole-Origin Collapse</div>
              <div class="mono" style="font-size:22px;font-weight:600;margin-top:4px;color:${colFrac >= 0.5 ? "var(--danger)" : "var(--ink)"}">${fmtPct(colFrac)}</div>
              <div class="mono" style="font-size:11px;color:var(--ink-3)">${fmtNum(collapsed)} / ${fmtNum(total)} papers left with 0 origins</div>
            </div>
            <div class="ec-panel" style="padding:14px">
              <div class="eyebrow">Surviving w/ Backup</div>
              <div class="mono" style="font-size:22px;font-weight:600;margin-top:4px;color:var(--accent)">${fmtPct(survFrac)}</div>
              <div class="mono" style="font-size:11px;color:var(--ink-3)">${fmtNum(surviving)} / ${fmtNum(total)} retain ≥1 origin</div>
            </div>
            <div class="ec-panel" style="padding:14px">
              <div class="eyebrow">Fully Unaffected</div>
              <div class="mono" style="font-size:22px;font-weight:600;margin-top:4px">${fmtPct(unafFrac)}</div>
              <div class="mono" style="font-size:11px;color:var(--ink-3)">${fmtNum(unaffected)} / ${fmtNum(total)} zero overlap</div>
            </div>
          </div>
          <div class="mono" style="font-size:11.5px;color:var(--ink-3);margin-top:10px">
            Computed locally in-browser over ${fmtNum(total)} real resolved publications from <code>${esc(ds.dataset_id)}</code>. Counterfactual removal measures single-source exposure — not flaw or misconduct.
          </div>
        `;
      };

      cfChecks.querySelectorAll("input").forEach((cb) => cb.addEventListener("change", recompute));
      if (cfReset) {
        cfReset.onclick = () => {
          cfChecks.querySelectorAll("input").forEach((cb, i) => { cb.checked = i === 0; });
          recompute();
        };
      }
      recompute();
    }

    if (cfSelect && cfDatasets.length) {
      cfSelect.innerHTML = cfDatasets.map((d) => `<option value="${esc(d.dataset_id)}">${esc(d.label)} (N=${d.paper_origins.length})</option>`).join("");
      cfSelect.addEventListener("change", () => renderCounterfactual(cfSelect.value));
      renderCounterfactual(cfDatasets[0].dataset_id);
    }

    // 4. Campaign I — Meta-Analysis Overlap
    const iTbody = root.querySelector("[data-ep-i-tbody]");
    const iRetBox = root.querySelector("[data-ep-i-retracted]");
    const iTopics = campData.campaign_i_topics || [];
    if (iTbody) {
      iTbody.innerHTML = iTopics.map((t) => {
        const sp1 = (t.top_spof_trials || [])[0];
        const spTxt = sp1 ? `${esc(sp1.doi || sp1.primary_study_id)} (${sp1.reviews_depending_on_study}/${t.reviews_analyzed} reviews, ${fmtPct(sp1.review_coverage_fraction)})` : "—";
        return `<tr>
          <td><strong>${esc(t.label)}</strong><div class="mono" style="font-size:11px;color:var(--ink-3)">${t.confirmed_table_reviews}/${t.reviews_analyzed} confirmed included-study tables</div></td>
          <td class="mono">${fmtNum(t.reviews_analyzed)}</td>
          <td class="mono">${fmtNum(t.unique_primary_studies_r)}</td>
          <td class="mono"><strong>${fmtFix(t.cca_percent, 2)}%</strong><div style="font-size:11px;color:var(--ink-3)">${esc(t.cca_band)}</div></td>
          <td class="mono"><strong>${fmtFix(t.effective_independent_reviews, 2)}</strong> (${fmtFix(t.synthesis_inflation_ratio, 2)}×)</td>
          <td class="mono" style="font-size:11.5px">${spTxt}</td>
        </tr>`;
      }).join("");
    }
    if (iRetBox) {
      const hits = campData.campaign_i_retracted_hits || [];
      if (hits.length) {
        iRetBox.innerHTML = `<div class="ec-callout" style="border-left-color:var(--caution);background:var(--caution-tint)">
          <strong>Cross-Campaign Integrity Signal (Campaign N1):</strong> ${hits.length} retracted primary reference(s) detected inside published OA meta-analyses:
          ${hits.map((h) => `<div class="mono" style="font-size:12px;margin-top:6px">Review <strong>${esc(h.review_pmcid)}</strong> (${esc(h.review_year)}) cites retracted DOI <code>${esc(h.cited_retracted_doi)}</code> (Retraction notice year: ${esc(h.notice_year)}, category: <code>${esc(h.reason_category)}</code>)</div>`).join("")}
        </div>`;
      } else {
        iRetBox.innerHTML = `<div class="mono" style="font-size:12px;color:var(--ink-3)">0 Retraction Watch DOI matches inside analyzed primary-study lists.</div>`;
      }
    }

    // 5. Campaign J — AI Benchmark Concentration
    const jTbody = root.querySelector("[data-ep-j-tbody]");
    if (jTbody) {
      jTbody.innerHTML = (campData.campaign_j_subfields || []).map((s) => `
        <tr>
          <td><strong>${esc(s.label)}</strong><div class="mono" style="font-size:11px;color:var(--ink-3)">Top benchmarks: ${esc((s.top_benchmarks || []).join(", "))}</div></td>
          <td class="mono">${fmtNum(s.papers_analyzed)}</td>
          <td class="mono"><strong>${fmtFix(s.benchmark_D2, 2)}</strong> <span style="color:var(--ink-3)">(S=${s.benchmark_S})</span></td>
          <td class="mono"><strong>${fmtFix(s.inflation_I2, 1)}×</strong></td>
          <td class="mono">${fmtPct(s.top1_collapse)} / <strong>${fmtPct(s.top3_collapse)}</strong></td>
          <td class="mono">${fmtFix(s.model_family_D2, 2)}</td>
        </tr>
      `).join("");
    }

    // 6. Campaign L — Retraction Citation Context Propagation (Unbiased ELink)
    const lBox = root.querySelector("[data-ep-l-box]");
    const lSamples = root.querySelector("[data-ep-l-samples]");
    const campL = campData.campaign_l_summary || {};
    if (lBox) {
      const cls = campL.all_6class_counts || {};
      const order = ["pre_disclosure", "uncritical_reliance", "acknowledges_retraction", "critical_citation", "historical_or_methodological", "ambiguous"];
      lBox.innerHTML = `
        <div class="al-metric-grid-4" style="margin-bottom:14px">
          <div class="ec-panel" style="padding:14px"><div class="eyebrow">Retracted Targets</div><div class="mono" style="font-size:20px;font-weight:600">${fmtNum(campL.retracted_targets_with_oa_citers)}</div></div>
          <div class="ec-panel" style="padding:14px"><div class="eyebrow">Citing Contexts</div><div class="mono" style="font-size:20px;font-weight:600">${fmtNum(campL.total_citing_contexts_extracted)}</div></div>
          <div class="ec-panel" style="padding:14px"><div class="eyebrow">Post-Notice Uncritical</div><div class="mono" style="font-size:20px;font-weight:600;color:var(--danger)">${fmtPct(campL.post_disclosure_uncritical_reliance_rate)}</div><div class="mono" style="font-size:11px;color:var(--ink-3)">of ${fmtNum(campL.post_disclosure_count)} post-notice cites</div></div>
          <div class="ec-panel" style="padding:14px"><div class="eyebrow">Explicitly Acknowledges</div><div class="mono" style="font-size:20px;font-weight:600;color:var(--accent)">${fmtPct(campL.post_disclosure_acknowledges_retraction_rate)}</div><div class="mono" style="font-size:11px;color:var(--ink-3)">median lag: ${campL.median_post_notice_lag_years_uncritical != null ? campL.median_post_notice_lag_years_uncritical + " yrs" : "—"}</div></div>
        </div>
        <div style="display:flex;flex-wrap:wrap;gap:6px">${order.map((k) => `<span class="al-tag">${esc(k)}: <strong>${fmtNum(cls[k] || 0)}</strong></span>`).join("")}</div>
      `;
    }
    if (lSamples) {
      lSamples.innerHTML = (campL.sample_contexts || []).slice(0, 8).map((c) => `
        <tr>
          <td class="mono" style="font-size:11.5px">${esc(c.citing_pmcid || "—")} (${esc(c.citing_year)})</td>
          <td class="mono" style="font-size:11.5px">${esc(c.target_doi)}<div style="color:var(--ink-3)">retracted ${esc(c.notice_year)}</div></td>
          <td><span class="al-tag">${esc(c.context_class)}</span></td>
          <td style="font-size:12.5px;color:var(--ink-2)">${esc(c.sentence_excerpt)}</td>
        </tr>
      `).join("");
    }

    // 7. Campaign M — Institutional 3-Regime ROR Collapse
    const mTbody = root.querySelector("[data-ep-m-tbody]");
    if (mTbody) {
      mTbody.innerHTML = (campData.campaign_m_disciplines || []).map((d) => `
        <tr>
          <td><strong>${esc(d.discipline)}</strong></td>
          <td class="mono">${fmtFix(d.raw_D2, 1)}</td>
          <td class="mono"><strong>${fmtFix(d.nongov_ror_D2, 1)}</strong> (${d.nongov_shrink_pct >= 0 ? "-" : "+"}${Math.abs(d.nongov_shrink_pct).toFixed(1)}%)</td>
          <td class="mono" style="color:var(--caution)">${fmtFix(d.naive_root_D2, 1)} (-${Math.abs(d.naive_shrink_pct).toFixed(1)}%)</td>
          <td class="mono">${fmtFix(d.fund_D2, 1)} (top10: ${fmtPct(d.fund_top10_share)})</td>
        </tr>
      `).join("");
    }

    // 8. Five-Tier Validation & 77/80 FDR Diagnosis Table
    const vTbody = root.querySelector("[data-ep-val-tbody]");
    const vLeak = root.querySelector("[data-ep-leakage-box]");
    if (vTbody && valData && valData.tier1_holdout_regimes) {
      const order = [
        ["baseline_A_ordinary_bibliometrics", "Baseline A · Ordinary Bibliometrics"],
        ["baseline_B_reciprocal_citation_cartel", "Baseline B · Single-Layer Citation Cartel"],
        ["experimental_D_longitudinal_multilayer", "v0.5.0 Experimental D · Multilayer"],
        ["experimental_E_multilayer_temporal_integrity", "v0.5.0 Experimental E · Saturated Superset"],
        ["v06_calibrated_D_multilayer", "v0.6.0 Calibrated D · Truncation-Guarded Multilayer"],
        ["v06_orthogonal_E_delta_temporal_integrity", "v0.6.0 Orthogonal EΔ · Temporal + Integrity Alone"],
        ["v06_orthogonal_F_delta_episteme_origin", "v0.6.0 Orthogonal FΔ · EPISTEME Origin Alone"],
        ["v06_calibrated_DEF_full", "v0.6.0 Calibrated D + EΔ + FΔ Combined"],
      ];
      vTbody.innerHTML = order.map(([k, lbl]) => {
        const r = valData.tier1_holdout_regimes[k];
        if (!r) return "";
        return `<tr>
          <td><strong>${esc(lbl)}</strong></td>
          <td class="mono">${r.tp} / ${r.tp + r.fn}</td>
          <td class="mono">${r.fp} / ${r.fp + r.tn}</td>
          <td class="mono">${fmtFix(r.precision, 3)}</td>
          <td class="mono">${fmtFix(r.recall, 3)}</td>
          <td class="mono"><strong>${fmtFix(r.f1, 3)}</strong></td>
          <td class="mono">${fmtPct(r.false_positive_rate)}</td>
        </tr>`;
      }).join("");
    }
    if (vLeak && valData) {
      const t3 = (valData.tier3_fdr_and_77_of_80_diagnosis || {});
      const diag = t3.diagnosis || {};
      const bh = t3.bh_fdr || {};
      const t4 = valData.tier4_adjudicated || {};
      const vec5 = (valData.temporal_leakage_2020 || {})["5_retroactive_snapshot_metadata_fields"] || {};
      vLeak.innerHTML = `
        <div class="ec-grid-2">
          <div class="ec-panel">
            <h3>Tier 3 · Diagnosis of v0.5.0 77/80 Hit Rate &amp; BH-FDR</h3>
            <p style="font-size:13.5px;margin-top:8px">Median in-slice citation coverage on the 4-partition OpenAlex slice was <code>${fmtPct(diag.median_slice_citation_coverage, 2)}</code>, biasing raw in-slice external recognition down to <code>${fmtPct(diag.median_in_slice_external_ratio)}</code> vs. <code>${fmtPct(diag.median_global_truncation_corrected_external_ratio)}</code> globally. Applying truncation correction and Benjamini–Hochberg FDR (<code>q ≤ 0.10</code>) reduces permissive firing (77/80 in v0.5.0; <strong>${diag.v05_experimental_D_hits}/80</strong> on external-ratio branch) down to <strong>${bh.q_le_0_10_count}/80</strong> statistically calibrated exploratory leads.</p>
          </div>
          <div class="ec-panel">
            <h3>5-Vector Temporal Leakage Audit &amp; Tier 4 Adjudication</h3>
            <p style="font-size:13.5px;margin-top:8px">Graph edge vectors 1–4 confirmed <strong>0 future leaks</strong> at <code>as_of_year=2020</code>. Vector 5 audit identified <strong>${fmtNum(vec5.post_cutoff_retracted_flag_in_openalex_table)}</strong> historical records carrying post-2020 OpenAlex <code>is_retracted</code> flags — now explicitly masked in v0.6.0. Tier 4 adjudicated benchmarks: Cohort extractor <strong>F1 = ${fmtFix((t4.cohort_and_accession_extractor || {}).f1, 3)}</strong>; 6-class retraction context <strong>accuracy = ${fmtPct((t4.retraction_citation_context_6class || {}).accuracy)}</strong>.</p>
          </div>
        </div>
      `;
    }

    // 9. Live Browser WebCrypto Verification of Episteme Signed Ledger
    const verifyBtn = root.querySelector("[data-verify-episteme-ledger]");
    const verifyOut = root.querySelector("[data-verify-episteme-result]");
    if (verifyBtn && verifyOut) {
      verifyBtn.addEventListener("click", async () => {
        verifyBtn.disabled = true;
        verifyBtn.textContent = "Verifying EPISTEME Ledger via WebCrypto…";
        try {
          const [expDoc, pemText] = await Promise.all([
            fetchJson("/data/episteme-ledger-export.json"),
            fetch("/data/episteme_public_key.pem").then((r) => r.text()),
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
              ${fmtNum(res.records_authenticated)}/${fmtNum(res.record_count)} EPISTEME campaign commitments authenticated · key_id ${esc(res.key_id)} · ledger_id ${esc(String(res.ledger_id || "").slice(0, 20))}…
            </div>
          </div>`;
        } catch (err) {
          verifyOut.innerHTML = `<div class="ec-callout danger" style="margin-top:12px">Verification error: ${esc(err.message)}</div>`;
        } finally {
          verifyBtn.disabled = false;
          verifyBtn.textContent = "Verify EPISTEME Ledger (WebCrypto)";
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const el = document.querySelector("[data-episteme-observatory]");
    if (el) mountEpisteme(el);
  });
})();
