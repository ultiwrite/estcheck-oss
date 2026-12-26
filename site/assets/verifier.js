// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck Real Browser Cryptographic Verifier (WebCrypto SHA-256 + Ed25519 + RFC 6962 Merkle)
// Matches verify_export.py and estcheck/merkle.py byte-for-byte. Zero network uploads.

(function () {
  "use strict";

  const UNHASHED_FIELDS = new Set(["record_hash", "signature", "key_id", "signature_scheme"]);
  const GENESIS_PREV = "0".repeat(64);
  const enc = new TextEncoder();

  function pyNumberString(val) {
    if (!Number.isFinite(val)) return "null";
    if (val === 0) return Object.is(val, -0) ? "-0.0" : "0";
    const abs = Math.abs(val);
    if (abs < 1e-4 || abs >= 1e16) {
      return val.toExponential().replace(/e([+-])(\d)$/, "e$10$2");
    }
    return String(val);
  }

  // Canonical JSON matching Python: json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
  function canonicalJson(val) {
    if (val === null) return "null";
    const t = typeof val;
    if (t === "boolean") return val ? "true" : "false";
    if (t === "number") return pyNumberString(val);
    if (t === "string") return JSON.stringify(val);
    if (Array.isArray(val)) {
      return "[" + val.map((item) => canonicalJson(item)).join(",") + "]";
    }
    if (t === "object") {
      const keys = Object.keys(val).sort();
      return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(val[k])).join(",") + "}";
    }
    return "null";
  }

  function bytesToHex(buf) {
    const u8 = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
    let out = "";
    for (let i = 0; i < u8.length; i++) {
      out += u8[i].toString(16).padStart(2, "0");
    }
    return out;
  }

  function hexToBytes(hex) {
    if (!hex || typeof hex !== "string" || hex.length % 2 !== 0 || !/^[0-9a-fA-F]+$/.test(hex)) {
      return null;
    }
    const out = new Uint8Array(hex.length / 2);
    for (let i = 0; i < out.length; i++) {
      out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
    }
    return out;
  }

  function concatBytes(parts) {
    let total = 0;
    for (const p of parts) total += p.length;
    const out = new Uint8Array(total);
    let offset = 0;
    for (const p of parts) {
      out.set(p, offset);
      offset += p.length;
    }
    return out;
  }

  async function sha256Bytes(data) {
    const u8 = typeof data === "string" ? enc.encode(data) : data;
    const digest = await crypto.subtle.digest("SHA-256", u8);
    return new Uint8Array(digest);
  }

  async function sha256Hex(data) {
    return bytesToHex(await sha256Bytes(data));
  }

  function normalizePem(pem) {
    const clean = pem.replace(/\r\n/g, "\n").trim();
    return clean + "\n";
  }

  function pemToSpkiBytes(pem) {
    const b64 = pem
      .replace(/-----BEGIN PUBLIC KEY-----/g, "")
      .replace(/-----END PUBLIC KEY-----/g, "")
      .replace(/\s+/g, "");
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  async function importEd25519PublicKey(pemText) {
    const normalized = normalizePem(pemText);
    const keyId = (await sha256Hex(normalized)).slice(0, 16);
    const spki = pemToSpkiBytes(normalized);
    const key = await crypto.subtle.importKey("spki", spki, { name: "Ed25519" }, false, ["verify"]);
    return { key, keyId, pem: normalized };
  }

  async function signingDigestHex(artifact, version, digestHex) {
    if (Number(version) === 1) return digestHex;
    return sha256Hex(`estcheck:${artifact}:v${version}:${digestHex}`);
  }

  async function verifyEd25519(cryptoKey, artifact, digestHex, sigHex, version) {
    if (!cryptoKey || !sigHex || !digestHex) return false;
    try {
      const sdHex = await signingDigestHex(artifact, version, digestHex);
      const sdBytes = hexToBytes(sdHex);
      const sigBytes = hexToBytes(sigHex);
      if (!sdBytes || !sigBytes) return false;
      return await crypto.subtle.verify("Ed25519", cryptoKey, sigBytes, sdBytes);
    } catch (_) {
      return false;
    }
  }

  // RFC 6962 Merkle Tree (matches estcheck/merkle.py)
  async function merkleHashLeaf(leafStr) {
    return sha256Bytes(concatBytes([new Uint8Array([0x00]), enc.encode(leafStr)]));
  }

  async function merkleHashChildren(left, right) {
    return sha256Bytes(concatBytes([new Uint8Array([0x01]), left, right]));
  }

  function largestPow2LessThan(n) {
    if (n <= 1) return 0;
    let k = 1;
    while ((k << 1) < n) k <<= 1;
    return k;
  }

  async function mth(leafHashes) {
    const n = leafHashes.length;
    if (n === 0) return sha256Bytes("");
    if (n === 1) return leafHashes[0];
    const k = largestPow2LessThan(n);
    const left = await mth(leafHashes.slice(0, k));
    const right = await mth(leafHashes.slice(k));
    return merkleHashChildren(left, right);
  }

  async function buildAuditPath(index, leafHashes) {
    const n = leafHashes.length;
    if (n <= 1) return [];
    const k = largestPow2LessThan(n);
    if (index < k) {
      const sub = await buildAuditPath(index, leafHashes.slice(0, k));
      const sibling = await mth(leafHashes.slice(k));
      return sub.concat([sibling]);
    }
    const sub = await buildAuditPath(index - k, leafHashes.slice(k));
    const sibling = await mth(leafHashes.slice(0, k));
    return sub.concat([sibling]);
  }

  async function verifyMerkleInclusion(leafValue, leafIndex, treeSize, auditPathHex, expectedRootHex) {
    if (treeSize <= 0 || leafIndex < 0 || leafIndex >= treeSize) {
      return { ok: false, reason: "Invalid leaf_index or tree_size", computed_root: null, leaf_hash: null };
    }
    const pathBytes = [];
    for (const h of auditPathHex) {
      const b = hexToBytes(h);
      if (!b || b.length !== 32) {
        return { ok: false, reason: "Invalid 32-byte digest in audit_path", computed_root: null, leaf_hash: null };
      }
      pathBytes.push(b);
    }
    let fn = leafIndex;
    let sn = treeSize - 1;
    let r = await merkleHashLeaf(leafValue);
    const leafHashHex = bytesToHex(r);
    for (const p of pathBytes) {
      if (sn === 0) {
        return { ok: false, reason: "Unexpected trailing hashes in audit_path", computed_root: null, leaf_hash: leafHashHex };
      }
      if ((fn & 1) === 1 || fn === sn) {
        r = await merkleHashChildren(p, r);
        while (fn !== 0 && (fn & 1) === 0) {
          fn >>= 1;
          sn >>= 1;
        }
      } else {
        r = await merkleHashChildren(r, p);
      }
      fn >>= 1;
      sn >>= 1;
    }
    if (sn !== 0) {
      return { ok: false, reason: "Audit path is incomplete", computed_root: null, leaf_hash: leafHashHex };
    }
    const computed = bytesToHex(r);
    const ok = computed === expectedRootHex.toLowerCase();
    return {
      ok,
      leaf_hash: leafHashHex,
      computed_root: computed,
      expected_root: expectedRootHex.toLowerCase(),
      reason: ok ? null : "Computed RFC 6962 Merkle root diverges from committed root"
    };
  }

  function recordBody(row) {
    const body = {};
    for (const [k, v] of Object.entries(row)) {
      if (!UNHASHED_FIELDS.has(k)) body[k] = v;
    }
    if (typeof body.payload === "string") {
      body.payload = JSON.parse(body.payload);
    }
    if (typeof body.negative_evidence === "string" && body.negative_evidence) {
      body.negative_evidence = JSON.parse(body.negative_evidence);
    }
    return body;
  }

  async function verifyFullExport(exportObj, pemText, selectedIndex, baselineMerkle) {
    const problems = [];
    const observations = Array.isArray(exportObj.observations) ? exportObj.observations : [];
    if (!observations.length) {
      return { ok: false, status: "invalid_input", problems: ["Export contains no observations"] };
    }

    const keyInfo = await importEd25519PublicKey(pemText);
    const keys = { [keyInfo.keyId]: keyInfo.key };

    let prev = GENESIS_PREV;
    let authenticated = 0;
    const positions = {};
    const recordResults = [];

    for (let i = 0; i < observations.length; i++) {
      const row = observations[i];
      let body = null;
      let canonical = null;
      let computedHash = null;
      let parseErr = null;
      try {
        body = recordBody(row);
        canonical = canonicalJson(body);
        computedHash = await sha256Hex(String(body.prev_hash || "") + canonical);
      } catch (err) {
        parseErr = err.message || String(err);
      }

      const prevOk = row.prev_hash === prev;
      const hashOk = !parseErr && row.record_hash === computedHash;
      if (parseErr) {
        problems.push(`Record #${i + 1}: JSON parse failure (${parseErr})`);
      } else if (!prevOk) {
        problems.push(`Record #${i + 1}: prev_hash chain linkage broken`);
      } else if (!hashOk) {
        problems.push(`Record #${i + 1}: recomputed SHA-256 record_hash disagrees with stored digest`);
      }

      const key = keys[row.key_id || ""] || null;
      const sigOnStoredOk = await verifyEd25519(
        key,
        "observation",
        row.record_hash,
        row.signature,
        row.signature_scheme || 1
      );
      const sigOnComputedOk = computedHash
        ? await verifyEd25519(key, "observation", computedHash, row.signature, row.signature_scheme || 1)
        : false;
      const sigOk = hashOk && sigOnStoredOk && sigOnComputedOk;
      if (!sigOk) {
        if (!hashOk) {
          problems.push(`Record #${i + 1}: Ed25519 signature invalid over modified record body`);
        } else {
          problems.push(`Record #${i + 1}: Ed25519 signature failed verification under pinned key ${keyInfo.keyId}`);
        }
      } else {
        authenticated += 1;
      }

      prev = row.record_hash;
      positions[row.record_hash] = i + 1;
      recordResults.push({
        index: i,
        position: i + 1,
        row,
        canonical,
        computed_hash: computedHash,
        stored_hash: row.record_hash,
        prev_ok: prevOk,
        hash_ok: hashOk,
        sig_on_stored_ok: sigOnStoredOk,
        sig_on_computed_ok: sigOnComputedOk,
        sig_ok: sigOk,
        parse_error: parseErr
      });
    }

    const genesis = observations[0].record_hash;
    const computedLedgerId = await sha256Hex("estcheck:ledger:v1:" + genesis);
    const ledgerIdOk = exportObj.ledger_id === null || exportObj.ledger_id === undefined || exportObj.ledger_id === computedLedgerId;
    if (!ledgerIdOk) {
      problems.push("Export ledger_id disagrees with genesis record hash");
    }

    // Verify anchor commitments
    const anchors = Array.isArray(exportObj.anchors) ? exportObj.anchors : [];
    const anchorResults = [];
    for (const anchor of anchors) {
      const version = Number(anchor.format_version || 1);
      const statement = anchor.statement;
      let digest = anchor.head_hash;
      let claimsMatch = true;
      let claims = null;
      if (version >= 2 && statement) {
        digest = await sha256Hex(statement);
        try {
          claims = JSON.parse(statement);
          const expectedFields = {
            chain_head: anchor.chain_head,
            head_hash: anchor.head_hash,
            anchored_at: anchor.anchored_at,
            ledger_id: computedLedgerId
          };
          for (const [f, expVal] of Object.entries(expectedFields)) {
            if (String(claims[f]) !== String(expVal)) {
              claimsMatch = false;
              problems.push(`Anchor field '${f}' disagrees with signed statement`);
            }
          }
        } catch (err) {
          claimsMatch = false;
          problems.push(`Anchor statement JSON invalid: ${err.message}`);
        }
      }
      const key = keys[anchor.key_id || ""] || null;
      const sigValid = await verifyEd25519(key, "anchor", digest, anchor.signature, version);
      if (!sigValid) {
        problems.push("Anchor Ed25519 signature failed verification");
      }
      const headHash = claims ? claims.head_hash : anchor.head_hash;
      const headPresent = Object.prototype.hasOwnProperty.call(positions, headHash);
      const maxAnchoredHead = Math.max(...anchors.map((x) => Number(x.chain_head || 0)));
      const isLatestAnchor = Number(anchor.chain_head) === maxAnchoredHead;
      const headPosOk = headPresent && positions[headHash] === Number(anchor.chain_head);
      const headMatchesLength = isLatestAnchor
        ? Number(anchor.chain_head) === observations.length && observations[observations.length - 1].record_hash === headHash
        : headPosOk;
      if (!headPresent) {
        problems.push(`Anchored head ${headHash.slice(0, 12)}… missing from export (ledger truncation detected)`);
      } else if (!headPosOk) {
        problems.push(`Anchored chain_head (${anchor.chain_head}) disagrees with record position (${positions[headHash]})`);
      } else if (isLatestAnchor && !headMatchesLength) {
        problems.push(`Latest anchored chain_head (${anchor.chain_head}) disagrees with exported observation count (${observations.length})`);
      }
      anchorResults.push({
        id: anchor.id,
        anchored_at: anchor.anchored_at,
        chain_head: anchor.chain_head,
        head_hash: headHash,
        key_id: anchor.key_id,
        format_version: version,
        claims_match: claimsMatch,
        signature_valid: sigValid,
        head_present: headPresent,
        head_matches_length: headMatchesLength,
        ok: claimsMatch && sigValid && headPresent && headPosOk && headMatchesLength
      });
    }

    // RFC 6962 Merkle proof verification for selected observation
    const idx = Math.min(Math.max(0, selectedIndex), observations.length - 1);
    const selRec = recordResults[idx];
    let merkleResult = null;
    if (baselineMerkle && baselineMerkle.roots && baselineMerkle.paths[idx]) {
      const leafForProof = selRec.computed_hash || "PARSE_ERROR";
      const auditPath = baselineMerkle.paths[idx];
      merkleResult = await verifyMerkleInclusion(
        leafForProof,
        idx,
        baselineMerkle.tree_size,
        auditPath,
        baselineMerkle.root
      );
      merkleResult.audit_path = auditPath;
      merkleResult.tree_size = baselineMerkle.tree_size;
      merkleResult.leaf_index = idx;
      if (observations.length !== baselineMerkle.tree_size) {
        merkleResult.ok = false;
        merkleResult.reason = `Exported record count (${observations.length}) disagrees with committed Merkle tree_size (${baselineMerkle.tree_size})`;
      }
      if (!merkleResult.ok) {
        problems.push(`RFC 6962 Merkle inclusion proof failed: ${merkleResult.reason}`);
      }
    } else {
      // Compute fresh tree over uploaded export's recomputed hashes
      const leaves = recordResults.map((r) => r.computed_hash || r.stored_hash || "");
      const leafHashes = [];
      for (const lv of leaves) leafHashes.push(await merkleHashLeaf(lv));
      const rootHex = bytesToHex(await mth(leafHashes));
      const auditPath = (await buildAuditPath(idx, leafHashes)).map((b) => bytesToHex(b));
      merkleResult = await verifyMerkleInclusion(leaves[idx], idx, leaves.length, auditPath, rootHex);
      merkleResult.audit_path = auditPath;
      merkleResult.tree_size = leaves.length;
      merkleResult.leaf_index = idx;
    }

    const ok =
      problems.length === 0 &&
      authenticated === observations.length &&
      ledgerIdOk &&
      anchorResults.every((a) => a.ok) &&
      (!merkleResult || merkleResult.ok);

    return {
      ok,
      status: ok ? "VERIFIED" : "VERIFICATION_FAILED",
      key_id: keyInfo.keyId,
      ledger_id: computedLedgerId,
      record_count: observations.length,
      records_authenticated: authenticated,
      selected: selRec,
      records: recordResults,
      anchors: anchorResults,
      merkle: merkleResult,
      problems
    };
  }

  async function precomputeBaselineMerkle(exportObj) {
    const leaves = exportObj.observations.map((o) => o.record_hash);
    const leafHashes = [];
    for (const lv of leaves) leafHashes.push(await merkleHashLeaf(lv));
    const root = bytesToHex(await mth(leafHashes));
    const paths = [];
    for (let i = 0; i < leaves.length; i++) {
      const p = await buildAuditPath(i, leafHashes);
      paths.push(p.map((b) => bytesToHex(b)));
    }
    return { tree_size: leaves.length, root, paths, roots: true };
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function shortHash(h, n) {
    if (!h) return "—";
    const s = String(h);
    return s.length > (n || 32) ? s.slice(0, n || 32) + "…" : s;
  }

  async function mountVerifier(rootEl) {
    const sampleUrl = rootEl.getAttribute("data-sample-export") || "/assets/sample-ledger.json";
    const keyUrl = rootEl.getAttribute("data-sample-key") || "/assets/collector_public_key.pem";
    const proofUrl = rootEl.getAttribute("data-sample-proof") || "/assets/merkle-inclusion-proof.json";

    const state = {
      originalExport: null,
      workingExport: null,
      pemText: "",
      referenceProof: null,
      baselineMerkle: null,
      selectedIndex: 7,
      tamperNote: null,
      lastResult: null
    };

    const elVerdict = rootEl.querySelector("[data-verdict]");
    const elSelect = rootEl.querySelector("[data-record-select]");
    const elEditor = rootEl.querySelector("[data-payload-editor]");
    const elEditBadge = rootEl.querySelector("[data-edit-badge]");
    const elKv = rootEl.querySelector("[data-kv]");
    const elChecks = rootEl.querySelector("[data-checks]");
    const elMerkle = rootEl.querySelector("[data-merkle-box]");
    const elProblems = rootEl.querySelector("[data-problems]");

    async function render() {
      const res = await verifyFullExport(
        state.workingExport,
        state.pemText,
        state.selectedIndex,
        state.baselineMerkle
      );
      state.lastResult = res;
      rootEl.dataset.verifyStatus = res.ok ? "verified" : "failed";

      // Verdict banner
      elVerdict.className = "ec-verdict-banner " + (res.ok ? "verified" : "tampered");
      elVerdict.textContent = res.ok
        ? `VERIFIED · ${res.records_authenticated}/${res.record_count} RECORDS · MERKLE + ED25519 VALID`
        : `TAMPER DETECTED · ${res.problems.length} CRYPTOGRAPHIC FAILURE${res.problems.length === 1 ? "" : "S"}`;

      const sel = res.selected;
      const anchor = res.anchors[0];
      const mk = res.merkle;

      // Key-value metadata table
      const kvRows = [
        ["Ledger Position", `#${sel.position} of ${res.record_count} (leaf_index ${sel.index}) · domain ${sel.row.domain} · source ${sel.row.source}`, ""],
        ["Observed At", sel.row.observed_at, sel.hash_ok ? "" : "mismatch"],
        ["Stored Record Hash", sel.stored_hash, ""],
        ["Recomputed SHA-256", sel.computed_hash || `PARSE ERROR: ${sel.parse_error}`, sel.hash_ok ? "match" : "mismatch"],
        ["Chain prev_hash", sel.row.prev_hash, sel.prev_ok ? "" : "mismatch"],
        ["Ed25519 Key ID", `${sel.row.key_id} (pinned: ${res.key_id}, scheme v${sel.row.signature_scheme})`, sel.sig_ok ? "match" : "mismatch"],
        ["Ed25519 Signature", sel.row.signature, sel.sig_ok ? "" : "mismatch"],
        ["Anchor Commitment", anchor ? `head #${anchor.chain_head} · ${anchor.anchored_at} · ${shortHash(anchor.head_hash, 24)}` : "None", anchor && anchor.ok ? "match" : "mismatch"],
        ["RFC 6962 Root", mk ? mk.expected_root : "—", mk && mk.ok ? "match" : "mismatch"]
      ];
      elKv.innerHTML = kvRows
        .map(([k, v, cls]) => `<div class="ec-kv-row"><dt>${esc(k)}</dt><dd class="${cls}">${esc(v)}</dd></div>`)
        .join("");

      // Cryptographic check cards
      const checks = [
        {
          name: "1. Canonical JSON & SHA-256 Record Digest",
          ok: sel.hash_ok && res.records.every((r) => r.hash_ok),
          detail: sel.hash_ok
            ? `SHA-256(prev_hash || canonical_json) === ${sel.computed_hash}`
            : sel.parse_error
              ? `Invalid JSON payload: ${sel.parse_error}`
              : `Expected ${sel.stored_hash} — recomputed ${sel.computed_hash}`
        },
        {
          name: "2. Append-Only Hash Chain Linkage",
          ok: res.records.every((r) => r.prev_ok && r.hash_ok),
          detail: res.records.every((r) => r.prev_ok && r.hash_ok)
            ? `Unbroken SHA-256 chain from genesis (0000…0000) through head #${res.record_count}`
            : `Hash linkage broken across exported records (tampering or missing record)`
        },
        {
          name: "3. WebCrypto Ed25519 v2 Signature (Out-of-Band Key)",
          ok: res.records_authenticated === res.record_count && sel.sig_ok,
          detail: sel.sig_ok
            ? `crypto.subtle.verify("Ed25519") passed for ${res.records_authenticated}/${res.record_count} records under pinned key ${res.key_id}`
            : `Ed25519 verification FAILED for record #${sel.position} (${res.records_authenticated}/${res.record_count} authenticated). Forging a valid signature requires the collector's private key.`
        },
        {
          name: "4. Signed Anchor Commitment & Anti-Truncation",
          ok: anchor ? anchor.ok : false,
          detail: anchor && anchor.ok
            ? `Anchor v${anchor.format_version} signature verified; chain_head=${anchor.chain_head} present in export at ledger_id ${shortHash(res.ledger_id, 18)}`
            : `Anchor verification FAILED: ${!anchor ? "missing anchor" : !anchor.head_present ? "anchored head missing (truncation)" : !anchor.head_matches_length ? "record count disagrees with anchored chain_head" : "anchor signature invalid"}`
        },
        {
          name: "5. RFC 6962 Merkle Inclusion Proof",
          ok: mk ? mk.ok : false,
          detail: mk && mk.ok
            ? `Leaf SHA-256(0x00 || record_hash) + ${mk.audit_path.length}-step audit path reproduces committed root ${shortHash(mk.expected_root, 24)}`
            : `Merkle proof FAILED: computed root ${shortHash(mk && mk.computed_root, 24)} !== committed root ${shortHash(mk && mk.expected_root, 24)}`
        }
      ];

      elChecks.innerHTML = checks
        .map(
          (c) =>
            `<li class="ec-check-item ${c.ok ? "pass" : "fail"}">` +
            `<div class="ec-check-head"><span>${esc(c.name)}</span><span class="ec-check-status ${c.ok ? "pass" : "fail"}">${c.ok ? "PASS" : "FAIL"}</span></div>` +
            `<div class="ec-check-detail">${esc(c.detail)}</div>` +
            `</li>`
        )
        .join("");

      // Merkle path details
      if (mk) {
        const pathLines = mk.audit_path
          .map((h, i) => `<div class="ec-merkle-step">sibling[${i}]: ${esc(h)}</div>`)
          .join("");
        elMerkle.innerHTML =
          `<strong>RFC 6962 Audit Path (leaf_index=${mk.leaf_index}, tree_size=${mk.tree_size})</strong>` +
          `<div class="ec-merkle-step">leaf_hash (0x00): ${esc(mk.leaf_hash || "—")}</div>` +
          pathLines +
          `<div class="ec-merkle-step">computed_root: <span style="color:${mk.ok ? "var(--console-pass)" : "var(--console-fail)"}">${esc(mk.computed_root || "—")}</span></div>` +
          `<div class="ec-merkle-step">committed_root: ${esc(mk.expected_root || "—")}</div>`;
      }

      // Tamper indicator on editor
      const origObs = state.originalExport.observations[state.selectedIndex];
      const curObs = state.workingExport.observations[state.selectedIndex];
      const isModified =
        !origObs ||
        !curObs ||
        state.workingExport.observations.length !== state.originalExport.observations.length ||
        JSON.stringify(curObs) !== JSON.stringify(origObs);
      elEditor.classList.toggle("modified", isModified);
      if (elEditBadge) {
        elEditBadge.textContent = isModified
          ? (state.tamperNote || "MODIFIED IN BROWSER")
          : "AUTHENTIC SYNTHETIC RECORD";
        elEditBadge.style.color = isModified ? "var(--console-fail)" : "var(--console-pass)";
      }

      if (elProblems) {
        if (res.problems.length) {
          elProblems.style.display = "block";
          elProblems.innerHTML =
            `<strong>Verification Failures (${res.problems.length}):</strong> ` +
            res.problems.map((p) => esc(p)).join(" · ");
        } else {
          elProblems.style.display = "none";
          elProblems.textContent = "";
        }
      }
    }

    function syncEditorFromSelected() {
      const obs = state.workingExport.observations[state.selectedIndex];
      if (!obs) return;
      try {
        const parsed = typeof obs.payload === "string" ? JSON.parse(obs.payload) : obs.payload;
        elEditor.value = JSON.stringify(parsed, null, 2);
      } catch (_) {
        elEditor.value = String(obs.payload);
      }
    }

    function populateSelector() {
      elSelect.innerHTML = state.workingExport.observations
        .map(
          (obs, idx) =>
            `<option value="${idx}" ${idx === state.selectedIndex ? "selected" : ""}>` +
            `#${idx + 1} · ${esc(obs.domain)} (${esc(obs.source)}) · ${esc(obs.observed_at)}` +
            `</option>`
        )
        .join("");
    }

    function resetArtifact() {
      state.workingExport = JSON.parse(JSON.stringify(state.originalExport));
      state.selectedIndex = Math.min(7, state.workingExport.observations.length - 1);
      state.tamperNote = null;
      populateSelector();
      syncEditorFromSelected();
      render();
    }

    // Bind interactive controls
    elSelect.addEventListener("change", () => {
      state.selectedIndex = Number(elSelect.value);
      syncEditorFromSelected();
      render();
    });

    elEditor.addEventListener("input", () => {
      const obs = state.workingExport.observations[state.selectedIndex];
      if (!obs) return;
      obs.payload = elEditor.value;
      state.tamperNote = "PAYLOAD EDITED BY USER";
      render();
    });

    rootEl.querySelectorAll("[data-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const action = btn.getAttribute("data-action");
        if (action === "reset") {
          resetArtifact();
          return;
        }
        // Reset cleanly before applying preset so each attack is unambiguous
        state.workingExport = JSON.parse(JSON.stringify(state.originalExport));
        if (state.selectedIndex >= state.workingExport.observations.length) {
          state.selectedIndex = state.workingExport.observations.length - 1;
        }
        const obs = state.workingExport.observations[state.selectedIndex];

        if (action === "tamper-payload") {
          const parsed = JSON.parse(obs.payload);
          if (typeof parsed.proposition_count === "number") {
            parsed.proposition_count = parsed.proposition_count + 1;
          } else if (parsed.events && parsed.events.registration) {
            parsed.events.registration = "2010-01-01T00:00:00Z";
          } else {
            parsed.tampered_clause = "retroactive_edit";
          }
          obs.payload = JSON.stringify(parsed);
          state.tamperNote = "ATTACK: SILENT PAYLOAD MUTATION";
        } else if (action === "tamper-backdate") {
          obs.observed_at = "2024-01-01T00:00:00Z";
          state.tamperNote = "ATTACK: BACKDATED OBSERVATION TIMESTAMP";
        } else if (action === "tamper-rehash") {
          const parsed = JSON.parse(obs.payload);
          parsed.tampered_by_operator = true;
          obs.payload = JSON.stringify(parsed);
          // Attacker recomputes SHA-256 chain hash without holding the Ed25519 private key
          const body = recordBody(obs);
          obs.record_hash = await sha256Hex(body.prev_hash + canonicalJson(body));
          state.tamperNote = "ATTACK: RECOMPUTED SHA-256 WITHOUT PRIVATE KEY";
        } else if (action === "tamper-truncate") {
          state.workingExport.observations = state.workingExport.observations.slice(0, -1);
          state.selectedIndex = state.workingExport.observations.length - 1;
          state.tamperNote = "ATTACK: TRUNCATED HEAD RECORD (ROLLBACK)";
        }

        populateSelector();
        syncEditorFromSelected();
        await render();
      });
    });

    // Optional local file verification (only mounted on /verify.html where inputs exist)
    const localBtn = document.querySelector("[data-verify-local-btn]");
    const localOut = document.querySelector("[data-local-result]");
    if (localBtn && localOut) {
      localBtn.addEventListener("click", async () => {
        const expInput = document.querySelector("[data-local-export]");
        const keyInput = document.querySelector("[data-local-key]");
        if (!expInput.files[0] || !keyInput.files[0]) {
          localOut.innerHTML = `<div class="ec-callout danger">Select both an exported ledger JSON file and an Ed25519 public key PEM file.</div>`;
          return;
        }
        try {
          const [expText, pem] = await Promise.all([
            expInput.files[0].text(),
            keyInput.files[0].text()
          ]);
          const parsed = JSON.parse(expText);
          const result = await verifyFullExport(parsed, pem, (parsed.observations || []).length - 1, null);
          localOut.innerHTML =
            `<div class="ec-callout ${result.ok ? "" : "danger"}">` +
            `<strong>${result.ok ? "LOCAL VERIFICATION PASSED" : "LOCAL VERIFICATION FAILED"}</strong> ` +
            `<span class="mono">(${result.records_authenticated || 0}/${result.record_count || 0} records authenticated · key_id ${esc(result.key_id || "—")} · ledger_id ${esc(shortHash(result.ledger_id, 20))})</span>` +
            (result.problems && result.problems.length
              ? `<p style="margin-top:8px" class="mono">${result.problems.map((p) => esc(p)).join("<br>")}</p>`
              : `<p style="margin-top:8px">All hash links, Ed25519 signatures, and anchor statements verified locally in your browser using WebCrypto. Zero bytes were uploaded.</p>`) +
            `</div>`;
        } catch (err) {
          localOut.innerHTML = `<div class="ec-callout danger">Could not parse local files: ${esc(err.message)}</div>`;
        }
      });
    }

    // Load bundled synthetic sample artifacts
    try {
      const [expRes, keyRes, proofRes] = await Promise.all([
        fetch(sampleUrl),
        fetch(keyUrl),
        fetch(proofUrl)
      ]);
      if (!expRes.ok || !keyRes.ok) {
        throw new Error("Failed to load bundled synthetic evidence artifacts");
      }
      state.originalExport = await expRes.json();
      state.pemText = await keyRes.text();
      state.referenceProof = proofRes.ok ? await proofRes.json() : null;
      state.baselineMerkle = await precomputeBaselineMerkle(state.originalExport);
      resetArtifact();
    } catch (err) {
      elVerdict.className = "ec-verdict-banner tampered";
      elVerdict.textContent = "ERROR LOADING SYNTHETIC ARTIFACT";
      if (elChecks) {
        elChecks.innerHTML = `<li class="ec-check-item fail"><div class="ec-check-detail">${esc(err.message)}</div></li>`;
      }
    }
  }

  // Expose pure verification functions for testing / programmatic inspection
  window.EstCheckVerifier = {
    canonicalJson,
    sha256Hex,
    verifyFullExport,
    verifyMerkleInclusion,
    precomputeBaselineMerkle
  };

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-estcheck-verifier]").forEach((el) => {
      mountVerifier(el);
    });
  });
})();
