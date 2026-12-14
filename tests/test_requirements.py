"""What Cloud Run installs is what the tests ran (Controller's fleet warning, 2026-12-14).

Cloud Run's build installs requirements.txt fresh on each deploy, so an open-ended spec takes a
package's newest release, which no test here ever saw. manifold3d 4.0.0 (2026-12-09) dropped
FillRule and broke Gear's and Sprocket's deploys on the night of 2026-12-13. Pulley calls no
FillRule (trimesh's booleans use Manifold and Mesh), but every test here runs manifold3d 3.x, so
4.x stays out until a test has run it."""
import re
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _spec(name):
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if re.match(rf"{re.escape(name)}\b", line, re.I):
            return line
    raise AssertionError(f"{name} is not in requirements.txt")


def test_manifold3d_stays_below_4():
    spec = _spec("manifold3d")
    upper = re.search(r"<\s*(\d+)", spec)
    assert upper and int(upper.group(1)) <= 4, f"{spec!r} lets Cloud Run's build take manifold3d 4"


def test_the_tested_manifold3d_is_inside_the_spec():
    """The venv the tests ran on is a version the spec allows, so the cap is not below it."""
    major = int(version("manifold3d").split(".")[0])
    upper = int(re.search(r"<\s*(\d+)", _spec("manifold3d")).group(1))
    assert major < upper
    from manifold3d import Manifold, Mesh   # what trimesh's booleans use
    assert Manifold and Mesh
