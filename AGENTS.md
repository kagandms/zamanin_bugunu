# Agent Instructions — Zamanın Bugünü

## Environment & Dependencies
- Python 3.12 (`requirements.txt`, `pytest.ini`).
- Install: `python -m pip install -r requirements.txt`

## Commands
| Task | Command |
|------|---------|
| Run single test file | `pytest tests/path_to_test.py -q` |
| Run full test suite | `pytest -q` |
| Watchdog DB check | `python scripts/watchdog_check.py --db bot_data.db` |
| Verify dispatch migration | `python scripts/verify_dispatch_migration.py` |
| Check diff whitespace | `git diff --check` |

## External References
| Need | File |
|------|------|
| Overview & setup | `README.md` |
| Publication calendar | `docs/task03-publication-calendar.md` |
| CI & scheduled workflows | `.github/workflows/` |

## Key Conventions & Invariants
- All publication schedules and day calculations use `Europe/Istanbul` (`schedule.yml`, `analytics.yml`, `watchdog.yml`).
- Preserve idempotent external dispatch fields (`correlation_id`, `intended_day`, `intended_slot`) and SQLite state integrity in `bot_data.db`.
- Keep changes to `src/`, `tests/`, and `requirements.txt` passing `pytest -q` and `git diff --check` (enforced by `.github/workflows/content-quality.yml`).
- Never commit API keys, Telegram/Threads tokens, or `.env` files; document required vars in `.env.example` only.
- Treat historical planning docs (`ENTEGRASYON_PLANI.md`, `ENTEGRE_AKSIYON_PLANI.md`, `BUYUME_VE_ETKİLESİM_PLANI.md`) and `archive/` as reference unless explicitly scoped.
