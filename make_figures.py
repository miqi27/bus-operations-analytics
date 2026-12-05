"""Vẽ các hình dùng trong README (đọc kết quả trong output/, không tính lại gì).

Chạy: python make_figures.py   (sau staffing.py, optimize_shifts.py, fleet_options.py, phase1.py)
Đầu ra: output/figures/peak_gap.png, shift_coverage.png, options.png
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

OUT = Path(__file__).parent / "output"
FIG = OUT / "figures"
DAY = "2026-12-01"
NOTE = "Simulated data"


def style(ax):
    ax.grid(axis="y", alpha=0.3)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def finish(fig, ax, name):
    style(ax)
    fig.text(0.99, 0.01, NOTE, ha="right", va="bottom", fontsize=7, color="0.5")
    fig.savefig(FIG / name, dpi=130, bbox_inches="tight")
    plt.close(fig)


def peak_gap(staff):
    """Nhu cầu dự báo theo giờ vs sức chở của lịch hiện tại, R01 và R02, thứ Ba."""
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8), sharey=True)
    for ax, rid in zip(axes, ("R01", "R02")):
        d = staff[(staff.date == DAY) & (staff.route_id == rid) & staff.hour.between(5, 21)]
        ax.bar(d.hour, d.forecast_demand, color="tab:blue", alpha=0.75, label="Forecast demand")
        ax.step(d.hour, d.trips_current * d.capacity, where="mid", color="black", lw=2,
                label="Seats offered (current timetable)")
        ax.set(title=f"{rid}, Tue 1 Dec", xlabel="Hour of departure", xticks=range(5, 22, 2))
        style(ax)
    axes[0].set_ylabel("Passengers per hour")
    axes[1].legend(fontsize=8, loc="upper right", frameon=False)
    fig.suptitle("Peak demand exceeds current capacity by up to 60%", x=0.01, y=1.04, ha="left", fontsize=12)
    finish(fig, axes[1], "peak_gap.png")


def shift_coverage(staff, cov):
    """Tài xế cần theo giờ vs tài xế đang lái: lịch hiện tại và phương án tối ưu."""
    c = cov[cov.date == DAY]
    cur = staff[staff.date == DAY].groupby("hour").vehicles_current.sum().reindex(c.hour, fill_value=0)
    fig, ax = plt.subplots(figsize=(10, 3.8))
    ax.fill_between(c.hour, c.drivers_needed, step="mid", color="tab:blue", alpha=0.25,
                    label="Drivers needed (forecast timetable)")
    ax.step(c.hour, c.drivers_on_duty, where="mid", color="tab:blue", lw=2, label="On duty, optimised rota")
    ax.step(c.hour, cur.values, where="mid", color="0.35", lw=1.5, ls="--", label="Driving, current timetable")
    ax.set(xlabel="Hour (24 = midnight)", ylabel="Drivers", xticks=list(c.hour)[::2],
           title="Optimised rota puts drivers on duty exactly when the forecast needs them (Tue 1 Dec)")
    ax.legend(fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=3)
    finish(fig, ax, "shift_coverage.png")


def options(fleet, phase1):
    """Khách bị bỏ lại/ngày và vốn đầu tư theo phương án."""
    labels = {"0_hien_tai_lich_co_dinh": "Current timetable",
              "0b_lich_du_bao_doi_xe_rieng": "Forecast timetable,\nown-route fleets",
              "a_dieu_xe_giua_tuyen": "Phase 1: shared fleet\n(20-min deadhead)",
              "b_them_xe_R01_R02": "Buy 22 buses\n(R01/R02)",
              "c_xe_lon_R01_R02": "Larger buses\n(R01/R02, 33 replaced)"}
    assert fleet.left_behind_per_day.iloc[0] == phase1.left_behind_per_day.iloc[0]   # một mốc hiện trạng chung
    rows = [(labels[o], lb, cap / 1e9) for o, lb, cap in zip(fleet.option, fleet.left_behind_per_day,
                                                             fleet.capex_vnd_estimate)]
    fig, ax = plt.subplots(figsize=(10, 3.8))
    names, lbs, capex = zip(*rows)
    bars = ax.barh(names[::-1], lbs[::-1], color=["tab:blue" if c == 0 else "tab:orange" for c in capex[::-1]])
    for b, c in zip(bars, capex[::-1]):
        ax.text(b.get_width() + 15, b.get_y() + b.get_height() / 2,
                f"{b.get_width():,.0f}" + (f"  ·  capex ≈ {c:.0f} bn VND" if c else "  ·  no capex"),
                va="center", fontsize=8)
    ax.set(xlabel="Passengers left behind per day (1–7 Dec forecast)",
           title="Sharing the fleet removes ~80% of left-behind passengers without new buses")
    ax.set_xlim(0, max(lbs) * 1.45)
    ax.grid(axis="x", alpha=0.3)
    finish(fig, ax, "options.png")


def main():
    FIG.mkdir(parents=True, exist_ok=True)
    staff = pd.read_csv(OUT / "staffing_hourly.csv")
    peak_gap(staff)
    shift_coverage(staff, pd.read_csv(OUT / "shift_coverage.csv"))
    options(pd.read_csv(OUT / "fleet_options.csv"), pd.read_csv(OUT / "phase1.csv"))
    print("Đã vẽ output/figures/peak_gap.png, shift_coverage.png, options.png")


if __name__ == "__main__":
    main()
