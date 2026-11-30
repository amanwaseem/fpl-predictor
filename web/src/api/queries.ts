// Queries more than one page reads, defined once so their keys and options agree.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { playingGameweek, weekState } from "../week";
import { api, unwrap, type Schemas } from "./client";

// Every logged model: its gameweeks and role. It needs only the log.
export function useModels() {
  return useQuery({ queryKey: ["models"], queryFn: () => unwrap(api.GET("/v1/models")) });
}

export function useScorecard() {
  return useQuery({ queryKey: ["scorecard"], queryFn: () => unwrap(api.GET("/v1/scorecard")) });
}

export function useStatus() {
  return useQuery({ queryKey: ["status"], queryFn: () => unwrap(api.GET("/v1/status")) });
}

// One gameweek: its deadline, whether it is settled, and its fixtures.
export function useGameweek(gameweek: number | null | undefined) {
  return useQuery({
    queryKey: ["gameweek", gameweek],
    enabled: !!gameweek,
    queryFn: () =>
      unwrap(api.GET("/v1/gameweeks/{gameweek}", { params: { path: { gameweek: gameweek! } } })),
  });
}

// Players who may miss the next gameweek, from FPL's latest news, most owned
// first. The API reads FPL for it and keeps the answer a few minutes.
export function useNews() {
  return useQuery({
    queryKey: ["news"],
    queryFn: () => unwrap(api.GET("/v1/news")),
    // Not worth a second request to FPL if the first failed.
    retry: false,
  });
}

// What the week is doing (web/src/week.ts): predictions out, a gameweek in
// play, or between the two. The front page and the menu's live dot share it.
export function useWeek() {
  const status = useStatus();
  // The gameweek whose deadline passed last is the one that may be in play.
  const current = useGameweek(status.data ? playingGameweek(status.data) : null);
  // The clock moves, so a page left open turns live at kick-off, and reads
  // the status the countdown refetches at the deadline against the time now.
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const tick = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(tick);
  }, []);
  return {
    status,
    week: status.data ? weekState(status.data, current.data?.fixtures, now) : null,
  };
}

// Once a minute: FPL's live data is cached that long by the API (#199).
export const LIVE_POLL_MS = 60_000;

// While a match is on, and between one match and the next on a match day: a
// poll that stopped when the early match ended would never see the later
// ones start. Not for a kick-off more than this far ahead.
const NEXT_MATCH_HOURS = 3;

function keepAsking(data: Schemas["Live"] | undefined): boolean {
  if (!data) return false;
  if (data.in_play) return true;
  const soon = Date.now() + NEXT_MATCH_HOURS * 3_600_000;
  return data.fixtures.some(
    (f) => f.state === "not_started" && !!f.kickoff_utc && Date.parse(f.kickoff_utc) <= soon,
  );
}

// A gameweek's live points and scores, and a team's picks if one is given.
// Asked again every minute while a match is on, and not otherwise.
export function useLive(gameweek: number | null | undefined, team?: number | null) {
  return useQuery({
    queryKey: ["live", gameweek, team ?? null],
    enabled: !!gameweek,
    queryFn: () =>
      unwrap(
        api.GET("/v1/live/{gameweek}", {
          params: { path: { gameweek: gameweek! }, query: { team: team ?? undefined } },
        }),
      ),
    refetchInterval: (query) => (keepAsking(query.state.data) ? LIVE_POLL_MS : false),
    retry: false,
  });
}

// An entry covers every player in the game, about 700; one request holds them all.
export const ENTRY_LIMIT = 1000;

// One model's whole entry for a gameweek. The predictions page, the front
// page's top picks and the optimiser's photos share it through this key.
export function useEntry(gameweek: number | null | undefined, model: string | null | undefined) {
  return useQuery({
    queryKey: ["predictions", gameweek, model],
    enabled: !!gameweek && !!model,
    queryFn: () =>
      unwrap(
        api.GET("/v1/gameweeks/{gameweek}/predictions", {
          params: { path: { gameweek: gameweek! }, query: { model: model!, limit: ENTRY_LIMIT } },
        }),
      ),
  });
}

// {player id: FPL player code} from an entry, for photos where a response
// (the optimiser's picks) has ids but no codes. It is the entry the
// predictions page fetches, under the same key, so it is often cached.
export function usePhotoCodes(
  gameweek: number | null | undefined,
  model: string | null | undefined,
) {
  const entry = useEntry(gameweek, model);
  return useMemo(
    () => new Map((entry.data?.items ?? []).map((p) => [p.player_id, p.player_code])),
    [entry.data],
  );
}

// FPL's positions, in the order a team sheet lists them.
export const POSITIONS = ["GKP", "DEF", "MID", "FWD"] as const;

export const POSITION_NAMES: Record<string, string> = {
  GKP: "Goalkeepers",
  DEF: "Defenders",
  MID: "Midfielders",
  FWD: "Forwards",
};
