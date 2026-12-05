# Methodology

Technical companion to the [README](../README.md). All data is simulated.

## 1. Simulated data (`generate_data.py`)

For trip $k$ on route $r$, date $d$ and hour $h$, the expected demand is

$$\mu_k = C_r \cdot \ell_r \cdot w_{\text{dow}(d)} \cdot f_h \cdot \big(1 + 0.05\,\tfrac{d - d_0}{D-1}\big) \cdot \varepsilon_{d,r} \cdot \rho_d \cdot \eta_{d,r}$$

The terms are:
- $C_r$: bus capacity.
- $\ell_r$: route busyness.
- $w$: weekday factor (Saturday 0.8, Sunday and holidays 0.6).
- $f_h$: hourly profile (peaks of 1.5–1.8 at 6–8h and 16–18h).
- The bracket: the +5% trend over $D$ days.
- $\varepsilon_{d,r} \sim N(1, 0.09)$: day noise.
- $\rho_d \sim U(0.7, 0.9)$: rain factor on rain days.
- $\eta_{d,r} \sim U(0.6, 0.85)$: hidden event factor (not in `calendar`).

Latent demand is $\text{round}(N(\mu_k, 0.15\,\mu_k))$. Then `passengers` = min(demand, capacity) and `left_behind` = demand − passengers.

Delay is $\text{Exp}(2.5)$, plus $\text{Exp}(5)$ at peak, plus $\text{Exp}(6)$ on rain days and $\text{Exp}(12)$ on event days.

Fuel per trip is $L_r \cdot 0.38 \cdot (1 + 0.002\,\text{pax}) \cdot N(1, 0.05)$. It is multiplied by the anomaly factors of the bus and the driver.

## 2. SQL diagnostics (`sql/analysis.sql`)

- **Load factor:** $\sum \text{pax} / \sum \text{capacity}$, computed per route × hour × weekday/weekend. Cells above 90% and below 30% are flagged.
- **On-time:** delay ≤ 3 min, compared between rain and dry days.
- **Fuel (leave-one-out):** for entity $e$ (a bus or driver) on route $r$,

$$\text{dev}_e = \frac{\text{L}_e/\text{km}_e}{(\text{L}_r - \text{L}_e)/(\text{km}_r - \text{km}_e)} - 1$$

  Excluding $e$ from the route mean stops an outlier from inflating its own benchmark. With the plain route mean, the +30% bus showed only +27%.

## 3. Forecasting (`forecast.py`)

- **Series:** daily demand $y_{r,d}$ (boarded + left behind) per route.
- **Split:** train 1 Jun–16 Nov, test 17–30 Nov (14 days).
- **Models:**
  - *Seasonal naive:* the same weekday in the last training week. It does not use test-period actuals.
  - *Holt-Winters:* additive trend and additive weekly seasonality.
  - *SARIMAX:* $(p,0,q)(P,1,Q)_7$ with a constant, and regressors `is_rain` and `is_holiday`.
- **Order selection:** for each route, the lowest AIC on the training set over $p,q \in \{0,1,2\}$ and $P,Q \in \{0,1\}$ (36 fits per route).
- **Weather scenarios:** SARIMAX is scored twice on the test period, (i) with the true `is_rain` and (ii) with `is_rain = 0`. Model choice uses only the scenarios that do not know future rain (naive, Holt-Winters, SARIMAX (ii)), and the lowest network-total MAPE wins.
- **Production forecast:** refit on all data, forecast 1–7 Dec with no rain and no holiday.
- **Hourly split:** share of hour $h$ in daily demand, by route × day type (weekday / Saturday / Sunday), averaged over the last 8 weeks.

## 4. From demand to buses and drivers (`staffing.py`)

**Trips needed:** $n_{r,h} = \max\big(\lceil D_{r,h} / (C_r \cdot 0.85) \rceil,\ 2\big)$.

**Cycle time** (full round trip): $c_{r,h} = 2L_r / v_h \cdot 60 + 10$ minutes, with $v_h = 15$ km/h at peak and $20$ km/h otherwise.

**15-minute simulation:**
- The $n$ departures of hour $h$ leave at $h{:}00 + i\cdot 60/n$.
- Each departure holds one bus over $[t, t + c)$.
- For each 15-minute step $s$, count the trips that touch the step. This is a conservative count: two trips that hand over inside the same step count as two buses.
- Buses needed in hour $h$ = the maximum over its four steps. Drivers = buses.
- Buses still out after 22:00 (finishing the last cycle) show up as hours 22–24.

**Choosing trips when the fleet binds:** an integer program per route-day (shared with the fleet options).

$$\min \sum_{c} \big(u_c + 2\,o_c\big) + 0.01 \sum_c (n^{\text{need}}_c - x_c)$$

