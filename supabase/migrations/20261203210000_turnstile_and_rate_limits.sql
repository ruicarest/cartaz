-- Bot protection for the public write paths and the agenda feed (2026-12-03).
--
-- Every anonymous call now carries a Cloudflare Turnstile token (the same invisible widget as sign-in),
-- checked here against Cloudflare's siteverify with the secret kept in Vault ('turnstile_secret'), and is
-- limited per client IP. Phase 1 (this file) adds the checked functions next to the old ones; phase 2
-- (20261203210500) removes the old ones and the direct table access once the site uses the new ones.

create extension if not exists http with schema extensions;

-- Private schema, not exposed by the API.
create schema if not exists guard;
revoke all on schema guard from public, anon, authenticated;

create table if not exists guard.hits (
  bucket text not null,
  key    text not null,
  at     timestamptz not null default now()
);
create index if not exists hits_bucket_key_at on guard.hits (bucket, key, at);

-- The caller's IP as Supabase's edge (Cloudflare) saw it.
create or replace function guard.client_ip() returns text
language sql stable as $$
  select coalesce(
    nullif(current_setting('request.headers', true), '')::json ->> 'cf-connecting-ip',
    split_part(nullif(current_setting('request.headers', true), '')::json ->> 'x-forwarded-for', ',', 1),
    'unknown');
$$;

-- At most p_max calls per p_window for (bucket, key); records this call when allowed. A call that then
-- fails (bad captcha) rolls the record back with it, so the limit counts accepted calls, i.e. what gets written.
create or replace function guard.allow(p_bucket text, p_key text, p_max int, p_window interval) returns boolean
language plpgsql as $$
begin
  if (select count(*) from guard.hits where bucket = p_bucket and key = p_key and at > now() - p_window) >= p_max then
    return false;
  end if;
  insert into guard.hits (bucket, key) values (p_bucket, p_key);
  if random() < 0.02 then delete from guard.hits where at < now() - interval '2 days'; end if;
  return true;
end;
$$;

-- True when Cloudflare confirms the Turnstile token. A token Cloudflare rejects is refused; if Cloudflare
-- itself can't be reached the call is let through (an outage there shouldn't take the site down).
create or replace function guard.captcha_ok(p_token text) returns boolean
language plpgsql as $$
declare
  secret text := (select decrypted_secret from vault.decrypted_secrets where name = 'turnstile_secret' limit 1);
  res extensions.http_response;
begin
  if coalesce(p_token, '') = '' or length(p_token) > 4096 then return false; end if;
  if secret is null then return true; end if;  -- not configured yet: don't lock everyone out
  perform extensions.http_set_curlopt('CURLOPT_TIMEOUT_MS', '5000');
  res := extensions.http_post(
    'https://challenges.cloudflare.com/turnstile/v0/siteverify',
    'secret=' || extensions.urlencode(secret) || '&response=' || extensions.urlencode(p_token)
      || '&remoteip=' || extensions.urlencode(guard.client_ip()),
    'application/x-www-form-urlencoded');
  if res.status >= 500 then return true; end if;
  return coalesce((res.content::jsonb ->> 'success')::boolean, false);
exception when others then
  return true;
end;
$$;

create or replace function guard.check(p_token text, p_bucket text, p_max int, p_window interval) returns void
language plpgsql as $$
begin
  if not guard.allow(p_bucket, guard.client_ip(), p_max, p_window) then
    raise exception 'rate_limited' using errcode = 'P0001', hint = 'Too many requests, try again later.';
  end if;
  if not guard.captcha_ok(p_token) then
    raise exception 'captcha_failed' using errcode = 'P0001';
  end if;
end;
$$;

revoke all on all functions in schema guard from public, anon, authenticated;

-- ------------------------------------------------------------------ checked public functions

create or replace function public.suggest_feature(p_body text, p_email text, p_handle text, p_token text)
returns void language plpgsql security definer set search_path = public as $$
begin
  if coalesce(trim(p_body), '') = '' then return; end if;
  perform guard.check(p_token, 'suggest', 3, interval '1 hour');
  -- every suggestion emails the admin: cap the total too
  if not guard.allow('suggest-all', 'all', 30, interval '1 day') then
    raise exception 'rate_limited' using errcode = 'P0001';
  end if;
  insert into feature_suggestions (body, email, handle)
  values (left(trim(p_body), 4000), nullif(left(trim(p_email), 254), ''), nullif(left(trim(p_handle), 64), ''));
end;
$$;

create or replace function public.follow_artist(p_artist uuid, p_email text, p_token text)
returns void language plpgsql security definer set search_path = public as $$
begin
  perform guard.check(p_token, 'follow', 10, interval '1 hour');
  insert into follows (artist_id, email)
  values (p_artist, lower(left(trim(p_email), 254)))
  on conflict (artist_id, email) do nothing;
end;
$$;

create or replace function public.remind_event(p_event uuid, p_email text, p_token text)
returns void language plpgsql security definer set search_path = public as $$
begin
  perform guard.check(p_token, 'remind', 20, interval '1 hour');
  insert into event_reminders (event_id, email)
  values (p_event, lower(left(trim(p_email), 254)))
  on conflict (event_id, email) do nothing;
end;
$$;

-- The agenda: same document as agenda_feed(), now only for a page that passed Turnstile.
create or replace function public.agenda_feed(p_token text)
returns jsonb language plpgsql volatile security definer set search_path = agenda, public as $$
begin
  perform guard.check(p_token, 'feed', 120, interval '1 hour');
  return public.agenda_feed();
end;
$$;

grant execute on function public.suggest_feature(text, text, text, text) to anon, authenticated;
grant execute on function public.follow_artist(uuid, text, text) to anon, authenticated;
grant execute on function public.remind_event(uuid, text, text) to anon, authenticated;
grant execute on function public.agenda_feed(text) to anon, authenticated;
