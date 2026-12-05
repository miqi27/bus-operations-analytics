"""Sinh dữ liệu MÔ PHỎNG cho một hãng xe buýt cỡ vừa -> bus.db (SQLite) + CSV.

Chạy: python generate_data.py   (chỉ dùng thư viện chuẩn, kết quả lặp lại được nhờ seed cố định)
"""
import csv
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 42
START, END = date(2026, 6, 1), date(2026, 11, 30)
FIRST_DEP, LAST_DEP = 5 * 60, 22 * 60  # phút trong ngày; chuyến cuối xuất phát trước 22:00
OUT = Path(__file__).parent

# route_id, tên, km, số trạm, giá vé (VND), giãn cách (phút), sức chứa xe, hệ số đông, số xe
# Số xe = số xe cần để giữ giãn cách giờ cao điểm (vòng chạy 2×km ở 15 km/h + 10 phút quay đầu) + 1 xe dự phòng.
ROUTES = [
    ("R01", "Bến Thành - Suối Tiên",     22.5, 38, 7000, 10, 80, 0.85, 20),
    ("R02", "Chợ Lớn - Tân Sơn Nhất",    16.0, 28, 7000, 12, 80, 0.75, 13),
    ("R03", "Bến xe Miền Tây - Quận 7",  12.5, 22, 6000, 15, 60, 0.65, 9),
    ("R04", "Gò Vấp - Thủ Đức",          18.0, 30, 6000, 15, 60, 0.55, 12),
    ("R05", "Củ Chi - An Sương",         30.0, 34, 9000, 20, 50, 0.45, 14),
]
DRIVERS_PER_VEHICLE = 1.5

WEEKDAY_FACTOR = [1.0, 1.0, 1.0, 1.0, 1.0, 0.8, 0.6]  # T2..CN; Chủ nhật vắng nhất
HOUR_FACTOR = {5: 0.4, 6: 1.5, 7: 1.8, 8: 1.5, 9: 0.9, 10: 0.7, 11: 0.7, 12: 0.8, 13: 0.7,
               14: 0.7, 15: 0.9, 16: 1.5, 17: 1.8, 18: 1.5, 19: 0.9, 20: 0.6, 21: 0.4}
PEAK_HOURS = {6, 7, 8, 16, 17, 18}
TREND = 0.05            # tăng ~5% từ đầu đến cuối kỳ
RAIN_DAYS = 10
RAIN_PAX, RAIN_DELAY = (0.70, 0.90), 6.0   # mưa: khách giảm 10–30% (ngẫu nhiên mỗi ngày), trễ +6 phút TB
DAY_NOISE = 0.09         # nhiễu cấp ngày × tuyến (~9%)
EVENT_COUNT = (4, 6)     # số ngày sự kiện (tắc đường/sự cố), KHÔNG ghi vào calendar
EVENT_PAX, EVENT_DELAY = (0.60, 0.85), 12.0
BASE_L_PER_KM = 0.38
ANOMALY_VEHICLES = {"V007": 1.30, "V031": 1.25}  # tiêu hao nhiên liệu bất thường
ANOMALY_DRIVERS = {"D019": 1.20}
HOLIDAYS = {date(2026, 9, 1), date(2026, 9, 2)}  # Quốc khánh: khách như Chủ nhật


