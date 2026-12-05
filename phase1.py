"""Giai đoạn 1 = xếp ca tối ưu + điều xe giữa các tuyến (có chạy rỗng), không mua thêm xe.

So với hiện trạng: tài xế đi làm/ngày, đội cần có, chi phí/ngày, làm thêm/người/tháng, khách bị bỏ lại/ngày.
Ngày đại diện cho tài xế và chi phí: thứ Ba 01/12; khách bị bỏ lại: trung bình 7 ngày 01–07/12.

Chạy: python phase1.py   (sau staffing.py và optimize_shifts.py)
Đầu ra: output/phase1.csv
"""
import math
from pathlib import Path

import pandas as pd

import fleet_options as fo
import optimize_shifts as opt
import staffing as st

OUT = Path(__file__).parent / "output"
DAY = "2026-12-01"


def main():
    inputs = st.load_inputs()
    realloc, moves, need_by_day = fo.reallocate(inputs)

    need = pd.Series(need_by_day[DAY]).sort_index()
    need = need[need.index >= opt.FIRST_HOUR].reindex(range(opt.FIRST_HOUR, need.index.max() + 1), fill_value=0)
    shifts = opt.build_shifts(need.index.max())
    counts = opt.solve(need, shifts)
    r, _ = opt.evaluate("phase1", counts, shifts, need)
    assert r["pct_hours_covered"] == 100

    # Hiện trạng: lịch cố định, đội xe riêng từng tuyến, 103 tài xế (số liệu từ optimize_shifts.py).
    comp = pd.read_csv(OUT / "plan_comparison.csv")
    cur = comp[(comp.date == DAY) & (comp.plan == "1_hien_trang")].iloc[0]
    staff = pd.read_csv(OUT / "staffing_hourly.csv")
    svc = staff[staff.hour.isin(st.SERVICE_HOURS)]
    cur_lb = (svc.forecast_demand - svc.trips_current * svc.capacity).clip(lower=0).sum() / svc.date.nunique()

    rows = [
        {"scenario": "hien_trang", "working_per_day": int(cur.drivers), "driver_pool": opt.CURRENT_DRIVERS,
         "cost_per_day": cur.cost, "ot_hours_per_driver_month": cur.ot_hours_per_driver_month,
         "left_behind_per_day": round(cur_lb), "extra_vehicles": 0, "transfers_per_day": 0.0},
        {"scenario": "giai_doan_1", "working_per_day": r["drivers"],
         "driver_pool": math.ceil(r["drivers"] * 7 / 6 * opt.ABSENCE_FACTOR), "cost_per_day": r["cost"],
         "ot_hours_per_driver_month": 0.0, "left_behind_per_day": round(realloc.left_behind.sum() / realloc.date.nunique()),
         "extra_vehicles": 0, "transfers_per_day": round(moves.transfers.mean(), 1)},
    ]
    out = pd.DataFrame(rows)
    base = out.iloc[0]
    out["cost_vs_hien_trang"] = (out.cost_per_day - base.cost_per_day).round(1)
    out["left_behind_vs_hien_trang"] = out.left_behind_per_day - base.left_behind_per_day
    OUT.mkdir(exist_ok=True)
    out.to_csv(OUT / "phase1.csv", index=False, encoding="utf-8-sig")
    print("Giai đoạn 1 (xếp ca tối ưu + điều xe giữa tuyến) so với hiện trạng:")
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
