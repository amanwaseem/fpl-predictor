"""The prediction log contract: what a log entry contains and how it is written.

Hard rule 1 lives here. An entry is written once and never rewritten, so the
guards against overwriting one and against writing an empty one are part of
the contract rather than part of any model. The scoring harness reads these
same columns back, which is why the schema cannot live inside a model that is
meant to be replaced.

Validation happens at write time, before the deadline, because every check
that runs before a deadline is recoverable and every check that runs after one
is not. A malformed entry discovered at scoring time is discovered after the
file has become immutable.
"""

import csv
import math
import os
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fpl.log import roles

# The prediction log schema, in SPEC section 5 order. Declared rather than
# inferred from the first row: the column set is part of the log contract, and
# every gameweek has to stay comparable to the ones already committed.
FIELDS = [
    "gameweek",
    "player_id",
    "web_name",
    "team",
    "position",
    "price",
    "predicted_points",
    "expected_minutes",
    "points_per_90",
    "n_fixtures",
    "status",
    "model_version",
    "snapshot_id",
    "generated_at_utc",
    "deadline_utc",
]

# Stamped by write_entry from its own arguments rather than supplied by the
# model. A caller that sets these itself is either confused or forging
# provenance, so validate_rows treats them like any other unexpected key.
PROVENANCE = ["model_version", "snapshot_id", "generated_at_utc", "deadline_utc"]

# SPEC section 5: availability flag at prediction time.
STATUSES = frozenset("adisun")

# SPEC section 5: the four FPL positions. Validated because
# predict_baseline maps element_type through a dict with a "UNK" fallback, and
# FPL has added an element_type mid-era before now — managers, in 2024/25. A
# new one would otherwise write "UNK" into a permanent entry with nothing
# flagging it until the position breakdown in the scoring harness came out
# wrong weeks later.
POSITIONS = frozenset({"GKP", "DEF", "MID", "FWD"})

# Columns SPEC section 5 types as int. Checked separately from NUMERIC because
# a float that happens to be integral still reaches the CSV as "1.0", and the
# scoring harness joins on player_id.
INTEGER = ["gameweek", "player_id", "n_fixtures"]

# Columns that must hold a real number. predicted_points and points_per_90 are
# absent from NON_NEGATIVE on purpose: a red card or an own goal makes a
# genuinely negative FPL score, and a model predicting one must be able to say
# so rather than have the log silently refuse it.
NUMERIC = [
    "gameweek",
    "player_id",
    "price",
    "predicted_points",
    "expected_minutes",
    "points_per_90",
    "n_fixtures",
]
NON_NEGATIVE = ["gameweek", "player_id", "price", "expected_minutes", "n_fixtures"]

TIMESTAMP = "%Y-%m-%dT%H:%M:%SZ"

# The first season's log directory. Every season's directory carries SPEC
# section 5 rules 1 and 2; season_directory names the later ones.
LOG_DIR_NAME = "predictions"

# SPEC section 5: gw<NN>_<model_version>.csv, zero-padded, and model_version
# free of "_" or the name has two readings.
ENTRY_FILENAME = re.compile(r"^gw(\d{2})_([^_]+)\.csv$")

# A systematically broken entry has one fault per row. Reporting all 654 of
# them buries the diagnosis; reporting one at a time means finding the next
# only after fixing the last, at a deadline.
MAX_REPORTED = 10


def parse_entry_filename(path):
    """Split an entry filename back into (gameweek, model_version).

    The inverse of the name write_entry builds. The scoring harness reads
    `predictions/` as a directory listing, so the filename has to be
    unambiguously parseable — which is why `model_version` may not contain an
    underscore, and why the gameweek is zero-padded rather than bare.

    Raises ValueError rather than exiting: callers that walk a directory want
    to report a bad name alongside the others, not die on the first one.
    """
    name = Path(path).name
    match = ENTRY_FILENAME.match(name)
    if match is None:
        raise ValueError(
            f"{name!r} is not a prediction log entry name.\n"
            "Expected gw<NN>_<model_version>.csv with a zero-padded gameweek "
            "and no underscore in the model version — 'gw04_baseline-v1.csv', "
            "not 'gw4_baseline-v1.csv' and not 'gw04_baseline_v1.csv'."
        )
    return int(match.group(1)), match.group(2)


