from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from chronos.cli import app
from chronos.collectors import env_collector
from chronos.collectors.env_collector import collect_lockfiles
from chronos.security import files
from chronos.storage.db import connect


def test_snapshot_cli_persists_binary_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    contents = b"package\r\nversion\x1a\x00\xff"
    (repo / "uv.lock").write_bytes(contents)
    database = tmp_path / "chronos.db"
    monkeypatch.setenv("CHRONOS_DB_PATH", str(database))
    monkeypatch.setattr(env_collector.shutil, "which", lambda _: None)
    monkeypatch.setattr(env_collector.importlib.metadata, "distributions", lambda: [])
    monkeypatch.setattr(env_collector.psutil, "net_connections", lambda **_: [])
    result = CliRunner().invoke(app, ["snapshot", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert "Created snapshot" in result.output
    with connect(database) as db:
        row = db.execute("SELECT env_fingerprint_json FROM snapshots").fetchone()
    assert (
        json.loads(row[0])["lockfiles"]["uv.lock"]
        == hashlib.sha256(contents).hexdigest()
    )


def test_binary_manifest_digest(tmp_path: Path) -> None:
    contents = b"package\r\nversion\x1a\x00\xff"
    (tmp_path / "uv.lock").write_bytes(contents)
    assert collect_lockfiles(tmp_path, names=("uv.lock", "poetry.lock")) == {
        "uv.lock": hashlib.sha256(contents).hexdigest(),
        "poetry.lock": None,
    }


def test_manifest_directory_is_unobserved(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").mkdir()
    assert collect_lockfiles(tmp_path, names=("uv.lock",)) == {}


def test_manifest_symlink_is_unobserved(tmp_path: Path) -> None:
    target = tmp_path / "private"
    target.write_bytes(b"secret")
    try:
        (tmp_path / "uv.lock").symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation not permitted")
    assert collect_lockfiles(tmp_path, names=("uv.lock",)) == {}
    target.unlink()
    assert collect_lockfiles(tmp_path, names=("uv.lock",)) == {}


@pytest.fixture
def winapi(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    api = Mock()
    api.CreateFileW.return_value = 1234
    api.GetFileInformationByHandleEx.return_value = True
    api.GetFileType.return_value = 1
    crt = SimpleNamespace(open_osfhandle=Mock(return_value=42))
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=api), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda _: PermissionError(), raising=False)
    monkeypatch.setitem(sys.modules, "msvcrt", crt)
    monkeypatch.setattr(os, "O_BINARY", 0x8000, raising=False)
    return SimpleNamespace(api=api, crt=crt)


def test_windows_open_uses_nofollow_and_binary_mode(
    tmp_path: Path, winapi: SimpleNamespace
) -> None:
    assert files._open_windows_nofollow(tmp_path / "uv.lock") == 42
    args = winapi.api.CreateFileW.call_args.args
    assert args == (str(tmp_path / "uv.lock"), 0x80000000, 1, None, 3, 0x00200000, None)
    winapi.crt.open_osfhandle.assert_called_once_with(1234, os.O_RDONLY | os.O_BINARY)
    winapi.api.CloseHandle.assert_not_called()


@pytest.mark.parametrize("attributes", [0x400, 0x10, 0x410])
def test_windows_rejects_reparse_points_before_fd_conversion(
    tmp_path: Path, winapi: SimpleNamespace, attributes: int
) -> None:
    def info(handle: int, kind: int, buffer: object, size: int) -> bool:
        buffer._obj.attributes = attributes
        return True

    winapi.api.GetFileInformationByHandleEx.side_effect = info
    with pytest.raises(OSError):
        files._open_windows_nofollow(tmp_path / "uv.lock")
    winapi.crt.open_osfhandle.assert_not_called()
    winapi.api.CloseHandle.assert_called_once_with(1234)


@pytest.mark.parametrize("failure", ["open", "metadata", "device", "fd"])
def test_windows_closes_handle_on_failure(
    tmp_path: Path, winapi: SimpleNamespace, failure: str
) -> None:
    if failure == "open":
        winapi.api.CreateFileW.return_value = ctypes.c_void_p(-1).value
    elif failure == "metadata":
        winapi.api.GetFileInformationByHandleEx.return_value = False
    elif failure == "device":
        winapi.api.GetFileType.return_value = 3
    else:
        winapi.crt.open_osfhandle.side_effect = OSError("conversion failed")
    with pytest.raises(OSError):
        files._open_windows_nofollow(tmp_path / "uv.lock")
    if failure == "open":
        winapi.api.CloseHandle.assert_not_called()
    else:
        winapi.api.CloseHandle.assert_called_once_with(1234)


def test_windows_dispatch_without_posix_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "uv.lock"
    native = Mock(return_value=42)
    # Replace only this module's os reference; pathlib must retain the real OS.
    monkeypatch.setattr(files, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(files, "_open_windows_nofollow", native)
    assert files.open_nofollow(path) == 42
    native.assert_called_once_with(path)
