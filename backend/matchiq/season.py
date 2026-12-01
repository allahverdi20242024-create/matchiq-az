from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import permutations
from math import exp
from secrets import randbits

import numpy as np

from .domain import Snapshot
from .providers import BAKU
from .simulation import InsufficientResults, rate_estimator

TEAM_COUNTS = {"PL": 20, "PD": 20, "SA": 20, "BL1": 18, "FL1": 18, "CL": 36}
DEFAULT_TRIALS = 10_000
POISSON_LOOKUP_SIZE = 1024
POISSON_LOOKUP_EDGES = np.arange(POISSON_LOOKUP_SIZE) / POISSON_LOOKUP_SIZE


def poisson_goal_cdf(rate: float):
    mass = exp(-rate)
    cumulative = mass
    values = [cumulative]
    # Fixture goal rates are capped at 8. Keep the tail through floating-point precision.
    for goals in range(1, 49):
        mass *= rate / goals
        cumulative += mass
        values.append(min(cumulative, 1.0))
    values[-1] = 1.0
    return np.asarray(values)


def draw_goals(rate: float, trials: int, rng):
    cdf = poisson_goal_cdf(rate)
    lookup = cdf.searchsorted(POISSON_LOOKUP_EDGES, side="right").astype(np.int16)
    uniforms = rng.random(trials)
    bins = (uniforms * POISSON_LOOKUP_SIZE).astype(np.int32)
    goals = lookup[bins]
    goals += uniforms >= cdf[goals]
    # A lookup bin can span several CDF thresholds, so finish those draws exactly.
    unresolved = uniforms >= cdf[goals]
    if unresolved.any():
        goals[unresolved] = cdf.searchsorted(uniforms[unresolved], side="right")
    return goals


def knockout(order, matrix, rng):
    """Follow the UEFA seeded paths, drawing the placement within each rank pair."""
    trials = order.shape[1]
    columns = np.arange(trials)
    pairs = []
    for rank in range(0, 24, 2):
        swap = rng.integers(0, 2, size=trials)
        pairs.append(order[rank + swap, columns])
        pairs.append(order[rank + 1 - swap, columns])

    def play(home, away, neutral=False):
        h1, a1 = matrix[home, away].T
        a2, h2 = matrix[away, home].T
        factor = 0.5 if neutral else 1.0
        home_goals = rng.poisson((h1 + h2) * factor)
        away_goals = rng.poisson((a1 + a2) * factor)
        winner = np.where((home_goals > away_goals) |
                          ((home_goals == away_goals) & (rng.random(trials) < 0.5)), home, away)
        return home, away, home_goals, away_goals, winner

    playoff = [(pairs[a], pairs[b]) for a, b in
               [(14, 16), (15, 17), (12, 18), (13, 19), (10, 20), (11, 21), (8, 22), (9, 23)]]
    round16 = [play(pairs[index], play(*match)[-1]) for index, match in enumerate(playoff)]
    quarters = [play(round16[a][-1], round16[b][-1]) for a, b in [(0, 6), (2, 4), (1, 7), (3, 5)]]
    semis = [play(quarters[a][-1], quarters[b][-1]) for a, b in [(0, 1), (2, 3)]]
    final = [play(semis[0][-1], semis[1][-1], neutral=True)]
    ordered_16 = [round16[index] for index in (0, 6, 2, 4, 1, 7, 3, 5)]
    return final[0][-1], [ordered_16, quarters, semis, final]


