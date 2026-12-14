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
  posted_at   filled in after publishing (SCHEDULE_TZ time)
  error       filled in when publishing fails

Only rows with status "ready" are ever published. At most one post goes out
per run, oldest first, and never within MIN_GAP_HOURS of the previous post,
so a backlog (e.g. after an expired token) drains one post a day instead of
flooding the feed.

Commands
  check            verify LINKEDIN_ACCESS_TOKEN works (posts nothing)
  claim            pick the next due row, mark it "publishing", print its week
  publish WEEK     publish a claimed row, then mark it "posted" or "failed"
  next             show what would go out next (posts nothing)
  health           check the token if a post is due within 36 hours
  readme           rewrite the status table in README.md from schedule.csv

Double-post guard: a row is marked "publishing" (and that change is pushed)
before anything is sent to LinkedIn. If a run dies mid-way the row stays
"publishing" and no further posts go out until you check your profile and set
the row to "posted" or back to "ready" yourself.

Environment
  LINKEDIN_ACCESS_TOKEN   member access token with w_member_social + openid
  SCHEDULE_TZ             time zone of publish_at (default Europe/Amsterdam)
  TOKEN_EXPIRES_ON        optional YYYY-MM-DD; warns 7 days before expiry
  MIN_GAP_HOURS           minimum hours between two posts (default 20)
