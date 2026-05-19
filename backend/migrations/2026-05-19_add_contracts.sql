-- Contracts feature: structured contract storage layered on top of `documents`.
--
-- A `contracts` row is the structured metadata view of a single uploaded
-- contract file. The underlying file, R2 keys, versions, and viewer
-- pipeline stay in `documents` / `document_versions` so we get upload,
-- DOCX->PDF rendition, and the existing viewer for free.
--
-- Run this against any existing Supabase database. The same DDL is folded
-- into backend/schema.sql for fresh installs.

create table if not exists public.contracts (
    id uuid primary key default gen_random_uuid(),
    user_id text not null,
    document_id uuid not null references public.documents(id) on delete cascade,
    title text not null,
    counterparty text,
    contract_type text,
    effective_date date,
    expiry_date date,
    value_amount numeric(18, 2),
    value_currency text,
    status text not null default 'active'
        check (status in ('draft', 'active', 'expired', 'terminated', 'archived')),
    summary text,
    tags text[] not null default '{}',
    extraction_status text not null default 'pending'
        check (extraction_status in ('pending', 'processing', 'ready', 'error')),
    extraction_error text,
    extraction_model text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create unique index if not exists contracts_document_id_key
    on public.contracts (document_id);

create index if not exists contracts_user_created_idx
    on public.contracts (user_id, created_at desc);

create index if not exists contracts_user_status_idx
    on public.contracts (user_id, status);

create index if not exists contracts_user_expiry_idx
    on public.contracts (user_id, expiry_date)
    where expiry_date is not null;

create or replace function public.contracts_set_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at := now();
    return new;
end;
$$;

drop trigger if exists contracts_set_updated_at on public.contracts;
create trigger contracts_set_updated_at
    before update on public.contracts
    for each row execute procedure public.contracts_set_updated_at();

-- Lock down direct API access; the backend uses the service role.
revoke all on public.contracts from anon, authenticated;
