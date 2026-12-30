"""Tests for the Ghidra JSON exports backend."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from re_agent.backend.exports import GhidraExportsBackend
from re_agent.utils.text import count_asm_calls


def _export(tmp_path: Path, assembly: list[str]) -> GhidraExportsBackend:
    (tmp_path / "00401000.json").write_text(
        json.dumps({"address": "00401000", "name": "FUN_00401000", "assembly": assembly}), encoding="utf-8"
    )
    return GhidraExportsBackend(str(tmp_path))


@pytest.mark.parametrize(
    "line",
    [
        "00401000  CALL 0x00401200",
        "00401000 CALL FUN_00401200",
        "00401000 call dword ptr [EAX + 0x8]",
        "00010000  bl 0x00010400",
        "00010000 BL\tFUN_00010400",
        "00010000 blr x8",
        "00010000 BLR,N r19,r2",
    ],
)
def test_call_instructions_are_counted(line: str) -> None:
    assert count_asm_calls([line]) == 1


@pytest.mark.parametrize(
    "line",
    [
        "00401000  MOV BL,0x1",
        "00401002 TEST BL,BL",
        "00401004 MOV AL,BL",
        "00401006 MOV byte ptr [ESI + 0x4],BL",
        "00401009 INC BL",
        "0040100b CMP BL, 0x7f",
        "0040100e MOV AL,BL ; keep the low byte",
    ],
)
def test_bl_register_operands_are_not_calls(line: str) -> None:
    assert count_asm_calls([line]) == 0


@pytest.mark.parametrize(
    "line",
    [
        "00010000  blr",
        "00401010 MOV EAX,dword ptr [callback]",
        "00401016 MOV EAX,dword ptr [vtbl]",
        "0040101c SYSCALL",
        "0040101e BLSR EAX,ECX",
    ],
)
def test_returns_and_lookalike_names_are_not_calls(line: str) -> None:
    assert count_asm_calls([line]) == 0


def test_export_call_count_ignores_x86_byte_register(tmp_path: Path) -> None:
    backend = _export(
        tmp_path,
        [
            "00401000  PUSH EBX",
            "00401001  MOV BL,byte ptr [ECX + 0x10]",
            "00401004  TEST BL,BL",
            "00401006  JZ 0x00401013",
            "00401008  CALL 0x00401200",
            "0040100d  MOV byte ptr [ECX + 0x11],BL",
            "00401010  CALL dword ptr [EAX + 0x8]",
            "00401013  POP EBX",
            "00401014  RET",
        ],
    )

    asm = backend.get_asm("0x401000")

    assert asm is not None
    assert asm.instruction_count == 9
    assert asm.call_count == 2
