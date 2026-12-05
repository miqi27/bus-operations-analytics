"""Dự báo nhu cầu (demand) theo ngày cho từng tuyến, chọn mô hình tốt nhất, chia ra theo giờ.

Chạy: python forecast.py   (cần bus.db từ generate_data.py)
Đầu ra: output/forecast_metrics.csv, output/forecast_hourly.csv, output/figures/test_<tuyến>.png
"""
import itertools
import sqlite3
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates
import matplotlib.pyplot as plt
import matplotlib.ticker
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tsa.statespace.sarimax import SARIMAX

ROOT = Path(__file__).parent
OUT = ROOT / "output"
TEST_START = "2026-11-17"                 # 14 ngày cuối 17–30/11 làm tập kiểm tra
FUTURE = pd.date_range("2026-12-01", "2026-12-07", freq="D")
EXOG = ["is_rain", "is_holiday"]
SHARE_WEEKS = 8
PEAK_HOURS = [6, 7, 8, 16, 17, 18]


# ---------- mô hình: nhận chuỗi huấn luyện (+ exog), trả về dự báo cho `index` ----------
def seasonal_naive(y, index, **_):
    # Cùng thứ của tuần cuối cùng trong tập huấn luyện (không nhìn trộm tập kiểm tra).
    last_week = y.iloc[-7:]
    return pd.Series([last_week[last_week.index.dayofweek == d.dayofweek].iloc[0] for d in index], index)


def holt_winters(y, index, **_):
    fit = ExponentialSmoothing(y, trend="add", seasonal="add", seasonal_periods=7).fit()
    return pd.Series(fit.forecast(len(index)).values, index)


ORDERS = {}  # route_id -> ((p,0,q), (P,1,Q,7)), chọn bằng AIC trên tập huấn luyện


def fit_sarimax(y, x, order, seasonal_order):
    return SARIMAX(y, exog=x, order=order, seasonal_order=seasonal_order, trend="c").fit(disp=False)


def sarimax(y, index, x_train, x_future):
    fit = fit_sarimax(y, x_train, *ORDERS[y.name])
    return pd.Series(fit.forecast(len(index), exog=x_future).values, index)


def select_orders(train, x_train):
    """Lưới nhỏ p,q ∈ {0,1,2}, P,Q ∈ {0,1}, d=0, D=1, s=7; lấy bộ có AIC nhỏ nhất cho từng tuyến."""
    rows = []
    for r in train.columns:
        best = min((fit_sarimax(train[r], x_train, (p, 0, q), (P, 1, Q, 7)).aic, (p, 0, q), (P, 1, Q, 7))
                   for p, q, P, Q in itertools.product((0, 1, 2), (0, 1, 2), (0, 1), (0, 1)))
        ORDERS[r] = best[1:]
        rows.append({"route_id": r, "order": str(best[1]), "seasonal_order": str(best[2]),
                     "aic": round(best[0], 1)})
    return pd.DataFrame(rows)


MODELS = {"seasonal_naive": seasonal_naive, "holt_winters": holt_winters, "sarimax": sarimax}
# Kịch bản -> (mô hình, có biết trước is_rain của tập kiểm tra không)
SCENARIOS = {"seasonal_naive": ("seasonal_naive", True), "holt_winters": ("holt_winters", True),
             "sarimax_rain_known": ("sarimax", True), "sarimax_rain_unknown": ("sarimax", False)}
# Chỉ chọn trong các kịch bản không dùng thông tin mưa tương lai: lúc dự báo thật ta không biết trước mưa.
SELECTABLE = ["seasonal_naive", "holt_winters", "sarimax_rain_unknown"]


