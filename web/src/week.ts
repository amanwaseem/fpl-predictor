// What the week is doing, for the front page (#196). Before a deadline people
// want advice, during matches they want points, and between gameweeks they
// want to know how the last one went and when the next predictions come.
import type { Schemas } from "./api/client";
import type { Fixture } from "./fixtures";

// The entry workflow makes the entry from 30 hours before a deadline, once the
// previous gameweek has settled (ADR 0028).
export const ENTRY_WINDOW_HOURS = 30;
// A gameweek is taken to be in play until this long after its last kick-off:
// long enough for stoppage time and a late start. The finished flags come
// from the daily ingest, too late to end it sooner.
const PLAY_HOURS = 2.5;
const HOUR = 3_600_000;
// Gameweeks in a Premier League season.
export const GAMEWEEKS = 38;

export type WeekState =
  | { kind: "live"; gameweek: number }
  // Its deadline has passed and its first match hasn't kicked off.
  | { kind: "kickoff"; gameweek: number; kickoff: string }
  | { kind: "predictions"; gameweek: number; deadline: string }
  | {
      kind: "between";
      // The gameweek whose deadline has passed, if any, and the next one.
      last: number | null;
      next: number | null;
      deadline: string | null;
      // When the next predictions should arrive, if that is still ahead.
      arrives: string | null;
    };

// The gameweek whose deadline passed last: the one in play, if any is. After
// the season's last deadline there is no next gameweek, so it is the one after
// the last settled, up to the season's last.
export function playingGameweek(status: Schemas["Status"]): number | null {
  const next = status.next_gameweek;
  if (next) return next > 1 ? next - 1 : null;
  const settled = status.latest_settled_gameweek;
  return settled ? Math.min(settled + 1, GAMEWEEKS) : null;
}

// `fixtures` are playingGameweek's fixtures.
export function weekState(
  status: Schemas["Status"],
  fixtures: Fixture[] | undefined,
  now: Date,
): WeekState {
  const next = status.next_gameweek;
  const last = playingGameweek(status);
  const kickoffs = (fixtures ?? [])
    .map((f) => (f.kickoff_utc ? Date.parse(f.kickoff_utc) : NaN))
    .filter((t) => !Number.isNaN(t));
  const allFinished = !!fixtures?.length && fixtures.every((f) => f.finished);
  if (
    last &&
    kickoffs.length &&
    !allFinished &&
    Math.min(...kickoffs) <= now.getTime() &&
    now.getTime() < Math.max(...kickoffs) + PLAY_HOURS * HOUR
  )
    return { kind: "live", gameweek: last };
  // Not "how it went" before it has been played.
  if (last && kickoffs.length && !allFinished && Math.min(...kickoffs) > now.getTime())
    return {
      kind: "kickoff",
      gameweek: last,
      kickoff: new Date(Math.min(...kickoffs)).toISOString(),
    };

  const deadline = status.next_deadline_utc;
  const ahead = !!deadline && Date.parse(deadline) > now.getTime();
  if (next && ahead && status.next_gameweek_entries.length)
    return { kind: "predictions", gameweek: next, deadline: deadline! };

  const arrives = ahead ? Date.parse(deadline!) - ENTRY_WINDOW_HOURS * HOUR : null;
  return {
    kind: "between",
    last,
    next: ahead ? next : null,
    deadline: ahead ? deadline : null,
    arrives: arrives && arrives > now.getTime() ? new Date(arrives).toISOString() : null,
  };
}
