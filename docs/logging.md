# Logging

```python
setup_logging(config=config)
```

`setup_logging` is in [logs.py](../api/logs.py). Call it once when the program starts.
Messages go to stderr.

```text
[20261209 10:15:02] INFO api.reconciling.reading.read read.py:112: read 14 role(s) that start with slp_local_dev_ in catalog warehouse
[20261209 10:15:02] WARNING api.reconciling.planning.plan plan.py:233: schema marts does not exist yet, so its grants were not planned
```

Each line names the module and the file and line the message comes from.
When stderr is a terminal the timestamp is light blue, a warning is yellow and an
[orphaned role](reconcile.md#orphaned-roles) is pink. Written
to a file or a pipe, a line has no colour codes.

| Level | What is logged |
| --- | --- |
| `DEBUG` | Everything, see below. Shown only when asked for. |
| `INFO` | How many roles were read, how many changes were planned, how many passwords are set again without being compared, each change as it is applied, the commit. |
| `WARNING` | Each warning and each orphaned role of a plan, and each role that reading the cluster leaves alone for its name. |
| `ERROR` | Each reason a plan cannot work, and a failure while applying. |

## Debug

| Setting | Environment variable | Shows at `DEBUG` |
| --- | --- | --- |
| `debug` | `RK_DEBUG=True` | All of the below. |
| `debug_read` | `RK_DEBUG_READ=True` | Each query that is run and how many rows it returned. |
| `debug_plan` | `RK_DEBUG_PLAN=True` | Each planned change, and what was compared and left alone. |
| `debug_apply` | `RK_DEBUG_APPLY=True` | Each statement as it is run, with `'***'` in place of a password hash. |
