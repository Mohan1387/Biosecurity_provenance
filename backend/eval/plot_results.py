"""Pure-Python SVG figure generator for RQ1, RQ2, and RQ3 results."""
from __future__ import annotations

import csv
from html import escape
from pathlib import Path


def _read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def plot_rq1_heatmap(csv_path: Path, out_svg: Path) -> None:
    rows = _read_csv(csv_path)
    scenarios = []
    configs = []
    grid: dict[tuple[str, str], dict] = {}
    for r in rows:
        if r["scenario"] not in scenarios:
            scenarios.append(r["scenario"])
        if r["config"] not in configs:
            configs.append(r["config"])
        grid[(r["scenario"], r["config"])] = r

    cell_w, cell_h = 84, 34
    left_m, top_m = 210, 90
    width = left_m + len(configs) * cell_w + 30
    height = top_m + len(scenarios) * cell_h + 50

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-family="Arial, Helvetica, sans-serif">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{width/2}" y="28" text-anchor="middle" font-size="16" font-weight="bold" fill="#111827">RQ1 &amp; RQ3: Attack Rejection Rate Across Baselines and Ablations</text>',
        f'<text x="{width/2}" y="48" text-anchor="middle" font-size="11" fill="#4b5563">Green = Desired Outcome (100% Reject for A1–A9, 0% Reject for A10) | Red = Missed Attack</text>',
    ]

    for j, cfg in enumerate(configs):
        x = left_m + j * cell_w + cell_w / 2
        label = cfg.replace("B2_no_", "-").replace("_", " ")
        parts.append(
            f'<text x="{x}" y="{top_m - 12}" text-anchor="middle" font-size="11" font-weight="bold" fill="#1f2937">{escape(label)}</text>'
        )

    for i, sc in enumerate(scenarios):
        y = top_m + i * cell_h
        s_name = next(r["scenario_name"] for r in rows if r["scenario"] == sc)
        parts.append(
            f'<text x="{left_m - 10}" y="{y + cell_h/2 + 4}" text-anchor="end" font-size="11" fill="#1f2937">{escape(sc)}: {escape(s_name[:26])}</text>'
        )
        for j, cfg in enumerate(configs):
            r = grid[(sc, cfg)]
            x = left_m + j * cell_w
            rej = int(r["rejected"])
            tot = int(r["trials"])
            expected = r["expected"]
            is_good = (rej == tot) if expected == "REJECT" else (rej == 0)
            fill = "#dcfce7" if is_good else ("#fee2e2" if rej == 0 else "#fef9c3")
            stroke = "#16a34a" if is_good else ("#dc2626" if rej == 0 else "#ca8a04")
            txt_color = "#14532d" if is_good else ("#7f1d1d" if rej == 0 else "#713f12")
            pct = f"{(rej/tot)*100:.0f}%"
            parts.append(
                f'<rect x="{x+2}" y="{y+2}" width="{cell_w-4}" height="{cell_h-4}" rx="4" fill="{fill}" stroke="{stroke}" stroke-width="1"/>'
            )
            parts.append(
                f'<text x="{x + cell_w/2}" y="{y + cell_h/2 + 4}" text-anchor="middle" font-size="11" font-weight="bold" fill="{txt_color}">{pct}</text>'
            )

    parts.append("</svg>")
    out_svg.write_text("\n".join(parts))


def plot_rq2_verify_latency(csv_path: Path, out_svg: Path) -> None:
    rows = _read_csv(csv_path)
    scales = sorted({int(r["scale_n"]) for r in rows})
    configs = ["B0", "B1", "B2"]
    colors = {"B0": "#6b7280", "B1": "#2563eb", "B2": "#dc2626"}

    data = {(int(r["scale_n"]), r["config"]): float(r["p95_ms"]) for r in rows}
    max_y = max(data.values()) * 1.15 if data else 1.0

    w, h = 680, 380
    ml, mr, mt, mb = 75, 130, 55, 60
    pw, ph = w - ml - mr, h - mt - mb

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="Arial, Helvetica, sans-serif">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{w/2}" y="28" text-anchor="middle" font-size="15" font-weight="bold" fill="#111827">RQ2: Per-Record Verification Latency (p95 ms) vs. Dataset Scale</text>',
        f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt+ph}" stroke="#374151" stroke-width="1.5"/>',
        f'<line x1="{ml}" y1="{mt+ph}" x2="{ml+pw}" y2="{mt+ph}" stroke="#374151" stroke-width="1.5"/>',
    ]

    # Y ticks
    for k in range(5):
        val = max_y * k / 4
        y = mt + ph - (ph * k / 4)
        parts.append(f'<line x1="{ml}" y1="{y}" x2="{ml+pw}" y2="{y}" stroke="#e5e7eb" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{ml-8}" y="{y+4}" text-anchor="end" font-size="10" fill="#4b5563">{val:.3f}</text>')

    # X ticks (categorical evenly spaced for 100..100k)
    xs = [ml + (pw * i / max(1, len(scales) - 1)) for i in range(len(scales))]
    for x, s in zip(xs, scales):
        parts.append(f'<text x="{x}" y="{mt+ph+20}" text-anchor="middle" font-size="10" fill="#4b5563">{s:,}</text>')
    parts.append(f'<text x="{ml+pw/2}" y="{h-15}" text-anchor="middle" font-size="12" fill="#111827">Database Records (N)</text>')
    parts.append(f'<text x="18" y="{mt+ph/2}" text-anchor="middle" font-size="12" fill="#111827" transform="rotate(-90 18 {mt+ph/2})">p95 Latency (ms / record)</text>')

    for idx, cfg in enumerate(configs):
        pts = []
        for x, s in zip(xs, scales):
            val = data.get((s, cfg), 0.0)
            y = mt + ph - (val / max_y) * ph
            pts.append(f"{x:.1f},{y:.1f}")
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{colors[cfg]}"/>')
        parts.append(f'<polyline fill="none" stroke="{colors[cfg]}" stroke-width="2" points="{" ".join(pts)}"/>')
        ly = mt + 20 + idx * 22
        parts.append(f'<rect x="{ml+pw+15}" y="{ly-9}" width="14" height="4" fill="{colors[cfg]}"/>')
        parts.append(f'<text x="{ml+pw+35}" y="{ly-3}" font-size="11" fill="#111827">{cfg}</text>')

    parts.append("</svg>")
    out_svg.write_text("\n".join(parts))


