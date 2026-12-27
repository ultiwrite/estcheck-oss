// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Interactive Browser-Side Counterfactual Meta-Analysis Reconstructor & SVG Forest Plot
(function () {
  "use strict";

  const Z95 = 1.959963984540054;
  // Two-sided 95% t critical values (df = 1..60) for HKSJ in pure browser JS
  const T95 = {
    1: 12.7062, 2: 4.3027, 3: 3.1824, 4: 2.7764, 5: 2.5706, 6: 2.4469, 7: 2.3646, 8: 2.3060,
    9: 2.2622, 10: 2.2281, 11: 2.2010, 12: 2.1788, 13: 2.1604, 14: 2.1448, 15: 2.1314,
    16: 2.1199, 17: 2.1098, 18: 2.1009, 19: 2.0930, 20: 2.0860, 25: 2.0595, 30: 2.0423,
    40: 2.0211, 60: 2.0003
  };
  function tCrit95(df) {
    if (df <= 1) return T95[1];
    if (T95[df]) return T95[df];
    if (df > 60) return Z95 + 2.4 / df;
    const keys = Object.keys(T95).map(Number).sort((a, b) => a - b);
    for (let i = 0; i < keys.length - 1; i++) {
      if (df > keys[i] && df < keys[i + 1]) {
        const t = (df - keys[i]) / (keys[i + 1] - keys[i]);
        return T95[keys[i]] + t * (T95[keys[i + 1]] - T95[keys[i]]);
      }
    }
    return Z95;
  }

  function cochransQ(studies) {
    const ws = studies.map((s) => 1 / Math.max(s.vi, 1e-18));
    const sw = ws.reduce((a, b) => a + b, 0);
    const thFE = ws.reduce((a, w, i) => a + w * studies[i].yi, 0) / sw;
    const q = ws.reduce((a, w, i) => a + w * (studies[i].yi - thFE) ** 2, 0);
    const df = studies.length - 1;
    const i2 = df >= 1 && q > 0 ? Math.max(0, ((q - df) / q) * 100) : 0;
    const c = sw - ws.reduce((a, w) => a + w * w, 0) / sw;
    return { q, i2, c, thFE, sw };
  }

  function tau2DL(studies) {
    if (studies.length <= 1) return 0;
    const { q, c } = cochransQ(studies);
    return c > 1e-18 ? Math.max(0, (q - (studies.length - 1)) / c) : 0;
  }

  function tau2REML(studies) {
    if (studies.length <= 1) return 0;
    const dl = tau2DL(studies);
    const meanY = studies.reduce((a, s) => a + s.yi, 0) / studies.length;
    const varY = studies.reduce((a, s) => a + (s.yi - meanY) ** 2, 0) / studies.length;
    const hi0 = Math.max(dl * 8 + 0.5, varY * 10 + 0.5, 5.0);
    function grad(t2) {
      let sw = 0, sw2 = 0, swy = 0;
      for (const s of studies) {
        const w = 1 / (s.vi + t2);
        sw += w; sw2 += w * w; swy += w * s.yi;
      }
      const mu = swy / sw;
      let sw2r = 0;
      for (const s of studies) {
        const w = 1 / (s.vi + t2);
        sw2r += w * w * (s.yi - mu) ** 2;
      }
      return 0.5 * (sw - sw2 / sw - sw2r);
    }
    if (grad(0) >= 0) return 0;
    let lo = 0, hi = hi0;
    for (let i = 0; i < 12 && grad(hi) < 0; i++) hi *= 2;
    if (grad(hi) < 0) return hi;
    for (let iter = 0; iter < 64; iter++) {
      const mid = 0.5 * (lo + hi);
      if (grad(mid) < 0) lo = mid; else hi = mid;
      if (hi - lo < 1e-11) break;
    }
    return 0.5 * (lo + hi);
  }

  function pool(studies, est, scale, rho) {
    if (!studies.length) return null;
    const k = studies.length;
    const rhoVal = Math.max(0, Math.min(0.95, Number(rho != null ? rho : 0.5)));
    if (k === 1) {
      const se = Math.sqrt(Math.max(studies[0].vi, 1e-18));
      const th = studies[0].yi;
      return { k: 1, theta: th, se, ciLo: th - Z95 * se, ciHi: th + Z95 * se, tau2: 0, i2: 0, q: 0, weights: [100], sig: Math.abs(th) > Z95 * se, scale, dfLabel: "z" };
    }
    const { q, i2 } = cochransQ(studies);
    let tau2 = 0;
    if (est === "DL" || est === "CR2-RVE" || est === "NN-GLS-RE") tau2 = tau2DL(studies);
    else if (est === "REML" || est === "HKSJ") tau2 = tau2REML(studies);

    if (est === "CR2-RVE" || est === "NN-GLS-RE") {
      // Group by cluster_id for exact compound-symmetry block-inverse weighting (Sherman-Morrison)
      const groups = new Map();
      studies.forEach((s, idx) => {
        const cid = s.cluster_id || s.study_id;
        if (!groups.has(cid)) groups.set(cid, []);
        groups.get(cid).push(idx);
      });
      const G = groups.size;
      const rawW = new Array(k).fill(0);
      let sw = 0, swy = 0;
      const gList = [];
      groups.forEach((idxs) => {
        const m = idxs.length;
        // Compound-symmetry variance factor (1 + (m-1)*rho) applied to inverse-variance effective weights
        const effFactor = 1 / (1 + (m - 1) * rhoVal);
        let gw = 0, gwy = 0;
        for (const i of idxs) {
          const w0 = 1 / (studies[i].vi + tau2);
          const wi = w0 * effFactor;
          rawW[i] = wi;
          gw += wi;
          gwy += wi * studies[i].yi;
        }
        sw += gw;
        swy += gwy;
        gList.push({ idxs, gw, gwy, effFactor });
      });
      const theta = swy / sw;
      let se = Math.sqrt(1 / sw);
      let crit = Z95;
      let dfLabel = "z";
      if (est === "CR2-RVE" && G >= 2) {
        // Bell-McCaffrey CR2 cluster-score adjustment: s_g = bread * (1/sqrt(1-h_g)) * sum_i w_i * (y_i - theta)
        const bread = 1 / sw;
        let meat = 0;
        for (const g of gList) {
          const hg = Math.min(0.95, bread * g.gw);
          let u = 0;
          for (const i of g.idxs) u += rawW[i] * (studies[i].yi - theta);
          const sg = bread * (u / Math.sqrt(1 - hg));
          meat += sg * sg;
        }
        se = Math.sqrt(Math.max(meat, 1e-18));
        const dfEff = Math.max(1, G - 1);
        crit = tCrit95(dfEff);
        dfLabel = `t(df=${dfEff})`;
      } else if (est === "NN-GLS-RE") {
        // Effective SE inflates by cluster correlation when rho > 0
        se = Math.sqrt(1 / sw);
        dfLabel = `ρ=${rhoVal.toFixed(2)}`;
      }
      const ciLo = theta - crit * se;
      const ciHi = theta + crit * se;
      return {
        k, theta, se, ciLo, ciHi, tau2, i2, q,
        weights: rawW.map((w) => (w / sw) * 100),
        sig: ciLo > 0 || ciHi < 0,
        scale,
        dfLabel,
        mClusters: G,
      };
    }

    const ws = studies.map((s) => 1 / (s.vi + tau2));
    const sw = ws.reduce((a, b) => a + b, 0);
    const theta = ws.reduce((a, w, i) => a + w * studies[i].yi, 0) / sw;
    let se = Math.sqrt(1 / sw);
    let crit = Z95;
    let dfLabel = "z";
    if (est === "HKSJ") {
      const qhk = ws.reduce((a, w, i) => a + w * (studies[i].yi - theta) ** 2, 0) / (k - 1);
      se = Math.sqrt(Math.max(1.0, qhk) / sw);
      crit = tCrit95(k - 1);
      dfLabel = `t(df=${k - 1})`;
    }
    const ciLo = theta - crit * se;
    const ciHi = theta + crit * se;
    return {
      k, theta, se, ciLo, ciHi, tau2, i2, q,
      weights: ws.map((w) => (w / sw) * 100),
      sig: ciLo > 0 || ciHi < 0,
      scale,
      dfLabel,
    };
  }

  function fmt(v, scale) {
    if (v == null || !isFinite(v)) return "—";
    if (scale.startsWith("log_")) {
      const ev = Math.exp(v);
      return isFinite(ev) ? ev.toFixed(2) : "—";
    }
    return v.toFixed(2);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function csvCell(v) {
    let s = String(v == null ? "" : v);
    if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
    return `"${s.replace(/"/g, '""')}"`;
  }

  let allCases = [];
  let activeCase = null;
  let excluded = new Set();
  let lastSvg = "";

  function renderForestSVG(caseObj, orig, cf, est) {
    const isLog = caseObj.scale.startsWith("log_");
    const studies = caseObj.studies;
    const vals = [];
    for (const s of studies) {
      const se = Math.sqrt(Math.max(s.vi, 0));
      vals.push(s.yi - Z95 * se, s.yi + Z95 * se);
    }
    if (orig) vals.push(orig.ciLo, orig.ciHi);
    if (cf) vals.push(cf.ciLo, cf.ciHi);
    vals.push(0);
    const rawMin = Math.min(...vals);
    const rawMax = Math.max(...vals);
    const axisMinCap = isLog ? -3.5 : -6;
    const axisMaxCap = isLog ? 3.5 : 6;
    const anyClamped = rawMin < axisMinCap || rawMax > axisMaxCap;
    let minX = Math.max(axisMinCap, rawMin);
    let maxX = Math.min(axisMaxCap, rawMax);
    if (maxX - minX < 0.4) { minX -= 0.5; maxX += 0.5; }
    const pad = (maxX - minX) * 0.08;
    minX -= pad; maxX += pad;

    const W = 780, labelW = 230, valW = 140, plotW = W - labelW - valW;
    const rowH = 26, topH = 38, bottomH = 98;
    const H = topH + studies.length * rowH + bottomH;
    const xOf = (v) => labelW + ((Math.max(minX, Math.min(maxX, v)) - minX) / (maxX - minX)) * plotW;
    const nullX = xOf(0);
    const dirFlip = orig && cf && orig.theta !== 0 && cf.theta !== 0 && (orig.theta > 0) !== (cf.theta > 0);
    const flipped = orig && cf && (orig.sig !== cf.sig || dirFlip);
    const cfColor = flipped ? "#b91c1c" : "#115e49";

    let svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px;height:auto;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;background:#ffffff">`;
    svg += `<text x="10" y="20" font-weight="700" fill="#141513">Study</text>`;
    svg += `<text x="${labelW + plotW / 2}" y="20" text-anchor="middle" font-weight="700" fill="#141513">${isLog ? caseObj.scale.replace("log_", "").toUpperCase() + " (95% CI, log scale)" : caseObj.scale.toUpperCase() + " (95% CI)"}</text>`;
    svg += `<text x="${W - 10}" y="20" text-anchor="end" font-weight="700" fill="#141513">Estimate [95% CI]</text>`;
    svg += `<line x1="0" y1="28" x2="${W}" y2="28" stroke="#141513" stroke-width="1.2"/>`;
    svg += `<line x1="${nullX.toFixed(1)}" y1="28" x2="${nullX.toFixed(1)}" y2="${H - 36}" stroke="#6b7280" stroke-dasharray="4 3" stroke-width="1"/>`;

    studies.forEach((s, idx) => {
      const y = topH + idx * rowH + 12;
      const se = Math.sqrt(Math.max(s.vi, 0));
      const lo = s.yi - Z95 * se, hi = s.yi + Z95 * se;
      const off = excluded.has(s.study_id);
      const isRet = s.retraction_status === "retracted";
      const isEoc = s.retraction_status === "expression_of_concern";
      const color = off ? "#9ca3af" : (isRet ? "#b91c1c" : (isEoc ? "#b45309" : "#141513"));
      const opacity = off ? "0.42" : "1";
      const shortLbl = (s.label || s.study_id).slice(0, 28) + (isRet ? " [RET]" : (isEoc ? " [EoC]" : ""));
      svg += `<g opacity="${opacity}">`;
      svg += `<text x="10" y="${y + 4}" fill="${color}">${esc(shortLbl)}</text>`;
      svg += `<line x1="${xOf(lo).toFixed(1)}" y1="${y}" x2="${xOf(hi).toFixed(1)}" y2="${y}" stroke="${color}" stroke-width="1.4"/>`;
      if (lo < minX) svg += `<polygon points="${(labelW - 4).toFixed(1)},${y} ${(labelW + 3).toFixed(1)},${y - 4} ${(labelW + 3).toFixed(1)},${y + 4}" fill="${color}"/>`;
      if (hi > maxX) svg += `<polygon points="${(labelW + plotW + 4).toFixed(1)},${y} ${(labelW + plotW - 3).toFixed(1)},${y - 4} ${(labelW + plotW - 3).toFixed(1)},${y + 4}" fill="${color}"/>`;
      svg += `<rect x="${(xOf(s.yi) - 4).toFixed(1)}" y="${y - 4}" width="8" height="8" fill="${color}"/>`;
      svg += `<text x="${W - 10}" y="${y + 4}" text-anchor="end" fill="${color}">${fmt(s.yi, caseObj.scale)} [${fmt(lo, caseObj.scale)}, ${fmt(hi, caseObj.scale)}]</text>`;
      svg += `</g>`;
    });

    const yBase = topH + studies.length * rowH + 18;
    svg += `<line x1="0" y1="${yBase - 12}" x2="${W}" y2="${yBase - 12}" stroke="#d1d5db" stroke-width="1"/>`;
    if (orig) {
      svg += `<text x="10" y="${yBase + 4}" font-weight="700" fill="#141513">Original (${est}, k=${orig.k})</text>`;
      svg += `<polygon points="${xOf(orig.ciLo).toFixed(1)},${yBase} ${xOf(orig.theta).toFixed(1)},${yBase - 7} ${xOf(orig.ciHi).toFixed(1)},${yBase} ${xOf(orig.theta).toFixed(1)},${yBase + 7}" fill="#141513"/>`;
      svg += `<text x="${W - 10}" y="${yBase + 4}" text-anchor="end" font-weight="700" fill="#141513">${fmt(orig.theta, caseObj.scale)} [${fmt(orig.ciLo, caseObj.scale)}, ${fmt(orig.ciHi, caseObj.scale)}]</text>`;
    }
    const yCf = yBase + 24;
    if (cf) {
      svg += `<text x="10" y="${yCf + 4}" font-weight="700" fill="${cfColor}">Counterfactual (k=${cf.k})${flipped ? " [FLIP]" : ""}</text>`;
      svg += `<polygon points="${xOf(cf.ciLo).toFixed(1)},${yCf} ${xOf(cf.theta).toFixed(1)},${yCf - 7} ${xOf(cf.ciHi).toFixed(1)},${yCf} ${xOf(cf.theta).toFixed(1)},${yCf + 7}" fill="${cfColor}"/>`;
      svg += `<text x="${W - 10}" y="${yCf + 4}" text-anchor="end" font-weight="700" fill="${cfColor}">${fmt(cf.theta, caseObj.scale)} [${fmt(cf.ciLo, caseObj.scale)}, ${fmt(cf.ciHi, caseObj.scale)}]</text>`;
    }

    const yAxis = H - 26;
    svg += `<line x1="${labelW}" y1="${yAxis - 10}" x2="${labelW + plotW}" y2="${yAxis - 10}" stroke="#141513" stroke-width="1"/>`;
    for (let i = 0; i <= 4; i++) {
      const v = minX + (i / 4) * (maxX - minX);
      svg += `<text x="${xOf(v).toFixed(1)}" y="${yAxis + 6}" text-anchor="middle" fill="#4b5563">${fmt(v, caseObj.scale)}</text>`;
    }
    if (anyClamped) {
      svg += `<text x="${W - 10}" y="${H - 6}" text-anchor="end" font-size="9" fill="#6b7280">Note: ▸/◂ arrows indicate CI bounds extending past display range</text>`;
    }
    svg += `</svg>`;
    lastSvg = svg;
    return svg;
  }

  function formatMersVal(m, nUnits) {
    if (!m) return "—";
    if (m.fragility_number != null) return String(m.fragility_number);
    if (nUnits < 5) return "No flip";
    if (m.lower_bound != null) return `≥${m.lower_bound}`;
    return "No flip (bounded)";
  }

  function renderAll() {
    if (!activeCase) return;
    const est = document.getElementById("recon-est-select").value;
    const rhoEl = document.getElementById("recon-rho-slider");
    const rhoVal = rhoEl ? Number(rhoEl.value) : 0.5;
    const rhoLbl = document.getElementById("recon-rho-value");
    if (rhoLbl) rhoLbl.textContent = rhoVal.toFixed(2);
    const orig = pool(activeCase.studies, est, activeCase.scale, rhoVal);
    const kept = activeCase.studies.filter((s) => !excluded.has(s.study_id));
    const cf = kept.length ? pool(kept, est, activeCase.scale, rhoVal) : null;

    const pmcUrl = `https://pmc.ncbi.nlm.nih.gov/articles/${encodeURIComponent(activeCase.pmcid)}/`;
    const doiUrl = activeCase.doi ? `https://doi.org/${encodeURIComponent(activeCase.doi)}` : "";
    document.getElementById("recon-meta-banner").innerHTML = `
      <strong>${esc(activeCase.title)}</strong>${activeCase.archetype ? ` <span class="mono" style="font-size:0.74rem;padding:1px 6px;border:1px solid var(--border-strong);background:var(--bg)">${esc(activeCase.archetype)}</span>` : ""}<br>
      <span class="mono" style="font-size:0.8rem">
        <a href="${pmcUrl}" target="_blank" rel="noopener">${esc(activeCase.pmcid)}</a>
        ${doiUrl ? ` · <a href="${doiUrl}" target="_blank" rel="noopener">${esc(activeCase.doi)}</a>` : ""}
        · Date: ${esc(activeCase.pub_date || "—")}
        · Scale: ${esc(activeCase.scale)}
        · Source: <strong>${esc(activeCase.cohort_source || activeCase.repro_status || "verified")}</strong>
        · Retracted rows: <strong>${activeCase.retracted_rows_in_table}</strong>
        · EoC rows: <strong>${activeCase.eoc_rows_in_table}</strong>
        · Clusters: <strong>${activeCase.s_clusters}</strong>
      </span>`;

    const absDelta = orig && cf ? Math.abs(cf.theta - orig.theta) : 0;
    const relDelta = orig && cf && Math.abs(orig.theta) > 1e-12 ? ((cf.theta - orig.theta) / Math.abs(orig.theta)) * 100 : 0;
    const dirFlip = orig && cf && orig.theta !== 0 && cf.theta !== 0 && (orig.theta > 0) !== (cf.theta > 0);
    const flipped = orig && cf && (orig.sig !== cf.sig || dirFlip);
    const dI2 = orig && cf ? cf.i2 - orig.i2 : 0;
    const material = orig && cf && (flipped || Math.abs(relDelta) >= 10.0 || absDelta >= 0.10 || Math.abs(dI2) >= 15.0);
    const kpi = (label, val, sub, accent) => `
      <div style="border:1px solid var(--border);background:var(--surface);padding:12px 14px">
        <div class="mono" style="font-size:0.72rem;color:var(--muted);text-transform:uppercase">${label}</div>
        <div style="font-size:1.3rem;font-weight:700;margin-top:4px;color:${accent || "var(--ink)"}">${val}</div>
        <div style="font-size:0.78rem;color:var(--muted);margin-top:2px">${sub}</div>
      </div>`;
    const subDf = orig && orig.dfLabel ? ` · ${orig.dfLabel}` : "";
    document.getElementById("recon-kpi-grid").innerHTML =
      kpi(`Original (${est})`, orig ? `${fmt(orig.theta, activeCase.scale)}` : "—", orig ? `95% CI [${fmt(orig.ciLo, activeCase.scale)}, ${fmt(orig.ciHi, activeCase.scale)}]${subDf}` : "") +
      kpi(`Counterfactual (${est})`, cf ? `${fmt(cf.theta, activeCase.scale)}` : "—", cf ? `95% CI [${fmt(cf.ciLo, activeCase.scale)}, ${fmt(cf.ciHi, activeCase.scale)}]${cf.dfLabel ? " · " + cf.dfLabel : ""}` : "All removed", flipped ? "#b91c1c" : "#115e49") +
      kpi("Relative Δ Effect", cf ? `${relDelta >= 0 ? "+" : ""}${relDelta.toFixed(1)}%` : "—", `|Δθ|=${absDelta.toFixed(3)} · ΔI²=${dI2 >= 0 ? "+" : ""}${dI2.toFixed(1)} pp · I²=${cf ? cf.i2.toFixed(1) : "—"}%`) +
      kpi("Conclusion Status", flipped ? "FLIPPED" : (material ? "MATERIAL SHIFT" : "ROBUST"), `Excluded: ${excluded.size}/${activeCase.studies.length} studies`, flipped ? "#b91c1c" : (material ? "#b45309" : "#115e49"));

    if (activeCase.mers_pub_status) {
      document.getElementById("recon-mers-badge").textContent =
        `MERS [${activeCase.mers_pub_status}] Pub=${activeCase.mers_pub_size ?? "—"} · Cluster=${activeCase.mers_cluster_size ?? "—"}`;
    } else {
      const ms = activeCase.mers_study || {};
      const mc = activeCase.mers_cluster || {};
      document.getElementById("recon-mers-badge").textContent =
        `MERS Study F=${formatMersVal(ms, activeCase.k_studies)} · Cluster F=${formatMersVal(mc, activeCase.s_clusters)}`;
    }

    document.getElementById("forest-svg-container").innerHTML = renderForestSVG(activeCase, orig, cf, est);

    const tbody = document.getElementById("recon-study-tbody");
    tbody.innerHTML = activeCase.studies.map((s, i) => {
      const se = Math.sqrt(Math.max(s.vi, 0));
      const checked = !excluded.has(s.study_id) ? "checked" : "";
      const wPct = orig && orig.weights[i] != null ? orig.weights[i].toFixed(1) + "%" : "—";
      const badgeColor = s.retraction_status === "retracted" ? "#b91c1c" : (s.retraction_status === "expression_of_concern" ? "#b45309" : "var(--muted)");
      return `<tr style="border-bottom:1px solid var(--border)">
        <td style="padding:7px 8px"><input type="checkbox" class="study-toggle" data-sid="${esc(s.study_id)}" ${checked} aria-label="Include ${esc(s.label)}"></td>
        <td style="padding:7px 8px"><strong>${esc(s.label)}</strong>${s.doi ? `<br><span class="mono" style="font-size:0.74rem;color:var(--muted)">${esc(s.doi)}</span>` : ""}</td>
        <td class="mono" style="padding:7px 8px">${fmt(s.yi, activeCase.scale)} [${fmt(s.yi - Z95 * se, activeCase.scale)}, ${fmt(s.yi + Z95 * se, activeCase.scale)}]</td>
        <td class="mono" style="padding:7px 8px">${wPct}</td>
        <td class="mono" style="padding:7px 8px;font-size:0.76rem"><span style="border:1px solid var(--border);padding:1px 5px;background:var(--bg)">${esc(s.cluster_id)}</span></td>
        <td class="mono" style="padding:7px 8px;font-size:0.76rem;color:${badgeColor}">${esc(s.retraction_status)}</td>
        <td class="mono" style="padding:7px 8px;font-size:0.74rem">${esc(s.dependence_level || "quantitative_evidence_incorporation")}</td>
      </tr>`;
    }).join("");

    tbody.querySelectorAll(".study-toggle").forEach((el) => {
      el.addEventListener("change", (ev) => {
        const sid = ev.target.getAttribute("data-sid");
        if (ev.target.checked) excluded.delete(sid);
        else excluded.add(sid);
        renderAll();
      });
    });
  }

  function downloadFile(name, content, type) {
    const blob = new Blob([content], { type });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  }

  function normalizeAnankeCase(c) {
    const studies = c.studies || [];
    return {
      case_id: c.case_id,
      cohort_source: "ANANKE v0.14.0",
      archetype: c.archetype,
      pmcid: c.pmcid,
      doi: c.article_doi || "",
      title: c.headline || c.article_title || c.synthesis_id,
      pub_date: c.article_pub_year ? String(c.article_pub_year) : "—",
      scale: c.scale || "generic",
      k_studies: studies.length,
      s_clusters: c.unique_clusters || studies.length,
      retracted_rows_in_table: studies.filter((s) => s.retraction_status === "retracted").length,
      eoc_rows_in_table: studies.filter((s) => s.retraction_status === "expression_of_concern").length,
      mers_pub_status: c.mers_pub_status,
      mers_pub_size: c.mers_pub_size,
      mers_cluster_size: c.mers_cluster_size,
      studies,
    };
  }

  function populateSelect(list) {
    const sel = document.getElementById("recon-case-select");
    sel.innerHTML = list.map((c, idx) => {
      const tag = c.retracted_rows_in_table > 0 ? `[RET:${c.retracted_rows_in_table}]` : (c.eoc_rows_in_table > 0 ? `[EoC:${c.eoc_rows_in_table}]` : (c.cohort_source ? "[AK]" : "[A2]"));
      return `<option value="${idx}">${tag} ${esc(c.pmcid)} (k=${c.k_studies}) — ${esc((c.title || "").slice(0, 56))}</option>`;
    }).join("");
  }

  async function init() {
    let loaded = [];
    try {
      const rAk = await fetch("/data/ananke_case_studies.json");
      if (rAk.ok) {
        const dAk = await rAk.json();
        loaded = loaded.concat((dAk.cases || []).map(normalizeAnankeCase));
      }
    } catch (_) {}
    try {
      const resp = await fetch("/data/aletheia_ii_reconstructions.json");
      if (resp.ok) {
        const doc = await resp.json();
        loaded = loaded.concat(doc.reconstructions || []);
      }
    } catch (_) {}

    if (!loaded.length) {
      const banner = document.getElementById("recon-meta-banner");
      if (banner) banner.innerHTML = `<span style="color:#b91c1c">Failed to load local reconstruction datasets.</span>`;
      return;
    }
    allCases = loaded;
    let filtered = allCases.slice();
    populateSelect(filtered);
    activeCase = filtered[0];

    const sel = document.getElementById("recon-case-select");
    sel.addEventListener("change", () => {
      activeCase = filtered[Number(sel.value)];
      excluded = new Set();
      renderAll();
    });

    const searchIn = document.getElementById("recon-search-input");
    const searchSt = document.getElementById("recon-search-status");
    if (searchIn) {
      searchIn.addEventListener("input", () => {
        const q = searchIn.value.trim().toLowerCase();
        if (!q) {
          filtered = allCases.slice();
          if (searchSt) searchSt.textContent = `Showing all ${filtered.length} locally indexed verified cases (no live backend lookup).`;
        } else {
          filtered = allCases.filter((c) =>
            (c.pmcid || "").toLowerCase().includes(q) ||
            (c.doi || "").toLowerCase().includes(q) ||
            (c.title || "").toLowerCase().includes(q) ||
            (c.archetype || "").toLowerCase().includes(q) ||
            (c.studies || []).some((s) => (s.doi || "").toLowerCase().includes(q) || (s.pmid || "").toLowerCase().includes(q) || (s.label || "").toLowerCase().includes(q))
          );
          if (searchSt) searchSt.textContent = `${filtered.length}/${allCases.length} local matches for "${searchIn.value.trim()}" (scope: static local JSON corpus).`;
        }
        populateSelect(filtered);
        if (filtered.length) {
          activeCase = filtered[0];
          excluded = new Set();
          renderAll();
        }
      });
    }

    document.getElementById("recon-est-select").addEventListener("change", renderAll);
    const rhoEl = document.getElementById("recon-rho-slider");
    if (rhoEl) rhoEl.addEventListener("input", renderAll);
    document.getElementById("btn-remove-retracted").addEventListener("click", () => {
      excluded = new Set(activeCase.studies.filter((s) => s.retraction_status === "retracted").map((s) => s.study_id));
      renderAll();
    });
    document.getElementById("btn-remove-eoc").addEventListener("click", () => {
      excluded = new Set(activeCase.studies.filter((s) => s.retraction_status === "retracted" || s.retraction_status === "expression_of_concern").map((s) => s.study_id));
      renderAll();
    });
    document.getElementById("btn-dedup-clusters").addEventListener("click", () => {
      const seen = new Set();
      const ex = new Set();
      for (const s of activeCase.studies) {
        if (seen.has(s.cluster_id)) ex.add(s.study_id);
        else seen.add(s.cluster_id);
      }
      excluded = ex;
      renderAll();
    });
    document.getElementById("btn-reset-studies").addEventListener("click", () => {
      excluded = new Set();
      renderAll();
    });
    document.getElementById("btn-dl-svg").addEventListener("click", () => {
      downloadFile(`${activeCase.pmcid}_forest_plot.svg`, lastSvg, "image/svg+xml");
    });
    document.getElementById("btn-dl-csv").addEventListener("click", () => {
      const rows = ["study_id,label,yi,vi,cluster_id,retraction_status,included"];
      for (const s of activeCase.studies) {
        rows.push([
          csvCell(s.study_id), csvCell(s.label), s.yi, s.vi,
          csvCell(s.cluster_id), csvCell(s.retraction_status), !excluded.has(s.study_id)
        ].join(","));
      }
      downloadFile(`${activeCase.pmcid}_studies.csv`, rows.join("\n"), "text/csv");
    });
    document.getElementById("btn-dl-json").addEventListener("click", async () => {
      const est = document.getElementById("recon-est-select").value;
      const rhoVal = rhoEl ? Number(rhoEl.value) : 0.5;
      const payload = {
        schema_version: "estcheck.ananke.reproducibility_receipt.v1",
        generated_at_utc: new Date().toISOString(),
        estimator: est,
        within_cluster_rho: rhoVal,
        case: activeCase,
        excluded_ids: Array.from(excluded),
      };
      const canon = JSON.stringify(payload);
      let digestHex = "unavailable";
      try {
        const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canon));
        digestHex = Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
      } catch (_) {}
      const wrapped = { ...payload, payload_sha256: digestHex };
      downloadFile(`${activeCase.pmcid}_ananke_reproducibility.json`, JSON.stringify(wrapped, null, 2), "application/json");
    });
    renderAll();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
