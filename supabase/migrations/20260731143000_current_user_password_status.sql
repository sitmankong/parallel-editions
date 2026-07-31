-- Expose only whether the authenticated user has a password credential.
-- The password hash itself and every other auth.users field remain private.
create or replace function public.current_user_has_password()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(u.encrypted_password, '') <> ''
  from auth.users as u
  where u.id = (select auth.uid());
$$;

revoke all on function public.current_user_has_password() from public;
revoke all on function public.current_user_has_password() from anon;
grant execute on function public.current_user_has_password() to authenticated;

comment on function public.current_user_has_password() is
  'Returns only whether the current authenticated user has a password credential.';
