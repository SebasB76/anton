# AGENTS.md

Anton is one WhatsApp number that anyone adds to any group, where it works as one more member. Read README.md
first: it maps every file.

## Rules

- Code, comments, docs and commits in English. Spanish only in what users read on WhatsApp or on a page
  (`anton/soul/`, user-facing strings).
- Brutally simple: one Hermes plugin, Python standard library only, one SQLite file. Add a dependency or a service
  only with a reason a reviewer would accept.
- No unit tests. The E2E (`tests/e2e/test_anton.py`) drives the real Hermes gateway through a stand-in bridge and a
  scripted model. Extend it for every behavior change and run only the tests your change touches, after all changes:
  GitHub's checks run the whole suite.
- A tool reads its chat and sender from the Hermes session (`tools.Turn`), never from its arguments: one group must
  never reach another's data.
- Anything a person reads or taps (pages in `anton/web/`, WhatsApp messages): use the skills in `.agents/skills/`
  (`ux-writing`, `interaction-states`, `make-interfaces-feel-better`) and the glossary in `ux-writing.json`. Anton
  speaks in first person, as "tú", like someone from Guayaquil texting. The checker in `ux-writing` reads English only:
  apply its rules by hand.
- No real data in the repo: no group ids, phone numbers, names, chat text or tokens. Tests use invented ones.
- Conventional commits. A PR description starts with `## What`.

## Done means

1. `uvx ruff check .` and the E2E tests your change touches pass.
2. PR against `main`, checks green, merged.
3. The captain presses Redeploy in Coolify (its API stays off on purpose). Then check `GET /admin/status` with the
   admin key: `paired`, the groups, the end of the logs.
4. Say what still needs a phone: WhatsApp replies and pages opened inside WhatsApp.

## Commands

```bash
uv sync
uv run pytest -k "threads or games"   # the tests a change touches; without -k, all of them (what GitHub runs)
uvx ruff check .
docker build -t anton:local .
# ANTON_ADMIN_KEY: the key whose sha256 is the app's ANTON_ADMIN_KEY_SHA256
curl -H "Authorization: Bearer $ANTON_ADMIN_KEY" "$ANTON_PUBLIC_URL/admin/status"
```
