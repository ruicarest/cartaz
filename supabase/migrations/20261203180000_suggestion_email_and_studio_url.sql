-- 1) Email every new feature suggestion to the admin (same Resend sender as the other notifications).
--    The text comes from the public site, so it is HTML-escaped before going into the email.
create or replace function public._html_escape(t text)
returns text language sql immutable as $$
  select replace(replace(replace(replace(coalesce(t, ''), '&', '&amp;'), '<', '&lt;'), '>', '&gt;'), '"', '&quot;')
$$;

create or replace function public._notify_admin_suggestion()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  perform public._send_email(
    'ruicarest@gmail.com',
    'Livez suggestion: ' || left(regexp_replace(new.body, '\s+', ' ', 'g'), 60),
    '<div style="font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1a1a1f;max-width:520px">'
      || '<p style="font-size:16px">💡 New feature suggestion on Livez:</p>'
      || '<div style="border:1px solid #e5e3df;border-radius:14px;padding:14px 16px;margin:10px 0;font-size:15px;white-space:pre-wrap">'
      || public._html_escape(new.body) || '</div>'
      || '<p style="color:#6f6d78;font-size:13px">'
      || coalesce('From: ' || public._html_escape(new.email), 'No email left')
      || coalesce(' · sent from livez.art/' || public._html_escape(new.handle), '')
      || '</p></div>'
  );
  return new;
end;
$$;
revoke all on function public._notify_admin_suggestion() from public, anon, authenticated;

drop trigger if exists trg_admin_suggestion on feature_suggestions;
create trigger trg_admin_suggestion after insert on feature_suggestions
  for each row execute function public._notify_admin_suggestion();

-- 2) The Studio lives at livez.art/studio now (no ".html"): fix the link in the co-artist email.
do $$
declare d text;
begin
  select pg_get_functiondef('public._notify_coartist_invite'::regproc) into d;
  execute replace(d, 'https://livez.art/studio.html', 'https://livez.art/studio');
end $$;
