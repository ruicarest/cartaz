-- A small public sample of the agenda (2026-12-04), printed in the HTML of livez.art/eventos by the site's
-- Worker (worker/index.js) so search engines and the first paint have something to show. The full agenda stays
-- behind Turnstile (agenda_feed(p_token)); this is deliberately a fraction of it: the next 7 days, at most
-- 8 events a day, and only title, category, day, time and venue. No ids, links, prices or images.
create or replace function public.agenda_teaser()
returns jsonb language sql stable security definer set search_path = agenda, public as $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'title', s.title, 'category', s.label, 'date', s.start_date,
           'time', case when s.has_time then to_char(s.start_at, 'HH24:MI') end,
           'venue', s.venue, 'city', s.city)
           order by s.start_date, s.start_at nulls last, s.title), '[]'::jsonb)
  from (
    select r.*, row_number() over (partition by r.start_date order by r.cat_n, r.late, r.start_at nulls last, r.title) as n
    from (
      -- one of each category first, so a day isn't eight cinema sessions; after-midnight sessions go last
      select e.title, coalesce(c.label, e.category) as label, e.start_date, e.start_at, e.has_time, e.venue, e.city,
             coalesce(e.start_at::time < time '06:00', false) as late,
             row_number() over (partition by e.start_date, e.category
                                order by e.has_time desc, coalesce(e.start_at::time < time '06:00', false),
                                         e.start_at nulls last, e.title) as cat_n
      from events e
      left join categories c on c.id = e.category
      where e.removed_at is null
        and e.start_date >= current_date and e.start_date < current_date + 7
    ) r
  ) s
  where s.n <= 8;
$$;

revoke all on function public.agenda_teaser() from public;
grant execute on function public.agenda_teaser() to anon, authenticated;
