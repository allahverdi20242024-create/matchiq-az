import Link from "next/link";
import Image from "next/image";
import { unstable_cache } from "next/cache";
import { ClubLabel, LeagueLabel } from "@/components/club-crest";
import { getPreferences } from "@/lib/preferences";
import { fixtureDateTime } from "@/lib/real-fixtures";
import styles from "./season.module.css";
import { SeasonForm } from "./season-form";
import { LiveRefresh } from "../real-komandalar/live-refresh";

const leagues = ["PL", "PD", "SA", "BL1", "FL1", "CL"];
type Team = { id: string; name: string };
type Tie = { teams: [Team, Team]; score: [number, number]; winner_id: string };
type Forecast = {
  status: string;
  season: number;
  source: string;
  fetched_at: string;
  schedule_sources?: string[];
  trials: number;
  remaining: number;
  external_elo_teams?: number;
  teams: { team: Team; champion: number; position: number; points: number; finalist?: number }[];
  bracket: Tie[][];
  scenario_champion: Team;
};

type ForecastResult = Forecast | "rate_limited" | null;

async function loadForecast(code: string, trials?: number): Promise<ForecastResult> {
  try {
    const url = new URL("/v1/season-forecast/" + code, process.env.MATCHIQ_API_URL || "http://127.0.0.1:8000");
    if (trials !== undefined) url.searchParams.set("trials", String(trials));
    const timeout = trials !== undefined && trials > 10_000 ? 25_000 : 10_000;
    const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(timeout) });
    if (response.status === 429) return "rate_limited";
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

class ForecastUnavailable extends Error {
  constructor(readonly forecast: ForecastResult) {
    super("Season forecast unavailable");
  }
}

const cachedLatestForecast = unstable_cache(async (code: string, season: number) => {
  const result = await loadForecast(code);
  if (result === "rate_limited" || result?.season !== season || !["ok", "draw_available"].includes(result.status)) {
    throw new ForecastUnavailable(result);
  }
  return result;
}, ["season-forecast-latest-v2"], { revalidate: 60 });

async function getForecast(code: string, trials?: number) {
  if (trials !== undefined) return loadForecast(code, trials);
  const baku = new Date(Date.now() + 4 * 3600_000);
  const season = baku.getUTCFullYear() - Number(baku.getUTCMonth() < 6);
  try {
    return await cachedLatestForecast(code, season);
  } catch (error) {
    return error instanceof ForecastUnavailable ? error.forecast : loadForecast(code);
  }
}

function isStaleForecast(forecast: Forecast | null) {
  return forecast?.status === "ok" && Date.now() - Date.parse(forecast.fetched_at) >= 8 * 3600_000;
}

function TieCard({ tie }: { tie: Tie }) {
  return <div className={styles.tie}>{tie.teams.map((team, index) =>
    <div className={styles.tieTeam} key={team.id} data-winner={team.id === tie.winner_id}>
      <ClubLabel name={team.name} /><b>{tie.score[index]}</b>
    </div>)}</div>;
}

function Bracket({ forecast, en }: { forecast: Forecast; en: boolean }) {
  const columns = en ? ["Last 16", "Quarter-finals", "Semi-finals"] : ["1/8 final", "1/4 final", "Yarımfinal"];
  function stage(round: number, right = false) {
    const ties = forecast.bracket[round];
    const half = ties.length / 2;
    return <div key={round} className={styles.column}>
      <h3>{columns[round]}</h3>
      <div className={styles.ties}>
        {(right ? ties.slice(half) : ties.slice(0, half)).map(tie =>
          <TieCard key={tie.teams[0].id} tie={tie} />)}
      </div>
    </div>;
  }
  return <section className={styles.bracket} aria-labelledby="bracket-title">
    <h2 id="bracket-title">{en ? "Champions League bracket" : "Çempionlar Liqasının turnir ağacı"}</h2>
    <p>{en ? "Simulated aggregate scores" : "Simulyasiya üzrə ümumi hesab"}</p>
    <p className={styles.scrollHint} id="bracket-scroll-hint">{en ? "Swipe to see the remaining rounds." : "Digər mərhələlər üçün yana sürüşdür."}</p>
    <div className={styles.scroll} tabIndex={0} role="region" aria-describedby="bracket-scroll-hint" aria-label={en ? "Knockout bracket" : "Pley-off ağacı"}>
      <div className={styles.tree}>
        <div className={styles.side}>{[0, 1, 2].map(round => stage(round))}</div>
        <div className={styles.final}>
          <Image className={styles.trophy} src="/champions-league-trophy.png" width={650} height={665} alt="" />
          <h3>Final</h3>
          <TieCard tie={forecast.bracket[3][0]} />
          <small>{en ? "Scenario winner" : "Ssenarinin qalibi"}</small>
          <ClubLabel name={forecast.scenario_champion.name} />
        </div>
        <div className={styles.side + " " + styles.right}>{[2, 1, 0].map(round => stage(round, true))}</div>
      </div>
    </div>
  </section>;
}

