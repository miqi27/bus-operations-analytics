# Mô hình Power BI – dữ liệu xe buýt MÔ PHỎNG

> Toàn bộ số liệu là dữ liệu giả lập do `generate_data.py` sinh ra, không phải số liệu của hãng thật.

Tạo lại các bảng: `python run_all.py` (bước cuối là `export_powerbi.py`).

**Dự án Power BI có sẵn:** `BusOps/BusOps.pbip` (mô hình TMDL + báo cáo PBIR 4 trang: Overview, Demand & Forecast, Operations & Schedule, Drivers & Fleet), sinh bởi `python powerbi/build_pbip.py`. Mô hình đã có sẵn quan hệ, bảng ngày, locale en-US và các measure (Load Factor, On-time %, Left Behind, Left Behind per Day, Revenue, Weekly Revenue, Drivers Needed, Cost per Day, OT Hours per Driver, MAPE %). Tham số `FolderPath` phải là đường dẫn tuyệt đối tới thư mục `powerbi/` (Power Query không nhận đường dẫn tương đối): chạy `python powerbi/build_pbip.py --local`, hoặc mở file rồi sửa ở Transform data → Edit parameters, sau đó Refresh. Không commit đường dẫn máy cá nhân. Trong dự án, measure `Passengers`/`Demand` đổi tên thành `Total Passengers`/`Total Demand` vì Power BI không cho measure trùng tên cột (không phân biệt hoa thường). Bảng thứ 10 `forecast_metrics` (MAPE theo mô hình × tuyến, có dòng TOTAL) không nối với `dim_route`.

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

## Bố cục dashboard (4 trang)

Slicer chung ở mọi trang: Tuyến (`dim_route[route_name]`), Tháng (`dim_calendar[month]`), Loại ngày (`is_weekend`). Dùng *Sync slicers* để giữ lựa chọn khi chuyển trang.

**1. Tổng quan**
- Hàng thẻ KPI: Passengers, Revenue (VND), Load Factor, On-time Rate, Left Behind %.
- Đường: Passengers theo `week_start`, chia màu theo tuyến (xu hướng +5%, các tuần có ngày mưa sẽ trũng xuống).
- Cột: Revenue theo tuyến; bên cạnh là bảng nhỏ tuyến × (Load Factor, On-time Rate, Left Behind).

**2. Nhu cầu & dự báo**
- Heatmap (Matrix có tô màu theo giá trị): hàng `hour`, cột `weekday_name`, giá trị Demand. Thấy rõ cao điểm 6–8h, 16–18h và Chủ nhật vắng.
- Đường: Demand theo ngày (06–11) nối tiếp Forecast Demand (01–07/12), lọc theo tuyến.
- Cột chồng: Demand chia thành `boarded` và `left_behind` theo giờ, để thấy nhu cầu bị chặn ở giờ cao điểm.
- Thẻ: MAPE của mô hình được chọn (nhập tay từ `output/forecast_metrics.csv`, hoặc nạp thêm file đó).

**3. Vận hành & lịch chạy**
- Matrix tuyến × giờ: On-time Rate (tô đỏ khi < 50%).
- Cột nhóm: On-time Rain và On-time Dry theo tuyến; thẻ Rain Gap (pp).
- Cột nhóm (`schedule_proposal`): `trips_current` và `trips_proposed` theo giờ, lọc theo ngày dự báo.
- Đường: LF Current Plan và LF Proposed Plan theo giờ, kèm đường hằng 0,85 (mục tiêu) và 1,0 (đầy xe).

**4. Tài xế & đội xe**
- Cột nhóm (`shift_comparison`): `cost` theo `plan`, tách T3 / CN; tooltip hiện `drivers`, `overtime_hours`, `idle_hours`.
- Bảng `driver_pool`: 2 mức quy mô đội tài xế so với 103 hiện có.
- Cột (`fleet_options`): `left_behind_per_day` theo phương án; thẻ `capex_vnd_estimate` và `extra_driver_headcount`.
- Cột: Fuel vs Route % theo `vehicle_id` (lọc Top N = 10), tô nổi bật những xe vượt +10%.
