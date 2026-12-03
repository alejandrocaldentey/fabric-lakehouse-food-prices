-- Alert rules name the certified metric they test (ADR 0014), so the demo can draw each
-- threshold on that metric's chart and link an alert to the number it rests on.
-- Null for rules on non-metric inputs (forecast, staleness, drift).
alter table public.food_price_alert_rule add column metric text;