def load():
    con = sqlite3.connect(ROOT / "bus.db")
    hourly = pd.read_sql("""SELECT h.service_date, h.hour, h.route_id, h.demand, c.weekday
                            FROM hourly_demand h JOIN calendar c ON c.date = h.service_date""",
                         con, parse_dates=["service_date"])
    cal = pd.read_sql("SELECT * FROM calendar", con, parse_dates=["date"], index_col="date").asfreq("D")
    # Năng lực chở hiện tại mỗi giờ (ngày thường) = tổng sức chứa các chuyến xuất phát trong giờ đó.
    supply = pd.read_sql("""SELECT t.route_id, CAST(substr(scheduled_departure,1,2) AS INTEGER) AS hour,
                                   1.0 * SUM(capacity) / COUNT(DISTINCT service_date) AS capacity_per_hour
                            FROM trips t JOIN calendar c ON c.date = t.service_date
                            WHERE c.is_weekend = 0 AND c.is_holiday = 0 GROUP BY 1, 2""", con)
    con.close()
    daily = hourly.pivot_table(index="service_date", columns="route_id", values="demand", aggfunc="sum").asfreq("D")
    assert not daily.isna().any().any(), "Thiếu ngày trong chuỗi demand"
    return hourly, daily, cal.astype(float), supply


def evaluate(daily, cal):
    train, test = daily[daily.index < TEST_START], daily[daily.index >= TEST_START]
    assert len(test) == 14, len(test)
    x_train, x_test = cal.loc[train.index, EXOG], cal.loc[test.index, EXOG]
    orders = select_orders(train, x_train)
    preds, rows = {}, []
    for name, (model, rain_known) in SCENARIOS.items():
        x_future = x_test if rain_known else x_test.assign(is_rain=0.0)
        p = pd.DataFrame({r: MODELS[model](train[r], test.index, x_train=x_train, x_future=x_future)
                          for r in daily.columns})
        p["TOTAL"] = p.sum(axis=1)
        preds[name] = p
        actual = test.assign(TOTAL=test.sum(axis=1))
        for r in p.columns:
            err = (p[r] - actual[r]).abs()
            rows.append({"model": name, "route_id": r, "mae": round(err.mean(), 1),
                         "mape_pct": round(100 * (err / actual[r]).mean(), 2)})
    return pd.DataFrame(rows), preds, train, test, orders


def hourly_shares(hourly):
    """Tỉ trọng từng giờ trong ngày, theo tuyến × loại ngày, trên 8 tuần gần nhất."""
    recent = hourly[hourly.service_date > hourly.service_date.max() - pd.Timedelta(weeks=SHARE_WEEKS)]
    recent = recent.assign(day_type=recent.weekday.map(day_type))
    tot = recent.groupby(["route_id", "day_type", "hour"]).demand.sum()
    return tot / tot.groupby(level=["route_id", "day_type"]).transform("sum")


def day_type(isoweekday):
    return {6: "sat", 7: "sun"}.get(isoweekday, "weekday")


PLOT_STYLE = {"seasonal_naive": dict(color="tab:blue", ls=":", lw=1.2),
              "holt_winters": dict(color="tab:orange", ls="--", lw=1.2),
              "sarimax_rain_known": dict(color="tab:green", ls="-.", lw=1.2),
              "sarimax_rain_unknown": dict(color="tab:red", ls="-", lw=1.8)}


def plot(train, test, preds, metrics, cal):
    (OUT / "figures").mkdir(parents=True, exist_ok=True)
    mape = metrics.set_index(["model", "route_id"]).mape_pct
    rain_days = cal.index[(cal.is_rain == 1) & (cal.index >= train.index[-28])]
    for r in test.columns:
        fig, ax = plt.subplots(figsize=(11, 4.5))
        ax.axvspan(test.index[0] - pd.Timedelta(hours=12), test.index[-1] + pd.Timedelta(hours=12),
                   color="0.94", label="Tập kiểm tra")
        for i, d in enumerate(rain_days):
            ax.axvspan(d - pd.Timedelta(hours=12), d + pd.Timedelta(hours=12), color="tab:cyan", alpha=0.25,
                       label="Ngày mưa" if i == 0 else None)
        ax.plot(train[r].iloc[-28:], color="0.55", lw=1.2, label="Thực tế (huấn luyện)")
        ax.plot(test[r], color="black", lw=2.2, marker="o", ms=3, label="Thực tế (kiểm tra)")
        for name, p in preds.items():
            ax.plot(p[r], **PLOT_STYLE[name], label=f"{name} (MAPE {mape[name, r]:.1f}%)")
        ax.set(title=f"{r}: nhu cầu theo ngày – thực tế vs dự báo, 17–30/11 (dữ liệu mô phỏng)",
               ylabel="Khách/ngày")
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}".replace(",", ".")))
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%d/%m"))
        ax.grid(axis="y", alpha=0.3)
        ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False)
        fig.savefig(OUT / "figures" / f"test_{r}.png", dpi=120, bbox_inches="tight")
        plt.close(fig)


