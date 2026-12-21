"""Interpret staged file changes and extract semantic signals."""

from __future__ import annotations

import re
from pathlib import Path

from gitmsg.diff import unquote_git_path
from gitmsg.models import (
    AnalysisResult,
    ChangeSignal,
    ChangeStatus,
    FileChange,
    ParsedDiff,
)

_ADDED_FUNCTION = [
    re.compile(r"^\+\s*(?:async\s+)?def\s+([A-Za-z_][\w]*)"),
    re.compile(r"^\+\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_][\w]*)"),
    re.compile(r"^\+\s*(?:pub(?:\([^)]+\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_][\w]*)"),
    re.compile(
        r"^\+\s*(?:public|private|protected|internal)\s+(?:static\s+)?(?:async\s+)?"
        r"(?:[\w.<>,\[\]?]+\s+)+([A-Za-z_][\w]*)\s*\("
    ),
]

_DELETED_FUNCTION = [
    re.compile(pattern.pattern.replace(r"^\+", r"^-")) for pattern in _ADDED_FUNCTION
]

_ADDED_CLASS = re.compile(
    r"^\+\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_][\w]*)"
)
_DELETED_CLASS = re.compile(
    r"^\-\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_][\w]*)"
)
_ADDED_IMPORT = re.compile(r"^\+\s*(?:import\s+|from\s+\S+\s+import\s+|require\()")
_DELETED_IMPORT = re.compile(r"^\-\s*(?:import\s+|from\s+\S+\s+import\s+|require\()")
_ADDED_EXPORT = re.compile(r"^\+\s*export\s+")
_ROUTE = re.compile(
    r"@(?:app|router|api)\.(?:route|get|post|put|patch|delete)|"
    r"\.(?:get|post|put|patch|delete)\(\s*['\"]\/|"
    r"@(?:Get|Post|Put|Patch|Delete|RequestMapping)\(|"
    r"Route::|"
    r"app\.(?:get|post|put|patch|delete)\(",
    re.IGNORECASE,
)
_AUTH = re.compile(
    r"\b(auth|oauth|jwt|session|password|login|logout|permission|csrf)\b",
    re.IGNORECASE,
)
_VALIDATION = re.compile(r"\b(validat|schema|zod|yup|pydantic)\b", re.IGNORECASE)
_ERROR_HANDLING = re.compile(
    r"\b(try:|except |catch\s*\(|throw |raise |finally:)\b",
    re.IGNORECASE,
)

_LOCK_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "pipfile.lock",
    "poetry.lock",
    "cargo.lock",
    "go.sum",
    "composer.lock",
    "gemfile.lock",
}

_DEPENDENCY_FILES = {
    "package.json",
    "requirements.txt",
    "requirements.in",
    "pipfile",
    "pyproject.toml",
    "cargo.toml",
    "go.mod",
    "composer.json",
    "gemfile",
    *_LOCK_FILES,
}

_BUILD_FILES = {
    "makefile",
    "dockerfile",
    "tsconfig.json",
    "webpack.config.js",
    "vite.config.ts",
    "vite.config.js",
    "setup.py",
    "setup.cfg",
    "cmakelists.txt",
}

_MIXED_GROUPS = {
    "source",
    "tests",
    "docs",
    "dependencies",
    "ci",
    "build",
    "schema",
}


_LEADING_IDENTIFIER_VERBS = (
    "add",
    "update",
    "remove",
    "delete",
    "fix",
    "handle",
    "create",
    "rename",
)


def humanize_identifier(name: str) -> str:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    spaced = spaced.replace("_", " ").replace("-", " ")
    return re.sub(r"\s+", " ", spaced).strip().lower()


def _named_change_summary(action: str, name: str) -> str:
    human = humanize_identifier(name)
    first, _, rest = human.partition(" ")
    if first in _LEADING_IDENTIFIER_VERBS and rest:
        return f"{first.capitalize()} {rest}"
    return f"{action} {human}"


def categorize_path(path: str) -> str:
    posix = path.replace("\\", "/").lower()
    name = Path(path).name.lower()
    parts = posix.split("/")

    if ".github/workflows" in posix or name in {
        ".gitlab-ci.yml",
        "jenkinsfile",
        "azure-pipelines.yml",
    }:
        return "ci"
    if name in _DEPENDENCY_FILES:
        return "dependencies"
    if name in _BUILD_FILES or name.endswith(".dockerfile"):
        return "build"
    if posix.endswith(".sql") or any(
        part in {"migrations", "migration", "alembic", "prisma", "schema"}
        for part in parts
    ):
        return "schema"
    if (
        name.startswith("test_")
        or name.endswith(("_test.py", ".test.js", ".test.ts", ".spec.js", ".spec.ts"))
        or any(part in {"test", "tests", "__tests__", "spec"} for part in parts)
    ):
        return "tests"
    if name == "readme.md" or posix.endswith(".md") or "docs" in parts:
        return "docs"
    if (
        name.endswith((".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf"))
        or "config" in parts
    ):
        return "config"
    return "source"


