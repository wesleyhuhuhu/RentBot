-- RentBot cloud tables. Paste into Supabase -> SQL Editor -> Run.
-- Already applied to your "RentBot" project; kept here to rebuild it if ever needed.
-- Safe to run again (everything is "if not exists" / "or replace").
--
-- >>> EDIT THE EMAIL ON THE LAST LINE to the address you'll sign in to the dashboard with. <<<

create table if not exists rent_listings (
  id text primary key,                 -- "<source>:<source id>"
  source text not null,
  url text not null,
  title text, price integer, price_text text, beds text, address text, city text,
  lat double precision, lng double precision, image text,
  kind text, lease_class text, lease_label text, available text, posted text,
  description text, contact_email text, phone text,
  first_seen text, last_seen text, active integer default 1,
  -- fields you change from the dashboard (last change wins between phone and PC)
  status text not null default 'new',  -- new | saved | maybe | dismissed
  notes text default '',
  status_updated timestamptz not null default now()
);
create index if not exists rent_listings_status on rent_listings(status);

create table if not exists rent_messages (
  listing_id text primary key references rent_listings(id) on delete cascade,
  channel text, to_addr text, subject text, body text,
  status text,                         -- needs_action | queued | send_requested | sent | skipped | failed
  error text, created text, sent_at text,
  updated_at timestamptz not null default now()
);

create table if not exists rent_runs (
  id bigint generated always as identity primary key,
  started text, finished text, summary jsonb
);

-- "Search now" from your phone: the PC picks these up within a minute.
create table if not exists rent_commands (
  id bigint generated always as identity primary key,
  cmd text not null,
  created timestamptz not null default now(),
  done_at timestamptz
);

-- Heartbeat from the PC: is a search running, is email set up, when it last checked in.
create table if not exists rent_state (
  id integer primary key default 1,
  running boolean default false,
  smtp boolean default false,
  updated_at timestamptz default now()
);

-- Only emails listed here can use the dashboard.
create table if not exists rent_owners (email text primary key);

-- Owner check lives in a schema the API doesn't expose, so it can't be called from outside.
create schema if not exists private;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated;
create or replace function private.rent_is_owner() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.rent_owners where lower(email) = lower(auth.jwt() ->> 'email'));
$$;
revoke execute on function private.rent_is_owner() from public, anon;
grant execute on function private.rent_is_owner() to authenticated;

alter table rent_listings enable row level security;
alter table rent_messages enable row level security;
alter table rent_runs     enable row level security;
alter table rent_commands enable row level security;
alter table rent_state    enable row level security;
alter table rent_owners   enable row level security;   -- no policies: only the PC's service key can read it

drop policy if exists rent_listings_owner on rent_listings;
create policy rent_listings_owner on rent_listings for all to authenticated
  using (private.rent_is_owner()) with check (private.rent_is_owner());

drop policy if exists rent_messages_owner on rent_messages;
create policy rent_messages_owner on rent_messages for all to authenticated
  using (private.rent_is_owner()) with check (private.rent_is_owner());

drop policy if exists rent_runs_owner on rent_runs;
create policy rent_runs_owner on rent_runs for select to authenticated using (private.rent_is_owner());

drop policy if exists rent_commands_owner on rent_commands;
create policy rent_commands_owner on rent_commands for all to authenticated
  using (private.rent_is_owner()) with check (private.rent_is_owner());

drop policy if exists rent_state_owner on rent_state;
create policy rent_state_owner on rent_state for select to authenticated using (private.rent_is_owner());

grant select, insert, update, delete on rent_listings, rent_messages, rent_commands to authenticated;
grant select on rent_runs, rent_state to authenticated;
grant usage, select on all sequences in schema public to authenticated;
revoke all on rent_listings, rent_messages, rent_runs, rent_commands, rent_state, rent_owners from anon;

insert into rent_state (id) values (1) on conflict do nothing;

insert into rent_owners (email) values ('you@gmail.com') on conflict do nothing;   -- <<< your email
