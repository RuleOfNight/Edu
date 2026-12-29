-- ClickHouse 25.8. Install once per local table, BEFORE granting readers SELECT.
-- The ON clause of CREATE ROW POLICY cannot bind {name:Identifier} in 25.8.
-- Render with the client, review its output, then run that output as an admin.
-- Example (shell, both clients pointed at the same server):
--   clickhouse-client --multiquery --param_data_db=sales --param_data_table=orders \
--     --param_tenant_col=company_id --param_scope_col=branch_id --param_pair_col=region_id \
--     < clickhouse/tenant_row_permissions.sql | clickhouse-client --multiquery
-- For one dimension, use branch_id for BOTH scope_col and pair_col.
-- Names are limited to simple ASCII identifiers. Values for grants are the
-- exact toString() representation of each non-null key in the source table.
--
-- Reserve tenant_acl and the policy names below for this installer. Use new
-- tables without other policies. Keep the column mapping fixed for a table.
-- IF NOT EXISTS preserves the installed policies on repeats. Review any change
-- of mapping, table replacement or name reuse offline before enabling access.
-- Each authenticated reader needs a distinct ClickHouse user and SELECT on
-- both the local table and tenant_acl.read_grants. Grant these separately only
-- after verifying the policies. No shared service account, write/DDL rights,
-- distributed queries, alternate read paths or cached results for these users.

WITH
    {data_db:String} AS db_name,
    {data_table:String} AS table_name,
    {tenant_col:String} AS tenant_key,
    {scope_col:String} AS scope_key,
    {pair_col:String} AS pair_key,
    [db_name, table_name, tenant_key, scope_key, pair_key] AS identifiers,
    format($$
    (toString(`{2}`), toString(`{3}`), toString(`{4}`)) IN
    (
        SELECT g.tenant_id, g.scope_id, g.pair_id
        FROM tenant_acl.read_grants AS g
        WHERE g.principal = currentUser()
          AND g.resource_db = '{0}'
          AND g.resource_table = '{1}'
    )$$, db_name, table_name, tenant_key, scope_key, pair_key) AS allowed_rows
SELECT format($$
SELECT throwIf(
    count() != length(arrayDistinct(['{2}', '{3}', '{4}'])),
    'Check the target table and tenant, scope and pair columns before installation'
)
FROM system.columns
WHERE database = '{0}' AND table = '{1}' AND name IN ('{2}', '{3}', '{4}')
FORMAT Null;

CREATE DATABASE IF NOT EXISTS tenant_acl;
CREATE TABLE IF NOT EXISTS tenant_acl.read_grants
(
    principal      String,
    tenant_id      String,
    resource_db    String,
    resource_table String,
    scope_id       String,
    pair_id        String
)
ENGINE = MergeTree
ORDER BY (principal, resource_db, resource_table, tenant_id, scope_id, pair_id);

-- Install the restrictive condition first. It remains mandatory even when
-- other permissive policies are combined with OR. Both rules deny by default.
CREATE ROW POLICY IF NOT EXISTS tenant_grants_guard ON tenant_acl.read_grants
    AS RESTRICTIVE FOR SELECT USING principal = currentUser() TO ALL;
CREATE ROW POLICY IF NOT EXISTS tenant_grants_read ON tenant_acl.read_grants
    AS PERMISSIVE FOR SELECT USING principal = currentUser() TO ALL;

CREATE ROW POLICY IF NOT EXISTS tenant_data_guard ON `{0}`.`{1}`
    AS RESTRICTIVE FOR SELECT USING {5} TO ALL;
CREATE ROW POLICY IF NOT EXISTS tenant_data_read ON `{0}`.`{1}`
    AS PERMISSIVE FOR SELECT USING {5} TO ALL;
$$, db_name, table_name, tenant_key, scope_key, pair_key, allowed_rows)
WHERE throwIf(
    NOT arrayAll(s -> match(s, '^[A-Za-z_][A-Za-z0-9_]*$'), identifiers)
    OR lower(db_name) IN ('tenant_acl', 'system', 'information_schema')
    OR tenant_key IN (scope_key, pair_key),
    'Use simple names, a business database and a separate tenant column'
) = 0
FORMAT TabSeparatedRaw;

-- Admin examples only. Grant exactly one (company, branch, region) tuple:
-- INSERT INTO tenant_acl.read_grants
--     (principal, tenant_id, resource_db, resource_table, scope_id, pair_id)
-- VALUES ('reader_42', 'acme', 'sales', 'orders', 'B7', 'R2');
-- For a branch-only table, repeat the branch in the last two positions:
-- INSERT INTO tenant_acl.read_grants VALUES ('reader_42', 'acme', 'sales', 'stock', 'B7', 'B7');
-- Revoke all copies of the exact grant and wait for the local mutation.
-- Serialize changes to this grant. Queries already in progress may finish.
-- ALTER TABLE tenant_acl.read_grants DELETE WHERE principal = 'reader_42'
--     AND tenant_id = 'acme' AND resource_db = 'sales' AND resource_table = 'orders'
--     AND scope_id = 'B7' AND pair_id = 'R2' SETTINGS mutations_sync = 1;
