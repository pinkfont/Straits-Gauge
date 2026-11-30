# Demo walkthrough (about 5 minutes)

A script for showing Straits Gauge to someone, for example in an interview, a class or a screen recording. Each step has the command to run and what to point out.

**Before you start:** open a terminal in the project folder with the virtual environment on (`(.venv)` at the start of the prompt). Have Telegram open on your phone or desktop, and `docs/images/` open in a file viewer.

---

### 1. The problem (30 seconds)

> "DBS, OCBC and UOB usually move together. I wanted a free tool that tells me every evening how they're moving relative to each other, warns me when that changes, and answers one research question honestly: can you beat just holding all three by leaning towards the strongest one?"

### 2. Setup check (20 seconds)

```
python -m straits_gauge.main check
```

Point out: it checks the Python version, packages, settings and Telegram secrets, and confirms that all three tickers resolve on Yahoo in SGD. Secrets live in `.env`, which is never committed.

### 3. Data pipeline (45 seconds)

```
python -m straits_gauge.main update
```

Point out:
- Only the last few days are downloaded. A full re-download happens automatically when a dividend changes Yahoo's adjusted prices.
- Every run is checked against the **SGX holiday calendar**.
- The **23 Nov 2026 warning** is a real Yahoo gap that the checks caught. It's reported once to Telegram, then stays quiet.
- Anything serious (ERROR) stops the run without overwriting yesterday's good data.

### 4. The daily gauge (60 seconds)

```
python -m straits_gauge.main gauge
```

Example (27 Nov 2026):

```
STRAITS GAUGE - 27 Nov 2026

DBS (D05.SI)
20d return: -9.6%  (5d -1.8%, 60d -13.8%)
20d volatility: 16.6%
Relative strength: Neutral (-0.58)
60d beta: 0.77

OCBC (O39.SI)
20d return: -7.7%  (5d -2.3%, 60d -15.9%)
20d volatility: 23.6%
Relative strength: Strong (-0.33)
60d beta: 1.12

UOB (U11.SI)
20d return: -13.8%  (5d -0.9%, 60d -14.3%)
20d volatility: 23.4%
Relative strength: Weak (-0.59)
60d beta: 1.11

Average 20d correlation: 0.62  (60d: 0.72)
Pairs: DBS-OCBC 0.83  DBS-UOB 0.52  OCBC-UOB 0.52
Regime: Normal differentiation

Signal: Mild OCBC overweight / UOB underweight
Confidence: Low - research signal only
Why: ranking held only 2 day(s)
Data as of: 2026-11-27 close

Research signal only, not investment advice.
```

Point out:
- **"Strong" is relative.** All three fell; OCBC just fell least for its volatility.
- **Every number is trailing.** Tests prove that changing future prices never changes past values.
- **Confidence is capped.** It never says High, and the "Why" line explains why it's Low.

### 5. Telegram (30 seconds)

```
python -m straits_gauge.main run
```

Show the messages on your phone. Run the command again: it reports `0 new message(s)`, which shows duplicates are suppressed. On Windows, `scripts\schedule_windows.bat` runs it every weekday at 6:30pm (plus an 8:30pm catch-up), and the backtest summary every Saturday.

### 6. The backtest and the finding (90 seconds)

```
python -m straits_gauge.main backtest
```

Show `docs/images/equity.png`, then `docs/images/sensitivity.png`.

> "The rule was fixed in advance: every Friday rank the banks, then on Monday hold 45/30/25. Before costs it roughly ties buy-and-hold. After 0.15% per side it ends about 15 points behind, and it's behind in the last 12 months too, which nothing was tuned on. I then ran eight variations decided in advance. It's behind after costs in all eight. And the ranking's correlation with next week's returns is essentially zero. So the honest conclusion is: no edge. The tool is useful as a monitor, not as a trading signal."

### 7. How it's built (30 seconds)

Point out:
- **Modules:** `data_loader`, `data_quality`, `indicators`, `regime`, `signals`, `alerts`, `backtest`, `performance`, `sensitivity`.
- **Settings:** in one YAML file; no thresholds are hard-coded.
- **Tests:** 120+ that run offline (`python -m pytest`).
- **Write-ups:** the notebooks in `notebooks/`, and the full write-up in `docs/research_memo.md`.

---

**Likely questions**

- *Why not tune it until it works?* That's overfitting. With three stocks and six years, some setting will always look good by chance. The sensitivity table exists to show the conclusion doesn't hinge on one choice, not to pick a winner.
- *Why adjusted close?* So dividends are counted. Singapore banks pay large dividends, and ignoring them understates returns.
- *What would you do next?* A wider universe (REITs, the liquid SGX top 30), a paper-trading log for a live track record, and alerts only after a change persists.
