# Outreach Queue

**A small, self-hosted tool for teams who do LinkedIn outreach together.**
Import a list of people, split it across your team, let Claude add one personal line to your template for each
person, and give every teammate a simple daily queue of ready-to-send messages.

It never logs in to LinkedIn and never sends anything by itself. A person reads every message and sends it from
their own account. That keeps your team's LinkedIn accounts safe, and keeps the messages human.

```
 Admin                                     Each sender (private link, no password)
 ─────                                     ──────────────────────────────────────
 1. Add senders (e.g. 5 teammates)         Hi Anna 👋                 3 sent today · limit 20
 2. Import leads from a CSV  ──split──▶    ┌───────────────────────────────────────────┐
 3. Pick templates                         │ Maya Example · Head of Growth, Northwind  │
 4. "Write drafts" (Claude adds a          │ Hi Maya, saw your panel on B2B onboarding │
     personal line per lead)               │ …                                         │
 5. Watch sent / replied on the dashboard  │ [Copy & open profile] [Mark sent] [Skip]  │
                                           └───────────────────────────────────────────┘
```

---

## Contents

- [Features](#features)
- [Use it responsibly](#use-it-responsibly)
- [Install](#install): [with Docker](#option-a-docker-recommended) or [with Python](#option-b-python-without-docker)
- [Configure](#configure)
- [First-time setup (admin)](#first-time-setup-admin)
- [Daily routine (senders)](#daily-routine-senders)
- [Lead CSV format](#lead-csv-format)
- [Templates](#templates)
- [Claude personalisation and cost](#claude-personalisation-and-cost)
- [Sharing it with your team (hosting)](#sharing-it-with-your-team-hosting)
- [Backups, updates and data](#backups-updates-and-data)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [License](#license)

---

## Features

- **Any number of senders.** Each gets a private link to their own queue, with no account or password to manage.
- **Even split.** Imported leads are spread across active senders automatically. Duplicates (same profile URL) are
  skipped, so nobody is messaged twice. You can reassign any lead by hand.
- **Templates with placeholders:** `{first_name}`, `{last_name}`, `{company}`, `{role}` and `{custom_line}`.
- **One personal line per person, written by Claude** from the lead's role, company and your notes. It never
  invents facts. Optional: without an API key, drafts use the template alone and senders add their own line.
- **Two kinds of outreach:** messages to existing connections, and connection-request notes. Notes have a live
  character counter and are held to LinkedIn's 300-character limit.
- **Daily limit per sender** (default 20), enforced by the app.
- **Follow-up reminders.** Sent messages with no reply after N days (default 5) show up as "follow-up due".
- **Dashboard** with sent, replied and reply rate per sender, plus a **CSV export** of everything.
- **Simple to run:** one Python process and one SQLite file. Runs anywhere Docker or Python runs, with light and
  dark mode and a layout that works on phones.

## Use it responsibly

- **LinkedIn's User Agreement forbids bots and automated messaging.** This tool is designed so that sending stays
  manual: a person opens the profile, pastes, and clicks Send. Don't modify it to send automatically. That is what
  gets accounts restricted.
- **Keep volumes human.** Around 20 thoughtful messages per person per day is a sensible ceiling. LinkedIn also caps
  weekly connection requests (roughly 100–200 per week, depending on the account).
- **Personal data.** Your lead list is personal data. If you or your leads are in the EU/UK, GDPR applies: have a
  legitimate reason to contact people, store only what you need, and delete leads who ask. The database stays on
  your own server. The only thing sent elsewhere is lead details sent to the Claude API when you write drafts.
- **Read before you send.** Claude's line is a suggestion. Edit it whenever it isn't right.

---

## Install

You need **either** Docker **or** Python 3.10+. Docker is easiest if you're not a developer.

### Option A: Docker (recommended)

1. **Install Docker Desktop** from <https://www.docker.com/products/docker-desktop/> and start it.
2. **Download this project.** Either click **Code → Download ZIP** on GitHub and unzip it, or run:
   ```bash
   git clone https://github.com/Sanjailenin/outreach-queue.git
   ```
   ```bash
   cd outreach-queue
   ```
3. **Create your settings file** and set a password (see [Configure](#configure)):
   ```bash
   cp .env.example .env
   ```
   Open `.env` in any text editor and change `ADMIN_PASSWORD`. Add your `ANTHROPIC_API_KEY` if you have one.
4. **Start it:**
   ```bash
   docker compose up -d
   ```
5. Open **<http://localhost:8000>** and log in with your `ADMIN_PASSWORD`.

To stop it: `docker compose down`. Your data is kept in a Docker volume and is still there next time.

### Option B: Python (without Docker)

1. Make sure you have **Python 3.10 or newer**: `python3 --version`. If it's older, install a current version
   from <https://www.python.org/downloads/>.
2. Download the project (step 2 above), then in the project folder:
   ```bash
   python3 -m venv .venv
   ```
   ```bash
   source .venv/bin/activate
   ```
   (Windows: `.venv\Scripts\activate`)
   ```bash
   pip install -r requirements.txt
   ```
3. Create your settings file: `cp .env.example .env` (Windows: `copy .env.example .env`), then edit it.
4. Start it:
   ```bash
   python app.py
   ```
5. Open **<http://localhost:8000>**.

Your data is stored in the `data/` folder.

## Configure

All settings live in the `.env` file. Only `ADMIN_PASSWORD` is required.

| Setting | Default | What it does |
|---|---|---|
| `ADMIN_PASSWORD` | *(required)* | Password for the admin pages. Use something long. |
| `ANTHROPIC_API_KEY` | *(empty)* | Turns on Claude-written personal lines. Get a key at <https://platform.claude.com/>. |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Claude model used for the personal line. |
| `CLAUDE_EFFORT` | `low` | How much the model thinks (`low`, `medium`, `high`). `low` is plenty for one sentence. |
| `CLAUDE_FALLBACKS` | `default` | If the model declines a request, the API retries on a fallback model. Set `off` if you choose a model that doesn't support this. |
| `FOLLOWUP_DAYS` | `5` | Days after sending before a lead shows as "follow-up due". |
| `PORT` | `8000` | Port the app listens on. |
| `HOST` | `127.0.0.1` | `127.0.0.1` means only this computer can open it. Use `0.0.0.0` to allow your network. (Docker always uses `0.0.0.0` inside the container.) |
| `DATA_DIR` | `./data` | Folder for the SQLite database. |
| `SECRET_KEY` | *(auto)* | Signs login cookies. Generated and saved automatically; set it yourself only if you run several copies. |

Restart the app after changing `.env` (`docker compose up -d` again, or stop and rerun `python app.py`).

---

## First-time setup (admin)

1. **Add senders** (Senders page): one per person whose LinkedIn account will send messages, with a daily limit.
2. **Import leads** (Leads page): upload a CSV (format [below](#lead-csv-format)), or paste CSV text. Try
   `static/sample_leads.csv` first to see how it works. Leads are split evenly across senders.
3. **Check your templates** (Templates page): two are included, one for messages and one for connection notes.
   Replace the `[bracketed]` parts with your own words.
4. **Write drafts** (Dashboard): choose a template for each kind and press **Write drafts**. With an API key,
   Claude writes the personal line for each lead. The page shows progress, which takes about 2–5 seconds per lead.
5. **Send each teammate their private link**: **Copy link** on the Dashboard or Senders page. Anyone with the link
   can see that sender's queue, so share it privately (DM, not a public channel). If a link leaks, press
   **New private link**.

Add more leads at any time: import again, then press **Write drafts** for just the new ones.

## Daily routine (senders)

Open your private link. You'll see up to your daily limit of drafts, then for each one:

1. Read the draft and edit it if you want.
2. Press **Copy & open profile**. The message is copied and the person's LinkedIn profile opens in a new tab.
3. On LinkedIn, click **Message**. For a connection request, click **Connect → Add a note**. Paste and send.
4. Come back and press **Mark sent**. Use **Skip** for anyone you'd rather not contact.

When someone replies, press **They replied** under *Sent, waiting for a reply*. After a few days without a reply,
people appear under **Follow-ups due**. Send a short nudge on LinkedIn, then press **I followed up**.

## Lead CSV format

A CSV file with a header row. Column names are flexible (case doesn't matter):

| Column | Also accepted | Required | Example |
|---|---|---|---|
| `profile_url` | `linkedin_url`, `linkedin`, `url`, `profile` | **yes** | `https://www.linkedin.com/in/maya-example` |
| `first_name` | `firstname`, `first` | recommended | `Maya` |
| `last_name` | `lastname`, `surname` | | `Example` |
| `name` | `full_name` | instead of first/last | `Maya Example` |
| `company` | `organization`, `company_name` | recommended | `Northwind Analytics` |
| `role` | `title`, `job_title`, `position`, `headline` | recommended | `Head of Growth` |
| `notes` | `context`, `personalization` | helps a lot | `Spoke on a panel about onboarding` |
| `type` | `kind` | | `message` (already connected, the default) or `connection` (new request) |

Rows without a LinkedIn URL are skipped, and so are people already in the list. Excel users: **File → Save As →
CSV UTF-8**.

The **notes** column is where personalisation comes from: where you met, a post they wrote, a shared interest.
Claude only uses what you give it, so better notes give better lines.

## Templates

Placeholders are replaced per person:

| Placeholder | Becomes |
|---|---|
| `{first_name}` / `{last_name}` | the lead's name |
| `{company}` / `{role}` | from the CSV |
| `{custom_line}` | the one sentence Claude writes (empty without an API key) |

Example message template:

```
Hi {first_name},

{custom_line}

I'm building a tool for growth teams at companies like {company} and would value 15 minutes of your
perspective. Open to a quick call next week?

Best,
Sam
```

Example connection note (must stay under 300 characters once filled in):

```
Hi {first_name}, {custom_line} Would love to connect.
```

## Claude personalisation and cost

When you press **Write drafts**, the app sends each lead's name, role, company and notes, plus your template, to the
Claude API and asks for one sentence. The prompt tells Claude to use only the facts given and never invent
anything, and the sentence is dropped into `{custom_line}`.

- **Model:** `claude-opus-5-5` by default, at `low` effort. Change it with `CLAUDE_MODEL`.
- **Cost:** each lead is one short request (well under a few thousand tokens), so 100 leads typically cost a few US
  dollars or less. See current prices at <https://claude.com/pricing> and track spend in the Claude Console.
- **Failures:** if a request fails (bad key, rate limit, network), the lead shows under *drafts failed* on the
  Dashboard with the reason, and **Retry failed drafts** tries again.
- **No key?** Everything still works. Drafts are made from the template, and senders write the personal sentence
  themselves.

## Sharing it with your team (hosting)

Senders need to reach the app from their own computers. Pick one:

1. **Same office or network.** Run it on one computer with `HOST=0.0.0.0`. Teammates open
   `http://<that-computer's-IP>:8000`. That computer must stay on during the day.
2. **A small cloud server** (best for remote teams). Any host that runs Docker works, such as a $5/month VPS
   (Hetzner, DigitalOcean, Lightsail) or a container platform (Railway, Render, Fly.io). Requirements:
   - run the `Dockerfile` (port `8000`),
   - set `ADMIN_PASSWORD` (and `ANTHROPIC_API_KEY`) as environment variables,
   - attach a **persistent volume at `/data`**. Without it, you lose your data on every redeploy.
   - **Use HTTPS.** Most platforms do this for you. On a plain VPS, put Caddy or nginx in front.
3. **A quick tunnel** from your laptop (handy for a trial): e.g. Cloudflare Tunnel or ngrok forwarding to
   `localhost:8000`. The link only works while your laptop is on.

Always use HTTPS when the app is reachable from the internet: the private links and admin login travel over it.

## Backups, updates and data

- **Back up:** everything is in one file, `outreach.db`.
  - Docker: `docker compose cp outreach-queue:/data/outreach.db ./backup.db`
  - Python: copy `data/outreach.db`.
- **Export:** the Dashboard's **Download everything as CSV** gives a spreadsheet of all leads and their status.
- **Update to a newer version:** `git pull`, then `docker compose up -d --build` (or
  `pip install -r requirements.txt` and restart). Your data is kept.
- **Delete everything:** `docker compose down -v` (removes the data volume), or delete the `data/` folder.

## Troubleshooting

| Problem | Fix |
|---|---|
| "One setting is missing" page | Set `ADMIN_PASSWORD` in `.env` and restart. |
| `docker compose` says `.env` not found | Run `cp .env.example .env` in the project folder. |
| Port 8000 already in use | Set `PORT=8080` in `.env`, and for Docker change `"8000:8000"` to `"8080:8000"` in `docker-compose.yml`. |
| Drafts failed with `AuthenticationError` | Your `ANTHROPIC_API_KEY` is wrong or has no credit. Fix it, restart, then **Retry failed drafts**. |
| Drafts failed with `RateLimitError` | Too many requests at once for your API tier. Press **Retry failed drafts** after a minute. |
| Drafts failed with `BadRequestError` after changing `CLAUDE_MODEL` | Set `CLAUDE_FALLBACKS=off`, and `CLAUDE_EFFORT` to a level that model supports. |
| "Copy" doesn't copy | Browsers limit clipboard access on plain `http://` sites other than localhost. Serve over HTTPS, or copy the text by hand. |
| A sender's link shows "Page not found" | The link was replaced, or the sender was paused or removed. Copy the current link from the Senders page. |
| `python app.py` fails on install | You need Python 3.10+. Check with `python3 --version`. |

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
```
```bash
pip install -r requirements-dev.txt
```
```bash
python -m pytest
```

The project is deliberately small, with no build step and no JavaScript framework:

| File | What's in it |
|---|---|
| `app.py` | Flask routes for admin pages, sender queue and CSV import |
| `db.py` | SQLite schema and queries |
| `personalize.py` | Template filling and the Claude call, run in a background thread |
| `templates/` | Jinja HTML pages |
| `static/` | CSS, a little vanilla JS, sample CSV |
| `tests/` | pytest suite (no real API calls) |

Contributions are welcome. Please keep the core principle: **a human sends every message**. Pull requests that
add automated sending, browser automation of LinkedIn, or scraping won't be accepted.

## License

[MIT](LICENSE). Use it, change it, share it.

This project is not affiliated with or endorsed by LinkedIn.
