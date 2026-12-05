"""Tạo excel/shift_solver_mini.xlsx: bài toán xếp ca thu nhỏ (riêng R01, thứ Ba 01/12) để giải bằng Excel Solver,
điền sẵn lời giải PuLP vào ô biến để đối chiếu.

Chạy: python excel_solver_mini.py   (cần output/staffing_hourly.csv từ staffing.py)
"""
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import optimize_shifts as opt

ROOT = Path(__file__).parent
XLSX = ROOT / "excel" / "shift_solver_mini.xlsx"
ROUTE, DAY = "R01", "2026-12-01"
HOURS = list(range(5, 25))          # 5h..24h (24 = 0h hôm sau)
BOLD, HEAD = Font(bold=True), PatternFill("solid", fgColor="DDEBF7")
VAR_FILL, OBJ_FILL = PatternFill("solid", fgColor="FFF2CC"), PatternFill("solid", fgColor="E2EFDA")


def solve_with_pulp():
    staff = pd.read_csv(ROOT / "output" / "staffing_hourly.csv")
    need = (staff[(staff.date == DAY) & (staff.route_id == ROUTE)].groupby("hour").drivers_needed.sum()
            .reindex(HOURS, fill_value=0))
    # Bản thu nhỏ chỉ dùng ca liền và ca gãy (không có ca ngắn).
    shifts = [s for s in opt.build_shifts(HOURS[-1]) if s[1] in ("continuous", "split")]
    opt.SOLVER_GAP = 0.0   # bài nhỏ: giải tới tối ưu tuyệt đối để khớp Solver (Integer Optimality = 0%)
    counts = opt.solve(need, shifts, opt.MAX_SPLIT_SHARE, short_share=0)
    cost = sum(c * s[4] for s, c in zip(shifts, (counts[s[0]] for s in shifts)))
    return need, shifts, counts, cost


def header(ws, row, values):
    for j, v in enumerate(values, 1):
        c = ws.cell(row, j, v)
        c.font, c.fill = BOLD, HEAD


