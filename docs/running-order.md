# The order things have to happen in

1. Create the roles (`ClusterDeclaration.create_role_statements()`).
2. Grant on the catalog (`Catalog.grant_catalog_statements()`), so the pipeline can
   create schemas.
3. The pipeline creates its schemas.
4. Grant on those schemas (`Catalog.grant_schema_statements()`). A grant on a schema
   cannot run before the schema exists; it is safe to run again later.
