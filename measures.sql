-- Measures: one row per specific tariff action (e.g. "50% tariff on Canadian cars"),
-- linked to the events that report on it. Foundation for the deadlines board and
-- the follow-through scorecard.
-- Run once in the Supabase dashboard: SQL Editor -> New query -> paste -> Run.

create table if not exists public.measures (
  id uuid primary key default gen_random_uuid(),
  slug text not null unique,
  title text not null,
  issuer text not null default 'United States',   -- who imposes it (other countries = retaliation)
  targets text[] not null,                        -- countries hit
  products text[] not null default '{}',          -- empty = broad / all goods
  legal_authority text,                           -- Section 232 / 301 / IEEPA, only if the source says so
  status text not null check (status in
    ('threatened', 'announced', 'delayed', 'in_effect', 'reduced', 'dropped', 'struck_down')),
  current_rate text,                              -- verbatim from a source, else null
  scheduled_for date,                             -- current deadline, if any
  first_seen_on date not null,
  took_effect_on date,                            -- first time it reached in_effect
  delay_count int not null default 0 check (delay_count >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.measure_events (
  measure_id uuid not null references public.measures(id) on delete cascade,
  event_id uuid not null references public.tariff_events(id) on delete cascade,
  stage text not null check (stage in
    ('mentioned', 'threatened', 'announced', 'delayed', 'in_effect', 'reduced', 'dropped', 'struck_down')),
  reported_rate text,                             -- null unless the source states it
  rate_quote text,                                -- exact source sentence containing the rate
  reported_deadline date,
  created_at timestamptz not null default now(),
  primary key (measure_id, event_id),
  -- a rate is only allowed when the quote backing it is stored too
  check (reported_rate is null or rate_quote is not null)
);

create index if not exists measures_status on public.measures (status);
create index if not exists measures_scheduled_for on public.measures (scheduled_for);
create index if not exists measure_events_event on public.measure_events (event_id);

-- RLS: the website (anon key) can read; only the pipeline (service-role key) can write.
alter table public.measures enable row level security;
alter table public.measure_events enable row level security;

drop policy if exists "public read" on public.measures;
create policy "public read" on public.measures for select to anon, authenticated using (true);

drop policy if exists "public read" on public.measure_events;
create policy "public read" on public.measure_events for select to anon, authenticated using (true);
