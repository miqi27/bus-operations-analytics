-- Phân tích dữ liệu xe buýt MÔ PHỎNG (bus.db, SQLite >= 3.25 vì dùng window function).
-- Mỗi truy vấn mở đầu bằng "-- name: <tên>"; run_sql.py xuất kết quả ra output/<tên>.csv.
-- Giờ = giờ xuất phát dự kiến. Ngày cuối tuần = T7, CN (calendar.is_weekend).

-- name: load_factor
-- Hệ số lấp đầy = tổng khách / tổng sức chứa, theo tuyến × giờ × (ngày thường | cuối tuần).
-- flag: 'over_90' khi > 90% (quá tải), 'under_30' khi < 30% (chạy rỗng).
SELECT t.route_id,
       CAST(substr(t.scheduled_departure, 1, 2) AS INTEGER)          AS hour,
       CASE WHEN c.is_weekend = 1 THEN 'weekend' ELSE 'weekday' END  AS day_type,
       COUNT(*)                                                      AS trips,
       ROUND(1.0 * SUM(t.passengers) / SUM(t.capacity), 3)           AS load_factor,
       CASE WHEN 1.0 * SUM(t.passengers) / SUM(t.capacity) > 0.9 THEN 'over_90'
            WHEN 1.0 * SUM(t.passengers) / SUM(t.capacity) < 0.3 THEN 'under_30'
            ELSE '' END                                              AS flag
FROM trips t JOIN calendar c ON c.date = t.service_date
GROUP BY 1, 2, 3
ORDER BY 1, 3, 2;

-- name: on_time
-- Tỉ lệ chuyến đúng giờ (trễ <= 3 phút) theo tuyến × giờ, tách ngày khô và ngày mưa.
-- diff_pp = chênh lệch (điểm %) mưa - khô; âm nghĩa là mưa làm kém đúng giờ hơn.
SELECT t.route_id,
       CAST(substr(t.scheduled_departure, 1, 2) AS INTEGER)                      AS hour,
       ROUND(100.0 * AVG(CASE WHEN c.is_rain = 0 THEN t.delay_min <= 3 END), 1)  AS on_time_dry_pct,
       ROUND(100.0 * AVG(CASE WHEN c.is_rain = 1 THEN t.delay_min <= 3 END), 1)  AS on_time_rain_pct,
       ROUND(100.0 * (AVG(CASE WHEN c.is_rain = 1 THEN t.delay_min <= 3 END)
                    - AVG(CASE WHEN c.is_rain = 0 THEN t.delay_min <= 3 END)), 1) AS diff_pp,
       ROUND(AVG(CASE WHEN c.is_rain = 0 THEN t.delay_min END), 2)               AS avg_delay_dry,
       ROUND(AVG(CASE WHEN c.is_rain = 1 THEN t.delay_min END), 2)               AS avg_delay_rain
FROM trips t JOIN calendar c ON c.date = t.service_date
GROUP BY 1, 2
ORDER BY 1, 2;

-- name: weekly_revenue
-- Doanh thu và số khách theo tuyến, theo tuần (week_start = thứ Hai đầu tuần).
-- Tuần đầu (bắt đầu 01/06/2026 là thứ Hai) và tuần cuối có thể không đủ 7 ngày: xem cột days.
SELECT t.route_id,
       date(t.service_date, 'weekday 0', '-6 days') AS week_start,
       COUNT(DISTINCT t.service_date)               AS days,
       COUNT(*)                                     AS trips,
       SUM(t.passengers)                            AS passengers,
       SUM(t.revenue_vnd)                           AS revenue_vnd
FROM trips t
GROUP BY 1, 2
ORDER BY 2, 1;

-- name: fuel_deviation
-- Lít/km của từng xe và từng tài xế so với trung bình tuyến.
-- Trung bình tuyến tính kiểu leave-one-out bằng window function: (tổng lít tuyến - lít của chính
-- xe/tài xế đang xét) / (tổng km tuyến - km của nó). Nhờ vậy một xe bất thường không tự kéo
-- trung bình tuyến lên và che bớt mức lệch của chính nó. Tính theo km nên không lệch theo số chuyến.
-- Mỗi xe/tài xế chỉ chạy một tuyến; xếp hạng mức chênh (%) trong từng loại.
WITH per_entity AS (
    SELECT 'vehicle' AS entity_type, t.vehicle_id AS entity_id, t.route_id,
           COUNT(*) AS trips, SUM(t.fuel_liters) AS liters, SUM(r.length_km) AS km
    FROM trips t JOIN routes r USING (route_id)
    GROUP BY 2, 3
    UNION ALL
    SELECT 'driver', t.driver_id, t.route_id,
           COUNT(*), SUM(t.fuel_liters), SUM(r.length_km)
    FROM trips t JOIN routes r USING (route_id)
    GROUP BY 2, 3
), scored AS (
    SELECT *,
           liters / km                                                               AS l_per_km,
           (SUM(liters) OVER w - liters) / (SUM(km) OVER w - km)                     AS route_l_per_km
    FROM per_entity
    WINDOW w AS (PARTITION BY entity_type, route_id)
)
SELECT entity_type, entity_id, route_id, trips,
       ROUND(l_per_km, 4)                                    AS l_per_km,
       ROUND(route_l_per_km, 4)                              AS route_l_per_km_excl_self,
       ROUND(100.0 * (l_per_km / route_l_per_km - 1), 2)     AS deviation_pct,
       RANK() OVER (PARTITION BY entity_type
                    ORDER BY l_per_km / route_l_per_km DESC) AS deviation_rank
FROM scored
ORDER BY entity_type, deviation_rank;

-- name: demand_forecast_input
-- Đầu vào cho mô hình dự báo: nhu cầu theo ngày × giờ × tuyến kèm đặc trưng lịch.
-- demand = boarded + left_behind (nhu cầu thật, không bị cắt bởi sức chứa).
-- day_index = số ngày kể từ đầu kỳ (bắt xu hướng tăng).
SELECT h.service_date, h.hour, h.route_id, h.boarded, h.left_behind, h.demand,
       c.weekday, c.is_weekend, c.is_rain, c.is_holiday,
       CAST(julianday(h.service_date) - julianday('2026-06-01') AS INTEGER) AS day_index
FROM hourly_demand h JOIN calendar c ON c.date = h.service_date
ORDER BY h.service_date, h.hour, h.route_id;
