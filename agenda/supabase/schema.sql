-- Agenda Porto: stored in the Livez Supabase project (ref lqwxqrntxlzytizjapzh), in its own schema.
-- The "agenda" schema is NOT exposed through the API. Access only goes through two functions in public:
--   public.agenda_feed()        anyone (anon): the current agenda as one JSON document (what the page reads)
--   public.agenda_sync(jsonb)   service_role only: the daily ingest writes one whole run, atomically
-- Re-runnable: everything is "if not exists" / "or replace".

create schema if not exists agenda;
revoke all on schema agenda from public, anon, authenticated;

create table if not exists agenda.categories (
  id    text primary key,
  label text not null,
  sort  int  not null default 0
);

create table if not exists agenda.sources (
  name        text primary key,
  last_ok_at  timestamptz,           -- last run in which this source answered with events
  last_report jsonb,                 -- {"raw":..,"kept":..,"error":..,"stale":..}
  updated_at  timestamptz not null default now()
);

create table if not exists agenda.venues (
  id         text primary key,       -- accent-free slug of the name
  name       text not null,
  zone       text check (zone in ('porto', 'metro', 'distrito')),
  city       text,
  lat        double precision,
  lng        double precision,
  postal     text,
  aliases    text[] not null default '{}',
  updated_at timestamptz not null default now()
);

create table if not exists agenda.events (
  id            text primary key,    -- "<start_date>-<title slug>", stable across runs
  title         text not null,
  category      text references agenda.categories(id),
  start_date    date not null,
  start_at      timestamp,           -- Porto local time
  end_date      date,                -- set only for runs (exhibitions, seasons)
  has_time      boolean not null default false,
  times         text[] not null default '{}',
  venue         text,
  venue_id      text references agenda.venues(id),
  city          text,
  zone          text,
  free          boolean not null default false,
  family        boolean not null default false,
  image         text,
  first_seen_at timestamptz not null default now(),
  last_seen_at  timestamptz not null default now(),
  removed_at    timestamptz          -- no longer in any source (cancelled or unlisted)
);
create index if not exists events_live_idx on agenda.events (start_date) where removed_at is null;

create table if not exists agenda.event_links (
  event_id text not null references agenda.events(id) on delete cascade,
  source   text not null,
  url      text not null,
  price    text,
  primary key (event_id, source, url)
);

create table if not exists agenda.sync_runs (
  id          bigserial primary key,
  generated_at timestamptz not null,
  synced_at   timestamptz not null default now(),
  events      int not null,
  report      jsonb
);

-- ---------------------------------------------------------------- write: one run, all or nothing
create or replace function public.agenda_sync(payload jsonb)
returns jsonb
language plpgsql
security definer
set search_path = agenda, public
as $$
declare
  run_at timestamptz := coalesce((payload->>'generated_at')::timestamptz, now());
  n_events int;
  n_removed int;
begin
  insert into categories (id, label, sort)
  select c->>'id', c->>'label', ord::int
  from jsonb_array_elements(payload->'categories') with ordinality as t(c, ord)
  on conflict (id) do update set label = excluded.label, sort = excluded.sort;

  insert into sources (name, last_ok_at, last_report, updated_at)
  select s.key, case when (s.value->>'kept')::int > 0 and not coalesce((s.value->>'stale')::boolean, false)
                     then run_at end,
         s.value, now()
  from jsonb_each(payload->'sources') as s
  on conflict (name) do update
    set last_report = excluded.last_report, updated_at = now(),
        last_ok_at = coalesce(excluded.last_ok_at, sources.last_ok_at);

  insert into venues (id, name, zone, city, lat, lng, postal, aliases, updated_at)
  select v->>'id', v->>'name', v->>'zone', v->>'city', (v->>'lat')::float8, (v->>'lng')::float8, v->>'postal',
         coalesce(array(select jsonb_array_elements_text(v->'aliases')), '{}'), now()
  from jsonb_array_elements(payload->'venues') as v
  on conflict (id) do update
    set name = excluded.name, zone = excluded.zone, city = excluded.city, lat = excluded.lat,
        lng = excluded.lng, postal = excluded.postal, aliases = excluded.aliases, updated_at = now();

  insert into events (id, title, category, start_date, start_at, end_date, has_time, times, venue, venue_id,
                      city, zone, free, family, image, last_seen_at, removed_at)
  select e->>'id', e->>'title', e->>'category', (e->>'start_date')::date, (e->>'start')::timestamp,
         (e->>'end_date')::date, coalesce((e->>'has_time')::boolean, false),
         coalesce(array(select jsonb_array_elements_text(e->'times')), '{}'),
         e->>'venue', e->>'venue_id', e->>'city', e->>'zone',
         coalesce((e->>'free')::boolean, false), coalesce((e->>'family')::boolean, false), e->>'image',
         run_at, null
  from jsonb_array_elements(payload->'events') as e
  on conflict (id) do update
    set title = excluded.title, category = excluded.category, start_at = excluded.start_at,
        end_date = excluded.end_date, has_time = excluded.has_time, times = excluded.times,
        venue = excluded.venue, venue_id = excluded.venue_id, city = excluded.city, zone = excluded.zone,
        free = excluded.free, family = excluded.family, image = excluded.image,
        last_seen_at = excluded.last_seen_at, removed_at = null;
  get diagnostics n_events = row_count;

  delete from event_links where event_id in (select e->>'id' from jsonb_array_elements(payload->'events') e);
  insert into event_links (event_id, source, url, price)
  select e->>'id', l->>'source', l->>'url', nullif(l->>'price', '')
  from jsonb_array_elements(payload->'events') as e, jsonb_array_elements(e->'links') as l
  where l->>'url' is not null
  on conflict do nothing;

  -- upcoming events that no source lists any more: keep the row, hide it
  update events set removed_at = run_at
  where removed_at is null and last_seen_at < run_at and coalesce(end_date, start_date) >= current_date;
  get diagnostics n_removed = row_count;

  insert into sync_runs (generated_at, events, report) values (run_at, n_events, payload->'sources');
  return jsonb_build_object('events', n_events, 'removed', n_removed);