"""

import csv
import datetime as dt
import os
import re
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linkedin  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEDULE = ROOT / "schedule.csv"
README = ROOT / "README.md"
FIELDS = ["week", "publish_at", "alt", "status", "post_url", "posted_at", "error"]
TABLE_START = "<!-- status-table:start -->"
TABLE_END = "<!-- status-table:end -->"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif")


def fail(msg):
    print(f"::error::{msg}")
    sys.exit(1)


def tz():
    return ZoneInfo(os.environ.get("SCHEDULE_TZ") or "Europe/Amsterdam")


def read_rows():
    with SCHEDULE.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        for col in FIELDS:
            row[col] = row.get(col) or ""
    return rows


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
        if parse_local(row["publish_at"]) <= now:
            last = last_posted_at(rows)
            gap = dt.timedelta(hours=float(os.environ.get("MIN_GAP_HOURS") or 20))
            if last and now - last < gap:
                print(f"Week {row['week']} is due, but the last post went out at "
                      f"{last:%Y-%m-%d %H:%M}; waiting until {last + gap:%Y-%m-%d %H:%M} "
                      "so posts are spread out.")
                return None
            return i
    return None


def parse_local(value):
    return dt.datetime.strptime(value.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=tz())


def last_posted_at(rows):
    times = [parse_local(r["posted_at"]) for r in rows
             if r["status"].strip().lower() == "posted" and r["posted_at"].strip()]
    return max(times) if times else None


def with_retries(fn, what, attempts=4):
    """Retry a call that is safe to repeat (it can't create a post)."""
    for n in range(1, attempts + 1):
        try:
            return fn()
        except linkedin.LinkedInError as e:
            msg = str(e)
            transient = ("Network error" in msg or "HTTP 429" in msg
                         or re.search(r"HTTP 5\d\d", msg) is not None)
            if not transient or n == attempts:
                raise
            wait = 10 * 2 ** (n - 1)
            print(f"::warning::{what} failed ({msg}); retrying in {wait}s")
            time.sleep(wait)


def token():
    access = os.environ.get("LINKEDIN_ACCESS_TOKEN", "").strip()
    if not access:
        fail("LINKEDIN_ACCESS_TOKEN is not set. Add it under Settings > Secrets and variables > Actions.")
    tok = {"access_token": access}
    try:
        _, _, me = with_retries(
            lambda: linkedin.http("GET", linkedin.USERINFO_URL, headers=linkedin.auth_headers(tok, rest=False)),
            "Token check")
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
    update_readme(rows)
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
    body = text.read_text(encoding="utf-8").strip()
    try:
        if len(body) > linkedin.MAX_COMMENTARY:
            raise linkedin.LinkedInError(
                f"Post is {len(body)} characters; LinkedIn's limit is {linkedin.MAX_COMMENTARY}.")
        # Uploading the image creates no post, so it is safe to retry.
        image_urn = with_retries(lambda: linkedin.upload_image(tok, str(image)), "Image upload") if image else None
        # Creating the post is sent exactly once: a retry after a timeout
        # could publish it twice.
        post = linkedin.build_post(tok, body, image_urn=image_urn,
                                   alt_text=(row.get("alt") or "").strip() or None)
        _, headers, _ = linkedin.http("POST", f"{linkedin.REST_BASE}/posts",
                                      headers=linkedin.auth_headers(tok), data=post, expect_json=False)
    except linkedin.LinkedInError as e:
        row["status"] = "failed"
        row["error"] = str(e)
        write_rows(rows)
        update_readme(rows)
        fail(f"week {week} was not published: {e}")
    urn = headers.get("x-restli-id") or headers.get("x-linkedin-id")
    row["status"] = "posted"
    row["post_url"] = f"https://www.linkedin.com/feed/update/{urn}/" if urn else ""
    row["posted_at"] = dt.datetime.now(tz()).strftime("%Y-%m-%d %H:%M")
    row["error"] = ""
    write_rows(rows)
    update_readme(rows)
    print(f"Published week {week}: {row['post_url']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"Published week {week}: {row['post_url']}\n")


def cmd_health():
    """Daily: if a post is due soon, make sure the token still works."""
    warn_expiry()
    rows = read_rows()
    soon = dt.datetime.now(tz()) + dt.timedelta(hours=36)
    upcoming = [r for r in rows if r["status"].strip().lower() == "ready" and parse_local(r["publish_at"]) <= soon]
    if not upcoming:
        print("No post due in the next 36 hours.")
        return
    for r in upcoming:
        files_for(week_id(r["week"]))
    token()
    print(f"Week {upcoming[0]['week']} is due at {upcoming[0]['publish_at']}; files and token are OK.")


# ---------------------------------------------------------------- README

def nice_date(value, with_weekday=False):
    d = parse_local(value)
    day = f"{d:%a} " if with_weekday else ""
    return f"{day}{d.day} {d:%b %Y}"


def status_text(row):
    status = row["status"].strip().lower()
    if status == "posted":
        when = nice_date(row["posted_at"] or row["publish_at"])
        link = f" ([LinkedIn]({row['post_url']}))" if row["post_url"] else ""
        return f"Published {when}{link}"
    d = parse_local(row["publish_at"])
    if status == "ready":
        return f"Scheduled {nice_date(row['publish_at'], True)}, {d:%H:%M} {d.tzname()}"
    if status == "publishing":
        return "Publishing now"
    if status == "failed":
        return "Publishing failed, see the error column in schedule.csv"
    return f"Draft for {nice_date(row['publish_at'], True)}, awaiting approval"


TABLE_ROW = re.compile(r"^\|\s*\[(\d+)\]\([^)]*\)\s*\|\s*(.*?)\s*\|.*\|\s*$")


def update_readme(rows=None):
    """Rewrite the status table in README.md from schedule.csv.

    Topics are kept from the existing table; everything else comes from the
    schedule. Returns True if README.md changed.
    """
    if not README.is_file():
        return False
    rows = rows if rows is not None else read_rows()
    text = README.read_text(encoding="utf-8")
    lines = text.split("\n")

    if TABLE_START in text and TABLE_END in text:
        start = lines.index(TABLE_START) + 1
        end = lines.index(TABLE_END)
    else:
        try:
            header = next(i for i, l in enumerate(lines) if l.replace(" ", "").startswith("|Week|Topic|Status|"))
        except StopIteration:
            print("::warning::README.md has no status table to update.")
            return False
        end = header + 2
        while end < len(lines) and lines[end].startswith("|"):
            end += 1
        lines[header:end] = [TABLE_START] + lines[header:end] + [TABLE_END]
        start, end = header + 1, end + 1

    topics = {}
    for line in lines[start:end]:
        m = TABLE_ROW.match(line)
        if m:
            topics[week_id(m.group(1))] = m.group(2)

    table = ["| Week | Topic | Status |", "|------|-------|--------|"]
    for row in rows:
        week = week_id(row["week"])
        table.append(f"| [{week}](week{week}/post.txt) | {topics.get(week, '')} | {status_text(row)} |")
    lines[start:end] = table

    new = "\n".join(lines)
    if new == text:
        return False
    README.write_text(new, encoding="utf-8")
    return True


def cmd_readme():
    print("README.md updated." if update_readme() else "README.md already up to date.")


def main():
    args = sys.argv[1:]
    if args == ["check"]:
        cmd_check()
    elif args == ["next"]:
        cmd_next()
    elif args == ["health"]:
        cmd_health()
    elif args == ["readme"]:
        cmd_readme()
    elif args == ["claim"]:
        cmd_claim()
    elif len(args) == 2 and args[0] == "publish":
        cmd_publish(args[1])
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
