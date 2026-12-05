"""Sinh Power BI Project powerbi/BusOps/ (BusOps.pbip, mô hình TMDL, báo cáo PBIR) từ các CSV trong powerbi/.

Chạy: python powerbi/build_pbip.py            -> FolderPath = giá trị mặc định trung tính (C:\\bus-sim\\powerbi\\)
      python powerbi/build_pbip.py --local    -> FolderPath = đường dẫn thật của thư mục powerbi/ trên máy này
Power Query không nhận đường dẫn tương đối, nên FolderPath phải là đường dẫn tuyệt đối. Bản commit giữ giá trị
mặc định; dùng --local (hoặc Transform data -> Edit parameters) trên máy của mình và đừng commit giá trị đó.
"""
import json
import shutil
import sys
import uuid
from pathlib import Path

import pandas as pd

PBI = Path(__file__).resolve().parent
PROJ = PBI / "BusOps"
DEFAULT_FOLDER = "C:\\bus-sim\\powerbi\\"
THEME = "CY24SU10"
NS = uuid.UUID("6f1c2a6e-1b7e-4a51-9d0e-6b2f0c1d2e3f")
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric"

TABLES = ["fact_trips", "fact_hourly", "dim_route", "dim_calendar", "forecast", "schedule_proposal",
          "shift_comparison", "driver_pool", "fleet_options", "forecast_metrics", "phase1",
          "glossary"]
DATE_COLS = {"date", "week_start"}
# Quan hệ (bảng nhiều, cột) -> (bảng một, cột); xem MODEL.md.
RELS = [(t, "date", "dim_calendar", "date") for t in
        ("fact_trips", "fact_hourly", "forecast", "schedule_proposal", "shift_comparison")] + \
       [(t, "route_id", "dim_route", "route_id") for t in
        ("fact_trips", "fact_hourly", "forecast", "schedule_proposal")]
HIDDEN = {(t, c) for t, c, _, _ in RELS}

# (bảng, tên, DAX, định dạng)
MEASURES = [
    ("fact_trips", "Total Passengers", "SUM ( fact_trips[passengers] )", "#,0"),
    ("fact_trips", "Seats Offered", "SUM ( fact_trips[capacity] )", "#,0"),
    ("fact_trips", "Load Factor", "DIVIDE ( [Total Passengers], [Seats Offered] )", "0.0%"),
    ("fact_trips", "On-time %", "AVERAGE ( fact_trips[on_time] )", "0.0%"),
    ("fact_trips", "Left Behind", "SUM ( fact_trips[left_behind] )", "#,0"),
    ("fact_trips", "Left Behind per Day", "DIVIDE ( [Left Behind], DISTINCTCOUNT ( fact_trips[date] ) )", "#,0"),
    ("fact_trips", "Revenue", "SUM ( fact_trips[revenue_vnd] )", "#,0"),
    # Tuần cuối lịch sử (30/11) chỉ có 1 ngày: để trống tuần thiếu ngày cho đường doanh thu tuần khỏi rơi.
    ("fact_trips", "Weekly Revenue", "IF ( DISTINCTCOUNT ( fact_trips[date] ) = 7, [Revenue] )", "#,0"),
    ("fact_hourly", "Total Demand", "SUM ( fact_hourly[demand] )", "#,0"),
    ("forecast", "Forecast Demand", "SUM ( forecast[forecast_demand] )", "#,0"),
    ("schedule_proposal", "Trips Current", "SUM ( schedule_proposal[trips_current] )", "#,0"),
    ("schedule_proposal", "Trips Proposed", "SUM ( schedule_proposal[trips_proposed] )", "#,0"),
    # shift_comparison có 2 ngày (T3, CN): lấy trung bình theo ngày, không cộng dồn.
    ("shift_comparison", "Drivers Needed",
     "AVERAGEX ( VALUES ( shift_comparison[date] ), CALCULATE ( SUM ( shift_comparison[drivers] ) ) )", "#,0"),
    ("shift_comparison", "Cost per Day",
     "AVERAGEX ( VALUES ( shift_comparison[date] ), CALCULATE ( SUM ( shift_comparison[cost] ) ) )", "#,0.0"),
    ("shift_comparison", "OT Hours per Driver", "AVERAGE ( shift_comparison[ot_hours_per_driver_month] )", "#,0.0"),
    ("forecast_metrics", "MAPE %", "AVERAGE ( forecast_metrics[mape_pct] )", "0.0"),
    # Câu chuyện: cao điểm so với thấp điểm.
    ("fact_trips", "Peak Load Factor", "CALCULATE ( [Load Factor], fact_trips[hour] IN { 6, 7, 8, 16, 17, 18 } )",
     "0%"),
    ("fact_trips", "Off-peak Load Factor",
     "CALCULATE ( [Load Factor], NOT fact_trips[hour] IN { 6, 7, 8, 16, 17, 18 } )", "0%"),
    ("fact_trips", "On-time % at Peak", "CALCULATE ( [On-time %], fact_trips[hour] IN { 6, 7, 8, 16, 17, 18 } )",
     "0%"),
    ("fact_hourly", "Left Behind per Day (Hourly)",
     "DIVIDE ( SUM ( fact_hourly[left_behind] ), DISTINCTCOUNT ( fact_hourly[date] ) )", "#,0"),
    # Kết quả kịch bản (bảng phase1, fleet_options): không lọc theo tuyến/ngày.
    *[("phase1", name, f'CALCULATE ( SUM ( phase1[{col}] ), phase1[scenario] = "{sc}" )', fmt)
      for name, col, sc, fmt in [("Left Behind Today", "left_behind_per_day", "hien_trang", "#,0"),
                                 ("Left Behind Phase 1", "left_behind_per_day", "giai_doan_1", "#,0"),
                                 ("Driver Cost Phase 1", "cost_per_day", "giai_doan_1", "#,0.0"),
                                 ("Driver Pool Phase 1", "driver_pool", "giai_doan_1", "#,0"),
                                 ("OT Phase 1", "ot_hours_per_driver_month", "giai_doan_1", "#,0"),
                                 ("Transfers Phase 1", "transfers_per_day", "giai_doan_1", "#,0")]],
    ("fleet_options", "Left Behind per Day (Option)", "SUM ( fleet_options[left_behind_per_day] )", "#,0"),
    ("fleet_options", "Capex (bn VND)", "DIVIDE ( SUM ( fleet_options[capex_vnd_estimate] ), 1e9 )", "#,0"),
    # Màu cột: hiện trạng = đỏ (vấn đề), phương án đề xuất = xanh ngọc, còn lại xám.
    ("fleet_options", "Option Colour", 'SWITCH ( SELECTEDVALUE ( fleet_options[option] ), '
     '"0_hien_tai_lich_co_dinh", "#D64550", "a_dieu_xe_giua_tuyen", "#1A9E8F", "#8C99AD" )', None),
    ("shift_comparison", "Plan Colour", 'SWITCH ( SELECTEDVALUE ( shift_comparison[plan] ), '
     '"1_hien_trang", "#D64550", "3_toi_uu", "#1A9E8F", "#8C99AD" )', None),
]


