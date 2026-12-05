# Mô hình Power BI – dữ liệu xe buýt MÔ PHỎNG

> Toàn bộ số liệu là dữ liệu giả lập do `generate_data.py` sinh ra, không phải số liệu của hãng thật.

Tạo lại các bảng: `python run_all.py` (bước cuối là `export_powerbi.py`).

**Dự án Power BI có sẵn:** `BusOps/BusOps.pbip` (mô hình TMDL + báo cáo PBIR 5 trang kể chuyện: Summary, Where it breaks, Demand outlook, Fix now (Phase 1), Decision), sinh bởi `python powerbi/build_pbip.py`. Mô hình đã có sẵn quan hệ, bảng ngày, locale en-US và các measure (Load Factor, On-time %, Left Behind, Left Behind per Day, Revenue, Weekly Revenue, Drivers Needed, Cost per Day, OT Hours per Driver, MAPE %). Tham số `FolderPath` phải là đường dẫn tuyệt đối tới thư mục `powerbi/` (Power Query không nhận đường dẫn tương đối): chạy `python powerbi/build_pbip.py --local`, hoặc mở file rồi sửa ở Transform data → Edit parameters, sau đó Refresh. Không commit đường dẫn máy cá nhân. Trong dự án, measure `Passengers`/`Demand` đổi tên thành `Total Passengers`/`Total Demand` vì Power BI không cho measure trùng tên cột (không phân biệt hoa thường). Bảng thứ 10 `forecast_metrics` (MAPE theo mô hình × tuyến, có dòng TOTAL) không nối với `dim_route`.

## Nạp dữ liệu

Get Data → Text/CSV, chọn từng file trong `powerbi/`. Các file dùng UTF-8, ngày dạng `YYYY-MM-DD`, số thập phân dùng dấu chấm. Nếu máy đặt vùng là Tiếng Việt, ở Power Query hãy đổi kiểu cột số và ngày bằng **Using Locale… → English (United States)**; nếu không, `1.5` có thể bị hiểu thành 15.

| Bảng | Hạt (1 dòng =) | Khoá / cột chính |
|---|---|---|
| `fact_trips` | 1 chuyến (06–11/2026) | `trip_id`; `date`, `route_id`, `hour`, `delay_min`, `on_time` (0/1, trễ ≤ 3 phút), `passengers`, `left_behind`, `revenue_vnd`, `capacity`, `fuel_liters`, `vehicle_id`, `driver_id` |
| `fact_hourly` | ngày × giờ × tuyến | `boarded`, `left_behind`, `demand` |
| `dim_route` | 1 tuyến | `route_id`; `length_km`, `fare_vnd`, `capacity`, `fleet`, `drivers`, `trips_per_day` |
| `dim_calendar` | 1 ngày (01/06–07/12/2026) | `date`; `weekday` (1 = T2), `weekday_name`, `is_weekend`, `is_rain` (trống ở tuần dự báo), `is_holiday`, `month`, `week_start`, `is_forecast_period` |
| `forecast` | ngày × giờ × tuyến (01–07/12) | `forecast_demand` |
| `schedule_proposal` | ngày × giờ × tuyến (01–07/12) | `trips_current`, `trips_proposed`, `seats_current`, `seats_proposed`, `forecast_demand` |
| `shift_comparison` | ngày × phương án xếp ca | `drivers`, `paid_hours`, `overtime_hours`, `idle_hours`, `cost`, `pct_hours_covered` |
| `driver_pool` | mức quy mô đội tài xế | `driver_pool`, `vs_current_103`, `extra_vehicles`, `cost_per_day` |
| `fleet_options` | phương án đội xe | `left_behind_per_day`, `reduction_pct`, `extra_vehicles`, `extra_driver_headcount`, `capex_vnd_estimate` |

## Quan hệ (mô hình hình sao)

```
dim_calendar[date] 1 ──* fact_trips[date]
                   1 ──* fact_hourly[date]
                   1 ──* forecast[date]
                   1 ──* schedule_proposal[date]
                   1 ──* shift_comparison[date]

dim_route[route_id] 1 ──* fact_trips[route_id]
                    1 ──* fact_hourly[route_id]
                    1 ──* forecast[route_id]
                    1 ──* schedule_proposal[route_id]
```

- Tất cả quan hệ một chiều (Single), từ bảng chiều sang bảng sự kiện.
- `driver_pool` và `fleet_options` là bảng kết quả độc lập, không nối.
- Đánh dấu `dim_calendar` là **Mark as date table** (cột `date`, kiểu Date).
- Sắp xếp `dim_calendar[weekday_name]` theo `weekday` (Sort by column).
- Ẩn các cột khoá ở bảng sự kiện để người xem chỉ lọc bằng cột của bảng chiều.

## Measure DAX gợi ý

