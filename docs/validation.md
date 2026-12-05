# Đáp án kiểm chứng (dữ liệu mô phỏng)

Dùng để đối chiếu sau khi phân tích. Các giá trị được cài cứng trong `generate_data.py` (seed 42).

- Xe tiêu hao nhiên liệu bất thường: `V007` (+30%, tuyến R01), `V031` (+25%, tuyến R02).
- Tài xế tiêu hao nhiên liệu bất thường: `D019` (+20%, tuyến R01).
- Ngày mưa: xem bảng `calendar` (`is_rain = 1`); mỗi ngày mưa giảm khách ngẫu nhiên 10–30%.
- Ngày lễ: 2026-09-01, 2026-09-02 (khách như Chủ nhật).
- Ngày sự kiện (tắc đường/sự cố) — KHÔNG có trong `calendar`, khách giảm và trễ tăng mạnh trên 1 tuyến:
  2026-06-02 R02 ×0.84, 2026-07-14 R03 ×0.63, 2026-07-15 R04 ×0.62, 2026-08-18 R03 ×0.75,
  2026-09-03 R01 ×0.78, 2026-09-24 R05 ×0.63.
