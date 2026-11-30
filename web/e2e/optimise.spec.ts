import { expect, test, type Page } from "@playwright/test";
import { fakeStatus, stubPredictionsOut } from "./fixtures";

// Advice is given before a deadline, with the next predictions out (#198).
test.beforeEach(async ({ page }) => {
  await stubPredictionsOut(page);
});

test("the best squad from scratch is fifteen players, solved from the log", async ({ page }) => {
  await page.goto("/optimise");
  await page.getByRole("button", { name: /Pick the best squad/ }).click();
  const squad = page.getByRole("group", { name: "Best squad" });
  await expect(squad.locator(".shirt")).toHaveCount(15);
  await expect(squad.locator("[data-captain]")).toHaveCount(1);
  await expect(squad.locator("[data-vice]")).toHaveCount(1);
});

// The advice route reads the manager's team from the live FPL API, which CI
// does not call: it is stubbed, around a squad the real optimiser picked.
test("advice for a team shows its transfers and XI", async ({ page, request }) => {
  const real = await (
    await request.post("/v1/optimise", { data: { model: "baseline-v1" } })
  ).json();
  const [out, into] = [real.squad.bench[0], real.squad.xi[0]];
  await page.route("**/v1/entries/123/advice*", (route) =>
    route.fulfill({
      json: {
        fpl_team_id: 123,
        season: real.season,
        gameweek: real.gameweek,
        model_version: real.model_version,
        deadline_utc: real.deadline_utc,
        deadline_passed: false,
        picks_gameweek: real.gameweek - 1,
        cached: false,
        estimates: {
          selling_prices: "Estimated from purchase prices.",
          free_transfers: "Estimated as 1.",
        },
        squad: real.squad,
        plan: {
          transfers: [{ out, into, selling_price: out.price }],
          free_transfers: 1,
          hits: 0,
          hit_points: 0,
          gain: 1.5,
          xi_gain: 1.5,
          bank: 0.5,
          bank_after: 0.1,
          bench_weight: 0.1,
          over_cap: {},
        },
      },
    }),
  );
  await page.goto("/optimise");
  await page.getByLabel("FPL team ID").fill("123");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page).toHaveURL(/team=123/);
  await expect(page.getByRole("list", { name: "Transfers" })).toContainText(into.web_name);
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();
  await page.getByText("How we worked this out").click();
  await expect(page.getByText("Estimated from purchase prices.")).toBeVisible();
});

test("an upstream failure is shown as the API words it", async ({ page }) => {
  await page.route("**/v1/entries/77/advice*", (route) =>
    route.fulfill({
      status: 502,
      contentType: "application/problem+json",
      json: {
        type: "about:blank",
        title: "Bad Gateway",
        status: 502,
        detail: "The FPL API did not answer.",
        instance: "/v1/entries/77/advice",
      },
    }),
  );
  await page.goto("/optimise?team=77");
  await expect(page.getByRole("alert")).toContainText("FPL isn’t answering right now");
});

test("a team FPL doesn't know is named, in a manager's words", async ({ page }) => {
  await page.route("**/v1/entries/5/advice*", (route) =>
    route.fulfill({
      status: 404,
      contentType: "application/problem+json",
      json: {
        type: "about:blank",
        title: "Not Found",
        status: 404,
        detail: "The FPL API has nothing at entry/5/.",
      },
    }),
  );
  await page.goto("/optimise?team=5");
  await expect(page.getByRole("alert")).toContainText("No FPL team has the ID 5");
});

// Remembering the reader's own team, in this browser only (#176). A small
// stubbed answer is enough: what is tested is what is remembered, and when.
// A real best squad, solved once per worker and shared: the advice stubs need
// one, and CI runs the API with the solver's rate limit on (ten a minute), so
// asking in every test would run into it.
let realSquad: Promise<Record<string, any>> | null = null; // eslint-disable-line @typescript-eslint/no-explicit-any
function bestSquad(page: Page) {
  realSquad ??= page.request
    .post("/v1/optimise", { data: { model: "baseline-v1" } })
    .then((response) => {
      if (!response.ok()) throw new Error(`/v1/optimise answered ${response.status()}`);
      return response.json();
    });
  return realSquad;
}

async function stubAdvice(page: Page, id: number) {
  const real = await bestSquad(page);
  await page.route(`**/v1/entries/${id}/advice*`, (route) =>
    route.fulfill({
      json: {
        fpl_team_id: id,
        season: real.season,
        gameweek: real.gameweek,
        model_version: real.model_version,
        deadline_utc: real.deadline_utc,
        deadline_passed: false,
        picks_gameweek: real.gameweek - 1,
        cached: false,
        estimates: { selling_prices: "estimated", free_transfers: "given" },
        squad: real.squad,
        plan: null,
      },
    }),
  );
}

