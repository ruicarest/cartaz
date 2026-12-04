-- Artist pages that search engines shouldn't list (2026-12-04): the demo profiles used to show what a page
-- looks like. The page still opens for anyone with the link; the site's Worker (worker/index.js) marks it
-- noindex and leaves it out of sitemap.xml.
alter table public.artists add column if not exists hidden_from_search boolean not null default false;
update public.artists set hidden_from_search = true
 where handle in ('anacosta', 'joaopedro', 'ritasalgado', 'migueltavares');
