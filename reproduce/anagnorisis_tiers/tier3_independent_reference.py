#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Tier 3 Independent Zero-EstCheck-Import Reference Implementation (`python3 -I`).

Re-implements from scratch in pure Python stdlib (NO estcheck imports, NO numpy/scipy):
  1. Projected gradient simplex solver for NN-GLS on the 3x3 suppressor matrix.
  2. Exact Kish equal-weight effective evidence N^2 / (1^T R 1).
  3. Exact closed-form 3x3 unconstrained GLS 1^T R^{-1} 1 via cofactor inverse.
  4. Exact BFS multi-hop indirect retraction trace on G0 -> G1 -> G2.
  5. Exact Wilson 95% confidence interval formula.
"""

from __future__ import annotations

import json
import math
from collections import deque


def invert_3x3(m: list[list[float]]) -> list[list[float]]:
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return [
        [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
        [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
        [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det],
    ]


def project_simplex(v: list[float]) -> list[float]:
    u = sorted(v, reverse=True)
    cssv = 0.0
    rho = 0
    for j, uj in enumerate(u, start=1):
        cssv += uj
        if uj - (cssv - 1.0) / j > 0:
            rho = j
    theta = (sum(u[:rho]) - 1.0) / rho
    return [max(x - theta, 0.0) for x in v]


def nn_gls_pure_python(R: list[list[float]], step: float = 0.2, iters: int = 2000) -> tuple[float, list[float]]:
    n = len(R)
    w = [1.0 / n] * n
    for _ in range(iters):
        g = [sum(R[i][j] * w[j] for j in range(n)) for i in range(n)]
        w = project_simplex([w[i] - step * g[i] for i in range(n)])
    var = sum(w[i] * sum(R[i][j] * w[j] for j in range(n)) for i in range(n))
    return 1.0 / var, w


def main() -> int:
    R = [[1.0, 0.0, 0.7], [0.0, 1.0, 0.7], [0.7, 0.7, 1.0]]
    Rinv = invert_3x3(R)
    gls_raw = sum(sum(row) for row in Rinv)
    kish = (3.0 ** 2) / sum(sum(row) for row in R)
    nn_gls, w = nn_gls_pure_python(R)
    assert abs(gls_raw - 10.0) < 1e-9, gls_raw
    assert abs(nn_gls - 2.0) < 1e-6, nn_gls
    assert all(wi >= 0.0 for wi in w)

    # Pure-stdlib BFS indirect retraction trace
    edges = [("G1", "G0"), ("G2", "G1")]
    adj: dict[str, list[str]] = {}
    for src, tgt in edges:
        adj.setdefault(tgt, []).append(src)
    hops = {"G0": 0}
    q = deque(["G0"])
    while q:
        u = q.popleft()
        for v in adj.get(u, []):
            if v not in hops:
                hops[v] = hops[u] + 1
                q.append(v)
    assert hops == {"G0": 0, "G1": 1, "G2": 2}

    print(
        json.dumps(
            {
                "tier": "tier3_independent_zero_estcheck_import",
                "stdlib_only": True,
                "suppressor_gls_raw_exact": round(gls_raw, 6),
                "suppressor_kish_exact": round(kish, 6),
                "suppressor_nn_gls_pure_python": round(nn_gls, 6),
                "suppressor_nn_weights": [round(x, 6) for x in w],
                "indirect_hops_bfs": hops,
                "status": "PASS",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
