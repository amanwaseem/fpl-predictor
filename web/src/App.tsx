import { useEffect } from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigationType } from "react-router-dom";
import { useWeek } from "./api/queries";
import { SITE_NAME } from "./brand";
import { REPOSITORY } from "./log";
import { About } from "./pages/About";
import { Gameweek, LatestGameweek } from "./pages/Gameweek";
import { Home } from "./pages/Home";
import { Live } from "./pages/Live";
import { NotFound } from "./pages/NotFound";
import { Optimise } from "./pages/Optimise";
import { Player } from "./pages/Player";
import { TrackRecord } from "./pages/TrackRecord";

// A pulsing dot on Live while a gameweek is in play (#199). Its own component,
// so the week's minute clock redraws the dot and not every page.
function LiveDot() {
  return useWeek().week?.kind === "live" ? <span className="pulse" aria-hidden="true" /> : null;
}

export function App() {
  // A new page starts at the top, as a link to another site would; Back and
  // Forward leave the browser to restore where the reader was.
  const { pathname } = useLocation();
  const navigation = useNavigationType();
  useEffect(() => {
    if (navigation !== "POP") window.scrollTo(0, 0);
  }, [pathname, navigation]);

  return (
    <>
      <header className="site-header">
        <div className="wrap">
          <Link to="/" className="brand">
            <span className="brand-dot" aria-hidden="true" />
            {SITE_NAME}
          </Link>
          <nav className="site-nav" aria-label="Main">
            <NavLink to="/" end>
              Home
            </NavLink>
            <NavLink to="/gameweeks">Predictions</NavLink>
            <NavLink to="/live">
              <LiveDot />
              Live
            </NavLink>
            <NavLink to="/optimise">My team</NavLink>
            <NavLink to="/track-record">Track record</NavLink>
            <NavLink to="/about">How it works</NavLink>
          </nav>
        </div>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/gameweeks" element={<LatestGameweek />} />
          <Route path="/gameweeks/:gameweek" element={<Gameweek />} />
          <Route path="/players/:playerId" element={<Player />} />
          <Route path="/live" element={<Live />} />
          <Route path="/optimise" element={<Optimise />} />
          <Route path="/track-record" element={<TrackRecord />} />
          <Route path="/about" element={<About />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <footer className="site-footer">
        <div className="wrap">
          <p>
            Every prediction is published before its deadline and never edited afterwards, so the
            track record is the real one. An independent fan project, not affiliated with the
            Premier League or Fantasy Premier League.
          </p>
          <nav className="footer-links" aria-label="More">
            <Link to="/about">How it works</Link>
            <a href={REPOSITORY}>Prediction log on GitHub</a>
            <a href="/docs">Open data (for developers)</a>
          </nav>
        </div>
      </footer>
    </>
  );
}