def tag(*parts):
    return str(uuid.uuid5(NS, "/".join(parts)))


def col_type(s, name):
    """(kiểu M, dataType TMDL, formatString)"""
    if name in DATE_COLS:
        return "type date", "dateTime", "yyyy-mm-dd"
    v = s.dropna()
    if pd.api.types.is_numeric_dtype(s):
        if len(v) and (v == v.round()).all() and not name.endswith(("_pct", "_rate")) and "load_factor" not in name:
            return "Int64.Type", "int64", "#,0"
        return "type number", "double", None
    return "type text", "string", None


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def table_tmdl(name):
    df = pd.read_csv(PBI / f"{name}.csv", encoding="utf-8-sig")
    out = [f"table {name}", f"\tlineageTag: {tag(name)}"]
    if name == "dim_calendar":
        out.append("\tdataCategory: Time")
    out.append("")
    for t, m, dax, fmt in MEASURES:
        if t == name:
            out += [f"\tmeasure '{m}' = {dax}"] + ([f"\t\tformatString: {fmt}"] if fmt else []) + \
                   [f"\t\tlineageTag: {tag(name, 'm', m)}", ""]
    types = []
    for c in df.columns:
        mtype, dtype, fmt = col_type(df[c], c)
        types.append(f'{{"{c}", {mtype}}}')
        out += [f"\tcolumn {c}", f"\t\tdataType: {dtype}"]
        if name == "dim_calendar" and c == "date":
            out.append("\t\tisKey")
        if fmt:
            out.append(f"\t\tformatString: {fmt}")
        if (name, c) in HIDDEN:
            out.append("\t\tisHidden")
        out += [f"\t\tlineageTag: {tag(name, c)}", "\t\tsummarizeBy: none", f"\t\tsourceColumn: {c}"]
        if name == "dim_calendar" and c == "weekday_name":
            out.append("\t\tsortByColumn: weekday")
        key = c[:-6] if c.endswith("_label") else c
        if f"{key}_order" in df.columns and c != f"{key}_order":   # sắp theo thứ tự câu chuyện, không theo ABC
            out.append(f"\t\tsortByColumn: {key}_order")
        out.append("")
    m = ["let",
         f'    Source = Csv.Document(File.Contents(FolderPath & "{name}.csv"), '
         '[Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
         "    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),",
         f'    Typed = Table.TransformColumnTypes(Promoted, {{{", ".join(types)}}}, "en-US")',
         "in",
         "    Typed"]
    out += [f"\tpartition {name} = m", "\t\tmode: import", "\t\tsource ="] + [f"\t\t\t\t{x}" for x in m] + [""]
    return "\n".join(out)