def read_entry(path):
    """Read a committed entry back into typed rows, as (rows, faults).

    Parsing is itself a check. Every column SPEC section 5 types as a number
    has to survive being read back as one, and an int column holding "1.0" is a
    fault rather than a value to coerce quietly — the scoring harness joins on
    player_id and does arithmetic on predicted_points.

    The read side of the contract, beside the write side, so that the verifier
    and the scoring harness read an entry identically. A second reader would
    drift from this one, and the two would then disagree about what a
    committed entry says.

    Faults here are structural, so the caller stops rather than continuing to
    the cross-checks: a row that could not be parsed would then be reported a
    second time as a player missing from the entry.
    """
    with Path(path).open(newline="") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            return [], [f"{path} is empty — not even a header row"]
        lines = list(reader)

    if header != FIELDS:
        return [], [
            "the column set does not match the SPEC section 5 contract, in "
            "which order is part of the contract:\n"
            f"      file: {header}\n"
            f"  expected: {FIELDS}"
        ]

    rows, faults = [], []
    for index, values in enumerate(lines):
        if len(values) != len(FIELDS):
            faults.append(f"row {index}: has {len(values)} fields, expected {len(FIELDS)}")
            continue
        row: dict[str, Any] = dict(zip(FIELDS, values, strict=True))
        parsed = True
        for field in NUMERIC:
            text = row[field]
            try:
                row[field] = int(text) if field in INTEGER else float(text)
            except (TypeError, ValueError):
                kind = "an int" if field in INTEGER else "a number"
                faults.append(f"row {index}: {field} is {text!r}, not {kind}")
                parsed = False
        if parsed:
            rows.append(row)

    if not rows and not faults:
        faults.append(f"{path} has a header but no rows")
    return rows, faults


def _number_fault(row, index, field):
    """Why `field` is not a usable number in this row, or None if it is."""
    value = row[field]
    # bool is a subclass of int, so True would otherwise pass as a number and
    # then be written to the CSV as "True".
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"row {index}: {field} is {value!r}, which is not a number"
    if math.isnan(value):
        return f"row {index}: {field} is NaN"
    if math.isinf(value):
        return f"row {index}: {field} is {value}"
    if field in NON_NEGATIVE and value < 0:
        return f"row {index}: {field} is {value}, which cannot be negative"
    if field in INTEGER and not isinstance(value, int):
        return (
            f"row {index}: {field} is {value!r}, which SPEC section 5 types "
            "as int — a float reaches the CSV as '1.0'"
        )
    return None


