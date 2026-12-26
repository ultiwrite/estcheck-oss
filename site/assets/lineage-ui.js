// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
(function () {
  "use strict";

  let chainsData = null;
  let fragilityData = null;
  let activeChain = null;

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showContext(title, meta, excerpt, extras) {
    const body = document.getElementById("context-body");
    if (!body) return;
    body.innerHTML =
      `<strong>${esc(title)}</strong><div style="font-family:var(--font-mono);font-size:0.8rem;color:var(--muted);margin:4px 0 8px">${esc(meta)}</div>` +
      (excerpt
        ? `<blockquote style="margin:0 0 10px;padding:10px 14px;border-left:3px solid #115e49;background:#f6f5f0;font-size:0.88rem">${esc(excerpt)}</blockquote>`
        : `<p style="font-size:0.86rem;color:var(--muted)">Citation-graph edge only (full-text XML excerpt not in batch sample).</p>`) +
      (extras ? `<div style="font-size:0.82rem;color:var(--muted)">${extras}</div>` : "");
  }

  function renderChain() {
    if (!activeChain) return;
    const xmlOnly = Boolean(document.getElementById("filter-xml-only")?.checked);
    const sumEl = document.getElementById("chain-summary");
    const diagEl = document.getElementById("chain-diagram");
    const tbody = document.getElementById("chain-table-body");
    if (!diagEl || !tbody) return;

    const g0 = activeChain.g0;
    const g1 = activeChain.g1;
    let g2s = activeChain.g2_downstream_examples || [];
    if (xmlOnly) g2s = g2s.filter((x) => x.xml_verified);

    sumEl.innerHTML =
      `<strong>${esc(activeChain.domain)}</strong> · ` +
      `<code>G0 PMID:${esc(g0.pmid)}</code> retracted ${esc(g0.retraction_date || "unknown")} → ` +
      `<code>G1 PMID:${esc(g1.pmid)} (${esc(g1.pmcid)})</code> (mentions retraction: <strong>${g1.g1_mentions_retraction ? "YES" : "NO"}</strong>) → ` +
      `<strong>${esc(activeChain.g2_indirect_without_g0_count)}/${esc(activeChain.g2_total_checked)}</strong> sampled 2023–2026 G2 papers never cite G0 directly.`;

    diagEl.innerHTML = "";
    // Column 1: G0
    const col0 = document.createElement("button");
    col0.type = "button";
    col0.style.cssText = "text-align:left;padding:12px;border:2px solid #8a2c2c;background:#fff8f8;cursor:pointer";
    col0.innerHTML =
      `<div style="font-family:var(--font-mono);font-size:0.72rem;color:#8a2c2c;font-weight:700">G0 · RETRACTED PRIMARY</div>` +
      `<div style="font-weight:600;margin:4px 0">${esc(g0.short_label || g0.title)}</div>` +
      `<div style="font-family:var(--font-mono);font-size:0.76rem">PMID:${esc(g0.pmid)} · ${esc(g0.retraction_date || "")}</div>`;
    col0.addEventListener("click", () =>
      showContext(
        g0.title,
        `G0 Retracted Source · PMID:${g0.pmid} · DOI:${g0.doi || "n/a"} · Retraction Date:${g0.retraction_date || "n/a"}`,
        "",
        `<strong>Uncertainty:</strong> ${esc(activeChain.uncertainty_note)}`
      )
    );
    diagEl.appendChild(col0);

    // Column 2: G1
    const col1 = document.createElement("button");
    col1.type = "button";
    col1.style.cssText = "text-align:left;padding:12px;border:2px solid #b45309;background:#fffbeb;cursor:pointer";
    col1.innerHTML =
      `<div style="font-family:var(--font-mono);font-size:0.72rem;color:#b45309;font-weight:700">G1 · INTERMEDIARY SYNTHESIS</div>` +
      `<div style="font-weight:600;margin:4px 0">${esc((g1.title || "").slice(0, 110))}</div>` +
      `<div style="font-family:var(--font-mono);font-size:0.76rem">${esc(g1.pmcid)} · Retraction mentioned: ${g1.g1_mentions_retraction ? "YES" : "NO"}</div>`;
    col1.addEventListener("click", () => {
      const alts = (activeChain.alternative_explanations || []).map((a) => `<li>${esc(a)}</li>`).join("");
      showContext(
        g1.title,
        `G1 Review · PMID:${g1.pmid} · ${g1.pmcid} · Section: ${g1.g0_section} · Class: ${g1.g0_context_class}`,
        g1.g0_excerpt,
        `<strong>Alternative explanations:</strong><ul style="margin:6px 0 0 18px">${alts}</ul>`
      );
    });
    diagEl.appendChild(col1);

    // Column 3: G2 cards
    const col2 = document.createElement("div");
    col2.style.cssText = "display:flex;flex-direction:column;gap:8px";
    if (!g2s.length) {
      col2.innerHTML = `<div style="padding:12px;border:1px solid var(--border);font-size:0.85rem">No G2 papers match the active filter.</div>`;
    } else {
      g2s.slice(0, 4).forEach((g2) => {
        const b = document.createElement("button");
        b.type = "button";
        b.style.cssText = "text-align:left;padding:10px;border:1px solid #115e49;background:#f4faf7;cursor:pointer";
        b.innerHTML =
          `<div style="font-family:var(--font-mono);font-size:0.7rem;color:#115e49">G2 · ${g2.xml_verified ? "XML VERIFIED" : "CITATION GRAPH"} · ${esc(g2.pub_date)}</div>` +
          `<div style="font-weight:500;font-size:0.84rem;margin:2px 0">${esc((g2.title || "").slice(0, 82))}</div>` +
          `<div style="font-family:var(--font-mono);font-size:0.72rem">${esc(g2.pmcid || g2.pmid)} · cites G0 directly: NO</div>`;
        b.addEventListener("click", () =>
          showContext(
            g2.title,
            `G2 Indirect Downstream · PMID:${g2.pmid} · ${g2.pmcid || ""} · Section: ${g2.g1_section || "n/a"} · Class: ${g2.g1_context_class}`,
            g2.g1_excerpt,
            `<strong>Note:</strong> Direct retraction checkers querying only G0's citations miss this downstream exposure.`
          )
        );
        col2.appendChild(b);
      });
    }
    diagEl.appendChild(col2);

    // Table fallback
    const rows = [
      `<tr><td style="padding:7px;border-bottom:1px solid var(--border)"><code>G0</code></td><td style="padding:7px;border-bottom:1px solid var(--border)">PMID:${esc(g0.pmid)}</td><td style="padding:7px;border-bottom:1px solid var(--border)">${esc(g0.retraction_date || "—")}</td><td style="padding:7px;border-bottom:1px solid var(--border)">Self</td><td style="padding:7px;border-bottom:1px solid var(--border)">Source</td><td style="padding:7px;border-bottom:1px solid var(--border)">retracted_primary</td></tr>`,
      `<tr><td style="padding:7px;border-bottom:1px solid var(--border)"><code>G1</code></td><td style="padding:7px;border-bottom:1px solid var(--border)">PMID:${esc(g1.pmid)} / ${esc(g1.pmcid)}</td><td style="padding:7px;border-bottom:1px solid var(--border)">${esc(g1.pub_date || "—")}</td><td style="padding:7px;border-bottom:1px solid var(--border)">YES</td><td style="padding:7px;border-bottom:1px solid var(--border)">YES</td><td style="padding:7px;border-bottom:1px solid var(--border)">${esc(g1.g0_context_class)}</td></tr>`,
    ];
    g2s.forEach((g2) => {
      rows.push(
        `<tr><td style="padding:7px;border-bottom:1px solid var(--border)"><code>G2</code></td>` +
        `<td style="padding:7px;border-bottom:1px solid var(--border)">PMID:${esc(g2.pmid)} / ${esc(g2.pmcid || "—")}</td>` +
        `<td style="padding:7px;border-bottom:1px solid var(--border)">${esc(g2.pub_date || "—")}</td>` +
        `<td style="padding:7px;border-bottom:1px solid var(--border)">${g2.cites_g0_directly ? "YES" : "NO"}</td>` +
        `<td style="padding:7px;border-bottom:1px solid var(--border)">${g2.xml_verified ? "YES" : "NO"}</td>` +
        `<td style="padding:7px;border-bottom:1px solid var(--border)">${esc(g2.g1_context_class)}</td></tr>`
      );
    });
    tbody.innerHTML = rows.join("");
  }

  function renderFragility() {
    if (!fragilityData) return;
    const onlySup = Boolean(document.getElementById("filter-suppressor")?.checked);
    const sum = fragilityData.summary;
    document.getElementById("fragility-summary").textContent =
      `${sum.clusters_count} clusters · ${sum.total_papers_N} papers across ${sum.total_unique_trials_S} unique Phase 3/4 trials · ` +
      `median N/S=${sum.median_inflation_N_over_S}x · ${sum.suppressor_regimes_encountered}/${sum.clusters_count} REAL suppressor regimes in unconstrained GLS · ` +
      `mean top-1 NN-GLS loss=${(sum.mean_top1_nn_gls_loss_fraction * 100).toFixed(2)}% (honest negative result vs preregistered 20% threshold).`;

    let clusters = fragilityData.clusters || [];
    if (onlySup) clusters = clusters.filter((c) => c.gls_suppressor_regime);
    document.getElementById("fragility-table-body").innerHTML = clusters
      .map(
        (c) =>
          `<tr style="border-bottom:1px solid var(--border)">` +
          `<td style="padding:7px"><strong>${esc(c.condition)}</strong></td>` +
          `<td style="padding:7px">${c.apparent_papers_N}</td>` +
          `<td style="padding:7px">${c.unique_trials_S}</td>` +
          `<td style="padding:7px">${c.inflation_ratio_N_over_S}x</td>` +
          `<td style="padding:7px">${c.kish_n_eff}</td>` +
          `<td style="padding:7px"><strong>${c.nn_gls_n_eff}</strong></td>` +
          `<td style="padding:7px">${c.gls_unclamped_n_eff}</td>` +
          `<td style="padding:7px">${c.gls_suppressor_regime ? '<span style="color:#8a2c2c;font-weight:700">YES</span>' : "no"}</td>` +
          `<td style="padding:7px">${(c.top1_nn_gls_loss_fraction * 100).toFixed(2)}%</td></tr>`
      )
      .join("");
  }

  async function init() {
    try {
      const [cr, fr] = await Promise.all([
        fetch("/data/anagnorisis_indirect_chains.json"),
        fetch("/data/anagnorisis_fragility.json"),
      ]);
      chainsData = await cr.json();
      fragilityData = await fr.json();
      const sel = document.getElementById("chain-select");
      const chains = chainsData.chains || [];
      sel.innerHTML = chains
        .map((c, idx) => `<option value="${idx}">${esc(c.chain_id)} (${esc(c.domain)})</option>`)
        .join("");
      const params = new URLSearchParams(window.location.search);
      const reqId = params.get("chain");
      const startIdx = Math.max(0, chains.findIndex((c) => c.chain_id === reqId));
      sel.value = String(startIdx);
      activeChain = chains[startIdx] || null;
      sel.addEventListener("change", () => {
        activeChain = chains[Number(sel.value)] || null;
        renderChain();
      });
      document.getElementById("filter-xml-only").addEventListener("change", renderChain);
      document.getElementById("filter-suppressor").addEventListener("change", renderFragility);
      document.getElementById("btn-export-edx").addEventListener("click", () => {
        if (!activeChain) return;
        const blob = new Blob([JSON.stringify(activeChain.edx_v0_3_0, null, 2)], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `${activeChain.chain_id}.edx.json`;
        a.click();
      });
      renderChain();
      renderFragility();
    } catch (err) {
      document.getElementById("chain-summary").textContent = "Failed to load lineage data: " + String(err);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
