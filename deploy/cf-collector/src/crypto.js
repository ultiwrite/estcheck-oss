/**
 * Native WebCrypto Ed25519 signing, RFC 6962 Merkle proofs, and AES-256-GCM
 * custody encryption for Cloudflare Workers. Zero bespoke cryptography.
 */

const PKCS8_ED25519_PREFIX = new Uint8Array([
  0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06,
  0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20,
]);

export function bytesToHex(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  return Array.from(arr, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function hexToBytes(hex) {
  const clean = hex.trim();
  const out = new Uint8Array(clean.length / 2);
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(clean.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

export function b64ToBytes(b64) {
  const bin = atob(b64.trim());
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function bytesToB64(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let s = "";
  for (let i = 0; i < arr.length; i++) s += String.fromCharCode(arr[i]);
  return btoa(s);
}

export async function sha256Bytes(data) {
  const buf = typeof data === "string" ? new TextEncoder().encode(data) : data;
  return new Uint8Array(await crypto.subtle.digest("SHA-256", buf));
}

export async function sha256Hex(data) {
  return bytesToHex(await sha256Bytes(data));
}

export function canonicalJson(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  const keys = Object.keys(value).sort();
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(value[k])).join(",") + "}";
}

export function spkiToPem(spkiBytes) {
  const b64 = bytesToB64(spkiBytes);
  const lines = b64.match(/.{1,64}/g) || [];
  return `-----BEGIN PUBLIC KEY-----\n${lines.join("\n")}\n-----END PUBLIC KEY-----\n`;
}

export async function loadSigningIdentity(seedB64) {
  if (!seedB64) throw new Error("ESTCHECK_SIGNING_SEED_B64 secret is required");
  const seed = b64ToBytes(seedB64);
  if (seed.length !== 32) throw new Error("Ed25519 seed must be exactly 32 bytes");

  const pkcs8 = new Uint8Array(PKCS8_ED25519_PREFIX.length + 32);
  pkcs8.set(PKCS8_ED25519_PREFIX, 0);
  pkcs8.set(seed, PKCS8_ED25519_PREFIX.length);

  const privateKey = await crypto.subtle.importKey(
    "pkcs8",
    pkcs8,
    { name: "Ed25519" },
    true,
    ["sign"],
  );
  // Export JWK to derive matching SPKI public key natively in Workers runtime
  const jwk = await crypto.subtle.exportKey("jwk", privateKey);
  const pubJwk = { kty: jwk.kty, crv: jwk.crv, x: jwk.x, ext: true };
  const publicKey = await crypto.subtle.importKey(
    "jwk",
    pubJwk,
    { name: "Ed25519" },
    true,
    ["verify"],
  );
  const spki = new Uint8Array(await crypto.subtle.exportKey("spki", publicKey));
  const publicKeyPem = spkiToPem(spki);
  const keyId = (await sha256Hex(publicKeyPem)).slice(0, 16);
  return { privateKey, publicKey, publicKeyPem, keyId };
}

export async function signArtifactV2(identity, artifactType, digestHex) {
  const domainDigestHex = await sha256Hex(`estcheck:${artifactType}:v2:${digestHex}`);
  const msg = hexToBytes(domainDigestHex);
  const sigBuf = await crypto.subtle.sign("Ed25519", identity.privateKey, msg);
  return {
    signature: bytesToHex(sigBuf),
    keyId: identity.keyId,
    signatureScheme: 2,
  };
}

// ---- RFC 6962 Certificate Transparency Merkle Tree ----

function largestPow2LessThan(n) {
  if (n <= 1) return 0;
  let k = 1;
  while ((k << 1) < n) k <<= 1;
  return k;
}

async function hashLeaf(str) {
  const raw = new TextEncoder().encode(str);
  const buf = new Uint8Array(1 + raw.length);
  buf[0] = 0x00;
  buf.set(raw, 1);
  return sha256Bytes(buf);
}

async function hashChildren(left, right) {
  const buf = new Uint8Array(1 + left.length + right.length);
  buf[0] = 0x01;
  buf.set(left, 1);
  buf.set(right, 1 + left.length);
  return sha256Bytes(buf);
}

async function mth(hashedLeaves) {
  const n = hashedLeaves.length;
  if (n === 0) return sha256Bytes(new Uint8Array(0));
  if (n === 1) return hashedLeaves[0];
  const k = largestPow2LessThan(n);
  const left = await mth(hashedLeaves.slice(0, k));
  const right = await mth(hashedLeaves.slice(k));
  return hashChildren(left, right);
}

export async function merkleRoot(leaves) {
  const hashed = await Promise.all(leaves.map(hashLeaf));
  return bytesToHex(await mth(hashed));
}

async function auditPath(m, hashedLeaves) {
  const n = hashedLeaves.length;
  if (n <= 1) return [];
  const k = largestPow2LessThan(n);
  if (m < k) {
    const sub = await auditPath(m, hashedLeaves.slice(0, k));
    const sib = await mth(hashedLeaves.slice(k));
    return [...sub, sib];
  }
  const sub = await auditPath(m - k, hashedLeaves.slice(k));
  const sib = await mth(hashedLeaves.slice(0, k));
  return [...sub, sib];
}

export async function merkleInclusionProof(leaves, index) {
  const hashed = await Promise.all(leaves.map(hashLeaf));
  const root = bytesToHex(await mth(hashed));
  const path = (await auditPath(index, hashed)).map(bytesToHex);
  return {
    format: "estcheck.merkle.proof.v1",
    proof_type: "inclusion",
    construction: "rfc6962-sha256",
    tree_size: leaves.length,
    leaf_index: index,
    leaf_hash: bytesToHex(hashed[index]),
    leaf_value: leaves[index],
    merkle_root: root,
    audit_path: path,
  };
}

export async function encryptAes256Gcm(plaintextBytes, keyHex) {
  const rawKey = hexToBytes(keyHex);
  if (rawKey.length !== 32) throw new Error("AES-256-GCM key must be 32 bytes (64 hex chars)");
  const key = await crypto.subtle.importKey("raw", rawKey, { name: "AES-GCM" }, false, ["encrypt"]);
  const nonce = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = new Uint8Array(
    await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce }, key, plaintextBytes),
  );
  return {
    ciphertext,
    encryption: {
      algorithm: "AES-256-GCM",
      version: 1,
      nonce: bytesToHex(nonce),
    },
    plaintext_sha256: await sha256Hex(plaintextBytes),
    ciphertext_sha256: await sha256Hex(ciphertext),
  };
}
