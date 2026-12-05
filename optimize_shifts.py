"""Bước 5: xếp ca tài xế toàn hãng cho ngày đại diện bằng quy hoạch nguyên (PuLP + CBC).

Chạy: python optimize_shifts.py   (cần output/staffing_hourly.csv từ staffing.py)
Đầu ra: output/shift_plan.csv, output/shift_coverage.csv, output/plan_comparison.csv, output/sensitivity.csv

Đơn vị chi phí: 1 = lương một ca chuẩn 8 giờ (tức 1/8 cho mỗi giờ trả lương).
Giờ >= 24 nghĩa là sau nửa đêm (xe chạy nốt vòng cuối xuất phát trước 22h).
"""
import math
from pathlib import Path

import pandas as pd
import pulp  # cần PuLP 2.x (có kèm CBC); PuLP 4.x không kèm solver

import staffing

ROOT = Path(__file__).parent
OUT = ROOT / "output"

DAYS = {"2026-12-01": "Thứ Ba", "2026-12-06": "Chủ nhật"}
FIRST_HOUR = 5
SPLIT_PREMIUM = 0.10                # phụ cấp ca gãy
MAX_SPLIT_SHARE = 0.30              # ca gãy ≤ 30% tổng số ca (giả định)
SHORT_HOURS = 4                     # ca ngắn: 4 giờ lái liền, trả 4 giờ
MAX_SHORT_SHARE = 0.20              # ca ngắn ≤ 20% tổng số ca (giả định; không chặn thì toàn ca ngắn)
MAX_CONTINUOUS_DRIVING = 4          # lái liên tục tối đa 4 giờ
MIN_SPLIT_GAP = 3                   # ca gãy: nghỉ giữa 2 nửa ít nhất 3 giờ
CURRENT_DRIVERS = 103
WORK_DAYS_SHARE = 6 / 7             # nghỉ 1 ngày/tuần
ABSENCE_FACTOR = 1.05
SOLVER_SECONDS, SOLVER_GAP = 60, 0.005
OT_RATE = 1.5                       # giờ làm thêm trả 150%
OT_CAP_MONTH = 40                   # trần làm thêm mỗi tài xế mỗi tháng (giờ)
WORK_DAYS_PER_MONTH = 26


def max_run(hours):
    run = best = 0
    for h in range(min(hours), max(hours) + 1):
        run = run + 1 if h in hours else 0
        best = max(best, run)
    return best


def build_shifts(last_hour, split_premium=SPLIT_PREMIUM):
    """List (id, loại, tập giờ lái, giờ trả lương, chi phí). Ca kết thúc muộn nhất lúc last_hour + 1."""
    end = last_hour + 1
    shifts = []
    for start in range(FIRST_HOUR, end - 8 + 1):     # ca liền 8 giờ, nghỉ 1 giờ ở giờ thứ 4 hoặc 5
        for brk in (3, 4):
            shifts.append((f"C{start:02d}b{start + brk:02d}", "continuous",
                           {start + i for i in range(8) if i != brk}, 8, 1.0))
    for s1 in range(FIRST_HOUR, 9):                  # ca gãy: 4 giờ sáng (xong ≤ 12h) + 4 giờ chiều/tối
        for s2 in range(s1 + 4 + MIN_SPLIT_GAP, end - 4 + 1):
            shifts.append((f"S{s1:02d}+{s2:02d}", "split", set(range(s1, s1 + 4)) | set(range(s2, s2 + 4)),
                           8, 1.0 + split_premium))
    for start in range(FIRST_HOUR, end - SHORT_HOURS + 1):   # ca ngắn
        shifts.append((f"K{start:02d}", "short", set(range(start, start + SHORT_HOURS)),
                       SHORT_HOURS, SHORT_HOURS / 8))
    shifts = [s for s in shifts if max_run(s[2]) <= MAX_CONTINUOUS_DRIVING]
    covered = set().union(*(s[2] for s in shifts))
    assert covered >= set(range(FIRST_HOUR, end)), "Có giờ không loại ca nào phủ được"
    return shifts


