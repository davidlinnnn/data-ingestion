"""release-units/<unit>/.env.example (#568): each file declares exactly the environment variables
its unit's code reads, so a variable added to or dropped from the code fails here, naming it.

What the code reads is enumerated from the syntax tree of the unit's packages (`packages` in
release-units/ownership.toml): every `os.environ.get(KEY, ...)`, `os.environ[KEY]` and
`KEY in os.environ`. KEY is a string literal; a name the enclosing function or the module binds to
a literal, a tuple of them or a comprehension over one; a constant imported from another module
(kp_canonicalization.settings.ENV); or an f-string whose one placeholder is `service.upper()`, which
is filled with each of the module's SERVICES (`KP_{service.upper()}_API_KEY`). Any other use of
os.environ (passed whole, copied, aliased), any `getenv`, `os` imported under another name and a
KEY of another shape (a function's parameter among them) fails the test naming its file and line.

What this source misses: variables a library reads on its own (boto3's other AWS_*, libpq's PG*,
the Temporal SDK's, huggingface's HF_HUB_OFFLINE that the worker image sets), which are not the
platform's settings and stay out of the files (#568); reads in code outside the packages
(scripts/, tools/, tests/); and a read that does not go through `os.environ` at all
(`os.environb`, `os.path.expandvars`, `getattr(os, ...)`, a pydantic `BaseSettings`), none of which
the packages use today.

Not used: the chart's rendered `env` and `envFrom` keys. They name a variable only libpq reads
(PGOPTIONS), lack the ones the example values leave unset or the chart never sets
(KP_MAX_FILE_SIZE, KP_PAUSE_BACKLOG, KP_PROJECTION_RESET, KP_<SERVICE>_MODEL,
KP_CANONICALIZATION_SETTINGS, DOCLING_ARTIFACTS_PATH) and the commands it does not run (adopt,
start-request), and need helm, which a developer's machine may lack.

A file declares a variable with a line `NAME=value` (required: set it) or `# NAME=value` (optional:
left commented out, because `docker run --env-file` passes `NAME=` as an empty value, not unset).
"""

import ast
import importlib
import re
import tomllib
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
UNITS = tomllib.loads((REPO / "release-units/ownership.toml").read_text())["units"]
DECLARED = re.compile(r"(?:# )?([A-Z][A-Z0-9_]*)=")


class Unresolved(Exception):
    pass


def declared(path: Path) -> list[str]:
    return [m[1] for line in path.read_text().splitlines() if (m := DECLARED.match(line))]


def is_environ(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    )


def bound(name: str, scope: ast.AST) -> list[ast.expr]:
    """What `name` is bound to in scope: an assigned value, or a comprehension's iterable."""
    found: list[ast.expr] = []
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and [getattr(t, "id", None) for t in node.targets] == [
            name
        ]:
            found.append(node.value)
        if isinstance(node, ast.comprehension) and getattr(node.target, "id", 0) == name:
            found.append(node.iter)
    return found


def keys(node: ast.expr, function: ast.AST | None, module: ast.Module) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Tuple):
        return set().union(*(keys(e, function, module) for e in node.elts))
    if isinstance(node, ast.JoinedStr):
        holes = [v for v in node.values if isinstance(v, ast.FormattedValue)]
        hole = holes[0].value if len(holes) == 1 else None
        # service: the one name SERVICES is looped under
        if hole is not None and ast.unparse(hole) == "service.upper()":
            parts = [str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values]
            template = "".join(parts)
            services = keys(ast.Name("SERVICES"), None, module)
            return {template.format(s.upper()) for s in services}
    if isinstance(node, ast.Name):
        if function and node.id in {a.arg for a in ast.walk(function) if isinstance(a, ast.arg)}:
            raise Unresolved  # a parameter: its value comes from the caller, not from this file
        values = bound(node.id, function) if function else []
        values = values or [
            v for s in module.body if isinstance(s, ast.Assign) for v in bound(node.id, s)
        ]
        if values:
            return set().union(*(keys(v, function, module) for v in values))
        for s in module.body:
            if isinstance(s, ast.ImportFrom) and s.module:
                for alias in s.names:
                    if (alias.asname or alias.name) == node.id:
                        value = getattr(importlib.import_module(s.module), alias.name)
                        if isinstance(value, str):
                            return {value}
    raise Unresolved


