-- Samples for the agenda's topic pages (2026-12-04): livez.art/eventos/hoje, /amanha, /fim-de-semana and one
-- per category (/eventos/concertos …), printed in the HTML by the site's Worker like agenda_teaser() is for
-- /eventos/. The caller picks a view by name, never a date range or a size, so this can't be used to page
-- through the agenda: each view is at most 40 events, with title, category, day, time and venue only.
--
--   'hoje' | 'amanha' | 'fim-de-semana'   events starting in that window (Friday to Sunday; from today once
--                                         the weekend has started, the same rule as the page's filter)
--   a category id                         the next dated events of that category (at most 6 a day), then
--                                         the ones already running (exhibitions, seasons), ending soonest first
-- Returns {total, from, to, events} or null for an unknown view. "total" is how many events the view has.
create or replace function public.agenda_teaser(p_view text)
returns jsonb language plpgsql stable security definer set search_path = agenda, public as $$
declare
  today date := (now() at time zone 'Europe/Lisbon')::date;
  dow int := extract(dow from today)::int;      -- 0 Sunday … 6 Saturday
  d_from date; d_to date; cat text; per_day int;
begin
  if p_view = 'hoje' then d_from := today; d_to := today; per_day := 40;
  elsif p_view = 'amanha' then d_from := today + 1; d_to := today + 1; per_day := 40;
  elsif p_view = 'fim-de-semana' then
    d_from := case when dow = 0 or dow >= 5 then today else today + (5 - dow) end;
    d_to := case when dow = 0 then today else today + (7 - dow) end;
    per_day := 14;
  elsif exists (select 1 from categories where id = p_view) then
    cat := p_view; d_from := today; d_to := today + 60; per_day := 6;
  else
    return null;
  end if;

  return (
    with pool as (
      select e.title, coalesce(c.label, e.category) as label, e.start_date, e.end_date, e.start_at, e.has_time,
             e.venue, e.city, (e.start_date < today) as running,
             coalesce(e.start_at::time < time '06:00', false) as late,
             -- one of each category first, so a day isn't all cinema sessions; after-midnight sessions go last
             row_number() over (partition by e.start_date, e.category
                                order by e.has_time desc, coalesce(e.start_at::time < time '06:00', false),
                                         e.start_at nulls last, e.title) as cat_n
      from events e
      left join categories c on c.id = e.category
      where e.removed_at is null
        and case when cat is null then e.start_date between d_from and d_to
                 else e.category = cat and coalesce(e.end_date, e.start_date) >= today and e.start_date <= d_to end
    ), ranked as (
      select p.*, row_number() over (partition by p.start_date order by p.cat_n, p.late, p.start_at nulls last, p.title) as day_n
      from pool p
    ), picked as (
      select * from ranked r
      where r.running or r.day_n <= per_day
      order by r.running, case when r.running then r.end_date else r.start_date end, r.day_n
      limit 40
    )
    select jsonb_build_object(
      'total', (select count(*) from pool), 'from', d_from, 'to', d_to,
      'events', coalesce((select jsonb_agg(jsonb_build_object(
          'title', k.title, 'category', k.label, 'date', k.start_date,
          'time', case when k.has_time and not k.running then to_char(k.start_at, 'HH24:MI') end,
          'venue', k.venue, 'city', k.city, 'until', case when k.running then k.end_date end)
          order by k.running, case when k.running then k.end_date else k.start_date end, k.late, k.start_at nulls last, k.title)
        from picked k), '[]'::jsonb))
  );
end;
$$;

revoke all on function public.agenda_teaser(text) from public;
grant execute on function public.agenda_teaser(text) to anon, authenticated;
