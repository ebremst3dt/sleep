# Schemas everyone may read

For data that is not sensitive there are two ways, and the first is the default:

- **An "everyone" role.** `employee` in the example reads `marts`, and every person
  is in it through their team. You decide who is in it, it shows in the tree, and it
  can be taken back from one person.
- **`public_read=True`** on `read_write_schema(...)`. This grants reading to PostgreSQL's
  `PUBLIC`: every role that can connect, including pipelines, service accounts and
  roles created later. Nobody can be left out, so keep it for open reference data
  such as calendars and country codes.

`allow_public=False` in the [config](../README.md#configuration) refuses every grant
to `PUBLIC`.
