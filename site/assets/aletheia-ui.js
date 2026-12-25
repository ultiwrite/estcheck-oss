// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck — Project Aletheia Scientific Network Observatory Interactive UI
// Pure vanilla ES2020, zero external runtime dependencies, zero network uploads.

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

  function fmtPct(v) {
    if (v == null || Number.isNaN(Number(v))) return "—";
    return (Number(v) * 100).toFixed(1) + "%";
  }

  function fmtDec(v, d) {
    if (v == null || Number.isNaN(Number(v))) return "—";
    return Number(v).toFixed(d == null ? 3 : d);
  }

  function shortHash(h, n) {
    if (!h) return "—";
    const s = String(h);
    return s.length > (n || 16) ? s.slice(0, n || 16) + "…" : s;
  }

  async function fetchJson(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status} loading ${url}`);
    return r.json();
  }

  function downloadJson(filename, obj) {
    const blob = new Blob([JSON.stringify(obj, null, 2) + "\n"], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function stateTagClass(state) {
    const s = String(state || "").toUpperCase();
    if (s === "CONFIRMED" || s === "APPLIED" || s === "PUBLICATION_READY" || s === "PUBLISHED") return "ok";
    if (s === "INVESTIGATIVE_LEAD" || s === "STRUCTURAL_SIGNAL" || s === "PROBABLE") return "warn";
    if (s === "REJECTED" || s === "WITHDRAWN") return "alert";
    return "";
  }

  // =========================================================================
  // 1. HOME CORPUS KPI STRIP + FEATURED LEADS PREVIEW
  // =========================================================================
  async function mountHome(root) {
    try {
      const [census, leadsDoc, abDoc] = await Promise.all([
        fetchJson("/data/corpus_census.json"),
        fetchJson("/data/lead_packets.json"),
        fetchJson("/data/ablation_results.json"),
      ]);
      const dc = census.derived_counts || {};
      const setTxt = (sel, val) => {
        const el = root.querySelector(sel);
        if (el) el.textContent = val;
      };
      setTxt("[data-kpi-pubs]", fmtNum(dc.publications_indexed));
      setTxt("[data-kpi-researchers]", fmtNum(dc.resolved_researchers_total));
      setTxt("[data-kpi-institutions]", fmtNum(dc.resolved_institutions_total));
      setTxt("[data-kpi-notices]", fmtNum(dc.integrity_notices_total_retraction_watch));
      setTxt("[data-kpi-communities]", fmtNum((abDoc.real_corpus_ablation || {}).communities_analyzed));

      const tbody = root.querySelector("[data-home-leads-body]") || document.querySelector("[data-home-leads-body]");
      if (tbody) {
        const leads = (leadsDoc.leads || []).slice(0, 5);
        tbody.innerHTML = leads
          .map((p) => {
            const sm = p.structural_measurements || {};
            const dep = sm.credibility_dependency || {};
            const ml = sm.multilayer_reinforcement || {};
            const integ = sm.integrity_event_propagation || {};
            return `<tr data-goto="/explorer.html#${esc(p.network_id)}">
              <td class="mono"><strong>${esc(p.network_id)}</strong></td>
              <td><span class="al-tag ${stateTagClass(p.candidate_state)}">${esc(p.candidate_state)}</span></td>
              <td class="mono">${fmtNum((p.resolved_entities.researchers || []).length)}</td>
              <td class="mono">${fmtNum(ml.active_layer_count || 0)} layers</td>
              <td class="mono">${fmtPct(dep.external_recognition_ratio)}</td>
              <td class="mono">${fmtNum(integ.noticed_publications || 0)}</td>
              <td><a href="/explorer.html#${esc(p.network_id)}">Inspect →</a></td>
            </tr>`;
          })
          .join("");
        tbody.querySelectorAll("tr[data-goto]").forEach((tr) => {
          tr.addEventListener("click", (e) => {
            if (e.target.tagName !== "A") window.location.href = tr.getAttribute("data-goto");
          });
        });
      }
    } catch (err) {
      const box = root.querySelector("[data-home-status]");
      if (box) box.textContent = "Snapshot unavailable: " + err.message;
    }
  }

  // =========================================================================
  // 2. INTERACTIVE SCIENTIFIC NETWORK EXPLORER (incident.io + Braintrust)
  // =========================================================================
  async function mountExplorer(root) {
    const selNet = root.querySelector("[data-exp-network]");
    const yearSlider = root.querySelector("[data-exp-year]");
    const yearLabel = root.querySelector("[data-exp-year-label]");
    const removalSel = root.querySelector("[data-exp-removal]");
    const svgWrap = root.querySelector("[data-exp-svg]");
    const topMeta = root.querySelector("[data-exp-topbar-meta]");
    const inspector = root.querySelector("[data-exp-inspector]");
    const snapRail = root.querySelector("[data-exp-snapshots]");
    const dlBtn = root.querySelector("[data-exp-download]");
    const zoomInBtn = root.querySelector("[data-exp-zoom-in]");
    const zoomOutBtn = root.querySelector("[data-exp-zoom-out]");
    const zoomResetBtn = root.querySelector("[data-exp-zoom-reset]");

    const layerColors = {
      citation: "#115e49",
      coauthorship: "#264e70",
      affiliation: "#874f00",
      funding: "#666960",
    };

    const state = {
      leads: [],
      currentLead: null,
      layers: { citation: true, coauthorship: true, affiliation: true, funding: true },
      asOfYear: 2026,
      removalStage: 0,
      zoom: 1.0,
      selectedNodeId: null,
      selectedEdgeIdx: null,
      expandedNodes: new Set(),
    };

    function computeLayout(nodes) {
      // Deterministic institution-grouped circular layout (never a random hairball)
      const cx = 340;
      const cy = 240;
      const groups = new Map();
      nodes.forEach((n) => {
        const gKey = (n.institutions && n.institutions[0]) || "unaffiliated";
        if (!groups.has(gKey)) groups.set(gKey, []);
        groups.get(gKey).push(n);
      });
      const ordered = [];
      Array.from(groups.keys())
        .sort()
        .forEach((k) => {
          groups.get(k).forEach((n) => ordered.push(n));
        });
      const count = Math.max(ordered.length, 1);
      const radius = Math.min(185, Math.max(105, 85 + count * 5.2));
      const pos = {};
      ordered.forEach((n, i) => {
        const angle = (2 * Math.PI * i) / count - Math.PI / 2;
        pos[n.id] = {
          x: cx + Math.cos(angle) * radius,
          y: cy + Math.sin(angle) * radius,
        };
      });
      return pos;
    }

    function computeLccSize(nodes, activeEdges) {
      if (!nodes.length) return 0;
      const adj = new Map();
      nodes.forEach((n) => adj.set(n.id, new Set()));
      activeEdges.forEach((e) => {
        if (adj.has(e.source) && adj.has(e.target)) {
          adj.get(e.source).add(e.target);
          adj.get(e.target).add(e.source);
        }
      });
      const seen = new Set();
      let best = 0;
      for (const id of adj.keys()) {
        if (seen.has(id)) continue;
        let sz = 0;
        const q = [id];
        seen.add(id);
        while (q.length) {
          const cur = q.shift();
          sz++;
          for (const nb of adj.get(cur)) {
            if (!seen.has(nb)) {
              seen.add(nb);
              q.push(nb);
            }
          }
        }
        if (sz > best) best = sz;
      }
      return best;
    }

    function getFilteredEdges(lead) {
      const graph = lead.network_graph || { nodes: [], edges: [] };
      const edges = graph.edges || [];
      const coauthPairs = new Set();
      const affPairs = new Set();
      edges.forEach((e) => {
        const pair = [e.source, e.target].sort().join("|");
        if (e.layer === "coauthorship") coauthPairs.add(pair);
        if (e.layer === "affiliation") affPairs.add(pair);
      });

      return edges.map((e, idx) => {
        const layerOn = !!state.layers[e.layer];
        const yearOk = e.first_year == null || Number(e.first_year) <= state.asOfYear;
        let removedByStage = false;
        const pair = [e.source, e.target].sort().join("|");
        if (e.layer === "citation" && state.removalStage > 0) {
          if (state.removalStage >= 2 && coauthPairs.has(pair)) removedByStage = true;
          if (state.removalStage >= 4 && affPairs.has(pair)) removedByStage = true;
          if (state.removalStage >= 5) removedByStage = true; // exclude internal community citations
        }
        if (state.removalStage >= 2 && e.layer === "coauthorship") removedByStage = true;
        if (state.removalStage >= 4 && e.layer === "affiliation") removedByStage = true;
        return { ...e, _idx: idx, _visible: layerOn && yearOk, _removed: removedByStage };
      });
    }

    function renderSnapshots(lead) {
      if (!snapRail) return;
      const snaps = lead.historical_evolution_snapshots || [];
      if (!snaps.length) {
        const yrSeries = lead.relationship_chronology || [];
        if (!yrSeries.length) {
          snapRail.innerHTML = `<div class="al-snap-node"><strong>as_of_${esc(lead.as_of_year)}</strong><div>Snapshot active</div></div>`;
          return;
        }
        snapRail.innerHTML = yrSeries
          .slice(-5)
          .map(
            (y) => `<div class="al-snap-node ${Number(y.year) <= state.asOfYear ? "active" : ""}">
            <strong>${esc(y.year)}</strong>
            <div>${fmtNum(y.publications)} pubs · ${fmtNum(y.internal_citations)} int cites</div>
          </div>`
          )
          .join("");
        return;
      }
      snapRail.innerHTML = snaps
        .map(
          (s) => `<button type="button" class="al-snap-node ${Number(s.as_of_year) === state.asOfYear ? "active" : ""}" data-snap-yr="${esc(s.as_of_year)}" style="text-align:left;cursor:pointer">
          <strong>as_of_${esc(s.as_of_year)}</strong>
          <div>${fmtNum(s.active_members)} active · ${fmtNum(s.publications)} pubs</div>
          <div style="color:var(--ink-3)">${fmtNum(s.internal_citations)} cites · ${fmtNum(s.integrity_notices)} notices</div>
        </button>`
        )
        .join("");
      snapRail.querySelectorAll("[data-snap-yr]").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.asOfYear = Number(btn.getAttribute("data-snap-yr"));
          if (yearSlider) yearSlider.value = String(state.asOfYear);
          if (yearLabel) yearLabel.textContent = String(state.asOfYear);
          render();
        });
      });
    }

    function renderInspector(lead, nodes, filteredEdges, lccSize) {
      if (!inspector) return;
      const sm = lead.structural_measurements || {};
      const dep = sm.credibility_dependency || {};
      const rc = sm.reciprocal_citations || {};
      const ml = sm.multilayer_reinforcement || {};
      const integ = sm.integrity_event_propagation || {};
      const res = sm.network_resilience || {};
      const curve = dep.retention_curve || [];
      const instMap = new Map((lead.resolved_entities.institutions || []).map((i) => [i.institution_id, i]));

      // Selected Node inspection
      if (state.selectedNodeId) {
        const node = nodes.find((n) => n.id === state.selectedNodeId);
        if (node) {
          const incident = filteredEdges.filter((e) => e._visible && !e._removed && (e.source === node.id || e.target === node.id));
          const instNames = (node.institutions || []).map((iid) => (instMap.get(iid) ? instMap.get(iid).canonical_name : iid));
          inspector.innerHTML = `
            <div class="al-inspector-head">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span class="al-tag ${stateTagClass(node.identity_state)}">${esc(node.identity_state || "PROBABLE")}</span>
                <button type="button" class="al-chip" data-clear-sel>← Network summary</button>
              </div>
              <h3>${esc(node.label)}</h3>
              <div class="mono" style="font-size:11.5px;color:var(--ink-3);word-break:break-all">${esc(node.id)}</div>
            </div>
            <div class="al-metric-grid">
              <div class="al-metric-cell"><span class="k">Works in Subgraph</span><span class="v">${fmtNum(node.works)}</span></div>
              <div class="al-metric-cell"><span class="k">Visible Incident Edges</span><span class="v">${fmtNum(incident.length)}</span></div>
              <div class="al-metric-cell"><span class="k">ORCID</span><span class="v" style="font-size:11.5px">${esc(node.orcid || "Unlinked")}</span></div>
              <div class="al-metric-cell"><span class="k">Integrity Notice</span><span class="v">${node.has_integrity_notice ? "Present" : "None"}</span></div>
            </div>
            <div>
              <div class="al-control-label">Documented Institutions</div>
              <div style="font-size:13px;color:var(--ink-2)">${instNames.length ? instNames.map((x) => `<div>• ${esc(x)}</div>`).join("") : "None recorded in snapshot"}</div>
            </div>
            <div>
              <div class="al-control-label">Active Connections (${incident.length})</div>
              <div style="display:grid;gap:6px;font-size:12.5px">
                ${incident
                  .slice(0, 12)
                  .map((e) => {
                    const otherId = e.source === node.id ? e.target : e.source;
                    const other = nodes.find((x) => x.id === otherId);
                    const dir = e.directed ? (e.source === node.id ? "→" : "←") : "↔";
                    return `<div style="padding:6px 8px;background:var(--bg);border:1px solid var(--border);border-radius:3px">
                      <span class="al-tag">${esc(e.layer)}</span> ${dir} <strong>${esc(other ? other.label : otherId)}</strong>
                      <div class="mono" style="font-size:11px;color:var(--ink-3)">w=${esc(e.weight)} · ${esc(e.provenance || "")} ${e.first_year ? "· " + e.first_year : ""}</div>
                    </div>`;
                  })
                  .join("") || "<span style='color:var(--ink-3)'>No visible edges under active filters.</span>"}
              </div>
            </div>
          `;
          const clearBtn = inspector.querySelector("[data-clear-sel]");
          if (clearBtn) clearBtn.addEventListener("click", () => { state.selectedNodeId = null; state.selectedEdgeIdx = null; render(); });
          return;
        }
      }

      // Selected Edge inspection
      if (state.selectedEdgeIdx != null) {
        const edge = filteredEdges.find((e) => e._idx === state.selectedEdgeIdx);
        if (edge) {
          const src = nodes.find((n) => n.id === edge.source);
          const dst = nodes.find((n) => n.id === edge.target);
          inspector.innerHTML = `
            <div class="al-inspector-head">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <span class="al-tag ok">${esc(edge.layer.toUpperCase())} EDGE</span>
                <button type="button" class="al-chip" data-clear-sel>← Network summary</button>
              </div>
              <h3>${esc(src ? src.label : edge.source)} ${edge.directed ? "→" : "↔"} ${esc(dst ? dst.label : edge.target)}</h3>
            </div>
            <div class="al-metric-grid">
              <div class="al-metric-cell"><span class="k">Weight</span><span class="v">${fmtNum(edge.weight)}</span></div>
              <div class="al-metric-cell"><span class="k">Direction</span><span class="v">${edge.directed ? "Directed" : "Undirected"}</span></div>
              <div class="al-metric-cell"><span class="k">First Year</span><span class="v">${esc(edge.first_year || "Snapshot")}</span></div>
              <div class="al-metric-cell"><span class="k">Status</span><span class="v">${edge._removed ? "Ablated" : "Active"}</span></div>
            </div>
            <div>
              <div class="al-control-label">Source Provenance</div>
              <div class="mono" style="font-size:12px;color:var(--ink-2)">${esc(edge.provenance || "public_registry")}</div>
              <p style="font-size:12.5px;color:var(--ink-3);margin-top:8px">Derived strictly from explicit public bibliographic or institutional metadata. Does not establish misconduct or intent.</p>
            </div>
          `;
          const clearBtn = inspector.querySelector("[data-clear-sel]");
          if (clearBtn) clearBtn.addEventListener("click", () => { state.selectedEdgeIdx = null; render(); });
          return;
        }
      }

      // Default Network Summary Inspector
      const baseLcc = computeLccSize(nodes, filteredEdges.filter((e) => e._visible));
      const fragPct = baseLcc > 0 ? Math.max(0, 1 - lccSize / baseLcc) : 0;
      const rcpt = lead.estcheck_verification_receipt || {};
      inspector.innerHTML = `
        <div class="al-inspector-head">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
            <span class="al-tag ${stateTagClass(lead.candidate_state)}">${esc(lead.candidate_state)}</span>
            <span class="mono" style="font-size:11px;color:var(--ink-3)">${esc(lead.network_id)}</span>
          </div>
          <h3>Network Structural Profile</h3>
          <p style="font-size:12.5px;color:var(--ink-2);margin:0">${esc(lead.investigative_question)}</p>
        </div>

        <div class="al-metric-grid">
          <div class="al-metric-cell"><span class="k">Visible LCC Size</span><span class="v">${fmtNum(lccSize)} / ${fmtNum(nodes.length)}</span></div>
          <div class="al-metric-cell"><span class="k">Removal Frag.</span><span class="v">${fmtPct(fragPct)}</span></div>
          <div class="al-metric-cell"><span class="k">Reciprocity</span><span class="v">${fmtPct(rc.weighted_reciprocity)}</span></div>
          <div class="al-metric-cell"><span class="k">Ext. Recognition</span><span class="v">${fmtPct(dep.external_recognition_ratio)}</span></div>
          <div class="al-metric-cell"><span class="k">Active Layers</span><span class="v">${fmtNum(ml.active_layer_count)} / 6</span></div>
          <div class="al-metric-cell"><span class="k">Integrity Notices</span><span class="v">${fmtNum(integ.noticed_publications || 0)}</span></div>
        </div>

        <div>
          <div class="al-control-label"><span>6-Stage Citation Retention Curve</span><span>${fmtNum(dep.raw_incoming_citations)} cites</span></div>
          <div class="al-bar-list">
            ${curve
              .map((st, idx) => {
                const frac = Number(st.retention_ratio != null ? st.retention_ratio : (st.retained_fraction || 0));
                const cls = frac < 0.35 ? "danger" : frac < 0.65 ? "caution" : "";
                const activeMark = idx === state.removalStage ? " style='font-weight:700;color:var(--ink)'" : "";
                const lbl = String(st.stage || "").replace(/^\d+_/, "").replace(/^excl_/, "no ").replace(/_/g, " ").slice(0, 14);
                return `<div class="al-bar-row"${activeMark}>
                  <span title="${esc(st.stage)}">${idx}. ${esc(lbl)}</span>
                  <div class="al-bar-track"><div class="al-bar-fill ${cls}" style="width:${Math.round(frac * 100)}%"></div></div>
                  <span style="text-align:right">${Math.round(frac * 100)}%</span>
                </div>`;
              })
              .join("")}
          </div>
        </div>

        <div>
          <div class="al-control-label">EstCheck Ledger Receipt</div>
          <div class="mono" style="font-size:11.5px;color:var(--ink-2);background:var(--bg);padding:8px 10px;border:1px solid var(--border);border-radius:3px;word-break:break-all">
            <div>record_hash: ${esc(shortHash(rcpt.record_hash, 24))}</div>
            <div>merkle_root: ${esc(shortHash(rcpt.merkle_root_rfc6962, 24))}</div>
            <div>key_id: ${esc(rcpt.key_id || "—")} · <a href="/data.html">Verify offline →</a></div>
          </div>
        </div>

        <div style="font-size:12px;color:var(--ink-3)">
          <strong>Max ablation LCC drop:</strong> ${fmtPct(res.max_lcc_fragmentation_drop)} · <a href="/investigations.html#${esc(lead.network_id)}">Full lead packet →</a>
        </div>
      `;
    }

    function render() {
      const lead = state.currentLead;
      if (!lead || !svgWrap) return;
      const graph = lead.network_graph || { nodes: [], edges: [] };
      const nodes = graph.nodes || [];
      const pos = computeLayout(nodes);
      const filteredEdges = getFilteredEdges(lead);
      const activeEdges = filteredEdges.filter((e) => e._visible && !e._removed);
      const lccSize = computeLccSize(nodes, activeEdges);

      if (topMeta) {
        topMeta.innerHTML = `<span><strong>${esc(lead.network_id)}</strong> · ${fmtNum(nodes.length)} researchers · ${fmtNum(activeEdges.length)} active edges (of ${fmtNum(filteredEdges.length)}) · as_of_${esc(state.asOfYear)}</span>
        <span>Click any node or edge to inspect provenance</span>`;
      }

      const vbW = 680 / state.zoom;
      const vbH = 480 / state.zoom;
      const vbX = 340 - vbW / 2;
      const vbY = 240 - vbH / 2;

      const edgesSvg = filteredEdges
        .filter((e) => e._visible)
        .map((e) => {
          const a = pos[e.source];
          const b = pos[e.target];
          if (!a || !b) return "";
          const col = layerColors[e.layer] || "#666960";
          const dash = e.layer === "affiliation" ? ' stroke-dasharray="5 4"' : e.layer === "funding" ? ' stroke-dasharray="2 3"' : "";
          const opacity = e._removed ? "0.13" : state.selectedEdgeIdx === e._idx ? "1" : "0.78";
          const sw = e._removed ? "1" : Math.min(3.5, 1.2 + Math.log1p(e.weight || 1) * 0.7).toFixed(1);
          const mx = (a.x + b.x) / 2 + (e.layer === "citation" ? 10 : e.layer === "affiliation" ? -10 : 0);
          const my = (a.y + b.y) / 2 + (e.layer === "citation" ? -10 : e.layer === "affiliation" ? 10 : 0);
          const marker = e.directed && !e._removed ? ' marker-end="url(#al-arr)"' : "";
          return `<path d="M ${a.x.toFixed(1)} ${a.y.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}"
            fill="none" stroke="${col}" stroke-width="${sw}" stroke-opacity="${opacity}"${dash}${marker}
            data-edge-idx="${e._idx}" style="cursor:pointer"/>`;
        })
        .join("");

      const nodesSvg = nodes
        .map((n) => {
          const p = pos[n.id];
          if (!p) return "";
          const sel = state.selectedNodeId === n.id;
          const r = Math.min(18, Math.max(9, 8 + Math.sqrt(n.works || 1) * 2.2));
          const stroke = sel ? "#141513" : n.has_integrity_notice ? "#a61e22" : n.identity_state === "CONFIRMED" ? "#115e49" : "#666960";
          const fill = sel ? "#115e49" : n.has_integrity_notice ? "#fbecec" : "#ffffff";
          const textFill = sel ? "#ffffff" : "#141513";
          const shortLbl = (n.label || n.id).split(" ").slice(-1)[0].slice(0, 14);
          return `<g data-node-id="${esc(n.id)}" style="cursor:pointer">
            <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r.toFixed(1)}" fill="${fill}" stroke="${stroke}" stroke-width="${sel ? 2.6 : 1.8}"/>
            ${n.has_integrity_notice ? `<circle cx="${(p.x + r * 0.72).toFixed(1)}" cy="${(p.y - r * 0.72).toFixed(1)}" r="3.4" fill="#a61e22"/>` : ""}
            <rect x="${(p.x - 42).toFixed(1)}" y="${(p.y + r + 3).toFixed(1)}" width="84" height="16" rx="2" fill="#ffffff" fill-opacity="0.9" stroke="#dad7cd" stroke-width="0.7"/>
            <text x="${p.x.toFixed(1)}" y="${(p.y + r + 14).toFixed(1)}" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="9.5" fill="#141513">${esc(shortLbl)}</text>
            <text x="${p.x.toFixed(1)}" y="${(p.y + 3.5).toFixed(1)}" text-anchor="middle" font-family="IBM Plex Mono, monospace" font-size="9" font-weight="600" fill="${textFill}">${fmtNum(n.works)}</text>
          </g>`;
        })
        .join("");

      svgWrap.innerHTML = `<svg viewBox="${vbX.toFixed(1)} ${vbY.toFixed(1)} ${vbW.toFixed(1)} ${vbH.toFixed(1)}" role="img" aria-label="Interactive scientific relationship network graph for ${esc(lead.network_id)}">
        <defs>
          <marker id="al-arr" viewBox="0 0 10 10" refX="14" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill="#115e49"/>
          </marker>
        </defs>
        ${edgesSvg}
        ${nodesSvg}
      </svg>`;

      svgWrap.querySelectorAll("[data-node-id]").forEach((g) => {
        g.addEventListener("click", () => {
          state.selectedNodeId = g.getAttribute("data-node-id");
          state.selectedEdgeIdx = null;
          render();
        });
      });
      svgWrap.querySelectorAll("[data-edge-idx]").forEach((p) => {
        p.addEventListener("click", () => {
          state.selectedEdgeIdx = Number(p.getAttribute("data-edge-idx"));
          state.selectedNodeId = null;
          render();
        });
      });

      renderSnapshots(lead);
      renderInspector(lead, nodes, filteredEdges, lccSize);
    }

    try {
      const leadsDoc = await fetchJson("/data/lead_packets.json");
      state.leads = leadsDoc.leads || [];
      if (!state.leads.length) {
        if (svgWrap) svgWrap.innerHTML = `<div style="padding:24px">No analyzed network lead packets found in snapshot.</div>`;
        return;
      }
      const hashId = (window.location.hash || "").replace(/^#/, "");
      const initial = state.leads.find((l) => l.network_id === hashId) || state.leads[0];
      state.currentLead = initial;

      if (selNet) {
        selNet.innerHTML = state.leads
          .map((l) => {
            const cnt = (l.resolved_entities.researchers || []).length;
            const ntc = ((l.structural_measurements || {}).integrity_event_propagation || {}).noticed_publications || 0;
            return `<option value="${esc(l.network_id)}" ${l.network_id === initial.network_id ? "selected" : ""}>${esc(l.network_id)} · ${cnt} researchers · ${ntc} notices</option>`;
          })
          .join("");
        selNet.addEventListener("change", () => {
          state.currentLead = state.leads.find((l) => l.network_id === selNet.value) || state.leads[0];
          state.selectedNodeId = null;
          state.selectedEdgeIdx = null;
          window.history.replaceState(null, "", "#" + state.currentLead.network_id);
          render();
        });
      }

      root.querySelectorAll("[data-layer-toggle]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const layer = btn.getAttribute("data-layer-toggle");
          state.layers[layer] = !state.layers[layer];
          btn.classList.toggle("active", state.layers[layer]);
          btn.setAttribute("aria-pressed", state.layers[layer] ? "true" : "false");
          render();
        });
      });

      if (yearSlider) {
        yearSlider.addEventListener("input", () => {
          state.asOfYear = Number(yearSlider.value);
          if (yearLabel) yearLabel.textContent = String(state.asOfYear);
          render();
        });
      }

      if (removalSel) {
        removalSel.addEventListener("change", () => {
          state.removalStage = Number(removalSel.value);
          render();
        });
      }

      if (zoomInBtn) zoomInBtn.addEventListener("click", () => { state.zoom = Math.min(2.2, state.zoom + 0.2); render(); });
      if (zoomOutBtn) zoomOutBtn.addEventListener("click", () => { state.zoom = Math.max(0.6, state.zoom - 0.2); render(); });
      if (zoomResetBtn) zoomResetBtn.addEventListener("click", () => { state.zoom = 1.0; state.selectedNodeId = null; state.selectedEdgeIdx = null; render(); });

      if (dlBtn) {
        dlBtn.addEventListener("click", () => {
          const lead = state.currentLead;
          const activeEdges = getFilteredEdges(lead).filter((e) => e._visible && !e._removed);
          downloadJson(`${lead.network_id}_as_of_${state.asOfYear}_stage${state.removalStage}.json`, {
            format: "estcheck.aletheia.explorer-subset.v1",
            network_id: lead.network_id,
            as_of_year: state.asOfYear,
            removal_stage: state.removalStage,
            active_layers: Object.keys(state.layers).filter((k) => state.layers[k]),
            estcheck_verification_receipt: lead.estcheck_verification_receipt || null,
            nodes: (lead.network_graph || {}).nodes || [],
            edges: activeEdges.map(({ _idx, _visible, _removed, ...rest }) => rest),
          });
        });
      }

      render();
    } catch (err) {
      if (svgWrap) svgWrap.innerHTML = `<div style="padding:24px;color:var(--danger)">Explorer data error: ${esc(err.message)}</div>`;
    }
  }

  // =========================================================================
  // 3. NETWORK INVESTIGATIONS TABLE + FULL EVIDENCE PACKET DRAWER
  // =========================================================================
  async function mountInvestigations(root) {
    const tbody = root.querySelector("[data-inv-tbody]");
    const drawer = root.querySelector("[data-inv-drawer]");
    const searchEl = root.querySelector("[data-inv-search]");
    const stateSel = root.querySelector("[data-inv-state]");

    try {
      const doc = await fetchJson("/data/lead_packets.json");
      const leads = doc.leads || [];
      let selectedId = (window.location.hash || "").replace(/^#/, "") || (leads[0] && leads[0].network_id);

      function renderDrawer(pkt) {
        if (!drawer || !pkt) return;
        const sm = pkt.structural_measurements || {};
        const dep = sm.credibility_dependency || {};
        const rc = sm.reciprocal_citations || {};
        const ml = sm.multilayer_reinforcement || {};
        const nom = sm.nominal_independence_audit || {};
        const integ = sm.integrity_event_propagation || {};
        const prio = pkt.investigative_prioritization || {};
        const rcpt = pkt.estcheck_verification_receipt || {};
        const corrs = pkt.applied_corrections || [];

        drawer.innerHTML = `
          <div class="al-inspector-head">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
              <span class="al-tag ${stateTagClass(pkt.candidate_state)}">${esc(pkt.candidate_state)}</span>
              <div style="display:flex;gap:6px">
                <a class="al-chip active" href="/explorer.html#${esc(pkt.network_id)}">Open in Explorer →</a>
                <button type="button" class="al-chip" data-dl-pkt>Download JSON</button>
              </div>
            </div>
            <h3 style="margin-top:8px">${esc(pkt.network_id)}</h3>
            <p style="font-size:13px;color:var(--ink-2);margin:4px 0 0">${esc(pkt.investigative_question)}</p>
          </div>

          <div class="al-notice-banner">
            <strong>Non-adjudicative lead:</strong> <code>is_misconduct_determination: false</code> · <code>action_authorised: false</code>. Documents observable structural convergence relative to matched peers.
          </div>

          ${corrs.length ? `<div style="padding:10px 12px;background:var(--accent-tint);border:1px solid var(--accent-border);border-radius:3px;font-size:12.5px">
            <strong>Applied Public Correction (${corrs.length}):</strong> ${esc(corrs[0].summary)}
            <div class="mono" style="font-size:11px;margin-top:4px">Ledger hash: ${esc(shortHash(corrs[0].estcheck_record_hash, 22))}</div>
          </div>` : ""}

          <div class="al-metric-grid">
            <div class="al-metric-cell"><span class="k">Researchers / Insts</span><span class="v">${fmtNum(pkt.resolved_entities.researchers.length)} / ${fmtNum(pkt.resolved_entities.institutions.length)}</span></div>
            <div class="al-metric-cell"><span class="k">Active Layers</span><span class="v">${fmtNum(ml.active_layer_count)} (${esc((ml.active_layers || []).slice(0, 3).join(", "))})</span></div>
            <div class="al-metric-cell"><span class="k">Weighted Reciprocity</span><span class="v">${fmtPct(rc.weighted_reciprocity)}</span></div>
            <div class="al-metric-cell"><span class="k">External Recognition</span><span class="v">${fmtPct(dep.external_recognition_ratio)}</span></div>
            <div class="al-metric-cell"><span class="k">Hidden Inst. Ties</span><span class="v">${fmtNum(nom.nominally_separate_with_documented_ties || 0)}</span></div>
            <div class="al-metric-cell"><span class="k">Integrity Notices</span><span class="v">${fmtNum(integ.noticed_publications || 0)} (${fmtNum(integ.honest_error_only_notices || 0)} err-only)</span></div>
          </div>

          <div>
            <div class="al-control-label">Prioritization Components (Interpretable)</div>
            <div class="mono" style="font-size:11.5px;display:grid;gap:4px;background:var(--bg);padding:9px 10px;border:1px solid var(--border);border-radius:3px">
              ${Object.entries(prio.components || {})
                .map(([k, v]) => `<div>${esc(k)}: <strong>${fmtDec(v, 3)}</strong></div>`)
                .join("")}
            </div>
          </div>

          <div>
            <div class="al-control-label">Alternative Benign Interpretations</div>
            <ul style="margin:0;padding-left:18px;font-size:12.5px;color:var(--ink-2);display:grid;gap:4px">
              ${(pkt.alternative_interpretations || []).map((a) => `<li>${esc(a)}</li>`).join("")}
            </ul>
          </div>

          <div>
            <div class="al-control-label">Sample Publications (${(pkt.relevant_publications || []).length})</div>
            <div style="display:grid;gap:6px;font-size:12px">
              ${(pkt.relevant_publications || [])
                .slice(0, 5)
                .map(
                  (pub) => `<div style="padding:6px 8px;background:var(--bg);border:1px solid var(--border);border-radius:3px">
                  <div><strong>${esc(pub.title || pub.pub_id)}</strong> (${esc(pub.pub_year || "—")})</div>
                  <div class="mono" style="font-size:11px;color:var(--ink-3)">${esc(pub.venue || "Unknown venue")} · cited_by=${fmtNum(pub.cited_by_count)} ${pub.is_retracted ? "· <span style='color:var(--danger)'>RETRACTED</span>" : ""}</div>
                </div>`
                )
                .join("")}
            </div>
          </div>

          <div>
            <div class="al-control-label">EstCheck Verification Receipt</div>
            <div class="mono" style="font-size:11px;color:var(--ink-2);word-break:break-all;background:var(--bg);padding:8px 10px;border:1px solid var(--border);border-radius:3px">
              <div>content_sha256: ${esc(pkt.content_sha256)}</div>
              <div>record_hash: ${esc(rcpt.record_hash || "—")}</div>
              <div>merkle_root: ${esc(rcpt.merkle_root_rfc6962 || "—")}</div>
            </div>
          </div>
        `;
        const dlBtn = drawer.querySelector("[data-dl-pkt]");
        if (dlBtn) dlBtn.addEventListener("click", () => downloadJson(`${pkt.network_id}_lead_packet.json`, pkt));
      }

      function renderTable() {
        const q = (searchEl ? searchEl.value : "").trim().toLowerCase();
        const st = stateSel ? stateSel.value : "";
        const filtered = leads.filter((p) => {
          if (st && p.candidate_state !== st) return false;
          if (!q) return true;
          const hay = (
            p.network_id +
            " " +
            p.investigative_question +
            " " +
            (p.resolved_entities.researchers || []).map((r) => r.canonical_name).join(" ") +
            " " +
            (p.resolved_entities.institutions || []).map((i) => i.canonical_name).join(" ")
          ).toLowerCase();
          return hay.includes(q);
        });

        if (tbody) {
          tbody.innerHTML = filtered
            .map((p) => {
              const sm = p.structural_measurements || {};
              const dep = sm.credibility_dependency || {};
              const ml = sm.multilayer_reinforcement || {};
              const integ = sm.integrity_event_propagation || {};
              return `<tr data-pkt-id="${esc(p.network_id)}" class="${p.network_id === selectedId ? "selected" : ""}">
                <td class="mono"><strong>${esc(p.network_id)}</strong></td>
                <td><span class="al-tag ${stateTagClass(p.candidate_state)}">${esc(p.candidate_state)}</span></td>
                <td class="mono">${fmtNum(p.resolved_entities.researchers.length)}</td>
                <td class="mono">${fmtNum(ml.active_layer_count)}/6</td>
                <td class="mono">${fmtPct(dep.external_recognition_ratio)}</td>
                <td class="mono">${fmtNum(integ.noticed_publications || 0)}</td>
                <td class="mono">${fmtDec((p.investigative_prioritization || {}).internal_queue_rank_index, 3)}</td>
              </tr>`;
            })
            .join("") || `<tr><td colspan="7" style="color:var(--ink-3)">No matching investigative lead packets.</td></tr>`;

          tbody.querySelectorAll("tr[data-pkt-id]").forEach((tr) => {
            tr.addEventListener("click", () => {
              selectedId = tr.getAttribute("data-pkt-id");
              window.history.replaceState(null, "", "#" + selectedId);
              renderTable();
            });
          });
        }
        const active = filtered.find((l) => l.network_id === selectedId) || filtered[0] || leads[0];
        if (active) renderDrawer(active);
      }

      if (searchEl) searchEl.addEventListener("input", renderTable);
      if (stateSel) stateSel.addEventListener("change", renderTable);
      renderTable();
    } catch (err) {
      if (drawer) drawer.innerHTML = `<div style="color:var(--danger)">Failed to load lead packets: ${esc(err.message)}</div>`;
    }
  }

  // =========================================================================
  // 4. RESEARCHER PROFILES DIRECTORY + TIMELINE DRAWER
  // =========================================================================
  async function mountResearchers(root) {
    const tbody = root.querySelector("[data-res-tbody]");
    const drawer = root.querySelector("[data-res-drawer]");
    const searchEl = root.querySelector("[data-res-search]");
    const idSel = root.querySelector("[data-res-state]");

    try {
      const doc = await fetchJson("/data/researcher_profiles.json");
      const items = doc.researchers || [];
      let selectedId = items[0] && items[0].researcher_id;

      function renderDrawer(r) {
        if (!drawer || !r) return;
        drawer.innerHTML = `
          <div class="al-inspector-head">
            <span class="al-tag ${stateTagClass(r.identity_state)}">${esc(r.identity_state)} · conf ${fmtDec(r.resolution_confidence, 2)}</span>
            <h3 style="margin-top:8px">${esc(r.canonical_name)}</h3>
            <div class="mono" style="font-size:11.5px;color:var(--ink-3);word-break:break-all">${esc(r.researcher_id)}</div>
            ${r.orcid ? `<div class="mono" style="font-size:12px;margin-top:4px">ORCID: <a href="https://orcid.org/${esc(r.orcid)}" target="_blank" rel="noopener">${esc(r.orcid)}</a></div>` : ""}
          </div>
          <div class="al-metric-grid">
            <div class="al-metric-cell"><span class="k">Works in Subgraph</span><span class="v">${fmtNum(r.works_in_subgraph)}</span></div>
            <div class="al-metric-cell"><span class="k">Primary Field</span><span class="v" style="font-size:12.5px">${esc(r.primary_field || "—")}</span></div>
          </div>
          <div>
            <div class="al-control-label">Documented Affiliation Chronology (${(r.affiliations || []).length})</div>
            <div class="al-stream">
              ${(r.affiliations || [])
                .map(
                  (a) => `<div class="al-stream-card">
                  <div class="al-stream-meta">
                    <span>${esc(a.country_code || "—")} ${a.ror_id ? "· ROR" : ""}</span>
                    <span>${(a.years || []).length ? esc(a.years[0] + "–" + a.years[a.years.length - 1]) : "snapshot"}</span>
                  </div>
                  <strong>${esc(a.canonical_name)}</strong>
                </div>`
                )
                .join("") || `<div style="font-size:13px;color:var(--ink-3)">No institutional affiliations indexed in snapshot.</div>`}
            </div>
          </div>
          <div>
            <div class="al-control-label">Top Coauthors in Active Subgraph</div>
            <div style="display:grid;gap:6px;font-size:12.5px">
              ${(r.top_coauthors || [])
                .map((c) => `<div style="display:flex;justify-content:space-between;padding:5px 8px;background:var(--bg);border:1px solid var(--border);border-radius:3px"><span>${esc(c.name)}</span><span class="mono">${fmtNum(c.shared_works)} works</span></div>`)
                .join("") || `<span style="color:var(--ink-3)">None in sampled subgraph.</span>`}
            </div>
          </div>
          <div>
            <div class="al-control-label">Linked Network Observations</div>
            <div class="al-chip-group">
              ${(r.network_ids || []).map((nid) => `<a class="al-chip active" href="/explorer.html#${esc(nid)}">${esc(nid)} →</a>`).join("")}
            </div>
          </div>
        `;
      }

      function renderTable() {
        const q = (searchEl ? searchEl.value : "").trim().toLowerCase();
        const st = idSel ? idSel.value : "";
        const filtered = items.filter((r) => {
          if (st && r.identity_state !== st) return false;
          if (!q) return true;
          return ((r.canonical_name || "") + " " + (r.orcid || "") + " " + (r.primary_field || "")).toLowerCase().includes(q);
        });
        if (tbody) {
          tbody.innerHTML = filtered
            .map(
              (r) => `<tr data-rid="${esc(r.researcher_id)}" class="${r.researcher_id === selectedId ? "selected" : ""}">
              <td><strong>${esc(r.canonical_name)}</strong></td>
              <td><span class="al-tag ${stateTagClass(r.identity_state)}">${esc(r.identity_state)}</span></td>
              <td class="mono">${esc(r.orcid || "—")}</td>
              <td>${esc(r.primary_field || "—")}</td>
              <td class="mono">${fmtNum(r.works_in_subgraph)}</td>
              <td class="mono">${fmtNum((r.affiliations || []).length)}</td>
            </tr>`
            )
            .join("") || `<tr><td colspan="6" style="color:var(--ink-3)">No matching researcher profiles.</td></tr>`;
          tbody.querySelectorAll("tr[data-rid]").forEach((tr) => {
            tr.addEventListener("click", () => {
              selectedId = tr.getAttribute("data-rid");
              renderTable();
            });
          });
        }
        const active = filtered.find((x) => x.researcher_id === selectedId) || filtered[0];
        if (active) renderDrawer(active);
      }

      if (searchEl) searchEl.addEventListener("input", renderTable);
      if (idSel) idSel.addEventListener("change", renderTable);
      renderTable();
    } catch (err) {
      if (drawer) drawer.innerHTML = `<div style="color:var(--danger)">Failed to load researcher profiles: ${esc(err.message)}</div>`;
    }
  }

  // =========================================================================
  // 5. INSTITUTION PROFILES DIRECTORY + ROR LINEAGE DRAWER
  // =========================================================================
  async function mountInstitutions(root) {
    const tbody = root.querySelector("[data-inst-tbody]");
    const drawer = root.querySelector("[data-inst-drawer]");
    const searchEl = root.querySelector("[data-inst-search]");

    try {
      const doc = await fetchJson("/data/institution_profiles.json");
      const items = doc.institutions || [];
      let selectedId = items[0] && items[0].institution_id;

      function renderDrawer(inst) {
        if (!drawer || !inst) return;
        drawer.innerHTML = `
          <div class="al-inspector-head">
            <span class="al-tag ${inst.ror_id ? "ok" : ""}">${inst.ror_id ? "ROR CONFIRMED" : "OPENALEX / METADATA"}</span>
            <h3 style="margin-top:8px">${esc(inst.canonical_name)}</h3>
            <div class="mono" style="font-size:11.5px;color:var(--ink-3);word-break:break-all">${esc(inst.ror_id || inst.institution_id)}</div>
          </div>
          <div class="al-metric-grid">
            <div class="al-metric-cell"><span class="k">Country / City</span><span class="v" style="font-size:13px">${esc(inst.country_code || "—")}${inst.city ? " · " + esc(inst.city) : ""}</span></div>
            <div class="al-metric-cell"><span class="k">Type</span><span class="v" style="font-size:13px">${esc(inst.inst_type || "—")}</span></div>
            <div class="al-metric-cell"><span class="k">Resolved Researchers</span><span class="v">${fmtNum(inst.resolved_researchers_in_subgraph)}</span></div>
            <div class="al-metric-cell"><span class="k">ROR Lineage Links</span><span class="v">${fmtNum((inst.ror_lineage_relationships || []).length)}</span></div>
          </div>
          <div>
            <div class="al-control-label">ROR Parent / Child / Successor Lineage</div>
            <div class="al-stream">
              ${(inst.ror_lineage_relationships || [])
                .map(
                  (rel) => `<div class="al-stream-card">
                  <div class="al-stream-meta"><span>${esc(rel.relation_type.toUpperCase())}</span><span class="mono">${esc(shortHash(rel.target_id, 24))}</span></div>
                  <strong>${esc(rel.target_name)}</strong>
                </div>`
                )
                .join("") || `<div style="font-size:13px;color:var(--ink-3)">No parent/child/successor links recorded in ROR v2.17 for this institution.</div>`}
            </div>
          </div>
          <div>
            <div class="al-control-label">Linked Network Observations</div>
            <div class="al-chip-group">
              ${(inst.network_ids || []).map((nid) => `<a class="al-chip active" href="/explorer.html#${esc(nid)}">${esc(nid)} →</a>`).join("")}
            </div>
          </div>
        `;
      }

      function renderTable() {
        const q = (searchEl ? searchEl.value : "").trim().toLowerCase();
        const filtered = items.filter((i) => !q || ((i.canonical_name || "") + " " + (i.country_code || "") + " " + (i.ror_id || "")).toLowerCase().includes(q));
        if (tbody) {
          tbody.innerHTML = filtered
            .map(
              (i) => `<tr data-iid="${esc(i.institution_id)}" class="${i.institution_id === selectedId ? "selected" : ""}">
              <td><strong>${esc(i.canonical_name)}</strong></td>
              <td class="mono">${esc(i.country_code || "—")}</td>
              <td>${esc(i.inst_type || "—")}</td>
              <td class="mono">${fmtNum(i.resolved_researchers_in_subgraph)}</td>
              <td class="mono">${fmtNum((i.ror_lineage_relationships || []).length)}</td>
            </tr>`
            )
            .join("") || `<tr><td colspan="5" style="color:var(--ink-3)">No matching institutions.</td></tr>`;
          tbody.querySelectorAll("tr[data-iid]").forEach((tr) => {
            tr.addEventListener("click", () => {
              selectedId = tr.getAttribute("data-iid");
              renderTable();
            });
          });
        }
        const active = filtered.find((x) => x.institution_id === selectedId) || filtered[0];
        if (active) renderDrawer(active);
      }

      if (searchEl) searchEl.addEventListener("input", renderTable);
      renderTable();
    } catch (err) {
      if (drawer) drawer.innerHTML = `<div style="color:var(--danger)">Failed to load institutions: ${esc(err.message)}</div>`;
    }
  }

  // =========================================================================
  // 6. RESEARCH & EMPIRICAL ABLATION PAGE
  // =========================================================================
  async function mountResearch(root) {
    try {
      const [ab, census] = await Promise.all([
        fetchJson("/data/ablation_results.json"),
        fetchJson("/data/corpus_census.json"),
      ]);
      const real = ab.real_corpus_ablation || {};
      const ctrl25 = (((ab.controlled_validation_benchmark || {}).snapshots || {}).as_of_2025 || {}).method_performance || {};
      const ctrl20 = (((ab.controlled_validation_benchmark || {}).snapshots || {}).as_of_2020 || {}).method_performance || {};
      const campG = ab.campaign_G_targeted_apparent_corroboration || {};
      const gAudit = campG.audit || {};

      const tbody = root.querySelector("[data-ablation-tbody]");
      if (tbody) {
        const defs = [
          ["baseline_A_ordinary_bibliometrics", "Baseline A — Ordinary citation counts & volume"],
          ["baseline_B_reciprocal_citation_cartel", "Baseline B — Reciprocal citation / cartel detection"],
          ["baseline_C_citation_plus_coauthorship", "Baseline C — Citation + direct coauthorship"],
          ["experimental_D_longitudinal_multilayer", "Experimental D — Longitudinal multilayer entity graph"],
          ["experimental_E_multilayer_temporal_integrity", "Experimental E — Multilayer + temporal + integrity notices"],
          ["experimental_F_with_targeted_corroboration", "Experimental F — Full stack + targeted OA corroboration audit"],
        ];
        const realHits = real.method_hits || {};
        tbody.innerHTML = defs
          .map(([k, label]) => {
            const c25 = ctrl25[k] || {};
            const c20 = ctrl20[k] || {};
            const isExp = k.startsWith("experimental_");
            return `<tr style="${isExp ? "background:var(--accent-tint)" : ""}">
              <td><strong>${esc(label)}</strong></td>
              <td class="mono">${fmtNum(realHits[k] != null ? realHits[k] : 0)} / ${fmtNum(real.communities_analyzed)}</td>
              <td class="mono">${c20.recall != null ? fmtPct(c20.recall) : "—"}</td>
              <td class="mono">${c25.recall != null ? fmtPct(c25.recall) : "—"}</td>
              <td class="mono">${c25.fp != null ? fmtNum(c25.fp) : (c25.false_positives != null ? fmtNum(c25.false_positives) : "—")}</td>
              <td class="mono">${c25.f1 != null ? fmtDec(c25.f1, 2) : "—"}</td>
            </tr>`;
          })
          .join("");
      }

      const uniqueBox = root.querySelector("[data-ablation-unique]");
      if (uniqueBox) {
        uniqueBox.innerHTML = `
          <div class="al-metric-cell"><span class="k">Real Communities Analyzed</span><span class="v">${fmtNum(real.communities_analyzed)}</span></div>
          <div class="al-metric-cell"><span class="k">Unique to Exp. D (Invisible to A/B)</span><span class="v">${fmtNum((real.unique_multilayer_D_invisible_to_AB || []).length)}</span></div>
          <div class="al-metric-cell"><span class="k">Unique to Exp. E (Invisible to A–C)</span><span class="v">${fmtNum((real.unique_experimental_E_invisible_to_ABC || []).length)}</span></div>
          <div class="al-metric-cell"><span class="k">Historical Snapshots Built</span><span class="v">${fmtNum((census.historical_subgraph_snapshots || []).length)}</span></div>
        `;
      }

      const cgBox = root.querySelector("[data-campaign-g-box]");
      if (cgBox) {
        const origins = (gAudit.shared_accessions || [])
          .map((item) => `<span class="al-tag ok">${esc(item.accession)}: ${fmtNum(item.article_count)} OA articles (${esc((item.articles || []).slice(0, 4).join(", "))}…)</span>`)
          .join(" ");
        const secShare = gAudit.articles_inspected ? (gAudit.secondary_analysis_article_count || 0) / gAudit.articles_inspected : 0;
        cgBox.innerHTML = `
          <div class="al-metric-grid-4" style="margin-bottom:14px">
            <div class="al-metric-cell"><span class="k">OA Full Texts Audited</span><span class="v">${fmtNum(gAudit.articles_inspected)}</span></div>
            <div class="al-metric-cell"><span class="k">Effective Origin Diversity</span><span class="v">${fmtDec(gAudit.effective_evidence_origin_diversity, 2)}</span></div>
            <div class="al-metric-cell"><span class="k">Apparent / Effective Ratio</span><span class="v">${fmtDec(gAudit.apparent_to_effective_origin_ratio, 1)}×</span></div>
            <div class="al-metric-cell"><span class="k">Secondary Analysis Share</span><span class="v">${fmtPct(secShare)}</span></div>
          </div>
          <p style="font-size:13.5px;color:var(--ink-2)"><strong>Live NCBI PMC OA Query:</strong> <code>${esc(campG.query || "")}</code></p>
          <div class="al-chip-group" style="margin-top:8px">${origins || "<span class='al-tag'>No shared cohort accessions detected</span>"}</div>
        `;
      }
    } catch (err) {
      const box = root.querySelector("[data-ablation-unique]");
      if (box) box.innerHTML = `<div style="color:var(--danger)">Failed to load ablation results: ${esc(err.message)}</div>`;
    }
  }

  // =========================================================================
  // 7. DATA & REPRODUCIBILITY + ONE-CLICK WEBCRYPTO LEDGER VERIFICATION
  // =========================================================================
  async function mountData(root) {
    const tbody = root.querySelector("[data-manifest-tbody]");
    const verifyBtn = root.querySelector("[data-verify-aletheia-ledger]");
    const verifyOut = root.querySelector("[data-verify-aletheia-result]");

    try {
      const man = await fetchJson("/data/public_data_manifest.json");
      if (tbody) {
        tbody.innerHTML = (man.files || [])
          .map(
            (f) => `<tr>
            <td class="mono"><a href="/${esc(f.file)}" download><strong>${esc(f.file)}</strong></a></td>
            <td class="mono">${(Number(f.bytes || 0) / 1024).toFixed(1)} KB</td>
            <td class="mono" style="font-size:11.5px">${esc(shortHash(f.sha256, 20))}</td>
            <td style="font-size:12.5px">${esc(f.license)}</td>
          </tr>`
          )
          .join("");
      }

      if (verifyBtn && verifyOut) {
        verifyBtn.addEventListener("click", async () => {
          verifyBtn.disabled = true;
          verifyBtn.textContent = "Verifying via WebCrypto…";
          try {
            const [expDoc, pemText] = await Promise.all([
              fetchJson("/data/aletheia-ledger-export.json"),
              fetch("/data/aletheia_public_key.pem").then((r) => r.text()),
            ]);
            if (!window.EstCheckVerifier || !window.EstCheckVerifier.verifyFullExport) {
              throw new Error("EstCheckVerifier module not loaded");
            }
            const res = await window.EstCheckVerifier.verifyFullExport(
              expDoc,
              pemText,
              Math.max(0, (expDoc.observations || []).length - 1),
              null
            );
            verifyOut.innerHTML = `<div class="ec-callout ${res.ok ? "" : "danger"}" style="margin-top:12px">
              <strong>${res.ok ? "VERIFIED OFFLINE IN BROWSER (WEBCRYPTO ED25519 + SHA-256)" : "VERIFICATION FAILED"}</strong>
              <div class="mono" style="font-size:12px;margin-top:4px">
                ${fmtNum(res.records_authenticated)}/${fmtNum(res.record_count)} ledger commitments authenticated · key_id ${esc(res.key_id)} · ledger_id ${esc(shortHash(res.ledger_id, 20))}
              </div>
            </div>`;
          } catch (err) {
            verifyOut.innerHTML = `<div class="ec-callout danger" style="margin-top:12px">Verification error: ${esc(err.message)}</div>`;
          } finally {
            verifyBtn.disabled = false;
            verifyBtn.textContent = "Verify Aletheia Ledger in Browser (WebCrypto)";
          }
        });
      }
    } catch (err) {
      if (tbody) tbody.innerHTML = `<tr><td colspan="4" style="color:var(--danger)">Failed to load manifest: ${esc(err.message)}</td></tr>`;
    }
  }

  // =========================================================================
  // 8. PUBLIC CORRECTIONS REGISTER + SUBMISSION TEMPLATE BUILDER
  // =========================================================================
  async function mountCorrections(root) {
    const stream = root.querySelector("[data-corr-stream]");
    const form = root.querySelector("[data-corr-form]");
    const preview = root.querySelector("[data-corr-preview]");

    try {
      const doc = await fetchJson("/data/corrections.json");
      const list = doc.corrections || [];
      if (stream) {
        stream.innerHTML = list
          .map(
            (c) => `<div class="al-stream-card">
            <div class="al-stream-meta">
              <span><span class="al-tag ${stateTagClass(c.status)}">${esc(c.status)}</span> <span class="al-tag">${esc(c.correction_type)}</span></span>
              <span class="mono">${esc(c.created_at || "")} · ID ${esc(c.correction_id)}</span>
            </div>
            <div style="font-size:14px;color:var(--ink);margin-bottom:8px"><strong>Target (${esc(c.target_type)}):</strong> <code>${esc(c.target_id)}</code></div>
            <p style="font-size:13.5px;color:var(--ink-2);margin:0 0 10px">${esc(c.summary)}</p>
            <div class="mono" style="font-size:11.5px;color:var(--ink-3);word-break:break-all">
              EstCheck Ledger Record Hash: <code>${esc(c.estcheck_record_hash || "pending")}</code>
              ${c.evidence_url ? ` · <a href="${esc(c.evidence_url)}" target="_blank" rel="noopener">Source evidence →</a>` : ""}
            </div>
          </div>`
          )
          .join("") || `<div class="al-stream-card">No corrections logged yet.</div>`;
      }

      if (form && preview) {
        const updateTemplate = () => {
          const fd = new FormData(form);
          const payload = {
            format: "estcheck.aletheia.correction-submission.v1",
            target_type: fd.get("target_type") || "researcher",
            target_id: fd.get("target_id") || "",
            correction_type: fd.get("correction_type") || "identity_split",
            summary: fd.get("summary") || "",
            evidence_url: fd.get("evidence_url") || "",
          };
          preview.textContent = JSON.stringify(payload, null, 2);
        };
        form.addEventListener("input", updateTemplate);
        form.addEventListener("submit", (e) => {
          e.preventDefault();
          updateTemplate();
          downloadJson("estcheck-aletheia-correction-submission.json", JSON.parse(preview.textContent));
        });
        updateTemplate();
      }
    } catch (err) {
      if (stream) stream.innerHTML = `<div style="color:var(--danger)">Failed to load corrections register: ${esc(err.message)}</div>`;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const home = document.querySelector("[data-aletheia-home]");
    if (home) mountHome(home);
    const exp = document.querySelector("[data-aletheia-explorer]");
    if (exp) mountExplorer(exp);
    const inv = document.querySelector("[data-aletheia-investigations]");
    if (inv) mountInvestigations(inv);
    const res = document.querySelector("[data-aletheia-researchers]");
    if (res) mountResearchers(res);
    const inst = document.querySelector("[data-aletheia-institutions]");
    if (inst) mountInstitutions(inst);
    const rsch = document.querySelector("[data-aletheia-research]");
    if (rsch) mountResearch(rsch);
    const data = document.querySelector("[data-aletheia-data]");
    if (data) mountData(data);
    const corr = document.querySelector("[data-aletheia-corrections]");
    if (corr) mountCorrections(corr);
  });
})();
