---
name: import-block
description: In this project the imports at the top of a Python file are one solid block with no blank lines between them. Use whenever writing or editing imports in a Python file here, including when adding a new file.
---

# Imports are one block, no blank lines

Write all imports at the top of a Python file as a single block, with no empty lines
between them. Erik finds this easier to read than the usual grouped layout.

```python
from __future__ import annotations
from dataclasses import dataclass
from typing import LiteralString
from psycopg import sql
from schema import Schema
from validation import require_unique_names
```

Not this:

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import LiteralString

from psycopg import sql

from schema import Schema
from validation import require_unique_names
```

- Keep the usual order inside the block: `from __future__`, then standard library, then
  third-party packages, then this project's modules.
- One import statement per line, as before.
- The two blank lines between the import block and the first class or function stay.

## Ruff

`ruff format` leaves this layout alone, and ruff's default lint rules do not check import
grouping, so the block passes as it is.

Ruff's import-sorting rule (`I`) would put the blank lines back. Do not enable it without
also setting this, which tells it to treat all imports as one section:

```toml
[tool.ruff.lint.isort]
no-sections = true
```

With that setting ruff orders the whole block alphabetically by module; accept the order
it produces.
