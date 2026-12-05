"""Scrape from this machine and publish the result to the phone app.

One command: fetch what is new, rebuild the snapshot, commit it and push.
GitHub Pages redeploys on the push, so the app has the new results about a
minute later.

    uv run python publish.py            # fetch results and publish
    uv run python publish.py --squads   # also refresh squads (slower)
    uv run python publish.py --dry-run  # fetch and report, commit nothing

Unattended from cron, every line is stamped so a log reads as a history, and
a run that finds nothing says so rather than going silent — a quiet log and a
broken one should not look alike. Exit status is 0 only when the run did what
it set out to do, so cron can mail a failure.

Why from here rather than from GitHub: since 18 October 2026 Cloudflare has
challenged the scheduled runs, which come from datacenter IPs. A home
connection is a different profile. If this is challenged here too, it will
say so plainly rather than reporting success and publishing nothing.
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

from cache import CACHE_FILE, load_matches, merge_matches, save_matches
from models import Match
from scraper import CURRENT_SEASON, SeasonUnreachable, scrape_all_divisions
from webapp.export import export

PUBLISHED = ["data", "webapp/static/ratings.json"]

# Where the app is actually served from, which is the only place worth
# checking. A push can succeed and leave the phone showing last week.
LIVE_PAYLOAD = "https://pippo49.github.io/player_ratings/ratings.json"
REPO = "pippo49/player_ratings"
RUNS_API = f"https://api.github.com/repos/{REPO}/actions/runs"
ACTIONS_PAGE = f"https://github.com/{REPO}/actions"


def _api(url: str):
    """Read the public Actions API, or None if it cannot be reached.

    The repository is public, so this needs no token. It is advisory: every
    failure here is swallowed, because the live payload is the authority and
    this only shortens the wait.
    """
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "player-ratings-publish",
                          "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _build_failed(sha: str) -> str | None:
    """Why the page build failed for this commit, or None if it has not.

    Returns a short description naming the step, since "deploy-pages failed"
    and "the scrape job failed" want different responses from whoever reads
    the log.
    """
    runs = _api(f"{RUNS_API}?head_sha={sha}&per_page=10")
    if not runs:
        return None
    dead = [r for r in runs.get("workflow_runs", [])
            if r.get("status") == "completed" and r.get("conclusion") == "failure"]
    if not dead:
        return None
    run = dead[0]
    jobs = _api(run.get("jobs_url", ""))
    for job in (jobs or {}).get("jobs", []):
        if job.get("conclusion") != "failure":
            continue
        for step in job.get("steps", []):
            if step.get("conclusion") == "failure":
                return f"{job.get('name')} failed at step {step.get('number')}, {step.get('name')}"
        return f"the {job.get('name')} job failed"
    return f"run {run.get('run_number')} failed"


def confirm_live(timeout: int = 240) -> bool:
    """Wait until the published app serves the payload we just pushed.

    Pushing is not publishing. GitHub builds the page afterwards, and that
    step fails on its own occasionally -- once, the upload reported success
    and the deploy that followed could not find what it had just uploaded.
    Nothing on the git side shows it: the tree is clean, the refs agree, the
    payload is written, and the app quietly serves the previous version.

    So this checks the thing that matters rather than a step on the way to
    it, by comparing the timestamp inside the live file with the local one.
    """
    try:
        want = json.loads(
            Path("webapp/static/ratings.json").read_text())["generated_at"]
    except (OSError, ValueError, KeyError):
        return True                      # nothing to compare; not a failure

    # Watching the build as well as the payload. On its own, polling the
    # payload cannot tell "still building" from "the build died four minutes
    # ago", so a failed deploy used to cost the whole timeout in silence.
    sha = git("rev-parse", "HEAD", check=False)

    stamp("Waiting for the app to serve it…")
    start = time.time()
    deadline = start + timeout
    seen, told = None, 0.0
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(LIVE_PAYLOAD, timeout=20) as r:
                seen = json.loads(r.read())["generated_at"]
            if seen == want:
                stamp(f"The app is serving the new ratings "
                      f"({time.time() - start:.0f}s).")
                return True
        except (urllib.error.URLError, ValueError, KeyError, OSError):
            pass                         # still building, or offline

        if sha:
            why = _build_failed(sha)
            if why:
                stamp(f"The page build failed: {why}")
                print("  The push itself worked -- the results are committed and\n"
                      "  pushed. It is the GitHub Pages deploy that died, which it\n"
                      "  does by itself now and then.\n"
                      "\n"
                      "  Do NOT re-run the failed job. That runs the upload step\n"
                      "  a second time, leaving two artifacts named github-pages,\n"
                      "  and deploy-pages refuses to choose between them:\n"
                      "    Multiple artifacts named \"github-pages\" were\n"
                      "    unexpectedly found for this workflow run.\n"
                      "  One flaky deploy then becomes a reliably broken one.\n"
                      "\n"
                      "  Just run this again. It rewrites the snapshot, so the\n"
                      "  commit touches webapp/static and starts a fresh run with\n"
                      "  one artifact. A workflow_dispatch will not do instead:\n"
                      "  it runs the scrape, Cloudflare blocks that, and the\n"
                      "  deploy is gated on the scrape not failing.\n"
                      f"    {ACTIONS_PAGE}")
                return False

        waited = time.time() - start
        if waited - told >= 30:
            told = waited
            stamp(f"  still building… {waited:.0f}s")
        time.sleep(10)

    stamp("The push worked but the app is still serving the old ratings.")
    print(f"  live says {seen or 'unreadable'}, this run wrote {want}")
    print(f"  Gave up after {timeout}s. The build had not failed outright, so\n"
          f"  it may yet arrive. Check the run:\n    {ACTIONS_PAGE}")
    return False


def git(*args: str, check: bool = True) -> str:
    """Run a git command and return its output."""
    done = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    )
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{done.stderr.strip()}")
    return done.stdout.strip()


def describe(matches: list[Match]) -> list[str]:
    """New results, newest first, as one line each."""
    rows = sorted(matches, key=lambda m: (m.date or date.min), reverse=True)
    return [
        f"  {m.date}  D{m.division}  {m.home.name} "
        f"{m.home.total_score}-{m.away.total_score} {m.away.name}"
        for m in rows
    ]


def stamp(message: str = "") -> None:
    """Print with a timestamp, so an unattended log is readable later."""
    when = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for line in (message or "").split("\n"):
        print(f"{when}  {line}" if line else "")
    sys.stdout.flush()


def commit_and_push(message: str, added: int) -> int:
    """Commit the snapshot and push it, which is what redeploys the app."""
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != "master":
        print(f"\nOn branch {branch}, not master — publishing from here would "
              "not deploy.\nSwitch to master and run again.")
        return 1

    stamp("Publishing…")
    # Someone else's run may have committed in the meantime; rebase rather
    # than merge so the history stays a straight line of scrapes.
    git("pull", "--rebase", "--autostash", "origin", "master")
    git("add", *PUBLISHED)
    if not git("status", "--porcelain", "--", *PUBLISHED):
        stamp("Nothing to commit after all — already published.")
        return 0
    git("commit", "-m", message, "--", *PUBLISHED)
    git("push", "origin", "master")

    stamp(f"Done. {added} result(s) pushed.")
    return 0 if confirm_live() else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--squads", action="store_true",
                    help="also refresh team squads — slower, every team page")
    ap.add_argument("--dry-run", action="store_true",
                    help="fetch and report, but do not commit or push")
    args = ap.parse_args()

    cached = load_matches() or []
    known = {(m.season, m.match_id) for m in cached if m.match_id}

    stamp("Fetching results from the league…")
    try:
        scraped = scrape_all_divisions(verbose=True, known=known)
    except SeasonUnreachable as e:
        # The whole point of running from here. Say which wall we hit.
        stamp(f"The league site would not answer.\n{e}")
        if "403" in str(e):
            print("A 403 from here as well means the challenge is not about\n"
                  "where the request comes from. Nothing was changed.")
        return 1

    matches, added, upgraded = merge_matches(cached, scraped)
    if not (added or upgraded):
        stamp("Nothing new — the app is already up to date.")
        return 0

    new_ones = matches[len(cached):]
    stamp(f"{added} new result(s)"
          + (f", {upgraded} line-up(s) filled in:" if upgraded else ":"))
    stamp("\n".join(describe(new_ones)))

    save_matches(matches)
    if args.squads:
        # fetch_squads reads its season from argv, so hand it one.
        import fetch_squads
        print("\nRefreshing squads…")
        argv, sys.argv = sys.argv, ["fetch_squads.py", CURRENT_SEASON]
        try:
            fetch_squads.main()
        finally:
            sys.argv = argv
    export()

    if args.dry_run:
        print("\n--dry-run: nothing committed. "
              f"{CACHE_FILE} and the snapshot were written.")
        return 0

    return commit_and_push(f"Add {added} new result(s) from a local scrape", added)


if __name__ == "__main__":
    sys.exit(main())
