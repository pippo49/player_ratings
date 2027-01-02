# Working on this repository

An ELO rating system for the Central London Table Tennis League and a phone
app over it, for Philip Parsons, captain of Apex 4.

| read this | for |
|---|---|
| `WEEKLY.md` | the weekly update — three saved pages, one command |
| `MODEL.md` | the rating model, and what has been tried and rejected |
| `HANDOFF.md` | what is true, and what has already gone wrong |

## The weekly pages

Hand these over as clickable links whenever the update comes up, rather than
as text in a code block:

- <https://www.tabletennis365.com/CentralLondon/Fixtures?leagueName=Winter%202026-27>
- <https://www.tabletennis365.com/CentralLondon/Ranking>
- <https://www.tabletennis365.com/CentralLondon/Ranking?p=2>

Cloudflare challenges scripted requests to the league, from every origin
tried, so the pages are saved by hand in a browser and `import_saved.py`
reads them off disk. It never contacts the league.

## Before changing the model

Everything in `MODEL.md` under "what has been tried" was measured, not
argued, and several appealing ideas are recorded there as dead. Measure a
change the same way before shipping it: walk the seasons forward, score by
Brier, and compare on the same pairings with a paired bootstrap. An
in-sample test will flatter almost anything — that mistake is itself
recorded there.
