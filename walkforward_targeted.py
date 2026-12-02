"""Nudge only the players whose record rejects their rating.

    uv run python walkforward_targeted.py

walkforward_implied.py moved every player a fixed fraction toward what their
record implied, and the best uniform setting was about 0.15. But only a
quarter of the league is in real disagreement with its own rating; nudging
the rest adds noise to figures that were already right.

So target it. A player's record rejects their rating when the singles they
won sit more than about two standard deviations from what the rating
predicted -- (won - expected)^2 / variance above 3.84, the usual one-degree
chi-square cut. Those players, and only those, are moved.
"""
import random, statistics as st
from collections import defaultdict
from datetime import date as _d
import elo
from cache import load_matches
from models import real_singles
from player_identity import identity

SEASONS = ["2025-26", "2026-27"]
MIN_SINGLES, BOOTSTRAPS, CHI2 = 6, 4000, 3.84


def _start_of(season, matches, carried):
    seeded = elo._seed_ratings(matches, season, None)
    out = {}
    for pid, pr in seeded.items():
        k = identity(pr.name)
        if k not in out: out[k] = pr.rating
    out.update(carried)
    return out


def _mle(opps, won):
    lo, hi = -2000.0, 4000.0
    for _ in range(40):
        mid = (lo + hi)/2
        if sum(1/(1 + 10**((o - mid)/elo.PREDICTION_SCALE)) for o in opps) < won:
            lo = mid
        else:
            hi = mid
    return (lo + hi)/2


def walk(blend, targeted):
    matches = load_matches() or []
    rating, career, errors, flagged = {}, {}, [], []
    rec = defaultdict(lambda: {"won": 0, "played": 0, "opps": []})
    cache, moved = {}, set()

    for season in SEASONS:
        now = sorted((m for m in matches if m.season == season),
                     key=lambda m: m.date or _d.min)
        rating = _start_of(season, now, rating)
        for m in now:
            home, away = m.home.players, m.away.players
            ids = {p.player_id: identity(p.name) for p in home + away}
            if not all(v in rating for v in ids.values()):
                continue
            singles = real_singles(m)

            def predictive(k):
                if blend <= 0: return rating[k]
                r = rec[k]
                if r["played"] < MIN_SINGLES or not r["opps"]: return rating[k]
                if targeted:
                    ps = [1/(1 + 10**((o - rating[k])/elo.PREDICTION_SCALE))
                          for o in r["opps"]]
                    mu = sum(ps); var = sum(p*(1-p) for p in ps)
                    scale = r["played"]/len(r["opps"])
                    if var <= 0 or (r["won"] - mu*scale)**2/(var*scale*scale) <= CHI2:
                        return rating[k]
                if k not in cache:
                    cache[k] = _mle(r["opps"],
                                    (r["won"] + 0.5)/(r["played"] + 1)*len(r["opps"]))
                moved.add(k)
                return rating[k] + blend*(cache[k] - rating[k])

            for side, others in ((home, away), (away, home)):
                for p in side:
                    me = ids[p.player_id]
                    won, played = singles[p.player_id]
                    if not played: continue
                    share = won/len(others)
                    before = len(moved)
                    mine = predictive(me)
                    hit = len(moved) > before or me in moved
                    for o in others:
                        them = predictive(ids[o.player_id])
                        gap = mine - them
                        errors.append(
                            (1/(1 + 10**(-gap/elo.PREDICTION_SCALE)) - share)**2)
                        flagged.append(hit or ids[o.player_id] in moved)

            mv = {}
            for side, others in ((home, away), (away, home)):
                for p in side:
                    me = ids[p.player_id]
                    won, played = singles[p.player_id]
                    if not played: continue
                    e = sum(1/(1 + 10**((rating[ids[o.player_id]] - rating[me])
                                        / elo.SCALE)) for o in others)
                    mv[me] = elo.step_for(career.get(me, 0)) * (
                        won/played - e/len(others))
            for me, delta in mv.items():
                rating[me] += delta
                career[me] = career.get(me, 0) + 1
            for side, others in ((home, away), (away, home)):
                for p in side:
                    me = ids[p.player_id]
                    won, played = singles[p.player_id]
                    if not played: continue
                    r = rec[me]
                    r["won"] += won; r["played"] += played
                    r["opps"].extend(rating[ids[o.player_id]] for o in others)
                    cache.pop(me, None)
    return errors, len(moved), flagged


random.seed(20261202)
base, _, _ = walk(0.0, False)
print(f"both seasons, {len(base)} pairings\n")
print(f"  {'variant':28} {'Brier':>8} {'vs engine':>11}   95% band          touched")
print(f"  {'the engine as it stands':28} {st.mean(base):8.4f}")
for label, blend, targeted in (
        ("uniform, 0.15", 0.15, False),
        ("uniform, 0.25", 0.25, False),
        ("only where rejected, 0.25", 0.25, True),
        ("only where rejected, 0.50", 0.50, True),
        ("only where rejected, 0.75", 0.75, True),
        ("only where rejected, 1.00", 1.00, True)):
    e, n, flag = walk(blend, targeted)
    if len(e) != len(base):
        print(f"  {label:28}  counts differ"); continue
    paired = [a - b for a, b in zip(e, base)]
    boot = sorted(st.mean(random.choices(paired, k=len(paired)))
                  for _ in range(BOOTSTRAPS))
    lo, hi = boot[int(.025*BOOTSTRAPS)], boot[int(.975*BOOTSTRAPS)]
    tag = "better" if hi < 0 else "worse" if lo > 0 else "crosses zero"
    print(f"  {label:28} {st.mean(e):8.4f} {st.mean(paired):+11.5f}   "
          f"{lo:+.5f} to {hi:+.5f}  {tag:12} {n:>5}")
    sub = [(a, b) for a, b, f in zip(e, base, flag) if f]
    if sub:
        sp = [a - b for a, b in sub]
        sb = sorted(st.mean(random.choices(sp, k=len(sp))) for _ in range(BOOTSTRAPS))
        slo, shi = sb[int(.025*BOOTSTRAPS)], sb[int(.975*BOOTSTRAPS)]
        stag = "better" if shi < 0 else "worse" if slo > 0 else "crosses zero"
        print(f"  {'   ^ on those players only':28} {st.mean(a for a, _ in sub):8.4f}"
              f" {st.mean(sp):+11.5f}   {slo:+.5f} to {shi:+.5f}  {stag:12}"
              f" {len(sub):>5} pairings")
