# Patrimony

![Patrimony logo](public/logo.png)

**Patrimony — Data Sovereignty.** Personal, self-hosted wealth dashboard:
see your entire financial picture in one place — assets (cash, savings,
stocks, real estate, crowdfunding, crypto, precious metals…) *and* debts
(real-estate and vehicle loans) — track its evolution over time, without
handing your financial data to a third party.

Multilingual UI (FR / DE / LU / EN), feedback-driven.

## Live demo

A public instance with **fictional data** (one account per main asset
class, multi-year history) is hosted for review:

**https://patrimony.cloudfr.net**

- Login: `demo`
- Password: `patrimony-demo-2026`

> The demo runs isolated public demo data only. For your real financial data,
> self-host the app on your own private network (see Configuration below).

## Features

- **8 asset classes** (customizable later): current accounts, savings,
  stocks & life insurance, real estate, crowdfunding, crypto, precious
  metals, other
- Per-asset **cost basis** and **valuation history** (manual one-click
  updates, or **automatic market prices**: stocks/ETFs via Yahoo Finance,
  crypto via CoinGecko — symbol + quantity, monthly history backfill)
- **Transactions** per asset (deposits, withdrawals, income, expenses):
  they become the source of truth for the invested cost
- **Monthly review**: month-by-month balance sheet on the Evolution page,
  explaining the change in net worth — deposits, withdrawals, income and expenses, market and FX
  effects, and debt movement — with comparisons against the previous month
  and the same month last year, a detailed view of the underlying
  transactions, and amounts masked in discreet mode (percentages stay
  visible). The opening and closing balances use the accounts open on each
  date. Transfers made before a closure, including on the closing day, still
  count. Each foreign currency flow uses the rate available on its date.
  The FX effect covers the opening balance for the whole month and each
  flow from its date to month end. Market changes use the closing rate.
  Changes the data cannot attribute (cash accounts moving without
  a matching operation, operations recorded without an updated value, a
  first valuation with no starting balance) are shown as an "unexplained
  change" instead of being absorbed by the market effect, with the
  accounts to check; unusually large market moves are flagged too
- **Data reliability**: per-account freshness score weighted by its value —
  stale, missing and manual vs automatic accounts with their last-update
  dates, plus a "to verify" list (missing exchange rates, stale prices,
  suspicious jumps, missing acquisition cost), exposed via
  `GET /api/reliability`. It also explains figures that differ between pages
  and lists the estimates with their limits; every page of amounts shows the
  source and dates of its values
- **Wealth goals**: target amount and date, accounts counted (debts
  optional), progress tracking, prudent/central/favourable/observed-pace
  scenarios with stated assumptions, required monthly saving and FIRE
  integration, exposed via `GET/POST/PUT/DELETE /api/goals` and included
  in export/import