def semantic_model(folder):
    sm = PROJ / "BusOps.SemanticModel"
    write(sm / "definition.pbism", json.dumps({
        "$schema": f"{SCHEMA}/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2", "settings": {}}, indent=2))
    d = sm / "definition"
    write(d / "database.tmdl", "database\n\tcompatibilityLevel: 1567\n")
    write(d / "model.tmdl", "\n".join(
        ["model Model", "\tculture: en-US", "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
         "\tsourceQueryCulture: en-US", "\tdataAccessOptions", "\t\tlegacyRedirects", "\t\treturnErrorValuesAsNull",
         ""] + [f"ref table {t}" for t in TABLES] + [""]))
    write(d / "expressions.tmdl",
          f'expression FolderPath = "{folder}" meta [IsParameterQuery = true, Type = "Text", '
          f'IsParameterQueryRequired = true]\n\tlineageTag: {tag("FolderPath")}\n\n'
          "\tannotation PBI_ResultType = Text\n")
    write(d / "relationships.tmdl", "\n".join(
        f"relationship {tag('rel', t, c)}\n\tfromColumn: {t}.{c}\n\ttoColumn: {t1}.{c1}\n"
        for t, c, t1, c1 in RELS))
    for t in TABLES:
        write(d / "tables" / f"{t}.tmdl", table_tmdl(t))


# ---------- báo cáo PBIR ----------
# Màu dùng nhất quán: xám = hiện trạng/thực tế, xanh ngọc = giải pháp/dự báo, đỏ san hô = vấn đề, cam = rủi ro.
NAVY, SLATE, TEAL, CORAL, AMBER, INK = "#1F3A5F", "#8C99AD", "#1A9E8F", "#D64550", "#E0902B", "#1F2A44"
MUTED, PAGE_BG, BORDER = "#5B6577", "#EEF2F7", "#DDE3EC"
PEAK_HOURS = (6, 7, 8, 16, 17, 18)
CUSTOM_THEME = "BusOpsTheme.json"


def lit(v):
    return {"expr": {"Literal": {"Value": v}}}


def color(c):
    return {"solid": {"color": lit(f"'{c}'")}}


def field(kind, table, prop):
    return {kind: {"Expression": {"SourceRef": {"Entity": table}}, "Property": prop}}


def proj(kind, table, prop, name=None):
    p = {"field": field(kind, table, prop), "queryRef": f"{table}.{prop}", "nativeQueryRef": prop}
    if name:
        p["displayName"] = name
    return p


M = lambda t, p, n=None: proj("Measure", t, p, n)
C = lambda t, p, n=None: proj("Column", t, p, n)


def visual(name, x, y, w, h, vtype, roles=None, title=None, objects=None, vco=None, sort=None, z=0):
    v = {"visualType": vtype}
    if roles:
        v["query"] = {"queryState": {r: {"projections": ps} for r, ps in roles.items()}}
        if sort:
            v["query"]["sortDefinition"] = {"sort": [{"field": field("Column", *sort), "direction": "Ascending"}],
                                            "isDefaultSort": True}
    if objects:
        v["objects"] = objects
    vco = dict(vco or {})
    if title:
        vco["title"] = [{"properties": {"show": lit("true"), "text": lit(f"'{title}'")}}]
    if vco:
        v["visualContainerObjects"] = vco
    return name, {"$schema": f"{SCHEMA}/item/report/definition/visualContainer/2.2.0/schema.json", "name": name,
                  "position": {"x": x, "y": y, "z": z, "width": w, "height": h}, "visual": v}


def run(text, size=10, bold=False, col=INK):
    st = {"fontSize": f"{size}pt", "color": col}
    if bold:
        st["fontWeight"] = "bold"
    return {"value": text, "textStyle": st}


def textbox(name, x, y, w, h, paragraphs, bg=None, z=0):
    """paragraphs: list các đoạn, mỗi đoạn là list run()."""
    vco = {"border": [{"properties": {"show": lit("false")}}],
           "background": [{"properties": {"show": lit("true" if bg else "false"),
                                          "color": color(bg or "#FFFFFF"), "transparency": lit("0D")}}]}
    paras = [{"textRuns": r} for r in paragraphs] or [{"textRuns": [{"value": ""}]}]
    return visual(name, x, y, w, h, "textbox", vco=vco, z=z,
                  objects={"general": [{"properties": {"paragraphs": paras}}]})


def header(p, kicker, headline, slicers=True):
    """Dải tiêu đề: dòng nhỏ cho biết đang ở bước nào của câu chuyện, dòng lớn là kết luận của trang."""
    w = 800 if slicers else 1280
    out = [textbox(f"{p}band", 0, 0, 1280, 92, [], bg=NAVY),
           textbox(f"{p}head", 16, 4, w - 24, 86, [[run(kicker, 9, True, "#9FB7D6")],
                                                    [run(headline, 15, True, "#FFFFFF")]], z=1)]
    if slicers:
        out += [visual(f"{p}route", 816, 10, 176, 74, "slicer", {"Values": [C("dim_route", "route_id", "Route")]},
                       objects={"data": [{"properties": {"mode": lit("'Dropdown'")}}]}, z=2),
                visual(f"{p}date", 1004, 10, 260, 74, "slicer", {"Values": [C("dim_calendar", "date", "Date")]},
                       objects={"data": [{"properties": {"mode": lit("'Between'")}}]}, z=2)]
    return out