def forecast(serialized: str, day: int, as_of: datetime, trials: int, seed: int, external_elo=(), *, use_elo=True):
    snapshot = Snapshot.model_validate_json(serialized)
    code = snapshot.competition
    european = code == "CL"
    matches = [match for match in snapshot.matches if not european or match.stage == "LEAGUE_STAGE"]
    teams = {team.id: team for match in matches for team in (match.home, match.away)}
    count = TEAM_COUNTS[code]
    rounds = 8 if european else (count - 1) * 2
    today = as_of.astimezone(BAKU).date()
    known = [match for match in matches if match.score is not None and
             (match.kickoff <= as_of if match.kickoff else match.date < today)]
    groups = Counter(match.matchday for match in known)
    dates = {match.matchday: match.date for match in sorted(known, key=lambda match: match.date)}
    available_days = [number for number in range(1, rounds + 1) if groups[number] == count // 2]
    response = {"source": snapshot.source, "fetched_at": snapshot.fetched_at, "season": snapshot.season,
                "matchdays": available_days, "matchday": day, "trials": trials}
    schedule_sources = sorted({match.schedule_source_url for match in matches if match.schedule_source_url})
    if schedule_sources:
        response["schedule_sources"] = schedule_sources

    if day and day not in available_days:
        return {**response, "status": "round_unavailable"}
    pairs = {(match.home.id, match.away.id) for match in matches}
    appearances = Counter(team.id for match in matches for team in (match.home, match.away))
    valid = len(teams) == count and len(matches) == len(pairs) and set(appearances.values()) == {rounds}
    if european:
        home_counts = Counter(match.home.id for match in matches)
        valid = valid and set(home_counts.values()) == {4} and len(home_counts) == count
        valid = valid and len({frozenset(pair) for pair in pairs}) == len(matches)
    if not valid:
        return {**response, "status": "calendar_unavailable"}
    if european and not day and any(
            match.stage in {"PLAYOFFS", "PLAY_OFFS", "LAST_16", "QUARTER_FINALS", "SEMI_FINALS", "FINAL"}
            for match in snapshot.matches):
        return {**response, "status": "draw_available"}

    history = [match for match in known if not day or match.date <= dates[day]]
    history_ids = {item.id for item in history}
    remaining = [match for match in matches if match.id not in history_ids]
    ids = sorted(teams)
    index = {team_id: position for position, team_id in enumerate(ids)}
    points = np.zeros((count, 1), dtype=np.int16)
    goals = np.zeros_like(points)
    conceded = np.zeros_like(points)
    away_goals = np.zeros_like(points)
    wins = np.zeros_like(points)
    away_wins = np.zeros_like(points)
    rng = np.random.default_rng(seed)
    try:
        ratings = {team_id: rating for team_id, rating in external_elo if team_id in index}
        rates = rate_estimator(history, minimum_matches=count // 2, minimum_team_results=0,
                               external_elo=ratings, use_elo=use_elo) if remaining or european else None
        for match in history:
            home, away = index[match.home.id], index[match.away.id]
            scored, allowed = match.score
            goals[home] += scored
            goals[away] += allowed
            conceded[home] += allowed
            conceded[away] += scored
            if european:
                away_goals[away] += allowed
                wins[home] += scored > allowed
                wins[away] += allowed > scored
                away_wins[away] += allowed > scored
            points[home] += 3 * (scored > allowed) + (scored == allowed)
            points[away] += 3 * (allowed > scored) + (scored == allowed)

        if not day and snapshot.standings:
            played = Counter(team.id for match in history for team in (match.home, match.away))
            for row in snapshot.standings.rows:
                if row.team.id not in index or played[row.team.id] != row.played:
                    return {**response, "status": "calendar_unavailable"}
                points[index[row.team.id]] += row.points - (3 * row.wins + row.draws)
        points = points.repeat(trials, axis=1)
        goals = goals.repeat(trials, axis=1)
        conceded = conceded.repeat(trials, axis=1)
        if european:
            away_goals = away_goals.repeat(trials, axis=1)
            wins = wins.repeat(trials, axis=1)
            away_wins = away_wins.repeat(trials, axis=1)
        for match in remaining:
            home, away = index[match.home.id], index[match.away.id]
            home_rate, away_rate = rates(ids[home], ids[away])
            scored = draw_goals(home_rate, trials, rng)
            allowed = draw_goals(away_rate, trials, rng)
            home_win, away_win, draw = scored > allowed, allowed > scored, scored == allowed
            goals[home] += scored
            goals[away] += allowed
            conceded[home] += allowed
            conceded[away] += scored
            if european:
                away_goals[away] += allowed
                wins[home] += home_win
                wins[away] += away_win
                away_wins[away] += away_win
            points[home] += 3 * home_win.astype(np.int16) + draw
            points[away] += 3 * away_win.astype(np.int16) + draw
        keys = [rng.random(points.shape)]
        if european:
            keys.extend((-away_wins, -wins, -away_goals))
        keys.extend((-goals, conceded - goals, -points))
        order = np.lexsort(tuple(keys), axis=0)
        stages = []
        if european:
            matrix = np.zeros((count, count, 2))
            for home, away in permutations(range(count), 2):
                matrix[home, away] = rates(ids[home], ids[away])
            champion, stages = knockout(order, matrix, rng)
        else:
            champion = order[0]
    except InsufficientResults:
        return {**response, "status": "results_unavailable"}

    probabilities = np.bincount(champion, minlength=count) / trials
    rank_totals = np.zeros(count, dtype=np.int64)
    for position, teams_at_position in enumerate(order, 1):
        rank_totals += position * np.bincount(teams_at_position, minlength=count)
    rankings = rank_totals / trials
    rows = [{"team": teams[ids[i]], "champion": float(probabilities[i]), "position": float(rankings[i]),
             "points": float(points[i].mean())} for i in range(count)]
    if european:
        home_finalist, away_finalist, *_ = stages[-1][0]
        finalists = (np.bincount(home_finalist, minlength=count) + np.bincount(away_finalist, minlength=count)) / trials
        for i, row in enumerate(rows):
            row["finalist"] = float(finalists[i])
    rows.sort(key=lambda row: (-row["champion"], row["position"]))
    bracket = [
        [{"teams": [teams[ids[a[0]]], teams[ids[b[0]]]], "score": [int(ga[0]), int(gb[0])],
          "winner_id": ids[winner[0]]} for a, b, ga, gb, winner in stage]
        for stage in stages
    ]
    return {**response, "status": "ok", "remaining": len(remaining), "teams": rows, "bracket": bracket,
            "external_elo_teams": len(ratings) if rates and len(ratings) >= 2 else 0,
            "scenario_champion": teams[ids[champion[0]]] if european else None}


@lru_cache(maxsize=24)
def default_forecast(serialized: str, day: int, as_of: datetime, external_elo=()):
    return forecast(serialized, day, as_of, DEFAULT_TRIALS, 173 + day, external_elo)


def forecast_at(snapshot: Snapshot, day: int, now: datetime, trials: int | None = None, *, external_elo=None):
    # Completed results can only come from this snapshot. Reject impossible future kickoffs.
    serialized = snapshot.model_dump_json()
    as_of = min(now, snapshot.fetched_at + timedelta(seconds=1))
    rating_items = tuple(sorted(external_elo.items())) if external_elo and not day else ()
    if trials is None:
        return default_forecast(serialized, day, as_of, rating_items)
    return forecast(serialized, day, as_of, trials, randbits(64), rating_items)
