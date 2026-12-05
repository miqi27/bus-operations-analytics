"""Xuất các bảng sạch cho Power BI vào powerbi/ (CSV UTF-8, ngày ISO, dấu thập phân là dấu chấm).

Chạy sau toàn bộ quy trình: python export_powerbi.py
Mô hình dữ liệu, measure DAX và bố cục dashboard: powerbi/MODEL.md
"""
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
OUT, PBI = ROOT / "output", ROOT / "powerbi"
WEEKDAY_VN = {1: "T2", 2: "T3", 3: "T4", 4: "T5", 5: "T6", 6: "T7", 7: "CN"}
FORECAST_END = "2026-12-07"
# Nhãn hiển thị tiếng Anh cho dashboard (mã gốc giữ nguyên để khớp output/*.csv); số thứ tự để sắp xếp.
LABELS = {
    "plan": {"1_hien_trang": "Current rota", "2_thu_cong_ca_lien": "Manual, continuous shifts",
             "3_toi_uu": "Optimised rota"},
    "option": {"0_hien_tai_lich_co_dinh": "Current timetable",
               "0b_lich_du_bao_doi_xe_rieng": "Forecast timetable, own fleets",
               "a_dieu_xe_giua_tuyen": "Phase 1: share buses", "b_them_xe_R01_R02": "Buy 22 buses (R01/R02)",
               "c_xe_lon_R01_R02": "Larger buses (R01/R02)"},
    "level": {"i_lich_hien_tai_OT_trong_tran": "Current timetable, OT within cap",
              "tham_chieu_lich_de_xuat_doi_xe_hien_tai": "Proposed timetable, current fleet",
              "ii_lich_de_xuat_cho_het_khach": "Serve all demand (full service)"},
    "model": {"seasonal_naive": "Seasonal naive", "holt_winters": "Holt-Winters",
              "sarimax_rain_known": "SARIMAX, rain known", "sarimax_rain_unknown": "SARIMAX, rain unknown (chosen)"},
    "scenario": {"hien_trang": "Current", "giai_doan_1": "Phase 1"},
}


# Trang Glossary của dashboard: (thuật ngữ, định nghĩa, trang dùng).
GLOSSARY = [
    ("Simulated data", "All figures come from generate_data.py (seed 42). They are not a real operator's data.", "All"),
    ("Load factor", "Passengers carried divided by seats offered. Seats and passengers are summed first, then "
                    "divided (not an average of ratios).", "2"),
    ("Peak hours", "6-8h and 16-18h departures.", "2, 4"),
    ("Passengers left behind", "Passengers who wanted to board but could not because the bus was full "
                               "(demand minus boarded).", "1, 2, 5"),
    ("Left behind per day", "Total left behind divided by the number of days in the filter. Pages 1 and 5 use the "
                            "1-7 Dec forecast week with the current fixed timetable (1,509/day); page 2 uses "
                            "Jun-Nov history.", "1, 2, 5"),
    ("On-time departure", "A trip that leaves no more than 3 minutes late.", "2"),
    ("Forecast error (MAPE)", "Mean absolute percentage error of daily passengers on the 17-30 Nov test period. "
                              "Lower is better.", "3"),
    ("Driver cost (units)", "1 unit = one 8-hour shift. Overtime costs 1.5x; a split shift has a 10% premium.",
     "1, 4"),
    ("Rota", "How driver shifts are laid out over the day: current flat roster, manual continuous shifts, or the "
             "optimised mix of continuous, split (at most 30%) and short shifts.", "4"),
    ("Overtime cap", "At most 40 overtime hours per driver per month (26 working days).", "4"),
    ("Driver pool", "Drivers on the payroll: drivers working per day x 7/6 (one day off a week) x 1.05 "
                    "(5% absence).", "1, 4, 5"),
    ("Bus transfer", "A bus moved to another route for the peak; it runs empty for 20 minutes first.", "1, 4, 5"),
    ("Capex", "Up-front cost of buses: 3.0 bn VND per standard bus, 4.5 bn VND per larger bus (assumed prices).",
     "5"),
    ("Phase 1 / Phase 2", "Phase 1 = optimised rota plus shared buses, no new buses (0-3 months). Phase 2 = add "
                          "buses where capacity still binds (6-18 months).", "1, 4, 5"),
]


def label(df, col):
    """Thêm cột <col>_label và <col>_order (thứ tự trong LABELS); mã lạ thì báo lỗi."""
    m = LABELS[col]
    assert df[col].isin(m.keys()).all(), set(df[col]) - set(m)
    return df.assign(**{f"{col}_label": df[col].map(m), f"{col}_order": df[col].map(list(m).index)})