subject to:
- $u_c + o_c \ge D_c - C\,x_c$
- $0 \le u_c \le 0.25\,D_c$, $o_c \ge 0$
- $2 \le x_c \le n^{\text{need}}_c$, integer
- $\sum_c p_{c,s}\, x_c \le F - R$ for every step $s$

What the terms mean:
- $x_c$: trips in cell $c$ (route, hour). $u_c + o_c$: passengers left behind in that cell.
- The overflow $o_c$ (left behind beyond 25% of a cell's demand) costs double. Without it, the solver could starve one peak hour entirely to serve another.
- $p_{c,s}$: the probability that a trip departing uniformly within the hour touches step $s$. This is a linear stand-in for the simulation.
- $F$: fleet size. $R$: a reserve.

After solving, the timetable is re-simulated. If it exceeds $F$, $R$ goes up by 1 and the program is solved again. A greedy pass then adds one trip at a time to the cell with the most passengers left behind, keeping it whenever the simulation still fits $F$.

**Buses needed to serve all demand** (`fleet_to_serve_all`):
1. Solve with an unlimited fleet and take the peak bus count.
2. Raise each route's fleet by 1 until every hour runs its needed trips.

Both the driver pool level (ii) (all routes) and fleet option (b) (R01/R02 only) use this function.

## 5. Shift rota (`optimize_shifts.py`)

**Shift set** $S$:
- *Continuous:* 8 hours with a 1-hour break in hour 4 or 5, so 7 driving hours. It can start from 05:00 up to the latest start that still ends when the last bus returns.
- *Split:* 4 h + 4 h. The morning half ends by 12:00 and the halves are at least 3 h apart.
- *Short:* 4 consecutive hours.

Every shift drives at most 4 h without a break. Let $a_{s,h} = 1$ if shift $s$ drives in hour $h$.

**Integer program:**

$$\min \sum_{s\in S} \kappa_s\, z_s$$

subject to:
- $\sum_s a_{s,h}\, z_s \ge N_h$ for every hour $h$ (full coverage, a hard constraint)
- $\sum_{s \in \text{split}} z_s \le 0.30 \sum_s z_s$
- $\sum_{s \in \text{short}} z_s \le 0.20 \sum_s z_s$
- $z_s \in \mathbb{Z}_{\ge 0}$

What the terms mean:
- $z_s$: number of drivers on shift $s$.
- $N_h$: drivers needed in hour $h$.
- $\kappa_s$: shift cost, with 1 = one 8-hour shift. A continuous shift costs 1, a split shift $1.10$, a short shift $0.5$.

CBC stops at a 0.5% relative gap or after 60 s.

**Benchmarks:**
- *Manual (continuous only):* walk through the hours. Whenever drivers on duty fall short of need, start continuous shifts at that hour, with the break in hour 5 unless that is the hour being filled.
- *Current state:* $103 \cdot 6/7 = 88$ drivers at work. Paid hours $= \max(88\cdot 8,\ \text{driving hours of the fixed timetable})$. The excess is overtime, paid at $\times 1.5$, and overtime per driver per month = overtime / 88 × 26.

**Metrics:**
- Idle hours = paid hours − hours spent driving the forecast timetable.
- % hours covered = share of hours where on-duty ≥ need.

**Driver pool:** drivers at work per day × 7/6 × 1.05.
- Level (i) runs the current timetable with overtime ≤ 40 h/month: $n = \lceil H / (8 + 40/26) \rceil$, where $H$ is the timetable's driving hours.
- Level (ii) runs the full-service timetable from section 4.

## 6. Fleet options (`fleet_options.py`, `phase1.py`)

- **(a) Shared fleet:**
  - Solve the section 4 program for all routes together, against the network fleet.
  - Then dispatch bus by bus in order of departure. Prefer an idle bus already on the route. Otherwise take an idle bus from another route, which must have been free 20 min (`DEADHEAD_MIN`) earlier and then stays on the new route. If no bus can make it, the trip is cancelled.
  - Try reserves of 0–6 buses and keep the plan with the fewest passengers left behind after dispatch.
  - Drivers needed per hour include buses running empty.
- **(b) Buy buses:** `fleet_to_serve_all` for R01/R02.
- **(c) Larger buses:** capacity × 1.5 on R01/R02 with the fleet unchanged.
- **Phase 1** = the shared fleet in (a), with hourly driver need (including empty running) fed into the shift program in section 5.

## 7. Excel cross-check

`excel/shift_solver_mini.xlsx` holds the section 5 program for R01 on Tuesday: 60 continuous and split shifts, hours 5–24, split shifts ≤ 30%, no short shifts. It is solved to proven optimality with PuLP, and the solution is pre-filled.

Recalculated in Excel, the objective cell gives the same cost as PuLP (39.80). `Solver_Guide` explains how to re-solve it with Simplex LP and integer constraints.
