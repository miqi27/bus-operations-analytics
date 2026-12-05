"""Bước 4: đổi dự báo nhu cầu theo giờ thành số chuyến, số xe và số tài xế cần.

Số xe cần được mô phỏng theo bước 15 phút: chuyến xuất phát đều trong giờ, mỗi chuyến giữ một xe
từ lúc xuất phát đến xuất phát + cycle time; số xe cần của một giờ = số xe bận đồng thời lớn nhất
trong 4 bước 15 phút của giờ đó. Giờ >= 24 nghĩa là sau nửa đêm (xe chạy nốt vòng cuối).

Chạy: python staffing.py   (cần bus.db và output/forecast_hourly.csv từ forecast.py)
Đầu ra: output/staffing_hourly.csv, output/fleet_gap.csv, output/schedule_proposal.csv
"""
import math
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
OUT = ROOT / "output"

TARGET_LOAD = 0.85             # lấp đầy mục tiêu khi tính số chuyến
MIN_TRIPS_PER_HOUR = 2         # tần suất tối thiểu
SPEED_KMH = {"peak": 15, "offpeak": 20}
TURNAROUND_MIN = 10
PEAK_HOURS = {6, 7, 8, 16, 17, 18}
LB_FAIR_SHARE, LB_FAIR_PENALTY = 0.25, 2.0   # bỏ lại > 25% nhu cầu của một giờ thì phạt ×2
SERVICE_HOURS = range(5, 22)   # giờ có chuyến xuất phát
STEP = 15                      # phút
T0, T_END = 5 * 60, 27 * 60    # cửa sổ mô phỏng 5:00 -> 3:00 sáng hôm sau
N_STEPS = (T_END - T0) // STEP


def cycle_min(length_km, hour):
    speed = SPEED_KMH["peak" if hour in PEAK_HOURS else "offpeak"]
    return 2 * length_km / speed * 60 + TURNAROUND_MIN


def departures(hour, n):
    return [hour * 60 + i * 60 / n for i in range(n)]


