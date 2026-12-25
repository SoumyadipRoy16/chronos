"""Render a verified PyPI release scaffold; brew resolves dependency resources.

Usage: python scripts/render_homebrew_formula.py --version 0.3.0 --output formula.rb
Then: brew update-python-resources <tap>/chronos-agentic-cli
See .github/workflows/homebrew.yml for resource resolution and installation tests.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PROJECT = "chronos-agentic-cli"
MAX_METADATA_BYTES = 4 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        raise ValueError("Unexpected redirect from PyPI")


def validate_version(version: str) -> str:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\.post[0-9]+)?", version):
        raise ValueError("Use a stable version such as 0.3.0 (without a v prefix)")
    return version


def fetch_release(version: str) -> dict[str, Any]:
    validate_version(version)
    request = urllib.request.Request(
        f"https://pypi.org/pypi/{PROJECT}/{version}/json",
        headers={
            "Accept": "application/json",
            "User-Agent": "chronos-homebrew-renderer",
        },
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(
            request, timeout=15
        ) as response:
            raw = response.read(MAX_METADATA_BYTES + 1)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ValueError("Unable to fetch this published release from PyPI") from exc
    if len(raw) > MAX_METADATA_BYTES:
        raise ValueError("PyPI release metadata is too large")
    try:
        metadata = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid PyPI release metadata") from exc
    if not isinstance(metadata, dict):
        raise ValueError("Invalid PyPI release metadata")
    return metadata


def render_formula(metadata: dict[str, Any], version: str) -> str:
    """Accept only the intended project, stable release, HTTPS sdist, and SHA-256."""
    validate_version(version)
    info = metadata.get("info")
    files = metadata.get("urls")
    if (
        not isinstance(info, dict)
        or not isinstance(info.get("name"), str)
        or re.sub(r"[-_.]+", "-", info["name"]).lower() != PROJECT
        or info.get("version") != version
        or not isinstance(files, list)
    ):
        raise ValueError("PyPI metadata does not match the requested project/version")
    sources = [
        item
        for item in files
        if isinstance(item, dict) and item.get("packagetype") == "sdist"
    ]
    if len(sources) != 1 or sources[0].get("yanked") is not False:
        raise ValueError("Expected exactly one non-yanked source distribution")
    source = sources[0]
    filename = source.get("filename")
    if filename not in {
        f"chronos_agentic_cli-{version}.tar.gz",
        f"chronos-agentic-cli-{version}.tar.gz",
    }:
        raise ValueError("Unexpected source distribution filename")
    url = source.get("url")
    digests = source.get("digests")
    checksum = digests.get("sha256") if isinstance(digests, dict) else None
    if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise ValueError("Source distribution must have a valid SHA-256 checksum")
    if not isinstance(url, str):
        raise ValueError("Invalid source distribution URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "files.pythonhosted.org"
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"/packages/[a-zA-Z0-9/_.-]+", parsed.path)
        or parsed.path.rsplit("/", 1)[-1] != filename
    ):
        raise ValueError(
            "Source URL must be an unambiguous files.pythonhosted.org HTTPS URL"
        )
    return f'''# Scaffold: resolve resources with brew update-python-resources.
# Do not publish until brew install --build-from-source and brew test pass.
class ChronosAgenticCli < Formula
  include Language::Python::Virtualenv

  desc "Local-first Git, shell, and environment archaeology"
  homepage "https://github.com/SoumyadipRoy16/chronos"
  url "{url}"
  version "{version}"
  sha256 "{checksum}"
  license "MIT"

  depends_on "rust" => :build
  depends_on "python@3.13"
  depends_on "git"

  def install
    virtualenv_install_with_resources
  end

  test do
    ENV["HOME"] = testpath.to_s
    ENV["CHRONOS_DB_PATH"] = (testpath/"chronos.db").to_s
    ENV["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    assert_match "snapshot", shell_output("#{{bin}}/chronos --help")
    assert_match "Chronos initialized", shell_output("#{{bin}}/chronos init")
    assert_path_exists testpath/"chronos.db"
  end
end
'''


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version", required=True, help="Published stable PyPI version"
    )
    parser.add_argument(
        "--output", type=Path, help="Create a new formula file; default stdout"
    )
    args = parser.parse_args(argv)
    try:
        formula = render_formula(fetch_release(args.version), args.version)
        if args.output:
            # Never truncate an existing formula or follow a symlink.
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(formula)
        else:
            sys.stdout.write(formula)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Cannot render formula: {exc}\n")


if __name__ == "__main__":
    main()
