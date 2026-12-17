---
name: named-arguments
description: In this project every argument in a call to the project's own functions, methods and classes is passed by name, such as ParseNotationResult(clusters=..., problems=...), never by position. Use whenever writing or editing a call in Python here, and when reviewing code.
---

# Arguments are passed by name

Erik asked for this on 2026-12-16: "I always wanna type out names of the parameters".
A reader must see what each value is without looking up the function or the class.

```python
return ParseNotationResult(
    clusters=tuple(self.clusters), problems=tuple(self.problems)
)
```

Not this:

```python
return ParseNotationResult(tuple(self.clusters), tuple(self.problems))
```

- It is for every call to a function, method or class of this project, also one with a
  single argument, and in the tests too.
- Never unpack a tuple to fit arguments on fewer lines: `find(*(a, b, c), d)`. Let
  `ruff format` put one on each line.
- If a name reads badly in the calls, rename the parameter.

## When it does not apply

- Calls to the standard library and to other packages, where the usual way to write
  them stays: `tuple(found)`, `replace(role, comment=None)`, `sql.SQL("...")`.
- Parameters that cannot have a name in the call: `*args`, those before a `/`, and
  functions that are only known as a `Callable`. That is also why an exception, such as
  `ChangeError("...")`, and a `NewType`, such as `RoleName("...")`, have none.
