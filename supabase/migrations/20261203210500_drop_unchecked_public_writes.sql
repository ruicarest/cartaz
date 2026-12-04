-- Phase 2 of the bot protection (see 20261203210000): the site now sends a Turnstile token everywhere
-- (verified live 2026-12-04), so the unchecked paths go.

-- The token-less functions.
drop function if exists public.suggest_feature(text, text, text);
drop function if exists public.follow_artist(uuid, text);
drop function if exists public.remind_event(uuid, text);

-- The whole agenda in one token-less call: kept, but only for agenda_feed(p_token) to use.
revoke execute on function public.agenda_feed() from public, anon, authenticated;

-- No direct table access: writes go through the checked functions above (SECURITY DEFINER), the follower
-- count through the artist_stats view (runs as its owner), suggestions are read by admin_list_suggestions().
drop policy if exists follow_insert on public.follows;
drop policy if exists reminder_insert on public.event_reminders;
revoke all on public.follows, public.event_reminders, public.feature_suggestions from anon, authenticated;
