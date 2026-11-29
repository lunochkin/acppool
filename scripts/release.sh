#!/bin/sh
# Release the version in pyproject.toml: test, build, upload to PyPI, tag.
# Bump the version and commit it first. The PyPI token comes from `uv auth login upload.pypi.org`.
set -eu
cd "$(dirname "$0")/.."

version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
[ -n "$version" ] || { echo "no version in pyproject.toml"; exit 1; }
[ "$(git branch --show-current)" = main ] || { echo "not on main"; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "uncommitted changes"; exit 1; }
git fetch -q origin
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || { echo "main differs from origin/main"; exit 1; }
! git rev-parse -q --verify "refs/tags/v$version" >/dev/null || { echo "v$version is already tagged"; exit 1; }

python3 -m unittest discover -s acppool/tests -t . -q
rm -rf dist
uv build -q
uv publish
git tag -a "v$version" -m "acppool $version"
git push -q origin "v$version"
echo "released $version: https://pypi.org/project/acppool/$version/"
