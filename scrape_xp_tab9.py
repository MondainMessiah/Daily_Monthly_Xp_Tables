import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# --- CONFIGURATION ---
BASE_DIR = Path(__file__).resolve().parent
CHAR_FILE = BASE_DIR / "characters.txt"
LOG_PATH = BASE_DIR / "xp_log.json"
STATE_PATH = BASE_DIR / "post_state.json"
STREAKS_PATH = BASE_DIR / "streaks.json"
PB_PATH = BASE_DIR / "personal_bests.json"
TOTALS_PATH = BASE_DIR / "totals.json"
TIMEZONE = "Europe/London"
MAX_XP_THRESHOLD = 200_000_000
WORLD_NAME = "Celesta"
API_TIMEOUT = (5, 20)


def make_session():
    """Retry safe GET requests on transient API failures and rate limits."""
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        status=5,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.mount("http://", HTTPAdapter(max_retries=retry))
    return session


def get_dates(now=None):
    now = now or datetime.now(ZoneInfo(TIMEZONE))
    target_date = now - timedelta(days=1)
    return {
        "yesterday_iso": target_date.strftime("%Y-%m-%d"),
        "yesterday_display": target_date.strftime("%d-%m-%y"),
        "month_filter": target_date.strftime("%Y-%m"),
        "is_monday": now.weekday() == 0,
        "is_first": now.day == 1,
        "month_name": target_date.strftime("%B"),
    }


def load_json(path, fallback=None):
    """Missing files may use defaults; malformed files must never be silently reset."""
    path = Path(path)
    if not path.exists():
        return fallback.copy() if isinstance(fallback, dict) else (fallback or {})
    try:
        with path.open("r", encoding="utf-8") as handle:
            content = handle.read().strip()
        if not content:
            raise ValueError("file is empty")
        return json.loads(content)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"Cannot safely read {path}: {exc}") from exc