def build(need, shifts, counts, cost):
    wb = Workbook()

    # ---------- Inputs ----------
    ws = wb.active
    ws.title = "Inputs"
    ws["A1"] = f"Đầu vào – tuyến {ROUTE}, thứ Ba {DAY} (dữ liệu mô phỏng)"
    ws["A1"].font = Font(bold=True, size=13)
    header(ws, 3, ["Giờ", "Số tài xế cần"])
    for i, h in enumerate(HOURS):
        ws.cell(4 + i, 1, h)
        ws.cell(4 + i, 2, int(need[h]))
    ws.cell(4 + len(HOURS), 1, "Giờ 24 = 0h hôm sau (xe chạy nốt vòng cuối).").font = Font(italic=True)

    ws["D1"], ws["E1"] = "Phụ cấp ca gãy", opt.SPLIT_PREMIUM
    ws["D2"], ws["E2"] = "Tỉ lệ ca gãy tối đa", opt.MAX_SPLIT_SHARE
    ws["E1"].number_format = ws["E2"].number_format = "0%"
    header(ws, 3, ["Giờ", "Số tài xế cần", None, "Mã ca", "Loại", "Bắt đầu", "Nghỉ / bắt đầu nửa sau",
                   "Số giờ lái", "Chi phí"])
    for i, (sid, kind, hrs, _, _) in enumerate(shifts):
        r = 4 + i
        start = min(hrs)
        second = int(sid[4:6])   # C05b09 -> giờ nghỉ 9h; S05+12 -> nửa sau bắt đầu 12h
        ws.cell(r, 4, sid)
        ws.cell(r, 5, "ca liền" if kind == "continuous" else "ca gãy")
        ws.cell(r, 6, start)
        ws.cell(r, 7, second)
        ws.cell(r, 8, len(hrs))
        ws.cell(r, 9, f'=1*(1+IF(E{r}="ca gãy",$E$1,0))').number_format = "0.00"
    ws.cell(5 + len(shifts), 4, "Chi phí: 1 = lương một ca chuẩn 8 giờ; ca gãy cộng phụ cấp ở ô E1.").font = Font(italic=True)
    for col, w in zip("ABCDEFGHI", (8, 14, 3, 10, 10, 9, 22, 10, 9)):
        ws.column_dimensions[col].width = w

    # ---------- Model ----------
    m = wb.create_sheet("Model")
    m["A1"] = "Mô hình: ma trận ca × giờ (1 = ca đó đang lái giờ đó). Ô vàng = biến, ô xanh lá = mục tiêu."
    m["A1"].font = BOLD
    first, last = 4, 3 + len(shifts)
    hc = {h: 5 + j for j, h in enumerate(HOURS)}               # cột của từng giờ: E..X
    header(m, 3, ["Mã ca", "Loại", "Chi phí", "Số người"] + [f"{h}h" for h in HOURS])
    for i, (sid, kind, hrs, _, _) in enumerate(shifts):
        r = first + i
        m.cell(r, 1, f"=Inputs!D{4 + i}")
        m.cell(r, 2, f"=Inputs!E{4 + i}")
        m.cell(r, 3, f"=Inputs!I{4 + i}").number_format = "0.00"
        v = m.cell(r, 4, counts[sid])
        v.fill = VAR_FILL
        for h in HOURS:
            m.cell(r, hc[h], 1 if h in hrs else 0)

    tot = last + 2
    rows = {"on": tot, "need": tot + 1, "surplus": tot + 2}
    m.cell(rows["on"], 1, "Đang lái").font = BOLD
    m.cell(rows["need"], 1, "Cần").font = BOLD
    m.cell(rows["surplus"], 1, "Dư (≥ 0)").font = BOLD
    for j, h in enumerate(HOURS):
        col = get_column_letter(hc[h])
        m.cell(rows["on"], hc[h], f"=SUMPRODUCT({col}{first}:{col}{last},$D${first}:$D${last})")
        m.cell(rows["need"], hc[h], f"=Inputs!B{4 + j}")
        m.cell(rows["surplus"], hc[h], f"={col}{rows['on']}-{col}{rows['need']}")

    k = tot + 4
    labels = [("Tổng chi phí (mục tiêu)", f"=SUMPRODUCT(C{first}:C{last},D{first}:D{last})"),
              ("Tổng số tài xế", f"=SUM(D{first}:D{last})"),
              ("Số ca gãy", f'=SUMIF(B{first}:B{last},"ca gãy",D{first}:D{last})'),
              ("Số ca gãy tối đa", f"=Inputs!E2*B{k + 1}"),
              ("Còn được thêm ca gãy (≥ 0)", f"=B{k + 3}-B{k + 2}"),
              ("Số giờ thiếu người (phải = 0)", f'=COUNTIF(E{rows["surplus"]}:{get_column_letter(hc[HOURS[-1]])}{rows["surplus"]},"<0")')]
    for i, (lab, f) in enumerate(labels):
        m.cell(k + i, 1, lab).font = BOLD
        c = m.cell(k + i, 2, f)
        c.number_format = "0.00" if i == 0 else "0.0" if i == 3 else "0"
    m.cell(k, 2).fill = OBJ_FILL
    m.column_dimensions["A"].width = 30
    for col in range(2, 5 + len(HOURS)):
        m.column_dimensions[get_column_letter(col)].width = 7 if col > 4 else 9
    m.freeze_panes = "E4"

    # ---------- Solver_Guide ----------
    g = wb.create_sheet("Solver_Guide")
    var_rng = f"$D${first}:$D${last}"
    surplus_rng = f"$E${rows['surplus']}:${get_column_letter(hc[HOURS[-1]])}${rows['surplus']}"
    n_split = sum(counts[s[0]] for s in shifts if s[1] == "split")
    steps = [
        "Hướng dẫn giải bằng Excel Solver",
        "",
        "0. Bật Solver: File > Options > Add-ins > Manage: Excel Add-ins > Go… > tick Solver Add-in > OK.",
        "   Solver nằm ở tab Data > Analyze > Solver.",
        f"1. (Tuỳ chọn) Xoá các số ở ô biến Model!{var_rng} (ô vàng) để Solver tự tìm từ đầu.",
        f"2. Set Objective: Model!$B${k}   (Tổng chi phí)  –  chọn To: Min.",
        f"3. By Changing Variable Cells: Model!{var_rng}",
        "4. Subject to the Constraints – bấm Add cho từng dòng:",
        f"   a) Model!{surplus_rng} >= 0      (mỗi giờ đủ người: Dư ≥ 0)",
        f"   b) Model!$B${k + 4} >= 0      (ca gãy ≤ {opt.MAX_SPLIT_SHARE:.0%} tổng số ca)",
        f"   c) Model!{var_rng} = int      (chọn 'int' trong ô điều kiện: số người là số nguyên)",
        "5. Tick 'Make Unconstrained Variables Non-Negative' (số người ≥ 0).",
        "6. Select a Solving Method: Simplex LP.",
        "7. Options > All Methods: bỏ tick 'Ignore Integer Constraints'; Integer Optimality (%) = 0.",
        "8. Bấm Solve > Keep Solver Solution > OK.",
        "",
        "Kết quả mong đợi (đối chiếu với PuLP + CBC):",
        f"   Tổng chi phí = {cost:.2f}",
        f"   Tổng số tài xế = {sum(counts.values())}, trong đó ca gãy = {n_split}",
        "   Số giờ thiếu người = 0",
        "   Solver có thể chọn tổ hợp ca khác nhưng tổng chi phí phải bằng con số trên (nhiều lời giải tối ưu).",
        "",
        "Ghi chú mô hình:",
        "   Ca liền: 8 giờ, nghỉ 1 giờ ở giờ thứ 4 hoặc 5 (cột 'Nghỉ / bắt đầu nửa sau' ở Inputs là giờ nghỉ).",
        "   Ca gãy: 4 giờ sáng + 4 giờ chiều/tối, cách nhau ≥ 3 giờ (cột đó là giờ bắt đầu nửa sau).",
        "   Không ca nào lái liên tục quá 4 giờ. Bản thu nhỏ không có ca ngắn 4 giờ như mô hình đầy đủ.",
        f"   Mô hình có {len(shifts)} biến (< 200, giới hạn của Solver chuẩn).",
    ]
    for i, t in enumerate(steps, 1):
        g.cell(i, 1, t)
    g["A1"].font = Font(bold=True, size=13)
    g.column_dimensions["A"].width = 110
    for row in g.iter_rows():
        row[0].alignment = Alignment(wrap_text=False)

    XLSX.parent.mkdir(exist_ok=True)
    wb.save(XLSX)
    return k


def main():
    need, shifts, counts, cost = solve_with_pulp()
    obj_row = build(need, shifts, counts, cost)
    print(f"Đã tạo {XLSX.relative_to(ROOT)}: {len(shifts)} loại ca, {sum(counts.values())} tài xế, "
          f"chi phí PuLP = {cost:.2f}; ô mục tiêu Model!B{obj_row}")


if __name__ == "__main__":
    main()