def main():
    con = sqlite3.connect(ROOT / "bus.db")
    trips = pd.read_sql("SELECT * FROM trips", con)
    hourly = pd.read_sql("SELECT * FROM hourly_demand", con)
    cal = pd.read_sql("SELECT * FROM calendar", con)
    routes = pd.read_sql("""SELECT r.*, MAX(t.capacity) AS capacity, COUNT(DISTINCT t.vehicle_id) AS fleet,
                                   COUNT(DISTINCT t.driver_id) AS drivers,
                                   COUNT(*) / COUNT(DISTINCT t.service_date) AS trips_per_day
                            FROM routes r JOIN trips t USING (route_id) GROUP BY r.route_id""", con)
    con.close()

    trips["hour"] = trips.scheduled_departure.str[:2].astype(int)
    trips["on_time"] = (trips.delay_min <= 3).astype(int)
    trips = trips.rename(columns={"service_date": "date"})
    hourly = hourly.rename(columns={"service_date": "date"})

    # Lịch phủ cả tuần dự báo; ngày dự báo chưa biết mưa nên để trống is_rain.
    dates = pd.date_range(cal.date.min(), FORECAST_END, freq="D")
    dim_cal = pd.DataFrame({"date": dates.strftime("%Y-%m-%d")}).merge(cal, on="date", how="left")
    d = pd.to_datetime(dim_cal.date)
    dim_cal["weekday"] = d.dt.isocalendar().day.astype(int)
    dim_cal["weekday_name"] = dim_cal.weekday.map(WEEKDAY_VN)
    dim_cal["is_weekend"] = (dim_cal.weekday >= 6).astype(int)
    dim_cal["is_holiday"] = dim_cal.is_holiday.fillna(0).astype(int)
    dim_cal["is_rain"] = dim_cal.is_rain.astype("Int64")
    dim_cal["month"] = d.dt.strftime("%Y-%m")
    dim_cal["week_start"] = (d - pd.to_timedelta(d.dt.weekday, unit="D")).dt.strftime("%Y-%m-%d")
    dim_cal["is_forecast_period"] = (dim_cal.date > cal.date.max()).astype(int)

    forecast = pd.read_csv(OUT / "forecast_hourly.csv")
    sched = pd.read_csv(OUT / "schedule_proposal.csv").merge(
        forecast, on=["date", "route_id", "hour"]).merge(routes[["route_id", "capacity"]], on="route_id")
    # Lưu sức chứa (không chỉ tỉ lệ) để measure load factor cộng dồn đúng.
    sched["seats_current"] = sched.trips_current * sched.capacity
    sched["seats_proposed"] = sched.trips_proposed * sched.capacity
    sched = sched[["date", "route_id", "hour", "forecast_demand", "trips_current", "trips_proposed",
                   "seats_current", "seats_proposed", "load_factor_before", "load_factor_after"]]

    tables = {
        "fact_trips": trips[["trip_id", "date", "route_id", "hour", "scheduled_departure", "actual_departure",
                             "delay_min", "on_time", "passengers", "left_behind", "revenue_vnd", "capacity",
                             "fuel_liters", "vehicle_id", "driver_id"]],
        "fact_hourly": hourly,
        "dim_route": routes,
        "dim_calendar": dim_cal[["date", "weekday", "weekday_name", "is_weekend", "is_rain", "is_holiday",
                                 "month", "week_start", "is_forecast_period"]],
        "forecast": forecast,
        "schedule_proposal": sched,
        "shift_comparison": label(pd.read_csv(OUT / "plan_comparison.csv"), "plan"),
        "driver_pool": label(pd.read_csv(OUT / "driver_pool.csv"), "level"),
        "fleet_options": label(pd.read_csv(OUT / "fleet_options.csv"), "option"),
        "forecast_metrics": label(pd.read_csv(OUT / "forecast_metrics.csv"), "model"),   # route_id có TOTAL: không nối
        "phase1": label(pd.read_csv(OUT / "phase1.csv"), "scenario"),
        "glossary": pd.DataFrame(GLOSSARY, columns=["term", "definition", "pages"]).rename_axis("term_order")
                      .reset_index(),
    }
    # Tự kiểm tra khoá: mọi ngày/tuyến trong bảng sự kiện đều có trong bảng chiều.
    for name in ("fact_trips", "fact_hourly", "forecast", "schedule_proposal"):
        t = tables[name]
        assert t.date.isin(dim_cal.date).all() and t.route_id.isin(routes.route_id).all(), name
    assert tables["shift_comparison"].date.isin(dim_cal.date).all()

    PBI.mkdir(exist_ok=True)
    for name, t in tables.items():
        t.to_csv(PBI / f"{name}.csv", index=False, encoding="utf-8-sig")
        print(f"{name:18s} {len(t):>7,} dòng")


if __name__ == "__main__":
    main()
