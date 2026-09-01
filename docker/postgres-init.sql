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
