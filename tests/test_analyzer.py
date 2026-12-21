from __future__ import annotations

from gitmsg.analyzer import analyze, categorize_path, humanize_identifier
from gitmsg.diff import parse_staged_metadata
from gitmsg.models import ChangeStatus, DiffStats, FileChange, ParsedDiff


def _parsed(files: list[FileChange], raw: str) -> ParsedDiff:
    return ParsedDiff(
        files=tuple(files),
        stats=DiffStats(files_changed=len(files), insertions=1, deletions=0),
        raw=raw,
    )


def test_humanize_identifier() -> None:
    assert humanize_identifier("add_project_filtering") == "add project filtering"
    assert humanize_identifier("addProjectFiltering") == "add project filtering"


def test_categorize_paths() -> None:
    assert categorize_path("tests/test_users.py") == "tests"
    assert categorize_path("README.md") == "docs"
    assert categorize_path(".github/workflows/ci.yml") == "ci"
    assert categorize_path("package.json") == "dependencies"
    assert categorize_path("alembic/versions/0001_init.py") == "schema"
    assert categorize_path("src/projects.py") == "source"


def test_analyze_added_python_function() -> None:
    raw = """\
diff --git a/src/projects.py b/src/projects.py
index 111..222 100644
--- a/src/projects.py
+++ b/src/projects.py
@@ -1,0 +1,3 @@
+def add_project_filtering():
+    return True
+
"""
    parsed = _parsed(
        [
            FileChange(
                path="src/projects.py",
                status=ChangeStatus.MODIFIED,
                insertions=3,
                extension=".py",
                language="Python",
            )
        ],
        raw,
    )
    result = analyze(parsed)
    assert "Add project filtering" in result.summaries
    assert "source" in result.categories
    assert any(signal.kind == "added_function" for signal in result.signals)


def test_analyze_test_and_docs_files() -> None:
    parsed = parse_staged_metadata(
        "A\ttests/test_users.py\nM\tREADME.md\n",
        "10\t0\ttests/test_users.py\n2\t1\tREADME.md\n",
        raw="",
    )
    result = analyze(parsed)
    assert result.categories == ("tests", "docs")
    assert result.mixed is False


def test_analyze_detects_routes() -> None:
    raw = """\
diff --git a/api.py b/api.py
--- a/api.py
+++ b/api.py
@@ -1,0 +1,2 @@
+@app.get("/users")
+def users():
"""
    parsed = _parsed(
        [
            FileChange(
                path="api.py",
                status=ChangeStatus.MODIFIED,
                insertions=2,
                extension=".py",
                language="Python",
            )
        ],
        raw,
    )
    result = analyze(parsed)
    assert any(signal.kind == "route" for signal in result.signals)


def test_analyze_detects_mixed_changes() -> None:
    parsed = parse_staged_metadata(
        "M\tsrc/auth.py\nM\tREADME.md\nM\tpackage.json\n",
        "4\t1\tsrc/auth.py\n2\t0\tREADME.md\n3\t1\tpackage.json\n",
        raw="",
    )
    result = analyze(parsed)
    assert result.mixed is True
    assert result.mixed_notice is not None
    assert "multiple concerns" in result.mixed_notice


def test_analyze_dependencies_and_ci() -> None:
    parsed = parse_staged_metadata(
        "M\tpyproject.toml\nA\t.github/workflows/test.yml\n",
        "2\t0\tpyproject.toml\n20\t0\t.github/workflows/test.yml\n",
        raw="",
    )
    result = analyze(parsed)
    assert "dependencies" in result.categories
    assert "ci" in result.categories


def test_analyze_modified_function_signature() -> None:
    raw = """\
diff --git a/src/billing.py b/src/billing.py
--- a/src/billing.py
+++ b/src/billing.py
@@ -1,2 +1,2 @@
-def calculate_total(amount):
+def calculate_total(amount, tax=0.0):
     return amount
"""
    parsed = _parsed(
        [
            FileChange(
                path="src/billing.py",
                status=ChangeStatus.MODIFIED,
                insertions=1,
                deletions=1,
                extension=".py",
                language="Python",
            )
        ],
        raw,
    )
    result = analyze(parsed)
    kinds = {s.kind for s in result.signals}
    assert "modified_function" in kinds
    assert "added_function" not in kinds
    assert "deleted_function" not in kinds
    assert "Updated calculate total" in result.summaries


def test_analyze_hunk_context_summary() -> None:
    raw = """\
diff --git a/src/ui.py b/src/ui.py
--- a/src/ui.py
+++ b/src/ui.py
@@ -10,3 +10,4 @@ def render_card():
     title = "card"
+    subtitle = "details"
"""
    parsed = _parsed(
        [
            FileChange(
                path="src/ui.py",
                status=ChangeStatus.MODIFIED,
                insertions=1,
                extension=".py",
                language="Python",
            )
        ],
        raw,
    )
    result = analyze(parsed)
    assert result.summaries == ("Updated render card",)


def test_analyze_missing_chunk_does_not_leak_other_file_diff() -> None:
    raw = """\
diff --git a/src/auth.py b/src/auth.py
--- a/src/auth.py
+++ b/src/auth.py
@@ -1,0 +1,2 @@
+def verify_token():
+    return True
"""
    parsed = _parsed(
        [
            FileChange(
                path="src/auth.py",
                status=ChangeStatus.MODIFIED,
                insertions=2,
                extension=".py",
                language="Python",
            ),
            FileChange(
                path="src/empty.py",
                status=ChangeStatus.ADDED,
                insertions=0,
                extension=".py",
                language="Python",
            ),
        ],
        raw,
    )
    result = analyze(parsed)
    empty_signals = [s for s in result.signals if s.path == "src/empty.py"]
    assert all(s.kind != "added_function" for s in empty_signals)


def test_analyze_skips_lockfile_content_scanning() -> None:
    raw = """\
diff --git a/package-lock.json b/package-lock.json
--- a/package-lock.json
+++ b/package-lock.json
@@ -1,0 +1,2 @@
+"auth-helper": "1.0.0",
+"try: catch": "1.0.0"
"""
    parsed = _parsed(
        [
            FileChange(
                path="package-lock.json",
                status=ChangeStatus.MODIFIED,
                insertions=2,
                extension=".json",
                language="JSON",
            )
        ],
        raw,
    )
    result = analyze(parsed)
    kinds = {s.kind for s in result.signals}
    assert "auth" not in kinds
    assert "error_handling" not in kinds
