// The link preview, web/public/og-image.png: what a shared link to the site
// shows in a chat or a post (index.html's og:image). It is the home page's
// hero at 1200x630, with what changes by the hour (the countdown, the
// gameweek, the button, the week's picks and news) swapped for words that
// stay true, since a preview is cached by whoever shows it. After a visible change to the hero, retake it
// from the repository root, commit the file, and bump og:image's ?v= in
// index.html:
//
//   API_TARGET=https://fpl-predictor-aman.fly.dev npm --prefix web run dev   # this checkout, live data
//   BASE_URL=http://localhost:5173 npm --prefix web run og-image
//
// Without BASE_URL it takes the live site, which shows the deployed look.
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const BASE_URL = process.env.BASE_URL ?? "https://fpl-predictor-aman.fly.dev";
const OUT = fileURLToPath(new URL("../public/og-image.png", import.meta.url));

const browser = await chromium.launch();
try {
  const page = await browser.newPage({
    viewport: { width: 1200, height: 630 },
    deviceScaleFactor: 1,
    colorScheme: "dark",
    locale: "en-GB",
    timezoneId: "Europe/London",
  });
  await page.goto(new URL("/", BASE_URL).href, { waitUntil: "networkidle" });
  await page.locator(".deadline-card dl").waitFor();
  await page.evaluate(() => {
    const hero = document.querySelector(".hero");
    hero.querySelector(".kicker").textContent = "Fantasy Premier League";
    hero.querySelector(".lede").textContent =
      "Points predictions for every Premier League player, published before every deadline and scored afterwards.";
    hero.querySelector(".hero-actions")?.remove();
    // Everything below the three doors (this week's picks, team news) dates it.
    const doors = document.querySelector(".doors").closest("section");
    while (doors.nextElementSibling) doors.nextElementSibling.remove();
    const card = hero.querySelector(".deadline-card");
    card.querySelector(".eyebrow").textContent = "Every gameweek";
    card.querySelector(".big").textContent = "Free";
    card.querySelector("dl").innerHTML = [
      ["Predictions", "Before the deadline"],
      ["The log", "Never edited"],
      ["Scored", "Against what happened"],
      ["Sign-up", "None"],
    ]
      .map(([term, value]) => `<dt>${term}</dt><dd>${value}</dd>`)
      .join("");
  });
  await page.screenshot({ path: OUT });
  console.log(OUT);
} finally {
  await browser.close();
}