export default async function SeasonForecast({ searchParams }: { searchParams: Promise<{ liqa?: string; say?: string }> }) {
  const { liqa, say } = await searchParams;
  const code = leagues.find(item => item === liqa) ?? "PL";
  const trials = typeof say === "string" && /^[1-9]\d{0,5}$/.test(say) ? Number(say) : undefined;
  const validTrials = trials !== undefined && trials <= 100_000 ? trials : undefined;
  const [{ t, intlLocale }, forecast] = await Promise.all([getPreferences(), getForecast(code, validTrials)]);
  const data = forecast === "rate_limited" ? null : forecast;
  const en = intlLocale.toLowerCase().startsWith("en");
  const percent = new Intl.NumberFormat(intlLocale, { style: "percent", maximumFractionDigits: 2 });
  const decimal = new Intl.NumberFormat(intlLocale, { maximumFractionDigits: 1 });
  const stale = isStaleForecast(data);
  const showFinalist = data?.status === "ok" && code === "CL" &&
    data.teams.some(row => typeof row.finalist === "number");
  const error = forecast === "rate_limited" ? t.simulationRateLimited : data?.status === "results_unavailable"
    ? (en ? "More completed matches are needed." : "Proqnoz üçün daha çox tamamlanmış oyun lazımdır.")
    : data?.status === "draw_available"
        ? (en ? "A forecast based on the official knockout draw is unavailable." : "Rəsmi pley-off püşkü üzrə proqnoz əlçatan deyil.")
        : data ? (en ? "A complete fixture list is unavailable." : "Tam oyun təqvimi əlçatan deyil.")
          : (en ? "Forecasts are temporarily unavailable." : "Proqnozlar müvəqqəti əlçatan deyil.");

  return <div className={styles.page}>
    <div className="heading flex-wrap">
      <h1>{t.seasonForecast}</h1>
      <Link href="/elo" className="text-sm font-semibold text-[var(--accent-link)] hover:underline">
        {en ? "Elo rankings" : "Elo sıralaması"}
      </Link>
    </div>
    <nav className={styles.leagues} aria-label={en ? "Competitions" : "Turnirlər"}>
      {leagues.map(league => <Link href={`/movsum-proqnozu?liqa=${league}`} key={league} aria-current={code === league ? "page" : undefined}>
        <LeagueLabel code={league} />
      </Link>)}
    </nav>
    <SeasonForm submit={en ? "Simulate" : "Simulyasiya et"} pendingLabel={en ? "Simulating…" : "Hesablanır…"}>
      <input type="hidden" name="liqa" value={code} />
      <label htmlFor="season-trials">{en ? "Simulation count" : "Sınaq sayı"}</label>
      <input id="season-trials" name="say" type="number" min="1" max="100000" step="1" required
        key={code + ":" + (validTrials ?? "")} defaultValue={validTrials ?? 10_000} />
    </SeasonForm>
    {data?.status === "ok" ? <>
      {stale && <p className="panel detail" role="status">
        {en ? "Showing the last available forecast." : "Son əlçatan proqnoz göstərilir."}
        {" · "}{fixtureDateTime(intlLocale).format(new Date(data.fetched_at))}
      </p>}
      {code === "CL" && data.bracket[3]?.[0]?.teams && <Bracket forecast={data} en={en} />}
      <section className="panel detail">
        <h2 id="title-chances">{en ? "Title chances" : "Çempionluq ehtimalları"}</h2>
        <p className={styles.meta}>{data.season}/{data.season + 1} · {decimal.format(data.trials)} {en ? "simulations" : "simulyasiya"} · {data.remaining} {code === "CL" ? (en ? "league-phase fixtures left" : "qalan liqa mərhələsi oyunu") : (en ? "fixtures left" : "qalan oyun")}</p>
        <div className={styles.scroll} tabIndex={0} role="region" aria-labelledby="title-chances">
          <table className={styles.table}>
            <thead><tr><th scope="col">{en ? "Club" : "Komanda"}</th><th scope="col">{en ? "Champion" : "Çempionluq"}</th>{showFinalist && <th scope="col">{en ? "Reach final" : "Finala çıxmaq"}</th>}<th scope="col">{en ? "Avg. points" : "Orta xal"}</th><th scope="col">{en ? "Avg. position" : "Orta mövqe"}</th></tr></thead>
            <tbody>{data.teams.map(row => <tr key={row.team.id}>
              <th scope="row"><ClubLabel name={row.team.name} /></th>
              <td><div className={styles.chance}><b>{percent.format(row.champion)}</b><progress value={row.champion} max={1} aria-label={en ? "Title chance" : "Çempionluq ehtimalı"} /></div></td>
              {showFinalist && <td>{row.finalist === undefined ? "—" : percent.format(row.finalist)}</td>}
              <td>{decimal.format(row.points)}</td><td>{decimal.format(row.position)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className={styles.meta}>{en ? "Tiebreakers are approximated." : "Bərabər xal qaydaları təqribi tətbiq olunur."}{code === "CL" && (en ? " Tied knockout scores are resolved randomly." : "Pley-offda bərabər hesabın qalibi təsadüfi seçilir.")}</p>
        <ul className={styles.sources}>
          <li>{data.source} · <time dateTime={data.fetched_at}>{fixtureDateTime(intlLocale).format(new Date(data.fetched_at))}</time></li>
          {!!data.external_elo_teams && <li><a href="https://sporteden.com/rankings/elo/football/download">Sport Eden Elo</a> (CC BY 4.0)</li>}
          {data.schedule_sources?.map((url, index) => <li key={url}><a href={url}>LALIGA{(data.schedule_sources?.length ?? 0) > 1 ? " " + (index + 1) : ""}</a></li>)}
        </ul>
      </section>
    </> : data?.status === "syncing" || (!forecast && validTrials === undefined) ?
      <LiveRefresh key={code + ":" + validTrials}
        label={en ? "Preparing forecast…" : "Proqnoz hazırlanır…"}
        timeoutLabel={en ? "The forecast is still unavailable. Refresh the page to try again." : "Proqnoz hələ əlçatan deyil. Yenidən yoxlamaq üçün səhifəni yenilə."} />
      : <p role="status" className="panel detail">{error}</p>}
  </div>;
}