- **Household cash flow**: income, expenses and loan repayments of the
  household (yourself, or the whole family in the admin's family view) —
  the next 12 months from recurring rules and the loan schedules, the last
  12 months from recorded operations, savings capacity, savings rate, debt
  ratio, per-member breakdown, loans ending soon and a warning when a
  recurring expense duplicates a loan repayment, exposed via
  `GET /api/household`
- **Planned vs actual**: the planned recurring income, expenses and loan
  repayments of the last 3, 6 or 12 months matched one by one with the
  recorded operations — on plan, different amount, missing, not due yet or
  not tracked — with the monthly gap on income, outgoings and savings,
  operations nobody planned, and a one-click update of a rule whose amount
  no longer matches reality, exposed via `GET /api/reconcile`
- **Target allocation**: desired split of gross wealth by asset class
  (classes such as the main home can be left out of the base), gap to the
  target per class in points and euros with a tolerance band, overall
  drift, a suggested split of new money that reduces the gaps without
  selling anything, and the split over the last 24 months; a separate
  household target in the admin's family view, exposed via
  `GET/PUT /api/allocation`
- **Big life events simulation**: "what if" scenarios built from up to 10
  events (property purchase with its loan, birth, job loss, inheritance,
  retirement, any other one-off or monthly change), compared month by
  month with the current trajectory: net worth gap at the horizon (also in
  today's euros), financial independence date, lowest point of financial
  savings and first month in the red, peak debt ratio, monthly savings
  capacity, the effect of each event and on each tracked goal; starts from
  your real data (assets, loans, recurring rules) with every assumption
  editable; scenarios can be saved (included in export/import and
  protected vaults), exposed via `GET /api/events/simulate` and
  `/api/events/scenarios`
- **Fee analysis**: what your investments cost each year, account by
  account — management fees of the wrapper or contract, ongoing charges of
  the funds held, fixed fees (custody, account, card) and the fees actually
  recorded over 12 months (brokerage and other "fee / expense" operations,
  crowdfunding platform fees, gas of crypto wallets) — with the effective
  rate and a low / medium / high level, the breakdown by type, the fees
  recorded each month, an estimate of the fees already paid, and their
  long-term impact: growth lost over 10, 20 or 30 years with compounding,
  and what you would keep if your percentage fees were cut to 0.5 %;
  exposed via `GET /api/fees` and `PUT /api/fees/accounts/{id}`
- **Anomalies dashboard**: one list, most serious first, of everything that
  looks wrong in the data and in the wealth — missing, outdated or
  future-dated valuations, outdated exchange rates and prices, frozen values
  on listed accounts, unexplained changes in the monthly review, suspicious
  jumps, duplicate operations, conflicting valuations and accounts with the
  same name, negative values, future-dated operations, closed accounts not
  emptied, loans above the amount borrowed, missing planned payments, rules
  to adjust, large unplanned expenses, high or unknown fees and allocation
  out of its band — each with what to do and a link to the page that fixes
  it; an anomaly can be marked as normal (kept in export/import and
  protected vaults); exposed via `GET /api/anomalies` and
  `POST /api/anomalies/ignore`
- **Alerts**: a counter on « Alertes » and a banner as soon as something
  needs attention — anomalies (at the minimum severity you choose), upcoming
  due dates (quarterly or yearly income/expense rules, lease ends,
  crowdfunding repayments and late projects, goal dates and goals behind
  schedule) and allocation drift; optional browser notification while the
  app is open, and optional push to a notification address (ntfy, Gotify /
  JSON or Discord webhook) sent by the server at most once an hour with only
  the new alerts — nothing leaves the app when it is empty, never for
  protected accounts; settings in Settings → Alerts; exposed via
  `GET /api/alerts`, `POST /api/alerts/read`, `POST /api/alerts/dismiss`,
  `GET|PUT /api/alerts/prefs` and `POST /api/alerts/test`
- **Stress tests**: what happens to your wealth if markets fall or interest
  rates rise — an instant shock per asset class (stocks, crypto, real
  estate, crowdfunding, precious metals…) and a rate rise applied to the
  loans you tick as variable-rate, with five ready-made scenarios sized on
  past episodes (2008-like crash, March 2020 flash crash, 2022 rate rise,
  property crisis, crypto winter) or your own; shows net worth before and
  after by class and by account, new loan repayments and extra interest,
  debt ratio, properties whose loan would exceed their value, months of
  expenses covered by cash, and how long it would take to get back to
  today's net worth; exposed via `GET /api/stress`
- **Tax forecast** (page « Fiscalité »): the French and Luxembourg tax for
  the current calendar year on what is already entered — dividends,
  interest (savings, crowdfunding platforms), rents (leases module and
  property accounts) and gains on this year's withdrawals from securities,
  PEA, life insurance and crypto accounts (proportional gain share, taxed by
  the existing tax engine at the withdrawal date) — plus a forecast to
  31 December with the recurring income and lease rents still to come.
  Flat tax or progressive-scale option (France), micro-foncier, life
  insurance annual allowance, crypto €305 threshold, LU 50 % dividend
  exemption + €1,500 exempt band, RELIBI 20 %. Rents are net of expenses and loan interest outside
  micro-foncier; salaries are estimated on the household scale once the annual
  taxable salary is entered (French shares, Luxembourg tax class). Rules for
  2026 and 2027, with a warning on everything not officially confirmed. Shows
  what is left out (PEA/life insurance income, accounts without a tax
  country).
  Behind the same consent wall as the per-asset estimate; exposed via
  `GET /api/tax-forecast`
- **Annual PDF report** (button on the Evolution page, pick the year): an
  end-of-year « Bilan patrimonial » in French — net worth at the start and
  end of the year, where the change comes from (deposits, withdrawals,
  expenses, income, market, FX, debts, unexplained), split by asset class,
  month by month, accounts that moved the most; household cash flow (income,
  expenses, invested savings, per month and per member); fees (annual cost,
  fees seen over 12 months, by type and by account, long-term shortfall);
  goals (progress, status, required monthly saving). Follows the family /
  member view; the current year stops at today. Built by a small built-in
  PDF writer, no extra dependency; exposed via
  `GET /api/report/annual?year=YYYY`
- **Passive income tracking**: recurring rules (monthly/quarterly/yearly/
  custom), 12-month expected-income calendar, actual income chart
- **Index comparison**: S&P 500, Nasdaq, MSCI World, STOXX 600, CAC 40,
  Livret A — real monthly levels, annualized performance, and a simulation
  of your actual deposits reinvested in each index
- **Multi-currency**: assets can be held in EUR, USD, CHF, GBP, JPY, CAD
  or AUD — totals are converted to EUR with **ECB reference rates** (daily
  refresh + full history backfill; manual rate override per asset; a
  missing rate is flagged, never guessed)
- **Loans**: real-estate and vehicle loans — remaining balance, monthly
  payment (insurance included), interest still to pay, estimated end date,
  amortization schedule and curve; equity (value − debt) shows on the
  asset line, with a debt box on the dashboard
- **Rentals & total cost of ownership**: per-property rental tracking
  (expected vs received over a rolling 12 months, occupancy, gross / net /
  net-of-loan yields) and full cost tracking for properties and vehicles,
  fed by transaction imputation
- **Crypto wallets**: EVM wallet addresses are scanned for token balances
  (market prices via DefiLlama — staking tokens such as stETH are valued
  at market price); per-wallet cards, monthly history, automatic refresh
  (opt-out)
- **Crowdfunding tracking**: real-estate crowdfunding projects (Bricks.co,
  La Première Brique) — imported operations, computed indicators (accrued
  interest, payment delays, royalty contracts), platform balances, history
  curve; estimate of the probable loss on late projects, with adjustable
  rates per length of delay (never deducted from net worth)
- **Simulators**: capital projection, FIRE study (with an optional
  Monte-Carlo bootstrap run on real index history) and annuity simulation
- **Tax estimates** (« if I liquidated today »): per-asset estimates under
  French or Luxembourg rules from **versioned grids** — a new tax year is
  a new grid, an uncovered year is refused — with the assumptions and
  warnings shown next to every figure. Descriptive by design: they show
  what the rules say, they do not tell you what to do. Disabled by default
  behind a consent screen.
- **Net worth dashboard**: total vs invested, net gain, per-class
  allocation donut, debt box, stacked 12-month → 10-year evolution chart,
  and per-module performance charts (stocks & insurance, loans, rentals,
  crypto, crowdfunding)
- **Discreet mode**: hide amounts, keep shares (chart switches to index 100)
- **Family mode** (admin): members with their own dashboard. Two member
  modes: *standard* (admin may reset the password and sees a consolidated
  family view) and *protected* (admin sees nothing: totals are hidden and
  reset is impossible by design — deletion only)
- **Encrypted vaults for protected accounts**: data is sealed with the
  member's own password in the browser (PBKDF2-600k + AES-256-GCM,
  WebCrypto). The server only stores an encrypted blob — **at rest**,
  unreadable without the password, even by the admin. A lost password means
  the vault is lost. While a vault is *unlocked*, its key lives in server
  memory only (never on disk); vaults auto-lock after 30 min of inactivity
  (`VAULT_IDLE_MIN`, `0` disables).
- Auth (cookie session, pbkdf2), password change, JSON backup / restore
- Demo dataset (`SEED_DEMO=1`) for evaluation
- Passwords: minimum **12 characters**
- **Installable PWA** (manifest + service worker, https or localhost):
  offline shell, static assets cached and version-busted per release; the
  API is deliberately never cached (freshness + personal data at rest)
- **« Patrimony Capture » browser extension** (MV3, in `extension/`):
  right-click any selected amount on any site → send a valuation to your
  instance via a personal API token. No credentials, no content scripts;
  token hashed at rest and revocable. See `extension/README.md`

## Stack

- Backend: Python FastAPI + SQLite (stdlib, zero ORM)
- Frontend: vanilla JS + Chart.js (single HTML file)
- Deploy: Docker — private LAN compose + Traefik demo compose

## Configuration

| Env var | Default | Description |
|---|---|---|
| `PORT` | `8020` | HTTP port |
| `TZ` | `Europe/Paris` | Time zone that decides the current day, month and tax year (scheduled refreshes and backups always use Paris time) |
| `ADMIN_USER` | `admin` | Login username (seeded on first boot) |
| `ADMIN_PASSWORD` | — (LAN) / `change-me` (démo) | Mot de passe admin (obligatoire sur LAN, requis au premier lancement) — le serveur refuse de démarrer avec `change-me` hors démo |
| `COOKIE_SECURE` | `0` | Set to `1` behind HTTPS (CSRF check then also requires an `https://` Origin) |
| `TRUSTED_ORIGINS` | — | Extra full origins accepted by the CSRF check, comma-separated (only needed when a reverse proxy rewrites `Host`); must be `https://` when `COOKIE_SECURE=1`, invalid entries are ignored with a warning |
| `BIND_ADDR` | `0.0.0.0` | LAN compose: address the port is published on (`127.0.0.1` = this machine only) |
| `PAT_HOSTNAME` / `HTTPS_PORT` | `localhost` / `8443` | LAN HTTPS overlay (`docker-compose.lan-https.yml`): name or IP used to open the app, and published HTTPS port |
| `SEED_DEMO` | `0` | `1` = insert demo assets (empty DB only) |
| `DATA_DIR` | `./data` | SQLite data directory |
| `VAULT_IDLE_MIN` | `30` | Auto-lock open vaults after N idle minutes (`0` = never) |
| `DISCLAIMER` | — | Override the login-screen notice with your own text |
| `PAT_AUTO` | `1` | `0` disables every automatic refresh (crypto wallets and prices). Frequency and on/off per source are set by each user in Settings → Automation |
| `PAT_CRYPTO_AUTO` | `1` | `0` disables the automatic crypto wallet refresh on this server |
| `PAT_QUOTES_AUTO` | `1` | `0` disables the automatic price refresh (stocks, listed assets) on this server |
| `LOGIN_MAX_FAILS` | `5` | Login attempts allowed per (IP, account) per window |
| `LOGIN_MAX_FAILS_USER` | `10` | Login attempts allowed per account per window |
| `LOGIN_WINDOW_SEC` | `900` | Anti-bruteforce sliding window (seconds) |
| `PAT_UPDATE_CHECK` | `1` | `0` disables the background update check (GitHub Releases) |
| `PAT_UPDATE_MODE` | auto | `server` (Docker: the admin can request the update) or `desktop` (notify only); auto-detected |
| `PAT_UPDATE_REPO` | `LostInTheBugs/Patrimony` | Repository whose releases are checked |
| `PAT_COMPOSE_FILE` | `docker-compose.yml` | Read from `.env` by the host updater: compose file(s) to rebuild, `:`-separated (e.g. `docker-compose.lan.yml:docker-compose.lan-https.yml`) |
| `PAT_RELEASE_BRANCH` | `main` | Host updater: a tag is applied only if it is on `origin/<branch>` |
| `PAT_ALLOW_DOWNGRADE` | `0` | Host updater: `1` allows going back to an older version |
| `PAT_REQUIRE_SIGNED_TAG` | `0` | Host updater: `1` requires `git verify-tag` to pass |
| `PAT_AUTO_ROLLBACK` | `1` | Host updater: `0` disables the automatic rollback after a failed update |

> ⚠️ **Transport** : `docker-compose.lan.yml` seul sert l'application en HTTP clair : mot de passe et cookie de session circulent en clair sur le réseau. Pour un accès depuis d'autres machines, ajoutez la surcouche HTTPS (`docker compose -f docker-compose.lan.yml -f docker-compose.lan-https.yml up -d --build`, Caddy avec certificat local, `COOKIE_SECURE=1`) ; pour un usage sur la seule machine hôte, `BIND_ADDR=127.0.0.1`.
>
> ⚠️ **Security** : sur LAN, `ADMIN_USER` et `ADMIN_PASSWORD` doivent être fournis via `.env` (jamais de valeur par défaut). Le serveur refuse de démarrer avec `change-me` sur une première installation. Sur la démo cloud (`docker-compose.yml`), `ADMIN_PASSWORD=change-me` est intentional — données fictives uniquement. Ne jamais exposer sur internet sans mots de passe forts et HTTPS. Les coffres des membres protégés sont chiffrés au repos ; l'instance démo ne contient que des données fictives.
>
> ⚠️ **Single process**: encrypted vaults (open DB + key) live in the
> process memory, so run uvicorn with **one worker** (default — never
> `--workers > 1`) and a single replica.

## Run locally

Requires Python 3.11+

```bash
uv venv && uv pip install -r requirements.txt
ADMIN_PASSWORD=mon_mot_de_passe SEED_DEMO=1 \
  uv run uvicorn src.app:app --port 8020
# open http://localhost:8020
```

Run the tests:

```bash
uv pip install -r requirements-dev.txt
uv run pytest -q
```

## Desktop builds (Windows / macOS)

Standalone desktop builds are produced by CI (see `desktop/`) and attached
to the [latest
release](https://github.com/LostInTheBugs/Patrimony/releases/latest):

- **Windows** — **`Patrimony-Windows.zip`**: a `Patrimony.exe` that embeds
  the whole app — no Python, no Docker, nothing to run in a terminal.
- **macOS** — **`Patrimony-macOS.zip`**: a `Patrimony.app` for Apple
  Silicon that embeds the whole app; first launch needs the usual
  right-click → Open (unsigned build).

In both cases your data lives in a `data/` folder created next to the
app (on macOS it falls back to `~/Library/Application Support/Patrimony`
if that folder is read-only, e.g. launched from a mounted image). Exports
use a native « Save as » dialog, and each package ships with end-user
guides in four languages (FR / EN / DE / LU). The Windows executable is
**unsigned**: if Windows Defender flags it, use « Actions → Allow on
device » (known false positive — reported to Microsoft, cleared in
September 2026).

## Updates

Patrimony checks [GitHub Releases](https://github.com/LostInTheBugs/Patrimony/releases)
in the background: first check 30–120 s after start-up (never blocking it), then
every hour by default. The admin sees every release newer than the installed one,
with its notes, and can change the check interval (or disable it) and turn
automatic updates on or off. Checks use `If-None-Match` (a `304` does not count
against GitHub's anonymous quota of 60 requests/hour/IP) and respect the
`X-RateLimit-*` headers. State lives in `data/updates/` (no schema change).

### Docker (server)

The app never restarts itself (no Docker socket in the container, by design).
« Update » only drops a request in `data/updates/update-request.json`; a host
service applies it. Install it once, from the app folder (a git clone):

```bash
sudo cp deploy/patrimony-update.service deploy/patrimony-update.timer /etc/systemd/system/
sudo sed -i "s#/opt/patrimony#$(pwd)#" /etc/systemd/system/patrimony-update.service
sudo systemctl daemon-reload && sudo systemctl enable --now patrimony-update.timer
```

Every minute, `deploy/apply-update.py` looks for a request. When it finds one, it
refuses any version that is not newer than the installed one (`PAT_ALLOW_DOWNGRADE=1`
to force) or whose tag is not on `origin/main` (`PAT_RELEASE_BRANCH`), checks the
free disk space (1.5 GB, `PAT_MIN_FREE_GB` in `.env`), optionally the tag signature
(`PAT_REQUIRE_SIGNED_TAG=1`), backs up `data/app.db` with SQLite's backup API to
`data/backups/` (last 10 kept), checks out the release tag, rebuilds with
`docker compose -f $PAT_COMPOSE_FILE up -d --build` and waits until `/api/version`
reports the new version. The result shows up in the app.

If that fails, it rolls back automatically (`PAT_AUTO_ROLLBACK=0` to disable): when
the old version is still serving (failed build), it only moves the repository back
to the old tag; otherwise it stops the container, restores the backup, checks out
the old tag, rebuilds and waits for the old version. If the rollback itself fails,
the result says so and names the backup to restore by hand.
Dry run: `sudo python3 deploy/apply-update.py --dry-run`.

The service runs as root on purpose: driving Docker needs root or the `docker`
group, which is root-equivalent, so a dedicated account would not isolate it. git
runs as the repository owner, and the unit enables systemd sandboxing
(`ProtectSystem=full`, `PrivateTmp`, kernel protections). After updating the unit
file, copy it again to `/etc/systemd/system/` and run `systemctl daemon-reload`.

The restart locks every open vault (keys live in memory only): members unlock
them again; no data is lost.

### Desktop (Windows / macOS)

Desktop builds notify you and link to the release page: download the new zip and
replace the app, keeping the `data/` folder next to it.

## Financial model & limitations

Read this before trusting the numbers — the dashboard is deliberately simple:

- **Asset valuation is what you record, nothing more.** Manual assets show
  your latest entry; automatic assets show `quantity × latest market price`
  (Yahoo Finance for stocks/ETFs, CoinGecko for crypto, last successful
  fetch). The UI shows the date of the last valuation and marks automatic
  quotes **stale when older than 7 days** — a failed refresh never silently
  presents an old price as current.
- **Multi-currency, converted with ECB rates.** An asset is valued in its
  own currency (e.g. `IWDA.L` trades in USD, `IWDA.DE` in EUR) and totals
  convert to EUR at the **latest known ECB reference rate** — the same rule
  on every page; past months use the rate of the month end (a manual per-asset override wins; a stale or missing rate is
  flagged, never guessed). No bid/ask spreads, no intraday rates —
  conversions stay approximate.
- **Index comparison is gross and approximate** — treat it as an order of
  magnitude, not a benchmark report:
  - `^GSPC`, `^IXIC`, `^STOXX`, `^FCHI` are **price indices: dividends are
    not reinvested**. `IWDA.L` (MSCI World) is an accumulating ETF, so it
    does include reinvested dividends.
  - **No fees, no taxes, no FX adjustment** are simulated (each index is
    followed in its own listing currency).
  - Your deposits are simulated as if invested at the **monthly level** of
    the index (the granularity of the fetched data), whatever the actual
    deposit date within the month.
  - Livret A is synthetic (`(1 + r/12)^n` from the rate stored in the
    database, no tax either).
- **Cost tracking**: with transactions, the invested cost is
  deposits − withdrawals; otherwise it is the manually entered cost basis.

## Backup & restore

The whole dataset — including encrypted vault blobs — lives in the SQLite
file `DATA_DIR/app.db` (default `./data/app.db`). Back it up with SQLite's
online backup so a live instance produces a consistent file:

```bash
mkdir -p backups
# containerized instance:
docker exec <container> python -c \
  "import sqlite3; src=sqlite3.connect('data/app.db'); dst=sqlite3.connect('/tmp/app.bak.db'); src.backup(dst); dst.close()"
docker cp <container>:/tmp/app.bak.db backups/app-$(date +%F).db
# bare instance:
python -c "import sqlite3; src=sqlite3.connect('data/app.db'); dst=sqlite3.connect('backups/app.bak.db'); src.backup(dst); dst.close()"
```

That single file is everything: users, sessions, valuations, prices and the
encrypted vaults. **Restore**: stop the app, replace `data/app.db` with the
backup, start the app — boot migrations are idempotent and will upgrade an
older backup in place. Verify a restore at least once: boot the restored
file with a throwaway `DATA_DIR`, log in, and check `/api/version` and one
data endpoint before trusting it in production.

### Automatic backups on the server

On by default: every night at 03:00 (Paris time) the app keeps a full copy of the
database in `data/backups/auto/`. Settings → Data (admin) lists the copies, with
those taken before each update, and can run, download or **restore** one. Kept:
the 5 latest, the last of each of the last 14 days and of each of the last 12
months. Restoring replaces the whole database for every account, after setting the
current state aside, and logs everyone out. A backup that stops succeeding raises
an alert. Every copy is test-restored on a throwaway duplicate (migrations
included) before it counts as successful. The files are plaintext, like the
database, and sit on the same disk: they do not protect against losing the
machine; back up the whole machine for that (Proxmox Backup Server, for example). `PAT_LOCAL_BACKUP=0` turns it off.

### Restoring step by step

Settings → Data → « Restaurer pas à pas » (admin) covers three situations: going
back to a copy in the list, restoring a file (a downloaded `.db`, or an encrypted
`.pat.b64` with its passphrase), and a lost or reinstalled machine. The copy is
test-restored first and its contents are shown next to the current database.
Nothing is replaced before the last button; the state before the restore is kept
and can be put back. A copy from a later version is refused until Patrimony is
updated. On a new machine: install Patrimony, log in as administrator, open the
guide and pick the file. After a restore, passwords, members and API tokens are
those of the date of the copy.

### Automatic copy to another machine (optional)

Settings → Data → « Copie automatique sur une autre machine » (admin only). Every
night (03:00 Paris time by default, or weekly) the app sends an encrypted copy of
the **whole database** to an SSH server you choose, over SFTP:

1. fill in the address, user, folder and an encryption passphrase (12+ characters);
2. add the displayed line to `~/.ssh/authorized_keys` on the other machine. The
   key is generated by the app and limited to file transfer (`restrict,command="internal-sftp"`);
3. « Tester la connexion », approve the server fingerprint, then « Sauvegarder maintenant ».

Each copy is read back from the other machine, decrypted and compared before it
counts. Kept: the last copy of each of the last 14 backed-up days and of each of
the last 12 months. A failure is retried hourly and raises an alert when the last
good copy is over a day late. Sessions are left out of the copy.

**What the encryption covers.** The copies on the other machine are unreadable
without the passphrase (only names, dates and sizes show) and a modified copy is
rejected; the transfer goes over SSH to a server whose fingerprint you approved.
It does **not** protect the Patrimony machine itself: the database is plaintext
there, and `data/offsite/` holds the derived key, which opens the
copies made with the current passphrase, and the SSH key, which can delete them.
On POSIX systems these files are created with mode 0600. On Windows they
inherit the folder's access permissions. Keep the data folder private.
A backup of the whole machine contains all of this too. The passphrase itself is
never stored: **write it down elsewhere**. If the machine is lost, nothing can be
restored without it.

« Vérifier que je peux restaurer » fetches the latest copy, opens it with the
passphrase you type and test-restores it.

Restore: use the step-by-step guide above with the `.pat.b64` file, or the command
line (`python scripts/backup.py decrypt <file>.pat.b64 app.db`, then replace
`data/app.db`). Both are described in `RESTAURER.txt`, next to the copies.
Disabled on the public demo; `PAT_OFFSITE=0` turns it off.

### Encrypted backups (3 layers)

The **JSON export** (`GET /api/export`) is a portable snapshot, but it is
plaintext and misses users/vaults. The backup strategy has three layers:

1. **Full-DB file copy** (above): plaintext, must stay on your own
   machines. Automatically taken before every production upgrade.
2. **Encrypted ops file backup** — `scripts/backup.py`
   (`PATRIMONY_BACKUP_PASS=... python scripts/backup.py encrypt app.db
   app-<date>.pat.b64`): encrypts *any file* (typically the SQLite dump)
   with AES-256-GCM + PBKDF2-HMAC-SHA256 (310 000 iterations, random salt
   and nonce). The `.pat.b64` artifact is safe to store **off-site**
   (other disk, other machine); the passphrase is the only secret. Decrypt
   with `scripts/backup.py decrypt`. Format: versioned, self-describing
   envelope — `src/backup_crypto.py` (shared by the app and the CLI).
3. **In-app encrypted export** — Settings → « Export chiffré » /
   « Restaurer chiffré » (`POST /api/export/encrypted`,
   `POST /api/import/encrypted`): same AES-256-GCM envelope around the
   JSON snapshot (accounts, valuations, **transactions, income rules**),
   per-user, download to your own storage. Restore is transactional and
   replaces only your data; a wrong passphrase or a tampered file fails
   cleanly (authenticated encryption) without touching the data.

**Restore test protocol** (run it, it is automated in `tests/test_backup.py`):
encrypt → wipe → restore → compare accounts, valuations, transactions and
rules; wrong-passphrase and bit-flip attempts must fail and leave the data
untouched. Off-site copies: refresh at least weekly; keep the last three
generations; write the passphrase somewhere you cannot lose (password
manager) — there is no recovery without it.

The JSON export is not a substitute for the SQLite backup: it cannot
restore users, sessions or vault keys. Per-table
**CSV exports** (`/api/export/csv/{kind}`, Excel-ready UTF-8) are available
from the Settings page. An **audit log** (admin-only) records logins,
changes, imports and deletions as metadata only — never amounts — and keeps
90 days of history. Failed logins store the caller IP (personal data, same
90-day retention). **Protected members** only produce their auth events in
the journal (login/logout/vault open — no detail): data events on their
vault are not logged at all, so the journal can never reveal their asset
structure or activity rhythm.

Deployment notes: keep the app on a private network (LAN or VPN), behind
HTTPS (see `docker-compose.lan.yml` for a LAN setup; any reverse proxy with
TLS works), change the seeded admin password on first login, and never run
it with more than one worker (open vaults are process memory).

## API

Main routes (the source — `src/app.py` — is the exhaustive list; the
FastAPI docs pages are disabled by design for this private app):

| Endpoint | Description |
|---|---|
| `POST /api/auth/login` · `POST /api/auth/logout` · `GET /api/auth/me` | Auth |
| `POST /api/auth/password` | Change password (protected accounts re-wrap the vault key) |
| `GET /api/accounts` · `POST /api/accounts` · `PUT/DELETE /api/accounts/{id}` | Assets CRUD |
| `POST /api/accounts/{id}/valuation` | Record a valuation |
| `GET /api/accounts/{id}/positions` · `PUT/DELETE /api/positions/{id}` · `POST /api/positions/{id}/dividend` | Portfolio positions & dividends (stocks) |
| `GET /api/summary` | Net worth, gain, per-class breakdown |
| `GET /api/history?months=60` · `GET /api/evolution?months=12` · `GET /api/cashflow` | Monthly series, net-worth decomposition (flows / income / market), cash flow |
| `GET /api/transactions` · `POST /api/transactions` · `DELETE /api/transactions/{id}` | Transactions CRUD |
| `POST /api/transactions/import-csv` | Bulk import of bank CSV into one of your assets — headers `date`, `libellé`/`description`, `montant` (or `débit`/`crédit`); separator `,`, `;` or tab; negative amount = inverted type; duplicates skipped |
| `GET/POST /api/income-rules` · `GET /api/income-calendar` · `GET /api/income-actual` | Passive income rules, 12-month calendar, actuals |
| `GET /api/actions/overview` · `POST /api/actions/refresh` · `GET /api/av/overview` | Stocks (PEA/CTO) & life-insurance pages |
| `GET/POST /api/loans` · `GET/PUT/DELETE /api/loans/{id}` · `GET /api/loans/{id}/schedule` · `POST /api/loans/{id}/recompute` · `GET /api/loans/curve` | Loans: CRUD, amortization schedule, recalculation, curve |
| `GET/POST /api/loc/contracts` · `POST /api/loc/payments` · `GET /api/loc/overview` | Rental contracts, encashments, yields |
| `GET/POST /api/tco/items` · `POST /api/tco/impute` · `GET /api/tco/overview` · `GET /api/tco/curve` | Total cost of ownership (properties & vehicles) |
| `GET /api/cw/overview` · `GET /api/cw/tokens` · `POST /api/cw/refresh` · `GET /api/cw/history` · `GET /api/cw/curve` | Crypto wallets & tokens |
| `GET /api/cf/overview` · `/api/cf/projects` · `/api/cf/operations` · `/api/cf/platforms` · `/api/cf/curve` · `/api/cf/losses` · `POST /api/cf/import-xlsx` | Crowdfunding module |
| `POST /api/sim/project` · `POST /api/sim/rente` · `POST /api/fire/simulate` · `POST /api/fire/montecarlo` | Simulators: projection, annuity, FIRE, Monte-Carlo |
| `GET /api/tax-estimate?account_id=…&year=…` | « If I liquidated today » tax estimate (FR/LU grids) |
| `POST /api/fx/refresh` · `POST /api/fx/history` | ECB rate refresh & historical backfill |
| `GET /api/benchmarks` · `POST /api/refresh-benchmarks` · `POST /api/refresh-prices` | Index benchmarks & market-price refresh |
| `GET/PUT /api/settings` | User settings (tax assumptions…) |
| `GET /api/export` · `POST /api/import` | JSON backup / restore (accounts, valuations, transactions, income rules, positions, dividends, loans) |
| `POST /api/export/encrypted` · `POST /api/import/encrypted` | **Encrypted** backup / restore (AES-256-GCM + PBKDF2 envelope, `scripts/backup.py` compatible) |
| `GET/PUT /api/backups` · `POST /api/backups/run` · `/check` · `/import` · `/restore` · `GET /api/backups/file/{name}` (admin, browser session only) | Automatic backups kept on the server |
| `GET/PUT/DELETE /api/offsite` · `POST /api/offsite/test` · `/trust` · `/run` (admin) | Automatic encrypted copy to another machine over SFTP |
| `GET /api/export/csv/{kind}` | CSV export — `accounts`, `transactions`, `valuations`, `rules` (UTF-8, Excel-ready) |
| `GET /api/audit` (admin) | Audit log: logins, changes, imports, deletions (metadata only, 90-day retention) |
| `GET/POST /api/tokens` · `DELETE /api/tokens/{id}` | Personal API tokens (Bearer auth) — hashed at rest, shown once, revocable; forbidden for protected accounts |
| `GET /api/family` · `POST /api/family` (admin) | List / create members |
| `POST /api/family/{user}/reset-password` (admin) | Reset a **standard** member (forbidden on protected) |
| `DELETE /api/family/{user}` (admin) | Delete a member (destroys the vault too) |
| `POST /api/vault/init` · `POST /api/vault/open` (protected) | First-time seal / unlock of the encrypted vault |
| `GET /api/version` | App version |

## Security

See [`SECURITY.md`](SECURITY.md) for the vulnerability reporting policy
(private advisory, latest release only). The public demo runs **fictional
data only**; keep real deployments on a private network or behind HTTPS,
and change the seeded admin password on first login.

## Repository conventions

- Version: see `VERSION` (YEAR.MONTH.NNN, no `v` prefix)
- Changelog: `CHANGELOG.md`
- Git identity: `LostInTheBugs` (never push real server names / IPs /
  credentials — audit before any push)

## Development cost (LLM)

This project was built entirely through AI-assisted sessions (Hermes Agent).
Usage since the first version (2026-09-04 bootstrap; cumulative as of
2026-09-13 — see `TOKENS.md` for the per-session detail):

| Metric | deepseek-v4-flash | gemini-3.6-flash (vision) | **Total** |
|---|---|---|---|
| Dev sessions (interactive + scripted) | 17 | (same sessions) | **17** |
| API calls | 5 510 | 51 | **5 573** |
| Input tokens | 10 282 161 | 60 001 | **10 348 379** |
| Output tokens | 5 068 939 | 62 650 | **5 133 699** |
| **Subtotal (input + output)** | **15 351 100** | **122 651** | **15 482 078** |
| Cache read (reused at reduced price) | 1 136 215 040 | 0 | **1 136 215 040** |
| **Estimated cost** | **≈ 5.90 USD** | **≈ 0.50 USD** | **≈ 6.40 USD** |

## Disclaimer

Patrimony is a **personal project, built for fun** — not a professional
product, and it is provided as-is, without warranty of any kind.

- It is **not financial, tax or legal advice**. Figures shown — tax
  estimates in particular — are best-effort, may contain errors or gaps,
  and depend on the assumptions displayed next to them. Check with a
  professional before acting on them.
- Tax estimates are **descriptive**: they show what the rules say under
  the displayed assumptions — they never tell you what to do.
- Tax rules are versioned per year and the engine **refuses to compute**
  years it does not cover — but the grids can still be wrong.
- The public demo runs on **fictional data only**.
- Expect rough edges and the occasional breaking change between versions.

The same notice is shown on the app's login screen (in all four UI
languages).

## License

MIT — see `LICENSE`.