def reads(source: str) -> tuple[set[str], list[str]]:
    """The variable names `source` reads, and `line N: ...` for each use it cannot resolve."""
    module = ast.parse(source)
    parents = {child: node for node in ast.walk(module) for child in ast.iter_child_nodes(node)}
    names: set[str] = set()
    errors: list[tuple[int, str]] = []
    for node in ast.walk(module):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "os"
            and {a.name for a in node.names} & {"environ", "environb", "getenv", "*"}
            or isinstance(node, ast.Import)
            and any(a.name == "os" and a.asname for a in node.names)
        ):
            errors.append((node.lineno, "os under another name; read os.environ"))
        if not isinstance(node, ast.Attribute):
            continue
        if node.attr == "getenv":
            errors.append((node.lineno, "getenv; read os.environ"))
        if not is_environ(node):
            continue
        parent = parents[node]
        key = None
        if isinstance(parent, ast.Subscript):
            key = parent.slice
        elif isinstance(parent, ast.Compare) and isinstance(parent.ops[0], (ast.In, ast.NotIn)):
            key = parent.left
        elif isinstance(parent, ast.Attribute) and parent.attr == "get":
            call = parents[parent]
            key = call.args[0] if isinstance(call, ast.Call) and call.args else None
        function = parent
        while function in parents and not isinstance(
            function, (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            function = parents[function]
        try:
            if key is None:
                raise Unresolved
            names |= keys(key, function if function is not module else None, module)
        except Unresolved:
            errors.append((node.lineno, ast.unparse(parent)))
    return names, [f"line {line}: {text}" for line, text in sorted(errors)]


def read_by(unit: str) -> set[str]:
    names: set[str] = set()
    errors: list[str] = []
    for package in UNITS[unit]["packages"]:
        for path in sorted((REPO / "src" / package).rglob("*.py")):
            found, unresolved = reads(path.read_text())
            names |= found
            errors += [f"{path.relative_to(REPO)} {e}" for e in unresolved]
    assert errors == [], "environment reads this test cannot enumerate"
    return names


@pytest.mark.parametrize("unit", sorted(UNITS))
def test_the_env_example_declares_exactly_what_the_code_reads(unit):
    path = Path("release-units", unit, ".env.example")
    assert (REPO / path).is_file(), f"{path} is missing"
    names = declared(REPO / path)
    code = read_by(unit)

    assert [n for n, count in Counter(names).items() if count > 1] == [], f"twice in {path}"
    assert sorted(code - set(names)) == [], f"read by the code, missing from {path}"
    assert sorted(set(names) - code) == [], f"in {path}, read by no code of {unit}"


def test_a_read_the_enumeration_cannot_resolve_is_named_by_line():
    source = (
        "import os\n"
        "SERVICES = ('vlm', 'd3')\n"
        "def f(service, name):\n"
        "    os.environ.get(f'KP_{service.upper()}_API_KEY')\n"
        "    os.getenv('A')\n"
        "    os.environ.get(name)\n"
        "    env = os.environ\n"
        "    from os import environ\n"
        "    from os import PathLike\n"
        "    import os as o\n"
        "    os.environ.get(f'KP_{name.upper()}_X')\n"
        "NAME = 'KP_A'\n"
        "def g(NAME):\n"
        "    os.environ[NAME]\n"
        "def h():\n"
        "    os.environ[NAME]\n"
        "    for k in ['KP_B']:\n"
        "        os.environ[k]\n"
    )

    names, errors = reads(source)

    assert names == {"KP_VLM_API_KEY", "KP_D3_API_KEY", "KP_A"}
    lines = [5, 6, 7, 8, 10, 11, 14, 18]  # not 9: PathLike is not a way to read the environment
    assert [e.split(":")[0] for e in errors] == [f"line {n}" for n in lines]