def validate_rows(rows, target_gw):
    """Check a complete entry against the SPEC section 5 schema.

    Expects rows with every column present and typed — the shape write_entry
    holds just before it writes, and the shape the scoring harness will read
    back. Raises ValueError listing what is wrong; returns None if the entry
    is sound.

    Collects faults rather than raising on the first, because the caller is
    usually a person minutes from a deadline who needs to know how much is
    wrong, not merely that something is.
    """
    if not rows:
        raise ValueError("an entry must contain at least one row")

    faults = []
    expected = set(FIELDS)
    well_formed = True

    for index, row in enumerate(rows):
        missing = expected - set(row)
        unexpected = set(row) - expected
        if missing:
            faults.append(f"row {index}: missing {sorted(missing)}")
        if unexpected:
            faults.append(f"row {index}: unexpected {sorted(unexpected)}")
        if missing or unexpected:
            # The per-field checks below would raise KeyError, and their
            # findings would be noise next to a wrong column set anyway.
            well_formed = False
            continue

        if row["gameweek"] != target_gw:
            faults.append(
                f"row {index}: gameweek is {row['gameweek']!r}, "
                f"but this entry targets GW{target_gw}"
            )
        if row["status"] not in STATUSES:
            faults.append(
                f"row {index}: status is {row['status']!r}, not one of {' '.join(sorted(STATUSES))}"
            )
        if row["position"] not in POSITIONS:
            faults.append(
                f"row {index}: position is {row['position']!r}, "
                f"not one of {' '.join(sorted(POSITIONS))}"
            )
        for field in NUMERIC:
            fault = _number_fault(row, index, field)
            if fault:
                faults.append(fault)
                well_formed = False

    # One row per player. Duplicates pass the sort-order check trivially — a
    # repeated id is already in ascending order with itself — and would be
    # double-counted by every metric the scoring harness pools, with nothing in
    # the committed file revealing it.
    counts = Counter(row["player_id"] for row in rows if "player_id" in row)
    duplicated = sorted((pid for pid, n in counts.items() if n > 1), key=str)
    if duplicated:
        faults.append(
            f"player_id appears more than once: {duplicated[:5]}"
            + (f" and {len(duplicated) - 5} more" if len(duplicated) > 5 else "")
        )

    # SPEC section 5: descending predicted_points, ties by ascending player_id.
    # Skipped when the numbers are already suspect, since sorting NaN or a
    # string would report a second, derived failure for the same cause.
    if well_formed:
        order = [(-row["predicted_points"], row["player_id"]) for row in rows]
        if order != sorted(order):
            first = next(i for i in range(len(order) - 1) if order[i] > order[i + 1])
            faults.append(
                f"rows {first} and {first + 1} are out of the contract sort "
                "order (descending predicted_points, ties by ascending "
                "player_id): "
                f"{rows[first]['predicted_points']}/"
                f"{rows[first]['player_id']} before "
                f"{rows[first + 1]['predicted_points']}/"
                f"{rows[first + 1]['player_id']}"
            )

    if faults:
        shown = faults[:MAX_REPORTED]
        more = f"\n... and {len(faults) - MAX_REPORTED} more" if len(faults) > MAX_REPORTED else ""
        raise ValueError(
            f"{len(faults)} schema violation(s) in this entry:\n  " + "\n  ".join(shown) + more
        )


def parse_timestamp(value, what):
    try:
        return datetime.strptime(value, TIMESTAMP).replace(tzinfo=UTC)
    except (TypeError, ValueError):
        raise SystemExit(
            f"{what} is {value!r}, which is not a SPEC section 5 timestamp.\n"
            "Expected YYYY-MM-DDTHH:MM:SSZ."
        ) from None


def _is_the_log(out_dir):
    """Whether this directory is the append-only log rather than scratch space.

    Only the log (`predictions/`, or a later season's `predictions-2027-28/`)
    carries hard rules 1 and 2. Exploratory runs against a
    past gameweek are legitimate and must stay possible, so the post-deadline
    guard is fatal here and advisory everywhere else.

    Matched on the directory's own name rather than on its path relative to the
    process working directory. The commands now refuse to run anywhere but the
    repository root (fpl/paths.py), but write_entry is also a library function,
    and resolving "predictions" against the cwd made a deadline-critical guard
    fail open for the very same directory reached from anywhere else, degrading
    a refusal into a warning that scrolls past above twenty lines of table.

    Fails closed by design: scratch space that happens to be named predictions
    gets the strict treatment, which costs a rename. The other direction costs
    a committed entry that cannot be told from one written knowing the result.
    """
    return season_of_directory(Path(out_dir).resolve()) is not None


