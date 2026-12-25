# Personal Expense Tracker

A private, offline, single-user personal finance app for Windows built with **Python, Flask, SQLite (`sqlite3`), HTML, CSS, vanilla JavaScript, and locally bundled Chart.js**. No React, Node.js, cloud, CDN, or login required.

## Quick Start (Windows)

1. Install [Python 3](https://www.python.org/downloads/) and tick **Add Python to PATH**.
2. Download this repo (**Code → Download ZIP**) and extract it.
3. Open a terminal in the folder and run:
   ```powershell
   python -m pip install -r requirements.txt
   python app.py
   ```
4. Open http://127.0.0.1:5000

After installing, you can also double-click `Launch Expense Tracker.bat`. To create a desktop-style shortcut, run `python create_shortcut.py`.
```

## Features

- **Quick Entry (always at top)**: Type `"10 tea"`, `"100 auto cash yesterday"`, or `"₹1,250.50 coffee 2d"`. Shows an editable confirmation preview and automatically learns categories from past entries.
- **Full Expense Form**: Amount, name, category, account, date, and note. Edit, delete, search, and filter.
- **Accounts**: Cash, UPI, Bank, and custom accounts with opening balances, inflows (add money), and transfers (never counted as spending). Link **UPI → Bank** so balances share one pool and money is never double-counted.
- **Dashboard**: Total net balance, Today / Week / Month spending totals, Budget left, local Chart.js spending trend (`7D` / `14D` / `30D`) and category doughnut charts, plus an inline Expenses Ledger.
- **Calendar**: Monthly heatmap with daily totals; click any day to view expenses, add entries for that date, and save day notes.
- **Budgets**: Monthly overall and per-category limits, **Copy from last month**, and automatic alerts at **80%** (amber) and **100%+** (red).
- **Lent / Borrowed**: Track money lent or borrowed with optional due dates and partial repayments (`open` → `partial` → `settled`). Never counted as spending.
- **To-do Expenses**: Upcoming bills with due dates, optional monthly repeat (handles month-end cleanly), and one-click **Mark Paid** (creates the expense and advances repeating due dates).
- **Searchable Notes**: Unified search across expense notes and calendar day notes.
- **Windows Reminders & Startup**: Silent background script (`background/launcher.pyw`) starts at login, avoids duplicate instances (named mutex), and shows native Windows toast notifications once per item per day (deduplicated via `notifications_log`). Toggle on/off in **Settings & Backup**.
- **Backups, Restore & CSV Export**: Safe online SQLite daily auto-backup, manual backup creation, download, integrity-verified restore (with pre-restore safety snapshot), and Excel-ready UTF-8 CSV export (with formula-injection protection).
- **Financial Themes**: Switch between **Forest Reserve**, **Bullion Vault**, **Terminal Slate**, and **Copper Mint** from the sidebar. Saved locally in SQLite.

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| `/` or `Ctrl+K` | Focus quick-entry bar |
| `Enter` | Preview / confirm quick entry |
| `Esc` | Close quick-entry preview |
| `N` | Open full Add Expense form |
| `1` – `9` | Switch sidebar pages (Dashboard → Settings) |

## Local Storage & Security

- All data is stored strictly inside `%LOCALAPPDATA%\ExpenseTracker\` (`expenses.db`, `.secret_key`, `backups\`, `app.log`, `server.log`).
- Database is created on first run and never reset on restart.
- Money is stored as **integer paise** and displayed in Indian `₹` format.
- Bound exclusively to `127.0.0.1:5000` with `debug=False`.
- Session CSRF protection (`X-CSRF-Token` / hidden form token), parameterized SQL queries, input validation, strict `Content-Security-Policy` (`script-src 'self'`, zero CDNs), and formula-safe CSV export.

## Project Structure

```text
app.py                      # Entry point (127.0.0.1:5000, debug=False)
config.py                   # Paths (%LOCALAPPDATA%\ExpenseTracker) & defaults
create_shortcut.py          # Creates Windows clickable .lnk shortcut
background/
  launcher.pyw              # Silent single-instance runner + reminder loop
  reminders.py              # Due scanner, deduplication, Windows toast alerts
  startup.py                # Windows Startup folder toggle (no admin rights)
expense_tracker/
  __init__.py               # App factory, CSRF, CSP, auto daily backup hook
  db.py                     # SQLite schema & connection management
  backup.py                 # Online backup, verified restore, CSV export
  quick_parse.py            # Natural-language parser & category learning
  models/                   # accounts, expenses, budgets, debts, todos, notes, settings
  routes/                   # Blueprints for all pages and JSON APIs
  templates/                # Jinja2 templates & offline SVG icons
  static/                   # style.css, app.js, local chart.umd.min.js, app_icon.ico
tests/                      # Automated pytest suite (isolated temp DBs)
```

## Running Tests

```powershell
python -m pytest -v
```
