# Changelog

All notable changes to Patrimony are documented in this file.

## [2026.12.054] — 2026-12-30

### Fixed

- Monthly reviews now keep the opening balance and transactions of accounts
  closed during the month. Internal transfers reconcile in the annual report.
- Foreign currency flows use their transaction dates. A deposit at month end
  no longer creates a fictitious market gain when exchange rates move.
- Windows builds include Paris time zone data for backups and automation.
  The test suite now runs on Windows and Linux.

## [2026.12.053] — 2026-12-26

### Added

- **Source and date of the figures on every page**: a line under the title says
  where the values come from (manual entry, market prices, wallet scan,
  platform data), how old they are and how many accounts need checking. It
  links to Reliability, which computes it.
- **Reliability**: the origin column names the real source. Two new panels
  explain why two pages show different figures (net worth and debts,
  crowdfunding gain, crypto in dollars) and list the estimated figures with
  their limits (arbitrary crowdfunding loss rates, tax rules not final,
  property values, crypto cost, simulations). Exposed via
  `GET /api/reliability?details=1`.
- **Annual PDF report**: new section "Origine et fiabilité des chiffres" with
  freshness by class, accounts to check, debt gap with the dashboard, and
  estimates with their limits.

### Fixed

- **One exchange-rate rule for current values**: the dashboard, accounts,
  goals, fees, allocation, stress tests and cash balance used the rate of the
  valuation day, while the evolution charts, monthly review and annual report
  used the latest one. All now use the latest known rate.
- **Same accounts in every total**: closed or not yet opened accounts and
  future-dated values were counted on some pages only.
- **Net gain**: an asset with no known cost was counted as 100 % gain. It is
  now left out, and the card says so. The index comparison follows the same
  rule and no longer fails when the first deposit is very recent.
- **Monthly review and annual report**: a loan with no computable schedule was
  ignored, which overstated net worth. It now counts at its declared balance.
  When the schedule and the declared balance differ, the gap is shown.
- **Family**: a member's total added foreign currencies without converting.
- **Income & expenses**: the starting cash balance ignored currencies and could
  pick an older value.
- Charts of assets were titled "net worth" although loans are not deducted.

## [2026.12.052] — 2026-12-26

### Added

- **Restore step by step** (Settings → Data): a guide for going back in time,
  restoring a file, or starting again on a new machine. It test-restores the
  copy, compares its contents with the current database, then restores. The
  previous state is kept and can be put back.
- **A backup file can be added to the app**: a downloaded `.db`, or an encrypted
  `.pat.b64` with its passphrase. Until now an encrypted copy could only be
  opened on the command line.
- **Every backup is test-restored**, migrations included, before it counts as
  successful. Settings show what it contains.
- **Copy to another machine — check with my passphrase**: fetches the latest
  copy, opens it with the typed passphrase and test-restores it.
- Settings and README explain what the backups and the remote encryption
  protect, and what they do not.

### Fixed

- **JSON restore lost some fields**: the fixed exchange rate of an asset, the
  area and price per m² of a property, and the resale value and date of an item
  in the cost-of-ownership module. Every exported column is now restored.
- The plain JSON « Restaurer » button replaced all data without asking first.
- `RESTAURER.txt`, next to the remote copies: the `pip` command it gave is
  refused by recent Debian and Ubuntu systems. It now uses a virtual environment
  and describes the restore from the app first.
- `scripts/backup.py`: a wrong passphrase printed a Python traceback instead of
  a readable message.

## [2026.12.051] — 2026-12-26

### Fixed

- **Midnight in Paris**: the container ran on UTC time, so until 1 am (2 am in
  summer) the application was still on the day before. On 1 January it would
  have stayed in the old year and refused the tax page of the new one. It now
  runs on Paris time (`TZ`), and the default dates in the forms are local too.
- **Stock and index history**: Yahoo dates a monthly price at midnight local
  time. Read in UTC, every monthly price from Paris moved to the month before,
  and January's price to December of the previous year. Index comparisons
  correct themselves at the next refresh.
- **Exchange rates**: refreshing prices reused the last stored ECB rate however
  old it was. A rate older than four days is now requested again.
- **Planned income and expenses on the 29th, 30th or 31st**: they were moved to
  the 28th, so between the 28th and the real date they were treated as already
  paid and missing from the forecast.
- **Cash forecast**: the starting balance is the latest value by date. An old
  value entered afterwards no longer becomes today's balance, and closed
  accounts are left out.
- **Loans**: a payment counts from its due day instead of the 1st of the month.
  The theoretical balance, yearly costs, schedule and end date now agree with
  the household cash-flow page.
- **Running costs over 12 months**: the window covered 13 months, so a yearly
  bill could be counted twice.

### Changed

- GitHub workflows use current actions running on Node 24 (checkout 7,
  setup-python 7, upload-artifact 7, action-gh-release 3).

## [2026.12.050] — 2026-12-24

### Fixed

- **Reliability — date of the crowdfunding platforms**: any capture, import or
  edit gave today's date to both Bricks.co and La Première Brique, even when
  only one of them had been updated. Each platform now shows the date of its
  own last capture, import or manual entry. Existing dates are recovered from
  the stored captures. These platforms are only updated on request, so they now
  use the 45-day crowdfunding threshold instead of the 7-day automatic one.

## [2026.12.049] — 2026-12-24

### Fixed

- **Family — deleted member**: API tokens, crypto wallets, settings and
  crowdfunding reports of a deleted member stayed in the database. A new member
  created with the same name inherited them, and an old token worked again.
  Deletion now removes everything, and creating a member first clears leftovers
  from earlier deletions.
- **Password change**: other signed-in devices stayed signed in for up to 30
  days. They now have to sign in again; the device making the change stays
  signed in. Same after a recovery with the vault recovery key.
- **Crowdfunding — date of a loss**: a lost project saved without an end date
  had its loss moved to the day of its latest change, which rewrote past net
  worth. The day of the loss is now recorded once.
- Tests no longer depend on the 2026 tax rules (two would have failed from
  2027-01-01).

## [2026.12.048] — 2026-12-23

### Fixed

- **Crowdfunding — lost projects still counted in net worth**: a La Première
  Brique project set to "Loss / default" kept its unpaid capital in the
  platform value. It now leaves net worth on the day of the loss (actual end
  date, otherwise the day the project was last changed); earlier history keeps
  its value. The outstanding-capital chart drops it on the same date.

## [2026.12.047] — 2026-12-23

### Added

- **Crowdfunding — probable loss on late projects** (Crowdfunding → Delays, and
  a card on the overview): an estimate shown next to the current value, by
  project and in total, with the value and gain that would remain. It rests on
  four loss rates, one per length of delay, visible and adjustable on the page;
  the starting values (0, 10, 25 and 50 %) are arbitrary and labelled as such.
  The delay runs from the initial contract due date, even when the platform has
  postponed it. For a La Première Brique project, a value entered on the
  project replaces the rate. Net worth, accounts and history are unchanged.
  Exposed via `GET /api/cf/losses`.

## [2026.12.046] — 2026-12-23

### Added

- **Tax — rents net of expenses and loan interest**: in Luxembourg and under
  the French actual-expenses regime, rents are now taxed after the property's
  expenses (entered on the property or allocated to its cost sheet, plus the
  recurring ones still to come) and the interest of the linked loans, over the
  rented period. An expense equal to the loan instalment is not counted as a
  charge. The page compares micro-foncier with the actual-expenses regime and
  shows a rental loss.
- **Tax — salaries**: enter the household annual taxable salary (Settings →
  Data → Tax assumptions) to estimate its tax with the progressive scale:
  number of shares, capped family quotient and low-tax relief in France, tax
  class 1, 1a or 2 in Luxembourg, and the balance after tax withheld at
  source. Rents of the same country are then added on top of the salary.
  Without this amount salaries stay listed but not estimated.
- **Tax — 2027 rules**: rulesets FR-2027 and LU-2027, including the Luxembourg
  speculation period of 12 months for securities and crypto bought from
  1 January 2027. What is not officially confirmed is flagged on the page: the
  French scale (finance act adopted, not promulgated), the carried-over French
  2027 rates, and the Luxembourg 2027 thresholds (not checked against the
  official journal).

### Fixed

- **Per-asset tax estimate** used the 2026 rules whatever the date; it now
  uses the current year and says so when that year has no rules yet.

## [2026.12.045] — 2026-12-23

### Added

- **Automatic backups on the server** (Settings → Data, admin only): on by
  default, every night, with no setup. The list shows these copies and those
  taken before each update; each can be downloaded or restored in one click.
  Restoring first sets the current state aside and logs everyone out. A backup
  that stops succeeding raises an alert.

### Changed

- The copy to another machine is now an optional, folded section.

## [2026.12.044] — 2026-12-23

### Fixed

- **Crypto — refreshing wallets froze the whole app**: the "Refresh" button
  (and adding a wallet) made its network calls on the main loop, so no other
  page answered for a minute or more, for any user. The work now runs in the
  background and the app keeps answering, including for accounts with an
  encrypted vault. A wallet cannot be deleted while a refresh is running.
- **Crypto and quotes — database lock**: the database is no longer held locked
  while waiting for an outside service, so an entry saved during a refresh is
  no longer refused.

## [2026.12.043] — 2026-12-23

### Added

- **Automatic copy to another machine** (Settings → Data, admin only): every
  night, or every week, the app sends an encrypted copy of the whole database
  to an SSH server of your choice (SFTP). Each copy is read back, decrypted and
  compared before it counts; the last copy of each of the last 14 days and 12
  months is kept. The SSH key is generated by the app and limited to file
  transfer, the server fingerprint has to be approved once, and the encryption
  passphrase is never stored. A copy that stops succeeding raises an alert.
  New dependency: `paramiko`.

## [2026.12.042] — 2026-12-23

### Fixed

- **Crypto — first months of the history**: when the cached price series began
  after the first transfer, the earlier days were valued at the last
  transaction price, which distorted the early history and the cost. The
  series is now completed back to the first transfer, and those transfers get
  the price of their own day.

## [2026.12.041] — 2026-12-23

### Fixed

- **Crypto — cost counted twice**: every ERC-20 token found by a live scan was
  treated as a second, unknown token, so its cost was added on top of the cost
  computed from its transfers and the loss was overstated. The cost of tokens
  no longer held is also left out, like their value.
- **Crypto — flat history**: past values used the price of the last
  transaction instead of the market price. The history (net worth chart,
  monthly review) now follows the daily market price, the cached price series
  is extended every day, and stETH / eETH have a price series.
- **Alerts — crowdfunding**: a late project followed by a project with a due
  date stopped the crowdfunding check, and the remaining projects were lost.
- **Crowdfunding — outstanding capital** now includes late projects.
- **Crowdfunding — accrued interest** no longer counts interest already
  received a second time in the total gain.
- **Crowdfunding — La Première Brique interest** is updated from imported
  operations (deduced from the tax withheld at source).
- **Index comparison**: index levels are refreshed automatically (at most every
  12 hours); they stayed at the month of the first load.
- Tests and demo data no longer depend on the year 2026.

## [2026.12.040] — 2026-12-21

### Added

- **Crypto wallets — public node fallback**: when a chain's Blockscout
  explorer does not answer (Cloudflare challenge on Ethereum, Base, Arbitrum
  and Polygon, Linea explorer gone), the scan now reads the balances from a
  public JSON-RPC node (publicnode.com, then the chain's official endpoint):
  native coin with `eth_getBalance`, and `balanceOf` for every token already
  seen in the wallet's transfers. Prices still come from DefiLlama. A token
  received without any known transfer is not seen on those chains.

## [2026.12.039] — 2026-12-21

### Fixed

- **Crypto wallets — value dropping to 0 when an explorer is blocked**: a
  chain whose explorer did not answer (Cloudflare anti-bot challenge in 403,
  DNS failure, non-JSON page) was treated as empty, so the wallet showed 0
  tokens and its current value fell to 0. The tokens of such a chain are now
  kept from the previous scan, the last known value is kept when every chain
  fails, and the wallet row shows « Explorateur injoignable : … » with the
  chains concerned (new column `cw_wallets.scan_errors`).

### Added

- `requirements-dev.txt` with the test dependencies (pytest, httpx, on top
  of `requirements.txt`); the CI workflow and the README now use it, so a
  test environment can be rebuilt without missing modules (openpyxl, httpx).

## [2026.12.038] — 2026-12-21

### Fixed

- **Alerts — crowdfunding delays**: a project the platform marks as late but
  whose due date was postponed (now in the future) was shown as « en retard
  de 0 jours ». The delay is now counted from the initial due date (start +
  duration); when the duration is unknown the alert says « en retard selon la
  plateforme, échéance reportée au … ». The « Échéances » card also shows how
  many of them are overdue.
- **Tax forecast — La Première Brique interest**: this platform folds the
  interest into its « Remboursement mensualité » operations, so it was never
  counted. Gross interest is now derived from the tax withheld at source
  (« Prélèvement IR » / 12.8 %, or « CSG/CRDS » / social charges rate when
  exempt from the flat-rate withholding).
- **Crypto wallets — frozen EUR value**: the USD→EUR rate used to convert a
  wallet was refreshed only when no rate at all was stored, so a dollar
  wallet was converted at the same, months-old rate (anomaly « Valeur
  figée »). A rate older than 4 days now triggers an ECB refresh, with the
  last known rate as fallback. Past month-ends keep the old rate until
  « Taux historiques » (Settings) is run.

## [2026.12.037] — 2026-12-21

### Added

- **Tax forecast** (new page « Fiscalité », after Stress tests): estimated
  French and Luxembourg tax for the current calendar year on the income and
  gains already entered, and a forecast to 31 December.
  - Income of the year by account class: securities → dividends, savings and
    crowdfunding → interest (plus income imported from the crowdfunding
    platforms), property accounts and lease payments → rents. France: flat
    tax 12.8 % + 18.6 % social charges, or the overall progressive-scale
    option (40 % dividend allowance); rents in micro-foncier (30 %
    allowance, 17.2 % social charges), real regime flagged above €15,000.
    Luxembourg: dividends 50 % exempt then €1,500 exempt band (€3,000 joint),
    marginal rate + 7 % employment fund + 1.4 % dependency contribution;
    interest at the 20 % RELIBI withholding; rents at the marginal rate.
  - Realised gains: each withdrawal this year from a securities, PEA, life
    insurance or crypto account is a partial sale whose gain share is
    withdrawal × (1 − cost / value just before). Gains are taxed by the
    existing tax engine at the withdrawal date (right holding period); French
    securities and crypto gains are netted within the year, the €305 crypto
    threshold and the life insurance annual allowance (€4,600 / €9,200) are
    applied across accounts.
  - Forecast = realised + remaining occurrences of recurring income + rents of
    active leases not yet received. No sale is assumed.
  - Left out and listed: income inside a PEA or life insurance, current
    account income (salaries), crypto staking, metals and other, accounts
    without a tax country (the page can apply France or Luxembourg to them).
  - Same consent wall as the per-asset tax estimate. When the year has no
    ruleset yet, the latest one is applied and the page says so.
  - `GET /api/tax-forecast?year=&country=auto|fr|lu|none&opt=2op` (family and
    member views as on the other pages). New ruleset keys for income in
    FR-2026 / LU-2026. 8 new tests.

## [2026.12.036] — 2026-12-21

### Added

- **Annual PDF report** (Evolution page → year → « Rapport annuel PDF »):
  a 4-5 page « Bilan patrimonial » for the chosen year, in French.
  1. Review of the year: net worth on 31/12 of the previous year and at the
     end of the period, change in € and %, where it comes from (sum of the
     twelve monthly reviews, so the items add up to the change), split by
     asset class at both dates, net worth at each month end (chart + table),
     accounts with the largest market effect, and the unexplained change
     with the accounts to check.
  2. Household cash flow, actual: income, expenses, income − expenses and
     savings rate, invested savings, per month and per member.
  3. Fees: annual cost at today's rates, fees recorded over the last 12
     months of the period, by type and by account, shortfall over the fees
     horizon.
  4. Goals: progress bar, status, required monthly saving, observed pace.
  The report follows the family and member views. The current year stops at
  today. `GET /api/report/annual?year=YYYY` (2000 to the current year,
  `family` and `member` as on the other pages). The PDF is written by a small
  built-in generator (`src/pdf.py`, standard Helvetica fonts), so no new
  dependency in the Docker image or the desktop build. 7 new tests.

## [2026.12.035] — 2026-12-21

### Added

- **Stress tests** (new page « Stress tests », after Fees): applies an
  instant shock to today's wealth and shows the effect on net worth, loans
  and the monthly budget. Shocks are set per asset class (in % of the
  latest valuation) plus a rate rise in points, which only applies to the
  loans ticked as variable-rate on the page (the choice is kept in the
  browser). Five ready-made scenarios sized on past episodes: 2008-like
  stock market crash, March 2020-like flash crash, 2022-like rate rise,
  property crisis and crypto winter, or a custom one. Shows net worth
  before and after (by class, chart, and the most affected accounts), new
  repayments at constant remaining term with the extra interest until the
  end of each loan, the debt ratio against the usual 35 % bank limit,
  financed properties whose loan would exceed their value, the months of
  expenses and loans covered by cash and the monthly shortfall, and the
  time to get back to today's net worth (financial savings at the FIRE
  return plus savings capacity, real estate flat, loans not paid down).
  Read-only engine `src/stress.py`, route `GET /api/stress` (family and
  member views), 9 tests.

