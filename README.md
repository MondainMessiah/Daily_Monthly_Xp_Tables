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
- The scraper reads `highscore_page.total_pages` from TibiaData and searches every page it reports, rather than stopping at page 30. This finds configured lower-ranked characters such as Zanron The Monk whenever they are present in the available experience highscores. The individual character profile endpoint is not used for XP because it does not expose lifetime experience.
- XP changes larger than the configured `MAX_XP_THRESHOLD` are treated as anomalies. The old baseline is retained so a questionable sample is not silently discarded.
- JSON files are written atomically. Missing files may use defaults, but malformed or empty files stop the run rather than silently resetting history.
- Discord leaderboard embeds include the UK-local update time in their footer.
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
- The API sweep follows the page count reported by TibiaData for the configured world. Characters absent from all returned pages remain unknown; they are never assigned zero XP.
- Do not add a scheduled cron trigger unless you have confirmed that no external scheduler is already dispatching the workflow.