def solve(need, shifts, split_share=MAX_SPLIT_SHARE, short_share=MAX_SHORT_SHARE):
    prob = pulp.LpProblem("driver_shifts", pulp.LpMinimize)
    x = {s[0]: pulp.LpVariable(s[0], lowBound=0, cat="Integer") for s in shifts}
    prob += pulp.lpSum(cost * x[sid] for sid, _, _, _, cost in shifts)
    for h, n in need.items():                         # phủ đủ mọi giờ: ràng buộc cứng
        prob += pulp.lpSum(x[sid] for sid, _, hrs, _, _ in shifts if h in hrs) >= int(n), f"cover_{h}"
    total = pulp.lpSum(x.values())
    prob += pulp.lpSum(x[s[0]] for s in shifts if s[1] == "split") <= split_share * total, "split_share"
    prob += pulp.lpSum(x[s[0]] for s in shifts if s[1] == "short") <= short_share * total, "short_share"
    # CBC có thể mất rất lâu để chứng minh tối ưu tuyệt đối; dừng khi cách cận dưới ≤ 0,5% hoặc sau 60 giây.
    prob.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=SOLVER_SECONDS, gapRel=SOLVER_GAP))
    assert prob.sol_status in (pulp.LpSolutionOptimal, pulp.LpSolutionIntegerFeasible), prob.sol_status
    return {sid: round(v.value()) for sid, v in x.items()}


def manual_plan(need, shifts):
    """Xếp thủ công: chỉ ca liền, đi từ sớm đến muộn, giờ nào thiếu thì thêm ca bắt đầu ngay giờ đó
    (hoặc muộn nhất có thể), nghỉ ở giờ thứ 5 nếu không trùng giờ đang thiếu."""
    cont = {s[0]: s for s in shifts if s[1] == "continuous"}
    latest = max(int(sid[1:3]) for sid in cont)
    counts = dict.fromkeys(cont, 0)
    for h, n in need.items():
        on = sum(c for sid, c in counts.items() if h in cont[sid][2])
        if on < n:
            start = min(h, latest)
            sid = next(f"C{start:02d}b{start + b:02d}" for b in (4, 3) if start + b != h)
            counts[sid] += n - on
    return counts


def evaluate(name, counts, shifts, need):
    by_id = {s[0]: s for s in shifts}
    on = {h: sum(c for sid, c in counts.items() if h in by_id[sid][2]) for h in need.index}
    paid = sum(c * by_id[sid][3] for sid, c in counts.items())
    return plan_row(name, sum(counts.values()), paid, sum(c * by_id[sid][4] for sid, c in counts.items()),
                    on, need), on


def plan_row(name, drivers, paid, cost, on, need, overtime=0):
    """idle_hours = giờ trả lương nhưng không lái chuyến nào mà dự báo cần (nghỉ giữa ca, dư người, chạy thừa)."""
    useful = sum(min(on[h], need[h]) for h in need.index)
    hours = [h for h in need.index if need[h] > 0]
    return {"plan": name, "drivers": drivers, "paid_hours": paid, "overtime_hours": overtime,
            "ot_hours_per_driver_month": round(overtime / drivers * WORK_DAYS_PER_MONTH, 1),
            "ot_cap_month": OT_CAP_MONTH,
            "idle_hours": paid - useful,
            "cost": round(cost, 1), "pct_hours_covered": round(100 * sum(on[h] >= need[h] for h in hours) / len(hours), 1)}