## [2026.12.033] — 2026-12-21

### Added

- **Alerts** (new page « Alertes », after Anomalies, and a new Settings tab):
  be told when something needs attention, without having to open each page.
  Three kinds of alerts, each with what to do and a link to the page that
  fixes it:
  - **anomalies** from the anomalies dashboard, from the minimum severity you
    choose (default: important and to check);
  - **due dates** within 3 to 60 days (default 14): quarterly, yearly or
    other infrequent income/expense rules (property tax, insurance…; monthly
    rules are routine and not flagged), lease ends (at least 3 months
    ahead), expected crowdfunding repayments and late projects, goal target
    dates (3 months ahead), goals past their date and not reached, goals
    behind schedule;
  - **allocation drift**: an asset class outside its tolerance band.
  An alert is « new » until you open the Alerts page; a red counter on the
  menu entry and a banner at the top of every page show the new ones.
  « C'est normal » hides an alert here and on the anomalies dashboard alike.
  Optional: browser notification while Patrimony is open in a tab (checked
  every 10 minutes), and a notification address (ntfy, Gotify / generic
  JSON, Discord webhook) to which the server sends, at most once an hour,
  only the alerts that appeared since the last send (a first summary when
  the address is set; a test button checks it). Nothing leaves the app when
  the address is empty, and never for protected accounts. The admin can
  include the whole family. Settings travel with export/import and
  protected vaults.

## [2026.12.030] — 2026-12-21

### Fixed

- **Crypto wallets**: between local midnight and UTC midnight (00:00–01:00
  in Paris in winter, 00:00–02:00 in summer), the crypto account did not
  get its value for the current day, because the last scan time and the
  wallet series are stored in UTC and were compared with the local date.
  The scan is now compared by its local date and the series' last day is
  accepted when it is today in UTC. The two tests that failed in that
  window now pass in any time zone.

## [2026.12.029] — 2026-12-20

### Added

- **Anomalies dashboard** (new page « Anomalies », after Reliability): one
  list, sorted by severity (important / to check / info), of everything
  that looks wrong in the data and the wealth, each with a hint on what to
  do and a link to the page that fixes it. Reuses the existing analyses —
  Reliability (missing, outdated or future-dated valuations, missing or
  outdated exchange rates, outdated prices, automatic account with no
  source, jump of more than 50 % between two valuations), the monthly
  review (unexplained change and unusual market effect, previous and
  current month; a new account's first valuation is not flagged unless its
  opening date is earlier), Planned vs actual over 3 months (missing
  planned payments, rules whose amount drifted, unplanned expenses above
  €1,000), Fees (high fees on investment accounts, stocks or savings
  accounts with no fees entered) and Allocation (class outside its band) —
  and adds new checks: frozen value on a stocks, crypto or precious metals
  account (3 identical valuations over 30 days or more), duplicate
  operations over 2 years (same account, day, type and amount; imported
  operations with different source IDs are not duplicates), conflicting
  valuations on the same day, active accounts with the same name, negative
  value on an asset other than a current account (overdraft shown as
  info), operations dated more than 7 days in the future, closed account
  whose last value is not zero, loan whose outstanding balance exceeds the
  amount borrowed. « C'est normal » hides an anomaly for the user (new
  table `anomaly_ignores`, included in export/import, protected vaults and
  member deletion); a new occurrence shows up again. A failing check does
  not hide the others. Family view and member view (read-only) supported.
  API: `GET /api/anomalies?ignored=`, `POST /api/anomalies/ignore`.

## [2026.12.028] — 2026-12-20

### Added

- **Fee analysis** (new page « Frais », after Life events): what each
  account costs per year — management fees of the wrapper, contract or
  mandate (the existing annual fee % of the account), ongoing charges of
  the funds held (new field, TER / OCF %), annual fixed fees in euros (new
  field: custody, account, card fees…) and the fees actually recorded over
  the last 12 months: "fee / expense" operations on stocks, savings,
  crypto, precious metals and crowdfunding accounts (on other accounts,
  only those whose note mentions fees, commission, brokerage, card fee…),
  crowdfunding platform fees (e.g. Bricks marketplace fees) and gas paid by
  outgoing crypto wallet transactions. For each account: annual cost,
  effective rate with a level (low up to 0.5 %, high above 1.5 %), lost
  growth at the horizon and what would be kept with percentage fees at
  0.5 %. Page totals: annual and monthly cost, fees recorded over 12
  months, fees already paid since tracking began (current rates applied to
  the monthly history + recorded fees), breakdown by type, fees recorded
  per month, latest recorded fees, and a 10, 20 or 30-year projection of
  the accounts with and without fees at the FIRE gross return (editable),
  with no new contributions and fees taken at the end of each year. Rates
  are entered from the page (own accounts only) and are included in
  export/import. Family view and member view supported. API:
  `GET /api/fees?years=&ret=`, `PUT /api/fees/accounts/{id}`.

## [2026.12.027] — 2026-12-20

### Added

- **Planned vs actual** (new page « Prévu / réel », after Household cash
  flow): compares what the plan announced — active recurring income and
  expense rules (Income page) and loan repayments, insurance included —
  with what was actually recorded over the last 3, 6 or 12 months. Each
  planned payment is matched to at most one operation (same account and
  type, ± 10 days, ± 20 days for quarterly or yearly rules, ± 50 % of the
  amount; loans: expense or withdrawal on any of the holder's accounts,
  ± 5 %) and gets a status: on plan (gap ≤ 5 %, loans 2 %, at least €1),
  different amount, missing, not due yet, or not tracked when the account
  has no recorded operation in the period (loans: no repayment found), in
  which case it is left out of the planned totals. The page shows income
  received vs planned, expenses and loans vs planned, the resulting gap on
  savings, the share of payments on plan and of actual flows that were
  planned, two monthly charts (planned, actual, unplanned), every item with
  a timeline of its payments, and the operations that match no planned
  payment. When the last two matched payments of a rule differ in the same
  direction, the page suggests the new amount (median of the last three)
  and can update the rule in one click after confirmation (own rules only).
  The plan is not stored over time: the current rules are applied to past
  months (a rule whose next date is in the past starts on that date).
  Family view and member view supported. API: `GET /api/reconcile?months=`.

## [2026.12.026] — 2026-12-20

### Added

- **Big life events simulation** (new page « Événements », after Target
  allocation): build a "what if" scenario from up to 10 events — property
  purchase (price, down payment, notary fees, loan rate and term, running
  costs, rent that stops), birth (initial costs, monthly cost, parental
  leave), job loss (income lost, benefits, duration, severance),
  inheritance (net of tax, as cash or real estate), retirement (salary
  that stops, pension, change in expenses) or any other one-off or
  monthly change — and compare it month by month with the current
  trajectory. The page shows the net worth gap at the chosen horizon (5 to
  40 years, also in today's euros), the financial independence date with
  and without (and the delay), the lowest point of financial savings and
  the first month in the red, the peak debt ratio with a warning above
  35 %, the monthly savings capacity, the effect of each event (loan
  amount, instalment and end date, down payment larger than current cash)
  and the effect on each tracked goal with a target date. The starting
  point comes from your data (latest valuations, declared loans,
  recurring rules or, without rules, the last 12 months recorded, FIRE
  settings) and every assumption can be overridden. Scenarios can be
  saved; they are included in export/import, protected vaults and member
  deletion. Family view and member view supported (member view cannot
  save). API: `GET /api/events/simulate?s=`, `GET/POST
  /api/events/scenarios`, `PUT/DELETE /api/events/scenarios/{id}`.

## [2026.12.025] — 2026-12-16

### Added

- **Target allocation** (new page « Allocation », after Household cash
  flow): set the desired split of your gross wealth by asset class, leave
  classes such as the main home or current accounts out of the base, and
  choose a tolerance band (± 5 points by default). For each class the page
  shows the current share, the target, the gap in points and in euros and
  whether it is within the band, overweight or underweight; the overall
  drift (share of wealth to move to be back on target) and the amount to
  rebalance; a suggested split of new money that fills underweight classes
  first without selling anything; and the split and drift over the last
  24 months (computed with the current target). « Start from current »
  pre-fills the editor. In the admin's family view the household has its
  own target, separate from the personal one; an admin viewing a member
  sees that member's target, read-only. Targets are stored with the
  member's settings, so export/import and protected vaults include them.
  API: `GET /api/allocation?family=&member=&invest=`, `PUT /api/allocation`.

## [2026.12.024] — 2026-12-16

### Added

- **Monthly review — unexplained change**: the market effect is what is
  left once flows and FX are taken out, so it used to absorb missing
  operations and entry errors. When the data cannot attribute an
  account's change, it now goes to a new "Unexplained change" line
  instead, with a warning that lists the accounts to check and why: a
  cash, savings or crowdfunding account moving beyond normal interest
  (0.5 %, 3 %, 2 % of its value, €20 minimum) without a matching
  operation; operations recorded but no valuation entered that month; a
  first valuation with no starting balance. Unusually large market moves
  on listed accounts (e.g. over 15 % in a month for stocks, 40 % for
  crypto) stay in the market effect but are flagged. The drivers still
  add up to the change in net worth. API: `GET /api/review` gains
  `drivers.unexplained` and an `unexplained` block (`amount`,
  `share_pct`, `accounts`, `suspect`).

## [2026.12.023] — 2026-12-16

### Fixed

- **Household cash flow, current month**: recurring income and expenses
  whose date this month has already passed (salary of the 1st, rent of the
  5th…) were added again on top of the current bank balance, which already
  includes them, so the projected balance was overstated. Only occurrences
  still to come are now counted, as was already the case for loan
  repayments. The same fix applies to the cash-flow projection on the
  Income page.

## [2026.12.022] — 2026-12-16

### Added

- **Household cash flow** (new page, after Goals): what comes in and goes
  out of the household each month. Next 12 months: recurring income and
  expense rules plus loan repayments (Loans module schedule, insurance
  included; can be switched off), with the projected current-account
  balance. Last 12 months: income received, expenses and invested savings
  (deposits − withdrawals) from recorded operations. Monthly income,
  expenses, loans and savings capacity, savings rate and debt ratio; in
  the admin's family view, a per-member breakdown. Warns when the projected
  balance turns negative, when a recurring expense looks like a loan
  repayment (counted twice), and lists loans that end within 12 months.
  API: `GET /api/household?family=&member=&loans=`.

## [2026.12.021] — 2026-12-16

### Fixed

- **Wealth goals page**: each goal's chart now stays inside its card (it
  overflowed onto the assumptions text and the next goal); the scenario
  table headers are right-aligned like their values.
- **Observed-pace scenario** is now shown when assets have been falling
  (negative pace, no reach date, curve floored at 0) instead of silently
  disappearing, and the assumptions line states that the observed pace is
  computed on 12 months of assets, excluding debts.

## [2026.12.020] — 2026-12-15

### Fixed

- **Crowdfunding → "Évolution de l'encours" showed Bricks.co at 0,00 €.**
  The curve classified operations by the sign of the amount: purchases
  exported with a positive amount counted as repayments and pulled the
  outstanding capital down to 0. Operations are now classified by type
  (purchase/subscription, income, repayment or resale), the outstanding
  capital is tracked per project (a resale gain no longer eats the capital of
  other projects), and every platform is carried forward to the current month
  instead of dropping to 0 after its last operation.

## [2026.12.019] — 2026-12-15

### Fixed

- **Crowdfunding capture on Bricks.co enriched nothing** ("0 project(s)
  enriched"). The extension hooked `fetch`/`XMLHttpRequest` from its content
  script, which runs in Chrome's isolated world and therefore never saw the
  JSON responses of the Bricks app. Extension 1.3.3 adds a small script in the
  page's own world (`content-cf-main.js`) that observes those JSON responses
  read-only and relays them to the extension. The options page now shows how
  many JSON responses were captured.
- **Bricks.co "My projects" list redesign** (no more per-project links): the
  extension now reads each row's text (instalments received "58/120",
  remaining duration, cumulative income, date) and the server uses the
  remaining duration and income it sends.

## [2026.12.018] — 2026-12-15

### Added

- **Settings → Automation, stock prices: refresh at market open, at market
  close, or both** (Euronext hours, Paris time, Monday to Friday: 09:15 and
  17:45, a quarter of an hour after the open and the close). A regular
  interval is still available. New default: at the close; a frequency
  already chosen in 2026.12.017 is kept.

## [2026.12.017] — 2026-12-15

### Added

- **Settings → Automation**: each user chooses, per source, whether the
  server refreshes it on its own and how often (every 1, 2, 3, 6 or 12 hours,
  daily or weekly, at a chosen hour, Paris time), and sees the last and next
  run.
  - Crypto wallets (Ledger…): previously a fixed daily refresh at 06:00, now
    configurable (default unchanged).
  - Stock prices and listed assets (PEA, CTO, accounts with a symbol): new
    automatic refresh, daily at 18:00 by default. Until now prices were only
    refreshed by hand. Several runs on the same day update today's automatic
    value; a value entered by hand is never overwritten.
  - Crowdfunding stays fed by the browser extension (the server cannot log in
    to the platforms).
- Environment variables `PAT_AUTO` and `PAT_QUOTES_AUTO` to turn automation
  off on a server. `PAT_CRYPTO_MAX_AGE_H` is no longer used.

## [2026.12.016] — 2026-12-15

### Fixed

- **Crypto wallets: the account value stayed frozen after automatic
  refreshes** (e.g. Ledger stuck at its last manual refresh). The daily
  background refresh scanned the wallet but closed its database connection
  without committing the last step, so the new valuations were rolled back
  while the "last refresh" time moved forward. The background refresh now
  commits after each wallet.

## [2026.12.015] — 2026-12-15

### Fixed

- **Data reliability: "empty auto source" false positive** on crypto wallets
  and crowdfunding platforms (e.g. Ledger, Bricks.co, La Première Brique).
  These automatic accounts are fed by the Crypto and Crowdfunding modules and
  have no ticker symbol by design; the check now only flags automatic
  accounts that have neither a symbol, nor positions (stocks), nor a linked
  wallet or platform.

## [2026.12.014] — 2026-12-15

### Fixed

- **Crowdfunding capture: "Send" was refused with "Token with 'crowdfund'
  scope required"** although a crowdfund token was configured. Chrome also
  sends the browser's Patrimony session cookie with the extension's requests,
  and the server authenticated the cookie first, so the token and its scope
  were ignored. An explicit `Authorization: Bearer` token now takes precedence
  over the session cookie (an invalid token no longer falls back to the
  cookie), and the extension no longer sends cookies at all
  (`credentials: 'omit'`).
- **Patrimony Capture extension 1.3.2**: when enabling Crowdfunding capture,
  a refused access request now names the missing sites and shows Chrome's
  exact error, with how to grant access by hand.

## [2026.12.013] — 2026-12-14

### Changed

- **Settings is now organised in tabs** instead of a wall of tiles: Account
  (password, language, recovery key), Data (backup, exchange rates, tax
  assumptions), API access (extension download and tokens), Family, Audit
  log, Updates and About. Only the tabs relevant to the account are shown
  (admin-only and protected-account sections stay hidden as before), the last
  tab used is remembered on the device, and « Update to X » switches to the
  Updates tab to follow the update. The tab bar scrolls sideways on phones.

## [2026.12.012] — 2026-12-14

### Fixed

- **API tokens could not be revoked reliably**: Settings → API access now
  asks for confirmation in the app's own dialog instead of the browser's
  `confirm()` box (which the browser can block, making the click do
  nothing), shows the server's error if revocation fails instead of failing
  silently, and uses a real button that stays visible on narrow screens.

## [2026.12.011] — 2026-12-14

### Fixed

- **Manual update now shows what is happening**: after « Update to X », the
  Settings → Updates card follows the host applicator every 5 s (request
  pending, update in progress, server restarting) and reloads the page on the
  new version, instead of staying on the old state until a manual reload. The
  « What's new » window says when a request is already pending, and an error
  (already up to date, request already pending) now refreshes the card.
- A warning appears when the applicator has not picked up a request after
  3 minutes (timer stopped or service failing), with its last run time.