def busy_steps(trips):
    """trips: list (giờ xuất phát tính bằng phút, thời lượng). Trả về số xe bận trong từng bước 15 phút.
    Một chuyến tính là bận cả bước nếu chạm vào bước đó (ước lượng thận trọng)."""
    busy = [0] * N_STEPS
    for dep, dur in trips:
        for s in range(int((dep - T0) // STEP), min(N_STEPS, math.ceil((dep + dur - T0) / STEP))):
            busy[s] += 1
    return busy


def per_hour_max(busy):
    """giờ -> số xe bận đồng thời lớn nhất trong giờ (chỉ các giờ có xe bận)."""
    out = {}
    for s, b in enumerate(busy):
        h = (T0 + s * STEP) // 60
        out[h] = max(out.get(h, 0), b)
    return {h: b for h, b in out.items() if b > 0}


def step_occupancy(hour, cyc):
    """Xác suất một chuyến xuất phát đều trong `hour` chạm vào từng bước 15 phút (khớp cách đếm của busy_steps)."""
    occ = {}
    for u in range(60):
        dep = hour * 60 + u
        for s in range(int((dep - T0) // STEP), min(N_STEPS, math.ceil((dep + cyc - T0) / STEP))):
            occ[s] = occ.get(s, 0) + 1 / 60
    return occ


def plan_trips(cells, fleet):
    """Chọn số chuyến mỗi ô (tuyến, giờ) dưới giới hạn đội xe, bằng quy hoạch nguyên (PuLP + CBC).
    cells: list (key, hour, demand, capacity, cycle, needed). Ưu tiên 1: ít khách bị bỏ lại nhất;
    ưu tiên 2: chạy gần số chuyến cần nhất. Mỗi ô ≥ tần suất tối thiểu.
    Ràng buộc đội xe dùng xác suất chiếm xe (tuyến tính); sau khi giải thì mô phỏng lại lịch thật,
    nếu vượt đội xe thì giữ thêm xe dự phòng và giải lại."""
    import pulp  # PuLP 2.x (kèm CBC)
    occ = [step_occupancy(c[1], c[4]) for c in cells]
    for reserve in range(fleet):
        prob = pulp.LpProblem("trips", pulp.LpMinimize)
        n = [pulp.LpVariable(f"n{i}", MIN_TRIPS_PER_HOUR, max(c[5], MIN_TRIPS_PER_HOUR), cat="Integer")
             for i, c in enumerate(cells)]
        # Khách bỏ lại chia 2 nấc: phần vượt 25% nhu cầu của ô bị phạt gấp đôi, để không "bỏ hẳn" một giờ
        # cao điểm nhằm phục vụ giờ khác (mục tiêu chỉ tính tổng thì lời giải hay dồn về một phía).
        lb = [pulp.LpVariable(f"lb{i}", 0, LB_FAIR_SHARE * c[2]) for i, c in enumerate(cells)]
        lb_hi = [pulp.LpVariable(f"lbh{i}", 0) for i in range(len(cells))]
        prob += (pulp.lpSum(lb) + LB_FAIR_PENALTY * pulp.lpSum(lb_hi)
                 + 0.01 * pulp.lpSum(c[5] - n[i] for i, c in enumerate(cells)))
        for i, c in enumerate(cells):
            prob += lb[i] + lb_hi[i] >= c[2] - c[3] * n[i]
        for s in range(N_STEPS):
            terms = [o[s] * n[i] for i, o in enumerate(occ) if s in o]
            if terms:
                prob += pulp.lpSum(terms) <= fleet - reserve
        if pulp.LpStatus[prob.solve(pulp.PULP_CBC_CMD(msg=False))] != "Optimal":
            break
        plan = {c[0]: round(v.value()) for c, v in zip(cells, n)}
        fits = lambda p: max(busy_steps([(d, c[4]) for c in cells for d in departures(c[1], p[c[0]])])) <= fleet
        if fits(plan):
            return improve(plan, cells, fits)
    raise AssertionError("Không xếp được lịch trong giới hạn đội xe (kể cả tần suất tối thiểu)")


def improve(plan, cells, fits):
    """Ràng buộc tuyến tính hơi thận trọng: thử thêm từng chuyến vào ô đang bỏ lại nhiều khách nhất
    (rồi ô còn thiếu chuyến so với cần), giữ lại nếu mô phỏng vẫn không vượt đội xe."""
    changed = True
    while changed:
        changed = False
        order = sorted((c for c in cells if plan[c[0]] < c[5]),
                       key=lambda c: -(c[2] - c[3] * plan[c[0]]))
        for c in order:
            trial = {**plan, c[0]: plan[c[0]] + 1}
            if fits(trial):
                plan, changed = trial, True
                break
    return plan


def schedule_vehicles(trips_per_hour, cyc):
    return per_hour_max(busy_steps([(d, cyc[h]) for h, n in trips_per_hour.items() for d in departures(h, n)]))


def load_inputs():
    con = sqlite3.connect(ROOT / "bus.db")
    route = pd.read_sql("""SELECT r.route_id, r.length_km, MAX(t.capacity) AS capacity,
                                  COUNT(DISTINCT t.vehicle_id) AS fleet
                           FROM routes r JOIN trips t USING (route_id) GROUP BY 1, 2""", con)
    # Lịch hiện tại: giãn cách cố định nên số chuyến/giờ như nhau mọi ngày.
    current = pd.read_sql("""SELECT route_id, CAST(substr(scheduled_departure,1,2) AS INTEGER) AS hour,
                                    COUNT(*) / COUNT(DISTINCT service_date) AS trips_current
                             FROM trips GROUP BY 1, 2""", con)
    con.close()
    return pd.read_csv(OUT / "forecast_hourly.csv"), route, current


def build(target_load=TARGET_LOAD, capacity=None, fleet=None, inputs=None):
    """Trả về bảng theo ngày × tuyến × giờ. capacity/fleet: dict route_id -> giá trị thay thế (cho kịch bản)."""
    fc, route, current = inputs or load_inputs()
    route = route.set_index("route_id")
    cur = current.set_index(["route_id", "hour"]).trips_current
    rows = []
    for (day, rid), g in fc.groupby(["date", "route_id"]):
        r = route.loc[rid]
        cap = (capacity or {}).get(rid, r.capacity)
        flt = (fleet or {}).get(rid, r.fleet)
        demand = g.set_index("hour").forecast_demand
        cyc = {h: cycle_min(r.length_km, h) for h in SERVICE_HOURS}
        needed = {h: max(math.ceil(demand[h] / (cap * target_load)), MIN_TRIPS_PER_HOUR) for h in SERVICE_HOURS}
        veh_needed = schedule_vehicles(needed, cyc)
        proposed = plan_trips([(h, h, demand[h], cap, cyc[h], needed[h]) for h in SERVICE_HOURS], int(flt))
        veh_used = schedule_vehicles(proposed, cyc)
        veh_current = schedule_vehicles({h: int(cur[rid, h]) for h in SERVICE_HOURS}, cyc)
        # Cách cũ: xe/giờ = ⌈chuyến × cycle / 60⌉, chặn bởi đội xe, bỏ qua xe còn chạy sang giờ sau.
        old_needed = {h: math.ceil(needed[h] * cyc[h] / 60) for h in SERVICE_HOURS}
        old_trips = {h: min(needed[h], math.floor(flt * 60 / cyc[h])) for h in SERVICE_HOURS}
        for h in sorted(set(veh_needed) | set(veh_used) | set(SERVICE_HOURS)):
            svc = h in SERVICE_HOURS
            trips = proposed.get(h, 0)
            rows.append({
                "date": day, "route_id": rid, "hour": h,
                "forecast_demand": demand[h] if svc else 0.0,
                "capacity": cap, "fleet": flt,
                "cycle_min": round(cyc[h], 1) if svc else None,
                "trips_current": int(cur[rid, h]) if svc else 0,
                "trips_needed": needed.get(h, 0), "trips_proposed": trips,
                "vehicles_needed": veh_needed.get(h, 0), "vehicles_used": veh_used.get(h, 0),
                "vehicles_current": veh_current.get(h, 0),
                "drivers_needed": veh_used.get(h, 0),
                "vehicles_needed_old": old_needed.get(h, 0),
                "drivers_needed_old": math.ceil(old_trips[h] * cyc[h] / 60) if svc else 0,
                "left_behind": max(0.0, demand[h] - trips * cap) if svc else 0.0,
            })
    df = pd.DataFrame(rows)
    df["shortfall"] = (df.vehicles_needed - df.fleet).clip(lower=0)
    assert (df.vehicles_used <= df.fleet).all(), "Tần suất tối thiểu vượt đội xe"
    assert (df[df.hour.isin(SERVICE_HOURS)].trips_proposed >= MIN_TRIPS_PER_HOUR).all()
    return df


def fleet_to_serve_all(routes, target_load=TARGET_LOAD, inputs=None):
    """Số xe mỗi tuyến (trong `routes`) cần để mọi giờ chạy đủ số chuyến cần ở `target_load`, theo mô phỏng 15 phút.
    Dùng chung cho mức (ii) của quy mô đội tài xế và phương án (b) mua thêm xe.
    Bước 1: bỏ giới hạn đội xe để ước số xe; bước 2: tăng dần vì ràng buộc đội xe trong plan_trips hơi thận trọng.
    Trả về (dict tuyến -> số xe cần, bảng build với đội xe đó)."""
    inputs = inputs or load_inputs()
    free = build(target_load, fleet={r: 999 for r in routes}, inputs=inputs)
    need = free[free.route_id.isin(routes)].groupby("route_id").vehicles_used.max()
    while True:
        df = build(target_load, fleet=need.to_dict(), inputs=inputs)
        short = df[df.route_id.isin(routes) & (df.trips_proposed < df.trips_needed)].route_id.unique()
        if not len(short):
            return need.to_dict(), df
        need[short] += 1


def main():
    df = build()
    svc = df[df.hour.isin(SERVICE_HOURS)].copy()
    svc["load_factor_before"] = (svc.forecast_demand / (svc.trips_current * svc.capacity)).round(3)
    svc["load_factor_after"] = (svc.forecast_demand / (svc.trips_proposed * svc.capacity)).round(3)

    OUT.mkdir(exist_ok=True)
    df.to_csv(OUT / "staffing_hourly.csv", index=False, encoding="utf-8-sig")
    gap = df[df.shortfall > 0][["date", "route_id", "hour", "vehicles_needed", "fleet", "shortfall"]]
    gap.to_csv(OUT / "fleet_gap.csv", index=False, encoding="utf-8-sig")
    svc[["date", "route_id", "hour", "trips_current", "trips_proposed", "load_factor_before",
         "load_factor_after"]].to_csv(OUT / "schedule_proposal.csv", index=False, encoding="utf-8-sig")

    over = (df.vehicles_current > df.fleet).groupby(df.route_id).any()
    if over.any():
        print("Lưu ý: lịch hiện tại cần nhiều xe hơn đội xe ở tuyến", ", ".join(over[over].index))
    print(f"{len(gap)} ô ngày × tuyến × giờ thiếu xe -> output/fleet_gap.csv")
    compare_methods(df)


def compare_methods(df):
    """So sánh cách tính cũ (⌈chuyến × cycle/60⌉) với mô phỏng 15 phút."""
    peak_need = df.groupby(["route_id", "date"])[["vehicles_needed_old", "vehicles_needed"]].max() \
                  .groupby("route_id").max()
    peak_need.loc["Tổng"] = peak_need.sum()
    print("\nSố xe cần lúc cao nhất (chưa chặn đội xe), cách cũ vs mô phỏng 15 phút:")
    print(peak_need.rename(columns={"vehicles_needed_old": "cach_cu", "vehicles_needed": "mo_phong"}).to_string())
    day = df.groupby(["date", "hour"])[["drivers_needed_old", "drivers_needed"]].sum()
    tue = day.loc["2026-12-01"]
    print(f"\nThứ Ba 01/12 – tài xế cần (đã chặn đội xe): đỉnh {tue.drivers_needed_old.max()} -> "
          f"{tue.drivers_needed.max()}; tổng giờ-người lái {tue.drivers_needed_old.sum()} -> "
          f"{tue.drivers_needed.sum()}; giờ muộn nhất có xe chạy: 21h -> {tue[tue.drivers_needed > 0].index.max()}h")


if __name__ == "__main__":
    main()
