from __future__ import annotations
from plenv import env_var, env_var_path


def text_or_file(name: str, default: str) -> str:
    """The variable, or the text of the file that the variable ending in _FILE names,
    which is how a secret is usually mounted. A file that cannot be read is an error,
    and never the default."""
    text = env_var(name, should_print_unset=False)
    file = env_var_path(f"{name}_FILE", should_print_unset=False)
    if file is None:
        return text or default
    if text is not None:
        raise ValueError(f"set {name} or {name}_FILE, not both")
    return file.read_text().strip()
