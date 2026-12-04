"""danu.core.profile must import without GDAL.

The CI comment claimed this before it was true. Both test modules imported
danu.checks.rivers and danu.water.constraints, which import osgeo at module
level, so every run of the tests job failed with ModuleNotFoundError and the
badge was red from the first push - unnoticed, because the tests passed on a
laptop that has GDAL.

The property is worth having: it is what lets the suite run on Windows, where
GDAL is not reasonably installable from PyPI, and it keeps the functions which
decide what a contour means separable from the ones which read rasters. So it
is asserted rather than asserted-in-a-comment.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def imports_without_gdal(module: str) -> None:
    """``module`` imported by a Python of its own in which osgeo cannot be.
    In this process it took deleting danu.surface from sys.modules, and a
    re-import rebinds the attribute on the package, which monkeypatch does
    not put back: danu.surface stayed the stray copy, with no shade, and a
    UI test later in the same run failed on it."""
    code = f"import sys; sys.modules['osgeo'] = None; import {module}"  # None: ModuleNotFoundError
    env = {**os.environ, 'PYTHONPATH': str(ROOT)}
    done = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]


def test_profile_imports_without_gdal():
    imports_without_gdal('danu.core.profile')
    imports_without_gdal('danu.core.square')
    # the data drop's (#190): the service asks them on every upload
    imports_without_gdal('danu.core.territory')
    imports_without_gdal('danu.core.zones')
    # the Terrarium tile maths (#397); GDAL only where tiles are read and written
    imports_without_gdal('danu.surface.terrarium')
    imports_without_gdal('danu.wms.app')
    if sys.platform != 'win32':          # the server's, and it locks with fcntl
        imports_without_gdal('danu.drop.app')


def test_the_1_arcsecond_view_imports_without_gdal():
    """The editor's driver for it is imported by the window, and the ui job
    has no GDAL: with drawn_mask and sea_mask imported at the top of
    danu.surface.fine, every ui test failed to collect."""
    imports_without_gdal('danu.surface.fine')


def test_the_check_is_a_check():
    """A module that does need GDAL fails it."""
    import pytest
    with pytest.raises(AssertionError, match='osgeo'):
        imports_without_gdal('danu.surface.build')


def test_the_pure_modules_import_no_raster_ui_or_network_library():
    """Checked on the import statements, not the prose: a docstring is allowed
    to say why pyosmium is not used here, and a test that forbids the word
    forbids the explanation."""
    import ast
    import pathlib
    banned = ('osgeo', 'osmium', 'PySide6', 'PyQt6', 'urllib', 'requests', 'numpy')
    for name in ('profile', 'square'):
        src = pathlib.Path(__file__).parents[1] / 'danu' / 'core' / f'{name}.py'
        tree = ast.parse(src.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            else:
                continue
            for n in names:
                # profile is arithmetic over arrays and is allowed numpy;
                # square is not, so the model stays importable anywhere
                assert n.split('.')[0] not in banned or (name == 'profile' and n == 'numpy'), \
                    f'danu.core.{name} imports {n}'


def test_the_linter_is_configured_and_runs_here():
    """Ruff's config lives in pyproject and the CI job runs `ruff check .`, so
    a developer and the runner have to be asking the same question.

    Forty-five unused imports had accumulated across nineteen files with
    nothing watching, five of them in the commit that noticed. This is what
    makes the config the contract rather than a habit.
    """
    import re
    import tomllib
    from pathlib import Path

    root = Path(__file__).parents[1]
    conf = tomllib.loads((root / 'pyproject.toml').read_text())
    rules = conf['tool']['ruff']['lint']['select']
    assert 'F' in rules, 'pyflakes is the reason the linter is here'
    assert 'E402' in rules, (
        'E402 is what makes the two live `# noqa: E402` comments mean something '
        '- the imports that follow an assigned importorskip')
    assert 'I' in rules, 'import sorting is enforced, not a habit'
    assert 'B' in rules, (
        'B is the rule that found defects rather than untidiness - a zip with '
        'no strict= stops at the shorter argument and says nothing')
    bugbear = conf['tool']['ruff']['lint'].get('flake8-bugbear', {})
    assert bugbear.get('extend-immutable-calls'), (
        'SquareName is a frozen dataclass; without this B008 flags it as a '
        'shared mutable default, which it cannot be')
    assert 'RUF100' in rules, (
        'RUF100 is what keeps the `# noqa` comments honest; without it they '
        'accumulate against rules nothing runs, as ninety of them had')
    assert 'ruff>=0.16' in conf['project']['optional-dependencies']['dev']

    # Under [tool.ruff], not [tool.ruff.lint]: it is isort's wrap width and
    # nothing else measures against it. At ruff's default of 88 the sort
    # explodes the long Qt imports into one name per line, which is why it is
    # set at all - so what this pins is that it is set, and above the default.
    assert conf['tool']['ruff']['line-length'] > 88, (
        'at 88 the import sort rewrites the Qt imports one name per line')

    # Every rule a surviving noqa comment names has to be one ruff is running.
    # This is the property RUF100 enforces from the other side: it deletes a
    # directive whose rule is off, so a directive that is still here and names
    # a rule not in `select` would mean the two had drifted apart. Ninety
    # E402 comments and one BLE001 went this way; what is left says something.
    noqa = re.compile(r'#\s*noqa:\s*([A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)')
    found = set()
    for py in sorted(root.glob('**/*.py')):
        if '.venv' in py.parts or 'build' in py.parts:
            continue
        for line in py.read_text().splitlines():
            for m in noqa.finditer(line):
                found.update(c.strip() for c in m.group(1).split(','))
    assert found, 'no `# noqa` comments found at all - the scan is broken'
    ignored = {c for codes in conf['tool']['ruff']['lint'].get(
        'per-file-ignores', {}).values() for c in codes}
    for code in sorted(found):
        assert any(code.startswith(r) for r in rules) or code in ignored, \
            f'`# noqa: {code}` names a rule ruff is not running'

    workflow = (root / '.github' / 'workflows' / 'ci.yml').read_text()
    assert 'ruff check .' in workflow, 'the CI job does not run the linter'
    assert '  lint:' in workflow
