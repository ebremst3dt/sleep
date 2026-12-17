# Resources

| Resource | PostgreSQL statement | Class |
| --- | --- | --- |
| Role | `CREATE ROLE` | `Role` |
| Membership of a role in another role | `GRANT role TO role`, `REVOKE role FROM role` | `Role.member_of` |
| Privilege on a catalog | `GRANT ... ON DATABASE` | `CatalogGrant` |
| Privilege on a schema | `GRANT ... ON SCHEMA` | `SchemaGrant` |
| Privilege on the tables in a schema | `GRANT ... ON ALL TABLES IN SCHEMA` | `TableGrant` |
| Privilege on the sequences in a schema | `GRANT ... ON ALL SEQUENCES IN SCHEMA` | `SequenceGrant` |
| Privilege on tables and sequences created later | `ALTER DEFAULT PRIVILEGES` | `TableGrant`, `SequenceGrant` |
| Catalog | `CREATE DATABASE`, `DROP DATABASE` | `Catalog` |
| Schema | `CREATE SCHEMA`, `DROP SCHEMA` | `Schema` |

## Roles

| Role | Example name | Can log in |
| --- | --- | --- |
| Person | `slp_local_dev_human_alice` | yes |
| Service account | `slp_local_dev_serviceacc_pipeline` | yes |
| Team | `slp_local_dev_analyst` | no |
| Read role of a schema | `slp_local_dev_warehouse_finance_read` | no |
| Write role of a schema | `slp_local_dev_warehouse_finance_write` | no |
| Create role of a catalog | `slp_local_dev_warehouse_create` | no |

See [How roles inherit from each other](roles.md).
