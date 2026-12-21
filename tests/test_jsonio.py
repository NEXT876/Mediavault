"""Tests for the crash-safe JSON writer."""

import json
import os

import pytest

from mediavault import jsonio


def _locked(times):
    real = os.replace
    calls = []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= times:
            raise PermissionError(5, "Zugriff verweigert")
        real(src, dst)

    return replace, calls


def test_a_briefly_locked_target_is_replaced_once_free(tmp_path, monkeypatch):
    path = tmp_path / "phone.json"
    path.write_text("{}", encoding="utf-8")
    replace, calls = _locked(2)  # e.g. the MEGA app uploading the old file
    monkeypatch.setattr(jsonio.os, "replace", replace)
    monkeypatch.setattr(jsonio.time, "sleep", lambda s: None)

    jsonio.write_json_atomic(str(path), {"a": 1})

    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert len(calls) == 3


def test_a_target_that_stays_locked_raises(tmp_path, monkeypatch):
    path = tmp_path / "phone.json"
    replace, _ = _locked(99)
    monkeypatch.setattr(jsonio.os, "replace", replace)
    monkeypatch.setattr(jsonio.time, "sleep", lambda s: None)

    with pytest.raises(PermissionError):
        jsonio.write_json_atomic(str(path), {"a": 1})


def test_file_names_that_are_no_valid_utf8_survive_a_round_trip(tmp_path):
    name = b"caf\xe9.jpg".decode("utf-8", "surrogateescape")
    path = tmp_path / "data.json"

    jsonio.write_json_atomic(str(path), {"path": name, "ü": "ä"})

    assert json.loads(path.read_text(encoding="utf-8")) == {"path": name, "ü": "ä"}