def card(name, x, y, w, ref, title, col, h=110):
    return visual(name, x, y, w, h, "card", {"Values": [M(*ref)]}, title, objects={
        "labels": [{"properties": {"color": color(col), "fontSize": lit("30D"), "labelDisplayUnits": lit("1D")}}],
        "categoryLabels": [{"properties": {"show": lit("false")}}]})


def chart_fmt(labels=True, legend=False, fill_measure=None):
    o = {"categoryAxis": [{"properties": {"showAxisTitle": lit("false")}}],
         "valueAxis": [{"properties": {"show": lit("false" if labels else "true"), "showAxisTitle": lit("false")}}],
         "labels": [{"properties": {"show": lit("true" if labels else "false")}}],
         "legend": [{"properties": {"show": lit("true" if legend else "false"), "position": lit("'Top'")}}]}
    if fill_measure:   # tô màu từng cột theo measure trả về mã màu (làm nổi bật hiện trạng và phương án chọn)
        o["dataPoint"] = [{"properties": {"fill": {"solid": {"color": {"expr": field("Measure", *fill_measure)}}}},
                           "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}}]
    return o


NO_TOTALS = {"total": [{"properties": {"totals": {"expr": {"Literal": {"Value": "false"}}}}}]}


def target_line(value, label, shade=True):
    """Đường mục tiêu nằm ngang trên biểu đồ cột/đường; tô vùng vượt mục tiêu."""
    props = {"show": lit("true"), "value": lit(f"{value}D"), "displayName": lit(f"'{label}'"),
             "lineColor": color(AMBER), "style": lit("'dashed'"), "transparency": lit("0D"),
             "dataLabelShow": lit("true"), "dataLabelColor": color(AMBER), "dataLabelText": lit("'Name'"),
             "dataLabelHorizontalPosition": lit("'right'"), "dataLabelVerticalPosition": lit("'above'")}
    if shade:
        props["shadeArea"] = lit("'after'")
    return {"y1AxisReferenceLine": [{"properties": props, "selector": {"id": "1"}}]}


def no_subtotals():
    return {"subTotals": [{"properties": {"rowSubtotals": lit("false"), "columnSubtotals": lit("false")}}]}


def heat(measure_ref):
    raw = lambda v: {"Literal": {"Value": v}}   # trong FillRule màu là Literal trần, không bọc "expr"
    rule = {"linearGradient2": {"min": {"color": raw("'#F4F6F9'")}, "max": {"color": raw(f"'{CORAL}'")},
                                "nullColoringStrategy": {"strategy": raw("'asZero'")}}}
    return {"values": [{"properties": {"backColor": {"solid": {"color": {"expr": {
        "FillRule": {"Input": field("Measure", *measure_ref), "FillRule": rule}}}}}},
        "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}],
                     "metadata": ".".join(measure_ref)}}]}


def facts():
    """Số liệu cho tiêu đề kết luận, tính từ chính các CSV để chữ luôn khớp với hình."""
    rd = lambda n: pd.read_csv(PBI / f"{n}.csv", encoding="utf-8-sig")
    fo, p1 = rd("fleet_options").set_index("option"), rd("phase1").set_index("scenario")
    fm, tr = rd("forecast_metrics"), rd("fact_trips")
    peak = tr[tr.hour.isin(PEAK_HOURS)]
    cell = peak[peak.route_id.isin(["R01", "R02"])].groupby(["route_id", "hour"])[["passengers", "capacity"]].sum()
    lf = cell.passengers / cell.capacity
    mape = fm[fm.route_id == "TOTAL"].set_index("model").mape_pct
    cur, ph1 = p1.loc["hien_trang"], p1.loc["giai_doan_1"]
    f = dict(lb_now=int(cur.left_behind_per_day), lb_p1=int(ph1.left_behind_per_day),
             cut=round(100 * (1 - ph1.left_behind_per_day / cur.left_behind_per_day)),
             cost_now=cur.cost_per_day, cost_cut=round(100 * (1 - ph1.cost_per_day / cur.cost_per_day)),
             pool_now=int(cur.driver_pool), pool_p1=int(ph1.driver_pool), ot_now=round(cur.ot_hours_per_driver_month),
             lf_lo=round(100 * lf.min()), lf_hi=round(100 * lf.max()), ontime_peak=round(100 * peak.on_time.mean()),
             mape_sel=mape["sarimax_rain_unknown"], mape_naive=mape["seasonal_naive"],
             buy=int(fo.loc["b_them_xe_R01_R02", "extra_vehicles"]),
             buy_capex=fo.loc["b_them_xe_R01_R02", "capex_vnd_estimate"] / 1e9,
             lb_buy=int(fo.loc["b_them_xe_R01_R02", "left_behind_per_day"]),
             big_capex=fo.loc["c_xe_lon_R01_R02", "capex_vnd_estimate"] / 1e9,
             transfers=fo.loc["a_dieu_xe_giua_tuyen", "transfers_per_day"])
    f["hire"] = f["pool_p1"] - f["pool_now"]
    return f


def pages(f):
    n = lambda v: f"{v:,.0f}"
    plan_chart = lambda p, k, x, m, t, extra=None: visual(
        f"{p}{k}", x, 234, 400, 230, "clusteredColumnChart",
        {"Category": [C("shift_comparison", "plan_label", "Rota")], "Y": [M("shift_comparison", m)]}, t,
        objects={**chart_fmt(fill_measure=("shift_comparison", "Plan Colour")), **(extra or {})},
        sort=("shift_comparison", "plan_label"))
    option_bar = lambda p, k, x, y, w, h, m, label, t: visual(
        f"{p}{k}", x, y, w, h, "clusteredBarChart",
        {"Category": [C("fleet_options", "option_label", "Option")], "Y": [M("fleet_options", m, label)]}, t,
        objects=chart_fmt(fill_measure=("fleet_options", "Option Colour")), sort=("fleet_options", "option_label"))

    summary = lambda p: header(
        p, "BUS OPERATIONS REVIEW  ·  STEP 1 OF 5: THE ANSWER  ·  SIMULATED DATA",
        f"At the peaks, full buses leave about {n(f['lb_now'])} passengers behind every day. A better driver rota "
        f"plus sharing buses across routes cuts that by {f['cut']}% without buying a single bus.", slicers=False) + [
        card(f"{p}k1", 24, 108, 296, ("phase1", "Left Behind Today"), "Passengers left behind per day, today", CORAL),
        card(f"{p}k2", 336, 108, 296, ("phase1", "Left Behind Phase 1"),
             f"Left behind per day after Phase 1 (-{f['cut']}%)", TEAL),
        card(f"{p}k3", 648, 108, 296, ("phase1", "Driver Cost Phase 1"),
             f"Driver cost per day, Phase 1 (today {f['cost_now']:.1f})", TEAL),
        card(f"{p}k4", 960, 108, 296, ("phase1", "Driver Pool Phase 1"),
             f"Drivers needed, Phase 1 (today {f['pool_now']})", AMBER),
        option_bar(p, "opt", 24, 234, 760, 380, "Left Behind per Day (Option)", "Left behind per day",
                   "Passengers left behind per day under each option (1-7 Dec forecast week)"),
        textbox(f"{p}read", 800, 234, 456, 380, [
            [run("How to read this report", 12, True)],
            [run("Each page answers one question. The dark band at the top gives the answer.", 9, col=MUTED)],
            [run("2  Where does it break? ", 10, True), run("Routes and hours that run full and late.", 10)],
            [run("3  Will demand ease? ", 10, True), run("Forecast for 1-7 Dec and how far to trust it.", 10)],
            [run("4  What can we fix now? ", 10, True), run("A new driver rota plus shared buses.", 10)],
            [run("5  What should we fund? ", 10, True), run("Fleet options, capex and drivers side by side.", 10)],
            [run("Colours: ", 9, True),
             run("red = problem, teal = proposed fix, grey = other, orange = risk.", 9, col=MUTED)],
            [run("Terms and assumptions: ", 9, True), run("see the Glossary page.", 9, col=MUTED)]],
            bg="#FFFFFF"),
        textbox(f"{p}rec", 24, 628, 1232, 76, [
            [run("Recommendation   ", 11, True, TEAL),
             run(f"Start Phase 1 now: optimised rota (split shifts at most 30%) and about {f['transfers']:.0f} bus "
                 f"transfers a day at the peaks. Hire the {f['hire']} extra drivers in waves. Decide on Phase 2 "
                 f"({f['buy']} buses for R01/R02, about {f['buy_capex']:.0f} bn VND) once December demand is "
                 "confirmed.", 10)]], bg="#E3F4F1"),
    ]
    problem = lambda p: header(
        p, "STEP 2 OF 5: WHERE DOES IT BREAK?  ·  JUN-NOV 2026 HISTORY",
        f"The peaks are the problem: R01 and R02 run {f['lf_lo']}-{f['lf_hi']}% full at 6-8h and 16-18h. "
        "That is where passengers are left behind and buses run late.") + [
        card(f"{p}k1", 24, 108, 296, ("fact_trips", "Peak Load Factor"), "Load factor at peak (6-8h, 16-18h)", CORAL),
        card(f"{p}k2", 336, 108, 296, ("fact_trips", "Off-peak Load Factor"), "Load factor off-peak", SLATE),
        card(f"{p}k3", 648, 108, 296, ("fact_trips", "On-time % at Peak"), "On-time departures at peak", CORAL),
        card(f"{p}k4", 960, 108, 296, ("fact_trips", "Left Behind per Day"), "Passengers left behind per day", CORAL),
        visual(f"{p}lf", 24, 234, 820, 250, "pivotTable",
               {"Rows": [C("dim_route", "route_id", "Route")], "Columns": [C("fact_trips", "hour", "Hour")],
                "Values": [M("fact_trips", "Load Factor")]}, "Load factor by route and hour (darker = fuller)",
               objects={**heat(("fact_trips", "Load Factor")), **no_subtotals()}),
        textbox(f"{p}why", 860, 234, 396, 250, [
            [run("Why it matters", 12, True, CORAL)],
            [run("Seats are not short all day: off-peak buses run less than half full. ", 10),
             run("The shortage is a few hours on two routes.", 10, True)],
            [run(f"At the peaks only {f['ontime_peak']}% of buses leave on time, because full buses take longer "
                 "at stops.", 10)],
            [run("So the fix is to move capacity to the peaks, not to add it everywhere.", 10, True)]],
            bg="#FBE9EB"),
        visual(f"{p}lfh", 24, 498, 610, 206, "lineChart",
               {"Category": [C("fact_trips", "hour", "Hour")], "Y": [M("fact_trips", "Load Factor")]},
               "Load factor by hour vs 85% planning target",
               objects={**chart_fmt(labels=False), **target_line(0.85, "Target 85%")}),
        visual(f"{p}oth", 646, 498, 610, 206, "lineChart",
               {"Category": [C("fact_trips", "hour", "Hour")], "Y": [M("fact_trips", "On-time %")]},
               "On-time departures by hour", objects=chart_fmt(labels=False)),
    ]
    demand = lambda p: header(
        p, "STEP 3 OF 5: WILL DEMAND EASE ON ITS OWN?  ·  FORECAST 1-7 DEC",
        "No. December is forecast at the level of late November, so the peak gap will not close by itself. "
        "The forecast is accurate enough to plan on.") + [
        visual(f"{p}line", 24, 108, 740, 596, "lineChart",
               {"Category": [C("dim_calendar", "date", "Date")],
                "Y": [M("fact_hourly", "Total Demand", "Actual"), M("forecast", "Forecast Demand", "Forecast")]},
               "Passengers per day: actual (Jun-Nov) and forecast (1-7 Dec). Dips are Sundays and rain days",
               objects=chart_fmt(labels=False, legend=True)),
        visual(f"{p}mape", 780, 108, 476, 230, "pivotTable",
               {"Rows": [C("forecast_metrics", "model_label", "Model")],
                "Columns": [C("forecast_metrics", "route_id", "Route")],
                "Values": [M("forecast_metrics", "MAPE %", "Error %")]},
               "Forecast error % by model (test 17-30 Nov; lower is better)", objects=no_subtotals()),
        textbox(f"{p}trust", 780, 352, 476, 352, [
            [run("How far to trust the forecast", 12, True, TEAL)],
            [run(f"The chosen model (SARIMAX, rain unknown) is off by {f['mape_sel']:.1f}% for the whole network "
                 f"and 7-10% per route, against {f['mape_naive']:.1f}% for a simple same-day-last-week guess.", 10)],
            [run("It does not know future rain, as in real life. Rainy days will come in 10-30% below the "
                 "forecast.", 10)],
            [run("Planning implication: ", 10, True),
             run("size the timetable and rota on this forecast, and keep a small reserve for rain and events.",
                 10)]], bg="#E3F4F1"),
    ]
    fix = lambda p: header(
        p, "STEP 4 OF 5: WHAT CAN WE FIX NOW, WITHOUT NEW BUSES?  ·  PHASE 1",
        f"An optimised rota sized to hourly need cuts driver cost {f['cost_cut']}% and removes overtime, "
        f"but it needs {f['pool_p1']} drivers instead of {f['pool_now']}.") + [
        card(f"{p}k1", 24, 108, 296, ("phase1", "Driver Cost Phase 1"),
             f"Driver cost per day, Phase 1 (today {f['cost_now']:.1f})", TEAL),
        card(f"{p}k2", 336, 108, 296, ("phase1", "OT Phase 1"),
             f"Overtime h/driver/month (today {f['ot_now']})", TEAL),
        card(f"{p}k3", 648, 108, 296, ("phase1", "Driver Pool Phase 1"), f"Drivers needed (today {f['pool_now']})",
             AMBER),
        card(f"{p}k4", 960, 108, 296, ("phase1", "Transfers Phase 1"), "Bus transfers between routes per day", SLATE),
        plan_chart(p, "drv", 24, "Drivers Needed", "Drivers working per day, by rota"),
        plan_chart(p, "cost", 440, "Cost per Day", "Driver cost per day, by rota (units)"),
        plan_chart(p, "ot", 856, "OT Hours per Driver", "Overtime h per driver per month vs 40 h cap",
                   target_line(40, "Cap 40 h")),
        visual(f"{p}trips", 24, 478, 820, 226, "clusteredColumnChart",
               {"Category": [C("schedule_proposal", "hour", "Hour")],
                "Y": [M("schedule_proposal", "Trips Current", "Current timetable"),
                      M("schedule_proposal", "Trips Proposed", "Proposed timetable")]},
               "Trips by hour: fewer off-peak, more at the peaks (1-7 Dec)",
               objects=chart_fmt(labels=False, legend=True)),
        textbox(f"{p}risk", 860, 478, 396, 226, [
            [run("Risk: hiring", 12, True, AMBER)],
            [run(f"Going from {f['pool_now']} to {f['pool_p1']} drivers means hiring about {f['hire']} people "
                 f"(+{round(100 * f['hire'] / f['pool_now'])}%) in a few months.", 10)],
            [run("How to reduce it: ", 10, True),
             run("hire in waves of about 20; meanwhile move R01/R02 to split shifts first; bring overtime down "
                 "step by step to below 40 h a month as each wave starts.", 10)],
            [run("Rota charts: Tue and Sun average, before sharing buses.", 8, col=MUTED)]], bg="#FDF1E3"),
    ]
    decide = lambda p: header(
        p, "STEP 5 OF 5: WHAT SHOULD WE FUND?  ·  FLEET OPTIONS, 1-7 DEC FORECAST WEEK",
        f"Do Phase 1 now with no capex. If demand keeps growing, Phase 2 buys {f['buy']} buses for R01/R02 "
        f"(about {f['buy_capex']:.0f} bn VND) and takes left-behind passengers down to {f['lb_buy']} a day.",
        slicers=False) + [
        option_bar(p, "lb", 24, 108, 610, 300, "Left Behind per Day (Option)", "Left behind per day",
                   "Passengers left behind per day"),
        option_bar(p, "capex", 646, 108, 610, 300, "Capex (bn VND)", "Capex, bn VND",
                   "Up-front cost (capex, bn VND, assumed bus prices)"),
        visual(f"{p}tbl", 24, 422, 820, 176, "tableEx",
               {"Values": [C("fleet_options", "option_label", "Option"),
                           C("fleet_options", "left_behind_per_day", "Left behind/day"),
                           C("fleet_options", "reduction_pct", "Cut vs today %"),
                           C("fleet_options", "extra_vehicles", "Extra buses"),
                           C("fleet_options", "extra_driver_headcount", "Extra drivers"),
                           C("fleet_options", "transfers_per_day", "Transfers/day"),
                           M("fleet_options", "Capex (bn VND)", "Capex bn VND")]},
               "Options side by side", sort=("fleet_options", "option_label"), objects=NO_TOTALS),
        visual(f"{p}pool", 24, 606, 820, 106, "tableEx",
               {"Values": [C("driver_pool", "level_label", "Driver pool scenario"),
                           C("driver_pool", "working_per_day", "Working/day"),
                           C("driver_pool", "driver_pool", "Pool"),
                           C("driver_pool", "vs_current_103", "vs 103 today"),
                           C("driver_pool", "cost_per_day", "Cost/day")]},
               sort=("driver_pool", "level_label"), objects=NO_TOTALS),
        textbox(f"{p}next", 860, 422, 396, 282, [
            [run("Decision and next steps", 12, True, TEAL)],
            [run("1  Approve Phase 1: ", 10, True), run("new rota and shared buses, no capex.", 10)],
            [run("2  Start hiring in waves ", 10, True), run(f"(about {f['hire']} drivers).", 10)],
            [run("3  Re-run the forecast on December actuals; ", 10, True),
             run(f"if demand keeps growing, approve {f['buy']} buses for R01/R02.", 10)],
            [run(f"Larger buses reach the same result with no extra drivers, but cost about {f['big_capex']:.0f} bn "
                 "VND and need depot checks.", 9, col=MUTED)]], bg="#E3F4F1"),
    ]
    glossary = lambda p: header(
        p, "APPENDIX  ·  GLOSSARY", "What the numbers mean: definitions and assumptions behind every page.",
        slicers=False) + [
        visual(f"{p}tbl", 24, 108, 1232, 596, "tableEx",
               {"Values": [C("glossary", "term", "Term"), C("glossary", "definition", "Definition"),
                           C("glossary", "pages", "Used on page")]}, sort=("glossary", "term"),
               objects={**NO_TOTALS, "values": [{"properties": {"wordWrap": lit("true"), "fontSize": lit("10D")}}],
                        "columnHeaders": [{"properties": {"fontSize": lit("10D"), "bold": lit("true")}}],
                        "columnWidth": [{"properties": {"value": lit(f"{w}D")}, "selector": {"metadata": f"glossary.{c}"}}
                                        for c, w in (("term", 220), ("definition", 860), ("pages", 110))]}),
    ]
    return [("summary", "1 Summary", summary), ("problem", "2 Where it breaks", problem),
            ("demand", "3 Demand outlook", demand), ("fix", "4 Fix now (Phase 1)", fix),
            ("decide", "5 Decision", decide), ("glossary", "Glossary", glossary)]


def theme():
    """Theme riêng: nền trang xám nhạt, thẻ trắng bo góc, cùng một bảng màu cho mọi trang."""
    solid = lambda c: {"solid": {"color": c}}
    return {
        "name": "BusOps",
        "dataColors": [SLATE, TEAL, CORAL, AMBER, NAVY, "#6C8EBF", "#B3BCCB"],
        "background": "#FFFFFF", "foreground": INK, "tableAccent": NAVY,
        "textClasses": {"title": {"fontFace": "Segoe UI Semibold", "fontSize": 11, "color": INK},
                        "label": {"fontFace": "Segoe UI", "fontSize": 9, "color": MUTED},
                        "callout": {"fontFace": "Segoe UI Semibold", "fontSize": 28, "color": INK}},
        "visualStyles": {
            "*": {"*": {"background": [{"show": True, "color": solid("#FFFFFF"), "transparency": 0}],
                        "border": [{"show": True, "color": solid(BORDER), "radius": 10}],
                        "title": [{"show": True, "fontColor": solid(INK), "fontSize": 11,
                                   "fontFamily": "Segoe UI Semibold"}]}},
            "page": {"*": {"background": [{"color": solid(PAGE_BG), "transparency": 0}],
                           "outspace": [{"color": solid(PAGE_BG), "transparency": 0}]}},
        },
    }


NAV_H = 44


def navigator(p):
    """Thanh nút chuyển trang (Page navigator): trang đang xem tự được tô."""
    return visual(f"{p}nav", 24, 100, 1232, 36, "pageNavigator", vco={
        "background": [{"properties": {"show": lit("false")}}], "border": [{"properties": {"show": lit("false")}}]},
        z=3)


def report():
    rp = PROJ / "BusOps.Report"
    write(rp / "definition.pbir", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definitionProperties/2.0.0/schema.json", "version": "4.0",
        "datasetReference": {"byPath": {"path": "../BusOps.SemanticModel"}}}, indent=2))
    d = rp / "definition"
    write(d / "version.json", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"},
        indent=2))
    at = {"visual": "2.2.0", "report": "3.0.0", "page": "2.0.0"}
    write(d / "report.json", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definition/report/3.0.0/schema.json",
        "themeCollection": {"baseTheme": {"name": THEME, "type": "SharedResources", "reportVersionAtImport": at},
                            "customTheme": {"name": CUSTOM_THEME, "type": "RegisteredResources",
                                            "reportVersionAtImport": at}},
        "resourcePackages": [{"name": "SharedResources", "type": "SharedResources",
                              "items": [{"name": THEME, "path": f"BaseThemes/{THEME}.json", "type": "BaseTheme"}]},
                             {"name": "RegisteredResources", "type": "RegisteredResources",
                              "items": [{"name": CUSTOM_THEME, "path": CUSTOM_THEME, "type": "CustomTheme"}]}]},
        indent=2))
    base = rp / "StaticResources" / "SharedResources" / "BaseThemes" / f"{THEME}.json"
    # Theme gốc của Power BI, chép một lần từ thư mục cài Desktop (WebView2Resources/.../BASETHEMES) và commit.
    assert base.exists(), f"thiếu theme {base}"
    write(rp / "StaticResources" / "RegisteredResources" / CUSTOM_THEME, json.dumps(theme(), indent=2))
    pg = pages(facts())
    write(d / "pages" / "pages.json", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p for p, _, _ in pg], "activePageName": pg[0][0]}, indent=2))
    for pid, disp, build in pg:
        pd_ = d / "pages" / pid
        write(pd_ / "page.json", json.dumps({
            "$schema": f"{SCHEMA}/item/report/definition/page/2.0.0/schema.json", "name": pid,
            "displayName": disp, "displayOption": "FitToPage", "height": 720 + NAV_H, "width": 1280}, indent=2))
        for name, v in build(pid[:3] + "_") + [navigator(pid[:3] + "_")]:
            if name.endswith(("band", "head", "route", "date", "nav")):
                pass
            else:
                v["position"]["y"] += NAV_H
            write(pd_ / "visuals" / name / "visual.json", json.dumps(v, indent=2, ensure_ascii=False))


