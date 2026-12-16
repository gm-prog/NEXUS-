-- INC-003 synthetic PostgreSQL schema, roles, and bounded harness seed.
--
-- The row count is deliberately reduced from the fixture's 2.5M rows to a
-- bounded local harness dataset. The reduction is recorded as a harness
-- assumption in the demo docs and in the emitted telemetry; it is never
-- presented as a fixture fact.
--
-- Roles:
--   nexus_user_reader    read-only application role used by user-service.
--   nexus_user_migrator  narrowly scoped private migration controller. It owns
--                        no relations, cannot read or write the table, and can
--                        only execute the two fixed index functions plus
--                        ANALYZE (via MAINTAIN) on the one named table.

CREATE ROLE nexus_user_reader
  LOGIN
  PASSWORD 'local-demo-reader-only'
  NOSUPERUSER
  NOCREATEDB
  NOCREATEROLE
  NOINHERIT
  CONNECTION LIMIT 10;

CREATE ROLE nexus_user_migrator
  LOGIN
  PASSWORD 'local-demo-migrator-only'
  NOSUPERUSER
  NOCREATEDB
  NOCREATEROLE
  NOINHERIT
  CONNECTION LIMIT 2;

GRANT CONNECT ON DATABASE nexus_user TO nexus_user_reader, nexus_user_migrator;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO nexus_user_reader, nexus_user_migrator;

CREATE TABLE public.users (
  user_ref text PRIMARY KEY,
  email text NOT NULL,
  display_name text NOT NULL
);

INSERT INTO public.users (user_ref, email, display_name)
SELECT
  'user-' || lpad(n::text, 6, '0'),
  'user' || lpad(n::text, 6, '0') || '@example.invalid',
  'Synthetic User ' || n
FROM generate_series(1, 200000) AS n;

GRANT SELECT ON public.users TO nexus_user_reader;

-- Fixed, narrowly scoped migration primitives. Each function performs exactly
-- one named-index operation and nothing else; the controller role receives
-- EXECUTE on these functions instead of table ownership or general DDL.
CREATE FUNCTION public.nexus_inc003_drop_users_email_index()
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
  IF to_regclass('public.idx_users_email') IS NULL THEN
    RETURN false;
  END IF;
  DROP INDEX public.idx_users_email;
  RETURN true;
END;
$$;

CREATE FUNCTION public.nexus_inc003_restore_users_email_index()
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
  IF to_regclass('public.idx_users_email') IS NOT NULL THEN
    RETURN false;
  END IF;
  CREATE INDEX public.idx_users_email ON public.users (email);
  RETURN true;
END;
$$;

CREATE FUNCTION public.nexus_inc003_analyze_users()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
  ANALYZE public.users;
END;
$$;

REVOKE ALL ON FUNCTION public.nexus_inc003_drop_users_email_index() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.nexus_inc003_restore_users_email_index() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.nexus_inc003_analyze_users() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.nexus_inc003_drop_users_email_index() TO nexus_user_migrator;
GRANT EXECUTE ON FUNCTION public.nexus_inc003_restore_users_email_index() TO nexus_user_migrator;
GRANT EXECUTE ON FUNCTION public.nexus_inc003_analyze_users() TO nexus_user_migrator;
GRANT MAINTAIN ON public.users TO nexus_user_migrator;

CREATE INDEX idx_users_email ON public.users (email);
ANALYZE public.users;