end;
$$;
revoke all on function public.agenda_sync(jsonb) from public, anon, authenticated;
grant execute on function public.agenda_sync(jsonb) to service_role;

-- ---------------------------------------------------------------- read: the page's whole agenda
create or replace function public.agenda_feed()
returns jsonb
language sql
stable
security definer
set search_path = agenda, public
as $$
  select jsonb_build_object(
    'generated_at', (select max(generated_at) from sync_runs),
    'region', 'Porto',
    'categories', coalesce((select jsonb_agg(jsonb_build_object('id', id, 'label', label) order by sort) from categories), '[]'),
    'sources', coalesce((select jsonb_object_agg(name, last_report) from sources), '{}'),
    'events', coalesce((
      select jsonb_agg(jsonb_build_object(
        'id', e.id, 'title', e.title, 'category', e.category,
        'start', to_char(e.start_at, 'YYYY-MM-DD"T"HH24:MI'), 'start_date', e.start_date,
        'end_date', e.end_date, 'has_time', e.has_time, 'times', to_jsonb(e.times),
        'venue', e.venue, 'city', e.city, 'zone', e.zone, 'free', e.free, 'family', e.family, 'image', e.image,
        'lat', round(v.lat::numeric, 5), 'lng', round(v.lng::numeric, 5),   -- the venue's place, when known
        'links', coalesce((select jsonb_agg(jsonb_build_object('source', l.source, 'url', l.url, 'price', l.price))
                           from event_links l where l.event_id = e.id), '[]'))
        order by e.start_date, e.start_at, e.title)
      from events e
      left join venues v on v.id = e.venue_id
      where e.removed_at is null and coalesce(e.end_date, e.start_date) >= current_date), '[]')
  );
$$;
-- not callable from the page: public.agenda_feed(p_token), in supabase/migrations, checks Turnstile and calls this
revoke all on function public.agenda_feed() from public, anon, authenticated;
grant execute on function public.agenda_feed() to service_role;

-- ---------------------------------------------------------------- favourites (signed-in Livez users)
-- One row per (user, event). Lives in public so the page can use it directly through the API;
-- RLS keeps every user to their own rows. No FK to agenda.events: a favourite survives an event
-- leaving the feed (the page simply doesn't show it).
create table if not exists public.agenda_favorites (
  user_id    uuid not null default auth.uid() references auth.users(id) on delete cascade,
  event_id   text not null,
  created_at timestamptz not null default now(),
  primary key (user_id, event_id)
);
alter table public.agenda_favorites enable row level security;
drop policy if exists "own favorites: read" on public.agenda_favorites;
drop policy if exists "own favorites: add" on public.agenda_favorites;
drop policy if exists "own favorites: remove" on public.agenda_favorites;
create policy "own favorites: read" on public.agenda_favorites for select to authenticated using (user_id = auth.uid());
create policy "own favorites: add" on public.agenda_favorites for insert to authenticated with check (user_id = auth.uid());
create policy "own favorites: remove" on public.agenda_favorites for delete to authenticated using (user_id = auth.uid());
revoke all on public.agenda_favorites from anon;
grant select, insert, delete on public.agenda_favorites to authenticated;
