# fpl-predictor — Specification

Status: draft, 2026/27 season.

## 1. Problem

Fantasy Premier League managers pick 15 players under a budget cap and must
decide, each gameweek, who to start and who to captain. The decision is a
prediction problem — how many points will each player score — followed by a
constrained optimisation.

Plenty of tools predict FPL points. Almost none of them publish their
predictions in advance, which means their accuracy claims are unverifiable and
usually measured on data the model was tuned against.

## 2. Goal

Predict per-player points for each gameweek, optimise squad selection under FPL's
rules, and maintain a public append-only log that makes the model's real-world
accuracy verifiable.

### Non-goals

- Beating the global FPL rank leaderboard. The measurable target is prediction
  accuracy against a stated baseline, not rank.
- Real-time in-play updates.
- Predicting or logging seasons before 2026/27. Past seasons, 2016/17 to
  2025/26, are loaded as **training data** only (#79, ADR 0018): models may
  learn from them, and backtests may replay them, but the log holds 2026/27
  entries alone, each made before its deadline.

## 3. Data

Source: the unofficial FPL API. No authentication, no documentation, no
stability guarantees.

Ingestion is **snapshot-first**: `fpl/ingest/fetch.py` writes an immutable timestamped
copy of the raw API response to `data/raw/<timestamp>/`. Every prediction records
the `snapshot_id` it was produced from, so any prediction can be reproduced
exactly, and schema changes can be diagnosed by diffing snapshots.

A snapshot holds `bootstrap.json`, `fixtures.json`, per-player history under
`players/`, and `live/<gw>.json` for each settled gameweek. `manifest.json` is
written last and records what the snapshot actually contains — `element_count`,
`has_players`, and `live_gameweeks` — so an interrupted fetch is visibly
incomplete rather than merely looking finished.

`live/<gw>.json` is the response from `event/{gw}/live/`, carrying the actual
points the scoring harness joins predictions against. One request per gameweek
rather than per player, so scoring never needs a six-minute 654-player refetch
to find out what happened. Fetched only for gameweeks whose `data_checked` is
true, since bonus points are provisional until that flips and stored actuals
would otherwise disagree with the ones everyone else can see.

`fpl/ingest/snapshot.py`'s `load_live(snap, gw)` reads one back, and refuses a
gameweek that has none rather than returning an empty result — an empty result
is indistinguishable from a gameweek in which nobody scored, which would make a
sound model look catastrophically wrong.

Raw snapshots are gitignored — large and fully regenerable.

## 4. Prediction approach

Rather than regressing on total points, each scoring component is predicted
separately and summed.

| Component | Applies to | Notes |
|---|---|---|
| Minutes | All | Gates everything else |
| Goals | All | Conditioned on expected minutes |
| Assists | All | Conditioned on expected minutes |
| Clean sheet | GKP, DEF, MID | Team-level, shared across the defence |
| Saves | GKP | |
| Defensive contribution | DEF, MID | Tackles, interceptions, blocks, recoveries |
| Bonus | All | Derived from BPS |

**Rationale.** A single points regressor gives one number and no way to tell
which part of it is wrong. Component decomposition means each piece can be
evaluated and improved independently, and the failure modes are legible — if
predictions are bad for defenders specifically, the clean sheet model is the
first suspect.

Components are intended to conform to a common `ComponentModel` interface so the
pipeline can run with any mix of implementations. That interface **does not exist
yet** — it gets defined alongside the first component models, after the break.

### Baseline

A rolling-form model (`fpl/models/predict_baseline.py`) covers the same ground using no
machine learning: recent minutes and points-per-90, shrunk toward a positional
prior, scaled by availability and fixture count. It is a standalone script rather
than a `ComponentModel` implementation, and gets retrofitted once that interface
exists.

The baseline exists so the full pipeline — optimiser, API, frontend — can be
built and validated end to end without waiting on model accuracy. It is also the
benchmark: **any component model that does not beat the baseline does not ship.**

### form-fixture-v1

The first model logged beside the baseline, from GW6 (`fpl/models/predict_fixture.py`,
#32). It keeps the baseline's minutes and window, shrinks each player toward
his own last season where it rests on a regular's minutes (#30), and splits his
rate into attacking returns, clean-sheet points and the rest, so that club
attack and defence ratings (#31, `fpl/models/teams.py`) can move the first two with
the fixture. It is the first slice of the component decomposition above, not
the `ComponentModel` interface: the rest — bonus, saves, defensive
contribution — is not modelled yet (#8).

Held out over GW2–5 it beat the baseline on pooled MAE (1.117 vs 1.138) and
Spearman (0.715 vs 0.712). That is the reason it is logged, not evidence that it
is better: only its committed entries can show that.

It was the main model from GW6 to GW12, and retired after GW12, when gbm-v1
(`fpl/models/gbm.py`, ADR 0019), logged beside it from GW9, beat it on pooled
MAE over the gameweeks both logged, GW9–12: 1.029 against 1.031 (#211, ADR
0020). The margin is small, and form-fixture-v1 was ahead on Spearman and
best-XI points over the same weeks; MAE is the measure the log is judged on. Its code stays: the multi-gameweek plan
(`fpl/plan.py`) predicts with it.

### Input requirements

Features are built only from gameweeks whose results are final — `data_checked`
true in the API — matching what section 6 already requires of scoring. This is
settled, not a preference.

A snapshot taken mid-gameweek carries a history row for every player, including
those whose fixture has not kicked off. That row reads 0 minutes and 0 points
and is indistinguishable from a genuine non-appearance, so an unplayed match
would otherwise be scored as a benching, biasing predictions toward whichever
teams happened to have played before the snapshot was taken. It is not a
leakage problem — the rounds are strictly before the target — but it corrupts
the features just as effectively.

Every run prints which rounds were included and excluded. If no round before
the target has final results, the run writes nothing and exits non-zero.

## 5. Prediction log

The core artifact. One CSV per gameweek per model version, named
`gw<NN>_<model_version>.csv`, in its season's directory: `predictions/` for
2026/27, the season the log began in, and `predictions-<season>/` for each
later one (`predictions-2027-28/`). Scores and reports follow the same pattern
(`scores/`, `scores-2027-28/`). An entry's season is read from its own
`deadline_utc`, and every reader checks it agrees with the directory (#72,
ADR 0023). Rules 1 and 2 below apply to every season's directory.

| Column | Type | Description |
|---|---|---|
| `gameweek` | int | Target gameweek |
| `player_id` | int | FPL element id |
| `web_name` | str | Display name at time of prediction |
| `team` | str | Team short name |
| `position` | `GKP` / `DEF` / `MID` / `FWD` | |
| `price` | float, 1dp | Price in millions at time of prediction — `10.0`, not `100` |
| `predicted_points` | float, 2dp | The prediction |
| `expected_minutes` | float, 1dp | Intermediate output, retained for diagnosis |
| `points_per_90` | float, 2dp | Intermediate output, retained for diagnosis |
| `n_fixtures` | int | Fixtures in the target gameweek (0 = blank, 2 = double) |
| `status` | one of `a d i s u n` | Availability flag at prediction time |
| `model_version` | str, no `_` | Which model produced this |
| `snapshot_id` | str | Which data snapshot it was produced from |
| `generated_at_utc` | `YYYY-MM-DDTHH:MM:SSZ` | When |
| `deadline_utc` | `YYYY-MM-DDTHH:MM:SSZ` | The deadline it was committed ahead of |

The column set is declared in `fpl/log/contract.py` as `FIELDS`, in this order, and
validated before every write. Types are part of the contract, not an
implementation detail: the scoring harness joins on `player_id` and does
arithmetic on `predicted_points`, and a column that changes units between
gameweeks silently corrupts the cumulative numbers.

An entry covers **all players in the snapshot**, not only those with
non-trivial expected minutes. A log that dropped the players the model thought
were irrelevant could not be scored for the weeks it was wrong about that.

`model_version` may not contain an underscore, or `gw04_baseline_v1.csv` has
two readings and the filename stops being parseable back into its parts.

### Ordering and determinism

Rows are sorted by descending `predicted_points`, ties broken by ascending
`player_id`. Fixing the order makes diffs between two model versions readable
rather than a reshuffle.

The same snapshot and the same model version produce a byte-identical file
apart from `generated_at_utc`. This is what makes `snapshot_id` a
reproducibility claim rather than a decoration.

### Rules

1. Files are written and committed **before** the gameweek deadline.
2. Files are **never** modified after commit. Not for bugs, not for
   embarrassment. Git history is the proof.
3. A new model version writes a new file; it does not replace an old one.
4. Intermediate outputs are retained so a wrong prediction can be attributed —
   bad minutes estimate versus bad scoring rate.
5. An entry whose `generated_at_utc` is at or after its `deadline_utc` is
   refused when the target is `predictions/`, and warned about elsewhere. A
   prediction made after the deadline cannot be distinguished from one made
   knowing the result, so it is not evidence of anything.

Rules 1 and 2 apply to `predictions/` only. `scores/` is derived output and is
explicitly regenerable — see section 6.

Every check that runs before the deadline is recoverable and every check that
runs after it is not, so validation happens at write time: `fpl/log/contract.py`
rejects a malformed entry rather than letting the scoring harness discover it
weeks later, once the file is immutable. The write itself is atomic — an entry
is built alongside its target and linked into place — because a truncated CSV
at the final path would be refused by the append-only guard on the next run,
making recovery mean deleting a file out of `predictions/` in a hurry. `tools/check_log_immutable.py`
enforces rule 2 mechanically, comparing `predictions/` against the committed
tree and failing if an entry was modified or deleted.

`fpl/log/verify_entry.py` is the last check before an entry is committed. It reads
a written entry back and cross-checks it against the snapshot named in its own
`snapshot_id` column — row coverage against the element list, `n_fixtures`
against `fixtures.json`, flagged players against their availability, and
`deadline_utc` against the bootstrap event — then runs `validate_rows` over
the parsed rows. `fpl/log/contract.py` cannot do this: it validates rows in memory at
write time with no snapshot open beside them. Run it before opening the PR:

```
fpl-verify predictions/gw04_baseline-v1.csv
```

## 6. Scoring

After a gameweek completes and `data_checked` is true in the API (bonus points
finalised), a scoring harness compares each logged prediction against actual
points and writes results to `scores/`. Actual points come from the snapshot's
`live/<gw>.json`. Scoring a gameweek whose `data_checked` is false is refused,
mirroring the same guard on the prediction side — bonus is provisional until
then, so the results file would be scoring numbers that later change.

### Joining predictions to actuals

A player in the log but absent from actuals — removed from the game,
transferred abroad — is **not** a zero. A player in actuals but absent from the
log — signed after the snapshot was taken — is not a model failure. Both go to
named buckets, are excluded from the metrics, and are reported with counts.
Scoring either as zero would quietly flatter or punish the model with nothing
in the output to reveal it.

### Metrics

- MAE and RMSE across all players
- The same, restricted to players with non-zero predicted minutes
- Spearman correlation of predicted versus actual ranking, with average-rank
  tie handling — hundreds of players tie at 0.0 predicted, so naive ranking is
  not merely imprecise, it is wrong
- Points captured by the best **legal XI** chosen on predicted points, versus
  the legal optimum chosen on actual points. Legal means a valid formation
  (1 GKP, 3–5 DEF, 2–5 MID, 1–3 FWD) and at most three players per club. There
  is no budget constraint on this metric, so it is exactly solvable and does
  not depend on the optimiser in section 7 — that optimiser reuses this
  selector, not the reverse
- MAE of `expected_minutes` against actual minutes, so a bad gameweek can be
  attributed to the minutes estimate or to the scoring rate
- Breakdown by position, so a failure points at the component responsible,
  and by club, since the largest GW4 errors were whole teams (−30 to +58
  points) that a per-position view hides
- Calibration: mean actual points per band of predicted points, which is where
  overconfidence at the top of the table shows
- Comparison against the rolling-form baseline for the same gameweek
- Comparison against naive predictors on the same rows — all-zero, and FPL's
  own `points_per_game` and `form` — read from the prediction snapshot so they
  use only pre-deadline data. Beating the baseline means little until the
  baseline is shown to beat these

Reported per gameweek and cumulatively. Cumulative figures are **pooled across
all player-gameweek rows**, not a mean of per-gameweek means; with unequal
player counts the two differ, and only the pooled figure answers "how wrong has
this model been so far". Cumulative numbers only become meaningful after
roughly three gameweeks.

### `scores/` is regenerable

Unlike `predictions/`, score files are derived output. They can be recomputed
from the committed predictions plus a snapshot at any time, and are rewritten
freely when a metric definition changes. Score files stamp `harness_version`
and the actuals `snapshot_id` so that such a change is visible rather than a
silent rewrite of the track record.

The harness reads `predictions/` and writes nothing to it, ever.

Implemented in `fpl/evaluation/score.py` (`fpl-score`), with the metrics in
`fpl/evaluation/metrics.py` and the legal XI in `fpl/evaluation/xi.py`. A settled gameweek with no
entry for a model — after that model's first entry — is listed as *missed* in
`scores/cumulative.json`, so a gap in the log stays visible in the record
rather than reading as an unbroken run.

### Backtesting is not scoring

`fpl/evaluation/backtest.py` (`fpl-backtest`) replays settled gameweeks from one
snapshot: for each GW N it cuts the snapshot back to what was knowable at N's
deadline, runs a model, and scores it with the same metrics. It is how a model
change is judged *before* it is logged, instead of a week after.

It is not evidence. It replays results that are already known, and a model
tuned on it has seen them. Only committed, pre-deadline entries count toward
the track record, and the gate in section 4 — beat the baseline — is judged on
those alone. Backtest output goes to `scratch/`, never to `scores/` or
`predictions/`.

An idea can be backtested before any logged model carries it: a *candidate*
(`fpl/models/candidates.py`) isolates one change against the baseline and is never
logged. Once judged, the idea moves into a logged model built from
`fpl.models.features`, and the candidate is deleted.

Leak-freedom is structural rather than a promise: models receive a view with
whitelisted player fields, history cut before N, and N's fixtures stripped of
results, and a test poisons everything after the cut and demands identical
predictions. Availability is not known historically, so every player is
treated as available — absolute numbers are optimistic, comparisons between
models stay fair.

### Held out is the gate

A table from a plain replay is tuned and scored on the same gameweeks, which is
how a factor can look better while getting worse. Held out re-tunes a model
over its declared grid once per settled gameweek, choosing the setting with the
lowest pooled MAE on the *other* weeks, and scores the week left out with it:

    fpl-backtest --model <model> --held-out

**A factor stays only if it improves held-out results over the model without
it**, and a model is judged against the baseline on held-out numbers before it
is logged. In-sample tables may appear alongside, but they are not the gate. A
setting whose chosen value changes from fold to fold is a setting the data
cannot pin down, and says so.

## 7. Optimiser

Given predicted points, select a squad maximising expected return subject to:

- Budget: £100.0m
- 15 players: 2 GKP, 5 DEF, 5 MID, 3 FWD
- Maximum 3 players per club
- Valid starting XI formation (1 GKP, 3–5 DEF, 2–5 MID, 1–3 FWD)
- Captain: 2× multiplier
- Transfer cost: −4 points per transfer beyond the free allowance

Formulated as constrained integer programming. Greedy selection is not
sufficient — the budget and per-club constraints interact, and transfer costs
make the locally optimal move frequently wrong.

The formation and per-club constraints are shared with the legal-XI metric in
section 6, which is built first because scoring needs it and it has no budget
term. The optimiser takes its rules from `fpl/evaluation/xi.py` (the formations, the club
cap, the point scale, the position check and the XI's order) rather than
restating them, and its tests check its XI against `best_xi`. It does not call
`best_xi`, which has no budget; and the dependency does not run the other way,
so nothing here has to exist before a gameweek can be scored.

The first slice is built (#53, `fpl-optimise`): the best squad, XI and captain
for one gameweek from one entry's predictions, with each bench player counted
at a tenth of their points. Squad, XI and captain are solved as one model by
HiGHS, exactly and with ties broken toward lower player ids
([ADR 0010](adr/0010-squad-selection-by-integer-programming.md)).
Transfers from an owned squad are built too (#54, `fpl-optimise --squad`), in
the same model: a kept player costs his selling price, which is given rather
than guessed because reading it needs the manager's login; each transfer beyond
the free ones costs 4 points; ties go to fewer transfers. A multi-gameweek
horizon follows (#55).

## 8. Delivery

- **API**: a read-only HTTP API under `/v1/` (#81), on Fly.io over Postgres on
  Neon (#82). The database's copy of the log is rebuilt from `predictions/` and
  `scores/` on every deploy and reconciled against them, so it is a projection
  of the record and never a second one
  ([ADR 0015](adr/0015-a-hosted-service-over-a-rebuildable-projection.md),
  superseding 0014). The contract is `docs/openapi.json`.
- **Frontend**: squad suggestions plus the public scorecard (#10)
- **CI**: lint, tests, the database and API against a real Postgres, the API
  fuzzed from its OpenAPI, and the deploy image built, on every PR

## 9. Milestones

| Milestone | Target |
|---|---|
| Data ingestion working | Done |
| Rolling-form baseline | Done, before GW4 |
| Prediction log schema fixed | Done, before GW4 |
| GW4 predictions committed | Done, 2026-09-12 |
| GW5 predictions committed | **Missed** — deadline 2026-09-18 passed with no entry ([ADR 0004](adr/0004-a-missed-deadline-stays-missed.md)) |
| GW6 predictions committed | Done, 2026-10-10: form-fixture-v1's first entry, beside baseline-v1 |
| GW7 predictions committed | **Missed** — deadline 2026-10-17 passed with no entry ([ADR 0004](adr/0004-a-missed-deadline-stays-missed.md)) |
| GW8 predictions committed | Done, 2026-10-23 |
| GW9 predictions committed | Done, 2026-10-31: pushed in PR #117 ten hours before the deadline, merged after it, and accepted as on time ([ADR 0026](adr/0026-an-entry-pushed-before-its-deadline-counts.md)). Entry PRs now merge themselves ([ADR 0024](adr/0024-entry-prs-merge-themselves.md)) |
| GW10 predictions committed | Done, 2026-11-06: made, opened and merged by the entry workflow, unattended, nearly twelve hours before the deadline |
| Scoring harness | Done; scoring PRs are made and merged by the score workflow from GW11 ([ADR 0027](adr/0027-score-prs-merge-themselves.md)) |
| Package structure, CI, ADRs | Done |
| Optimiser | Done: `fpl-optimise`, `fpl-plan`, and `/v1/optimise` on the API |
| Component models | Done: form-fixture-v1, logged GW6–GW12; gbm-v1 from GW9, the main model from GW13 |
| API and frontend | Done: live at [fpl-predictor-aman.fly.dev](https://fpl-predictor-aman.fly.dev) |

## 10. Open questions

Decisions and their reasons are recorded in [`docs/adr/`](adr/README.md).

Settled:

- ~~Whether to model fixture difficulty explicitly or let opponent-conditioned
  components absorb it.~~ **Explicitly**, in `fpl/models/teams.py` (#31): club attack
  and defence ratings from settled rounds' xG, turned into expected goals per
  fixture and a Poisson clean-sheet probability. Opponent-conditioned
  components have nothing to condition on without them. The accuracy case is
  weak: held out (#39), the ratings beat FPL's own difficulty by 0.002 MAE,
  within what four gameweeks can resolve. The decision rests on other grounds
  — see [ADR 0009](adr/0009-model-fixture-difficulty-explicitly.md).
- ~~How to handle players transferred between clubs mid-season.~~ **No rule,
  for now** (#190): a mover is predicted as if he had always been at his new
  club. Held out on ten seasons of January moves, movers are predicted a little
  low, not high, and no worse than players who stayed. Of the candidate rules,
  only leaving out last season's figures helps, by 0.02 points a gameweek on a
  handful of players, so it waits for the next gbm version — see
  [ADR 0029](adr/0029-no-rule-for-players-who-change-club.md).

Open:

- None.
