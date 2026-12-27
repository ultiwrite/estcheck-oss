# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane C — Validated SVG & Vector-PDF Forest-Plot Reconstructor.

Pure-Python (zero OpenCV/tesseract/matplotlib required; uses `pypdf` for PDF streams):
  - Calibrates x-axis from printed tick labels using OLS in BOTH linear and ln space
  - Enforces strict calibration gate: >=3 monotonic ticks AND R^2 >= 0.995
  - Explicitly ABSTAINS on ambiguous scale, non-monotonic ticks, low R^2, or raster-only plots
  - Tracks per-row `value_origin ∈ {printed, geometric}` and propagates `extraction_uncertainty_se`
  - Provides round-trip synthetic SVG and vector PDF generators for exact ground-truth validation.
"""

from __future__ import annotations

import io
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from typing import Any

from estcheck.aletheia.epistasis.extractors import (
    RATIO_SCALES,
    StudyDatum,
    Z_TABLE,
)

AXIS_R2_MIN = 0.995
NUM_RE = re.compile(r"^[+\-−]?\d+(?:\.\d+)?$")
EST_CI_INLINE_RE = re.compile(
    r"([+\-−]?\d+(?:\.\d+)?)\s*[\(\[]\s*([+\-−]?\d+(?:\.\d+)?)\s*(?:[,;]|to|–|—|-)\s*([+\-−]?\d+(?:\.\d+)?)\s*[\)\]]",
    re.IGNORECASE,
)


@dataclass
class AxisCalibration:
    scale_type: str  # "linear" | "log"
    slope: float
    intercept: float
    r_squared: float
    rmse: float
    n_ticks: int
    axis_y: float
    ticks: list[tuple[float, float]] = field(default_factory=list)

    def x_to_value(self, x: float) -> float:
        raw = self.slope * x + self.intercept
        return math.exp(raw) if self.scale_type == "log" else raw

    def extraction_sigma(self, delta_px: float = 0.5) -> float:
        """Propagated uncertainty on the modeling scale (ln for log axis, linear otherwise)."""
        quant = abs(self.slope) * delta_px
        return math.sqrt(self.rmse * self.rmse + quant * quant)


@dataclass
class ForestPlotResult:
    status: str  # "RECONSTRUCTED" | "ABSTAINED"
    abstention_reason: str | None
    source_provenance: str
    estimand_scale: str
    calibration: dict[str, Any] | None
    studies: list[StudyDatum] = field(default_factory=list)
    pooled_diamond: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "abstention_reason": self.abstention_reason,
            "source_provenance": self.source_provenance,
            "estimand_scale": self.estimand_scale,
            "calibration": self.calibration,
            "k": len(self.studies),
            "studies": [s.to_dict() for s in self.studies],
            "pooled_diamond": self.pooled_diamond,
            "warnings": self.warnings,
        }


def _ols(xs: list[float], ys: list[float]) -> tuple[float, float, float, float]:
    """Return (slope, intercept, r_squared, rmse)."""
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-12:
        return 0.0, my, 0.0, float("inf")
    slope = sxy / sxx
    intercept = my - slope * mx
    sse = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - (sse / syy) if syy > 1e-12 else 0.0
    rmse = math.sqrt(sse / max(n - 2, 1)) if n > 2 else 0.0
    return slope, intercept, r2, rmse


def calibrate_axis(
    ticks: list[tuple[float, float]],
    *,
    axis_y: float = 0.0,
    forced_scale: str | None = None,
    r2_min: float = AXIS_R2_MIN,
) -> tuple[AxisCalibration | None, str | None]:
    """Calibrate x->value from sorted (x_coord, numeric_tick) pairs."""
    if len(ticks) < 3:
        return None, "insufficient_ticks"
    ticks_sorted = sorted(ticks, key=lambda t: t[0])
    xs = [t[0] for t in ticks_sorted]
    vs = [t[1] for t in ticks_sorted]
    # Enforce strictly increasing x and strictly monotonic values
    if any(xs[i + 1] - xs[i] <= 1e-6 for i in range(len(xs) - 1)):
        return None, "duplicate_tick_x"
    inc = all(vs[i + 1] > vs[i] for i in range(len(vs) - 1))
    dec = all(vs[i + 1] < vs[i] for i in range(len(vs) - 1))
    if not (inc or dec):
        return None, "non_monotonic_ticks"

    lin_slope, lin_int, lin_r2, lin_rmse = _ols(xs, vs)
    log_ok = all(v > 0 for v in vs)
    if log_ok:
        log_vs = [math.log(v) for v in vs]
        log_slope, log_int, log_r2, log_rmse = _ols(xs, log_vs)
    else:
        log_slope, log_int, log_r2, log_rmse = 0.0, 0.0, -1.0, float("inf")

    if forced_scale == "log":
        if not log_ok:
            return None, "non_positive_ticks_for_log_axis"
        if log_r2 < r2_min:
            return None, f"low_axis_r2:{log_r2:.4f}"
        return AxisCalibration("log", log_slope, log_int, log_r2, log_rmse, len(ticks_sorted), axis_y, ticks_sorted), None
    if forced_scale == "linear":
        if lin_r2 < r2_min:
            return None, f"low_axis_r2:{lin_r2:.4f}"
        return AxisCalibration("linear", lin_slope, lin_int, lin_r2, lin_rmse, len(ticks_sorted), axis_y, ticks_sorted), None

    # Auto-select only when unambiguously separated or only one clears threshold
    lin_pass = lin_r2 >= r2_min
    log_pass = log_ok and log_r2 >= r2_min
    if not lin_pass and not log_pass:
        best = max(lin_r2, log_r2)
        return None, f"low_axis_r2:{best:.4f}"
    if lin_pass and log_pass:
        # Both pass (e.g., narrow positive range like [0.9, 1.0, 1.1]) -> abstain as ambiguous
        if abs(lin_r2 - log_r2) < 0.004:
            return None, "ambiguous_axis_scale"
        if log_r2 > lin_r2:
            return AxisCalibration("log", log_slope, log_int, log_r2, log_rmse, len(ticks_sorted), axis_y, ticks_sorted), None
        return AxisCalibration("linear", lin_slope, lin_int, lin_r2, lin_rmse, len(ticks_sorted), axis_y, ticks_sorted), None
    if log_pass:
        return AxisCalibration("log", log_slope, log_int, log_r2, log_rmse, len(ticks_sorted), axis_y, ticks_sorted), None
    return AxisCalibration("linear", lin_slope, lin_int, lin_r2, lin_rmse, len(ticks_sorted), axis_y, ticks_sorted), None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _build_forest_result(
    *,
    ticks: list[tuple[float, float]],
    axis_y: float,
    whiskers: list[tuple[float, float, float]],  # (y, x_lo, x_hi)
    markers: list[tuple[float, float]],  # (x, y)
    diamonds: list[tuple[float, float, float, float]],  # (y, x_lo, x_mid, x_hi)
    texts: list[tuple[float, float, str]],  # (x, y, text)
    estimand_scale: str,
    source_prefix: str,
    pmcid: str,
    figure_id: str,
    forced_axis_scale: str | None = None,
    delta_px: float = 0.5,
    ci_level: float = 0.95,
) -> ForestPlotResult:
    prov_geo = f"{source_prefix}_geometric"
    prov_prt = f"{source_prefix}_printed"
    # Auto-hint log vs linear axis if caller gave ratio scale
    if forced_axis_scale is None and estimand_scale in RATIO_SCALES:
        cal, err = calibrate_axis(ticks, axis_y=axis_y, forced_scale="log")
        if cal is None and err and err.startswith("low_axis_r2"):
            cal_lin, _ = calibrate_axis(ticks, axis_y=axis_y, forced_scale="linear")
            if cal_lin is not None:
                return ForestPlotResult("ABSTAINED", "axis_scale_mismatch_with_estimand", prov_geo, estimand_scale, None)
    else:
        cal, err = calibrate_axis(ticks, axis_y=axis_y, forced_scale=forced_axis_scale)
    if cal is None:
        return ForestPlotResult("ABSTAINED", err or "calibration_failed", prov_geo, estimand_scale, None)

    sigma_ext = cal.extraction_sigma(delta_px=delta_px)
    z = Z_TABLE.get(ci_level, Z_TABLE[0.95])
    # Deduplicate whiskers at virtually identical y (take widest)
    whiskers_sorted = sorted(whiskers, key=lambda w: w[0])
    merged_w: list[tuple[float, float, float]] = []
    for y, x1, x2 in whiskers_sorted:
        lo, hi = min(x1, x2), max(x1, x2)
        if merged_w and abs(merged_w[-1][0] - y) <= 3.0:
            py, plo, phi = merged_w[-1]
            merged_w[-1] = (py, min(plo, lo), max(phi, hi))
        else:
            merged_w.append((y, lo, hi))

    # Filter out horizontal axis baseline itself (near axis_y or spanning full tick range)
    tick_span = max(t[0] for t in cal.ticks) - min(t[0] for t in cal.ticks)
    study_w = [
        w
        for w in merged_w
        if abs(w[0] - axis_y) > 4.0 and (w[2] - w[1]) < 0.92 * tick_span
    ]

    studies: list[StudyDatum] = []
    warnings: list[str] = []
    for idx, (wy, x_lo, x_hi) in enumerate(study_w):
        # Match marker near wy
        row_markers = [m for m in markers if abs(m[1] - wy) <= 4.0 and x_lo - 2.0 <= m[0] <= x_hi + 2.0]
        x_est = row_markers[0][0] if row_markers else 0.5 * (x_lo + x_hi)
        # Match left-side label and optional right-side printed "est [lo, hi]"
        row_texts = [t for t in texts if abs(t[1] - wy) <= 6.5]
        label = ""
        printed_match = None
        for tx, _ty, tv in sorted(row_texts, key=lambda t: t[0]):
            ts = tv.strip()
            if not ts:
                continue
            mp = EST_CI_INLINE_RE.search(ts)
            if mp and printed_match is None:
                printed_match = mp
            elif tx < min(t[0] for t in cal.ticks) - 2.0 and not label and not NUM_RE.match(ts):
                label = ts
        if not label:
            label = f"Study {idx + 1}"

        if printed_match is not None:
            pe, pl, ph = float(printed_match.group(1)), float(printed_match.group(2)), float(printed_match.group(3))
            if cal.scale_type == "log" and pe > 0 and pl > 0 and ph > 0 and pl <= pe <= ph:
                yi = math.log(pe)
                se = (math.log(ph) - math.log(pl)) / (2.0 * z)
                studies.append(
                    StudyDatum(
                        study_id=f"{pmcid}:{figure_id}:r{idx}",
                        label=label[:120],
                        yi=yi,
                        vi=max(se * se, 1e-12),
                        estimand_scale=estimand_scale,
                        source_provenance=prov_prt,
                        scale_source="figure_axis",
                        value_origin="printed",
                        extraction_uncertainty_se=0.0,
                        pmcid=pmcid,
                        table_id=figure_id,
                        row_idx=idx,
                        cell_text=printed_match.group(0),
                        raw_est=pe,
                        raw_lo=pl,
                        raw_hi=ph,
                        cluster_id=f"fig:{figure_id}:{idx}",
                        ci_level=ci_level,
                    )
                )
                continue
            elif cal.scale_type == "linear" and pl <= pe <= ph and ph > pl:
                yi = pe
                se = (ph - pl) / (2.0 * z)
                studies.append(
                    StudyDatum(
                        study_id=f"{pmcid}:{figure_id}:r{idx}",
                        label=label[:120],
                        yi=yi,
                        vi=max(se * se, 1e-12),
                        estimand_scale=estimand_scale,
                        source_provenance=prov_prt,
                        scale_source="figure_axis",
                        value_origin="printed",
                        extraction_uncertainty_se=0.0,
                        pmcid=pmcid,
                        table_id=figure_id,
                        row_idx=idx,
                        cell_text=printed_match.group(0),
                        raw_est=pe,
                        raw_lo=pl,
                        raw_hi=ph,
                        cluster_id=f"fig:{figure_id}:{idx}",
                        ci_level=ci_level,
                    )
                )
                continue

        # Geometric extraction with propagated axis calibration + quantization uncertainty
        v_est = cal.x_to_value(x_est)
        v_lo = cal.x_to_value(x_lo)
        v_hi = cal.x_to_value(x_hi)
        if cal.scale_type == "log":
            yi = math.log(max(v_est, 1e-12))
            se_rep = (math.log(max(v_hi, 1e-12)) - math.log(max(v_lo, 1e-12))) / (2.0 * z)
        else:
            yi = v_est
            se_rep = (v_hi - v_lo) / (2.0 * z)
        if se_rep <= 0:
            continue
        vi_geom = se_rep * se_rep + sigma_ext * sigma_ext
        studies.append(
            StudyDatum(
                study_id=f"{pmcid}:{figure_id}:r{idx}",
                label=label[:120],
                yi=yi,
                vi=max(vi_geom, 1e-12),
                estimand_scale=estimand_scale,
                source_provenance=prov_geo,
                scale_source="figure_axis",
                value_origin="geometric",
                extraction_uncertainty_se=sigma_ext,
                pmcid=pmcid,
                table_id=figure_id,
                row_idx=idx,
                cell_text=f"geom({v_est:.4g} [{v_lo:.4g}, {v_hi:.4g}])",
                raw_est=v_est,
                raw_lo=v_lo,
                raw_hi=v_hi,
                cluster_id=f"fig:{figure_id}:{idx}",
                ci_level=ci_level,
            )
        )

    pooled_info: dict[str, Any] | None = None
    if diamonds:
        dy, dlo, dmid, dhi = sorted(diamonds, key=lambda d: d[0])[-1]
        pv_est = cal.x_to_value(dmid)
        pv_lo = cal.x_to_value(dlo)
        pv_hi = cal.x_to_value(dhi)
        pooled_info = {
            "y": dy,
            "est": pv_est,
            "ci_lo": pv_lo,
            "ci_hi": pv_hi,
            "yi": math.log(pv_est) if cal.scale_type == "log" else pv_est,
            "value_origin": "geometric",
            "extraction_uncertainty_se": sigma_ext,
        }

    if not studies:
        return ForestPlotResult("ABSTAINED", "no_study_whiskers_found", prov_geo, estimand_scale, asdict(cal))

    if any(s.value_origin == "geometric" for s in studies):
        warnings.append("contains_geometric_estimates_with_propagated_sigma_ext")
    return ForestPlotResult(
        status="RECONSTRUCTED",
        abstention_reason=None,
        source_provenance=prov_prt if all(s.value_origin == "printed" for s in studies) else prov_geo,
        estimand_scale=estimand_scale,
        calibration=asdict(cal),
        studies=studies,
        pooled_diamond=pooled_info,
        warnings=warnings,
    )


def reconstruct_forest_svg(
    svg_text: str,
    *,
    estimand_scale: str = "log_or",
    pmcid: str = "",
    figure_id: str = "fig_svg",
    forced_axis_scale: str | None = None,
    delta_px: float = 0.5,
) -> ForestPlotResult:
    """Reconstruct study effects from a vector SVG forest plot."""
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        return ForestPlotResult("ABSTAINED", f"svg_parse_error:{exc}", "figure_svg_geometric", estimand_scale, None)

    whiskers: list[tuple[float, float, float]] = []
    markers: list[tuple[float, float]] = []
    diamonds: list[tuple[float, float, float, float]] = []
    texts: list[tuple[float, float, str]] = []

    for el in root.iter():
        lt = _local(el.tag)
        if lt == "line":
            try:
                x1 = float(el.attrib["x1"])
                y1 = float(el.attrib["y1"])
                x2 = float(el.attrib["x2"])
                y2 = float(el.attrib["y2"])
            except (KeyError, ValueError):
                continue
            if abs(y1 - y2) <= 2.0 and abs(x2 - x1) > 4.0:
                whiskers.append((0.5 * (y1 + y2), min(x1, x2), max(x1, x2)))
        elif lt == "rect":
            try:
                rx = float(el.attrib.get("x", "0"))
                ry = float(el.attrib.get("y", "0"))
                rw = float(el.attrib.get("width", "0"))
                rh = float(el.attrib.get("height", "0"))
            except ValueError:
                continue
            # Small square/box marker (ignore full-canvas background rects)
            if 2.0 <= rw <= 30.0 and 2.0 <= rh <= 30.0:
                markers.append((rx + 0.5 * rw, ry + 0.5 * rh))
        elif lt == "circle":
            try:
                cx = float(el.attrib["cx"])
                cy = float(el.attrib["cy"])
                r = float(el.attrib["r"])
            except (KeyError, ValueError):
                continue
            if 1.0 <= r <= 18.0:
                markers.append((cx, cy))
        elif lt == "polygon":
            pts_raw = el.attrib.get("points", "").strip()
            nums = [float(v) for v in re.findall(r"[+\-]?\d+(?:\.\d+)?", pts_raw)]
            if len(nums) == 8:
                xs = nums[0::2]
                ys = nums[1::2]
                diamonds.append((sum(ys) / 4.0, min(xs), 0.5 * (min(xs) + max(xs)), max(xs)))
        elif lt == "text":
            try:
                tx = float(el.attrib.get("x", "0"))
                ty = float(el.attrib.get("y", "0"))
            except ValueError:
                continue
            txt = "".join(el.itertext()).strip()
            if txt:
                texts.append((tx, ty, txt))

    # Identify bottom numeric tick labels sharing the largest common y-band
    num_texts: list[tuple[float, float, float]] = []
    for tx, ty, tv in texts:
        if NUM_RE.match(tv):
            num_texts.append((tx, ty, float(tv.replace("−", "-"))))
    if len(num_texts) < 3:
        return ForestPlotResult("ABSTAINED", "insufficient_ticks", "figure_svg_geometric", estimand_scale, None)

    # Cluster numeric labels by y (tolerance 5 px) and choose lowest (largest y) cluster with >=3 ticks
    num_texts.sort(key=lambda t: t[1])
    clusters: list[list[tuple[float, float, float]]] = []
    for nt in num_texts:
        if clusters and abs(nt[1] - clusters[-1][0][1]) <= 5.0:
            clusters[-1].append(nt)
        else:
            clusters.append([nt])
    valid_clusters = [c for c in clusters if len(c) >= 3]
    if not valid_clusters:
        return ForestPlotResult("ABSTAINED", "insufficient_ticks", "figure_svg_geometric", estimand_scale, None)
    tick_cluster = valid_clusters[-1]
    tick_y = sum(t[1] for t in tick_cluster) / len(tick_cluster)
    ticks = [(t[0], t[2]) for t in tick_cluster]
    # Axis baseline is closest horizontal whisker just above tick labels
    axis_cands = [w[0] for w in whiskers if w[0] <= tick_y and tick_y - w[0] <= 35.0]
    axis_y = max(axis_cands) if axis_cands else tick_y - 12.0

    return _build_forest_result(
        ticks=ticks,
        axis_y=axis_y,
        whiskers=whiskers,
        markers=markers,
        diamonds=diamonds,
        texts=texts,
        estimand_scale=estimand_scale,
        source_prefix="figure_svg",
        pmcid=pmcid,
        figure_id=figure_id,
        forced_axis_scale=forced_axis_scale,
        delta_px=delta_px,
    )


_PDF_LINE_RE = re.compile(
    r"([+\-]?\d+(?:\.\d+)?)\s+([+\-]?\d+(?:\.\d+)?)\s+m\s+"
    r"([+\-]?\d+(?:\.\d+)?)\s+([+\-]?\d+(?:\.\d+)?)\s+l\s+S"
)
_PDF_RECT_RE = re.compile(
    r"([+\-]?\d+(?:\.\d+)?)\s+([+\-]?\d+(?:\.\d+)?)\s+"
    r"([+\-]?\d+(?:\.\d+)?)\s+([+\-]?\d+(?:\.\d+)?)\s+re\s+[fFB]"
)
_PDF_TEXT_BLOCK_RE = re.compile(
    r"([+\-]?\d+(?:\.\d+)?)\s+([+\-]?\d+(?:\.\d+)?)\s+Td\s*\(([^)]*)\)\s*Tj"
)


def reconstruct_forest_pdf(
    pdf_bytes: bytes,
    *,
    page_index: int = 0,
    estimand_scale: str = "log_or",
    pmcid: str = "",
    figure_id: str = "fig_pdf",
    forced_axis_scale: str | None = None,
    delta_px: float = 0.5,
) -> ForestPlotResult:
    """Reconstruct study effects from a vector PDF forest-plot page via pypdf content streams."""
    try:
        from pypdf import PdfReader  # type: ignore[import-untyped]
    except ImportError as exc:
        return ForestPlotResult("ABSTAINED", f"pypdf_unavailable:{exc}", "figure_pdf_geometric", estimand_scale, None)
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        page = reader.pages[page_index]
        page_h = float(page.mediabox.height)
        contents = page.get_contents()
        raw_stream = contents.get_data().decode("latin-1", errors="ignore") if contents is not None else ""
    except Exception as exc:
        return ForestPlotResult("ABSTAINED", f"pdf_parse_error:{exc}", "figure_pdf_geometric", estimand_scale, None)

    whiskers: list[tuple[float, float, float]] = []
    markers: list[tuple[float, float]] = []
    texts: list[tuple[float, float, str]] = []

    # Flip y into top-down coordinates so logic matches SVG identically
    for m in _PDF_LINE_RE.finditer(raw_stream):
        x1, y1 = float(m.group(1)), page_h - float(m.group(2))
        x2, y2 = float(m.group(3)), page_h - float(m.group(4))
        if abs(y1 - y2) <= 2.0 and abs(x2 - x1) > 4.0:
            whiskers.append((0.5 * (y1 + y2), min(x1, x2), max(x1, x2)))

    for m in _PDF_RECT_RE.finditer(raw_stream):
        rx, ry, rw, rh = float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4))
        if 2.0 <= rw <= 30.0 and 2.0 <= rh <= 30.0:
            markers.append((rx + 0.5 * rw, page_h - (ry + 0.5 * rh)))

    # Visitor captures text from arbitrary PDF text operators (Tm, Td, Tj, TJ)
    def _visitor(text: str, _cm: Any, tm: Any, _font_dict: Any, _font_size: Any) -> None:
        t = (text or "").strip()
        if not t:
            return
        try:
            tx, ty = float(tm[4]), page_h - float(tm[5])
        except Exception:
            return
        texts.append((tx, ty, t))

    try:
        page.extract_text(visitor_text=_visitor)
    except Exception:
        pass
    if not texts:
        for m in _PDF_TEXT_BLOCK_RE.finditer(raw_stream):
            texts.append((float(m.group(1)), page_h - float(m.group(2)), m.group(3).strip()))

    num_texts = [(tx, ty, float(tv.replace("−", "-"))) for tx, ty, tv in texts if NUM_RE.match(tv)]
    if len(num_texts) < 3:
        return ForestPlotResult("ABSTAINED", "insufficient_vector_ticks_or_raster_only", "figure_pdf_geometric", estimand_scale, None)

    num_texts.sort(key=lambda t: t[1])
    clusters: list[list[tuple[float, float, float]]] = []
    for nt in num_texts:
        if clusters and abs(nt[1] - clusters[-1][0][1]) <= 5.0:
            clusters[-1].append(nt)
        else:
            clusters.append([nt])
    valid_clusters = [c for c in clusters if len(c) >= 3]
    if not valid_clusters:
        return ForestPlotResult("ABSTAINED", "insufficient_vector_ticks_or_raster_only", "figure_pdf_geometric", estimand_scale, None)
    tick_cluster = valid_clusters[-1]
    tick_y = sum(t[1] for t in tick_cluster) / len(tick_cluster)
    ticks = [(t[0], t[2]) for t in tick_cluster]
    axis_cands = [w[0] for w in whiskers if w[0] <= tick_y and tick_y - w[0] <= 35.0]
    axis_y = max(axis_cands) if axis_cands else tick_y - 12.0

    return _build_forest_result(
        ticks=ticks,
        axis_y=axis_y,
        whiskers=whiskers,
        markers=markers,
        diamonds=[],
        texts=texts,
        estimand_scale=estimand_scale,
        source_prefix="figure_pdf",
        pmcid=pmcid,
        figure_id=figure_id,
        forced_axis_scale=forced_axis_scale,
        delta_px=delta_px,
    )


def render_synthetic_forest_svg(
    studies: list[tuple[str, float, float, float]],  # (label, est, lo, hi)
    *,
    ticks: list[float],
    log_scale: bool = True,
    include_printed: bool = False,
    width: int = 720,
    x_left: float = 200.0,
    x_right: float = 520.0,
) -> str:
    """Generate a deterministic vector SVG forest plot with exact known coordinates."""
    t_min = math.log(min(ticks)) if log_scale else min(ticks)
    t_max = math.log(max(ticks)) if log_scale else max(ticks)

    def _vx(v: float) -> float:
        lv = math.log(v) if log_scale else v
        return x_left + (lv - t_min) / (t_max - t_min) * (x_right - x_left)

    y_start = 40.0
    row_h = 28.0
    axis_y = y_start + len(studies) * row_h + 24.0
    height = int(axis_y + 45)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">']
    for i, (label, est, lo, hi) in enumerate(studies):
        y = y_start + i * row_h
        x_lo, x_est, x_hi = _vx(lo), _vx(est), _vx(hi)
        parts.append(f'<text x="20" y="{y + 4:.2f}" font-size="11">{label}</text>')
        parts.append(f'<line x1="{x_lo:.2f}" y1="{y:.2f}" x2="{x_hi:.2f}" y2="{y:.2f}" stroke="#222" stroke-width="1.5"/>')
        parts.append(f'<rect x="{x_est - 4:.2f}" y="{y - 4:.2f}" width="8" height="8" fill="#111"/>')
        if include_printed:
            parts.append(f'<text x="545" y="{y + 4:.2f}" font-size="11">{est:.2f} [{lo:.2f}, {hi:.2f}]</text>')
    # Axis line + tick labels
    parts.append(f'<line x1="{x_left:.2f}" y1="{axis_y:.2f}" x2="{x_right:.2f}" y2="{axis_y:.2f}" stroke="#000" stroke-width="1"/>')
    for tv in ticks:
        tx = _vx(tv)
        parts.append(f'<text x="{tx:.2f}" y="{axis_y + 18:.2f}" font-size="10">{tv:g}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def render_synthetic_forest_pdf(
    studies: list[tuple[str, float, float, float]],
    *,
    ticks: list[float],
    log_scale: bool = True,
    include_printed: bool = False,
    page_w: float = 720.0,
    x_left: float = 200.0,
    x_right: float = 520.0,
) -> bytes:
    """Generate a minimal valid vector PDF forest plot (pure stdlib PDF 1.4 writer)."""
    t_min = math.log(min(ticks)) if log_scale else min(ticks)
    t_max = math.log(max(ticks)) if log_scale else max(ticks)

    def _vx(v: float) -> float:
        lv = math.log(v) if log_scale else v
        return x_left + (lv - t_min) / (t_max - t_min) * (x_right - x_left)

    y_start = 40.0
    row_h = 28.0
    axis_y = y_start + len(studies) * row_h + 24.0
    page_h = axis_y + 45.0

    cmds: list[str] = ["0.5 w"]
    for i, (label, est, lo, hi) in enumerate(studies):
        y_top = y_start + i * row_h
        y_pdf = page_h - y_top
        x_lo, x_est, x_hi = _vx(lo), _vx(est), _vx(hi)
        esc_lbl = label.replace("(", "\\(").replace(")", "\\)")
        cmds.append(f"BT /F1 10 Tf 1 0 0 1 20 {y_pdf - 3:.2f} Tm ({esc_lbl}) Tj ET")
        cmds.append(f"{x_lo:.2f} {y_pdf:.2f} m {x_hi:.2f} {y_pdf:.2f} l S")
        cmds.append(f"{x_est - 4:.2f} {y_pdf - 4:.2f} 8 8 re f")
        if include_printed:
            pt = f"{est:.2f} [{lo:.2f}, {hi:.2f}]"
            cmds.append(f"BT /F1 10 Tf 1 0 0 1 545 {y_pdf - 3:.2f} Tm ({pt}) Tj ET")

    ax_pdf = page_h - axis_y
    cmds.append(f"{x_left:.2f} {ax_pdf:.2f} m {x_right:.2f} {ax_pdf:.2f} l S")
    for tv in ticks:
        tx = _vx(tv)
        cmds.append(f"BT /F1 10 Tf 1 0 0 1 {tx:.2f} {ax_pdf - 18:.2f} Tm ({tv:g}) Tj ET")

    stream = ("\n".join(cmds) + "\n").encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:.0f} {page_h:.0f}] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n".encode("latin-1"),
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"endstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)
