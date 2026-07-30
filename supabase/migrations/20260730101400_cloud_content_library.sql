-- Parallel Editions private content library.
-- Apply with the Supabase CLI or paste into the SQL editor once per project.

create table if not exists public.cloud_books (
  owner_id uuid not null references auth.users(id) on delete cascade,
  id text not null check (id ~ '^[a-z0-9][a-z0-9-]*$'),
  title text not null,
  source_language text not null default 'en',
  translation_language text not null default 'zh',
  current_version text not null check (current_version ~ '^[a-f0-9]{64}$'),
  object_path text not null,
  size_bytes bigint not null check (size_bytes >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  deleted_at timestamptz,
  primary key (owner_id, id)
);

create table if not exists public.cloud_reader_state (
  owner_id uuid not null references auth.users(id) on delete cascade,
  book_id text not null,
  state_key text not null,
  value jsonb not null default '{}'::jsonb,
  device_id text,
  updated_at timestamptz not null default now(),
  primary key (owner_id, book_id, state_key),
  foreign key (owner_id, book_id)
    references public.cloud_books(owner_id, id) on delete cascade
);

create or replace function public.set_cloud_updated_at()
returns trigger language plpgsql set search_path = '' as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists cloud_books_updated_at on public.cloud_books;
create trigger cloud_books_updated_at before update on public.cloud_books
for each row execute function public.set_cloud_updated_at();

drop trigger if exists cloud_reader_state_updated_at on public.cloud_reader_state;
create trigger cloud_reader_state_updated_at before update on public.cloud_reader_state
for each row execute function public.set_cloud_updated_at();

alter table public.cloud_books enable row level security;
alter table public.cloud_reader_state enable row level security;

drop policy if exists "owners manage cloud books" on public.cloud_books;
create policy "owners manage cloud books" on public.cloud_books
for all using ((select auth.uid()) = owner_id)
with check ((select auth.uid()) = owner_id);

drop policy if exists "owners manage reader state" on public.cloud_reader_state;
create policy "owners manage reader state" on public.cloud_reader_state
for all using ((select auth.uid()) = owner_id)
with check ((select auth.uid()) = owner_id);

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'parallel-editions', 'parallel-editions', false, 52428800,
  array['application/vnd.parallel-editions.book+zip']
)
on conflict (id) do update set
  public = excluded.public,
  file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "owners read book packages" on storage.objects;
create policy "owners read book packages" on storage.objects
for select using (
  bucket_id = 'parallel-editions'
  and (storage.foldername(name))[1] = (select auth.uid())::text
);

drop policy if exists "owners upload book packages" on storage.objects;
create policy "owners upload book packages" on storage.objects
for insert with check (
  bucket_id = 'parallel-editions'
  and (storage.foldername(name))[1] = (select auth.uid())::text
);

drop policy if exists "owners update book packages" on storage.objects;
create policy "owners update book packages" on storage.objects
for update using (
  bucket_id = 'parallel-editions'
  and (storage.foldername(name))[1] = (select auth.uid())::text
);

drop policy if exists "owners delete book packages" on storage.objects;
create policy "owners delete book packages" on storage.objects
for delete using (
  bucket_id = 'parallel-editions'
  and (storage.foldername(name))[1] = (select auth.uid())::text
);
