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
          "shift_comparison", "driver_pool", "fleet_options", "forecast_metrics"]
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
            out += [f"\tmeasure '{m}' = {dax}", f"\t\tformatString: {fmt}", f"\t\tlineageTag: {tag(name, 'm', m)}", ""]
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
def lit(v):
    return {"expr": {"Literal": {"Value": v}}}


def field(kind, table, prop):
    return {kind: {"Expression": {"SourceRef": {"Entity": table}}, "Property": prop}}


def proj(kind, table, prop):
    return {"field": field(kind, table, prop), "queryRef": f"{table}.{prop}", "nativeQueryRef": prop}


M = lambda t, p: proj("Measure", t, p)
C = lambda t, p: proj("Column", t, p)


def visual(name, x, y, w, h, vtype, roles=None, title=None, objects=None):
    v = {"visualType": vtype}
    if roles:
        v["query"] = {"queryState": {r: {"projections": ps} for r, ps in roles.items()}}
    if objects:
        v["objects"] = objects
    if title:
        v["visualContainerObjects"] = {"title": [{"properties": {"show": lit("true"), "text": lit(f"'{title}'")}}]}
    return name, {"$schema": f"{SCHEMA}/item/report/definition/visualContainer/2.2.0/schema.json", "name": name,
                  "position": {"x": x, "y": y, "z": 0, "width": w, "height": h}, "visual": v}


def textbox(name, text):
    runs = [{"textRuns": [{"value": text, "textStyle": {"fontWeight": "bold", "fontSize": "20pt"}}]},
            {"textRuns": [{"value": "Simulated data, not a real operator", "textStyle": {"fontSize": "9pt"}}]}]
    return visual(name, 20, 8, 700, 70, "textbox", objects={"general": [{"properties": {"paragraphs": runs}}]})


def header(prefix, title):
    return [textbox(f"{prefix}title", title),
            visual(f"{prefix}route", 760, 8, 230, 70, "slicer", {"Values": [C("dim_route", "route_id")]},
                   objects={"data": [{"properties": {"mode": lit("'Dropdown'")}}]}),
            visual(f"{prefix}date", 1010, 8, 250, 70, "slicer", {"Values": [C("dim_calendar", "date")]},
                   objects={"data": [{"properties": {"mode": lit("'Between'")}}]})]


def heat(measure_ref):
    raw = lambda v: {"Literal": {"Value": v}}   # trong FillRule màu là Literal trần, không bọc "expr"
    rule = {"linearGradient2": {"min": {"color": raw("'#F7F7F7'")}, "max": {"color": raw("'#C0392B'")},
                                "nullColoringStrategy": {"strategy": raw("'asZero'")}}}
    return {"values": [{"properties": {"backColor": {"solid": {"color": {"expr": {
        "FillRule": {"Input": field("Measure", *measure_ref), "FillRule": rule}}}}}},
        "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}],
                     "metadata": ".".join(measure_ref)}}]}


