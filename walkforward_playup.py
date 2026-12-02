"""Give a result more weight when the player is playing above their division.

    uv run python walkforward_playup.py

Unlike the targeted correction, this keys on the circumstance rather than on
the outcome. Whether a player was borrowed upward is known before a ball is
struck, so weighting those nights more cannot select for luck -- which is
what killed walkforward_targeted.py.

The worry runs the other way. Call-ups underperform their rating by about
0.146 of a rubber, so a heavier step on those nights amplifies the losses
too, and on average it would push borrowed players down rather than up. This
measures which wins.
"""
import random, statistics as st
from collections import defaultdict, Counter
from datetime import date as _d
import elo
from cache import load_matches
from models import real_singles
from player_identity import identity

SEASONS = ["2025-26", "2026-27"]
BOOTSTRAPS = 4000


def _start_of(season, matches, carried):
    seeded = elo._seed_ratings(matches, season, None)
    out = {}
    for pid, pr in seeded.items():
        k = identity(pr.name)
        if k not in out: out[k] = pr.rating
    out.update(carried)
    return out


def _home_divisions():
    """Where each player belongs, per season: registered if known, else the
    division they turned out in most. A lower number is a higher standard."""
    matches = load_matches() or []
    home = {}
    for season in SEASONS:
        reg = elo.load_registered_divisions(season)
        counts = defaultdict(Counter)
        for m in matches:
            if m.season != season: continue
            for side in (m.home, m.away):
                for p in side.players:
                    counts[identity(p.name)][m.division] += 1
        for k, c in counts.items():
            home[(season, k)] = c.most_common(1)[0][0]
        for name, dv in reg.items():
            k = identity(name)
            if (season, k) in home:
                home[(season, k)] = dv
    return home


HOME = _home_divisions()


def walk(rule):
    """rule(step, tiers_up) -> step. tiers_up is 0 when at home or below."""
    matches = load_matches() or []
    rating, career, errors, tainted = {}, {}, [], []
    ever = set()

    for season in SEASONS:
        now = sorted((m for m in matches if m.season == season),
                     key=lambda m: m.date or _d.min)
        rating = _start_of(season, now, rating)
        for m in now:
            hp, ap = m.home.players, m.away.players
            ids = {p.player_id: identity(p.name) for p in hp + ap}
            if not all(v in rating for v in ids.values()):
                continue
            singles = real_singles(m)

            for side, others in ((hp, ap), (ap, hp)):
                for p in side:
                    me = ids[p.player_id]
                    won, played = singles[p.player_id]
                    if not played: continue
                    share = won / len(others)
                    for o in others:
                        gap = rating[me] - rating[ids[o.player_id]]
                        errors.append(
                            (1/(1 + 10**(-gap/elo.PREDICTION_SCALE)) - share)**2)
                        tainted.append(me in ever or ids[o.player_id] in ever)

            mv, ups = {}, {}
            for side, others in ((hp, ap), (ap, hp)):
                for p in side:
                    me = ids[p.player_id]
                    won, played = singles[p.player_id]
                    if not played: continue
                    e = sum(1/(1 + 10**((rating[ids[o.player_id]] - rating[me])
                                        / elo.SCALE)) for o in others)
                    belongs = HOME.get((season, me))
                    up = max(0, belongs - m.division) if belongs is not None else 0
                    ups[me] = up
                    mv[me] = rule(elo.step_for(career.get(me, 0)), up) * (
                        won/played - e/len(others))
            for me, delta in mv.items():
                rating[me] += delta
                career[me] = career.get(me, 0) + 1
                if ups.get(me, 0) > 0: ever.add(me)
    return errors, tainted, len(ever)


random.seed(20261202)
plain = lambda step, up: step
base, taint, n_up = walk(plain)
print(f"both seasons, {len(base)} pairings, "
      f"{n_up} players who ever played above their division")
print(f"{sum(taint)} pairings involve one of them\n")
print(f"  {'rule for a night played up':34} {'Brier':>8} {'vs engine':>11}   95% band")
print(f"  {'the engine as it stands':34} {st.mean(base):8.4f}")

rules = [
    ("step x 1.5", lambda s, u: s * (1.5 if u else 1.0)),
    ("step x 2", lambda s, u: s * (2.0 if u else 1.0)),
    ("step x 1.5 per tier climbed", lambda s, u: s * (1.5 ** u)),
    ("the debut step, 160", lambda s, u: 160.0 if u else s),
    ("at least 80", lambda s, u: max(s, 80.0) if u else s),
    ("halved instead", lambda s, u: s * (0.5 if u else 1.0)),
]
for label, rule in rules:
    e, t, _ = walk(rule)
    if len(e) != len(base):
        print(f"  {label:34}  counts differ"); continue
    paired = [a - b for a, b in zip(e, base)]
    boot = sorted(st.mean(random.choices(paired, k=len(paired)))
                  for _ in range(BOOTSTRAPS))
    lo, hi = boot[int(.025*BOOTSTRAPS)], boot[int(.975*BOOTSTRAPS)]
    tag = "better" if hi < 0 else "worse" if lo > 0 else "crosses zero"
    print(f"  {label:34} {st.mean(e):8.4f} {st.mean(paired):+11.5f}   "
          f"{lo:+.5f} to {hi:+.5f}  {tag}")
    sub = [(a, b) for a, b, f in zip(e, base, t) if f]
    if sub:
        sp = [a - b for a, b in sub]
        sb = sorted(st.mean(random.choices(sp, k=len(sp))) for _ in range(BOOTSTRAPS))
        slo, shi = sb[int(.025*BOOTSTRAPS)], sb[int(.975*BOOTSTRAPS)]
        stag = "better" if shi < 0 else "worse" if slo > 0 else "crosses zero"
        print(f"  {'   ^ those players only':34} {st.mean(a for a, _ in sub):8.4f}"
              f" {st.mean(sp):+11.5f}   {slo:+.5f} to {shi:+.5f}  {stag}")
