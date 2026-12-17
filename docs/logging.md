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

With `debug`, or `RK_DEBUG=True`, every step also logs at `DEBUG`:

| Module | What it shows |
| --- | --- |
| `api.reconciling.reading` | Each query that is run and how many rows it returned. |
| `api.reconciling.planning` | Each planned change, and what was compared and left alone. |
| `api.reconciling.writing` | Each statement as it is run, with `'***'` in place of a password hash. |

To see one step only, search the log for its module.
