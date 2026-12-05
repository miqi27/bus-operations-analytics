"""So sánh 3 phương án xử lý thiếu xe giờ cao điểm (tuần dự báo 01–07/12/2026).

(a) Điều xe giữa các tuyến theo từng giờ (PuLP): dùng chung đội xe toàn hãng, tối thiểu khách bị bỏ lại,
    mỗi tuyến vẫn giữ tần suất tối thiểu; xe chuyển tuyến chạy rỗng DEADHEAD_MIN phút.
(b) Mua thêm xe cho R01/R02 đến khi đủ chạy ở load factor mục tiêu 0,85.
(c) Thay xe R01/R02 bằng xe lớn hơn (sức chứa +50%), giữ nguyên số xe.

Chạy: python fleet_options.py   (cần bus.db và output/forecast_hourly.csv)
Đầu ra: output/fleet_options.csv
"""
import math
from pathlib import Path

import pandas as pd

import staffing as st

OUT = Path(__file__).parent / "output"
TARGET_ROUTES = ["R01", "R02"]
BUS_PRICE_VND = 3.0e9          # giá một xe 80 chỗ (giả định, chỉnh theo báo giá thật)
BIG_BUS_PRICE_VND = 4.5e9      # giá một xe lớn sức chứa +50% (giả định)
BIG_BUS_FACTOR = 1.5
DRIVER_POOL_FACTOR = 7 / 6 * 1.05   # nghỉ 1 ngày/tuần, vắng mặt 5%
DEADHEAD_MIN = 20              # chạy rỗng khi chuyển xe sang tuyến khác (phút)
MAX_RESERVE = 6                # số xe dự phòng tối đa thử giữ lại cho việc chạy rỗng


def peak_vehicles(df):
    """Số xe (= tài xế) bận đồng thời lớn nhất toàn hãng, theo ngày, mô phỏng 15 phút."""
    out = {}
    for day, g in df[df.hour.isin(st.SERVICE_HOURS)].groupby("date"):
        trips = [(d, c) for h, n, c in zip(g.hour, g.trips_proposed, g.cycle_min) for d in st.departures(h, int(n))]
        out[day] = max(st.busy_steps(trips))
    return pd.Series(out)


def dispatch(trips, home_fleet):
    """Gán xe cho từng chuyến theo thứ tự giờ xuất phát. Ưu tiên xe rảnh đang ở tuyến đó; nếu không có,
    lấy xe rảnh ở tuyến khác, xe phải chạy rỗng DEADHEAD_MIN phút (bận, không chở khách) trước giờ xuất phát
    và sau đó ở lại tuyến mới. Không có xe nào kịp thì chuyến bị huỷ.
    trips: list (giờ xuất phát phút, cycle, route_id, hour). Trả về (chuyến chạy được theo (tuyến, giờ),
    số lần chuyển tuyến, khoảng bận của xe để đếm tài xế)."""
    buses = [[r, 0.0] for r, n in home_fleet.items() for _ in range(int(n))]   # [vị trí, rảnh từ lúc]
    done, moves, busy = {}, 0, []
    for dep, dur, r, h in sorted(trips):
        local = [b for b in buses if b[0] == r and b[1] <= dep]
        start = dep
        if not local:
            local = [b for b in buses if b[0] != r and b[1] + DEADHEAD_MIN <= dep]
            if not local:
                continue
            moves, start = moves + 1, dep - DEADHEAD_MIN
        bus = min(local, key=lambda b: b[1])
        bus[0], bus[1] = r, dep + dur
        done[r, h] = done.get((r, h), 0) + 1
        busy.append((start, dep + dur - start))
    return done, moves, busy


def reallocate(inputs):
    """(a) Mỗi ngày: chọn số chuyến mọi tuyến × giờ dưới giới hạn đội xe chung (staffing.plan_trips với đội xe
    gộp), rồi điều phối từng xe có tính chạy rỗng khi chuyển tuyến. Thử giữ lại 0..MAX_RESERVE xe dự phòng
    cho việc chạy rỗng, lấy phương án ít khách bị bỏ lại nhất sau điều phối."""
    fc, route, _ = inputs
    route = route.set_index("route_id")
    total_fleet = int(route.fleet.sum())
    rows, stats, need_by_day = [], [], {}
    for day, g in fc.groupby("date"):
        cells = []
        for rid, h, d in zip(g.route_id, g.hour, g.forecast_demand):
            r = route.loc[rid]
            need = max(math.ceil(d / (r.capacity * st.TARGET_LOAD)), st.MIN_TRIPS_PER_HOUR)
            cells.append(((rid, h), h, d, int(r.capacity), st.cycle_min(r.length_km, h), need))
        best = None
        for reserve in range(MAX_RESERVE + 1):
            plan = st.plan_trips(cells, total_fleet - reserve)
            trips = [(dep, c[4], c[0][0], c[1]) for c in cells for dep in st.departures(c[1], plan[c[0]])]
            done, moves, busy = dispatch(trips, route.fleet)
            lb = sum(max(0.0, c[2] - c[3] * done.get(c[0], 0)) for c in cells)
            if best is None or lb < best[0]:
                best = (lb, done, moves, busy)
        lb, done, moves, busy = best
        stats.append({"date": day, "transfers": moves, "peak": max(st.busy_steps(busy))})
        need_by_day[day] = st.per_hour_max(st.busy_steps(busy))   # tài xế cần theo giờ, gồm cả chạy rỗng
        rows += [{"date": day, "route_id": c[0][0], "hour": c[1], "forecast_demand": c[2], "capacity": c[3],
                  "cycle_min": c[4], "trips_needed": c[5], "trips_proposed": done.get(c[0], 0),
                  "left_behind": max(0.0, c[2] - c[3] * done.get(c[0], 0))} for c in cells]
    return pd.DataFrame(rows), pd.DataFrame(stats), need_by_day


