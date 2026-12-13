#!/usr/bin/env python3
"""
publish_due.py - publish the weekly LinkedIn posts listed in schedule.csv.

Used by .github/workflows/publish-linkedin.yml, but works locally too.
It reuses scripts/linkedin.py (the LinkedIn Posts API client) for the upload
and the post itself.

schedule.csv columns
  week        folder number: 02 -> week02/post.txt and week02/week02-image.jpg
  publish_at  YYYY-MM-DD HH:MM in SCHEDULE_TZ (default Europe/Amsterdam)
  alt         optional alt text for the image
  status      draft | ready | publishing | posted | failed
  post_url    filled in after publishing
  error       filled in when publishing fails

Only rows with status "ready" are ever published. At most one post goes out
per run, oldest first.

Commands
  check            verify LINKEDIN_ACCESS_TOKEN works (posts nothing)
  claim            pick the next due row, mark it "publishing", print its week
  publish WEEK     publish a claimed row, then mark it "posted" or "failed"
  next             show what would go out next (posts nothing)

Double-post guard: a row is marked "publishing" (and that change is pushed)
before anything is sent to LinkedIn. If a run dies mid-way the row stays
"publishing" and no further posts go out until you check your profile and set
the row to "posted" or back to "ready" yourself.

Environment
  LINKEDIN_ACCESS_TOKEN   member access token with w_member_social + openid
  SCHEDULE_TZ             time zone of publish_at (default Europe/Amsterdam)
  TOKEN_EXPIRES_ON        optional YYYY-MM-DD; warns 7 days before expiry
"""

import csv
import datetime as dt
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linkedin  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEDULE = ROOT / "schedule.csv"
FIELDS = ["week", "publish_at", "alt", "status", "post_url", "error"]
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif")


def fail(msg):
    print(f"::error::{msg}")
    sys.exit(1)


def tz():
    return ZoneInfo(os.environ.get("SCHEDULE_TZ") or "Europe/Amsterdam")


def read_rows():
    with SCHEDULE.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_rows(rows):
    tmp = SCHEDULE.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(SCHEDULE)


def week_id(value):
    return f"{int(value):02d}"


def files_for(week):
    folder = ROOT / f"week{week}"
    text = folder / "post.txt"
    if not text.is_file():
        fail(f"week {week}: {text.relative_to(ROOT)} not found")
    image = None
    for ext in IMAGE_EXTS:
        candidate = folder / f"week{week}-image{ext}"
        if candidate.is_file():
            image = candidate
            break
    return text, image


def due_row(rows):
    """Index of the first 'ready' row whose publish_at has passed, or None."""
    now = dt.datetime.now(tz())
    stuck = [r["week"] for r in rows if r["status"].strip().lower() == "publishing"]
    if stuck:
        fail(
            f"week {', '.join(stuck)} is marked 'publishing': an earlier run stopped mid-way. "
            "Check your LinkedIn profile, then set that row to 'posted' (post went out) "
            "or 'ready' (it did not) in schedule.csv."
        )
    for i, row in enumerate(rows):
        if row["status"].strip().lower() != "ready":
            continue
        when = dt.datetime.strptime(row["publish_at"].strip(), "%Y-%m-%d %H:%M").replace(tzinfo=tz())
        if when <= now:
            return i
    return None


def token():
    access = os.environ.get("LINKEDIN_ACCESS_TOKEN", "").strip()
    if not access:
        fail("LINKEDIN_ACCESS_TOKEN is not set. Add it under Settings > Secrets and variables > Actions.")
    tok = {"access_token": access}
    try:
        _, _, me = linkedin.http("GET", linkedin.USERINFO_URL, headers=linkedin.auth_headers(tok, rest=False))
    except linkedin.LinkedInError as e:
        fail(f"LinkedIn rejected the access token: {e}")
    tok["person_urn"] = f"urn:li:person:{me['sub']}"
    return tok


def warn_expiry():
    raw = os.environ.get("TOKEN_EXPIRES_ON", "").strip()
    if not raw:
        return
    try:
        expires = dt.date.fromisoformat(raw)
    except ValueError:
        print(f"::warning::TOKEN_EXPIRES_ON '{raw}' is not a YYYY-MM-DD date.")
        return
    days = (expires - dt.date.today()).days
    if days < 0:
        print(f"::warning::The LinkedIn token expired on {raw}. Run `auth` again and update the secret.")
    elif days <= 7:
        print(f"::warning::The LinkedIn token expires on {raw} ({days} days). "
              "Run `python scripts/linkedin.py auth` and update LINKEDIN_ACCESS_TOKEN.")


def set_output(key, value):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")
    print(f"{key}={value}")


def cmd_check():
    warn_expiry()
    token()
    print("LinkedIn access token is valid.")


def cmd_next():
    rows = read_rows()
    i = due_row(rows)
    if i is None:
        upcoming = [r for r in rows if r["status"].strip().lower() == "ready"]
        nxt = f" Next ready post: week {upcoming[0]['week']} at {upcoming[0]['publish_at']}." if upcoming else ""
        print(f"Nothing due right now.{nxt}")
        return
    week = week_id(rows[i]["week"])
    text, image = files_for(week)
    body = text.read_text(encoding="utf-8").strip()
    print(f"Due: week {week} (publish_at {rows[i]['publish_at']})")
    print(f"Text: {text.relative_to(ROOT)} ({len(body)} characters)")
    print(f"Image: {image.relative_to(ROOT) if image else 'none'}")
    if len(body) > linkedin.MAX_COMMENTARY:
        fail(f"week {week}: post is {len(body)} characters; LinkedIn's limit is {linkedin.MAX_COMMENTARY}.")


def cmd_claim():
    rows = read_rows()
    i = due_row(rows)
    if i is None:
        print("Nothing due right now.")
        set_output("week", "")
        return
    week = week_id(rows[i]["week"])
    files_for(week)  # fail before claiming if files are missing
    rows[i]["status"] = "publishing"
    rows[i]["error"] = ""
    write_rows(rows)
    set_output("week", week)


def cmd_publish(week):
    week = week_id(week)
    rows = read_rows()
    matches = [r for r in rows if week_id(r["week"]) == week]
    if not matches or matches[0]["status"].strip().lower() != "publishing":
        fail(f"week {week} is not claimed (status must be 'publishing').")
    row = matches[0]
    text, image = files_for(week)
    warn_expiry()
    tok = token()
    try:
        result = linkedin.publish(
            tok,
            text.read_text(encoding="utf-8"),
            image=str(image) if image else None,
            alt_text=(row.get("alt") or "").strip() or None,
        )
    except linkedin.LinkedInError as e:
        row["status"] = "failed"
        row["error"] = str(e)
        write_rows(rows)
        fail(f"week {week} was not published: {e}")
    row["status"] = "posted"
    row["post_url"] = result.get("url") or ""
    row["error"] = ""
    write_rows(rows)
    print(f"Published week {week}: {row['post_url']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"Published week {week}: {row['post_url']}\n")


def main():
    args = sys.argv[1:]
    if args == ["check"]:
        cmd_check()
    elif args == ["next"]:
        cmd_next()
    elif args == ["claim"]:
        cmd_claim()
    elif len(args) == 2 and args[0] == "publish":
        cmd_publish(args[1])
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
