"""Dependencies point one way: channels -> assistant -> services -> domain; storage is SQL only."""

import ast
from pathlib import Path

import pytest

APP = Path(__file__).parent.parent / "app"
# What each layer may import from the app itself.
ALLOWED = {
    "domain": {"app.domain"},
    "storage": set(),
    "services": {"app.domain", "app.services", "app.storage"},
    "assistant": {"app.assistant", "app.services", "app.domain", "app.storage", "app.config"},
}


def imports(path: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
    return modules


@pytest.mark.parametrize("layer", sorted(ALLOWED))
def test_a_layer_imports_only_the_layers_below_it(layer):
    wrong = {
        (path.name, module)
        for path in (APP / layer).rglob("*.py")
        for module in imports(path)
        if module.split(".")[0] == "app" and not any(module == a or module.startswith(f"{a}.") for a in ALLOWED[layer])
    }
    assert wrong == set()


def test_the_rules_and_the_booking_code_know_no_model():
    booking = [APP / "services" / f"{name}.py" for name in ("booking", "trip_rules", "trip_text")]
    for path in [*(APP / "domain").rglob("*.py"), *booking, APP / "storage" / "bookings.py"]:
        assert not any(module.startswith("pydantic_ai") for module in imports(path)), path.name
