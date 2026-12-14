# Logging

```python
setup_logging(config)
```

`setup_logging` is in [logs.py](../logs.py). Call it once when the program starts.
Messages go to stderr.

```text
[20261209 10:15:02] INFO reconcile.read.read read.py:112: read 14 roles that start with zzz_dev_ in catalog warehouse
[20261209 10:15:02] WARNING reconcile.plan.plan plan.py:154: schema marts does not exist yet, so its grants were not planned
```

Each line names the module and the file and line the message comes from.
A warning is yellow when stderr is a terminal, and plain when it goes to a file or a
pipe.

| Level | What is logged |
| --- | --- |
| `DEBUG` | Everything, see below. Shown only when asked for. |
| `INFO` | How many roles were read, how many changes were planned, how many passwords are set again without being compared, each change as it is applied, the commit. |
| `WARNING` | Each warning of a plan, and each role that reading the cluster leaves alone for its name. |
| `ERROR` | Each reason a plan cannot work, and a failure while applying. |

## Debug

| Setting | Environment variable | Shows at `DEBUG` |
| --- | --- | --- |
| `debug` | `ZZZ_DEBUG=True` | All of the below. |
| `debug_read` | `ZZZ_DEBUG_READ=True` | Each query that is run and how many rows it returned. |
| `debug_plan` | `ZZZ_DEBUG_PLAN=True` | Each planned change, and what was compared and left alone. |
| `debug_apply` | `ZZZ_DEBUG_APPLY=True` | Each statement as it is run. |