```DAX
-- Khách và doanh thu
Passengers        = SUM ( fact_trips[passengers] )
Demand            = SUM ( fact_hourly[demand] )
Left Behind       = SUM ( fact_trips[left_behind] )
Left Behind %     = DIVIDE ( [Left Behind], [Passengers] + [Left Behind] )
Revenue (VND)     = SUM ( fact_trips[revenue_vnd] )
Revenue per Trip  = DIVIDE ( [Revenue (VND)], COUNTROWS ( fact_trips ) )

-- Lấp đầy: cộng khách và cộng sức chứa rồi mới chia (không lấy trung bình các tỉ lệ)
Seats Offered     = SUM ( fact_trips[capacity] )
Load Factor       = DIVIDE ( [Passengers], [Seats Offered] )
Overloaded Trips %= DIVIDE ( CALCULATE ( COUNTROWS ( fact_trips ), fact_trips[left_behind] > 0 ),
                             COUNTROWS ( fact_trips ) )

-- Đúng giờ
On-time Rate      = AVERAGE ( fact_trips[on_time] )
Avg Delay (min)   = AVERAGE ( fact_trips[delay_min] )
On-time Rain      = CALCULATE ( [On-time Rate], dim_calendar[is_rain] = 1 )
On-time Dry       = CALCULATE ( [On-time Rate], dim_calendar[is_rain] = 0 )
Rain Gap (pp)     = ( [On-time Rain] - [On-time Dry] ) * 100

-- Xu hướng
Passengers MoM %  = VAR prev = CALCULATE ( [Passengers], DATEADD ( dim_calendar[date], -1, MONTH ) )
                    RETURN DIVIDE ( [Passengers] - prev, prev )

-- Nhiên liệu
Fuel L/km         = DIVIDE ( SUM ( fact_trips[fuel_liters] ),
                             SUMX ( fact_trips, RELATED ( dim_route[length_km] ) ) )
Fuel vs Route %   = -- so với trung bình tuyến của chính xe/tài xế đó (mỗi xe, tài xế chỉ chạy 1 tuyến)
                    VAR own_route = VALUES ( fact_trips[route_id] )
                    VAR r = CALCULATE ( [Fuel L/km],
                                        REMOVEFILTERS ( fact_trips[vehicle_id], fact_trips[driver_id] ),
                                        own_route )
                    RETURN DIVIDE ( [Fuel L/km], r ) - 1

-- Dự báo và lịch đề xuất
Forecast Demand   = SUM ( forecast[forecast_demand] )
LF Current Plan   = DIVIDE ( SUM ( schedule_proposal[forecast_demand] ), SUM ( schedule_proposal[seats_current] ) )
LF Proposed Plan  = DIVIDE ( SUM ( schedule_proposal[forecast_demand] ), SUM ( schedule_proposal[seats_proposed] ) )
Trips Added       = SUM ( schedule_proposal[trips_proposed] ) - SUM ( schedule_proposal[trips_current] )
```

Lưu ý: `Fuel vs Route %` chưa loại chính xe/tài xế đang xét khỏi trung bình tuyến (cách tính leave-one-out nằm trong `sql/analysis.sql`, truy vấn `fuel_deviation`), nên mức lệch hiện ra thấp hơn thực tế vài điểm %.

## Bố cục dashboard (5 trang, kể theo câu chuyện)

Dự án `BusOps.pbip` đã dựng sẵn bố cục này. Mỗi trang trả lời một câu hỏi. Dải tiêu đề màu xanh đậm ghi bước của câu chuyện và kết luận của trang (số liệu trong câu do `build_pbip.py` tính từ CSV). Màu thống nhất: đỏ = vấn đề/hiện trạng, xanh ngọc = giải pháp/dự báo, xám = phương án khác, cam = rủi ro.

1. **Summary – vấn đề là gì, làm gì?** 4 thẻ (khách bị bỏ lại hôm nay và sau Giai đoạn 1, chi phí tài xế, số tài xế cần), cột ngang khách bị bỏ lại theo phương án, ô "How to read this report", ô khuyến nghị.
2. **Where it breaks – hỏng ở đâu, lúc nào?** Thẻ load factor cao điểm/thấp điểm, đúng giờ cao điểm, khách bị bỏ lại/ngày; matrix tuyến × giờ tô màu; ô "Why it matters"; cột khách bị bỏ lại theo giờ; đường đúng giờ theo giờ. Có slicer tuyến và ngày.
3. **Demand outlook – nhu cầu có tự giảm?** Đường nhu cầu thực tế và dự báo theo ngày; bảng MAPE theo mô hình × tuyến; ô "How far to trust the forecast". Có slicer.
4. **Fix now (Phase 1) – sửa gì ngay?** 4 thẻ Giai đoạn 1; 3 cột so sánh ca (tài xế, chi phí, giờ OT; tô đỏ hiện trạng, xanh ngọc tối ưu); cột số chuyến hiện tại/đề xuất theo giờ; ô rủi ro tuyển dụng và cách giảm. Có slicer.
5. **Decision – nên chi tiền cho gì?** Cột ngang khách bị bỏ lại và vốn đầu tư theo phương án; bảng phương án; bảng quy mô đội tài xế; ô quyết định và bước tiếp theo.

6. **Glossary** – định nghĩa thuật ngữ và giả định (bảng `glossary.csv`, sinh trong `export_powerbi.py`).

Mọi trang có thanh điều hướng (Page navigator) dưới dải tiêu đề; đường đứt nét màu cam là mục tiêu (load factor 85% ở trang 2, trần OT 40 giờ ở trang 4).

Trang 1 và 5 là kết quả kịch bản (tuần dự báo 01–07/12), không phụ thuộc slicer nên không đặt slicer.
