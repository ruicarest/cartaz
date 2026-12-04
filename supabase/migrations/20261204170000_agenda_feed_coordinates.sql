-- The agenda's feed now says where each event is (2026-12-04): the venue's coordinates, when known, so the
-- page can show a map and sort out what is near the visitor. The visitor's own position never leaves the
-- browser: the page does the distance maths itself.
-- Coordinates come from the sources or, for venues they don't place, from OpenStreetMap (agenda/geocode.py).
-- Same access as before: only agenda_feed(p_token), behind Turnstile, can call this.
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
revoke execute on function public.agenda_feed() from public, anon, authenticated;