def main():
    folder = str(PBI) + "\\" if "--local" in sys.argv else DEFAULT_FOLDER
    for sub in ("BusOps.SemanticModel/definition", "BusOps.Report/definition"):
        shutil.rmtree(PROJ / sub, ignore_errors=True)   # sinh lại sạch, không để file cũ sót lại
    write(PROJ / "BusOps.pbip", json.dumps({
        "$schema": f"{SCHEMA}/pbip/pbipProperties/1.0.0/schema.json", "version": "1.0",
        "artifacts": [{"report": {"path": "BusOps.Report"}}], "settings": {"enableAutoRecovery": True}}, indent=2))
    semantic_model(folder)
    report()
    # Tự kiểm tra: mọi cột/measure mà visual dùng đều có trong mô hình.
    names = {(t, c) for t in TABLES for c in pd.read_csv(PBI / f"{t}.csv", nrows=0, encoding="utf-8-sig").columns}
    lower = {(t, c.lower()) for t, c in names}
    assert not [m for t, m, _, _ in MEASURES if (t, m.lower()) in lower], "measure trùng tên cột (không phân biệt hoa thường)"
    names |= {(t, m) for t, m, _, _ in MEASURES}
    for f in (PROJ / "BusOps.Report").rglob("visual.json"):
        for q in json.loads(f.read_text(encoding="utf-8")).get("visual", {}).get("query", {}).get(
                "queryState", {}).values():
            for p in q["projections"]:
                t, c = p["queryRef"].split(".", 1)
                assert (t, c) in names, (f, t, c)
    print(f"Đã sinh {PROJ} (FolderPath = {folder})")


if __name__ == "__main__":
    main()
