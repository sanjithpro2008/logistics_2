-- LoadLoop: lock the tables down in Supabase.
--
-- The FastAPI backend connects with the database owner role ("postgres"), which bypasses row-level security,
-- so the backend keeps working. Enabling RLS with NO policies means Supabase's public REST/Realtime API
-- (anon / authenticated keys, e.g. a key leaked from the Bolt frontend) cannot read or write these tables.
--
-- Run once in the Supabase SQL editor AFTER the backend has started once (it creates the tables).

alter table public.trucks               enable row level security;
alter table public.shipments            enable row level security;
alter table public.consolidation_groups enable row level security;
alter table public.assignments          enable row level security;
alter table public.return_matches       enable row level security;
alter table public.event_log            enable row level security;
alter table public.meta                 enable row level security;

-- Optional: let the frontend READ the live fleet directly through Supabase Realtime (read-only, no writes).
-- Uncomment only if you want that; the backend's GET /api/v1/fleet/live works without it.
-- create policy "fleet is publicly readable" on public.trucks for select to anon, authenticated using (true);
-- alter publication supabase_realtime add table public.trucks;