test("my team is remembered after asking, and can be forgotten", async ({ page }) => {
  await stubAdvice(page, 321);
  await page.goto("/optimise");
  await page.getByLabel("FPL team ID").fill("321");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();

  await page.goto("/");
  await expect(page.getByRole("link", { name: /Your team · 321/ })).toBeVisible();
  await page.goto("/optimise");
  await expect(page).toHaveURL(/team=321/);
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();

  await page.getByRole("button", { name: "Forget my team" }).click();
  await expect(page).not.toHaveURL(/team=/);
  await page.goto("/optimise");
  await expect(page.getByLabel("FPL team ID")).toHaveValue("");
});

test("a shared link shows its own team, and leaves mine remembered", async ({ page }) => {
  await stubAdvice(page, 321);
  await stubAdvice(page, 654);
  await page.goto("/optimise");
  await page.getByLabel("FPL team ID").fill("321");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();

  await page.goto("/optimise?team=654");
  await expect(page.getByText("Team 654 ·")).toBeVisible();
  await expect(page.getByText("Remembered in this browser: team 321.")).toBeVisible();
  await page.goto("/optimise");
  await expect(page).toHaveURL(/team=321/);
});

test("a team asked for again after forgetting is remembered, though its advice is cached", async ({
  page,
}) => {
  await stubAdvice(page, 321);
  await page.goto("/optimise");
  await page.getByLabel("FPL team ID").fill("321");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();
  await page.getByRole("button", { name: "Forget my team" }).click();
  await page.goBack();
  await expect(page).not.toHaveURL(/team=321/);

  await page.getByLabel("FPL team ID").fill("321");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByText("Remembered in this browser: team 321.")).toBeVisible();
});

test("My team in the header brings the remembered team back from a shared link", async ({
  page,
}) => {
  await stubAdvice(page, 321);
  await stubAdvice(page, 654);
  await page.goto("/optimise");
  await page.getByLabel("FPL team ID").fill("321");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();
  await page.goto("/optimise?team=654");
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "My team" })
    .click();
  await expect(page).toHaveURL(/team=321/);
});

test("a 404 for an existing team's picks is not called an unknown team", async ({ page }) => {
  await page.route("**/v1/entries/8/advice*", (route) =>
    route.fulfill({
      status: 404,
      contentType: "application/problem+json",
      json: {
        type: "about:blank",
        title: "Not Found",
        status: 404,
        detail: "The FPL API has nothing at entry/8/event/10/picks/.",
      },
    }),
  );
  await page.goto("/optimise?team=8");
  await expect(page.getByRole("alert")).toContainText("entry/8/event/10/picks/");
  await expect(page.getByRole("alert")).not.toContainText("No FPL team has the ID");
});

test("with storage blocked, My team works as before", async ({ page }) => {
  await page.addInitScript(() => {
    for (const name of ["getItem", "setItem", "removeItem"] as const) {
      Storage.prototype[name] = () => {
        throw new DOMException("blocked", "SecurityError");
      };
    }
  });
  await stubAdvice(page, 321);
  await page.goto("/optimise");
  await page.getByLabel("FPL team ID").fill("321");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();
  await expect(page.getByText(/Remembered in this browser/)).toHaveCount(0);
});

test("the form follows the URL, back and forward included", async ({ page }) => {
  for (const id of ["11", "22"]) {
    await page.route(`**/v1/entries/${id}/advice*`, (route) =>
      route.fulfill({
        status: 404,
        contentType: "application/problem+json",
        json: { type: "about:blank", title: "Not Found", status: 404, detail: `No team ${id}.` },
      }),
    );
  }
  await page.goto("/optimise?team=11");
  await page.getByLabel("FPL team ID").fill("22");
  await page.getByRole("button", { name: "Get my advice" }).click();
  await expect(page.getByRole("alert")).toContainText("No team 22.");
  await page.goBack();
  await expect(page.getByLabel("FPL team ID")).toHaveValue("11");
  await expect(page.getByRole("alert")).toContainText("No team 11.");
});

// #198: straight to the advice, free transfers and hits changed in place, and
// no stale advice between deadlines.
test("a remembered team opens straight on its advice, and change brings the box back", async ({
  page,
}) => {
  await stubAdvice(page, 321);
  await page.addInitScript(() =>
    window.localStorage.setItem("fpl-predictor:my-team", JSON.stringify({ team: 321 })),
  );
  await page.goto("/optimise");
  await expect(page.getByRole("group", { name: "Advised squad" })).toBeVisible();
  await expect(page.getByLabel("FPL team ID")).toHaveCount(0);
  await page.getByRole("button", { name: "change", exact: true }).first().click();
  await expect(page.getByLabel("FPL team ID")).toHaveValue("321");
});