def summarize(name, df, base_lb, base_peak, extra_veh=0, replaced=0, capex=0.0, note="", moves=None):
    days = df.date.nunique()
    lb = df.left_behind.sum() / days
    # Phương án (a) truyền vào thống kê điều phối: đỉnh tài xế gồm cả xe đang chạy rỗng.
    peak = moves.peak.max() if moves is not None else peak_vehicles(df).max()
    tgt = df[df.route_id.isin(TARGET_ROUTES) & df.hour.isin(st.SERVICE_HOURS)]
    lf = (tgt.forecast_demand / (tgt.trips_proposed * tgt.capacity)).max()
    return {"option": name, "left_behind_per_day": round(lb), "reduction_per_day": round(base_lb - lb),
            "reduction_pct": round(100 * (1 - lb / base_lb), 1) if base_lb else 0.0,
            "max_load_factor_R01_R02": round(lf, 2), "extra_vehicles": extra_veh, "replaced_vehicles": replaced,
            "peak_drivers": int(peak), "extra_peak_drivers": int(peak - base_peak),
            "extra_driver_headcount": math.ceil(max(0, peak - base_peak) * DRIVER_POOL_FACTOR),
            "transfers_per_day": round(moves.transfers.mean(), 1) if moves is not None else 0,
            "deadhead_hours_per_day": round(moves.transfers.mean() * DEADHEAD_MIN / 60, 1) if moves is not None else 0,
            "capex_vnd_estimate": capex, "note": note}


def main():
    inputs = st.load_inputs()
    fleet = inputs[1].set_index("route_id").fleet
    cap = inputs[1].set_index("route_id").capacity

    own = st.build(inputs=inputs)
    # Mốc so sánh = lịch cố định hiện tại (cùng con số với phase1.py), không phải lịch theo dự báo.
    base = own.assign(trips_proposed=own.trips_current,
                      left_behind=(own.forecast_demand - own.trips_current * own.capacity).clip(lower=0))
    base_lb = base.left_behind.sum() / base.date.nunique()
    base_peak = peak_vehicles(base).max()
    rows = [summarize("0_hien_tai_lich_co_dinh", base, base_lb, base_peak,
                      note="Lịch cố định hiện tại, đội xe riêng từng tuyến"),
            summarize("0b_lich_du_bao_doi_xe_rieng", own, base_lb, base_peak,
                      note="Đội xe riêng từng tuyến, lịch theo dự báo (staffing.py)")]

    a, moves, _ = reallocate(inputs)
    rows.append(summarize("a_dieu_xe_giua_tuyen", a, base_lb, base_peak, moves=moves,
                          note=f"Đội xe chung toàn hãng; chuyển tuyến chạy rỗng {DEADHEAD_MIN} phút"))

    # (b) Cùng cách tính với mức (ii) của quy mô đội tài xế, chỉ khác phạm vi: riêng R01/R02.
    need_fleet, b = st.fleet_to_serve_all(TARGET_ROUTES, inputs=inputs)
    extra = int(sum(max(0, need_fleet[r] - fleet[r]) for r in TARGET_ROUTES))
    rows.append(summarize("b_them_xe_R01_R02", b, base_lb, base_peak, extra_veh=extra,
                          capex=extra * BUS_PRICE_VND,
                          note="Thêm " + ", ".join(f"{r}: +{need_fleet[r] - fleet[r]}" for r in TARGET_ROUTES)))

    big = {r: round(cap[r] * BIG_BUS_FACTOR) for r in TARGET_ROUTES}
    c = st.build(inputs=inputs, capacity=big)
    replaced = int(fleet[TARGET_ROUTES].sum())
    rows.append(summarize("c_xe_lon_R01_R02", c, base_lb, base_peak, replaced=replaced,
                          capex=replaced * BIG_BUS_PRICE_VND,
                          note=f"Sức chứa {', '.join(f'{r}: {cap[r]}->{big[r]}' for r in TARGET_ROUTES)}"))

    out = pd.DataFrame(rows)
    OUT.mkdir(exist_ok=True)
    out.to_csv(OUT / "fleet_options.csv", index=False, encoding="utf-8-sig")
    show = out.drop(columns="note").copy()
    show["capex_vnd_estimate"] = (show.capex_vnd_estimate / 1e9).map("{:.1f} tỷ".format)
    print("Phương án đội xe (tuần 01–07/12, khách bị bỏ lại tính trung bình/ngày):")
    print(show.to_string(index=False))
    for r in rows:
        print(f"  {r['option']}: {r['note']}")


if __name__ == "__main__":
    main()