- An « Update to X » button is now shown directly in the Settings → Updates
  card (it was only inside the « What's new » window).

### Added

- **Applicator log in Settings → Updates**: the last 40 lines of
  `data/updates/update.log` (written by the host applicator), so a failed or
  ignored update can be diagnosed from the interface. `GET /api/update` now
  returns `log` and `applier.running` / `applier.running_at`.

## [2026.12.010] — 2026-12-14

### Added

- **Wealth goals**: set a target amount and date, choose which accounts
  count toward it (debts optional) and track progress against it.
- **Trajectory scenarios**: prudent, central, favourable and observed-pace
  projections with stated assumptions, plus the required monthly saving to
  stay on track.
- **FIRE integration**: a `fire` goal derives its target from monthly
  expenses and the configured safe withdrawal rate.
- New **`GET/POST/PUT/DELETE /api/goals`** endpoints; goals are included in
  export/import and vaults.

## [2026.12.009] — 2026-12-14

### Added

- **Browser extension download in Settings**: Settings → API access
  (extension) now has a "Download the extension" button that serves a zip of
  the Patrimony Capture extension shipped with this server (always the
  server's version), with the installation steps next to it and the address
  of the instance to enter. New endpoints `GET /api/extension` (version) and
  `GET /api/extension/download` (zip), session required; scoped tokens
  cannot use them. The Docker image and the desktop build now include the
  `extension/` folder.

## [2026.12.008] — 2026-12-14

### Fixed

- **Patrimony Capture extension 1.3.0**: "Test connection" now asks Chrome
  for access to the instance URL before calling it. Access is granted per
  exact origin (scheme, host and port), so after the move from
  `http://…:8020` to `https://…:8443` the test failed with "Failed to
  fetch" until the settings were saved. "Test" and "Save" both request it
  first and check the answer, and errors now say what is wrong: access
  refused, server or certificate unreachable, invalid token (401) or wrong
  token scope (403). The popup also points to a missing access grant.
  Reload the extension in `chrome://extensions` after updating its folder.

## [2026.12.007] — 2026-12-13

### Added

- **Data reliability**: a per-account freshness score weighted by the account
  value, highlighting stale, missing and manual vs automatic accounts with
  their last-update dates.
- A **"to verify" list**: missing exchange rates, stale prices, suspicious
  jumps and missing acquisition cost.
- New **`GET /api/reliability`** endpoint exposing the computed reliability
  data.

## [2026.12.006] — 2026-12-13

### Added

- **Monthly review**: a per-month balance sheet that explains the change in
  net worth through deposits, withdrawals, income and expenses, together with
  the market effect, the FX effect and the debt movement, so every part of the
  delta is accounted for. The panel sits at the top of the Evolution page,
  with month-by-month navigation (◀ ▶); the figures come from
  `GET /api/review?ym=YYYY-MM`.
- **Month-over-month and year-over-year views**: each month is compared with
  the previous month (M-1) and the same month last year (N-1), and the
  transactions behind the figures can be inspected in detail.
- **Discreet mode**: applies to the review — amounts are masked (•••) while
  percentages stay visible.

## [2026.12.005] — 2026-12-13

### Fixed

- **Host updater**: the release-branch check ran git as root and failed with
  "dubious ownership" under systemd, so every update was refused; it now runs
  as the repository owner and reports git errors as such.

## [2026.12.004] — 2026-12-13

### Security

- **Trusted origins must use HTTPS too when `COOKIE_SECURE=1`**: an `http://`
  entry in `TRUSTED_ORIGINS` no longer bypasses the HTTPS requirement of the
  CSRF check. Invalid entries (other scheme, path, query, fragment, userinfo,
  or `http://` behind TLS) are dropped at startup with a warning on stderr.

## [2026.12.003] — 2026-12-13

### Security

Fixes from an external audit (ChatGPT, on 2026.12.002), each checked against the
code first.

- **Token scopes could be bypassed with a malformed `Host` header**
  (GHSA-86qp-5c8j-p5mr / CVE-2026-48710). The `capture` and `crowdfund` token
  checks read `request.url.path`, which Starlette ≤ 1.0.0 rebuilds from `Host`:
  `Host: x/api/accounts?` let a capture token read `/api/tokens` (reproduced,
  200). The checks now use the routed path (`scope["path"]`), and FastAPI goes
  from 0.115.6 to 0.168.0 with Starlette pinned to 1.10.0 (fixed in 1.0.1).
- **CSRF check on the full origin**: scheme, host and port parsed and compared
  with `Host` (default ports normalised, `https` required when
  `COOKIE_SECURE=1`, `null`/paths/userinfo refused, optional
  `TRUSTED_ORIGINS`). Without `Origin`, a browser `Sec-Fetch-Site` other than
  `same-origin`/`none` is refused.
- **No text interpolated in inline `onclick` handlers** anymore (member names,
  file name, update URL, platforms, estate kinds): the browser decodes `&#39;`
  before running the handler, so a name with a quote broke out of the string.
  These buttons now use `data-act` attributes and one delegated listener.
- **LAN transport**: new `docker-compose.lan-https.yml` overlay (Caddy, local
  certificate, `COOKIE_SECURE=1`, app no longer published in HTTP), and
  `BIND_ADDR` to publish on `127.0.0.1` only. Default unchanged (`0.0.0.0`) so
  running installs keep working.
- **Host updater**: refuses older versions and tags not on `origin/main`,
  optional signed-tag check, **automatic rollback** (old tag + database backup)
  when an update fails after restart, systemd sandboxing, `PAT_COMPOSE_FILE`
  accepts several files, and the build-cache clean-up no longer wipes the whole
  host cache (`docker builder prune --filter until=168h` instead of `-af`).

## [2026.12.002] — 2026-12-12

### Fixed

- **Discreet mode keeps percentages** — only absolute amounts are hidden;
  percentages, relative performance and base-100 charts stay visible (the
  dashboard index comparison showed nothing in discreet mode). Donut tooltips
  and legends show each share in %.
- **Two amount leaks in discreet mode**: the Evolution page showed every
  amount (euro axis, tooltips, "what moves" list), and the real-estate detail
  "m² × €/m²" let one recompute the hidden estimate.

### Changed

- **Escape closes the open modal**, through its Cancel button when it has one.
- Clean-up after the router split: tests target the real modules, `src/app.py`
  keeps only what it uses (173 → 44 imported names, no pyflakes warning),
  unused helpers removed, docstrings fixed. No behaviour change.
  Tests: 272/272.

## [2026.12.001] — 2026-12-12

### Added

- **In-app updates** — the server checks GitHub Releases hourly (configurable,
  can be disabled), shows every release newer than the installed one, and lets
  the admin request an update manually or automatically. Docker installs are
  updated by a host-side applier (systemd timer); desktop builds notify and
  link to the release.
- **Release workflow** — pushing a `YYYY.MM.NNN` tag publishes the GitHub
  Release, with notes taken from this changelog.

### Security

- **Content-Security-Policy and hardening headers** on every response
  (`frame-ancestors 'none'`, `object-src 'none'`, `base-uri 'self'`,
  `form-action 'self'`), plus `X-Content-Type-Options: nosniff` and
  `Referrer-Policy: same-origin`.
- **Origin check (CSRF)** on POST/PUT/PATCH/DELETE: a request whose `Origin`
  does not match the host is refused (403) unless it carries a bearer token.
- **PBKDF2 raised to 600,000 iterations**, stored in the hash; existing
  120,000-iteration hashes still verify and are re-hashed at the next login.

### Changed

- `src/app.py` split into FastAPI routers (`src/routes/`, one per domain) and
  shared modules (`config`, `db`, `security`, `models`, `errors`, `static`);
  no behaviour change, same 117 routes.
- Python 3.11 or later is now required (clear error at start-up otherwise).

### Fixed

- Tests no longer depend on the current date (estate resale and Monte-Carlo
  cache tests); update tests no longer depend on the installed version.
  Tests: 272/272.

## [2026.09.074] — 2026-09-13

### Added

- **macOS desktop build** — `Patrimony-macOS.zip`: a self-contained
  `Patrimony.app` for Apple Silicon (no Python, no Docker), built by CI on
  macOS runners and attached to each release alongside
  `Patrimony-Windows.zip`. Data lives in a `data/` folder next to the app
  (fallback: `~/Library/Application Support/Patrimony` when the app runs
  from a read-only location); user guides in FR / EN / DE / LU included.

### Changed

- Desktop launcher: a `desktop.log` file now records the native-window
  state (opened / browser fallback) next to the app, for support.

## [2026.09.073] — 2026-09-12

### Fixed

- Brand logo (`public/logo.png`): removed the baked checkerboard pattern that
  showed inside the counters of P, A, R and O in the PATRIMONY wordmark —
  the counters are now truly transparent.

### Added

- "DATA SOVEREIGNTY" tagline under the PATRIMONY wordmark, matching the style
  used by the other project logos (uppercase, letter-spaced, flanked rules).

## [2026.09.072] — 2026-09-10

### Security

- Encrypted-backup passphrase minimum raised from 8 to **12 characters**
  (`POST /api/export/encrypted` and `scripts/backup.py`), aligned with
  `MIN_PASSWORD_LEN` for accounts. The backup artifact carries the whole
  patrimony and is meant to leave the instance (external drive, cloud) —
  it deserves the strictest rule, not the loosest (review feedback).
- Import is deliberately unchanged: existing backups with shorter
  passphrases (8-11) remain restorable.
- Front-end: hint + client-side export check updated in the four
  languages; the now-unused l10n key removed (no dead keys).
  Tests: 233/233.

## [2026.09.071] — 2026-09-10

### Fixed — Desktop POC feedback (tested by Fred on Windows)

- **Export buttons in the desktop app**: `<a download>` downloads are
  silently blocked by the Windows WebView, so Export did nothing (Restore,
  which uses a file-input dialog, worked). The launcher now exposes a
  `save_file` API (`window.pywebview.api`) and the front-end routes all
  three exports (JSON, CSV, encrypted backup) through a native « Save as »
  dialog when running in the desktop app; browser behaviour unchanged.
- **Window sizing**: the app window opened at 1240×840 (taller than many
  screens) — it is now sized from the actual screen (up to 1320×880,
  minimum 760×540), and the content column was widened (max-width
  1180→1600) so the layout fills the window when enlarged.
- i18n ×4 (one new key: `saveOk`).
- **Windows Defender false positive** (« Behavior:Win32/DefenseEvasion.A!ml »,
  reported by Fred after first run): switched the build from onefile to
  **onedir** (onefile self-extracts into %TEMP% and re-executes — the exact
  pattern Defender's ML flags), added Windows **version metadata**
  (company/product/version) to the executable, and documented the
  false positive with the « Actions → Allow » procedure in all four end-user
  guides. Code signing remains the definitive fix (to be decided later).
  **Update (2026-09-12):** the report is resolved — Microsoft confirmed
  the false positive and removed the detection; the current build is no
  longer flagged.
- **Disclaimer** added (in-app login screen + README): personal project
  built for fun, best-effort figures, nothing here is professional advice.
  Translated into the four UI languages; operators can override the text
  via the `DISCLAIMER` env var.
  Tests: 233/233.

## [2026.09.070] — 2026-09-10

### Added — Patrimony Desktop (proof of concept, Windows)

Turn-key desktop packaging so non-technical users can run Patrimony at home
with no server, no Docker, no cloud account — the app IS the server:

- `desktop/launcher.py`: starts the bundled backend (uvicorn, random free
  port on 127.0.0.1), opens a native window (pywebview/WebView2; falls back
  to the default browser), data lives in `./data` next to the executable.
- `desktop/patrimony.spec`: PyInstaller one-file build (bundles Python,
  FastAPI/uvicorn, `public/` UI and VERSION); icon generated from the logo.
- `.github/workflows/desktop-build.yml`: builds `Patrimony.exe` on
  windows-latest (smoke test: launcher starts, API responds), packs
  `Patrimony-Windows.zip` with end-user guides in French, English, German
  and Luxembourgish (LISEZ-MOI / README / LIESMICH / LIES-MICH).
- First run: generates a random admin password, printed to console on first
  launch (saved to `data/admin_password.txt`); on LAN deployments,
  `ADMIN_PASSWORD` env var is required — the server refuses to start with
  the demo default `change-me`.
  Settings). Verified locally on the frozen binary: fresh DB creation,
  login, UI served, data directory next to the executable.

## [2026.09.069] — 2026-09-10

### Added — PWA polish (mobile app-like experience, Fred: « oui stp »)

- `short_name: "Patrimony"` added to the manifest so the home-screen icon
  shows the compact name (the long name stays in app switchers/info).
- Verified with Chrome DevTools Protocol on the live app: manifest parsed
  with no errors, `installabilityErrors: []`, service worker registered and
  controlling (versioned `patrimony-<VERSION>` cache, navigation
  network-first, API never cached). « Ajouter à l'écran d'accueil » now
  yields a full-screen standalone app. Tests: 233/233.

## [2026.09.068] — 2026-09-09

### Fixed — stale front-end after deployments (mobile refonte invisible on
phone despite the live instance serving v067)

Root cause: the static mount sent no `Cache-Control` header, so browsers
apply a heuristic freshness and may serve an old `index.html` for days
without revalidating. Fix: `NoCacheStatic(StaticFiles)` subclass — every
200 response now carries `Cache-Control: no-cache` (mandatory revalidation:
304 if unchanged, 200 with the new file otherwise). The single-file SPA is
now always current on the next open. Tests: 233/233.

## [2026.09.067] — 2026-09-09

### Changed — Mobile navigation overhaul (Fred: « revoir l'interface sur
téléphone — pas terrible le menu »)

- Bottom bar rebuilt: 5 tabs only — Tableau de bord · Actifs · Opérations ·
  Revenus · Plus (⋯). The dedicated asset pages (Actions, Assurance vie,
  Crédits, Immo & TCO, Crypto, Crowdfunding) no longer scroll in the bar:
  tapping Actifs opens a **bottom sheet** (handle, dimmed backdrop) listing
  the overview + the six dedicated pages; Évolution / Simulateurs /
  Paramètres / Déconnexion live in the Plus sheet (separator before the
  logout action). The Discreet toggle stays one tap away in the bar.
- Active-tab logic updated: the dedicated asset pages light up « Actifs »,
  Évolution/Simulateurs/Paramètres light up « ⋯ Plus » on mobile (desktop
  highlighting unchanged, and the dormant Simulateurs highlight — navFire
  renamed navSim in v065 — now works on both).
- New global bottom-sheet component (`.sheet` / backdrop / slide-up) reused
  by both sheets; safe-area padding for notched phones; bar items stretch
  evenly (flex 1) with bigger touch targets.
- Desktop navigation untouched. i18n ×4 (one new key: `navMore`). Tested in
  an emulated 390×844 viewport: bar shows 5+Discreet, both sheets open and
  navigate, highlights follow. Tests: 233/233 (UI only).

## [2026.09.065] — 2026-09-09

### Added — Simulators page + hierarchical menu (UI, step ② of the Fred
chantier — backend v2026.09.064)

Demande Fred : ① le menu traite Actions, Assurance vie… comme des
sous-parties d'Actifs ; ② la page Indépendance devient une page plus large
de simulateurs.

- Menu : « Actifs » devient le parent visuel — Actions, Assurance vie,
  Crédits, Immo & TCO, Crypto et Crowdfunding passent en sous-niveau
  (décalés, classe `nav-sub`, graisse réduite ; rangée mobile inchangée) ;
  « Indépendance » devient « 🔮 Simulateurs » (clé `navSim`, l'ancienne
  `navFire` supprimée ×4 langues).
- Page Simulateurs : trois onglets (`simView`) — 🔮 Projection, 🔥 FIRE,
  🏦 Rente. L'onglet FIRE reprend à l'identique l'ancienne page (verdict
  d'indépendance, sensibilité, Monte-Carlo bootstrap).
  - Projection (route /api/sim/project) : capital de départ, versement
    mensuel, rendement, inflation, horizon — capital final nominal + en
    euros actuels, total versé, intérêts cumulés ; courbe 3 lignes
    (nominal / réel / versements cumulés).
  - Rente (route /api/sim/rente) : capital disponible + type de rente
    (certaine : durée au choix / à vie : taux de retrait / perpétuelle :
    intérêts seuls) — rente mensuelle et annuelle, pouvoir d'achat au
    terme, capital restant au terme, cumul versé ; courbe du capital.
  - Les champs des nouveaux onglets sont pré-remplis une fois, depuis les
    mêmes sources réelles que FIRE (patrimoine net, épargne mensuelle des
    règles de revenus, hypothèses persistées fire_*).
- i18n ×4 (31 clés nouvelles, `navFire` retirée), audit visuel des deux
  nouveaux onglets et du menu (sous-entrées indentées sous Actifs).
  Tests : 233/233 (UI seule — backend v064 inchangé).

## [2026.09.064] — 2026-09-09

### Added — Simulators backend (v2026.09.064, step ① of the Fred chantier
« page plus large qui parle de simulateurs » — UI in v2026.09.065:
Independance page becomes « Simulators », menu sub-levels under Assets)

Demande Fred 2026-09-09 : élargir la page Indépendance (FIRE) en page de
simulateurs — projection classique / intérêts composés, Monte-Carlo (déjà
dans FIRE), inflation, revenus/dépenses (déjà dans FIRE), rente potentielle.
Nouveau moteur pur `src/sim.py` (zéro I/O — même discipline que fire.py),
routes GET /api/sim/project et /api/sim/rente.