def build(rng):
    routes, trips = [], []
    vehicles, drivers, v_no, d_no = {}, {}, 0, 0
    for rid, name, km, stops, fare, headway, cap, load, n_veh in ROUTES:
        routes.append((rid, name, km, stops, fare))
        vehicles[rid] = [f"V{v_no + i + 1:03d}" for i in range(n_veh)]
        n_drv = round(n_veh * DRIVERS_PER_VEHICLE)
        drivers[rid] = [f"D{d_no + i + 1:03d}" for i in range(n_drv)]
        v_no, d_no = v_no + n_veh, d_no + n_drv

    n_days = (END - START).days + 1
    rain = set(rng.sample(range(n_days), RAIN_DAYS))
    rain_factor = {di: rng.uniform(*RAIN_PAX) for di in sorted(rain)}
    dry = [di for di in range(n_days) if di not in rain]
    events = {di: (rng.choice(ROUTES)[0], rng.uniform(*EVENT_PAX))  # ngày -> (tuyến bị ảnh hưởng, hệ số khách)
              for di in sorted(rng.sample(dry, rng.randint(*EVENT_COUNT)))}
    trip_id = 0
    for di in range(n_days):
        day = START + timedelta(days=di)
        is_rain = di in rain
        trend = 1 + TREND * di / (n_days - 1)
        for rid, _, km, _, fare, headway, cap, load, _ in ROUTES:
            day_factor = max(0.5, rng.gauss(1, DAY_NOISE)) * rain_factor.get(di, 1)
            is_event = events.get(di, ("",))[0] == rid
            if is_event:
                day_factor *= events[di][1]
            for dep in range(FIRST_DEP, LAST_DEP, headway):
                hour = dep // 60
                dow = 6 if day in HOLIDAYS else day.weekday()
                mean = cap * load * WEEKDAY_FACTOR[dow] * HOUR_FACTOR[hour] * trend * day_factor
                demand = max(0, round(rng.gauss(mean, mean * 0.15)))  # nhu cầu thật, chưa cắt
                pax = min(cap, demand)

                delay = rng.expovariate(1 / 2.5)                      # nền ~2.5 phút
                if hour in PEAK_HOURS:
                    delay += rng.expovariate(1 / 5)                   # cao điểm +~5 phút
                if is_rain:
                    delay += rng.expovariate(1 / RAIN_DELAY)
                if is_event:
                    delay += rng.expovariate(1 / EVENT_DELAY)
                delay = round(delay, 1)

                veh, drv = rng.choice(vehicles[rid]), rng.choice(drivers[rid])
                fuel = km * BASE_L_PER_KM * (1 + 0.002 * pax) * rng.gauss(1, 0.05)
                fuel *= ANOMALY_VEHICLES.get(veh, 1) * ANOMALY_DRIVERS.get(drv, 1)

                sched = datetime.combine(day, datetime.min.time()) + timedelta(minutes=dep)
                actual = sched + timedelta(minutes=delay)
                trip_id += 1
                trips.append((trip_id, rid, day.isoformat(), sched.strftime("%H:%M"),
                              actual.strftime("%H:%M:%S"), delay, pax, demand - pax, pax * fare, cap,
                              round(fuel, 2), veh, drv))
    event_list = [(START + timedelta(days=d), r, f) for d, (r, f) in events.items()]
    return routes, trips, sorted(START + timedelta(days=d) for d in rain), event_list