def main():
    warnings.filterwarnings("ignore", module="statsmodels")  # cảnh báo hội tụ/tần suất, không ảnh hưởng kết quả
    OUT.mkdir(exist_ok=True)
    hourly, daily, cal, supply = load()

    metrics, preds, train, test, orders = evaluate(daily, cal)
    metrics.to_csv(OUT / "forecast_metrics.csv", index=False, encoding="utf-8-sig")
    orders.to_csv(OUT / "sarimax_orders.csv", index=False, encoding="utf-8-sig")
    plot(train, test, preds, metrics, cal)

    total = metrics[metrics.route_id == "TOTAL"].set_index("model").mape_pct
    best_scenario = total[SELECTABLE].idxmin()
    best = SCENARIOS[best_scenario][0]

    # Huấn luyện lại trên toàn bộ dữ liệu, dự báo 01–07/12, giả định không mưa, không lễ.
    x_future = pd.DataFrame(0.0, index=FUTURE, columns=EXOG)
    fc = pd.DataFrame({r: MODELS[best](daily[r], FUTURE, x_train=cal.loc[daily.index, EXOG], x_future=x_future)
                       for r in daily.columns})

    shares = hourly_shares(hourly)
    rows = [{"date": d.date().isoformat(), "hour": h, "route_id": r,
             "forecast_demand": round(fc.at[d, r] * s, 1)}
            for d in FUTURE for r in fc.columns
            for h, s in shares.loc[(r, day_type(d.isoweekday()))].items()]
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "forecast_hourly.csv", index=False, encoding="utf-8-sig")

    # Tự kiểm tra: tỉ trọng mỗi ngày cộng lại = 1, tổng theo giờ khớp dự báo ngày.
    assert (shares.groupby(level=["route_id", "day_type"]).sum().sub(1).abs() < 1e-9).all()
    back = out.groupby(["date", "route_id"]).forecast_demand.sum().unstack()
    assert (back.values - fc.values).max() < 1.0 and len(out) == 7 * 5 * 17

    summary(metrics, total, best_scenario, out, supply, orders)


def summary(metrics, total, best, out, supply, orders):
    print("Tham số SARIMAX chọn theo AIC (trên tập huấn luyện):")
    print(orders.to_string(index=False))
    print("\nMAPE (%) trên tập kiểm tra 17–30/11:")
    print(metrics.pivot(index="route_id", columns="model", values="mape_pct")[list(SCENARIOS)].to_string())
    runner = total[SELECTABLE].drop(best).idxmin()
    print(f"\nMô hình chọn: {best}. Lý do: MAPE tổng thấp nhất ({total[best]:.2f}%, so với {runner} "
          f"{total[runner]:.2f}%) trong các kịch bản không biết trước mưa (giống điều kiện dự báo thật).")

    wk = out[pd.to_datetime(out.date).dt.dayofweek < 5]
    peak = (wk[wk.hour.isin(PEAK_HOURS)].groupby(["route_id", "hour"]).forecast_demand.mean()
            .reset_index().merge(supply, on=["route_id", "hour"]))
    peak = peak[peak.route_id.isin(["R01", "R02"])]
    peak["ratio"] = peak.forecast_demand / peak.capacity_per_hour
    print("\nGiờ cao điểm ngày thường 01–07/12 (R01/R02): demand dự báo vs sức chứa hiện tại mỗi giờ")
    print(peak.round({"forecast_demand": 0, "capacity_per_hour": 0, "ratio": 2}).to_string(index=False))


if __name__ == "__main__":
    main()