def _iter_content_lines(raw_diff: str) -> list[str]:
    lines: list[str] = []
    for line in raw_diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+") or line.startswith("-"):
            lines.append(line)
    return lines


def _collect_names(lines: list[str], patterns: list[re.Pattern[str]]) -> list[str]:
    names: list[str] = []
    for line in lines:
        for pattern in patterns:
            match = pattern.search(line)
            if match:
                names.append(match.group(1))
                break
    return names


def analyze_file_signals(file: FileChange, raw_diff: str) -> list[ChangeSignal]:
    signals: list[ChangeSignal] = []
    category = categorize_path(file.path)
    signals.append(
        ChangeSignal(kind="category", summary=category, path=file.path, weight=2)
    )
    signals.append(
        ChangeSignal(
            kind="status",
            summary=file.status.value,
            path=file.path,
            weight=1,
        )
    )

    if file.is_binary:
        signals.append(
            ChangeSignal(kind="binary", summary="binary file", path=file.path, weight=1)
        )
        return signals

    if Path(file.path).name.lower() in _LOCK_FILES:
        return signals

    lines = _iter_content_lines(raw_diff)
    added_functions = _collect_names(lines, _ADDED_FUNCTION)
    deleted_functions = _collect_names(lines, _DELETED_FUNCTION)
    modified_set = set(added_functions) & set(deleted_functions)
    seen_modified: set[str] = set()
    for name in added_functions:
        if name in modified_set:
            if name not in seen_modified:
                seen_modified.add(name)
                signals.append(
                    ChangeSignal(
                        kind="modified_function",
                        summary=_named_change_summary("Updated", name),
                        path=file.path,
                        weight=2,
                    )
                )
            continue
        signals.append(
            ChangeSignal(
                kind="added_function",
                summary=_named_change_summary("Added", name),
                path=file.path,
                weight=3,
            )
        )
    for name in deleted_functions:
        if name in modified_set:
            continue
        signals.append(
            ChangeSignal(
                kind="deleted_function",
                summary=_named_change_summary("Deleted", name),
                path=file.path,
                weight=3,
            )
        )

    added_class = next(
        (match for line in lines if (match := _ADDED_CLASS.search(line))),
        None,
    )
    if added_class is not None:
        signals.append(
            ChangeSignal(
                kind="added_class",
                summary=f"Added {humanize_identifier(added_class.group(1))} class",
                path=file.path,
                weight=3,
            )
        )
    if any(_DELETED_CLASS.search(line) for line in lines):
        signals.append(
            ChangeSignal(
                kind="deleted_class", summary="Removed class", path=file.path, weight=2
            )
        )
    if any(_ADDED_IMPORT.search(line) for line in lines):
        signals.append(
            ChangeSignal(kind="import", summary="Updated imports", path=file.path)
        )
    if any(_DELETED_IMPORT.search(line) for line in lines):
        signals.append(
            ChangeSignal(kind="import", summary="Removed imports", path=file.path)
        )
    if any(_ADDED_EXPORT.search(line) for line in lines):
        signals.append(
            ChangeSignal(kind="export", summary="Updated exports", path=file.path)
        )
    if any(_ROUTE.search(line) for line in lines):
        signals.append(
            ChangeSignal(
                kind="route", summary="Updated API routes", path=file.path, weight=3
            )
        )
    if any(_AUTH.search(line) for line in lines) or _AUTH.search(file.path):
        signals.append(
            ChangeSignal(
                kind="auth", summary="Updated authentication", path=file.path, weight=2
            )
        )
    if any(_VALIDATION.search(line) for line in lines):
        signals.append(
            ChangeSignal(
                kind="validation",
                summary="Updated validation",
                path=file.path,
                weight=2,
            )
        )
    if any(_ERROR_HANDLING.search(line) for line in lines):
        signals.append(
            ChangeSignal(
                kind="error_handling",
                summary="Updated error handling",
                path=file.path,
                weight=1,
            )
        )
    return signals


_GENERIC_PARENTS = {
    "src",
    "lib",
    "libs",
    "app",
    "apps",
    "source",
    "code",
    "pkg",
    "packages",
    "components",
    "pages",
    "public",
    "dist",
    "build",
    "assets",
    "resources",
}