def main():
    rng = random.Random(SEED)
    routes, trips, rain_dates, events = build(rng)

    db_path = OUT / "bus.db"
    db_path.unlink(missing_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript("""
        CREATE TABLE routes (route_id TEXT PRIMARY KEY, route_name TEXT, length_km REAL,
                             num_stops INTEGER, fare_vnd INTEGER);
        CREATE TABLE trips (trip_id INTEGER PRIMARY KEY, route_id TEXT REFERENCES routes,
                            service_date TEXT, scheduled_departure TEXT, actual_departure TEXT,
                            delay_min REAL, passengers INTEGER, left_behind INTEGER, revenue_vnd INTEGER,
                            capacity INTEGER, fuel_liters REAL, vehicle_id TEXT, driver_id TEXT);
        CREATE TABLE hourly_demand (service_date TEXT, hour INTEGER, route_id TEXT,
                                    boarded INTEGER, left_behind INTEGER, demand INTEGER,
                                    PRIMARY KEY (service_date, hour, route_id));
        CREATE TABLE calendar (date TEXT PRIMARY KEY, weekday INTEGER, is_weekend INTEGER,
                               is_rain INTEGER, is_holiday INTEGER);  -- weekday: 1=T2 .. 7=CN
    """)
    con.executemany("INSERT INTO routes VALUES (?,?,?,?,?)", routes)
    con.executemany("INSERT INTO trips VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", trips)
    con.execute("""INSERT INTO hourly_demand
                   SELECT service_date, CAST(substr(scheduled_departure, 1, 2) AS INTEGER), route_id,
                          SUM(passengers), SUM(left_behind), SUM(passengers + left_behind)
                   FROM trips GROUP BY 1, 2, 3""")
    rain = set(rain_dates)
    con.executemany("INSERT INTO calendar VALUES (?,?,?,?,?)", [
        (d.isoformat(), d.isoweekday(), int(d.weekday() >= 5), int(d in rain), int(d in HOLIDAYS))
        for d in (START + timedelta(days=i) for i in range((END - START).days + 1))])
    con.commit()

    for table in ("routes", "trips", "hourly_demand", "calendar"):
        cur = con.execute(f"SELECT * FROM {table}")
        with open(OUT / f"{table}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(c[0] for c in cur.description)
            w.writerows(cur)

    self_check(con, rain_dates)
    con.close()
    print(f"OK: {len(routes)} tuyến, {len(trips):,} chuyến -> {db_path}")
    print("Ngày mưa:", ", ".join(d.isoformat() for d in rain_dates))
    print("Sự kiện (không có trong calendar):", ", ".join(f"{d} {r} x{f:.2f}" for d, r, f in events))


def self_check(con, rain_dates):
    """Khẳng định các quy luật thực sự xuất hiện trong dữ liệu."""
    q = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    dow = "CAST(strftime('%w', service_date) AS INTEGER)"  # 0 = Chủ nhật
    wkday = q(f"SELECT AVG(passengers) FROM trips WHERE {dow} BETWEEN 1 AND 5")
    sun = q(f"SELECT AVG(passengers) FROM trips WHERE {dow} = 0")
    sat = q(f"SELECT AVG(passengers) FROM trips WHERE {dow} = 6")
    assert wkday > sat > sun, (wkday, sat, sun)

    peak = "CAST(substr(scheduled_departure,1,2) AS INTEGER) IN (6,7,8,16,17,18)"
    assert q(f"SELECT AVG(delay_min) FROM trips WHERE {peak}") > \
           q(f"SELECT AVG(delay_min) FROM trips WHERE NOT {peak}")

    rain = ",".join(f"'{d.isoformat()}'" for d in rain_dates)
    assert q(f"SELECT AVG(passengers) FROM trips WHERE service_date IN ({rain})") < \
           q(f"SELECT AVG(passengers) FROM trips WHERE service_date NOT IN ({rain})")
    assert q(f"SELECT AVG(delay_min) FROM trips WHERE service_date IN ({rain})") > \
           q(f"SELECT AVG(delay_min) FROM trips WHERE service_date NOT IN ({rain})")

    jun = q("SELECT AVG(passengers) FROM trips WHERE service_date LIKE '2026-06%'")
    nov = q("SELECT AVG(passengers) FROM trips WHERE service_date LIKE '2026-11%'")
    assert 1.01 < nov / jun < 1.10, nov / jun

    # Xe bất thường phải có L/km cao nhất
    top = con.execute("""SELECT t.vehicle_id FROM trips t JOIN routes r USING (route_id)
                         GROUP BY t.vehicle_id ORDER BY SUM(fuel_liters)/SUM(length_km) DESC
                         LIMIT ?""", (len(ANOMALY_VEHICLES),)).fetchall()
    assert {v for (v,) in top} == set(ANOMALY_VEHICLES), top

    assert q("SELECT SUM(passengers) FROM trips") == q("SELECT SUM(boarded) FROM hourly_demand")
    assert q("SELECT COUNT(*) FROM hourly_demand WHERE demand != boarded + left_behind") == 0
    for rid in ("R01", "R02"):  # cao điểm của tuyến đông phải có khách bị bỏ lại
        for h in sorted(PEAK_HOURS):
            assert q("SELECT SUM(left_behind) FROM hourly_demand WHERE route_id=? AND hour=?", rid, h) > 0, (rid, h)


if __name__ == "__main__":
    main()
