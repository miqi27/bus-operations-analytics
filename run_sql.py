"""Chạy từng truy vấn trong sql/analysis.sql trên bus.db, xuất output/<tên>.csv và in tóm tắt.

Chạy: python run_sql.py   (cần chạy generate_data.py trước để có bus.db)
"""
import csv
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "output"


def load_queries(path):
    """Tách file SQL theo dòng '-- name: <tên>' -> {tên: câu SQL}."""
    parts = re.split(r"^-- name:\s*(\w+)\s*$", path.read_text(encoding="utf-8"), flags=re.M)
    queries = dict(zip(parts[1::2], (q.strip() for q in parts[2::2])))
    assert queries, f"Không tìm thấy truy vấn '-- name:' nào trong {path}"
    return queries


def main():
    db = ROOT / "bus.db"
    if not db.exists():
        raise SystemExit("Chưa có bus.db - chạy generate_data.py trước.")
    con = sqlite3.connect(db)
    OUT.mkdir(exist_ok=True)

    results = {}
    for name, sql in load_queries(ROOT / "sql" / "analysis.sql").items():
        cur = con.execute(sql)
        cols = [c[0] for c in cur.description]
        rows = cur.fetchall()
        with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerows(rows)
        results[name] = [dict(zip(cols, r)) for r in rows]
        print(f"{name:24s} {len(rows):>7,} dòng -> output/{name}.csv")
    con.close()
    summarize(results)


def summarize(results):
    lf = sorted(results["load_factor"], key=lambda r: r["load_factor"])
    cell = lambda r: f"  {r['route_id']} {r['hour']:02d}h {r['day_type']:8s} {r['load_factor']:6.1%}  {r['flag']}"
    print("\n5 ô tuyến-giờ quá tải nhất:")
    print("\n".join(cell(r) for r in lf[:-6:-1]))
    print("5 ô tuyến-giờ rỗng nhất:")
    print("\n".join(cell(r) for r in lf[:5]))

    fuel = results["fuel_deviation"]
    for kind in ("vehicle", "driver"):
        print(f"\nTop lệch nhiên liệu ({kind}):")
        for r in [r for r in fuel if r["entity_type"] == kind][:3]:
            print(f"  #{r['deviation_rank']} {r['entity_id']} ({r['route_id']}) "
                  f"{r['l_per_km']:.3f} L/km vs tuyến {r['route_l_per_km_excl_self']:.3f} -> {r['deviation_pct']:+.1f}%")


if __name__ == "__main__":
    main()