def current_plan(staff_day, need):
    """Hiện trạng: 103 tài xế biên chế, mỗi ngày ~6/7 số đó đi làm 1 ca 8 giờ; lịch cố định nên số tài xế
    đang lái mỗi giờ = số xe lịch hiện tại cần (mô phỏng 15 phút)."""
    working = math.floor(CURRENT_DRIVERS * WORK_DAYS_SHARE)
    cur = staff_day.groupby("hour").vehicles_current.sum()
    on = {h: int(cur.get(h, 0)) for h in need.index}
    # Lịch hiện tại cần nhiều giờ lái hơn working × 8 thì phần vượt là làm thêm giờ (tính cùng đơn giá).
    paid = max(working * 8, int(cur.sum()))
    ot = paid - working * 8   # phần vượt là làm thêm giờ, trả × OT_RATE
    return plan_row("1_hien_trang", working, paid, (working * 8 + ot * OT_RATE) / 8, on, need, overtime=ot)


def need_of(staff, day):
    n = staff[staff.date == day].groupby("hour").drivers_needed.sum()
    n = n[n.index >= FIRST_HOUR]
    return n.reindex(range(FIRST_HOUR, n[n > 0].index.max() + 1), fill_value=0)


def optimize_day(staff, day, split_premium=SPLIT_PREMIUM, split_share=MAX_SPLIT_SHARE):
    need = need_of(staff, day)
    shifts = build_shifts(need.index.max(), split_premium)
    counts = solve(need, shifts, split_share)
    return need, shifts, counts