def save_json(path, data):
    """Write atomically so an interrupted run cannot leave truncated JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def parse_xp_value(value):
    """Parse a signed XP value from the historical log format."""
    text = str(value).strip().replace(",", "").replace("+", "")
    return int(text)


def fetch_via_tibiadata_highscores(target_names, session=None):
    found_chars = {}
    cached_highscores = {}
    session = session or make_session()
    world_slug = WORLD_NAME.lower()

    # The character profile endpoint exposes level, not lifetime XP. Exact XP
    # must come from the experience highscores, so follow the API's own page
    # count instead of assuming the leaderboard ends at page 30.
    first_url = f"https://api.tibiadata.com/v5/highscores/{world_slug}/experience/all/1"
    first_response = session.get(first_url, timeout=API_TIMEOUT)
    first_response.raise_for_status()
    first_payload = first_response.json()
    try:
        total_pages = int(first_payload["highscores"]["highscore_page"]["total_pages"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("Highscore response is missing a valid total_pages value") from exc
    if total_pages < 1 or total_pages > 1000:
        raise RuntimeError(f"Invalid highscore page count: {total_pages}")

    print(f"Sweeping TibiaData experience highscores (1-{total_pages})...")
    for page in range(1, total_pages + 1):
        if page == 1:
            payload = first_payload
        else:
            url = f"https://api.tibiadata.com/v5/highscores/{world_slug}/experience/all/{page}"
            response = session.get(url, timeout=API_TIMEOUT)
            response.raise_for_status()
            payload = response.json()

        try:
            entries = payload["highscores"]["highscore_list"]
        except (KeyError, TypeError) as exc:
            raise RuntimeError(f"Unexpected highscore response on page {page}") from exc
        if not isinstance(entries, list):
            raise RuntimeError(f"Invalid highscore list on page {page}")
        for entry in entries:
            try:
                name = entry["name"]
                xp = int(entry["value"])
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError(f"Invalid highscore entry on page {page}: {entry!r}") from exc
            cached_highscores[name.casefold()] = xp

    for name in target_names:
        value = cached_highscores.get(name.casefold())
        if value is None:
            print(f"UNKNOWN: {name} was not present in the {total_pages} available highscore pages.")
            continue
        print(f"OK (highscores): {name}: {value:,} XP")
        found_chars[name] = value
    return found_chars


def update_personal_best(name, current_gain):
    pb_data = load_json(PB_PATH, {})
    current_gain = int(current_gain)
    if current_gain <= 0:
        return False
    old_pb = int(pb_data.get(name, 0))
    if current_gain > old_pb:
        pb_data[name] = current_gain
        save_json(PB_PATH, pb_data)
        return True
    return False


def update_period_streak(category, winner_name, base_state=None):
    """Calculate a streak update; caller persists it only after Discord accepts the post."""
    all_streaks = base_state.copy() if base_state is not None else load_json(
        STREAKS_PATH,
        {"daily": {}, "weekly": {}, "monthly": {}, "reigning_king": ""},
    )
    data = all_streaks.get(category, {})
    last_winner = data.get("last_winner", "")
    last_count = int(data.get("count", 0))
    reigning_king = all_streaks.get("reigning_king", "")
    broken_msg = ""
    king_msg = ""

    if last_winner.strip().casefold() != winner_name.strip().casefold():
        if last_count >= 2 and category == "daily":
            broken_msg = (
                f"\n💔 **{last_winner}**'s streak of **{last_count}** "
                f"was broken by **{winner_name}**!"
            )
        new_count = 1
    else:
        new_count = last_count + 1

    if category == "daily" and new_count >= 3:
        if winner_name.strip().casefold() != reigning_king.strip().casefold():
            king_msg = (
                "\n👑 **A NEW KING HAS BEEN CROWNED!** 👑\n"
                f"**{winner_name}** has usurped the throne with a 3-day streak!"
            )
            all_streaks["reigning_king"] = winner_name
        else:
            king_msg = (
                "\n👑 **THE KING EXTENDS HIS REIGN!** 👑\n"
                f"**{winner_name}** is on a **{new_count} day** streak!"
            )

    all_streaks[category] = {"last_winner": winner_name, "count": new_count}
    return all_streaks, new_count, broken_msg, king_msg, all_streaks.get("reigning_king", "")


def make_bar(val, max_val):
    if max_val <= 0:
        return "⬛" * 10
    filled = max(0, min(10, round((val / max_val) * 10)))
    return "🟩" * filled + "⬛" * (10 - filled)


def send_discord_post(title, subtitle, ranking, color, dates, streak_cat=None, pb_list=None, streak_state=None):
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is not configured; refusing to mark a post as sent.")
    if not ranking:
        return False

    pb_list = pb_list or []
    max_xp = ranking[0][1] if ranking[0][1] > 0 else 1
    current_total = sum(item[1] for item in ranking)
    top_winner = ranking[0][0] if ranking[0][1] > 0 else ""

    broken_msg = king_msg = current_king = streak_holder = ""
    streak_count = 0
    streak_update = None
    if streak_cat and top_winner:
        (
            streak_update,
            streak_count,
            broken_msg,
            king_msg,
            current_king,
        ) = update_period_streak(streak_cat, top_winner, base_state=streak_state)
        streak_holder = top_winner
    else:
        current_king = load_json(STREAKS_PATH, {}).get("reigning_king", "")

    full_desc = subtitle + broken_msg + king_msg
    fields = []
    medals = ["🥇", "🥈", "🥉"]
    gainers = [item for item in ranking if item[1] > 0]
    zeroers = [item for item in ranking if item[1] <= 0]

    for i, (name, xp) in enumerate(gainers[:3]):
        pb_star = " ⭐️" if name in pb_list else ""
        tags = ""
        if name.strip().casefold() == current_king.strip().casefold():
            tags += " 👑"
        if streak_cat and name.strip().casefold() == streak_holder.strip().casefold() and streak_count >= 2:
            tags += f" 🔥 {streak_count}"
        pct = int((xp / max_xp) * 100) if max_xp > 0 else 0
        fields.append({
            "name": f"{medals[i]} {name}{tags}{pb_star}",
            "value": f"`{xp:+,} XP`\n{make_bar(xp, max_xp)} `{pct}%`",
            "inline": False,
        })

    others = [
        f"**{name}** (`{xp:+,} XP`){' ⭐️' if name in pb_list else ''}"
        for name, xp in gainers[3:]
    ]
    others.extend(f"**{name}** (`0 XP`) 💤" for name, _ in zeroers)
    if others:
        fields.append({"name": "--- Other Characters ---", "value": "\n".join(others), "inline": False})

    legend = "⭐️=PB | 🔥=Streak"
    if streak_cat == "daily":
        legend += " | 👑=King"
    embed = {
        "title": f"🏆 {title} 🏆",
        "description": full_desc,
        "fields": fields,
        "color": color,
        "footer": {
            "text": (
                f"Team Total: {current_total:,} XP\n{legend}\n"
                f"Updated: {datetime.now(ZoneInfo(TIMEZONE)).strftime('%d %b %Y, %H:%M')} UK"
            )
        },
    }

    # Do not retry POST automatically: a timeout can be ambiguous and retries can duplicate posts.
    response = requests.post(webhook, json={"embeds": [embed]}, timeout=API_TIMEOUT)
    response.raise_for_status()
    if streak_update is not None:
        save_json(STREAKS_PATH, streak_update)
    print(f"Discord accepted: {title} (HTTP {response.status_code})")
    return True


def get_available_characters(chars, current_totals):
    """Keep only characters present in the latest successful highscore sweep."""
    return [name for name in chars if name in current_totals]


def get_summed_xp(logs, chars, days=None, month_prefix=None, now=None):
    rankings = []
    today = now or datetime.now(ZoneInfo(TIMEZONE))
    target_dates = (
        [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, (days or 7) + 1)]
        if not month_prefix else []
    )
    for name in chars:
        char_history = logs.get(name, {})
        total = 0
        if month_prefix:
            values = (v for date, v in char_history.items() if date.startswith(month_prefix))
        else:
            values = (char_history.get(date) for date in target_dates)
        for value in values:
            if value is not None:
                total += parse_xp_value(value)
        rankings.append((name, total))
    return sorted(rankings, key=lambda item: item[1], reverse=True)


def main():
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    if not webhook:
        raise RuntimeError("Missing DISCORD_WEBHOOK_URL secret; no tracker state was changed.")

    dates = get_dates()
    logs = load_json(LOG_PATH, {})
    state = load_json(STATE_PATH, {})
    state_totals = load_json(TOTALS_PATH, {})
    if not CHAR_FILE.exists():
        raise RuntimeError(f"Character list not found: {CHAR_FILE}")
    with CHAR_FILE.open("r", encoding="utf-8") as handle:
        chars = [line.strip() for line in handle if line.strip()]
    if not chars:
        raise RuntimeError("characters.txt is empty; refusing to update tracker state.")

    # Fetch must complete successfully before any persistent state is changed.
    current_totals = fetch_via_tibiadata_highscores(chars)
    if not current_totals:
        raise RuntimeError("No configured characters were found in the API response.")

    # Existing baselines identify established leaderboard members. Do not record
    # a partial scrape or post a partial leaderboard if the API temporarily omits
    # any of them. New characters without a baseline (e.g. Zanron) do not block.
    current_names = {found.casefold() for found in current_totals}
    missing_tracked = [name for name in state_totals if name.casefold() not in current_names]
    if missing_tracked:
        missing_list = ", ".join(missing_tracked)
        raise RuntimeError(
            "Incomplete highscore response; missing established characters: "
            f"{missing_list}. No tracker state was changed. Retry after TibiaData updates."
        )

    current_scrapes = {}
    new_state_totals = state_totals.copy()
    daily_pb_achievers = []
    yesterday = dates["yesterday_iso"]

    for name in chars:
        current_xp = current_totals.get(name)
        if current_xp is None:
            # Missing is unknown, not zero or inactivity. Preserve baseline and omit from rankings.
            print(f"Skipping {name}: current XP is unknown; baseline and streak status are unchanged.")
            continue

        old_total = state_totals.get(name)
        if old_total is None:
            print(f"Setting initial baseline for {name}; no gain will be inferred.")
            new_state_totals[name] = current_xp
            current_scrapes[name] = 0
            continue

        gain = current_xp - int(old_total)
        if abs(gain) > MAX_XP_THRESHOLD:
            print(
                f"ANOMALY: {name} changed by {gain:+,} XP; "
                "retaining previous baseline and excluding this sample."
            )
            continue

        new_state_totals[name] = current_xp
        current_scrapes[name] = gain

    # Accumulate multiple valid scrapes for the same reporting day instead of overwriting gains.
    for name, gain in current_scrapes.items():
        history = logs.setdefault(name, {})
        previous = parse_xp_value(history.get(yesterday, 0))
        daily_total = previous + gain
        history[yesterday] = f"{daily_total:+,}"
        if daily_total > 0 and update_personal_best(name, daily_total):
            daily_pb_achievers.append(name)

    save_json(TOTALS_PATH, new_state_totals)
    save_json(LOG_PATH, logs)

    # Build the day's ranking from cumulative logged gains; unknown characters are not inserted.
    daily_ranks = [
        (name, parse_xp_value(logs.get(name, {}).get(yesterday, 0)))
        for name in current_scrapes
    ]
    daily_ranks.sort(key=lambda item: item[1], reverse=True)
    top_daily_winner = daily_ranks[0][0] if daily_ranks and daily_ranks[0][1] > 0 else ""

    all_streaks = load_json(
        STREAKS_PATH,
        {"daily": {}, "weekly": {}, "monthly": {}, "reigning_king": ""},
    )
    reigning_king = all_streaks.get("reigning_king", "")
    king_died_msg = ""
    king_status_known = reigning_king in current_scrapes if reigning_king else True

    if reigning_king and king_status_known:
        # Use the cumulative logged gain so a retry after a failed Discord post\n        # does not mistake an already-recorded gain for inactivity.\n        king_xp = dict(daily_ranks).get(reigning_king, 0)
        if king_xp <= 0:
            if king_xp < 0:
                king_died_msg = (
                    f"\n\n💀 **THE KING HAS DIED IN BATTLE!** 💀\n"
                    f"**{reigning_king}** lost `{king_xp:+,} XP` and was stripped of the crown!"
                )
            else:
                king_died_msg = (
                    f"\n\n👑❌ **THE KING WAS INACTIVE!** 👑❌\n"
                    f"**{reigning_king}** gained `0 XP` and forfeited the crown!"
                )
            if all_streaks.get("daily", {}).get("last_winner", "").strip().casefold() == reigning_king.strip().casefold():
                all_streaks["daily"] = {"last_winner": "", "count": 0}
            all_streaks["reigning_king"] = ""
            reigning_king = ""

    if not reigning_king and top_daily_winner and king_status_known:
        all_streaks["reigning_king"] = top_daily_winner
        if king_died_msg:
            king_died_msg += f"\n👑 **{top_daily_winner}** has instantly seized the vacant throne as the new King!"
        else:
            king_died_msg = f"\n👑 **{top_daily_winner}** has claimed the vacant throne!"

    available_chars = get_available_characters(chars, current_totals)

    if dates["is_monday"] and state.get("last_weekly") != yesterday:
        ranking = get_summed_xp(logs, available_chars, days=7)
        if ranking and send_discord_post("Weekly XP Totals", "🗓️ Period: **Last 7 Days**", ranking, 0x3498DB, dates, "weekly"):
            state["last_weekly"] = yesterday
            save_json(STATE_PATH, state)

    if dates["is_first"] and state.get("last_monthly") != yesterday:
        ranking = get_summed_xp(logs, available_chars, month_prefix=dates["month_filter"])
        if ranking and send_discord_post(
            "Monthly XP Totals",
            f"🗓️ Month: **{dates['month_name']}**",
            ranking,
            0xF1C40F,
            dates,
            "monthly",
        ):
            state["last_monthly"] = yesterday
            save_json(STATE_PATH, state)

    if daily_ranks and state.get("last_daily") != yesterday:
        subtitle = f"🗓️ Date: **{dates['yesterday_display']}**"
        if king_died_msg:
            subtitle += king_died_msg
        if send_discord_post(
            "Daily Champion", subtitle, daily_ranks, 0x2ECC71, dates, "daily",
            pb_list=daily_pb_achievers,
            streak_state=all_streaks if king_status_known else None,
        ):
            state["last_daily"] = yesterday
            save_json(STATE_PATH, state)


if __name__ == "__main__":
    main()
