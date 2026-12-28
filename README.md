# Tibia XP Tracker

A GitHub Actions-based Tibia XP tracker for the Celesta world. It collects configured characters' experience totals from TibiaData, records daily gains, calculates period rankings and personal bests, and posts leaderboard embeds to Discord.

## Setup

1. Add one character name per line to `characters.txt`.
2. Add a repository Actions secret named `DISCORD_WEBHOOK_URL` containing the Discord channel webhook URL.
3. Ensure GitHub Actions is enabled for the repository.
4. The workflow supports manual runs through **Actions → Tibia XP Tracker → Run workflow** and external `repository_dispatch` events of type `run-xp-scraper`.

The workflow intentionally does not add a cron schedule. If an external scheduler already sends the repository dispatch, adding a cron could create duplicate daily runs.

## State files

- `totals.json`: last accepted lifetime XP baseline for each character.
- `xp_log.json`: recorded daily XP gains used for daily, weekly and monthly rankings.
- `post_state.json`: dates for which leaderboard posts were successfully delivered.
- `streaks.json`: daily, weekly and monthly streaks plus reigning king.
- `personal_bests.json`: highest recorded daily gain for each character.

Keep these files in version control. Back them up before manually editing or resetting tracker history.

## Reliability behavior

- TibiaData GET requests use timeouts and retry transient HTTP failures, including rate limits.
- The tracker uses TibiaData API v5. If a highscore page fails or the response is malformed, the run stops before updating tracker state.
- Configured characters outside the top 30 highscore pages are resolved through the individual character endpoint. This includes lower-level characters such as Zanron The Monk, without lowering the leaderboard cutoff for everyone else. If an individual lookup fails or returns an unexpected character, the run fails safely rather than treating the character as zero XP.
- XP changes larger than the configured `MAX_XP_THRESHOLD` are treated as anomalies. The old baseline is retained so a questionable sample is not silently discarded.
- JSON files are written atomically. Missing files may use defaults, but malformed or empty files stop the run rather than silently resetting history.
- Discord delivery is checked. A missing webhook or unsuccessful HTTP response fails the run; the corresponding post date is not marked complete. POST requests are not automatically retried because a timeout can occur after Discord has accepted a message, and retrying could create duplicates.
- Workflow runs are serialized to avoid concurrent state-file updates. The workflow explicitly grants the `contents: write` permission needed to commit state.

## Tests

Run locally with Python 3.10 or newer:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## Operational notes

- Review the first run on the upgrade branch carefully before merging.
- The API sweep currently examines pages 1–30 for the configured world. Configured characters outside those pages are individually resolved through the character endpoint.
- Do not add a scheduled cron trigger unless you have confirmed that no external scheduler is already dispatching the workflow.