def main():
    staff = pd.read_csv(OUT / "staffing_hourly.csv")
    plan_rows, cov_rows, comp_rows = [], [], []
    tue_drivers = None
    for day, label in DAYS.items():
        need, shifts, counts = optimize_day(staff, day)
        opt, on = evaluate("3_toi_uu", counts, shifts, need)
        man, _ = evaluate("2_thu_cong_ca_lien", manual_plan(need, shifts), shifts, need)
        cur = current_plan(staff[staff.date == day], need)
        assert opt["pct_hours_covered"] == 100 and man["pct_hours_covered"] == 100
        comp_rows += [{"date": day, **r} for r in (cur, man, opt)]
        if day == "2026-12-01":
            tue_drivers = opt["drivers"]
        by_id = {s[0]: s for s in shifts}
        plan_rows += [{"date": day, "shift_id": sid, "type": by_id[sid][1],
                       "driving_hours": " ".join(f"{h % 24}h" for h in sorted(by_id[sid][2])), "drivers": c}
                      for sid, c in counts.items() if c]
        cov_rows += [{"date": day, "hour": h, "drivers_needed": int(need[h]), "drivers_on_duty": on[h],
                      "surplus": on[h] - int(need[h])} for h in need.index]

    OUT.mkdir(exist_ok=True)
    pd.DataFrame(plan_rows).to_csv(OUT / "shift_plan.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(cov_rows).to_csv(OUT / "shift_coverage.csv", index=False, encoding="utf-8-sig")
    comp = pd.DataFrame(comp_rows)
    comp.to_csv(OUT / "plan_comparison.csv", index=False, encoding="utf-8-sig")
    print("So sánh 3 phương án xếp ca (chi phí: 1 = một ca chuẩn 8 giờ):")
    print(comp.to_string(index=False))

    sens = sensitivity(staff)
    sens.to_csv(OUT / "sensitivity.csv", index=False, encoding="utf-8-sig")
    print("\nĐộ nhạy (đổi từng tham số, các tham số khác giữ mặc định):")
    print(sens.pivot_table(index=["param", "value"], columns="date",
                           values=["drivers", "cost", "split_shifts"]).to_string())

    pool = driver_pool(staff, comp, tue_drivers)
    pool.to_csv(OUT / "driver_pool.csv", index=False, encoding="utf-8-sig")
    print(f"\nQuy mô đội tài xế (T3 01/12; đội = người đi làm/ngày × 7/6 × {ABSENCE_FACTOR}; hiện có {CURRENT_DRIVERS}):")
    print(pool.to_string(index=False))


def driver_pool(staff, comp, tue_drivers):
    """(i) Chạy lịch hiện tại, làm thêm ≤ OT_CAP_MONTH; (ii) chạy lịch đề xuất chở hết khách (bỏ giới hạn
    đội xe nên cần mua thêm xe). Kèm mức lịch đề xuất với đội xe hiện tại để tham chiếu."""
    day = "2026-12-01"
    cost_of = lambda plan: comp[(comp.date == day) & (comp.plan == plan)].cost.iloc[0]
    base_cost = cost_of("1_hien_trang")
    pool = lambda n: math.ceil(n * 7 / 6 * ABSENCE_FACTOR)
    fleet = staff.groupby("route_id").fleet.first()

    def row(level, n, cost, ot=0, extra=0):
        return {"level": level, "working_per_day": n, "driver_pool": pool(n),
                "vs_current_103": pool(n) - CURRENT_DRIVERS,
                "ot_hours_per_driver_month": round(ot / n * WORK_DAYS_PER_MONTH, 1), "extra_vehicles": extra,
                "cost_per_day": round(cost, 1), "cost_vs_hien_trang": round(cost - base_cost, 1)}

    # (i) Như mô hình hiện trạng (giờ trả lương = giờ lái lịch cố định), mỗi người làm thêm ≤ trần/tháng.
    drive = int(staff[staff.date == day].vehicles_current.sum())
    n = math.ceil(drive / (8 + OT_CAP_MONTH / WORK_DAYS_PER_MONTH))
    ot = max(0, drive - 8 * n)
    rows = [row("i_lich_hien_tai_OT_trong_tran", n, (8 * n + OT_RATE * ot) / 8, ot=ot),
            row("tham_chieu_lich_de_xuat_doi_xe_hien_tai", tue_drivers, cost_of("3_toi_uu"))]

    # (ii) Đủ xe chạy đúng số chuyến cần ở mọi giờ (load factor ≤ 0,85, không còn khách bị bỏ lại).
    # Cùng hàm với phương án (b) của fleet_options.py, nhưng phạm vi cả 5 tuyến.
    need_fleet, free = staffing.fleet_to_serve_all(list(fleet.index))
    assert free.left_behind.sum() == 0
    need, shifts, counts = optimize_day(free, day)
    r, _ = evaluate("full", counts, shifts, need)
    by_route = {k: max(0, int(need_fleet[k] - fleet[k])) for k in fleet.index}
    rows.append(row("ii_lich_de_xuat_cho_het_khach", r["drivers"], r["cost"], extra=sum(by_route.values())))
    out = pd.DataFrame(rows)
    out["extra_vehicles_by_route"] = ["", "", ", ".join(f"{k} +{v}" for k, v in by_route.items() if v)]
    return out


def sensitivity(staff):
    rows = []
    variants = [("split_premium", v, dict(split_premium=v)) for v in (0.0, 0.10, 0.20)] + \
               [("max_split_share", v, dict(split_share=v)) for v in (0.20, 0.30, 0.40)]
    inputs = staffing.load_inputs()
    for v in (0.75, 0.85, 0.95):
        variants.append(("target_load", v, dict(staff=staffing.build(target_load=v, inputs=inputs))))
    for param, value, kw in variants:
        st = kw.pop("staff", staff)
        for day in DAYS:
            need, shifts, counts = optimize_day(st, day, **kw)
            r, _ = evaluate("opt", counts, shifts, need)
            kinds = {s[0]: s[1] for s in shifts}
            rows.append({"param": param, "value": value, "date": day, "drivers": r["drivers"],
                         "split_shifts": sum(c for sid, c in counts.items() if kinds[sid] == "split"),
                         "short_shifts": sum(c for sid, c in counts.items() if kinds[sid] == "short"),
                         "paid_hours": r["paid_hours"], "idle_hours": r["idle_hours"], "cost": r["cost"],
                         "driver_hours_needed": int(need.sum())})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    main()
