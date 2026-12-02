# FinTrack — Personal Finance Manager

Your original project, with a new UI, fully dynamic data, and a working AI assistant.
Same database (`instance/finance.db`), same tables, same API routes — nothing was rebuilt from scratch.

## Run it locally (2 minutes)

**Windows:** double-click `run.bat`
**Mac / Linux:** `./run.sh`

Or manually:
```bash
python -m venv venv
venv\Scripts\activate          # Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
python app.py
```
Open **http://127.0.0.1:5000** — the Flask server serves both the website and the API, so there is
nothing else to start and no Render/Netlify URL to change.

**Logins already in your database:** `demo@fintrack.com` / `Demo@1234` (all your original 2024 data is there).
Your second account (`hello@1234`) is also preserved; use whatever password you originally set.

## What changed

| Area | Before | Now |
|---|---|---|
| UI | Old dark theme | New "calm cockpit" design, dark/light theme, mobile friendly, floating AI button |
| Data | Read-only random sample data | **Add / edit / delete** income, expenses, investments with ANY category, source, type, date or year |
| Years | Hard-coded 2024/2025 | Year picker is **built from your data** (add a 2027 entry and 2027 appears) |
| Output | Fixed charts | Every KPI, chart, table and insight is recomputed live; friendly empty states when there is no data |
| Bulk data | — | **CSV import** (auto-detects columns, many date/amount formats) and CSV export |
| AI | — | Chat assistant that answers from *your* numbers and can add entries from plain English |
| Hosting | Hard-coded Render URL | Same-origin `/api` (works anywhere); `gunicorn app:app` for deployment |

Your existing data and the sample-data behaviour for new sign-ups are unchanged (sign-up has a checkbox to skip it,
and **Import / Export → Delete all my data** gives a clean slate).

## The AI assistant (✦ button)

It works out of the box with a **built-in analyst** (no key, no internet): summaries, top categories, spending on a
category or month, saving tips, portfolio review, "how long to save ₹2 lakh", etc.

For full conversational AI, copy `.env.example` to `.env` and set ONE of:

```
ANTHROPIC_API_KEY=sk-ant-...        # Claude   (model via AI_MODEL, default claude-sonnet-5-5)
# or any OpenAI-compatible API:
OPENAI_API_KEY=...                  # OpenAI, xAI/Grok, Groq, Ollama ...
OPENAI_BASE_URL=https://api.openai.com/v1
AI_MODEL=gpt-4o-mini
```
Restart the server. The badge in the chat header shows `CLAUDE`, `AI MODEL` or `BUILT-IN`.
If the AI service is unreachable, the bot automatically falls back to the built-in analyst.
Keys stay on the server and are never sent to the browser.

**Add data by chatting** (works in every mode):
- `add expense 450 coffee yesterday`
- `I earned 50k from freelance`
- `invested 2 lakh in nifty etf on 2025-03-02`
- `record expense of Rs. 2,300 for electricity bill on 5 march`

## CSV import format

Upload on the **Import / Export** page. Column names are matched flexibly (date, amount, category/source/name,
type…). A mixed file needs a `type` column with `income`, `expense` or `investment`; otherwise pick the file type
in the dropdown. Click **Download sample template** for an example. Accepted dates: `2025-03-04`, `04/03/2025`,
`4 Mar 2025`…; amounts like `₹12,500` are fine.

## Project layout
```
app.py            Flask server: models, API (CRUD, analytics, import/export), serves the site
ai_bot.py         AI assistant (Claude / OpenAI-compatible / built-in local analyst / chat commands)
static/           index.html · style.css · script.js · chart.umd.min.js (bundled, works offline)
instance/         finance.db  ← your data (back this file up)
requirements.txt  .env.example  run.bat  run.sh
```

## Deploying later
`pip install -r requirements.txt` then `gunicorn app:app`. Set `SECRET_KEY` to a long random value, and
`DATABASE_URL` if you want PostgreSQL. Only `/` and `/static/*` are public; source files and the database are never served.

## Notes
- Income "growth %" is now computed live (month-over-month) instead of a stored random number, so it stays correct when you add or edit entries.
- Net worth = (income − expenses − invested) + current portfolio value — same formula as before.
