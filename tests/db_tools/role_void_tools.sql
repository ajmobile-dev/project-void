-- The limited role for LLM tools (approved by Andy 2026-12-01). Adds only; changes nothing that exists.
-- Undo:  drop owned by void_tools; drop role void_tools;
begin;
create role void_tools login nosuperuser nocreatedb nocreaterole noinherit noreplication nobypassrls connection limit 5;
comment on role void_tools is 'LLM tools: reads feeds only, no os, no memory, no writes';
-- Conveniences: a session can change these itself. The missing privileges are the real limit.
alter role void_tools set default_transaction_read_only = on;
alter role void_tools set statement_timeout = '30s';
alter role void_tools set idle_in_transaction_session_timeout = '30s';
alter role void_tools set work_mem = '64MB';
alter role void_tools set search_path = pg_catalog;
grant usage on schema feeds to void_tools;
grant select on feeds.census_places to void_tools;
commit;
