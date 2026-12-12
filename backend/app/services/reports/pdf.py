"""Mission report PDF (reportlab). The coverage map is vector graphics drawn
from the AOI, geofences and recorded trajectories — no map tiles, so it
works offline."""
from __future__ import annotations

import math
from xml.sax.saxutils import escape
from datetime import datetime
from pathlib import Path

from reportlab.graphics.charts.legends import LineLegend
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Line, PolyLine, Polygon as RLPolygon, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.reports.collect import LocalProjection

NAVY = colors.HexColor("#1f2a44")
BLUE = colors.HexColor("#1672d9")
PALETTE = [colors.HexColor(c) for c in ("#1672d9", "#e8590c", "#2f9e44", "#ae3ec9", "#f08c00", "#0c8599", "#c2255c", "#5c7cfa")]
ZONE = {"inclusion": (colors.HexColor("#2f9e44"), 0.08), "exclusion": (colors.HexColor("#f08c00"), 0.18), "nfz": (colors.HexColor("#e03131"), 0.18)}

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_ss["Heading1"], textColor=NAVY, fontSize=18, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=_ss["Heading2"], textColor=NAVY, fontSize=13, spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("b", parent=_ss["BodyText"], fontSize=9, leading=12)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#5a6275"))


def _fmt_t(t: float | None) -> str:
    if t is None:
        return "—"
    t = max(0.0, t)
    return f"{int(t // 3600):d}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}"


def _v(x, unit: str = "", nd: int = 1) -> str:
    if x is None:
        return "not recorded"
    return f"{x:.{nd}f}{unit}" if isinstance(x, (int, float)) else str(x)


def _table(rows: list[list], widths: list[float], header: bool = True) -> Table:
    t = Table([[Paragraph(escape(str(c)), SMALL if i else ParagraphStyle("th", parent=SMALL, textColor=colors.white, fontName="Helvetica-Bold"))
                for c in r] for i, r in enumerate(rows)] if header else rows, colWidths=widths, repeatRows=1 if header else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d7dbe3")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f6fa")])]
    if header:
        st.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    t.setStyle(TableStyle(st))
    return t


def coverage_drawing(cov: dict, drones: list[dict], width: float = 170 * mm, height: float = 110 * mm) -> Drawing:
    d = Drawing(width, height)
    pts_ll: list[tuple[float, float]] = []
    if cov.get("aoi"):
        pts_ll += [tuple(c) for c in cov["aoi"]["coordinates"][0]]
    for tr in cov["trajectories"].values():
        pts_ll += [tuple(p) for p in tr]
    if not pts_ll:
        d.add(String(width / 2, height / 2, "No area or trajectory recorded", textAnchor="middle", fontSize=10, fillColor=colors.grey))
        return d
    lon0 = sum(p[0] for p in pts_ll) / len(pts_ll)
    lat0 = sum(p[1] for p in pts_ll) / len(pts_ll)
    proj = LocalProjection(lat0, lon0)
    xy = [proj.xy(*p) for p in pts_ll]
    minx, maxx = min(p[0] for p in xy), max(p[0] for p in xy)
    miny, maxy = min(p[1] for p in xy), max(p[1] for p in xy)
    pad = 6 * mm
    span = max(maxx - minx, maxy - miny, 1.0)
    k = min((width - 2 * pad) / max(maxx - minx, 1e-6), (height - 2 * pad - 8 * mm) / max(maxy - miny, 1e-6)) if span else 1

    def to(lon: float, lat: float) -> tuple[float, float]:
        x, y = proj.xy(lon, lat)
        return pad + (x - minx) * k, pad + 8 * mm + (y - miny) * k

    def flat(coords) -> list[float]:
        out: list[float] = []
        for c in coords:
            out += list(to(c[0], c[1]))
        return out

    for g in cov.get("geofences", []):
        col, alpha = ZONE.get(g["type"], (colors.grey, 0.1))
        try:
            ring = g["geometry"]["coordinates"][0]
        except (KeyError, IndexError, TypeError):
            continue
        fill = colors.Color(col.red, col.green, col.blue, alpha=alpha)
        d.add(RLPolygon(flat(ring), fillColor=fill, strokeColor=col, strokeWidth=0.6))
    if cov.get("aoi"):
        d.add(RLPolygon(flat(cov["aoi"]["coordinates"][0]), fillColor=colors.Color(0.09, 0.45, 0.85, alpha=0.08), strokeColor=BLUE,
                        strokeWidth=1.2, strokeDashArray=[4, 2]))
    names = {x["drone_id"]: x["name"] for x in drones}
    for i, (did, tr) in enumerate(cov["trajectories"].items()):
        if len(tr) > 1:
            d.add(PolyLine(flat(tr), strokeColor=PALETTE[i % len(PALETTE)], strokeWidth=1.1))
    # scale bar
    bar_m = 10 ** math.floor(math.log10(max(span / 4, 1)))
    d.add(Line(pad, pad, pad + bar_m * k, pad, strokeColor=colors.black, strokeWidth=1.5))
    d.add(String(pad, pad + 2, f"{bar_m:g} m", fontSize=7))
    lg = LineLegend()
    lg.x, lg.y, lg.fontSize, lg.columnMaximum, lg.alignment = width - 60 * mm, height - 2 * mm, 7, 4, "right"
    lg.colorNamePairs = [(PALETTE[i % len(PALETTE)], names.get(did, did[:8])) for i, did in enumerate(cov["trajectories"])][:8]
    d.add(lg)
    return d


