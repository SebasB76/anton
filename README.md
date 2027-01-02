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
- **Does an admin's work, after a yes.** Once a group makes Anton an admin, «@anton borra este mensaje» (as a reply to
  it) deletes it for everyone. It also removes, adds, promotes and demotes people, and changes the group's name or
  description. Each one waits for a confirmation. See [Group admin actions](#group-admin-actions).
- **Goals, not just tasks.** Anton plans the steps toward a goal and reports on them, using scheduled jobs.
- **Sensitive things go privately.** A grade or a debt goes to that person's chat, and the group only reads that it
  was sent.
- **Pages** inside WhatsApp in the group's color: calendars that put today first and fold what already happened,
  quizzes with one question at a time and a retry of the missed ones, checklists, tables, who is who. Links work and a
  reload keeps the page.
- **Games.** «@anton pon los minijuegos» sends a button that opens a menu inside WhatsApp; each game also has its own words.
  Those requests skip the model (`games.py`), so nothing said before in the chat can change the answer. Each player types
  a name once, for every game. «Juegos», the bar on top of every game, goes back to the menu, also from a game opened by
  its own button.
  - «pon el dino»: a dinosaur runner with one ranking per group.
  - «pon qué fue primero»: two signs, touch the older thing before the sun sets; one mistake ends the run, and pairs
    get closer in time. One ranking per group; «¿quién va ganando?» works in the chat for both.
  - «pon qué prefieres»: two options, and after choosing, what each person in the group chose and who agrees with you most.
  - «pon qué prefieres lámpara»: the same with crude questions. It is not in the menu and Anton never offers it. Nobody's
    choice is shown or stored with a name; percentages appear from three votes on.
- **Printable documents**: a chronicle, a report or a certificate as an A4 HTML file, always in the same design
  (`anton/soul/assets/document.html`: its tokens and every piece with an example). Anton writes only the sheets;
  `group_document` adds the design and sends the file.
- **Keeps the group's fund.** Monthly fee, payments, expenses and balance in an exact ledger, run by a treasurer who does
  not have to be a WhatsApp admin. See [Group fund](#group-fund).
- **Hears everything, speaks little.** It answers whoever mentions it. Every hour it answers a question nobody
  answered, or stays silent; from 23:00 to 8:00 (`ANTON_TZ`) it starts nothing. Asked about a photo sent in the last
  5 minutes, it looks at it without a reply to the photo.
- **Keeps one copy of each message.** What it heard, what an admin shares and every exported chat become one journal: the
  same words, from the same person, at the same time are one message, even after a contact is renamed. A search also
  brings the messages right before and after each hit. A message WhatsApp could not decrypt stays as a gap, until a retry
  brings it.
- **Listens to voice notes.** A voice note, a forwarded audio or an audio someone replies to reaches Anton as text:
  «[audio transcrito, 0:12] …». See [Voice notes](#voice-notes).
- **Across groups.** «@anton avísale al grupo del paseo…» passes a notice on. A private chat with Anton gathers
  everything from your groups.
- **Project channels.** Any group (such as a WhatsApp Community subgroup) can run in Project Channel mode
  (`anton/project.py`), with a project focus, zero, one, or multiple GitHub repos, an optional default T3 Code project,
  pinned links and notes, optional no-mention replies (`always_reply`, on by default), and recurring proactive updates
  that run inside the group's live session (or stay `[SILENT]` when nothing changed). Community shells and announcement
  groups never receive Anton's intro greeting.
- **Reads GitHub.** «@anton revisa https://github.com/…/pull/12» makes Anton read the PR's description, comments, diff and
  whole files with its own account. It also reads repos, files, issues and commits, and never writes. For a private repo
  it says which account to invite, accepts the invitation and answers without being asked again. See [GitHub](#github).
- **Watches X accounts.** «@anton avísame cuando @thsottiaux anuncie un reset de Codex» makes Anton read that
  account's posts every minute (FxTwitter's public API, or vxTwitter's when FxTwitter is down: free, no X login) and
  post in that chat only the ones about what was asked, with the time moved to local time. For a reset, a post has to name
  a reset, a limit or the product; a reply to their own post is read with that post. «¿ya hubo reset?» reads the account
  again at that moment, and code counts the resets. The log says once that an account stopped answering (3 reads in a row)
  and once that it is back.
- **Keeps your accounts without you writing anything.** In a group with only you and Anton, named «Finanzas» (or after
  «lleva mis finanzas»), it reads your bank's notices and works out the rest: whether you reach payday, cash spent
  between two ATM withdrawals, monthly payments, who paid their part of a purchase. It tells you
  every movement minutes after the bank does, with what you have left, asks what an expense was for when it cannot tell,
  and proposes what to do with your money, one tap to accept. See [Finances](#finances).
- **Learns.** What it can't do yet, it builds in the background while it keeps answering. Skills are shared across
  groups; facts about people stay in their group.
- **Tells the captain what is left of his coding agents' week.** His laptops send the main weekly limit of Claude,
  Codex and Gemini (`POST /admin/usage`). Before a limit resets, Anton tells him privately how much he still has, when
  it resets in local time, and how to spend it so nothing goes unused: three days before when half or more is left,
  and two days and one day before always.
- **Launches threads in your own coding agent.** Anyone links their T3 Code by sending its address, worded any way
  («mi t3 es https://….t3coderelay.com»): Anton registers itself there with OAuth and sends that person, privately, a
  button to approve it. A thread asked for before that, while the access is revoked or while the computer is off is
  kept and launches by itself once it can; a revoked access gets a new approve button without asking for the address
  again. Someone with several computers links each one: threads go to the first and, when it does not answer, to the
  next. The captain can also let named people use his computers, only for repos of one GitHub organization: any other
  thread they ask for is refused, and so is going on in one that is not for it or looking for passwords, keys or private
  files. What someone with no T3 Code of their own asked for is kept 3 hours. Then «@anton lanza un hilo para…» from
  any group or in private starts a T3 thread (Claude Code or Codex) on that person's computer, with the request and what the group said that matters. A thread belongs to the chat it
  came from: Anton sees that chat's recent threads and what each one delivered, so «mergéalo» goes on in the same thread
  whoever asked for it, from anyone allowed to use that computer, and a reply to a notice goes to that notice's thread.
  «Cuando termine, …» is kept and sent when the thread finishes. The notices tag who asked and stay short (a long result
  is summarized; «dame el detalle» brings it whole): it finished, it asks something, it crashed and why, or its computer
  has not answered for 5 minutes. A thread that goes on inside T3 Code is told once, 10 quiet minutes after its last
  answer. A change to Anton itself is one more thread, in the
  captain's T3 Code. «desvincula mi agente» revokes the access.

## Finances

1. Create a WhatsApp group with only you and Anton, named «Finanzas» or «Finance». Anton sends «Conectar correos».
2. Open it on a computer (WhatsApp Web shows the same button). The page gives you a Google Apps Script
   (`anton/web/gmail.js`) to paste and run in the Gmail account your bank writes to.
3. The script reads the last 120 days of notices, then runs every 5 minutes. Anton writes once with what it found.

The page opens on this month against the last one to the same date, then what Anton noticed (who gets most of the
transfers, a category that jumped, a habit, the expensive weekday), where the money goes, and whether it lasts. Every
number opens the movements behind it.

What each expense was for, in this order: what the person said, the shop's name against the reader's own list, the concept
of the transfer (and of the other transfers to that person), and the model for shop names nobody knows. What is left goes
to the person: the notice of that expense is itself a WhatsApp poll, «Le pasaste $21 a … ¿En qué fue?». One answer sorts
that shop or person for good, so it is not asked again; when the notice names nobody, it sorts only that payment. What was
there before connecting goes one by one with the Sunday message, and all of it on the page's «¿En qué fue?».

Money that only passes through does not count: when someone's deposits go out whole to the same person within three days,
twice or more, neither the deposit nor the transfers are the person's income or spending. «No es mía» and «Sí es mía»
correct it. A person the bank writes with the surnames first and with the names first is one person, and can be renamed.

When it writes:

- Every movement, when the script brings it: «Pagaste *$6.40* en Uber. Te quedan *$193.60* en el banco.» The ones of one
  run go in one message with the balance after all of them. A charge that repeats, a subscription that goes up, a payday
  and money that will not last are told there too, with an idea when there is one.
- Not the first 120 days, nor a notice Anton reads again, nor a second notice of the same movement, nor one that arrives
  more than 36 hours late: those only count.
- Once, right after connecting, to ask how much there is in the bank.
- Sundays at 19:00 (the week) and the 1st at 9:00 (the month that closed).

Some purchases wait for an answer before they count: one whose notice names no shop, one of more than $1,000 that is also
over 5 times the biggest payment before it, and an amount written like «30.000», which can be $30 or $30,000. Each one
is a WhatsApp poll, and the page lists them under «Por confirmar». Raffles, prizes and promotions are never movements, and
a promotion inside a real notice is skipped.

Any movement can be deleted, from the bank or not: «ese está mal», «borra el de 30», or «Borrar movimiento» on the page. It
stops counting at once, the same notice cannot bring it back, and «Movimientos borrados» restores it.

A rule can cover only some amounts of a person or a shop: «los 25 que le paso a Ana son comida», «lo que me manda Ana de más
de 100 no es mío». The page lists those rules under «Reglas por monto».

What the bank does not write about, you tell it: «gasté 4.60 en el Sweet» is noted with its category and counts at once. When
the notice of that same purchase is there or comes later, the two are one: same day, same amount (or the same shop within
50 cents), and a notice that names nobody takes the name you gave. Without «con tarjeta» or a notice it is cash, and comes
out of the estimate of the last withdrawal instead of adding to it. «Ese no» takes back the last one.

«Cobro el 24 de enero» or «cobro los 15 y 30» sets the payday instead of reading it from the deposits. «No me muestres más
el pronóstico» hides the forecast from messages, proposals and the page until you ask for it back; asking for it directly still
answers, with every figure it adds and subtracts.

It answers questions about any of the last months: spent, received, latest movements, fixed payments, who owes, how much is
left.

What it proposes (`anton/ideas.py`), each a WhatsApp poll whose options are the plan, another amount or a no. Fixed rules
compute every number from the movements; the model writes none of it and receives nothing for it:

| Idea | When | Once accepted |
|---|---|---|
| Set part of the money apart until the next payday | the salary lands, or there is money left over | says when the pace no longer reaches it, and on payday whether it did |
| Cut one kind of spending, by how much | the money will not last until payday | tells what is left of the limit after each purchase, and how it ended |
| A shop paid 4 or more times in 30 days: a lower number of visits, and what that leaves in a year | it is seen | «Van 2 de 5» on each visit, and the total after 30 days |
| A limit for a category well above last month's | it is seen | the same, until the month ends |
| Drop a subscription, with its cost in a year and which ones do the same | it is seen, or one goes up | says if it charges again or no longer does |
| An unusual deposit, more than a week of spending | it lands | adds to what is set apart; «No es mía» stops counting it |
| Ask for the missing parts of a shared purchase | somebody pays theirs | gives the message to forward, and asks again in 3 days; Anton never writes to anyone else |
| Claim a double charge | it is charged | gives the message for the bank, recognizes the refund, and asks again in 15 days |

- What an event brings goes out with that event. The others go at most one a day, from 9:00, the most money first: the next
  one also waits for an answer to the last question, or for Sunday. «¿Qué me propones?» brings one at any time, and that is
  the day's.
- A no is kept: that idea does not come back, except a subscription whose price goes up. Tapping another option changes the
  answer.
- Without a payday, nothing is proposed to set apart in the last week of the month: the plan would end in days.
- Nothing is followed or proposed while the notices are not arriving. The bank does not say whether a subscription is used,
  so Anton asks.
- A goal or a limit can have a date: «quiero guardar 100 hasta el 20 de enero». The forecast then runs to that day, with the
  paydays and monthly payments before it. Several changes in one message get one reply.
- In the chat too: «quiero guardar 50», «máximo 80 en comida», «quiero dejar Netflix», «¿cómo va lo acordado?».

What leaves the mailbox and what stays:

- The script runs in your Google account, under your permission. It sends Anton only messages whose address belongs to a
  bank in its list, or one you typed before copying it. Anton cannot widen that list. Messages with a one-time code never
  leave Gmail.
- Google shows the permission as full access to Gmail: Apps Script's `GmailApp` has no narrower one. The script only
  reads.
- `anton/bank.py` reads each notice with fixed rules, no model. The database keeps amount, shop or person, date and
  category; the text is discarded. To sort shops it does not know, Anton sends the model their names alone, without
  amounts or dates, and never a name that sounds like a person's. A notice it cannot read leaves only its shape, with every name and digit masked.
- The model sees what the `finance` tool answers (totals, shop and first names), and in that group it can use no other
  tool but reminders and, when the person's own message asks for a thread or answers one, `agent_thread` to their own T3 Code. The group does not appear in anyone's private chat or in other groups.
- If someone else joins the group, Anton stops talking about money there.
- The page (`/g/finance.html`) carries no data in its link: a link works once, for 24 hours, and that phone keeps access
  for 30 days.
- «Borra mis finanzas», the page's «Borrar mis movimientos» or removing Anton from the group deletes everything and turns the script
  off.

Most notices carry no balance, so Anton asks for it once and from there adds and subtracts every movement, also money that
only passes through and transfers with an account of yours it does not read. A payment the bank does not write about makes
it drift: say how much there is, in the group or on the page, and it counts from there. If the count goes below zero Anton
asks once instead of showing it, and names the biggest payment since the last balance, to delete it if it is wrong. Until you tell it (cash too), notices go without a balance and the forecast counts from
your last payday; without a payday there is no forecast until then, and the page compares months instead.

The reader knows the formats of Pichincha, Deuna, Produbanco, Diners and the usual ways to word a purchase, a withdrawal
or a transfer. For a new bank, copy the masked shape the page shows under «Avisos que no entendí», teach `anton/bank.py`
and raise its `READER`: Anton then asks each script again for every notice an older version read, 100 per run, and
replaces what it had stored. `older_reader` in `/admin/status` counts the ones left.

## Group fund

The money of a group is a ledger in `anton.db`, not arithmetic over the chat. Every balance and debt is computed in
`anton/fund.py` from integer cents; the model only passes on what `group_fund` answers.

- **Who does what.** The captain turns the fund on and names the treasurer. From then on the treasurer, admin or not,
  confirms and rejects payments, records expenses and adjustments, undoes them and changes the settings. No poll.
- **Payments.** «@anton ya pagué enero» notes a pending payment; without a month Anton asks which one. The treasurer gets a
  private button to confirm it on the page, or says so in the group.
- **Charges.** On the 1st every active member is charged the fee of that month, once: the database refuses a second charge for
  the same person and month. A fee change is scheduled with the month it starts.
- **Reminders.** On the due day, and every 7 days while someone still owes, between 9:00 and 21:00, straight from the ledger
  without the model. Who paid, or has a payment waiting for the treasurer, is not named.
- **Visibility.** `public_debts` is asked when the fund starts. True: debts are listed in the group. False: the group sees only
  totals, and each person gets their own debt and reminder privately.
- **The page** (`anton/web/fund.js`) shows the balance, a grid of people by month, the payments to confirm and the expenses. A
  personal link works on the first device that opens it, for 30 days. Only the treasurer's own can confirm, and the server
  checks who the treasurer is on every request. The button in the group only reads.
- Money that changes hands outside the ledger goes in as an adjustment: with a person it changes what they owe, without one it
  changes the balance. Nothing is deleted: an undone entry stays as void with who did it.

## Group admin actions

To turn it on in a group, a WhatsApp admin makes Anton one: group info → Anton → «Designar como admin. del grupo». There is
no variable to set, and Anton knows at once: WhatsApp's notice of a new admin makes it read the admins again. Without that,
Anton answers how to do it. It can delete its own messages in any group.

If it says it cannot, look at the group in `GET /admin/status`: `anton_is_admin` is what Anton read from WhatsApp, and
`model_tools` the tools the model got in that chat's last conversation (`group_admin` has to be there).

1. Someone asks. The model can only fill in the request (`group_admin`): it never runs it.
2. Anton posts a WhatsApp poll with exactly what will happen: whose message, when, its text, and the group. Example:
   «Marta, ¿confirmas? Voy a borrar para todos el mensaje de Leo (…0003) del 23/12 a las 12:08: «compren mi rifa» en
   «Curso de prueba». Caduca en 10 min.»
3. `anton/moderation.py` counts the vote. When an admin asked, only their own «Sí» counts. When anyone else asked, it takes
   an admin's. The person who asked or any admin can cancel. Replying «sí» or «no» to the poll counts like a vote.
4. Anton reads the group's admins from WhatsApp again, does it once, and says what it did, who asked and who confirmed.
   After 10 minutes with no yes, nothing happens. Yolo mode does not skip any of this.

- WhatsApp only deletes for everyone during two days, and Anton can only delete messages sent since it joined.
- Deleting a message also deletes the poll that quotes it and its text in the group's journal.
- When the message, or the request to delete it, looks like it carries a password or a key, the poll says whose message it is
  and never repeats it (`anton/secrecy.py`).
- Every request, vote, refusal and result stays in the tables `admin_actions` and `admin_log`, with the text the poll
  showed. `GET /admin/actions` returns the last 100 with the admin key.
- A new action is one entry in `moderation._plan` and one in `anton/bridge/moderation.js`.

## Voice notes

Audio becomes text before the model sees the message, at no cost and with nothing to turn on:

1. With `GROQ_API_KEY` set, Groq's `whisper-large-v3-turbo` transcribes it on the free tier.
2. Without the key, or when Groq fails or is over its limit, `faster-whisper` transcribes it on the server's own CPU. The
   Docker image ships it with the `small` model.

| Variable | What |
|---|---|
| `GROQ_API_KEY` | optional: a free key from console.groq.com |
| `WHISPER_PROVIDER` | `auto` (default: Groq, then local), `groq` or `local` (audio never leaves the server) |
| `WHISPER_MODEL` | the local model, default `small`; `base` needs half the memory and writes worse. Any other than `small` downloads on first use |

- The language is detected. A short audio the local model is unsure about counts as Spanish.
- The model reads `[audio transcrito, 0:12, en inglés] …`, `[audio citado transcrito, 0:12] …` for the audio a message
  replies to, or `[audio sin transcribir: <reason>]`. In a group, an audio that doesn't say «Anton» goes to the journal
  and gets no answer.
- An audio over 5 minutes is not transcribed. While one is transcribed the chat's other messages go on; the audios of one
  chat keep their order.
- The local model runs one audio at a time in its own low-priority process: 10 to 15 seconds for a voice note of up
  to half a minute, with two cores, and up to 850 MB of memory that is freed when it ends.
- Another service is one more function in `anton/voice.py`, listed in `PROVIDERS`.

To try it: send Anton a voice note in private, then read `voice` in `GET /admin/status` (whether it has the key, and what
transcribed the last audio, how long it took and why it failed, never its text). On a computer, with ffmpeg and
faster-whisper:

```bash
uv run --with faster-whisper python -c "from anton import voice; print(voice.hear('note.ogg').written())"
```

## GitHub

1. Create a GitHub account for Anton. In it, make a classic token (Settings → Developer settings → Personal access tokens →
   Tokens (classic)) with the `repo` scope. A fine-grained token does not work: it cannot reach repos of other people that
   invite the account.
2. Set it as `ANTON_GITHUB_TOKEN` and redeploy. `GET /admin/status` shows the account under `github`.
3. People invite that account to their repo (Settings → Collaborators), before or after asking Anton for it.

Without the token, Anton reads public repos only.

- One account serves every group, so each private repo is open only in the chats that may read it. The chat whose request
  makes Anton accept the invitation gets it; when several asked, the last one. From there it opens in another chat only
  when someone from a group that has it, or the captain, asks for it there.
- `POST /admin/github {"organization": "<GitHub login>", "groups": ["<group name>", …]}` with the admin key opens every repo
  of that organization, private and future ones included, in those groups: nobody has to ask first. The list is the whole
  one each time; an empty one closes it. What someone had asked for there is answered by itself. The token must reach the
  organization (a fine-grained one owned by it is enough and can be read-only).
- Anton accepts only invitations to a repo someone asked for.
- An invitation accepted by hand on github.com opens the repo in no chat: the captain asks for it once where it belongs.
- `anton/github.py` only sends reads, plus the call that accepts an invitation. The `repo` scope itself allows writing.

## How it is built

Anton is one [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin (`anton/`, Python standard library
only) on Hermes' official Docker image, with Hermes' WhatsApp bridge:

| Piece | Where |
|---|---|
| Plugin entry: tools, hooks, web server, clock | `anton/__init__.py` |
| Database: groups, journal with full-text search, polls, turns, reminders, page mailboxes | `anton/store.py` |
| Roles, changes, polls, pages, turn context, rounds | `anton/group.py` |
| Group fund: ledger, charges, reminders, who may do what, page data and links | `anton/fund.py` |
| Games: which exist, the words that ask for each, boards, scores, picks | `anton/games.py` |
| Group admin actions: the poll, who may confirm, expiry, audit log | `anton/moderation.py` |
| What looks like a password or a key, and how a poll or the audit log hides it | `anton/secrecy.py` |
| Tools the model calls | `anton/tools.py` |
| WhatsApp wiring: journal everything, votes, events, recent photos, dispatch | `anton/hooks.py` |
| Voice notes to text: Groq, or `faster-whisper` in its own process | `anton/voice.py`, `anton/local_whisper.py` |
| Turns back into a conversation, rounds, reminders | `anton/loop.py` |
| Pages (`/g/`), their saves, the games' scores and picks, the T3 Code sign-in callback, `/health`, admin API (`/admin/*`) | `anton/web.py`, `anton/web/` |
| Each person's T3 Code: OAuth link, MCP calls, threads watched until they finish | `anton/agent.py` |
| GitHub with Anton's own account: repos, files, PRs, issues, commits; invitations, and which chat may read each private repo | `anton/github.py` |
| X accounts a chat watches: their new posts (FxTwitter, else vxTwitter) come back as a turn | `anton/watch.py` |
| Page screens: router (`app.js`), shared pieces (`ui.js`), built pages (`page.js`, `quiz.js`), roles (`config.js`), the group fund (`fund.js`, `fund.css`), games (`games.js` the menu, `game.js` what they share, `pixels.js` and `worlds.css` their pixel look, `dino.js`, `dino-scene.js`, `older.js`, `rather.js`), their cards (`older.json`, `rather.json`), Anton's face (`anton*.svg`). `web.py` replaces every `?v=` with a hash of that file and phones keep it for a year, so nobody bumps it; a new screen's script also goes in `index.html` as `modulepreload` | `anton/web/` |
| Bank notices to movements: amount, shop, date, category | `anton/bank.py` |
| Movements to a picture: payday, monthly payments, cash, split purchases, forecast | `anton/money.py` |
| Finance groups: mail intake, messages, page data, links, isolation | `anton/finance.py` |
| What Anton proposes about someone's money and how it follows what they accept | `anton/ideas.py` |
| How money and dates are written | `anton/wording.py` |
| Project channels: per-group focus, linked repos, default T3 project, no-mention routing, recurring live-session updates | `anton/project.py` |
| The captain's agent limits: what his laptops send, and the notice before each weekly reset | `anton/quota.py` |
| Bridge patch: messages handed to Hermes as they arrive, url buttons, group events, undecrypted messages, no sticker downloads nor link previews, shared history, group metadata, admin actions, pairing | `anton/bridge/` |
| Personality and skill (Spanish, what users read), the design of printable documents | `anton/soul/` |
| Words Anton uses for each thing, and the design skills agents follow here | `ux-writing.json`, `.agents/skills/` |
| Hermes home setup, on every boot | `anton/setup.py`, `deploy/` |
| Past failures replayed on a real model | `evals/` |

One Hermes home serves everything (no profiles), with one conversation per group (`group_sessions_per_user: false`).

Hermes stores each conversation's system prompt and tool definitions and reuses them for as long as the conversation
lives. `anton.setup` clears both on every boot, so a deploy's new skill and tools reach the groups already talking to
Anton, with what was said intact.

## Deploy (Coolify)

1. A new application from this repo (Dockerfile), with a persistent volume on `/opt/data`, port `8080` exposed and a
   domain (an `https://…sslip.io` one works).
2. Variables:

   | Variable | What |
   |---|---|
   | `ANTON_CAPTAIN` | the owner's WhatsApp number (country code, no «+») |
   | `ANTON_PUBLIC_URL` | the app's https domain |
   | `ANTON_ADMIN_KEY_SHA256` | the sha256 hex of a long random key you keep; `/admin/*` takes the key itself as a Bearer token |
   | `ANTON_PROVIDER`, `ANTON_MODEL` | the Hermes model provider and model, e.g. `deepseek` / `deepseek-flash` |
   | the provider's key | e.g. `DEEPSEEK_API_KEY` |
   | `ANTON_GITHUB_TOKEN` | optional: the token of Anton's own [GitHub](#github) account |
   | `GROQ_API_KEY` | optional and free: better and faster [voice notes](#voice-notes) |
   | `ANTON_TZ` | optional, default `America/Guayaquil` |

3. Pair the number: `POST /admin/pair {"number": "<Anton's number>"}` with the admin key returns an 8-character
   code. Type it on Anton's phone (WhatsApp → Dispositivos vinculados → Vincular con el número de teléfono). The
   gateway restarts with WhatsApp on. A device paired this way also receives the history a group admin shares when
   adding Anton. If a code expires before it is typed, call again: until the phone links, each call gives a
   fresh code.

   If the session stops connecting (WhatsApp drops a linked device left offline for weeks), the same call sets it
   aside as `session.old-<date>` and restarts the gateway without WhatsApp; call again for the code. `"force": true`
   re-links a session that still works, e.g. to gain shared history on an older link.

4. Name and photo: `POST /admin/profile` sets the number's WhatsApp name to Anton (or `{"name": "..."}`) and its
   photo to `anton/avatar.jpg`.

5. The captain's agent: `POST /admin/agent {"addresses": ["<T3 Connect address>", …]}` sets his computers, the preferred
   one first, and returns the T3 page where he approves Anton on each. One that is off gets its button by WhatsApp when
   it answers. After that «@anton lanza un hilo para…» runs in the first computer that answers. Anyone else links theirs
   from WhatsApp («@anton vincula mi agente <address>»).
   `POST /admin/agent/people {"people": ["<name>", …], "organization": "<GitHub organization>"}` sets who else may launch
   threads in the captain's computers, and the organization their threads must be for: the whole list each time, by the
   name Anton has seen them write with. A name that matches nobody or several people is refused with the matches. Those
   people run a coding agent with the captain's access, and once a thread is launched only its instructions keep it in
   that organization, so name only people he trusts.

6. Watches set by the captain without a WhatsApp message: `POST /admin/watch {"chat": "<group name>" or "captain",
   "account": "@thsottiaux", "about": "cuando anuncie un reset de los límites de Codex"}` with the admin key. The
   notices go to that group or to the captain's private chat.

7. The captain's agent limits: his laptops `POST /admin/usage {"limits": [{"agent": "Claude", "name": "Weekly",
   "used": 0.23, "resets_at": "<ISO 8601>", "read_at": "<ISO 8601>"}]}` with the admin key (`used` from 0 to 1). The
   newest reading of each limit wins; `GET /admin/status` shows them under `quotas`.

8. What Anton was asked to do as a group admin: `GET /admin/actions` with the admin key.

9. A group's fund: `POST /admin/fund {"chat": "<group name>", "treasurer": "<name> <number>", "monthly_fee": 25, "due_day": 5,
   "members": ["<name>", "<name> <number>", …], "public_debts": false, "start_month": "2027-02", "opening_balance": 130.5,
   "opening_debts": [{"person": "<name>", "amount": 25, "month": "2027-01"}]}` with the admin key. A later call changes only what
   it names; `members` adds people and `remove_members` takes them out. `next_fee` with `next_fee_from` schedules a new fee.
   A new opening balance, or a person's new opening debts, replace the earlier ones. People are charged from `start_month`,
   or from the current month without it.

10. Project channels set via Admin API: `POST /admin/project {"chat": "<group name or @g.us>", "name": "...", "focus":
    "...", "repos": ["owner/repo"], "t3_project": "...", "always_reply": true, "schedules": [{"kind": "daily", "time":
    "09:00", "focus": "...", "quiet_if_nothing": true}]}` with the admin key. `GET /admin/status` includes each group's
    project summary under `project`.

### On a volume another bot used

Anton can take over an existing Hermes volume to keep its linked number (e.g. the old Vinci/Comadre app). On the
first boot, `anton.setup` moves everything but the WhatsApp session and Hermes' runtime into `/opt/data/legacy-<date>/`
(nothing is deleted), so no old profile, plugin, cron, personality or conversation runs. A session linked before
Anton lacks the history-sharing flag only a new link declares: exported chats still work; `force` gains it.

## Develop

```bash
uv sync
uv run pytest        # the E2E: real Hermes gateway, stand-in WhatsApp bridge, scripted model
uvx ruff check .
```

### Evals

```bash
uv run python evals/run.py                                  # every case three times on Haiku, a few cents at list price
uv run python evals/run.py --only debt --save runs.json     # some cases, with what the model called and said
uv run python evals/run.py --ref origin/main --repeat 10    # the soul, skill and tools of another commit
uv run python evals/run.py --ref bug                        # each case on the commit before its fix
```

The E2E proves the code with a scripted model; this scores what a real one does with Anton's words. `evals/cases.json` holds
failures from real use, retold with invented people. Each one runs in Claude Code (`claude -p`, your own login) with
`SOUL.md`, `SKILL.md`, Anton's real tools over a throwaway database, and the context of a real turn; only WhatsApp, T3 Code,
GitHub and Hermes' own tools are stand-ins. `must` and `never` check the tool calls and the reply with regular expressions.

- To edit a case, change its message, what was said before or its checks. To add one, copy another; `fix` names the commit
  that fixed it.
- Cases with `"holdout": true` are never used to tune a prompt: only their score is shown. A change that raises the tuning
  score and lowers that one is taken back.
- Production runs another model behind Hermes, so a pass here is a good sign, not proof. GitHub's checks do not run this.

### Playground

```bash
uv run python -m playground.server   # http://127.0.0.1:8790
```

The real gateway with the anton plugin on the E2E's stand-in WhatsApp bridge, with DeepSeek as the model
(`DEEPSEEK_API_KEY` in `~/.config/anton/playground.env`). The page is a WhatsApp-like chat: write as any member in any
group or in private, add or remove Anton, share history or send an exported chat, vote in its polls and open its pages
in a phone frame. Beside it: every model call with its tools, tokens and time; what Anton keeps for the chat; its
SOUL.md and SKILL.md to edit and apply; answers to the same message side by side; 👍/👎 notes saved to
`playground/.data/feedback.jsonl`; a clock to move forward (`anton/clock-shift` in its home); and scenarios that replay
what people sent in a fresh world. Nothing reaches the real number. A T3 Code linked there is real: its sign-in comes
back to the local Anton (`ANTON_AGENT_CALLBACK`), and its threads run on that computer.
