"""Chạy toàn bộ quy trình từ đầu: sinh dữ liệu -> SQL -> dự báo -> nhu cầu xe/tài xế -> xếp ca -> phương án
đội xe -> Giai đoạn 1 -> hình -> Excel -> Power BI (bảng CSV và dự án .pbip). Dừng ngay khi một bước lỗi.

Chạy: python run_all.py   (khoảng 5 phút; forecast.py và optimize_shifts.py lâu nhất)
"""
import os
import subprocess
import sys
import time
from pathlib import Path

STEPS = ["generate_data.py", "run_sql.py", "forecast.py", "staffing.py", "optimize_shifts.py",
         "fleet_options.py", "phase1.py", "make_figures.py", "excel_solver_mini.py", "export_powerbi.py",
         "powerbi/build_pbip.py"]


def main():
    root = Path(__file__).parent
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}   # in tiếng Việt được trên console Windows
    for step in STEPS:
        t0 = time.time()
        print(f"\n=== {step} ===", flush=True)
        subprocess.run([sys.executable, step], cwd=root, env=env, check=True)
        print(f"--- {step}: {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
