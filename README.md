# Anton

One WhatsApp number that anyone adds to any group, where it works as one more member. Anton says it's a bot. It
reads the group's history instead of interviewing anyone, and it's configured from WhatsApp itself.

## What it does in a group

- **Reads the history.** When someone sends the exported chat, or shares recent messages while adding Anton, it
  posts one message: «Listo. Esto entendí: …». That covers what the group is, who is who, what keeps coming up and
  what nobody answered. It also brings something already done, such as a calendar or a list.
- **Proposes roles.** Each admin gets «⚙️ Elegir mis cargos» privately. It opens a page inside WhatsApp where they
  turn roles on or off, add one, correct Anton, switch to yolo mode and pick the group's color. Corrections also work
  in chat: «@anton Marta no es profe, es la tutora».
- **Asks first.** By default Anton proposes and waits for a yes. «@anton modo yolo» lets it act and report after.
- **Admins decide.** Anyone can propose a change. It becomes a poll where only an admin's vote counts: WhatsApp's
  group admins plus whoever added Anton.
- **Goals, not just tasks.** Anton plans the steps toward a goal and reports on them, using scheduled jobs.
- **Sensitive things go privately.** A grade or a debt goes to that person's chat, and the group only reads that it
  was sent.
- **Pages** inside WhatsApp in the group's color: calendars, quizzes, checklists, tables.
- **Hears everything, speaks little.** It answers whoever mentions it. Every hour it answers a question nobody
  answered, or stays silent.
- **Across groups.** «@anton avísale al grupo del paseo…» passes a notice on. A private chat with Anton gathers
  everything from your groups.
- **Learns.** What it can't do yet, it builds in the background while it keeps answering. Skills are shared across
  groups; facts about people stay in their group.
- **Programs itself (captain only).** «agreguemos esta funcionalidad: …» in the captain's private chat makes Anton
  clone this repo, write the change with its E2E, open a PR, wait for checks and ask by poll whether to merge.
  Deploying stays a Redeploy click.

## How it is built

Anton is one [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin (`anton/`, Python standard library
only) on Hermes' official Docker image, with Hermes' WhatsApp bridge:

| Piece | Where |
|---|---|
| Plugin entry: tools, hooks, web server, clock | `anton/__init__.py` |
| Database: groups, journal with full-text search, polls, turns, reminders, page mailboxes | `anton/store.py` |
| Roles, changes, polls, pages, turn context, rounds | `anton/group.py` |
| Tools the model calls | `anton/tools.py` |
| WhatsApp wiring: journal everything, votes, events, dispatch | `anton/hooks.py` |
| Turns back into a conversation, rounds, reminders | `anton/loop.py` |
| Pages (`/g/`), their saves, `/health`, admin API (`/admin/*`) | `anton/web.py`, `anton/web/` |
| Self-programming | `anton/builder.py` |
| Bridge patch: url buttons, group events, shared history, group metadata, pairing | `anton/bridge/` |
| Personality and skill (Spanish, what users read) | `anton/soul/` |
| Hermes home setup, on every boot | `anton/setup.py`, `deploy/` |

One Hermes profile serves everything, with one conversation per group (`group_sessions_per_user: false`).

## Deploy (Coolify)

1. A new application from this repo (Dockerfile), with a persistent volume on `/opt/data`, port `8080` exposed and a
   domain (an `https://…sslip.io` one works).
2. Variables:

   | Variable | What |
   |---|---|
   | `ANTON_CAPTAIN` | the owner's WhatsApp number (country code, no «+») |
   | `ANTON_PUBLIC_URL` | the app's https domain |
   | `ANTON_ADMIN_KEY` | a long random string, for `/admin/*` |
   | `ANTON_PROVIDER`, `ANTON_MODEL` | the Hermes model provider and model, e.g. `deepseek` / `deepseek-chat` |
   | the provider's key | e.g. `DEEPSEEK_API_KEY` |
   | `GITHUB_TOKEN` | optional: fine-grained, this repo only (Contents and Pull requests: write; Checks: read) |
   | `ANTON_TZ` | optional, default `America/Guayaquil` |

3. Pair the number: `POST /admin/pair {"number": "<Anton's number>"}` with the admin key returns an 8-character
   code. Type it on Anton's phone (WhatsApp → Dispositivos vinculados → Vincular con el número de teléfono). The
   gateway restarts with WhatsApp on. A device paired this way also receives the history a group admin shares when
   adding Anton.

## Develop

```bash
uv sync
uv run pytest        # the E2E: real Hermes gateway, stand-in WhatsApp bridge, scripted model
uvx ruff check .
```
