# Mitwirken

## Entwicklungsumgebung

- Python 3.11+, [uv](https://docs.astral.sh/uv/)
- Entwicklung auf Mac/Linux mit dem **Simulator-Output**, ohne Panels
- Deployment auf den Pi per Git oder `rsync`, Dienst über systemd

## Konventionen

| Thema | Regel |
|---|---|
| Formatierung & Linting | `ruff format`, `ruff check` |
| Typen | `mypy --strict` für `src/` und `sdk/` |
| Tests | `pytest`; Szenen über Snapshot-Tests (gerenderte Frames gegen Referenzbilder) |
| Commits | [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:` …) |
| Versionierung | SemVer für Kern und `pixelwand-sdk`; Änderungen in `CHANGELOG.md` |
| Architektur | Größere Entscheidungen als ADR in `docs/adr/` |
| Hooks | `pre-commit` führt ruff, mypy und Tests aus |

## Branches & Pull Requests

- `main` ist immer lauffähig.
- Feature-Branches `feat/…`, `fix/…`; Merge per Pull Request mit grüner CI.
