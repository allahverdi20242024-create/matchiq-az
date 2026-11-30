"""Replay domestic title races and the 2024/25 Champions League with/without Elo."""
import asyncio
import re
from collections import Counter
from datetime import date, datetime, time

import httpx

from matchiq.providers import BAKU, Competition, OpenFootball
from matchiq.season import forecast
from matchiq.sport_eden import HISTORY_URL, map_clubs, ratings_before, read_history

LEAGUES = {"PL": "en.1", "PD": "es.1", "SA": "it.1", "BL1": "de.1", "FL1": "fr.1"}
TRIALS = 10_000


class Archive:
    def __init__(self, client):
        self.client = client

    async def get(self, url):
        response = await self.client.get(url)
        response.raise_for_status()
        return response.json()


def compare(snapshot, dates, champion, identities, histories):
    names = {team.id: team.name for match in snapshot.matches for team in (match.home, match.away)}
    mapped = map_clubs({team: re.sub(r" \([A-Z]{3}\)$", "", name) for team, name in names.items()},
                       identities, histories)
    for cutoff in dates:
        ratings = ratings_before(mapped, histories, cutoff)
        if champion not in ratings or len(ratings) * 3 < len(names) * 2:
            yield f"{snapshot.season} {snapshot.competition} {cutoff}: skipped (Elo {len(ratings)}/{len(names)})"
            continue
        args = snapshot.model_dump_json(), 0, datetime.combine(cutoff, time.min, BAKU), TRIALS, 173
        baseline = forecast(*args, use_elo=False)
        external = forecast(*args, tuple(sorted(ratings.items())))
        if baseline["status"] != "ok" or external["status"] != "ok":
            yield f"{snapshot.season} {snapshot.competition} {cutoff}: {baseline['status']} / {external['status']}"
            continue
        probabilities = [next(row["champion"] for row in result["teams"] if row["team"].id == champion)
                         for result in (baseline, external)]
        yield (f"{snapshot.season} {snapshot.competition} {cutoff}: {names[champion]} "
               f"{probabilities[0]:.2%} -> {probabilities[1]:.2%} (Elo {len(ratings)}/{len(names)})")


async def run():
    async with httpx.AsyncClient(timeout=20) as client:
        archive = Archive(client)
        identities, histories = {}, {}
        for year in (2024, 2025, 2026):
            response = await client.get(f"{HISTORY_URL}{year}.csv", params={"type": "normal"}, headers={
                "Accept": "text/csv", "User-Agent": "MatchIQ-AZ/1.0 (+https://matchiq-az.vercel.app/)",
            })
            response.raise_for_status()
            names, rows = read_history(response.content.decode("utf-8-sig").splitlines())
            for name, ids in names.items():
                identities.setdefault(name, set()).update(ids)
            for identity, series in rows.items():
                histories.setdefault(identity, {}).update(series)
        for year in (2024, 2025):
            for code, filename in LEAGUES.items():
                snapshot = await OpenFootball(archive).fetch(Competition(code, filename), year)
                if any(match.score is None for match in snapshot.matches):
                    print(year, code, "skipped: incomplete archive")
                    continue
                points = Counter()
                for match in snapshot.matches:
                    home, away = match.score
                    points[match.home.id] += 3 * (home > away) + (home == away)
                    points[match.away.id] += 3 * (away > home) + (home == away)
                champion, runner_up = points.most_common(2)
                if champion[1] == runner_up[1]:
                    print(year, code, "skipped: tied on points")
                    continue
                for line in compare(snapshot, (date(year, 11, 1), date(year + 1, 2, 1)),
                                    champion[0], identities, histories):
                    print(line)
        snapshot = await OpenFootball(archive).fetch(Competition("CL", "uefa.cl"), 2024)
        raw = await archive.get("https://raw.githubusercontent.com/openfootball/football.json/master/2024-25/uefa.cl.json")
        stages = [row["round"] for row in raw["matches"] if row.get("date")]
        league = [match.model_copy(update={"stage": "LEAGUE_STAGE"}) for match, stage
                  in zip(snapshot.matches, stages, strict=True) if stage.startswith("League,")]
        assert len(league) == 144
        # The archive lacks the final score. UEFA records Paris 5–0 Inter.
        winner, = {team for match in league for team in (match.home.name, match.away.name)
                   if team.startswith("Paris Saint-Germain")}
        winner_id = next(team.id for match in league for team in (match.home, match.away) if team.name == winner)
        snapshot = snapshot.model_copy(update={"matches": league})
        for line in compare(snapshot, (date(2024, 11, 1), date(2025, 1, 1)),
                            winner_id, identities, histories):
            print(line)


if __name__ == "__main__":
    asyncio.run(run())