_HUNK_CONTEXT = re.compile(
    r"^@@\s+-\d+(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@\s+"
    r"(?:(?:async\s+)?def|function|class|(?:pub(?:\([^)]+\))?\s+)?(?:async\s+)?fn)\s+"
    r"([A-Za-z_][\w]*)"
)

_CATEGORY_PRIORITY = {
    "source": 0,
    "schema": 1,
    "tests": 2,
    "build": 3,
    "ci": 4,
    "dependencies": 5,
    "config": 6,
    "docs": 7,
}

_SHORT_STEM_THRESHOLD = 6


def _descriptive_label(path: str) -> str:
    """Build a human label from a file path, including the parent directory
    when the stem is too short to be meaningful on its own
    (e.g. ``data/deployed.json`` -> ``deployed data``)."""
    posix = path.replace("\\", "/")
    parts = posix.split("/")
    stem = Path(posix).stem.replace("_", " ").replace("-", " ")
    if len(parts) >= 2 and len(stem) <= _SHORT_STEM_THRESHOLD:
        parent = parts[-2].replace("_", " ").replace("-", " ")
        if parent.lower() not in _GENERIC_PARENTS and parent.lower() != stem.lower():
            return f"{stem} {parent}".strip()
    return stem


def _hunk_context_summaries(raw_diff: str) -> list[str]:
    names: list[str] = []
    for line in raw_diff.splitlines():
        match = _HUNK_CONTEXT.match(line)
        if match:
            name = match.group(1)
            if name not in names:
                names.append(name)
    return [_named_change_summary("Updated", name) for name in names]


def _file_summaries(
    file: FileChange,
    signals: list[ChangeSignal],
    raw_diff: str = "",
) -> list[str]:
    named = [
        signal.summary
        for signal in signals
        if signal.kind
        in {
            "added_function",
            "modified_function",
            "deleted_function",
            "added_class",
            "route",
        }
    ]
    if named:
        return named
    if file.status == ChangeStatus.MODIFIED and raw_diff:
        hunk_summaries = _hunk_context_summaries(raw_diff)
        if hunk_summaries:
            return hunk_summaries
    label = _descriptive_label(file.path)
    if file.status == ChangeStatus.ADDED:
        return [f"Added {label}"]
    if file.status == ChangeStatus.DELETED:
        return [f"Removed {label}"]
    if file.status == ChangeStatus.RENAMED:
        return [
            f"Renamed {Path(file.old_path or file.path).name} to {Path(file.path).name}"
        ]
    return [f"Updated {label}"]


def _split_raw_diff_by_file(raw: str) -> dict[str, str]:
    chunks: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    header = re.compile(r'^diff --git (?:"a/.+?"|a/.+?) ("b/.+?"|b/.+?)$')
    for line in raw.splitlines(keepends=True):
        match = header.match(line.rstrip("\n"))
        if match:
            if current is not None:
                chunks[current] = "".join(buffer)
            b_part = match.group(1)
            if b_part.startswith('"b/') and b_part.endswith('"'):
                current = unquote_git_path('"' + b_part[3:])
            else:
                current = b_part[2:]
            buffer = [line]
        elif current is not None:
            buffer.append(line)
    if current is not None:
        chunks[current] = "".join(buffer)
    return chunks


def detect_mixed_changes(categories: tuple[str, ...]) -> tuple[bool, str | None]:
    groups = {category for category in categories if category in _MIXED_GROUPS}
    if "config" in categories and "source" in groups:
        groups.add("config")
    if len(groups) >= 3:
        return True, "Notice: staged changes appear to contain multiple concerns."
    return False, None


def analyze(parsed: ParsedDiff) -> AnalysisResult:
    """Derive categories, signals, and summaries from a parsed staged diff."""
    per_file_raw = _split_raw_diff_by_file(parsed.raw)
    all_signals: list[ChangeSignal] = []
    summaries: list[str] = []
    categories: list[str] = []

    prioritized_files = sorted(
        parsed.files,
        key=lambda f: _CATEGORY_PRIORITY.get(categorize_path(f.path), 99),
    )
    for file in prioritized_files:
        raw = per_file_raw.get(file.path, "")
        file_signals = analyze_file_signals(file, raw)
        all_signals.extend(file_signals)
        categories.append(categorize_path(file.path))
        summaries.extend(_file_summaries(file, file_signals, raw))

    unique_summaries = tuple(dict.fromkeys(summaries))
    unique_categories = tuple(dict.fromkeys(categories))
    mixed, notice = detect_mixed_changes(unique_categories)
    return AnalysisResult(
        parsed=parsed,
        signals=tuple(all_signals),
        summaries=unique_summaries[:8],
        categories=unique_categories,
        mixed=mixed,
        mixed_notice=notice,
    )