def plot_rq2_storage(csv_path: Path, out_svg: Path) -> None:
    rows = _read_csv(csv_path)
    scales = [int(r["n_records"]) for r in rows]
    b0_mb = [int(r["b0_db_bytes"]) / (1024 * 1024) for r in rows]
    b2_mb = [int(r["b2_db_bytes"]) / (1024 * 1024) for r in rows]
    max_y = max(b2_mb) * 1.15 if b2_mb else 1.0

    w, h = 680, 380
    ml, mr, mt, mb = 75, 130, 55, 60
    pw, ph = w - ml - mr, h - mt - mb

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="Arial, Helvetica, sans-serif">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{w/2}" y="28" text-anchor="middle" font-size="15" font-weight="bold" fill="#111827">RQ2: SQLite Database Storage Overhead (B0 vs. B2)</text>',
        f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt+ph}" stroke="#374151" stroke-width="1.5"/>',
        f'<line x1="{ml}" y1="{mt+ph}" x2="{ml+pw}" y2="{mt+ph}" stroke="#374151" stroke-width="1.5"/>',
    ]

    for k in range(5):
        val = max_y * k / 4
        y = mt + ph - (ph * k / 4)
        parts.append(f'<line x1="{ml}" y1="{y}" x2="{ml+pw}" y2="{y}" stroke="#e5e7eb" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{ml-8}" y="{y+4}" text-anchor="end" font-size="10" fill="#4b5563">{val:.1f} MB</text>')

    group_w = pw / max(1, len(scales))
    bar_w = min(28, group_w * 0.32)
    for i, (n, v0, v2) in enumerate(zip(scales, b0_mb, b2_mb)):
        cx = ml + (i + 0.5) * group_w
        h0 = (v0 / max_y) * ph
        h2 = (v2 / max_y) * ph
        parts.append(f'<rect x="{cx - bar_w - 2:.1f}" y="{mt+ph-h0:.1f}" width="{bar_w:.1f}" height="{h0:.1f}" fill="#9ca3af"/>')
        parts.append(f'<rect x="{cx + 2:.1f}" y="{mt+ph-h2:.1f}" width="{bar_w:.1f}" height="{h2:.1f}" fill="#2563eb"/>')
        parts.append(f'<text x="{cx:.1f}" y="{mt+ph+20}" text-anchor="middle" font-size="10" fill="#4b5563">{n:,}</text>')

    parts.append(f'<text x="{ml+pw/2}" y="{h-15}" text-anchor="middle" font-size="12" fill="#111827">Database Records (N)</text>')
    parts.append(f'<rect x="{ml+pw+15}" y="{mt+12}" width="12" height="12" fill="#9ca3af"/><text x="{ml+pw+32}" y="{mt+22}" font-size="11">B0 (Raw)</text>')
    parts.append(f'<rect x="{ml+pw+15}" y="{mt+34}" width="12" height="12" fill="#2563eb"/><text x="{ml+pw+32}" y="{mt+44}" font-size="11">B2 (Full TCP)</text>')
    parts.append("</svg>")
    out_svg.write_text("\n".join(parts))


def generate_all_plots(output_dir: Path) -> list[Path]:
    figs = []
    rq1_csv = output_dir / "rq1_results.csv"
    if rq1_csv.exists():
        p = output_dir / "fig1_rq1_detection_heatmap.svg"
        plot_rq1_heatmap(rq1_csv, p)
        figs.append(p)
    verify_csv = output_dir / "rq2_verify_scaling.csv"
    if verify_csv.exists():
        p = output_dir / "fig2_rq2_verify_latency.svg"
        plot_rq2_verify_latency(verify_csv, p)
        figs.append(p)
    storage_csv = output_dir / "rq2_storage.csv"
    if storage_csv.exists():
        p = output_dir / "fig3_rq2_storage_overhead.svg"
        plot_rq2_storage(storage_csv, p)
        figs.append(p)
    return figs