def write_entry(rows, out_dir, target_gw, model_version, snapshot_id, deadline):
    """Write one prediction log entry and return its path.

    Stamps the provenance columns onto every row: which model produced the
    entry, which snapshot it was produced from, and when. A committed entry
    that cannot be traced back to its inputs is not evidence of anything.

    `out_dir` None is the log: the directory of the deadline's season.
    """
    if not rows:
        raise SystemExit(
            "No players produced a prediction — refusing to write an empty "
            "log entry.\nA header-only CSV in predictions/ would be permanent "
            "under hard rule 1 and indistinguishable from a real entry."
        )

    if "_" in model_version:
        raise SystemExit(
            f"model_version {model_version!r} contains an underscore.\n"
            f"'gw{target_gw:02d}_{model_version}.csv' would have two readings "
            "and stop being parseable back into gameweek and model version.\n"
            "Use '-' instead."
        )

    deadline_at = parse_timestamp(deadline, "deadline")
    now = datetime.now(UTC)
    generated_at = now.strftime(TIMESTAMP)
    if out_dir is None:
        season = season_of_deadline(deadline_at)
        if season < FIRST_SEASON:
            raise SystemExit(
                f"The GW{target_gw} deadline {deadline} is {season}'s, before the log began "
                f"in {FIRST_SEASON}: there is no log to write it to. Pass --out scratch/ "
                "for an exploratory run.\nNothing was written."
            )
        out_dir = season_directory(season)

    # SPEC section 5 rule 5. A prediction made at or after its own deadline
    # cannot be distinguished from one made knowing the result, so it is not
    # evidence of anything — but only predictions/ makes that claim, and
    # backfilling a past gameweek into scratch/ is ordinary exploratory work.
    if now >= deadline_at:
        late = (
            f"generated_at_utc {generated_at} is at or after the GW{target_gw} deadline {deadline}."
        )
        if _is_the_log(out_dir):
            raise SystemExit(
                late + "\nRefusing to write to the prediction log: an entry "
                "made after its deadline is indistinguishable from one made "
                "knowing the result.\nNothing was written."
            )
        print(
            f"WARNING: {late}\n"
            f"         Fine for an exploratory run in {out_dir}, but this "
            "could never go in predictions/."
        )

    # A retired model's record has ended (fpl.log.roles). fpl-entry already
    # skips it; this also stops its own command, run from memory, putting an
    # entry in the log that every later scoring run would refuse.
    if _is_the_log(out_dir):
        season = season_of_deadline(deadline_at)
        last = roles.last_gameweek(model_version, season)
        if last is not None and target_gw > last:
            raise SystemExit(
                f"{model_version} retired after GW{last} in {season} (fpl.log.roles), so it "
                f"has no GW{target_gw} entry. Pass --out scratch/ for an exploratory run.\n"
                "Nothing was written."
            )

    # Each season's entries in its own directory (#72): a 2027/28 GW4 written
    # into predictions/ would sit where 2026/27's GW4 is, or beside it as the
    # wrong season's.
    if _is_the_log(out_dir):
        holds = season_of_directory(Path(out_dir).resolve())
        season = season_of_deadline(deadline_at)
        if holds != season:
            raise SystemExit(
                f"{out_dir} holds {holds}'s entries, and the GW{target_gw} deadline "
                f"{deadline} is {season}'s. "
                + (
                    f"Its directory is {season_directory(season)}/."
                    if season >= FIRST_SEASON
                    else f"The log began in {FIRST_SEASON}."
                )
                + "\nNothing was written."
            )

    # Provenance is write_entry's to state, from its own arguments. A row that
    # arrives carrying it is either a model that misunderstands the contract or
    # one forging where a prediction came from, and quietly overwriting the
    # value would leave both undiagnosed.
    forged = sorted({f for row in rows for f in PROVENANCE if f in row})
    if forged:
        raise SystemExit(
            f"Rows arrived carrying provenance columns: {forged}.\n"
            "write_entry stamps model_version, snapshot_id, generated_at_utc "
            "and deadline_utc from its own arguments — a model must not set "
            "them.\nNothing was written."
        )

    # Build the stamped rows up front rather than mutating the caller's dicts
    # during the write. validate_rows checks the entry exactly as it will be
    # written, and a caller that reuses its rows afterwards — writing the same
    # predictions to scratch/ and predictions/, say — does not find provenance
    # from the first write already sitting in them.
    stamped = [
        dict(
            row,
            model_version=model_version,
            snapshot_id=snapshot_id,
            generated_at_utc=generated_at,
            deadline_utc=deadline,
        )
        for row in rows
    ]

    try:
        validate_rows(stamped, target_gw)
    except ValueError as e:
        raise SystemExit(
            f"{e}\nRefusing to write a malformed entry. Nothing was written.\n"
            "This is caught here, before the deadline, because after it the "
            "file would be immutable under hard rule 1."
        ) from None

    outdir = Path(out_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    outpath = outdir / f"gw{target_gw:02d}_{model_version}.csv"

    taken = (
        f"{outpath} already exists.\n"
        "The prediction log is append-only — entries are never rewritten. "
        "Delete it manually only if it was never committed."
    )
    if outpath.exists():
        raise SystemExit(taken)

    # Build the entry in a temp file alongside the target, then link it into
    # place. A partial write is worse than no write here for a reason specific
    # to this directory: a truncated CSV sitting at the final path would be
    # refused by the append-only guard on the next run, so recovering from a
    # Ctrl-C would mean deleting a file out of predictions/ — the one operation
    # rule 1 exists to prevent, performed in a hurry.
    #
    # os.link rather than the os.replace that fetch.py uses. replace overwrites
    # by design, which is right for refetching a snapshot and wrong here; link
    # fails if the name is taken, so exclusivity and atomicity are a single
    # operation with no window between the check and the write.
    tmp = outpath.with_suffix(outpath.suffix + ".tmp")
    try:
        with tmp.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            for row in stamped:
                writer.writerow(row)
        try:
            os.link(tmp, outpath)
        except FileExistsError:
            raise SystemExit(taken) from None
    finally:
        # Runs on both paths: after a successful link the temp name is a second
        # name for the same file, and on failure it is a partial entry that must
        # not be left in predictions/ where it could be committed.
        tmp.unlink(missing_ok=True)

    return outpath


# --- Seasons (#72, ADR 0023) --------------------------------------------------
#
#     predictions/                2026/27, the season the log began in, for good
#     predictions-2027-28/        every later season, each in its own directory
#
# Entry names carry the gameweek and not the season, so 2027/28's GW4 needs a
# directory of its own beside 2026/27's. 2026/27 stays in predictions/
# because moving a committed entry is rewriting it (hard rule 1). The derived
# directories follow the same pattern (scores/, scores-2027-28/, and the same
# for reports/), so each season's scores sit beside its entries. An entry's
# season is read from its own deadline_utc, and the log's readers check that
# it agrees with the directory the entry is in.

# The season the log began in, which keeps the plain directory names.
FIRST_SEASON = "2026/27"

SCORES = "scores"
REPORTS = "reports"

SEASON = re.compile(r"^(\d{4})/(\d{2})$")
# tools/check_log_immutable.py has its own, looser pattern, as it runs
# without the package installed; tests/tools/test_log_immutability.py checks it
# covers every directory named here (it may protect more, never less).
SUFFIX = re.compile(r"^-(\d{4})-(\d{2})$")


def season_of_deadline(deadline):
    """'2026/27' for any deadline from July 2026 to June 2027.

    `deadline` is a datetime or an ISO 8601 string. Seasons start in August;
    July is the cut so a deadline can never fall on the wrong side of it.
    """
    if isinstance(deadline, str):
        deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    start = deadline.year if deadline.month >= 7 else deadline.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


def _check(season):
    match = SEASON.match(season or "")
    if match is None or (int(match.group(1)) + 1) % 100 != int(match.group(2)):
        raise ValueError(f"{season!r} is not a season: expected '2027/28'")
    if season < FIRST_SEASON:
        raise ValueError(f"{season} is before the log began, in {FIRST_SEASON}")
    return match


def season_directory(season, base=LOG_DIR_NAME):
    """`base` for the first season, `base`-2027-28 for a later one, as a Path."""
    match = _check(season)
    if season == FIRST_SEASON:
        return Path(base)
    return Path(f"{base}-{match.group(1)}-{match.group(2)}")


def season_of_directory(path, base=LOG_DIR_NAME):
    """The season a directory holds, from its own name, or None if it is not one.

    Matched on the name alone, as fpl.log.contract matches the log, so the
    same directory reached by any path is recognised.
    """
    name = Path(path).name
    if name == base:
        return FIRST_SEASON
    if not name.startswith(base):
        return None
    match = SUFFIX.match(name[len(base) :])
    if match is None:
        return None
    season = f"{match.group(1)}/{match.group(2)}"
    try:
        _check(season)
    except ValueError:
        return None
    return season


def season_directories(root=".", base=LOG_DIR_NAME):
    """{season: Path} for every season's `base` directory under `root`, in season order."""
    found = {}
    for path in sorted(Path(root).iterdir()) if Path(root).is_dir() else ():
        season = season_of_directory(path, base) if path.is_dir() else None
        if season is not None:
            found[season] = path
    return dict(sorted(found.items()))
