create schema if not exists trader;
revoke all on schema trader from public, anon, authenticated;
create table trader.accounts(
 id bigint generated always as identity primary key,
 email text unique not null,
 password_hash text not null,
 profile jsonb not null,
 snapshot jsonb,
 revision bigint not null default 0 check(revision>=0),
 backup text unique not null,
 reset_hash text unique, reset_deadline timestamptz,
 created_at timestamptz not null default now()
);
create table trader.sessions(
 digest text primary key, owner_id bigint not null references trader.accounts on delete cascade,
 expires timestamptz not null default now()+interval '7 days');
create index sessions_owner on trader.sessions(owner_id);
create index sessions_expiry on trader.sessions(expires);
create table trader.limits (key text primary key, until_at timestamptz not null,n int not null);
create index limit_expiry on trader.limits(until_at);
create table trader.config (digest text primary key);
insert into trader.config values ('SERVICE_HASH');
alter table trader.config enable row level security;
alter table trader.accounts enable row level security;
alter table trader.sessions enable row level security;
alter table trader.limits enable row level security;
create function public.trader_api(secret text, op text, payload jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
 a trader.accounts;
 nreq int;
 d text := payload->>'session';
 mail text := payload->>'email';
begin
 if not exists(select 1 from trader.config where digest=encode(sha256(convert_to(secret,'UTF8')),'hex')) then
  raise insufficient_privilege;
 end if;
 if op='ready' then
  perform 1 from trader.accounts limit 1;
  perform 1 from trader.sessions limit 1;
  return '{"ready":true}';
 elsif op='limit' then
  delete from trader.limits where until_at<now();
  insert into trader.limits values (payload->>'key',now()+interval '1 minute',1)
   on conflict (key) do update set n=trader.limits.n+1 returning n into nreq;
  return jsonb_build_object('count',nreq);
 elsif op='lookup' then
  return jsonb_build_object('hash',(select password_hash from trader.accounts where email=mail));
 elsif op='logout' then
  delete from trader.sessions where digest=d;
  return '{"ok":true}';
 elsif op='forgot' then
  update trader.accounts set reset_hash=payload->>'hash', reset_deadline=now()+interval '15 minutes'
   where email=mail and (reset_deadline is null or reset_deadline<now()+interval '14 minutes');
  return jsonb_build_object('send',found);
 elsif op='reset' then
  update trader.accounts set password_hash=payload->>'hash', backup=payload->>'backup',reset_hash=null,reset_deadline=null
  where backup=payload->>'code' or (reset_hash=payload->>'code' and reset_deadline>now()) returning * into a;
  if not found then return '{"error":"Invalid or expired code."}'; end if;
  delete from trader.sessions where owner_id=a.id;
  return '{"ok":true}';
 elsif op='register' then
  insert into trader.accounts(email,password_hash,profile,backup)
  values(mail,payload->>'hash',payload->'profile',payload->>'backup') on conflict(email) do nothing returning * into a;
  if not found then return '{"error":"An account already uses this email."}'; end if;
 elsif op='login' then
  select * into a from trader.accounts where email=mail and password_hash=payload->>'hash' for update;
  if not found then return '{"error":"Sign in again."}'; end if;
 elsif op in ('session','state') then
  select u.* into a from trader.accounts u join trader.sessions s on s.owner_id=u.id
   where s.digest=d and s.expires>now() for update of u;
  if not found then return '{"user":null}'; end if;
  if op='state' then
   if a.id=(payload->>'owner')::bigint then
    if a.revision=(payload->>'revision')::bigint then
     update trader.accounts set snapshot=payload->'state',revision=revision+1 where id=a.id;
     return jsonb_build_object('revision',a.revision+1);
    elsif a.revision-1=(payload->>'revision')::bigint and a.snapshot=payload->'state' then
     return jsonb_build_object('revision',a.revision);
    end if;
   end if;
   return '{"error":"Account changed. Reload before continuing."}';
  end if;
 else raise invalid_parameter_value;
 end if;
 if op in ('register','login') then
  delete from trader.sessions where expires<=now();
  insert into trader.sessions(digest,owner_id) values(d,a.id);
 end if;
 return jsonb_build_object('user',a.profile||jsonb_build_object('id',a.id,'revision',a.revision,'email',a.email),'state',a.snapshot);
end $$;
revoke all on function public.trader_api(text,text,jsonb) from public,authenticated;
grant execute on function public.trader_api(text,text,jsonb) to anon;
