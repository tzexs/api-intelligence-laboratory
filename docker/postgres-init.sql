-- The application role, and the two attributes that matter are the ones it does
-- NOT have.
--
-- `FORCE ROW LEVEL SECURITY` removes the *owner's* exemption from its own
-- policies. It does nothing about the other two exemptions: a **superuser** and
-- any role with **BYPASSRLS** ignore row security outright, and no policy can
-- reach them. So the most careless possible connection string — the one that
-- uses the cluster's bootstrap superuser — has no isolation at all, however
-- carefully the policies were written.
--
-- That is why this file exists rather than the tests simply connecting as the
-- role the container creates for us: `tests/test_tenancy.py` must run as a role
-- shaped like the one a deployment should use, or it would pass by bypassing
-- the thing it claims to check.

CREATE ROLE app LOGIN PASSWORD 'app'
    NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;

-- The platform console. Reads the estate — which customers exist, who owns
-- them, who was given access to what — and cannot read a customer's data,
-- because it has no privilege on the tables that hold it.
--
-- The grants are applied by `lab.db.engine.apply_console_grants`, derived from
-- `CONSOLE_READABLE` so the list has one home. This file only creates the role;
-- what it may read is a property of the schema, not of the container.
--
-- NOSUPERUSER and NOBYPASSRLS for the same reason `app` has them: those two
-- attributes ignore row security outright, and a console that bypassed it would
-- reach every tenant through the one table it is allowed to read.
CREATE ROLE console LOGIN PASSWORD 'console'
    NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;