PAGES = [
    ("overview", "Overview", lambda p: header(p, "Overview") + [
        visual(f"{p}kpi1", 20, 95, 290, 120, "card", {"Values": [M("fact_trips", "Revenue")]}, "Revenue (VND)"),
        visual(f"{p}kpi2", 330, 95, 290, 120, "card", {"Values": [M("fact_trips", "Load Factor")]}, "Load Factor"),
        visual(f"{p}kpi3", 640, 95, 290, 120, "card", {"Values": [M("fact_trips", "On-time %")]}, "On-time %"),
        visual(f"{p}kpi4", 950, 95, 310, 120, "card", {"Values": [M("fact_trips", "Left Behind per Day")]},
               "Left Behind per Day"),
        visual(f"{p}line", 20, 235, 1240, 465, "lineChart",
               {"Category": [C("dim_calendar", "week_start")], "Y": [M("fact_trips", "Weekly Revenue")]},
               "Weekly revenue (VND, full weeks)")]),
    ("demand", "Demand & Forecast", lambda p: header(p, "Demand & Forecast") + [
        visual(f"{p}line", 20, 95, 820, 605, "lineChart",
               {"Category": [C("dim_calendar", "date")],
                "Y": [M("fact_hourly", "Total Demand"), M("forecast", "Forecast Demand")]},
               "Actual demand (Jun-Nov) vs forecast (1-7 Dec), per day"),
        visual(f"{p}mape", 860, 95, 400, 605, "pivotTable",
               {"Rows": [C("forecast_metrics", "model")], "Columns": [C("forecast_metrics", "route_id")],
                "Values": [M("forecast_metrics", "MAPE %")]}, "MAPE % by model (test 17-30 Nov)",
               objects={"subTotals": [{"properties": {"rowSubtotals": lit("false"),
                                                      "columnSubtotals": lit("false")}}]})]),
    ("ops", "Operations & Schedule", lambda p: header(p, "Operations & Schedule") + [
        visual(f"{p}lf", 20, 95, 1240, 300, "pivotTable",
               {"Rows": [C("dim_route", "route_id")], "Columns": [C("fact_trips", "hour")],
                "Values": [M("fact_trips", "Load Factor")]}, "Load factor by route and hour",
               objects=heat(("fact_trips", "Load Factor"))),
        visual(f"{p}trips", 20, 410, 1240, 290, "clusteredColumnChart",
               {"Category": [C("schedule_proposal", "hour")],
                "Y": [M("schedule_proposal", "Trips Current"), M("schedule_proposal", "Trips Proposed")]},
               "Trips by hour: current vs proposed timetable (1-7 Dec)")]),
    ("drivers", "Drivers & Fleet", lambda p: header(p, "Drivers & Fleet") + [
        visual(f"{p}drv", 20, 95, 400, 290, "clusteredColumnChart",
               {"Category": [C("shift_comparison", "plan")], "Y": [M("shift_comparison", "Drivers Needed")]},
               "Drivers per day by plan"),
        visual(f"{p}cost", 440, 95, 400, 290, "clusteredColumnChart",
               {"Category": [C("shift_comparison", "plan")], "Y": [M("shift_comparison", "Cost per Day")]},
               "Driver cost per day by plan (units)"),
        visual(f"{p}ot", 860, 95, 400, 290, "clusteredColumnChart",
               {"Category": [C("shift_comparison", "plan")], "Y": [M("shift_comparison", "OT Hours per Driver")]},
               "Overtime hours per driver per month"),
        visual(f"{p}fleet", 20, 400, 1240, 300, "tableEx",
               {"Values": [C("fleet_options", c) for c in
                           ("option", "left_behind_per_day", "reduction_pct", "extra_vehicles",
                            "extra_driver_headcount", "transfers_per_day", "capex_vnd_estimate")]},
               "Fleet options (1-7 Dec forecast week)")]),
]


def report():
    rp = PROJ / "BusOps.Report"
    write(rp / "definition.pbir", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definitionProperties/2.0.0/schema.json", "version": "4.0",
        "datasetReference": {"byPath": {"path": "../BusOps.SemanticModel"}}}, indent=2))
    d = rp / "definition"
    write(d / "version.json", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definition/versionMetadata/1.0.0/schema.json", "version": "2.0.0"},
        indent=2))
    write(d / "report.json", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definition/report/3.0.0/schema.json",
        "themeCollection": {"baseTheme": {"name": THEME, "type": "SharedResources",
                                          "reportVersionAtImport": {"visual": "2.2.0", "report": "3.0.0",
                                                                    "page": "2.0.0"}}},
        "resourcePackages": [{"name": "SharedResources", "type": "SharedResources",
                              "items": [{"name": THEME, "path": f"BaseThemes/{THEME}.json",
                                         "type": "BaseTheme"}]}]}, indent=2))
    theme = rp / "StaticResources" / "SharedResources" / "BaseThemes" / f"{THEME}.json"
    # Theme gốc của Power BI, chép một lần từ thư mục cài Desktop (WebView2Resources/.../BASETHEMES) và commit.
    assert theme.exists(), f"thiếu theme {theme}"
    write(d / "pages" / "pages.json", json.dumps({
        "$schema": f"{SCHEMA}/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p for p, _, _ in PAGES], "activePageName": PAGES[0][0]}, indent=2))
    for pid, disp, build in PAGES:
        pd_ = d / "pages" / pid
        write(pd_ / "page.json", json.dumps({
            "$schema": f"{SCHEMA}/item/report/definition/page/2.0.0/schema.json", "name": pid,
            "displayName": disp, "displayOption": "FitToPage", "height": 720, "width": 1280}, indent=2))
        for name, v in build(pid[:3] + "_"):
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
