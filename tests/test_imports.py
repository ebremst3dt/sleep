"""The API and the site are two programs. They only share what is in shared/."""

from __future__ import annotations
import ast
from pathlib import Path
import pytest

ROOT = Path(__file__).parents[1]


def _imported(file: Path) -> set[str]:
    """The first part of every module that the file imports, such as "shared"."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
    return {module.split(".")[0] for module in modules}


@pytest.mark.parametrize(
    ("folder", "refused"),
    [
        ("api", {"gui"}),
        ("gui/server", {"api"}),
        ("shared", {"api", "gui"}),
    ],
)
def test_the_programs_only_share_what_is_in_shared(
    folder: str, refused: set[str]
) -> None:
    files = list((ROOT / folder).rglob("*.py"))
    assert files
    wrong = {
        str(file.relative_to(ROOT)): sorted(found)
        for file in files
        if (found := _imported(file=file) & refused)
    }
    assert wrong == {}