- `src/sim.py` :
  - `project(principal, pmt_month, r_pct, i_pct, years)` — intérêts composés
    MENSUELS (taux mensuel équivalent), versements constants en fin de mois,
    euros nominaux ; sorties : séries annuelles capital nominal / réel
    (déflaté de l'inflation) / cumul des versements, capital final nominal
    et réel, total versé, intérêts cumulés.
  - `rente(principal, mode, r_pct, i_pct, years, swr_pct)` — rente mensuelle
    potentielle : `years` = rente certaine (PMT = P·r_m/(1−(1+r_m)^−n), le
    capital s'épuise au terme), `life` = retrait du taux soutenable
    (P·swr/12, règle des 4 %), `perp` = intérêts seuls (capital intact) ;
    sorties : rente mensuelle/annuelle, pouvoir d'achat de la rente au terme
    (inflation), série du capital, cumul versé.
- Routes : GET /api/sim/project, GET /api/sim/rente — mêmes conventions que
  fire (membre requis, défauts rendement/inflation/swr = settings fire_*,
  validation des plages, années civiles à partir de l'année courante).
- Tests : `tests/test_sim.py` (8 tests — formules vérifiées indépendamment :
  composé annuel vs mensuel, PMT certaine, capital épuisé/stable, déflation).
  Suite complète 233/233.
- Le moteur FIRE existant (src/fire.py, Monte-Carlo inclus) est inchangé —
  il devient l'un des simulateurs de la page (UI v2026.09.065).

## [2026.09.063] — 2026-09-09

### Added — Charts everywhere: UI (loans / Immo & TCO / Crypto / Crowdfunding)
(step ② UI of the charts chantier — backend v2026.09.062)

Demande Fred « les mêmes graphiques » sur les 4 pages. Rendu par les mêmes
helpers Chart.js que v061 (palette, légendes `.legend .li/.dot`), zéro calcul
côté front (les routes curve font tout).

- Crédits (page loan) : panel « Capital restant dû » — courbe multi-lignes
  (une par crédit + le total du filtre en trait clair épais), arrêtée au mois
  courant (la légende montre le restant théorique AUJOURD'HUI ; la projection
  au terme reste dans le tableau) ; le segment Tous/🏠/🚗/🛒 filtre la courbe ;
  donut « Répartition du restant dû » = restants DÉCLARÉS (source de vérité,
  jamais de devise mélangée : prêts non convertibles exclus).
- Immo & TCO : vue Locations — courbe de la valeur totale des biens (history
  ids, fin de mois) + donut par bien (dernière valorisation) ; vue Coûts —
  courbe du coût cumulé par fiche (route tco/curve, chaque point = le même
  calcul métier que les cartes) + donut de la part du coût à date.
- Crypto : courbe mensuelle de la valeur par compte (snapshots, USD — devise
  de la page) + donut par wallet (dernière valeur). Les panels accompagnent
  la liste (refresh compris).
- Crowdfunding (aperçu) : « Évolution de l'encours » — courbe par plateforme
  + total (le donut par plateforme existait déjà : pas de doublon).
- Robustesse du rendu : `chBlank` masque le canvas au lieu de le détruire
  (un redraw après un état vide retrouve l'élément — bugs de re-rendu des
  vues corrigés) ; `chDoughDraw` accepte des formatteurs (USD pour la page
  crypto) ; `cw/curve` évite de doubler la valeur quand un snapshot porte
  une ligne globale (token NULL) + des lignes par token (cas du seed démo :
  3 763,67 $ au lieu de 7 527,34 $ — cohérent avec la page).
- i18n ×4 (18 clés nouvelles), audit visuel : légende des lignes entièrement
  visible (chartbox 270 px dans les chart-rows). Tests 225/225.

## [2026.09.062] — 2026-09-09

### Added — Charts everywhere: backend curves (loans / TCO / crypto / crowdfunding)
(step ② backend of the charts chantier — UI in v2026.09.063)

Demande Fred « les mêmes graphiques » (courbes + donuts) sur Crédits,
Immo & TCO, Crypto, Crowdfunding. Design `claude/design-charts-partout-2026.md`
(never pushed). Toutes les routes curve → `{labels:[ym], series:[{key,name,…,
values}]}` — zéro calcul côté UI (helpers v061 réutilisés).

- `GET /api/loans/curve` — capital restant dû par prêt actif amortissable :
  échéancier théorique (mêmes maths que paid_breakdown : amortissement
  français, n dérivé de la mensualité), aligné sur l'union des mois du plus
  ancien départ au plus long terme (0 avant/après chaque prêt). Devise
  convertie en EUR (taux BCE ≤ jour) ; prêt sans taux → omis + `fx_missing`.
  L'UI filtre par segment (Tous/🏠/🚗/🛒) et somme.
- `GET /api/tco/curve?months=` — coût total cumulé par fiche (véhicules +
  biens sans fiche, mêmes règles d'ownership que l'overview), mois par mois,
  chaque point = `estate.item_costs(asof = fin de mois)` : AUCUNE logique
  dupliquée, courbe exactement cohérente avec les KPI à date.
- `estate.item_costs` gagne la dimension rétroactive : les imputations sont
  filtrées par `op_date ≤ asof` et l'apport d'un véhicule n'existe qu'à
  partir du mois d'achat (les appels existants, asof = aujourd'hui, sont
  inchangés — une opération future n'était de toute façon jamais payée).
- `GET /api/cw/curve` — valeur mensuelle des wallets par compte : dernier
  snapshot cw_history du mois (tous jetons sommés), en USD — la devise de la
  page Wallets crypto (le bilan EUR reste calculé à l'agrégation). En prod
  la courbe démarre au premier refresh/scan (les prix historiques ne sont
  jamais rachetés) — la démo (wallet seedé depuis 2024-01) l'illustre.
- `GET /api/cf/curve` — encours de la créance (capital encore dû) par
  plateforme, reconstruit des cf_operations datées : souscription (montant
  < 0) → encours + ; opération positive de type revenu (règle LIKE du
  module) → sans effet ; tout autre positif (remboursement, revente) →
  encours − (plancher 0). Les mois sans mouvement reportent l'encours du
  mois précédent. Le donut par plateforme de l'aperçu suffit (pas de doublon).
- Tests : 5 nouveaux (tests/test_charts_curve.py, membres dédiés `cv_*`) —
  forme des courbes crédit (décroissance théorique, 0 avant le départ),
  rétroactivité TCO (imputation datée n'apparaît qu'à son mois, dernier
  point = KPI overview), snapshots crypto mensuels + conversion EUR (taux de
  test nettoyé ensuite — base partagée), encours crowd (revenus sans effet,
  op non validée ignorée). Suite 225/225.

## [2026.09.061] — 2026-09-09

### Added — Charts on Actions / Life-insurance pages, argus & estimates UI
(step ④ UI of the dedicated pages chantier — backend v2026.09.060)

Design `claude/design-charts-residual-2026.md` (never pushed).

- Actions page: portfolio value curve (month-end, PEA & CTO accounts via
  `/api/history?ids=`, trailing months with 0 before the first valuation —
  no misleading flat start) + holdings doughnut (positions aggregated by
  symbol with an « Other / cash » slice when account value exceeds the sum
  of positions) + color-coded legend with amounts.
- Life-insurance page: contracts value curve (euro funds + unit-linked) +
  doughnut euro funds vs unit-linked + legend.
- Vehicle cost sheet: residual value (argus) + estimation date fields in
  the edit modal (annual input, gentle reminder text). When a residual value
  is set, the first KPI becomes « Net cost to date » = cash-out − resale
  (gross cash-out and argus as the sub-line, estimation date + ⚠ « N months
  old — refresh due » badge when stale > 12 months). Monthly/annual/term
  cards unchanged (gross figures remain visible).
- Real-estate estimate UI: area (m²) + reference €/m² fields in the asset
  modal (class immobilier only, with hint that it is never applied
  automatically); the Rentals sheet shows « Indicative estimate : X (a m² ×
  p €/m² reference) » with an « Apply to valuation » button (creates a
  manual valuation dated today through the existing endpoint, then
  re-renders). Loc overview now exposes `estimated`.
- Demo seed unchanged (65 m² × 2 800 €/m² → 182 000 € estimate; Tesla argus
  28 000 € from 2025-06 → net-to-date 9 340 € with the stale badge).
- Reuses the existing panel/card/chart-row CSS and Chart.js; legends use
  the house `.legend .li/.dot` classes. Full i18n ×4 parity.
- Fix in the est module: `let kpis` was declared twice (function scope +
  inner block scope) so the vehicle branch reassigned only the block
  variable and the render crashed with « kpis.map is undefined » — single
  declaration, branch assigns the function variable.
- Tests: suite 220/220 green (no python behaviour change beyond the
  `estimated` loc payload field).

## [2026.09.060] — 2026-09-09

### Added — Charts data + residual values backend (page-curves, vehicle
resale & real-estate estimate — step ④ of the dedicated pages chantier)

Design `claude/design-charts-residual-2026.md` (never pushed), decided on
2026-09-09 (« graphs for actions/life-insurance/credits… argus once a year
for the car… estimate for real estate ») with recommended options
(no answer within the timeout).

- `GET /api/history?ids=1,2,3`: series = SUM of the requested accounts
  (same month-end conventions as the class aggregation — last valuation ≤
  month end, FX → EUR via ECB or manual override). Response contract
  `{labels, values, current}` for the page-level curves; without `ids` the
  historical class-aggregated contract is strictly unchanged.
- Vehicle residual value (argus): `tco_items.resale_value` + `resale_date`
  (manual annual input — no paid external API, no credentials). Guards:
  value ≥ 0, real ISO date. Overview exposes `resale_value`, `resale_date`,
  `resale_months`, `resale_stale` (> 12 months soft reminder) and
  `net_to_date` = total_to_date − resale value — the « what it really cost
  me » figure. PUT only touches resale when the client sends it
  (`exclude_unset`) so older UIs never wipe it.
- Real-estate indicative estimate: `accounts.area_m2` + `accounts.price_m2`
  (reference €/m², immo class only — 400 otherwise) exposed as `estimated`
  (= area × price) in account payloads. Never a valuation: applying it is a
  manual act through the existing `POST /api/accounts/{aid}/valuation`.
- Demo seed: Appartement 65 m² × 2 800 €/m² (estimate ≈ 182 000 €); Tesla
  argus 28 000 € dated 2025-06-30 (> 12 months — stale badge visible,
  net-to-date ≈ 9 340 €).
- Tests: 8 new (test_charts_residual.py — estimate store/preserve/guards,
  history ids filter + legacy contract, resale net/stale/preserve/guards,
  apply-estimate flow, ghost overview shapes). Suite 220/220 green.

## [2026.09.059] — 2026-09-09

### Added — Locations & TCO module UI (🏠 Immo & TCO page — step ③ UI)

Fourth step of the dedicated pages chantier, UI of the v058 module (backend
`src/estate.py`, design `claude/design-locations-tco-2026.md`, never pushed).

- New page `#pageEst` (nav « 🏠 Immo & TCO » between Crédits and Crypto) with
  two segments — Rentals (🏘) and Costs-TCO (🚗).
- Rentals: per real-estate property — active contract (tenant, rent, deposit,
  lease period) or « vacant » state with last contract, KPIs (received vs
  expected 12m with receipt progress bar, occupancy « X months out of Y »,
  gross yield with net / net-financial sub-line, cumulative received), 12m
  receipts table, actions: new contract / edit / close (asks lease end) /
  receive a rent (modal: operation date, covered month, amount pre-filled
  with the rent, receiving account) / delete receipt (cascade removes the
  materialized income transaction).
- Costs-TCO: one panel per tracked object — vehicles (outside net worth) and
  real-estate cost sheets (ghost « no sheet — loan only » entries get a
  one-click sheet creation). KPIs vehicle: total to date (acquisition =
  down-payment + paid installments, sub-line with category chips), per month
  (over N months owned), per year, at loan term (with real months-left);
  KPIs real estate: total (loan · expenses split), loan paid (interest +
  insurance), imputed expenses, last-12-months flow; yearly cost table (loan
  vs imputations vs total). Actions: impute an expense (unmapped expenses
  picker: date · amount · note · account, category per object kind), edit /
  delete sheet, new vehicle sheet.
- Backend precision: `loans.paid_breakdown` now exposes `scheduled_payments`
  (installments actually scheduled until the last adjusted one, computed
  without the today bound) and the TCO payload a real `months_left`
  (= scheduled − paid) — the term card shows « 7 months remaining » instead
  of the raw amortization ceiling.
- i18n ×4 full parity (est* keys, dynamic categories labels); CSS reuse only
  (panel/cards/tablewrap/badge), no new stylesheet.
- Tests: unchanged suite 212/212 green (26 targeted estate/loans after the
  scheduled_payments change).

## [2026.09.058] — 2026-09-09

### Added — Locations & TCO module backend (🏠 step ③ of the dedicated pages chantier)

Third step of the dedicated pages chantier (design
`claude/design-locations-tco-2026.md`, never pushed — Fred GO with the
car-ownership precision: vehicle TCO is a full CASH cost including purchase).

- Locations: `loc_contracts` (per real-estate account: tenant, rent, deposit,
  start/end, soft close) + `loc_payments` (dated, covered month). A payment
  MATERIALIZES an income transaction on the chosen cash account
  (source_id `loc:enc:<id>`) — one entry, coherent treasury/income-actual;
  deleting the payment removes the linked transaction.
- `/api/loc/overview`: per property — expected vs perceived rents (12m +
  total), occupancy rate (months covered by active contracts ÷ months since
  first contract/opening), 12m imputed costs + credit interest/insurance,
  yields brut / net / net-financial (perceived − costs − credit ÷ value).
- TCO: `tco_items` (kind immo — linked account with loan auto-detected via
  loans.account_id — or vehicle OUTSIDE net worth, optional linked auto/conso
  loan, purchase date/price) + `tco_imputations` (one expense op → one item,
  one category). Imputations never create transactions.
- Vehicle TCO = full cash cost (Fred): down payment (purchase_price −
  loan principal) + paid installments (capital + interest + borrower
  insurance, derived from the loans module via `loans.paid_breakdown` —
  yearly breakdown by civil year) + imputed expenses; total at loan term;
  per-month/per-year smoothing; yearly table → « keep vs replace » reading.
  Immo TCO = paid interest + insurance + imputed expenses (purchase stays out
  — valued asset).
- `src/estate.py` pure engine + 13 routes `/api/loc/*` `/api/tco/*`; guards
  (contract clash per property, categories per kind, loan type per kind,
  one active item per property, one imputation per transaction); exports /
  imports (`estate` section, after transactions/loans), vault copy_rows ×4,
  boot purge + family delete; demo seed: Weber contract since 2021-04 with
  monthly receipts (import-style, no materialized ops), Tesla Model 3 bought
  39 990 € (9 990 down + 30 000 € loan at 3.9 %) with imputed insurance /
  maintenance / fuel, property imputed tax + PNO.
- `loans.paid_breakdown(conn, loan_id, asof)`: theoretical yearly split of
  paid capital/interest/insurance since start_date (never counts a future
  installment — past-only ventilation).
- Tests: `tests/test_estate.py` (11 — CRUD/clash/guards, income
  materialization + cascade delete, exact overview math, full vehicle cash
  cost, ghost immo credit, imputation guards + unmapped list, family view,
  export/import round-trip, vault init copy). 212/212.

## [2026.09.057] — 2026-09-09

### Added — Loans module UI (💳 Crédits page + debts on dashboard)

Second step of the loans chantier (backend v056): the dedicated page and
dashboard wiring, legacy loan fields removed from the account form.

- New « 💳 Crédits » page (nav after Assurance vie): summary cards
  (remaining principal, monthly payments excl. insurance + insurance
  sub-line, interest remaining, earliest estimated end), type tabs
  (All / House / Car / Consumer), loans table (loan, type chip, remaining
  (≈ EUR when foreign), rate, monthly + 🛡️ insurance sub-line, estimated
  end or « never », linked property badge, 📉 curve / ↻ recompute / ✏️ /
  🗑 actions), add/edit modal (type, lender, currency, initial &
  remaining principal, rate, monthly excl. insurance, monthly insurance,
  start date, optional linked property, notes), note explaining the
  declared-remaining model (no double entry).
- Repayment curve now consumes the API schedule (`/api/loans/{id}/
  schedule`) — single amortization engine, the duplicated JS curve is
  gone (design decision D). Works from the Actifs row and the page.
- Recompute flow: ↻ proposes the theoretical remaining (modal with gap),
  Apply writes it back — never applied automatically.
- Dashboard: liabilities block under the asset donut (outside the
  breakdown) — 💳 Dettes with part % and per-type detail, tooltip
  « sum of remaining principals », hidden when no debt.
- Assets: the « − remaining · equity 📉 » line of a real-estate account
  now reads its linked loan (`/api/accounts` payload exposes `loan`).
- Account form: legacy loan_* fields (v033) removed — loans are managed
  in the dedicated page only.
- i18n ×4 for all new keys; member scope: page readable, writes are
  admin-gated as elsewhere.

## [2026.09.056] — 2026-09-09

### Added — Loans module backend (💳 Crédits)

First step of the dedicated-pages chantier (design
`claude/design-credits-2026.md`, validated by Fred): liabilities are now
tracked per loan instead of living on the real-estate account row.

- New `loans` table (owner-scoped, vault-aware like other data tables):
  type (`immo`/`auto`/`conso`), lender, currency, declared remaining
  principal (source of truth), annual rate, monthly payment excluding
  insurance, optional monthly insurance, start date, optional link to the
  real-estate account (`account_id` → equity display), soft-delete flag.
- Boot migration: legacy `accounts.loan_*` columns (v033 linked loan,
  immo only) are migrated into `loans` rows and neutralized on the
  account — idempotent, also run when a protected vault is opened. Demo
  seed now creates the loan as a module row.
- API: `GET/POST/PUT/DELETE /api/loans` (family/member scoping, soft
  delete, validation incl. monthly payment covering first-month interest),
  `GET /api/loans/{id}/schedule` (deterministic French-amortization
  schedule, computed on demand — no stored table), `POST
  /api/loans/{id}/recompute` (theoretical remaining vs declared, never
  applied automatically).
- `src/loans.py`: single amortization engine (exact port of the former JS
  curve), shared by list projections, schedule and recompute.
- `/api/summary`: `total_debt`/`net_worth` now aggregate the active loans
  (multi-currency via latest ECB rate ≤ today, `fx_missing` listed) +
  new `debt` block `{total_eur, per_type, part_pct, fx_missing}`.
- Export/import JSON round-trip carries the loans section; deleting an
  account unlinks its loan (loan survives, `account_id` nulled).
- Legacy API compatibility: creating a real-estate account with
  `loan_principal > 0` materializes the loan into the module.

## [2026.09.055] — 2026-09-08

### Added — Investissements UI: « 📈 Actions » & « 🛡️ Assurance vie » pages

Frontend of the Actions/AV chantier (backend v054). No backend change.

- Nav: two entries after Actifs — `Actions` (PEA/CTO) and `Assurance vie`.
- Actions page: net cards (value / cost / gain / dividends YTD), PEA &
  CTO sections with per-account rows (value, cost, gain, dividends,
  last valuation date + stale warning > 35 days) expanding to full
  per-line tables (symbol, label, qty, cost basis, cached price, EUR
  value, gain/Loss %, dividends) — cache prices only, never network at
  render; `↻ Refresh quotes` button (admin) calls `/api/actions/refresh`.
- AV page: net cards (value / cost / gain / withdrawals YTD) + contracts
  table (funds € / UC badge, value, cost, gain, contributions,
  withdrawals, dividends, last valuation).
- i18n fr/en/de/lu (keys parity checked programmatically), member views
  read-only, discreet mode honoured (mon()).
- Verified end-to-end in browser on the demo seed (EN + FR switch):
  PEA €26 384,73 (+31,92 %) · CTO €16 220,67 (+35,17 %) — AI.PA line
  Air Liquide · 12 · PRU 141,50 · cours 168,40 · 2 020,80 · +322,80
  (+19,01 %) · div 38,40 ; AV Linxea Avenir funds € 30 447,95 (+21,79 %).

## [2026.09.054] — 2026-09-08

### Added — Investissements backend (Actions PEA/CTO & Assurance vie pages)

First step of the Actions/AV chantier (design:
`claude/design-actions-av-2026.md`, never pushed): dedicated overview
routes — no schema change, everything reads existing
accounts/positions/dividend_events/prices/transactions/valuations.

- `GET /api/actions/overview`: PEA & CTO sections, per account (value =
  latest valuation — authoritative like the dashboard, cost from
  transactions or cost_basis, gain/%, inflows/outflows, dividends total &
  YTD) with full per-line positions payload (quantity, PRU, cached price,
  EUR value, gain, dividends).
- `GET /api/av/overview`: AV contracts (class épargne → funds €, bourse →
  UC), same metrics + withdrawals YTD.
- `POST /api/actions/refresh`: fresh Yahoo quotes for every active
  position symbol of PEA/CTO (once per symbol) into the `prices` cache —
  never writes valuations.
- Demo seed: PEA/CTO/AV wrappers set, new CTO « Boursorama » with 2
  positions + dividend events + cached prices, new AV « Linxea Avenir »
  (funds €).
- EUR conversion mirrors /api/summary (fx at valuation date, `fx_missing`
  list); member views read-only; 5 deterministic tests (191 total).

## [2026.09.053] — 2026-09-08

### Fixed — Current prices from DefiLlama for all tokens (staking shares)

The scan valued every token with Blockscout's `exchange_rate`, which is a
stale provider cache and — for staking tokens (stETH, eETH, …) — is
expressed per raw share: stETH appeared at ≈ ETH/taux-de-part, understating
the position by exactly the share rate (×1.31 stETH, ×1.49 eETH on the
real wallet).

- `scan_portfolio` now queries DefiLlama current prices for EVERY token
  with a balance (chain:`contract`) and for native coins
  (`coingecko:<id>`, since /prices/current ignores bare chain keys);
  Blockscout `exchange_rate` remains only as fallback.
- `_fetch_defillama_current_prices` now accepts full-prefix query strings
  (`ethereum:0x…` / `coingecko:ethereum`) grouped per prefix.
- Real wallet before/after (same refresh): stETH 4 152 $ → 5 419 $,
  eETH 1 755 $ → 2 620 $, ETH repriced live; wallet total 8 988 $ →
  11 094 $. History/series untouched; scan stays authoritative.

### Tests

- +2 deterministic (no network): llama override on staking token + native
  + fallback; native key mapping. 186 total.

## [2026.09.052] — 2026-09-08

### Added — Native movements capture (history fix)

- New `fetch_native_movements`: per wallet chain (present at last scan) it
  captures the native-coin ledger the ERC-20-only engine was blind to:
  external transactions (`value` received/sent), gas fees paid, and
  internal transactions (`/internal-transactions`, to/from filters, stable
  per-tx `index`). Legs are stored in `cw_transfers` with sentinel
  `log_index` (≥ 1e9, per-kind ranges) that can never collide with real
  ERC-20 log indexes; dedup is idempotent.
- Legacy native rows imported from the CWT database (partial capture,
  real log_index 0) are purged per chain on first native pass, so the
  rebuilt history has a single, complete representation of native flows.
- Wired into `refresh_wallet` between transfers and price enrichment
  (report key `native`); demo wallets never hit the network.
- On the real migrated Ledger wallet this removes the ~6 k$ phantom
  (historical series end 18.9 k$ → 12.9 k$ on the migrated base with the
  same token rows); residual series/scan gap is staking-share semantics
  (stETH/eETH raw-share balances), pre-existing, out of scope here —
  current value stays scan-authoritative.

### Tests

- 2 new deterministic tests (no network): native leg directions/amounts/
  sentinel sequences + idempotence; refresh wiring with scan native
  chains. 184 total.

## [2026.09.051] — 2026-09-08

### Added — Crypto wallets page (UI)

- New ₿ « Crypto » section (nav entry, after Actifs): header cards
  (wallet value / total cost / gain / tracked wallets, USD), wallets table
  (label, truncated address, value/cost/gain with reconciliation badge,
  chain chips + token/chain counts, last sync), expandable per-wallet token
  detail (chain, token, category, balance, price, value), add-wallet form
  (public address), manual refresh button with live status, wallet removal.
- Values in USD (narrow $ symbol, discrete mode respected); balances are
  the on-chain scan result — the estimated-transfer history gap is exposed
  as a badge with tooltip; i18n ×4; admin actions hidden in member view;
  demo wallet seeded with synthetic scans.
- Demo seed now materialises cosmetic scan rows + wallet last state.

## [2026.09.050] — 2026-09-08

### Added — Crypto wallets module (non-custodial, backend)

The Crypto Wallet Tracker engine is now a native Patrimony module feeding
the ₿ Cryptocurrencies class through derived auto accounts (one per wallet,
locked, zero double entry).

- **`src/crypto.py`** (~1 700 lines, ported from the CWT engine):
  - 22 EVM chains (Blockscout v2, parallel scans, native coin endpoint,
    pagination, spam filter at fetch time, per-item resilience);
  - DefiLlama current prices (batched, chain-prefixed) and historical daily
    series (200-day windows, idempotent `cw_price_cache`);
  - token transfers with dedup on `(wallet, chain, tx_hash, log_index)`;
  - daily series rebuild (unified timeline, UTC-noon alignment,
    backward-extrapolated prices, per-token weighted-average cost basis,
    orphan-token injection, live-portfolio anchoring);
  - **current value is scan-authoritative**: the « today » valuation and
    wallet overview use the on-chain balances; the reconstructed history is
    flagged with a `recon_pct` reconciliation field when it diverges;
  - auto accounts (class `crypto`, `valuation_mode='auto'`) with month-end
    EUR grid (ECB rates) + daily refresh at boot and 06:00 (thread, opt-out
    `PAT_CRYPTO_AUTO=0`), manual refresh button endpoint;
  - offline deterministic demo wallet (synthetic ETH history, no network);
  - vault seal copies, full export/import payload.
- **Schema**: 5 owner-scoped tables `cw_wallets/cw_transfers/cw_history/
  cw_price_cache/cw_scans`.
- **API**: 8 routes `/api/cw/*` (wallets CRUD, refresh + status, overview,
  tokens, monthly history) with family read-only views.
- **`scripts/migrate_crypto.py`**: one-shot CWT backup → module import with
  parity checks (wallets, per-chain transfers, history rows, final
  value/cost to the cent, date bounds, orphans, dedup integrity, auto
  accounts). Validated 17/17 against the real prod CWT backup.
- 18 new tests (`tests/test_crypto.py`) — suite at 182 passing.

> Note: the standalone CWT instance on the private LAN production server
> runs an outdated engine (it
> ignores staked positions such as stETH/eETH and its historical series
> diverge from on-chain balances); the module reads primary sources
> (Blockscout/DefiLlama) directly.

## [2026.09.049] — 2026-09-08

### Changed
- Dashboard class legend: the Crowdfunding class now counts its derived
  platform accounts as « plateformes » instead of « assets » (the class is
  fed automatically by the Bricks.co / La Première Brique accounts) — i18n
  ×4.

## [2026.09.048] — 2026-09-08

### Added
- Crowdfunding sub-views « Delays » (platform late badge + auto-overdue list,
  severity buckets, received vs expected, months without interest) and
  « Performance » (per-platform table: deposited / balance / in projects /
  wealth / gain / annualised since first buy, editable deposited & balance —
  LPB in-projects value stays auto) — i18n ×4, discret, mobile.
- « Synchronisation » sub-view: setup steps for the capture extension and the
  latest ingestion report (captures, matched/enriched projects, filled fields,
  site-vs-export conformity table).
- Operations list pagination (200/page, all pages fetched server-side
  limit/offset).
- API token UI: new « crowdfund » scope (selectable, dedicated badge).
- Extension « Patrimony Capture » 1.2.0 : content script `content-cf.js`
  (porté du Crowdfunding Tracker — parseurs Bricks/LPB éprouvés), section
  popup « Envoyer / Capturer l'onglet », options dédiées (jeton portée
  crowdfund, autorisations 3 domaines) — envoi POST /api/cf/sync/ingest.

## [2026.09.047] — 2026-09-08

### Added
- Crowdfunding section (🧱 nav entry, page with Overview / Projects /
  Operations sub-views) for the crowdfunding module introduced in v046:
  - Overview: stat cards (total invested, capital outstanding, interest
    received/accrued, losses + latent, net gain), platform doughnut charts
    with count+amount legends, and a note on the automatic global-wealth
    linkage (no double entry).
  - Projects: searchable/filterable table (platform, status incl. late
    payment, real rate, ≈ estimated due date, royalty 🎵 badge, received
    interest) with full create/edit modal and delete.
  - Operations: platform exports (Bricks.co / La Première Brique) import,
    kind/status filtering, in/out/net chips.
- i18n FR/DE/LU/EN for the whole section (~110 new keys per language);
  full integration with discret mode, member consultation view and mobile
  layout (bottom nav bar includes the new entry).

### Notes
- The operations sub-view lists the 1000 most recent operations; full
  pagination is planned with the v048 additions (delays/performance/sync).

- Crowdfunding module: per-project tracking of equity/loan crowdfunding
  platforms (Bricks.co, La Première Brique) directly inside Patrimony —
  replaces the standalone Crowdfunding Tracker app (single source of truth).
  Backend: owner-scoped tables (`cf_projects`, `cf_operations`,
  `cf_platforms`…), full REST API under `/api/cf/*` (projects CRUD,
  operations history + xlsx platform-export import, platform metadata,
  overview with annualised returns, JSON export/import), extension sync
  endpoints (`POST /api/cf/sync/ingest`, `GET /api/cf/sync/report`) gated by
  a dedicated `crowdfund` API token scope.
- Derived "auto accounts" seam: each platform is materialised as a
  read-only auto-valuation account of the crowdfunding asset class
  (current value + month-end series + initial deposit) so dashboards,
  history, evolution and index simulations include the module without any
  duplicate manual entry. Manual crowdfunding accounts are rejected (400).
- One-shot migration script `scripts/migrate_crowdfunding.py` with built-in
  parity checks (counts, invested totals, platform values, LPB capital due).
- Vault integration: crowdfunding tables of a protected member are sealed
  in their encrypted vault (copy on init, clear-data purge).
- Demo seed now includes fictional crowdfunding platforms + projects.
- 12 new tests (164 total).

### Changed
- `/api/history`: per-class series are summed per month across all accounts
  of the class (a class can now hold several accounts; previously each
  account appended its own value, misaligning the series).
- Crowdfunding module tables live in the shared data schema (main database
  and vault memory databases).

### Fixed
- Manual-account, valuation and transaction routes refuse writes on module
  managed (auto) crowdfunding accounts.

- **Tax estimates consent gate (Fred 2026-09-07)** — the tax part
  (⚖️ Household tax assumptions in Settings + per-asset tax estimates)
  is now **disabled by default** until the member explicitly acknowledges
  the disclaimer:
  - Full 5-point notice (educational demo, no official/legal value, not tax
    advice, simplified rules, acknowledgment) shown inside a red dashed
    frame on both surfaces (settings panel + estimate modal).
  - Real validation: the user must **type the exact phrase** of the active
    UI language (`je confirme` / `I confirm` / `ich bestätige` / `ech
    bestätegen`) — the enable button stays disabled until the input matches
    (normalized: case, spaces, diacritics, so `ich bestatige` is accepted).
  - Consent stored per member in `localStorage` (`pat_tax_consent_v1_<user>`,
    ISO date), versioned (v1 — bump to re-ask if the notice text changes),
    revocable via a discreet « accepted on {date} — Revoke » line under the
    settings panel; estimates asked before consent show the gate first and
    run immediately after confirmation.
  - 12 new i18n keys ×4 languages; `#taxBody` is hidden by default in the
    markup itself (disabled even before the first JS render).
  - New global `.btn:disabled` style (opacity .45, grayscale, not-allowed) —
    disabled buttons were previously rendered identical to active ones.

## [2026.09.044] — 2026-09-07

### Fixed

- **Mobile pass (Fred's design 2026-09-07, no redesign — CSS only)** —
  audited and fixed every surface at a 390 px viewport (iPhone, DPR 3):
  - Root cause of page-wide horizontal overflow: `#main` is a flex item
    without `min-width:0`, so it followed the max-content of its children
    (tables) — fixed globally; `document.scrollWidth` is now 390 on every
    page.
  - Bottom bar: nav was left without `flex-direction:row` after the
    v2026.09.043 patch (7 links stacked vertically over half the screen) —
    restored; nav is now a swipeable row (`overflow-x:auto`, `flex:1`,
    `flex:0 0 auto` links) with the Discreet/Log out actions pinned on the
    right; bar height 52 px, safe-area padding kept.
  - ≤ 640 px: inputs/selects/textareas at 16 px (iOS auto-zoom below 16),
    `.grid2` and `.formrow` single-column, stat cards 2×2 (`min-width:0`),
    params grid single column, search full width, hero/page-title tuned,
    modals ≤ 96vw with `.wide` tables scrolling internally
    (`min-width:520px`).
  - Visual verification at 390 px (CDP device emulation, fresh browser
    session): zero document overflow on login/dash/evolution/assets/
    transactions/income/fire/settings; member view banner wraps cleanly;
    screenshots reviewed by eye for dashboard, assets, FIRE, settings and
    the account + positions modals.

## [2026.09.043] — 2026-09-07

### Added

- **Per-member family view (read-only consultation mode)** — Fred's design
  2026-09-07 (« vue détaillée par membre pour la famille »):
  - Server: `ScopeError` (+ handler) and `_member_target()`; the existing
    `_visible_owners` scope gains `member=` — admin only, target must be a
    standard member; a protected account answers 404 indistinguishable from
    an unknown one (vault guarantee untouched). `member` param added to the
    GET routes: summary, history, evolution, benchmarks,
    refresh-benchmarks, accounts, transactions, income-rules,
    income-calendar, income-actual, cashflow. Writes are never scoped
    (structural guarantee); routes without the param ignore it.
  - Front: 👁 button per standard member in the family list → consultation
    mode on the member's own pages (Dashboard, Evolution, Assets,
    Transactions, Income) with a banner « 👁 Consultation du membre {name}
    (lecture seule) — ✕ Revenir à mes données »; nav reduced (no FIRE, no
    Settings, no Moi/Famille scope switch); write buttons hidden by CSS;
    api() rejects any non-GET while in member mode and injects `member=`
    on GET (single injection point); FR/DE/LU/EN.
  - Visual recipe (real data): member kelly with 2 assets (11 250 €) viewed
    by the admin — hero shows kelly's net worth, banner FR/EN/DE/LU
    verified, no action button visible, write guard active, exit returns to
    Settings.

## [2026.09.042] — 2026-09-07

### Added

- **Monte-Carlo FIRE by bootstrap** (Fred's design, 2026-09-07):
  - `src/mc.py` (pure): 12-month rolling-block bootstrap — each simulated
    year draws its nominal return from the real monthly series (moving
    windows of 12 calendar months, drawn with replacement), preserving
    annual autocorrelation without freezing cycles; every trajectory runs
    through `fire.simulate(returns=path)` (new optional param, `None` =
    constant rate, behavior unchanged, 147 tests).
  - Series source: the ETF world benchmark IWDA.L fetched at Yahoo's max
    depth via the existing infra, cached in `index_levels` under the
    reserved `mc:<key>` key (invisible to the benchmarks comparator);
    guardrails: < 5 blocks → 502, < 60 blocks → "indicative" flag.
  - `GET /api/fire/montecarlo`: same contract as `/fire/simulate`
    (monthly amounts, same ranges, fire_* member defaults) + `index`
    (default iwda), `n_sims` (100-5000, default 2000), `seed`
    (reproducibility). Output: success rate by horizon (capital never
    ≤ 0, at 10y steps up to max_years), median capital at the final
    horizon, median depletion year among failures.
  - FIRE page: 🎲 Monte-Carlo block under the deterministic result —
    horizons success rates, P50, median depletion, "short series" warning
    (FR/DE/LU/EN). Visual recipe with the real IWDA series across the four
    languages.

## [2026.09.041] — 2026-09-07

### Changed

- **SQLite in WAL mode** (Fred's roadmap): the main database is initialized
  with `PRAGMA journal_mode=WAL` (persistent) + `busy_timeout=5000` —
  crash-robust writes (no truncated `.db`) and reads never blocked by a
  writer (foundation for background refreshes to come, e.g. Open Banking).
  Vault in-memory databases are unaffected. The sqlite `backup()` ritual
  (pre-version snapshots) reads the full state of a WAL database — proven
  by a dedicated test; 141 tests.

## [2026.09.040] — 2026-09-07

### Changed

- **Tax UI: explicit non-value framing + playful trend gauge** (Fred):
  - Every tax surface now carries the same strong notice — modal 🧮 banner at
    the top (replacing the discreet footnote), and the tax-assumptions panel:
    « Démonstration — aucune valeur officielle : une simple idée de ce que
    serait votre impôt, et cela ne remplace pas un fiscaliste. » (FR/DE/LU/EN,
    same `txEstNote` key — one wording everywhere).
  - New 5-segment trend gauge under the estimate breakdown: qualitative level
    from the share of levies (income tax + social contributions + extra tax)
    in the gross gain — thresholds 10/20/35 % → levels
    « Rien à payer — tranquille 😎 » → « Ouhla, vraiment beaucoup… fais gaffe 🚨 »
    (FR/DE/LU/EN). A trend, not a rate: humorous on purpose, framed by the
    banner above. Segments stay grey when an estimate is not possible.
  - All front-only; 140 server tests + i18n check + visual recipe across the
    four languages.

## [2026.09.039] — 2026-09-07

### Fixed

- **CSV exports: class/kind values finally follow Luxembourgish** — the
  value tables in `src/transfer.py` dated from v025 with a `lb` language
  key that the UI never sends (the front uses `pat_lang` fr/de/lu/en), so
  `Accept-Language: lu` silently fell back to French *values* while headers
  were already translated. Tables now use the `lu` key with wording aligned
  on the front i18n (Lafend Konten, Spuerkonten, Aktien &
  Liewensversécherung…, Abezuelung/Auszuelung/Akommes/Fraisen / Ausgab) and
  `_CSV_LANG_ORDER` is `(fr, en, de, lu)`. Identifiers stay canonical and
  re-importable. Regression test added; 140 tests.

## [2026.09.038] — 2026-09-07

### Changed

- **FX & benchmarks extracted from the monolith** (v037 follow-up): ECB
  rates (`src/fx.py` — EUR-currency lookups with manual override priority,
  freshness warning, daily/historical XML parsers, blocking fetches, stores)
  and index benchmarks (`src/bench.py` — cashflows, level fetching split
  needs→charts→store so network runs in the threadpool while SQLite writes
  stay on the handler thread, synthetic Livret A curve, per-index
  annualized + same-deposits simulation, user line) are now pure domain
  modules. `src/app.py` keeps the HTTP wrappers: 3,445 → 3,178 lines. Zero
  behavior change — every message, status code and audit event preserved;
  140 tests pass (FX conversions, ECB parsers, history backfill, benchmarks
  simulation).

## [2026.09.037] — 2026-09-07

### Changed

- **Data transfers extracted from the monolith** (v036 follow-up): the JSON
  export payload + transactional restore (`export_data`/`do_import`), the
  bank-CSV transaction importer (separator sniffing, FR amount/date
  formats, dedup, per-row errors) and the localized CSV exporters (headers
  via `src/l10n`, class/kind values via internal tables, canonical
  identifiers kept re-importable) now live in `src/transfer.py` — a pure
  domain module; connections are always passed in (main DB or an open
  vault's in-memory DB, routed by the caller). `src/app.py` keeps only the
  HTTP wrappers (guards, audit, status codes): 3,726 → 3,445 lines. Zero
  behavior change — every message, status code and audit event preserved;
  140 tests pass (encrypted round-trip, CSV import/export, security).

## [2026.09.036] — 2026-09-07

### Changed

- **Vault domain extracted from the monolith** (external review follow-up):
  the encrypted-vault block (in-memory state, AES-256-GCM blob handling,
  DEK canary, `serialize()`-only persistence, auto-lock GC, recovery-key
  arming and proof checks) now lives in `src/vault.py` — a pure domain
  module with no FastAPI/HTTP import; the shared data schema moved to
  `src/schema.py` (main database AND vault memory use the same source).
  `src/app.py` keeps only the HTTP layer: guards, audit events and the
  end-of-request persistence middleware. Zero behavior change — every error
  message, audit event and state transition is preserved; the full suite
  (vault cycle, auto-lock, recovery, security, migrations, loans/settings in
  vaults) passes, with one white-box test updated to the new module API.

## [2026.09.035-c1] — 2026-09-07

### Added

- **Explicit "not tax advice" note on every tax estimate** (external review
  recommendation): the 🧮 estimate modal now ends each breakdown with the
  line "⚠️ Personal estimate — not tax advice." (FR/DE/LU/EN), below the
  data, next to the existing "if I liquidate today" framing. The operator
  demo disclaimer is untouched (it covers fictional data, not advice).

## [2026.09.035] — 2026-09-06

### Added

- **Server-side localization (remaining "exports/localization" lot)**. The
  API used to emit every error message in French regardless of the UI
  language; CSV exports localized values (v025) but not their headers; the
  demo disclaimer was French-only.
  - `src/l10n.py` (generated by a build script, integrity-tested): 77 error
    messages (64 direct + 5 interpolated templates + 2 import-row patterns
    + 6 helper messages), 11 CSV header columns and the demo disclaimer,
    each in EN/DE/LU — keys are the exact French strings the code emits.
  - Translation middleware (HTTP, JSON responses only): reads
    `Accept-Language`, translates `detail`/`disclaimer` on the fly, falls
    back to French without a header (no existing test/behavior changes);
    exports excluded, any failure returns the response untouched. The
    French strings stay in the code as the readable source of truth.
  - Interpolated messages (password length, rate-limit retry, CSV row
    errors…) are matched by template regexes and re-filled per language,
    including the segmented "No rows imported — row 2: …" import summary.
  - CSV exports: column headers now follow the language (values already
    did since v025). Front: `api()` and the CSV download send the chosen
    UI language (`Accept-Language: LANG`), so the server follows the
    in-app language switch, not just the browser's.
  - Out of scope (documented): audit log stays French (internal security
    journal), user data (asset names) untranslatable.
  - Tests: `tests/test_l10n.py` (5) — dictionary integrity (77 keys × 4
    languages, identical placeholders), direct/template/segmented
    translation, per-language API errors through the middleware, CSV
    headers per language, localized disclaimer, large JSON responses
    untouched. 139 passing.

## [2026.09.034] — 2026-09-06

### Added

- **Deterministic FIRE simulator (roadmap ②, validated by Fred: "deterministic
  simulator — target age/date, nominal AND real return, inflation, scheduled
  withdrawals, annuities/pensions + sensitivity curves", no Monte-Carlo).**
  - `src/fire.py`: pure engine (zero I/O): French-style year-by-year model —
    accumulation with inflation-indexed savings, financial independence when
    capital ≥ (expenses − annuities)/SWR (both indexed), then withdrawal phase
    with honest erosion/exhaustion when the withdrawal rate exceeds the real
    return (nothing hidden); "already independent" when annuities ≥ expenses.
  - `GET /api/fire/simulate` (principal, savings/expenses/pension per month,
    return/inflation/SWR %, defaults resolved from the member settings).
  - Household assumptions persisted per member like the tax ones (settings
    keys `fire_return` 5 %, `fire_inflation` 2 %, `fire_swr` 4 %,
    `fire_birthyear` optional; range-validated, isolation between members).
  - New 🔮 page (FR/DE/LU/EN): prefilled from real data (net worth from the
    summary, expenses/savings monthly totals from the recurring rules —
    income − expense kinds), assumptions saved back to settings; verdict
    (independence year + age when birth year is set, "never" case, erosion /
    exhaustion warnings), capital at the FIRE point, net expenses to cover,
    real return after inflation, sensitivity ±2 pts (3/5/7 %), Chart.js
    curve of projected capital vs. target capital until the FIRE point,
    methodology note (deterministic, taxes on withdrawals excluded).
  - Tests: `tests/test_fire.py` (6) — engine (accumulation, already
    independent, exhaustion, never-FIRE, sensitivity ordering) + route
    (settings defaults, overrides, ranges, member isolation). 134 passing.

## [2026.09.033] — 2026-09-06

### Added

- **Loan linked to the property (option ③-a: liabilities live inside the
  asset — no "debt" class).** Real-estate assets can carry their mortgage:
  `accounts.loan_principal/loan_rate/loan_monthly` (validation: immo only,
  non-negative, rate ≤ 100%; clearing the principal resets the loan).
  - Summary: `total_debt` + `net_worth` (= total_value − total_debt) —
    strictly additive, 0 loan → net_worth == total_value (nothing else
    changed: classes/donut/history remain gross assets; the hero shows the
    net with a fine "Assets − liabilities" line when debt > 0).
  - Assets table: value cell shows the debt and the clickable equity
    (value − remaining principal); footer gains "Liabilities" and "Net
    total (after loans)" rows when the selection holds loans.
  - Asset modal (immo): loan fields (remaining principal, annual rate,
    monthly payment) + note (update the principal like the property value;
    track the payment as a recurring expense for cash-flow).
  - 🧮-style 📉 modal: French-amortization projection from the stated
    principal (months-to-go formula, monthly simulation aggregated by
    year), yearly table (principal paid / interest / remaining), Chart.js
    curve of the remaining principal, estimated end date + remaining
    interest; explicit warnings when the payment does not cover interest
    (never repaid) or is missing.
  - Demo seed: the rental flat now carries a realistic loan (€92k @ 2.8%,
    €520/mo) — net worth visible on the public demo.
  - JSON export/import round-trips the loan columns; vault (protected
    members) stores them with the rest of the data (nothing in clear).
  - Tests: `tests/test_loans.py` (5, isolated members per test) — immo-only
    validation, CRUD + summary net, CHF conversion at the valuation rate,
    export/import round-trip, protected vault white-box. 128 passing.

## [2026.09.032] — 2026-09-06

### Added

- **Household tax assumptions (settings), per member.** The tax engine
  does not know the household income, so its marginal-rate inputs were
  hard defaults; they are now editable and persisted per member.
  - New `settings(member, key, value)` table (both main DB and vaults,
    copied at vault init, exported/imported in JSON with the member
    forced to the importer). `GET/PUT /api/settings` — values: `tmi_lu`
    (default 42.8%), `tmi_fr` (default 0 = unset, progressive options
    refused until set), `married` (doubled allowances), `av_150k`
    (premiums ≤ €150k, AV 7.5% strate), `substantial` (LU holding ≥ 10%
    as the default). Validation 400 out-of-range; isolation per member.
  - `GET /api/tax-estimate` now feeds the engine from the member's
    settings, with per-call overrides `opt=2op|3cn` (progressive options
    — kept strictly separate, 2OP for CTO/PEA/AV, 3CN for crypto) and
    `sub=0|1` (LU substantial holding).
  - UI: ⚖️ "Tax assumptions" panel in Settings (visible to every member,
    routed to the vault for protected accounts) + per-estimate toggles in
    the 🧮 modal (simulate the flat-rate option / holding ≥ 10%) that
    re-fetch the breakdown without closing. i18n ×4.
  - Fix (v031 bug): JSON import dropped `accounts.tax_country` (the
    INSERT listed columns without it) — restored, regression-tested.
  - Tests: `tests/test_settings.py` (5) — CRUD + defaults, validation &
    per-member isolation, engine wiring (settings respected, sub override,
    married → €100k allowance, speculation at the set marginal rate,
    2OP refused without TMI then computed at 30%), protected settings live
    in the vault (nothing in the main DB), export/import round-trip keeps
    tax_country and settings. 123 passing.

## [2026.09.031] — 2026-09-06

### Added

- **Tax engine `src/tax/` — pure module, versioned rulesets.** "If I
  liquidate today" estimate per asset (FEUILLET-FISCAL-2026.md is the
  normative v1 source, validated by Fred after cross-checking every rule
  against official sources; PDF in the repo docs, never pushed).
  - `src/tax/` is pure calculation: zero I/O, no dashboard dependency.
    `compute(TaxInput)` → `TaxResult` with `gross_gain → losses →
    taxable_gain → income_tax → social_contributions → extra_tax →
    estimated_net_gain`, a line-by-line breakdown where **every line
    carries its auditable rule id** (FR_CTO_PFU_IR_2026 …), plus
    `warnings[]` and `assumptions[]`. Input takes country, asset class,
    wrapper, acquisition date, cost, value, losses, tax options
    (progressive 2OP/3CN) and household assumptions (marginal rates,
    married, premiums cap, substantial holding).
  - **Rules are versioned by (country, year)**: `rules_fr.py` /
    `rules_lu.py` behind a registry (`FR-2026`, `LU-2026`); an unknown
    year refuses to compute. FR 2026: PFU 31.4% (12.8 + 18.6, LFSS 2026),
    PEA (IR exemption after 5 years, PS at current rate with the
    historical-layering warning, closure before 5 years at 31.4%), AV
    strates (12.8 / 7.5 within €150k / 12.8 above, PS 17.2% — never a
    single 30% rate), real estate (19% + 17.2%, 7.5% fees + 15% works
    uplift, distinct 6%/1.65% holding allowances, full IR exemption at 22
    years / PS at 30, >€50k surtax schedule), crypto (31.4%, separate 3CN
    progressive option, crypto→crypto sursis). LU 2026: securities
    exemption (<10% and >6 months), 6-month speculation at the marginal
    rate (42.8%/43.6% caps from guichet.lu — modelled as barème +
    employment fund + dependency insurance, never a single rate),
    substantial holding (>10%: half-rate capped 21.4%, €50k allowance
    doubled when married), 5-year real estate boundary (law of
    22/05/2024), half-rate + €50/100k decennial allowance beyond, AV
    exempt (art. 115 LIR), crypto same 6-month rule, €500 franchises.
  - **Never a silent rule** (Fred's corrigenda): every INCONFIRMED point
    (PEA layering, LU revaluation coefficients, AV pre-2017 contracts,
    early AV redemption, non-EUR currency conversion, fees, losses…)
    surfaces as an explicit warning/assumption — the estimate shows its
    own limits instead of hiding them.
  - `accounts.tax_country` (fr|lu|'' — idempotent ALTER, validated 400,
    travels through vaults/imports/exports via the existing column copy).
    `GET /api/tax-estimate?account_id=N&year=` feeds the engine with the
    effective cost (transactions), last valuation, open date, wrapper and
    tax country; 404 for foreign assets, 400 with clear reasons when the
    country/valuation/date is missing or the year is not versioned.
  - UI: tax country select in the asset modal (shown for
    securities/savings/real estate/crypto), country badges (🇫🇷/🇱🇺) next
    to wrapper badges, 🧮 button per estimable asset opening the estimate
    modal: breakdown with rule ids under each line, ⚠️ warnings and ℹ️
    assumptions blocks, ruleset version in the header. i18n ×4.

### Tests

- `tests/test_tax_engine.py` (43): pure engine — exact amounts on every
  regime (the 42,800 example matches the display contract to the cent),
  MV-before-allowance ordering, 2OP/3CN independence, no 30% shortcut for
  AV, PEA warnings pre-2018, real-estate surtax schedule boundaries,
  LU exemption/speculation/substantial holding, 5-year immo boundary,
  non-estimated classes, missing-date refusals, unknown year KeyError,
  every assumption explicitly emitted.
- `tests/test_tax_api.py` (6): route wiring, clean 400/404s, per-member
  isolation, invalid country 400, non-EUR warning. 118 passing.

## [2026.09.030] — 2026-09-06

### Added

- **Vault recovery key.** A protected member can now arm a second DEK wrap
  under a client-generated recovery key (128 random bits, base32 + 32-bit
  SHA-256 checksum, displayed once as 8×4 groups, printable/copyable), so
  a forgotten password no longer means a lost vault — even the
  administrator still cannot recover anything.
  - `vaults` gains `r_salt`, `r_auth_salt`, `r_wrapped`, `r_auth`
    (idempotent ALTERs, empty for existing vaults). The server stores
    only PBKDF2-600k material: the DEK wrapped under
    PBKDF2(recovery-key, r_salt) and an authentication proof
    PBKDF2(recovery-key, r_auth_salt) — distinct salts, so the proof can
    never unwrap the DEK and the raw key never transits or is stored.
  - `POST /api/vault/recovery` arms/replaces the key (authenticated
    session with an OPEN vault required: only the DEK holder can produce
    `r_wrapped`); `POST /api/vault/recover/start` returns the public
    materials for a username (generic 400 otherwise, anti-enumeration);
    `POST /api/vault/recover` combines authentication by proof, vault
    open (canary + real blob decryption), new password hashing and DEK
    re-wrap under it — one call, no "old password" required since it is
    lost by definition. Old keys are revoked the moment a new one is
    armed. Failures are audited, success too (auth events only for
    protected accounts).
  - UI: login screen gains "Forgot password?" (username + key + new
    password); Settings shows a vault panel for protected accounts
    (status + generate/regenerate, key shown exactly once, "I saved the
    key" arms it). i18n ×4.
  - Vault in-memory connections now open with `check_same_thread=False`
    (SQLite serialized + existing `_VAULT_GUARD`): the connection lives
    beyond the handler that created it and serves subsequent requests,
    which can run on a different worker thread under TestClient/anyio.

### Tests

- `tests/test_recovery.py` (4): arming requires an open vault + exposes
  `recovery_armed`, locked-vault arming rejected, full lost-password
  cycle (start → proof → new session + new password + vault data intact,
  old password dead), re-armed key revokes the previous one, generic
  answers for unknown/unarmed accounts. 69 passing.

## [2026.09.029] — 2026-09-06

### Added

- **Wealth evolution engine** — `GET /api/evolution?months=N`: answers
  "why did my wealth change?" with an *exact by-construction* additive
  monthly decomposition per account, per asset class and total:
  `ΔV = Flows + Income + Market effect` where Flows = deposits −
  withdrawals − expenses (signed transactions of the month), Income =
  received dividends/interest/rent (income transactions), and Market
  effect = the **residual** (price and FX moves) — anything not declared
  as a flow or income lands in market effect, so the split never drifts
  from the tracked valuations. Same conventions as the rest of the
  model: last valuation of the month, active accounts, open/close dates,
  BCE FX. Annual snapshots (last December valuation per class, current
  year partial) reuse the same windowing.
- **Evolution page** (new 📈 nav entry): "Net worth by year" stacked
  bar chart per asset class + "What is driving your wealth": last 12
  months, each month summarized as signed chips (Flows / Income / Market
  effect → change), click to expand the per-class breakdown table. One
  short definition note under the data (Flows / Income / Market effect).
  i18n ×4.

### Tests

- `tests/test_evolution.py` (4): additive split with deposit, income,
  withdrawal, expense and price moves (exact cents on every level:
  account, class, total), December-snapshot annuals with current-year
  partial, closed-account exclusion and member isolation, market
  residual covering an untracked price move. 65 passing.

## [2026.09.028] — 2026-09-06

### Added

- **Cash-flow projection (recurring expense rules).** `income_rules` gains a
  `kind` (`income` default — existing data and old exports stay valid — or
  `expense`); rules of both signs feed the upcoming schedule and a new
  `GET /api/cashflow?months=N` endpoint (3-36): per-month forecast
  `in`/`out`/`net` and a cumulative `balance` starting from the current
  real cash (last valuation of `comptes`-class accounts). Same recurrence
  engine as the income calendar (monthly/quarterly/yearly/custom, day
  clamping), inactive rules excluded, ownership-isolated.
- **UI** — the Income page becomes "Income & expenses": rules list with
  direction arrows and signed colored amounts, upcoming schedule showing
  both signs with a monthly net, and a cash-flow projection chart (net
  bars + projected balance line on its own axis) with the starting balance
  and an explicit "indicative projection" note; warning when the projected
  balance turns negative. i18n ×4. Chart month labels no longer overlap
  (auto-skip on multi-month charts).
- Rules of both kinds travel through JSON/encrypted export-import
  (old files without `kind` import as income).

### Tests

- `tests/test_cashflow.py` (4): kind default/validation/calendar presence,
  projection math (starting balance = cash accounts only, monthly and
  quarterly rules, net and cumulative balance, deactivated rule excluded,
  member isolation), round-trip preserving `expense` + legacy export
  without `kind`, future-dated rules not weighing earlier months.
  61 passing.

## [2026.09.027] — 2026-09-06

### Added

- **Tax wrapper per asset (`accounts.wrapper`)** — skeleton of the envelope
  work: PEA / AV (assurance-vie) / CTO flags on any stock or savings
  account (`bourse` and `epargne` classes only, 400 otherwise), with the
  account `open_date` acting as the envelope opening date (PEA 5-year
  clock, AV seniority). UI: envelope selector in the asset modal (hidden
  for classes where it makes no sense), PEA/AV/CTO badge next to the
  account name, i18n ×4. The field travels through the vault copy,
  JSON/encrypted export-import round trips and CSV exports untouched.
  **Net capital-gains rules (FR/LU per-envelope rates, allowances,
  social levies) are intentionally NOT computed yet — they will plug in
  once the rule sheet is provided; the payload already exposes the
  wrapper for each account.** Test locks storage, payload exposure,
  class validation and round-trip preservation.

## [2026.09.026] — 2026-09-06

### Fixed

- **Annual fees over-counted when several valuations share a month.** The
  cumulative fees estimator applied one twelfth of the annual rate to every
  valuation row — an account valued several times in the same month (daily
  auto refresh, capture extension) accumulated N months of fees for that
  month. Now only the last valuation of each month counts (last `val_date`,
  `MAX(id)` wins on same-day ties, same convention as the rest of the
  financial model). `test_fees_pct_cumul` now locks the rule with
  mid-month valuations and a same-day duplicate.

## [2026.09.025] — 2026-09-06

### Added

- **Portfolio lines (`positions`) for auto-priced stock accounts**: a PEA /
  brokerage account becomes a container; its composition lives in a new
  `positions` table (symbol × quantity × PRU). Account value = Σ(qty ×
  price), refreshed per distinct symbol (deduplicated quotes), monthly
  backfill merged across lines for fresh accounts. Existing single-symbol
  auto accounts are migrated at boot into a one-line portfolio (idempotent,
  nothing lost) — and creating/updating such an account with a symbol still
  mirrors position #1 for API compatibility. New endpoints
  `POST /api/accounts/{id}/positions`, `PUT|DELETE /api/positions/{id}`,
  per-line gains (`gain_eur`/`gain_pct` vs PRU), weights and live prices in
  the accounts payload, UI ⚖️ manager (wide modal, i18n ×4).
- **Dividends as per-position events** (`POST /api/positions/{id}/dividend`,
  `DELETE /api/dividends/{id}`): ex-date + amount per share; a mirrored
  income transaction (source_id `div:{position}:{date}`) is upserted into
  the account ledger on every save — idempotent, resynced on quantity or
  rate change, removed with the event/line, and protected from manual
  deletion (400). UI 💶 per line.
- **Annual fees per account** (`fees_pct`, any class): cumulative ≈ fees are
  computed over the real monthly valuation history (monthly rate applied to
  each month-end value) and shown under the asset row ("≈ €X cumulative
  fees (≈ Y years)").
- **CSV exports localize human values** (asset classes, transaction types)
  following `Accept-Language` (FR default); canonical identifiers and
  headers stay stable so exports remain re-importable. Removed dead
  server-side French labels (`class_label`, summary `label`) — the UI was
  already fully translated via i18n keys.
- Vaults (protected accounts) carry positions and dividend events too:
  schema upgraded on cold open of older blobs, rows copied at vault init,
  included in JSON/encrypted export-import round trips.

### Tests

- New `tests/test_positions.py` (8): legacy-symbol mirroring, CRUD guards
  and ownership isolation, per-line gains/weights, fees cumulation,
  portfolio refresh aggregation + monthly backfill + honest failure,
  dividend mirror lifecycle (create/update/delete/quantity resync/guarded
  manual delete), export-import round trip, CSV localization. 56 passing.

## [2026.09.024] — 2026-09-06

### Added

- **API token scopes** (`full` | `capture`): a `capture` token only grants
  `GET /api/accounts` and `POST /api/accounts/{id}/valuation` — everything
  else (exports, imports, CRUD, family admin, even `/api/auth/me`) answers
  `403 scope_denied`, never 401: the token *is* authenticated, it is merely
  out of scope. An authenticated capture token is reduced from a vault key
  to a mailbox key (external review finding). Existing tokens migrate to
  `full` (idempotent `ALTER TABLE api_tokens ADD COLUMN scope TEXT DEFAULT
  'full'`); `POST /api/tokens` accepts `scope` (default `full`, invalid
  values → 400) and returns/audits it (`"name (scope)"`); token list exposes
  the scope. UI: scope select in the token modal (capture preselected —
  the panel is for the extension) and a scope badge in the token list, i18n
  ×4. The Patrimony Capture extension is unaffected: it only uses the two
  allowed calls.

## [2026.09.023] — 2026-09-05

### Added

- **Historical FX backfill**: `POST /api/fx/history` downloads the full ECB
  series (eurofxref-hist.xml, ~8 MB, since 1999) and stores **month-end
  rates only** (last ECB day of each month per currency, ~10k rows,
  idempotent INSERT OR REPLACE — daily recent rates untouched). Deep
  histories are now converted with the actual month-end rate at or before
  the valuation date instead of the oldest-rate fallback. Settings panel:
  « 🗓️ Charger l'historique BCE » button + note (i18n ×4), audited.
- Tests: `tests/test_fx.py` extended — parser keeps the max day per month
  (intermediate days dropped, single-day months kept), mocked backfill
  route, old valuation (2020) converted at its month-end rate in both the
  summary and the monthly history. 47/47 green. Real-file check: 10 364
  month-end rows for the 7 supported currencies (USD 1999-01-29 →
  2026-09-04).

## [2026.09.022] — 2026-09-05

### Added

- **Configurable login-page disclaimer**: optional `DISCLAIMER` env var is
  exposed (read per request) through the public `GET /api/version` and
  rendered under the login form on unauthenticated screens. Unset = no
  banner (LAN private unchanged); set on the public demo
  (« Démo publique — données fictives. »). No i18n needed (operator
  text, single language per deployment).

### Removed

- All references to commercial wealth-tracking products in the changelog
  (v2026.09.001 entry) — the public repository no longer names any
  third-party product (neutral wording kept).

## [2026.09.021] — 2026-09-05

### Added

- **« Patrimony Capture » extension v1.1.0 — CSS auto-mappings** (the
  passive v2 of the extension): in options, map a host + CSS selector +
  target asset; the extension dynamically registers a content script on
  mapped hosts only (`chrome.scripting.registerContentScripts`,
  reconciled at startup/on change), reads the first matching element
  (text, `aria-label`/`data-value` fallback) and pushes a valuation —
  **once per day max, only when the value changed**. Manual ▶ capture
  (`chrome.scripting.executeScript`, tab of the site must be open),
  edit/delete rows (script unregistered), per-site optional host
  permission, per-mapping status (date/value/error) shown in popup and
  options. Content script: `extension/content.js` (message `pat-read`).
  No credentials, nothing else read.

## [2026.09.020] — 2026-09-05

### Added

- **Multi-currency support** (manual accounts in EUR/USD/CHF/GBP/JPY/CAD/AUD;
  auto accounts stay EUR-valued at fetch time):
  - `fx_rates` table + `accounts.fx_override` (migration included);
    ECB daily rates via `POST /api/fx/refresh` (threadpool, XML parser,
    audited) or a fixed manual rate per account (« 1 EUR = X »), manual
    wins; rate = units per EUR.
  - **EUR conversions** in summary (per valuation date, missing-rate
    accounts excluded and listed `fx_missing`, `fx_asof`, `fx_applied`),
    monthly history (rate ≤ month end, oldest fallback), benchmarks
    (user totals), account payloads (`currency`, `fx`, stale > 7 days
    flagged).
  - `refresh_prices` now converts quote currency to EUR at fetch time
    (single ECB fallback, clean per-symbol error) — previously a
    USD-quoted auto asset was silently summed as EUR.
  - Accounts API: validated `currency` + `fx_override` (create/update);
    auto accounts forced to EUR.
  - UI (i18n ×4): currency selector + fixed-rate field in the asset
    modal; currency badges, local-currency amounts and « ≈ EUR » lines in
    the accounts table (mixed footer + footnote); FX note under the
    dashboard hero; Settings « 💱 Taux de change » panel with ECB refresh.
- Tests: `tests/test_fx.py` (4) — summary conversion + override + missing
  exclusion; history month-end/fallback/no-rate; ECB parser + mocked
  refresh + benchmark conversion; validation. 44/44 green.

## [2026.09.019] — 2026-09-05

### Added

- **Business test suite on financial calculations** (`tests/test_finance.py`,
  5 tests, exact expected values): summary (latest valuation per account
  incl. same-date tie → most recent wins; classes totals/shares; inactive
  and no-valuation accounts excluded; value-without-cost accounts counted
  with `gain: null`), cost semantics (transactions override the manual cost
  basis; `expense` ≠ `withdrawal` and does not reduce cost; income counts
  as inflow), monthly history (carry-forward of the last known value,
  open-date window, same-date tie, empty-DB and 6/240-month clamps),
  benchmarks (annualization pinned: 12.68 % for a 1 %/month level — exact
  formula; Livret A synthetic compounding; cashflow simulation; user
  annualized return formula; index_levels seeded, no network).
- **Encrypted backup & restore strategy**:
  - `src/backup_crypto.py`: versioned self-describing envelope —
    AES-256-GCM + PBKDF2-HMAC-SHA256 (310 000 iterations, random
    salt/nonce), authenticated (wrong passphrase or tampered file fails
    cleanly). Shared by the app and the CLI.
  - `POST /api/export/encrypted`, `POST /api/import/encrypted`
    (8-character passphrase minimum, audited, never stored). Restore is
    transactional; 400 with data untouched on bad passphrase/tampering.
  - **JSON export/import now include transactions and income rules**
    (`_export_data`/`_do_import` shared helpers); legacy payloads
    (accounts+valuations only) stay importable.
  - Settings UI: « 🔐 Export chiffré » / « 🔐 Restaurer chiffré »
    (passphrase + confirmation modal, i18n ×4).
  - `scripts/backup.py` ops CLI (encrypt/decrypt any file — typically the
    SQLite dump — `PATRIMONY_BACKUP_PASS`, getpass fallback, restore
    runbook in the docstring).
  - README: « Encrypted backups (3 layers) » section + restore test
    protocol + off-site rotation guidance.
- Tests: `tests/test_backup.py` (5) — full round trip (encrypt → wipe →
  restore → compare accounts/valuations/transactions/rules), wrong
  passphrase + bit-flip leave data intact, legacy plaintext import,
  crypto units (unicode, 100 KB, tamper, unknown envelope), CLI file
  round trip. **40/40 green.**

### Changed

- `GET /api/export` payload enriched (transactions + income_rules) —
  backward compatible with the previous import format.

## [2026.09.018] — 2026-09-05

### Added

- **Personal API tokens** (enabler for the browser extension): `GET/POST
  /api/tokens`, `DELETE /api/tokens/{id}` — `Authorization: Bearer`
  accepted by `_me()` alongside session cookies. Tokens are stored
  **SHA-256 hashed** (never in clear), displayed once at creation,
  expirable (1-3650 days), revocable, `last_used_at` tracked, every
  creation/revocation audited. **Forbidden for protected accounts** (a
  vault requires an interactive session by design). Settings page: new
  « API access (extension) » panel with create/copy/revoke (i18n ×4);
  panel hidden for protected members.
- **« Patrimony Capture » extension** (`extension/`, Chrome/Edge MV3,
  v1.0.0): select any amount on any page → right-click « 📥 Capturer vers
  Patrimony » → popup prefilled (amount cleaned, date today, note with
  source host) → pick the target asset → valuation posted. No content
  scripts, no credentials, optional host permission limited to your
  instance URL, config (URL + token + default note) in options with a
  connection test. Icons generated from `logo-mark.png`.
- Tests: `tests/test_tokens.py` (3 tests) — lifecycle + hash at rest +
  Bearer data access + revocation, expiry (simulated) + invalid windows,
  protected forbidden + per-user isolation (member token only reaches
  member data). 30/30 green; tokens panel visually checked.

### Changed

- README: API table (+tokens), feature list (+extension, +PWA bullet).

## [2026.09.017] — 2026-09-05

### Added

- **Installable PWA** (roadmap): `manifest.webmanifest` (standalone,
  theme `#0d1117`, icons 192/512/maskable + apple-touch-icon generated
  from `logo-mark.png`), service worker `/sw.js` with a **cache name
  versioned by VERSION** (instant invalidation on deploy). Strategy:
  navigation = network-first with cached-shell fallback (offline), static
  assets = cache-first refreshed in background, **API never cached**
  (freshness + personal data at rest). Offline banner (i18n ×4) shown on
  `offline` events. SW registration on https/localhost only (secure
  context — plain-HTTP LAN instances stay on classic serving).
- Tests: `tests/test_pwa.py` — manifest shape + maskable icon, SW
  versioned + API-uncached rule + icons 200, head links present.
  Verified live: SW active, reload while offline serves the cached shell
  with the banner, back online recovers.

## [2026.09.016] — 2026-09-05

### Fixed

- **Audit log leaked protected members' asset structure to the admin**
  (regression introduced in 2026.09.014): `_audit()` always wrote to the
  main database, and `detail` carried asset names and per-account row
  counts ("Création d'actif — #12 Appartement rue des Fleurs", "Export CSV
  — 318 lignes"). The admin could thus read the composition and activity
  rhythm of a protected member — exactly what the vault design forbids.
  Now: protected members only emit their **auth events** (login, failed
  login, logout, vault init/open) **without any detail**; their data
  events are not logged at all. An audit journal written *inside* the
  vault was considered and rejected: its holder owns the DEK and could
  rewrite it — a self-editable log is no audit trail.
- `export_csv`: removed local `import csv`/`import io` (module-level since
  the CSV import feature).

### Changed

- README « Backup & restore »: the audit section now documents the
  90-day retention of failed-login IPs (personal data) and the protected
  member policy.

### Tests

- `test_audit_hides_protected_member_asset_structure` (test_security.py):
  full protected journey (login → password → vault init → open → asset
  named « Bijou rue des Fleurs ») then asserts the admin sees only auth
  events with empty details for that member — and that standard members
  are still fully logged (no regression).

## [2026.09.015] — 2026-09-05

### Added

- **Bank CSV import for transactions** (roadmap « import CSV »):
  `POST /api/transactions/import-csv` + an « Import CSV » button on the
  Operations page. Header columns `date` + `libellé`/`description` +
  `montant` (or French-bank `débit`/`crédit` pair); separator `,`, `;` or
  tab (sniffed); UTF-8 with BOM tolerated; dates in ISO, `JJ/MM/AAAA` or
  `JJ.MM.AAAA`; amounts with French formatting (`1 234,56`, `1.234,56`,
  `€`). Negative amounts map to the inverted kind (deposit↔withdrawal,
  income↔expense). Amounts are stored positive — the kind carries the
  meaning, consistent with manual entries. In-batch and database
  duplicates are skipped (same date + amount + note), each import is
  audited, per-row errors are reported (first 5). Ownership enforced:
  imports target only your own assets.
- Tests: `tests/test_import_csv.py` (FR semicolon files, debit/credit
  columns, sign inversion, duplicate re-import, within-batch dedup,
  per-row errors, cross-owner 404, unauthenticated 401, unknown kind).

### Changed

- The private LAN production instance was upgraded to v2026.09.014
  (audit log + CSV exports), with a pre-upgrade SQLite backup kept under
  `backups/`.

## [2026.09.014] — 2026-09-05

### Added

- **Audit log** (review priority « journal d'audit »): `audit_log` table
  (90-day retention, purged at boot) records logins (success and failure),
  logouts, password changes, vault init/open, family member
  create/reset/delete, asset create/update/delete, valuation entries,
  transactions and income-rule mutations, JSON import/export and CSV
  exports. **Metadata only — never amounts or financial content**, so the
  log cannot leak protected-account data to the admin. `GET /api/audit` is
  admin-only; the Settings page shows the last 200 events (UTC, full-width
  panel with a fixed-layout table).
- **CSV exports** (Excel-ready, UTF-8 BOM): `GET /api/export/csv/{kind}`
  for `accounts`, `transactions`, `valuations`, `rules` — download links on
  the Settings backup panel. Each user exports only their own rows; audits
  every export.

### Changed

- The private LAN production instance (`docker-compose.lan.yml`) was
  upgraded to v2026.09.013, with a pre-upgrade SQLite backup kept on the
  host under `backups/`.

## [2026.09.013] — 2026-09-05

### Changed

- **Quote freshness is now visible** (review: « ne pas présenter une
  valorisation comme exacte si elle est ancienne »): `/api/accounts` now
  returns the source of the last valuation (`last_val_source`) and its age
  in days (`last_val_age_days`). The assets table shows “auto quote” under
  the date for market-tracked assets, and an orange warning with the age
  when the last automatic quote is older than 7 days — a failed price
  refresh is no longer silent. Manual assets stay uncluttered (their date
  already is the manual entry).

### Added

- **“Financial model & limitations” README section**: valuation semantics,
  no currency conversion, and an honest description of the index
  comparison — price indices without reinvested dividends (except the
  accumulating `IWDA.L`), no fees/taxes/FX, deposits simulated at the
  monthly index level, synthetic Livret A.
- **“Backup & restore” README section**: online SQLite backup procedure
  (containerized and bare), restore steps (boot migrations are
  idempotent), the warning that the JSON export is not a substitute for
  the database file, and deployment notes (private network, HTTPS, single
  worker).
- **HTTP security tests** (`tests/test_security.py`, 5 tests): every data
  endpoint rejects unauthenticated requests, admin-only endpoints reject
  members, standard members cannot init/open a vault, malformed imports
  are rejected, and an import colliding with another owner's asset id is
  rejected with a full rollback (no data loss on either side). Login
  cookie flags (HttpOnly, SameSite=lax) asserted.
- **Database migration tests** (`tests/test_migrations.py`, 3 tests): boot
  on a v010 database (vaults without `canary`, orphan clear-text rows
  purged, encrypted blob untouched), boot on an ancient schema (columns
  added, single user promoted to admin, accounts backfilled to the admin),
  and fresh-boot idempotence.

## [2026.09.012] — 2026-09-05

### Security

- **Vault plaintext never touches the disk anymore** (review follow-up): the
  vault flush used to write the decrypted database to
  `.vault_tmp_<user>.db` in `DATA_DIR` before encrypting — a crash between
  the backup and the unlink left the full plaintext behind. Flush now uses
  `sqlite3.Connection.serialize()` (in-memory snapshot), and cold opens use
  `deserialize()` — both without any temporary file. Runtimes whose SQLite
  lacks `SQLITE_ENABLE_DESERIALIZE` fall back to the temporary file, now
  removed in a `finally` block (no leftover on error or crash either).

### Added

- GitHub Actions CI (`.github/workflows/tests.yml`): the test suite runs on
  every push / pull request (Python 3.12, `pytest tests -q`).

### Changed

- Tests extended: the vault cycle now asserts that no `.vault*` plaintext
  file exists in `DATA_DIR` after init, after write+flush and after a cold
  open.

## [2026.09.011] — 2026-09-05

### Fixed

- **Event loop no longer blocked by market data fetches** (code-review
  finding #1): Yahoo/CoinGecko calls are plain `urllib` with a 12 s timeout —
  run in series inside async handlers they froze the whole server for every
  user. `POST /api/refresh-prices` now awaits `fetch_quote` /
  `_yahoo_chart` through `run_in_threadpool`, and `_fetch_bench_levels`
  (used by `GET /api/benchmarks` — even on a cold cache) fetches all missing
  index levels in a worker thread. Note: handlers were deliberately NOT
  converted to sync `def`: open vaults are shared in-memory SQLite
  connections created by async handlers — running them from threadpool
  threads would trip `check_same_thread` and interleave transactions.
- **Vault middleware limited to `/api/*` paths**: static assets (logo,
  favicon…) no longer trigger a session SQL query + rollback per file
  served. The flush itself was already guarded by the `_vault_dirty` flag —
  no change needed there.
- **Auto-lock for open vaults**: a protected vault now locks itself after
  `VAULT_IDLE_MIN` minutes of inactivity (default 30, `0` disables) instead
  of staying decrypted in process memory until session TTL (30 days). The
  front already handles the `vault_locked` response with its unlock prompt.
- Session timestamps switched from `datetime.utcnow()` /
  `utcfromtimestamp()` (deprecated in 3.12) to timezone-aware
  `datetime.now(timezone.utc)` — 7 call sites.
- Removed the stale duplicate `logo.png` (772 KB) at the repository root;
  only `public/logo.png` is used (Dockerfile, README).

### Security

- **Login rate limiting** (review finding #3): sliding window of
  `LOGIN_MAX_FAILS` (5) attempts per (IP, account) and
  `LOGIN_MAX_FAILS_USER` (10) per account over `LOGIN_WINDOW_SEC` (900 s) →
  HTTP 429 with `code: rate_limited`. Counters are per-account too, so
  proxies that hide client IPs don't defeat the lockout.
- **Login timing equalized**: a request for a non-existent user now runs a
  dummy PBKDF2 verify (was: short-circuit → account enumeration by
  response time). The double SELECT on the same row was merged into one.
- **Minimum password length raised to 12 characters** (was 6) on member
  creation, admin reset and password change — front validation updated in
  all 4 languages. Existing passwords are not invalidated.
- **Vault key proof on warm opens** (review finding #4): `vaults.canary`
  stores a fixed message AES-256-GCM-encrypted under the data key at vault
  init. `POST /api/vault/open` now verifies the presented key against the
  canary on every open — cold *and* warm — instead of trusting the cache.
  Legacy vaults (no canary) are retro-armed at their first cold open, which
  proves the key by actually decrypting the blob.

### Documented

- README now states the vault guarantee applies **at rest**, that an
  unlocked vault keeps its key in server memory only (auto-lock above), and
  that the app is **single-process by design** (`--workers` must stay 1 —
  open vaults are in-process state, review finding #6).
- New env vars documented: `VAULT_IDLE_MIN`, `LOGIN_MAX_FAILS`,
  `LOGIN_MAX_FAILS_USER`, `LOGIN_WINDOW_SEC`.

### Added

- First automated test suite (`tests/test_app.py`, 9 tests, pytest +
  TestClient): hash/verify round-trip, login (ok / wrong / unknown /
  rate-limit + release), password minimum, owner isolation between
  members, and the full protected-vault cycle (init → canary armed, data
  isolated from the main DB, blob decryptable to a real SQLite file, warm
  open with wrong key rejected, cold open wrong/right key, legacy
  retro-arm, idle auto-lock).

## [2026.09.010] — 2026-09-04

### Added

- **Encrypted vaults for protected accounts** (end-to-end at rest): when an
  admin creates a protected member, the account is sealed with a throwaway
  password (`must_change`). At first sign-in the member picks their own
  password; the browser derives a key (PBKDF2-SHA256, 600 000 iterations,
  WebCrypto) that wraps a random data-encryption key (AES-256-GCM). The
  server only ever stores: the salt, the wrapped key and an encrypted blob —
  readable by no one, including the admin, without the member's password.
- Protected members' data now lives in an in-memory SQLite database
  decrypted per session (server holds the key in memory only while sessions
  are open) and is re-encrypted to `vaults.blob` after every write. Existing
  clear-text data is migrated into the vault at first unlock.
- Password change on a protected account re-wraps the vault key in the
  browser (old password required); the admin reset endpoint stays forbidden
  by design — a lost password means the vault is unrecoverable, only
  deletion remains.
- Page reload on a protected session asks for the password again to unlock
  the vault (the key never persists in the browser).

### Security

- Server storage of protected accounts now holds zero plaintext: verified
  by tests (no member rows in shared tables, secret names absent from the
  database file, blob not decryptable without the key).
- New dependency: `cryptography` (AES-GCM for the vault blob).

## [2026.09.009] — 2026-09-04

### Fixed

- Family panel redesigned as 3 columns (member with mode badge, patrimony,
  actions): icons no longer bleed into the patrimony column (the culprit was
  `display:flex` on a `<td>`, which collapses the cell to its minimal width;
  buttons are now inline-flex inside a right-aligned cell).

## [2026.09.008] — 2026-09-04

### Fixed

- Family rows: action buttons now use flex layout, so the delete icon of a
  standard member (2 buttons) stays inside the panel frame.
- Asset-class labels in charts/legend: 'Real estate' / 'Crowdfunding' no
  longer fall back to raw internal keys in non-French UIs.

## [2026.09.007] — 2026-09-04

### Fixed

- Family panel rows with two actions (standard member): delete (🗑️) and
  reset buttons no longer overlap/overflow their cell (compact buttons +
  wider actions column).

## [2026.09.006] — 2026-09-04

### Fixed

- Family panel in Settings: member table no longer overflows the panel
  card (constrained table layout + compact rows, long names wrap).

## [2026.09.005] — 2026-09-04

### Added

- **Family mode (Phase 1)** — multi-user accounts on one instance:
  - One admin (original account, data preserved) + N members, fully isolated
    data (every asset, transaction, valuation and rule is owner-scoped)
  - Admin **Family panel** (Settings): create members with a mode chosen at
    creation — **standard** (password resettable by admin, data visible) or
    **protected** (no reset possible — a forgotten password means a lost
    account — data never visible, deletion only)
  - Admin consolidated dashboard view: toggle « My net worth » /
    « Whole family » (net worth, history and index benchmarks aggregated over
    the admin + all *standard* members — protected members never contribute)
  - Members log in with their own credentials; each space is 100 % isolated
    (no cross-reading possible, even by the admin, at API level)
- Notes: protected accounts are Phase-1 enforced at application level
  (rules + isolation); true end-to-end encryption of protected data
  (WebCrypto, server-stored blobs) is the planned Phase 2.

## [2026.09.004] — 2026-09-04

### Added

- **Multilingual UI — FR / DE / LU / EN** (fallback FR, like other
  LostInTheBugs sites): asset classes, asset/transaction/income tables,
  modals, benchmark panel, settings and messages are fully translated
- Language picker on the **login screen** (FR / DE / LU / EN pills) and a
  language selector in **Settings** — choice is persisted per device,
  initial language follows the browser (fr/de/lb/en detection)
- Localized number/date formats (currency, percentages, month names) and
  localized asset-class labels everywhere (charts, badges, filters)

## [2026.09.003] — 2026-09-04

### Added

- **Transactions** (Operations page): deposits / withdrawals / income /
  expenses per asset; they become the source of truth for the invested cost
  (deposits − withdrawals) as soon as an asset has any
- **Passive income**: recurring income rules (monthly / quarterly / yearly /
  custom), 12-month expected-income calendar, actual income bar chart
  (last 12 months from income transactions)
- **Automatic valuations**: assets with `valuation_mode=auto` (symbol +
  quantity) get market prices — crypto via CoinGecko (EUR), stocks/ETFs via
  Yahoo Finance; daily valuation insert + monthly history backfill on first
  sync; one-click "Refresh prices" button
- **Index benchmarks**: S&P 500, Nasdaq Composite, MSCI World (IWDA),
  STOXX Europe 600, CAC 40, Livret A — real monthly levels (Yahoo),
  annualized performance over the user's investment span, and a simulation
  of what the actual deposits would be worth if invested in each index
- Multi-row notes under assets (manual cost warning when transactions exist)

## [2026.09.002] — 2026-09-04

### Added

- First runnable version: FastAPI + SQLite backend, single-file dark SPA
- Multi-asset-class model (8 classes: cash accounts, savings, stocks &
  life insurance, real estate, crowdfunding, crypto, precious metals,
  other), each asset tracks cost basis + valuation history
- Net worth dashboard: hero total (value/cost/gain), per-class donut with
  legends (share %, amount, asset count), stacked net-worth evolution chart
  (12m–10y window)
- Assets page: searchable/filterable table, add / edit / delete, one-click
  valuation updates
- Discreet mode (hide amounts, share % only, index-100 chart)
- Auth (cookie session, pbkdf2), change password, JSON backup / restore
- Demo seed (`SEED_DEMO=1`: one asset per class, 2020–2026 monthly history)
- Branding assets: logo (transparent), logo mark, favicon
- Dockerfiles: LAN compose (port 8020) + demo compose (Traefik labels)

## [2026.09.001] — 2026-09-04

### Added

- Project scaffold: repo conventions, README, logo
- Competitive scope analysis of wealth-tracking tools (local planning doc)
