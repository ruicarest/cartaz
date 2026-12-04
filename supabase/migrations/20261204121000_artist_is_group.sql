-- Whether an artist page is a group (a company, a collective) or one person (2026-12-04). Only used for the
-- structured data the site's Worker prints on artist pages (schema.org PerformingGroup vs Person).
alter table public.artists add column if not exists is_group boolean not null default false;
update public.artists set is_group = true where handle = 'improolicos';
