-- Each play says whether it can be built from public data or needs the company's own data
-- (playbook review, 2026-12-15). Nullable so older runs stay valid until the next publish.
alter table public.food_price_play add column needs text check (needs in ('public', 'client'));
