"""Tests for cumulative class validation in an isolated project copy."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from re_agent.backend.stub import StubBackend
from re_agent.config.schema import ReAgentConfig, ValidationConfig
from re_agent.orchestrator.class_runner import _project_root_pattern, _remap_project_paths, reverse_class
from tests.test_agents.test_loop import MockLLM


def test_scratch_copy_remaps_compilation_database(tmp_path: Path) -> None:
    project = (tmp_path / "app").resolve()
    sibling = (tmp_path / "app-tools").resolve()
    source = project / "src" / "c.cpp"
    source.parent.mkdir(parents=True)
    source.write_text("int f() { return 0; }\n", encoding="utf-8")
    database = project / "compile_commands.json"
    entries = [
        {
            "directory": str(project),
            "file": str(source),
            "arguments": [
                "clang++",
                f"-I{sibling / 'include'}",
                f"-I{project / 'include'}",
                f"-ffile-prefix-map={project}=.",
                "-c",
                str(source),
            ],
        },
        {
            "directory": project.as_posix(),
            "file": "src/c.cpp",
            "command": (
                f"clang++ -I{(sibling / 'include').as_posix()} -I {project.as_posix()} -c {source.as_posix()}"
            ),
        },
    ]
    database.write_text(json.dumps(entries), encoding="utf-8")
    config = ReAgentConfig()
    config.project_profile.source_root = str(project / "src")
    config.project_profile.compilation_database = str(database)
    config.output.report_dir = str(tmp_path / "reports")
    config.output.log_dir = str(tmp_path / "logs")
    config.output.session_file = str(tmp_path / "session.json")
    # Spelled with a ".." so the root has to be resolved before it is matched.
    config.validation = ValidationConfig(copy_project=True, project_root=str(project / "src" / ".."))
    seen: dict[str, Any] = {}

    def inspect(class_name: str, isolated: ReAgentConfig, *args: object) -> list[object]:
        seen["scratch"] = Path(isolated.validation.project_root)
        seen["entries"] = json.loads(
            Path(str(isolated.project_profile.compilation_database)).read_text(encoding="utf-8")
        )
        seen["sources"] = [(Path(entry["directory"]) / entry["file"]).is_file() for entry in seen["entries"]]
        return []

    with patch("re_agent.orchestrator.class_runner._reverse_class", side_effect=inspect):
        assert reverse_class("C", config, StubBackend(), MockLLM([])) == []

    scratch = seen["scratch"]
    assert scratch.resolve() != project
    # Every project path now points into the copy. A sibling directory whose
    # name merely starts with the project's name is left alone.
    assert seen["entries"] == [
        {
            "directory": str(scratch),
            "file": str(scratch / "src" / "c.cpp"),
            "arguments": [
                "clang++",
                f"-I{sibling / 'include'}",
                f"-I{scratch / 'include'}",
                f"-ffile-prefix-map={scratch}=.",
                "-c",
                str(scratch / "src" / "c.cpp"),
            ],
        },
        {
            "directory": scratch.as_posix(),
            "file": "src/c.cpp",
            "command": (
                f"clang++ -I{(sibling / 'include').as_posix()} -I {scratch.as_posix()}"
                f" -c {(scratch / 'src' / 'c.cpp').as_posix()}"
            ),
        },
    ]
    assert seen["sources"] == [True, True]
    assert json.loads(database.read_text(encoding="utf-8")) == entries


@pytest.mark.parametrize(
    "tail",
    ["", "/include", "=.", ";/opt/include", ":/opt/lib", ",--as-needed", '"', "'", ")", " -c x.cpp"],
)
def test_remap_rewrites_the_root_before_a_delimiter(tmp_path: Path, tail: str) -> None:
    project, scratch = tmp_path / "app", tmp_path / "scratch"

    remapped = _remap_project_paths(f"{project.as_posix()}{tail}", _project_root_pattern(project), scratch)

    assert remapped == f"{scratch.as_posix()}{tail}"


@pytest.mark.parametrize("tail", ["-tools", "2", "_old", ".bak", "+x", "~", "@2", "#1", "\u00e9"])
def test_remap_leaves_longer_names_alone(tmp_path: Path, tail: str) -> None:
    project, scratch = tmp_path / "app", tmp_path / "scratch"
    other = f"{project.as_posix()}{tail}/include"

    assert _remap_project_paths(other, _project_root_pattern(project), scratch) == other


def test_remap_matches_the_root_literally(tmp_path: Path) -> None:
    project, scratch = tmp_path / "c++ (x86) a\u00f1o", tmp_path / "scratch"

    remapped = _remap_project_paths(
        {"file": f"{project.as_posix()}/a.cpp", "line": 3}, _project_root_pattern(project), scratch
    )

    assert remapped == {"file": f"{scratch.as_posix()}/a.cpp", "line": 3}


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths are case-sensitive")
def test_remap_respects_letter_case_on_posix(tmp_path: Path) -> None:
    project, scratch = tmp_path / "app", tmp_path / "scratch"
    other = str(tmp_path / "APP" / "a.cpp")

    assert _remap_project_paths([other], _project_root_pattern(project), scratch) == [other]


@pytest.mark.skipif(os.name != "nt", reason="only Windows paths ignore letter case and mix separators")
def test_remap_accepts_windows_spellings(tmp_path: Path) -> None:
    project = tmp_path.resolve()
    scratch = project.parent / "scratch"
    respelled = str(project)[0].swapcase() + str(project)[1:]
    # A forward-slash path keeps forward slashes even next to an unrelated backslash.
    mixed = f"-I{project.as_posix()}/include -DNOTE=a\\b"

    remapped = _remap_project_paths([respelled + "\\a.cpp", mixed], _project_root_pattern(project), scratch)

    assert remapped == [str(scratch / "a.cpp"), f"-I{scratch.as_posix()}/include -DNOTE=a\\b"]
