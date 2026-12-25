from __future__ import annotations

import copy
import importlib.util
import io
import json
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

import pytest


@pytest.fixture
def renderer() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts/render_homebrew_formula.py"
    spec = importlib.util.spec_from_file_location("homebrew_renderer", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def metadata() -> dict:
    return {
        "info": {"name": "chronos-agentic-cli", "version": "0.2.2"},
        "urls": [
            {
                "packagetype": "sdist",
                "yanked": False,
                "filename": "chronos_agentic_cli-0.2.2.tar.gz",
                "url": "https://files.pythonhosted.org/packages/ab/cd/chronos_agentic_cli-0.2.2.tar.gz",
                "digests": {"sha256": "a" * 64},
            }
        ],
    }


def test_formula_is_pinned_and_has_install_test(
    renderer: ModuleType, metadata: dict
) -> None:
    formula = renderer.render_formula(metadata, "0.2.2")
    assert "class ChronosAgenticCli < Formula" in formula
    assert 'version "0.2.2"' in formula
    assert f'sha256 "{"a" * 64}"' in formula
    assert "virtualenv_install_with_resources" in formula
    assert 'ENV["HOME"] = testpath.to_s' in formula
    assert 'ENV["CHRONOS_DB_PATH"]' in formula
    assert 'assert_match "snapshot"' in formula
    assert "#{bin}/chronos init" in formula
    assert "resolve resources" in formula
    assert formula == renderer.render_formula(metadata, "0.2.2")


@pytest.mark.parametrize(
    "version",
    [
        "v0.2.2",
        "latest",
        "0.2.2rc1",
        "1.0.0\n",
        "1.0.0;echo bad",
        "../foo",
        "#{system('bad')}",
    ],
)
def test_rejects_untrusted_versions(renderer: ModuleType, version: str) -> None:
    with pytest.raises(ValueError):
        renderer.validate_version(version)


@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "chronos-cli"),
        ("version", "9.9.9"),
        ("name", None),
    ],
)
def test_rejects_wrong_project(
    renderer: ModuleType, metadata: dict, field: str, value: str | None
) -> None:
    metadata["info"][field] = value
    with pytest.raises(ValueError):
        renderer.render_formula(metadata, "0.2.2")


@pytest.mark.parametrize(
    "url",
    [
        "http://files.pythonhosted.org/packages/chronos_agentic_cli-0.2.2.tar.gz",
        "https://evil.invalid/chronos_agentic_cli-0.2.2.tar.gz",
        "https://files.pythonhosted.org@evil.invalid/packages/chronos_agentic_cli-0.2.2.tar.gz",
        "https://files.pythonhosted.org/packages/chronos_agentic_cli-0.2.2.tar.gz?x=y",
        "https://files.pythonhosted.org/packages/#{system('bad')}/chronos_agentic_cli-0.2.2.tar.gz",
        "https://files.pythonhosted.org/packages/unrelated.tar.gz",
    ],
)
def test_rejects_unsafe_source_urls(
    renderer: ModuleType, metadata: dict, url: str
) -> None:
    metadata["urls"][0]["url"] = url
    with pytest.raises(ValueError):
        renderer.render_formula(metadata, "0.2.2")


@pytest.mark.parametrize(
    "mutation", ["yanked", "checksum", "missing", "duplicate", "filename", "wheel"]
)
def test_rejects_invalid_artifacts(
    renderer: ModuleType, metadata: dict, mutation: str
) -> None:
    source = metadata["urls"][0]
    if mutation == "yanked":
        source["yanked"] = True
    elif mutation == "checksum":
        source["digests"]["sha256"] = "invalid"
    elif mutation == "missing":
        metadata["urls"] = []
    elif mutation == "duplicate":
        metadata["urls"].append(copy.deepcopy(source))
    elif mutation == "filename":
        source["filename"] = "other.tar.gz"
    else:
        source["packagetype"] = "bdist_wheel"
    with pytest.raises(ValueError):
        renderer.render_formula(metadata, "0.2.2")


def test_bounded_fetch_and_timeout(
    renderer: ModuleType, metadata: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    opener = Mock()
    opener.open.return_value = io.BytesIO(json.dumps(metadata).encode())
    monkeypatch.setattr(renderer.urllib.request, "build_opener", lambda _: opener)
    assert renderer.fetch_release("0.2.2") == metadata
    assert opener.open.call_args.kwargs["timeout"] == 15
    assert (
        opener.open.call_args.args[0].full_url
        == "https://pypi.org/pypi/chronos-agentic-cli/0.2.2/json"
    )
    monkeypatch.setattr(renderer, "MAX_METADATA_BYTES", 8)
    opener.open.return_value = io.BytesIO(b"x" * 9)
    with pytest.raises(ValueError, match="too large"):
        renderer.fetch_release("0.2.2")
    opener.open.side_effect = TimeoutError()
    with pytest.raises(ValueError, match="fetch"):
        renderer.fetch_release("0.2.2")


def test_cli_never_overwrites_output(
    renderer: ModuleType,
    metadata: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(renderer, "fetch_release", lambda _: metadata)
    output = tmp_path / "formula.rb"
    renderer.main(["--version", "0.2.2", "--output", str(output)])
    original = output.read_text()
    with pytest.raises(SystemExit):
        renderer.main(["--version", "0.2.2", "--output", str(output)])
    assert output.read_text() == original
    link = tmp_path / "linked.rb"
    link.symlink_to(output)
    with pytest.raises(SystemExit):
        renderer.main(["--version", "0.2.2", "--output", str(link)])
    assert output.read_text() == original


def test_redirects_are_refused(renderer: ModuleType) -> None:
    with pytest.raises(ValueError, match="redirect"):
        renderer.NoRedirect().redirect_request(
            None, None, 302, "found", {}, "https://evil.invalid"
        )
