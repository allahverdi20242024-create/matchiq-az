"""Replay domestic title races and Champions League title races with/without Elo."""
import asyncio
import re
from collections import Counter
from datetime import date, datetime, time

import httpx

from matchiq.providers import BAKU, Competition, OpenFootball
from matchiq.season import forecast
from matchiq.sport_eden import HISTORY_URL, map_clubs, ratings_before, read_history

LEAGUES = {"PL": "en.1", "PD": "es.1", "SA": "it.1", "BL1": "de.1", "FL1": "fr.1"}
TRIALS = 100_000
CL_TEXT_URL = "https://raw.githubusercontent.com/openfootball/champions-league/master/2025-26/cl.txt"


class Archive:
    def __init__(self, client):
        self.client = client

    async def get(self, url):
        response = await self.client.get(url)
        response.raise_for_status()
        return response.json()


class LeaguePhase:
    def __init__(self, matches):
        self.matches = matches

    async def get(self, _url):
        return {"matches": self.matches}


def text_league_results(content, season):
    matches = []
    stage = ""
    match_date = None
    for line in content.splitlines():
        if line.startswith("▪"):
            stage = line.removeprefix("▪").strip()
            if stage.startswith(("Playoff", "Final")):
                break
        if not stage.startswith("League, Matchday "):
            continue
        day = re.fullmatch(r"\s*[A-Z][a-z]{2} ([A-Z][a-z]{2}) (\d{1,2})(?: \d{4})?\s*", line)
        if day:
            month = datetime.strptime(day[1], "%b").month
            match_date = date(season + (month < 7), month, int(day[2]))
        game = re.match(r"^\s*(?:\d{2}:\d{2}\s+)?(.+?) \([A-Z]{3}\)\s+v\s+(.+?) \([A-Z]{3}\)\s+(\d+)-(\d+)", line)
        if game and match_date:
            matches.append({"date": match_date.isoformat(), "round": stage, "team1": game[1],
                            "team2": game[2], "score": {"ft": [int(game[3]), int(game[4])]}})
    return matches


async def compare_champions_league(client, archive, identities, histories):
    first = await archive.get("https://raw.githubusercontent.com/openfootball/football.json/master/2024-25/uefa.cl.json")
    second = await client.get(CL_TEXT_URL)
    second.raise_for_status()
    seasons = [
        (2024, [row for row in first["matches"] if row["round"].startswith("League,")]),
        (2025, text_league_results(second.text, 2025)),
    ]
    for year, results in seasons:
        snapshot = await OpenFootball(LeaguePhase(results)).fetch(Competition("CL", "uefa.cl"), year)
        assert len(snapshot.matches) == 144 and all(match.score is not None for match in snapshot.matches)
        snapshot = snapshot.model_copy(update={"matches": [
            match.model_copy(update={"stage": "LEAGUE_STAGE"}) for match in snapshot.matches
        ]})
        # UEFA records Paris Saint-Germain as the champion of both seasons.
        winner_id, = {team.id for match in snapshot.matches for team in (match.home, match.away)
                      if team.name.startswith("Paris Saint-Germain")}
        for line in compare(snapshot, (date(year, 11, 1), date(year + 1, 1, 1)),
                            winner_id, identities, histories):
            print(line)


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
        variants = (forecast(*args, use_elo=False), forecast(*args),
                    forecast(*args, tuple(sorted(ratings.items()))))
        statuses = [result["status"] for result in variants]
        if any(status != "ok" for status in statuses):
            yield f"{snapshot.season} {snapshot.competition} {cutoff}: {' / '.join(statuses)}"
            continue
        probabilities = [next(row["champion"] for row in result["teams"] if row["team"].id == champion)
                         for result in variants]
        yield (f"{snapshot.season} {snapshot.competition} {cutoff}: {names[champion]} "
               f"no Elo {probabilities[0]:.2%}, local {probabilities[1]:.2%}, "
               f"Sport Eden {probabilities[2]:.2%} (Elo {len(ratings)}/{len(names)})")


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
        await compare_champions_league(client, archive, identities, histories)


if __name__ == "__main__":
    asyncio.run(run())