def battery_drawing(battery: list[dict], drones: list[dict], width: float = 170 * mm, height: float = 60 * mm) -> Drawing:
    d = Drawing(width, height)
    series = [[(p["t"], p["soc"]) for p in b["points"]] for b in battery if len(b["points"]) > 1]
    if not series:
        d.add(String(width / 2, height / 2, "No battery telemetry recorded", textAnchor="middle", fontSize=10, fillColor=colors.grey))
        return d
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 12 * mm, 10 * mm, width - 20 * mm, height - 16 * mm
    lp.data = series
    for i in range(len(series)):
        lp.lines[i].strokeColor = PALETTE[i % len(PALETTE)]
        lp.lines[i].strokeWidth = 1
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax, lp.yValueAxis.valueStep = 0, 100, 20
    lp.xValueAxis.labelTextFormat = lambda v: _fmt_t(v)[:-2]
    lp.xValueAxis.labels.fontSize = lp.yValueAxis.labels.fontSize = 7
    d.add(lp)
    d.add(String(2 * mm, height - 4 * mm, "Battery % vs mission time", fontSize=7.5))
    return d


def render(doc: dict, path: Path) -> None:
    s = doc["summary"]
    sim = s["data_source"] in ("simulation", "demo")
    banner = {"simulation": "SIMULATION DATA — not a real flight", "demo": "DEMO (kinematic) DATA — not a real flight",
              "hardware": "Real aircraft data", "mixed": "MIXED: simulated and real drones", "none": "No drone data"}[s["data_source"]]

    def on_page(c, d):
        c.saveState()
        c.setFont("Helvetica", 7)
        c.setFillColor(colors.HexColor("#5a6275"))
        c.drawString(15 * mm, 10 * mm, f"Drone MatrX mission report · {s['name']} · report {doc['report_id'][:8]} · generated {doc['generated_at'][:19]}Z")
        c.drawRightString(195 * mm, 10 * mm, f"Page {d.page}")
        if sim:
            c.setFillColor(colors.HexColor("#e8590c"))
            c.drawRightString(195 * mm, 287 * mm, banner)
        c.restoreState()

    story: list = [Paragraph(f"Mission report — {escape(str(s['name']))}", H1), Paragraph(banner, ParagraphStyle("bn", parent=BODY,
                   textColor=colors.HexColor("#e8590c") if sim else NAVY, fontName="Helvetica-Bold")), Spacer(1, 4)]
    if "summary" in doc["sections"]:
        story += [Paragraph("1. Mission summary", H2), _table([["Field", "Value"],
                  ["Mission ID", s["mission_id"]], ["Mission name", s["name"]], ["Type / mode", f"{s['type']} / {s['execution_mode']}"],
                  ["Status", s["status"]], ["Start (UTC)", s["start"]], ["End (UTC)", s["end"]], ["Duration", _fmt_t(s["duration_s"])],
                  ["Drones", s["drone_count"]], ["Detections", s["detection_count"]], ["Timeline events", s["incident_count"]]], [45 * mm, 125 * mm])]
    if doc.get("coverage") is not None:
        c = doc["coverage"]
        story += [Paragraph("2. Coverage map", H2), coverage_drawing(c, doc["drones"]),
                  Paragraph(f"AOI {_v(c['aoi_area_m2'], ' m²', 0)} · covered {_v(c['covered_area_m2'], ' m²', 0)} "
                            f"({_v(c['coverage_pct'], '%')}) · swath {_v(c['swath_m'], ' m')}"
                            + (f" ({c['swath_source']})" if c["swath_source"] else "") + ". Dashed blue: AOI; green/orange/red: inclusion/exclusion/no-fly zones.",
                            SMALL)]
    if "drones" in doc["sections"]:
        rows = [["Drone", "Source", "Flight time", "Distance", "Max alt", "Battery start→end (used)", "Gaps", "Status"]]
        for d in doc["drones"]:
            rows.append([d["name"], d["source"], _fmt_t(d["flight_duration_s"]) if d["flight_duration_s"] is not None else "not recorded",
                         _v(d["distance_m"], " m", 0), _v(d["max_altitude_m"], " m"),
                         "not recorded" if d["battery_start_pct"] is None else f"{d['battery_start_pct']:.0f}% → {d['battery_end_pct']:.0f}% ({d['battery_used_pct']:.0f}%)",
                         d["telemetry_gaps"], d["status"]])
        story += [Paragraph("3. Per-drone statistics", H2), _table(rows, [24 * mm, 18 * mm, 18 * mm, 18 * mm, 15 * mm, 38 * mm, 11 * mm, 28 * mm])]
    if "detections" in doc["sections"]:
        story += [Paragraph(f"4. Detection log ({len(doc['detections'])})", H2)]
        if doc["detections"]:
            names = {d["drone_id"]: d["name"] for d in doc["drones"]}
            rows = [["Time", "Label", "Conf.", "Drone", "Location", "Source", "Review"]] + [
                [_fmt_t(x["t"]), x["label"], f"{x['confidence'] * 100:.0f}%", names.get(x["drone_id"], "—"),
                 f"{x['latitude']:.6f}, {x['longitude']:.6f}" if x["latitude"] is not None else f"none ({x['location_error'] or 'not provided'})",
                 x["provider"], x["review_status"]] for x in doc["detections"]]
            story.append(_table(rows, [18 * mm, 22 * mm, 12 * mm, 22 * mm, 46 * mm, 28 * mm, 22 * mm]))
        else:
            story.append(Paragraph("No detections were recorded for this mission.", BODY))
    if "incidents" in doc["sections"]:
        names = {d["drone_id"]: d["name"] for d in doc["drones"]}
        story += [Paragraph(f"5. Incident timeline ({len(doc['incidents'])})", H2)]
        if doc["incidents"]:
            rows = [["Time", "Severity", "Event", "Drone", "Detail"]] + [
                [_fmt_t(i["t"]), i["severity"], i["kind"] + (" (derived)" if i["derived"] else ""), names.get(i["drone_id"], "—"), i["message"]]
                for i in doc["incidents"]]
            story.append(_table(rows, [18 * mm, 16 * mm, 32 * mm, 22 * mm, 82 * mm]))
            story.append(Paragraph("Derived events are computed from telemetry (altitude crossing 2 m, battery thresholds, gaps over 3.5 s).", SMALL))
        else:
            story.append(Paragraph("No events were recorded.", BODY))
    if "battery" in doc["sections"]:
        story += [Paragraph("6. Battery log", H2), battery_drawing(doc["battery"], doc["drones"])]
        low = [i for b in doc["battery"] for i in b["low_battery_events"]]
        story.append(Paragraph(f"Low-battery events: {len(low)}. Recovery / charging events: "
                               f"{sum(len(b['recovery_events']) for b in doc['battery'])}.", SMALL))
    if doc["missing"]:
        story += [Paragraph("Data not available", H2)] + [Paragraph("• " + escape(str(m)), SMALL) for m in doc["missing"]]
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=16 * mm,
                      title=f"Mission report {s['name']}", author="Drone MatrX").build(story, onFirstPage=on_page, onLaterPages=on_page)


__all__ = ["render", "coverage_drawing", "battery_drawing", "datetime", "KeepTogether", "PageBreak"]
