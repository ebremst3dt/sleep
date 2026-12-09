# Logging

```python
setup_logging(config)
```

`setup_logging` is in [logs.py](../logs.py). Call it once when the program starts.
Messages go to stderr.

```text
2026-12-09 10:15:02,120 INFO reconcile.read.read read.py:112: read 14 roles that start with zzz_dev_ in catalog warehouse
2026-12-09 10:15:02,131 WARNING reconcile.plan plan.py:262: schema marts does not exist yet, so its grants were not planned
```

Each line names the module and the file and line the message comes from.

| Level | What is logged |
| --- | --- |
| `DEBUG` | Everything, see below. Shown only when asked for. |
| `INFO` | How many roles were read, how many steps were planned, each step as it is applied, the commit. |
| `WARNING` | Each warning of a plan. |
| `ERROR` | Each reason a plan cannot work, and a failure while applying. |

## Debug

| Setting | Environment variable | Shows at `DEBUG` |
| --- | --- | --- |
| `debug` | `ZZZ_DEBUG=True` | All of the below. |
| `debug_read` | `ZZZ_DEBUG_READ=True` | Each query that is run and how many rows it returned. |
| `debug_plan` | `ZZZ_DEBUG_PLAN=True` | Each planned step, and what was compared and left alone. |
| `debug_apply` | `ZZZ_DEBUG_APPLY=True` | Each statement as it is run. |