test("free transfers and hits change the advice without leaving the page", async ({ page }) => {
  const asked: URL[] = [];
  const real = await bestSquad(page);
  await page.route("**/v1/entries/321/advice*", (route) => {
    const url = new URL(route.request().url());
    asked.push(url);
    const given = url.searchParams.get("free_transfers");
    return route.fulfill({
      json: {
        fpl_team_id: 321,
        season: real.season,
        gameweek: real.gameweek,
        model_version: real.model_version,
        deadline_utc: real.deadline_utc,
        deadline_passed: false,
        picks_gameweek: real.gameweek - 1,
        cached: false,
        estimates: {
          selling_prices: "estimated",
          free_transfers: given === null ? "from the manager's history" : "given",
        },
        squad: real.squad,
        plan: {
          transfers: [],
          free_transfers: given === null ? 1 : Number(given),
          hits: 0,
          hit_points: 0,
          max_hits: url.searchParams.get("max_hits") === null ? null : 0,
          gain: 0,
          xi_gain: 0,
          bank: 0.5,
          bank_after: 0.5,
          bench_weight: 0.1,
          over_cap: {},
        },
      },
    });
  });
  await page.goto("/optimise?team=321");
  await expect(page.getByText("Assuming 1 free transfer ·")).toBeVisible();
  await page.getByRole("button", { name: "change", exact: true }).last().click();
  await page
    .getByRole("group", { name: "Free transfers" })
    .getByRole("button", { name: "2" })
    .click();
  await expect(page.getByText("With 2 free transfers ·")).toBeVisible();
  await expect(page).toHaveURL(/free=2/);

  await page.getByLabel("Don’t take hits").click();
  await expect(page).toHaveURL(/hits=0/);
  await expect.poll(() => asked.at(-1)?.searchParams.get("max_hits")).toBe("0");
  expect(asked.at(-1)?.searchParams.get("free_transfers")).toBe("2");
});

test("between deadlines, no stale advice: when the next comes instead", async ({ page }) => {
  await page.route("**/v1/status", (route) => route.fulfill({ json: fakeStatus(72, []) }));
  let asked = 0;
  await page.route("**/v1/entries/321/advice*", (route) => {
    asked += 1;
    return route.abort();
  });
  await page.goto("/optimise?team=321");
  await expect(page.getByRole("heading", { name: /^GW12 advice arrives/ })).toBeVisible();
  // CI's database has no fixtures, so GW11 isn't in play: it went.
  await expect(page.getByRole("link", { name: /See how gameweek 11 went/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Pick the best squad/ })).toBeDisabled();
  expect(asked).toBe(0);
});

test("advice for a deadline that has passed says so, whatever the status says", async ({
  page,
}) => {
  // The status still says GW12's predictions are out (stubPredictionsOut),
  // as a page left open across the deadline would.
  await page.route("**/v1/entries/321/advice*", (route) =>
    route.fulfill({
      json: {
        fpl_team_id: 321,
        season: "2026/27",
        gameweek: 12,
        model_version: "baseline-v1",
        deadline_utc: new Date(Date.now() - 3_600_000).toISOString(),
        deadline_passed: true,
        picks_gameweek: 11,
        cached: false,
        estimates: { selling_prices: "", free_transfers: "" },
        squad: { xi: [], bench: [] },
        plan: null,
      },
    }),
  );
  await page.goto("/optimise?team=321");
  await expect(
    page.getByRole("heading", { name: "The gameweek 12 deadline has passed" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: /advice arrives/ })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /Your advice for gameweek/ })).toHaveCount(0);
});

test("when no hits leaves no legal transfer, the reader can allow them again", async ({ page }) => {
  await page.route("**/v1/entries/321/advice*", (route) =>
    route.fulfill({
      status: 422,
      contentType: "application/problem+json",
      json: {
        type: "about:blank",
        title: "Unprocessable Entity",
        status: 422,
        detail:
          "the squad has 4 from CX, over the 3-per-club cap. ... Allow hits, or keep the squad this week.",
      },
    }),
  );
  await page.goto("/optimise?team=321&hits=0");
  await page.getByRole("button", { name: "Allow hits and ask again" }).click();
  await expect(page).not.toHaveURL(/hits=0/);
});
