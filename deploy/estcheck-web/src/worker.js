// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck Public Website Worker (Cloudflare Workers + Static Assets)
// Reuses the existing estcheck-web Worker architecture with zero private dependencies.

const CLEAN_ROUTES = new Set([
  "/ananke",
  "/epistasis",
  "/aletheia-ii",
  "/reconstruct",
  "/anagnorisis",
  "/lineage",
  "/praxis",
  "/reproduce",
  "/arche",
  "/theorema",
  "/workspace",
  "/axioma",
  "/episteme",
  "/explorer",
  "/researchers",
  "/institutions",
  "/investigations",
  "/methods",
  "/research",
  "/data",
  "/corrections",
  "/funding",
  "/developers",
  "/protocol",
  "/verify",
  "/agents",
  "/use-cases",
  "/security",
  "/open-source",
  "/docs",
  "/commercial",
  "/workspace-mcp-2027",
]);

function withSecurityHeaders(resp, pathname) {
  const headers = new Headers(resp.headers);
  headers.set("x-content-type-options", "nosniff");
  headers.set("x-frame-options", "DENY");
  headers.set("referrer-policy", "strict-origin-when-cross-origin");
  headers.set(
    "permissions-policy",
    "camera=(), microphone=(), geolocation=(), interest-cohort=()"
  );
  if (pathname.startsWith("/releases/v") && (pathname.endsWith(".whl") || pathname.endsWith(".tar.gz"))) {
    headers.set("cache-control", "public, max-age=31536000, immutable");
  } else if (pathname.startsWith("/assets/")) {
    headers.set("cache-control", "public, max-age=3600");
  } else {
    headers.set("cache-control", "public, max-age=300");
  }
  return new Response(resp.body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const pathname = url.pathname.replace(/\/+$/, "") || "/";

    // Optional configurable IndexNow verification token (set via Worker secret/var)
    if (env.INDEXNOW_KEY && pathname === "/" + env.INDEXNOW_KEY + ".txt") {
      return new Response(env.INDEXNOW_KEY, {
        status: 200,
        headers: {
          "content-type": "text/plain; charset=utf-8",
          "x-content-type-options": "nosniff",
        },
      });
    }

    // Legacy /corpus route redirects cleanly to interactive synthetic verification & docs
    if (pathname === "/corpus") {
      return Response.redirect(url.origin + "/verify", 302);
    }

    // Serve clean extensionless paths from site/<route>.html
    let assetReq = request;
    if (CLEAN_ROUTES.has(pathname)) {
      const rewritten = new URL(request.url);
      rewritten.pathname = pathname + ".html";
      assetReq = new Request(rewritten.toString(), request);
    }

    const resp = await env.ASSETS.fetch(assetReq);
    if (resp.status === 404) {
      return new Response(
        JSON.stringify({
          error: "not_found",
          path: pathname,
          home: url.origin + "/",
          docs: url.origin + "/docs",
          verifier: url.origin + "/verify",
        }),
        {
          status: 404,
          headers: {
            "content-type": "application/json; charset=utf-8",
            "x-content-type-options": "nosniff",
          },
        }
      );
    }
    return withSecurityHeaders(resp, pathname);
  },
};
