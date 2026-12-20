# Contributing to QuickCuts

QuickCuts is licensed under `AGPL-3.0-only`. By contributing, you agree that
your contributions are provided under the same license, unless you clearly
state otherwise before submitting. Do not contribute code or assets that you
cannot license compatibly.

## Development checks

- Frontend: `npm test` and `npm run build`.
- Backend: run the backend test suite from `backend/` with the project's
  Python 3.12 environment (`uv sync --frozen && uv run --frozen pytest -q`).
- Packaging and licensing: run `python -m pytest -q scripts/tests` and keep
  `scripts/package-quickcuts.sh` working from a clean extracted source archive
  without requiring `.git`.
- Release hygiene: run `python scripts/package_source.py --scan-tree .` and
  scan any generated source archive with `--scan-archive`. Do not commit
  host-specific paths, usernames, credentials, tokens, private keys, or user
  data. See [docs/release-checklist.md](docs/release-checklist.md).

## Licensing and notices

- Keep `LICENSE`, `THIRD_PARTY_NOTICES.md`, `DEPENDENCIES.md`, and the full
  notices under `licenses/` accurate when dependencies or bundled assets change.
- Record provenance and license evidence for new media, icons, fonts, or other
  assets in [docs/provenance.md](docs/provenance.md). Do not invent rights or
  provenance; flag uncertainties explicitly.
- Do not add optional engines, model weights, or native media libraries to the
  production package. They are disclosed separately in
  `licenses/OPTIONAL_ENGINES.md`.
- Production packages must include `/licenses/index.html`,
  `/licenses/quickcuts-source.tar.gz`, and a generated SPDX SBOM for the actual
  installed package.
- The packaging scan and source archive scan must pass before a package is
  ready. Do not weaken either scan to hide a bundled optional engine, model,
  credential, or host-specific path.
- Nothing in this repository is legal clearance; maintainers and distributors
  remain responsible for reviewing the exact package they distribute.

## Pull requests

Keep changes focused, preserve existing uncommitted work, and include focused
tests for packaging, licensing, or security-relevant behavior changes. CI runs
without secrets or publishing permissions; do not add publishing steps or
write-scoped tokens to workflows.
