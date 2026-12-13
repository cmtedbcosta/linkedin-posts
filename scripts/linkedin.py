#!/usr/bin/env python3
"""
linkedin.py - post to your personal LinkedIn profile through LinkedIn's
official API (Sign In with LinkedIn + Share on LinkedIn products).

Standard library only. Python 3.8+.

Commands
  auth      Sign in once and save an access token (opens a browser, or --manual)
  status    Show who you're signed in as and when the token expires
  post      Publish a text, image or link post
  queue     Publish the next due row from a CSV content queue
  logout    Delete the saved token

Credentials
  LINKEDIN_CLIENT_ID / LINKEDIN_CLIENT_SECRET environment variables, or
  ~/.config/linkedin-poster/config.json  {"client_id": "...", "client_secret": "..."}

Run `python3 linkedin.py <command> --help` for options.
"""

import argparse
import csv
import datetime as dt
import http.server as http_server
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("LINKEDIN_POSTER_HOME", Path.home() / ".config" / "linkedin-poster"))
CONFIG_FILE = CONFIG_DIR / "config.json"
TOKEN_FILE = CONFIG_DIR / "token.json"

AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
REST_BASE = "https://api.linkedin.com/rest"

SCOPES = "openid profile w_member_social"
DEFAULT_REDIRECT = "http://localhost:8765/callback"
MAX_COMMENTARY = 3000


# ---------------------------------------------------------------- helpers

class LinkedInError(Exception):
    pass


def die(msg, code=1):
    print(f"Error: {msg}", file=sys.stderr)
    sys.exit(code)


def api_version():
    """LinkedIn-Version header (YYYYMM).

    LinkedIn supports each monthly version for about a year, and a month that
    hasn't been released yet is rejected. Default: two months ago, which is
    always released and still supported. Override with LINKEDIN_VERSION.
    """
    v = os.environ.get("LINKEDIN_VERSION")
    if v:
        return v
    today = dt.date.today()
    month = today.month - 2
    year = today.year
    if month <= 0:
        month += 12
        year -= 1
    return f"{year}{month:02d}"


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def save_private_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def client_credentials():
    cfg = load_json(CONFIG_FILE) or {}
    cid = os.environ.get("LINKEDIN_CLIENT_ID") or cfg.get("client_id")
    secret = os.environ.get("LINKEDIN_CLIENT_SECRET") or cfg.get("client_secret")
    redirect = os.environ.get("LINKEDIN_REDIRECT_URI") or cfg.get("redirect_uri") or DEFAULT_REDIRECT
    if not cid or not secret:
        die(
            "No LinkedIn app credentials found.\n"
            "Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET, or create\n"
            f"{CONFIG_FILE} with {{\"client_id\": \"...\", \"client_secret\": \"...\"}}.\n"
            "See references/setup.md for how to create the LinkedIn app."
        )
    return cid, secret, redirect


def http(method, url, *, headers=None, data=None, form=None, raw=None, expect_json=True):
    """Small HTTP helper. Returns (status, headers, body)."""
    headers = dict(headers or {})
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        body = raw
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            content = resp.read()
            status, rheaders = resp.status, resp.headers
    except urllib.error.HTTPError as e:
        content = e.read()
        detail = content.decode(errors="replace")
        try:
            j = json.loads(detail)
            detail = j.get("message") or j.get("error_description") or detail
        except ValueError:
            pass
        hint = ""
        if e.code == 401:
            hint = " (token invalid or expired - run `auth` again)"
        elif e.code == 403:
            hint = " (missing permission - check the app has 'Share on LinkedIn' and you granted w_member_social)"
        elif e.code == 426 or "version" in detail.lower():
            hint = f" (API version {api_version()} rejected - set LINKEDIN_VERSION=YYYYMM to a supported month)"
        elif e.code == 429:
            hint = " (rate limited - wait and try again later)"
        raise LinkedInError(f"HTTP {e.code} from {urllib.parse.urlparse(url).path}: {detail}{hint}") from None
    except urllib.error.URLError as e:
        raise LinkedInError(f"Network error reaching {url}: {e.reason}") from None
    if expect_json and content:
        try:
            return status, rheaders, json.loads(content)
        except ValueError:
            pass
    return status, rheaders, content


# ---------------------------------------------------------------- token

def get_token(required=True):
    tok = load_json(TOKEN_FILE)
    if not tok:
        if required:
            die("Not signed in. Run: python3 linkedin.py auth")
        return None
    now = time.time()
    if tok.get("expires_at", 0) - now < 60:
        if tok.get("refresh_token") and tok.get("refresh_expires_at", 0) > now:
            tok = refresh(tok)
        elif required:
            die("Your LinkedIn sign-in has expired. Run: python3 linkedin.py auth")
    return tok


def store_token(resp, person=None, name=None):
    now = time.time()
    tok = {
        "access_token": resp["access_token"],
        "expires_at": now + int(resp.get("expires_in", 0)),
    }
    if resp.get("refresh_token"):
        tok["refresh_token"] = resp["refresh_token"]
        tok["refresh_expires_at"] = now + int(resp.get("refresh_token_expires_in", 0))
    old = load_json(TOKEN_FILE) or {}
    tok["person_urn"] = person or old.get("person_urn")
    tok["name"] = name or old.get("name")
    save_private_json(TOKEN_FILE, tok)
    return tok


def refresh(tok):
    cid, secret, _ = client_credentials()
    _, _, resp = http("POST", TOKEN_URL, form={
        "grant_type": "refresh_token",
        "refresh_token": tok["refresh_token"],
        "client_id": cid,
        "client_secret": secret,
    })
    return store_token(resp)


def auth_headers(tok, rest=True):
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    if rest:
        h["LinkedIn-Version"] = api_version()
        h["X-Restli-Protocol-Version"] = "2.0.0"
    return h


# ---------------------------------------------------------------- auth

def cmd_auth(args):
    cid, secret, redirect = client_credentials()
    state = secrets.token_urlsafe(24)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": cid,
        "redirect_uri": redirect,
        "state": state,
        "scope": SCOPES,
    })

    code = None
    if args.manual:
        print("1. Open this URL in a browser and approve access:\n")
        print(url + "\n")
        print("2. You'll land on a page that may fail to load - that's fine.")
        pasted = input("3. Paste the full address from the browser bar here: ").strip()
        q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query)
        if q.get("state", [None])[0] != state:
            die("State mismatch - paste the URL from this sign-in attempt.")
        if "error" in q:
            die(q.get("error_description", q["error"])[0])
        code = q.get("code", [None])[0]
    else:
        parsed = urllib.parse.urlparse(redirect)
        if parsed.hostname not in ("localhost", "127.0.0.1"):
            die("Automatic sign-in needs a localhost redirect URI. Use --manual instead.")
        result = {}

        class Handler(http_server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                result.update({k: v[0] for k, v in q.items()})
                ok = "code" in q and q.get("state", [None])[0] == state
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                msg = "Signed in to LinkedIn. You can close this tab." if ok else "Sign-in failed. Check the terminal."
                self.wfile.write(f"<html><body style='font-family:sans-serif'><h2>{msg}</h2></body></html>".encode())

            def log_message(self, *a):
                pass

        server = http_server.HTTPServer((parsed.hostname, parsed.port or 80), Handler)
        t = threading.Thread(target=server.handle_request, daemon=True)
        t.start()
        print("Opening LinkedIn sign-in in your browser...")
        print(f"If it doesn't open, visit:\n{url}\n")
        webbrowser.open(url)
        t.join(timeout=300)
        server.server_close()
        if not result:
            die("Timed out waiting for sign-in (5 minutes).")
        if result.get("state") != state:
            die("State mismatch - sign-in aborted for safety.")
        if "error" in result:
            die(result.get("error_description", result["error"]))
        code = result.get("code")

    if not code:
        die("No authorization code received.")

    _, _, resp = http("POST", TOKEN_URL, form={
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect,
        "client_id": cid,
        "client_secret": secret,
    })
    tmp = {"access_token": resp["access_token"]}
    _, _, me = http("GET", USERINFO_URL, headers=auth_headers(tmp, rest=False))
    person = f"urn:li:person:{me['sub']}"
    tok = store_token(resp, person=person, name=me.get("name"))
    days = (tok["expires_at"] - time.time()) / 86400
    print(f"Signed in as {tok['name']} ({person}). Token valid for {days:.0f} days.")


def cmd_status(args):
    tok = get_token(required=False)
    if not tok:
        print("Not signed in.")
        return
    left = tok["expires_at"] - time.time()
    print(f"Signed in as: {tok.get('name')} ({tok.get('person_urn')})")
    if left <= 0:
        print("Token: EXPIRED - run `auth` again.")
    else:
        exp = dt.datetime.fromtimestamp(tok["expires_at"]).strftime("%Y-%m-%d %H:%M")
        print(f"Token expires: {exp} ({left / 86400:.1f} days left)")
        if left < 7 * 86400:
            print("Warning: less than 7 days left - re-run `auth` soon.")
    print(f"Refresh token: {'yes' if tok.get('refresh_token') else 'no (re-auth needed every ~60 days)'}")
    print(f"API version header: {api_version()}")


def cmd_logout(args):
    try:
        TOKEN_FILE.unlink()
        print("Saved token deleted.")
    except FileNotFoundError:
        print("No saved token.")


# ---------------------------------------------------------------- posting

RESERVED = set("|{}@[]()<>#\\*_~")
HASHTAG_RE = re.compile(r"#([^\W_][\w]*)", re.UNICODE)


def to_little_text(text):
    """Escape text for the Posts API 'commentary' field.

    The field uses LinkedIn's "little text" format, where characters like
    ( ) [ ] @ # * _ ~ are reserved. Unescaped, they can make LinkedIn silently
    cut the post short. Hashtags (#word) become real, clickable hashtags.
    """
    out = []
    pos = 0
    for m in HASHTAG_RE.finditer(text):
        out.append(_escape(text[pos:m.start()]))
        out.append("{hashtag|\\#|" + m.group(1) + "}")
        pos = m.end()
    out.append(_escape(text[pos:]))
    return "".join(out)


def _escape(s):
    return "".join("\\" + c if c in RESERVED else c for c in s)


def upload_image(tok, path):
    path = Path(path).expanduser()
    if not path.is_file():
        raise LinkedInError(f"Image not found: {path}")
    ctype = mimetypes.guess_type(str(path))[0] or ""
    if ctype not in ("image/jpeg", "image/png", "image/gif"):
        raise LinkedInError("Images must be JPG, PNG or GIF.")
    _, _, init = http(
        "POST", f"{REST_BASE}/images?action=initializeUpload",
        headers=auth_headers(tok),
        data={"initializeUploadRequest": {"owner": tok["person_urn"]}},
    )
    value = init["value"]
    http("PUT", value["uploadUrl"],
         headers={"Authorization": f"Bearer {tok['access_token']}", "Content-Type": ctype},
         raw=path.read_bytes(), expect_json=False)
    return value["image"]


def build_post(tok, text, visibility="PUBLIC", image_urn=None, alt_text=None,
               link=None, link_title=None, link_description=None):
    body = {
        "author": tok["person_urn"],
        "commentary": to_little_text(text),
        "visibility": visibility,
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    if image_urn:
        media = {"id": image_urn}
        if alt_text:
            media["altText"] = alt_text
        body["content"] = {"media": media}
    elif link:
        article = {"source": link, "title": link_title or link}
        if link_description:
            article["description"] = link_description
        body["content"] = {"article": article}
    return body


def publish(tok, text, *, visibility="PUBLIC", image=None, alt_text=None,
            link=None, link_title=None, link_description=None, dry_run=False):
    text = (text or "").strip()
    if not text:
        raise LinkedInError("Post text is empty.")
    if len(text) > MAX_COMMENTARY:
        raise LinkedInError(f"Post is {len(text)} characters; LinkedIn's limit is {MAX_COMMENTARY}.")
    if image and link:
        raise LinkedInError("Use either an image or a link, not both.")

    if dry_run:
        preview = build_post(tok, text, visibility, "urn:li:image:DRY_RUN" if image else None,
                             alt_text, link, link_title, link_description)
        return {"dry_run": True, "characters": len(text), "request": preview}

    image_urn = upload_image(tok, image) if image else None
    body = build_post(tok, text, visibility, image_urn, alt_text, link, link_title, link_description)
    _, headers, _ = http("POST", f"{REST_BASE}/posts", headers=auth_headers(tok), data=body, expect_json=False)
    post_urn = headers.get("x-restli-id") or headers.get("x-linkedin-id")
    url = f"https://www.linkedin.com/feed/update/{post_urn}/" if post_urn else None
    return {"posted": True, "post_urn": post_urn, "url": url}


def read_text(args):
    if args.text_file:
        return Path(args.text_file).expanduser().read_text(encoding="utf-8")
    if args.text == "-":
        return sys.stdin.read()
    return args.text


def cmd_post(args):
    tok = get_token() if not args.dry_run else (get_token(required=False) or {"person_urn": "urn:li:person:DRY_RUN"})
    try:
        result = publish(
            tok, read_text(args), visibility=args.visibility, image=args.image,
            alt_text=args.alt, link=args.link, link_title=args.link_title,
            link_description=args.link_description, dry_run=args.dry_run,
        )
    except LinkedInError as e:
        die(str(e))
    print(json.dumps(result, indent=2, ensure_ascii=False))


# ---------------------------------------------------------------- queue

QUEUE_FIELDS = ["publish_at", "text", "image", "link", "link_title", "visibility", "status", "post_url", "error"]


def parse_when(s):
    s = (s or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            pass
    try:
        d = dt.datetime.fromisoformat(s)
        return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
    except ValueError:
        raise LinkedInError(f"Can't read publish_at '{s}'. Use YYYY-MM-DD HH:MM (local time).")


def cmd_queue(args):
    path = Path(args.file).expanduser()
    if args.init:
        if path.exists():
            die(f"{path} already exists.")
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=QUEUE_FIELDS)
            w.writeheader()
            w.writerow({"publish_at": dt.datetime.now().strftime("%Y-%m-%d 08:30"),
                        "text": "My first automated post! #automation", "visibility": "PUBLIC", "status": "draft"})
        print(f"Created {path}. Set status to 'ready' on rows you want published.")
        return

    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    for col in QUEUE_FIELDS:
        if col not in fields:
            fields.append(col)

    now = dt.datetime.now()
    due = None
    for i, row in enumerate(rows):
        if (row.get("status") or "").strip().lower() != "ready":
            continue
        try:
            when = parse_when(row.get("publish_at"))
        except LinkedInError as e:
            die(f"Row {i + 2}: {e}")
        if when is None or when <= now:
            due = i
            break

    if due is None:
        print("Nothing due: no row with status 'ready' and publish_at in the past.")
        return

    row = rows[due]
    tok = get_token() if not args.dry_run else (get_token(required=False) or {"person_urn": "urn:li:person:DRY_RUN"})
    try:
        result = publish(
            tok, row.get("text", ""), visibility=(row.get("visibility") or "PUBLIC").upper(),
            image=row.get("image") or None, link=row.get("link") or None,
            link_title=row.get("link_title") or None, dry_run=args.dry_run,
        )
    except LinkedInError as e:
        if not args.dry_run:
            row["status"] = "failed"
            row["error"] = str(e)
            _write_queue(path, fields, rows)
        die(f"Row {due + 2}: {e}")

    if not args.dry_run:
        row["status"] = "posted"
        row["post_url"] = result.get("url") or ""
        row["error"] = ""
        _write_queue(path, fields, rows)
    print(json.dumps({"row": due + 2, **result}, indent=2, ensure_ascii=False))


def _write_queue(path, fields, rows):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


# ---------------------------------------------------------------- cli

def main():
    p = argparse.ArgumentParser(description="Post to your personal LinkedIn profile via the official API.")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("auth", help="sign in and save a token")
    a.add_argument("--manual", action="store_true", help="copy/paste flow for machines without a local browser")
    a.set_defaults(func=cmd_auth)

    s = sub.add_parser("status", help="show sign-in and token expiry")
    s.set_defaults(func=cmd_status)

    lo = sub.add_parser("logout", help="delete the saved token")
    lo.set_defaults(func=cmd_logout)

    po = sub.add_parser("post", help="publish a post")
    src = po.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="post text ('-' reads stdin)")
    src.add_argument("--text-file", help="read post text from a UTF-8 file")
    po.add_argument("--visibility", choices=["PUBLIC", "CONNECTIONS"], default="PUBLIC")
    po.add_argument("--image", help="path to a JPG/PNG/GIF to attach")
    po.add_argument("--alt", help="alt text for the image")
    po.add_argument("--link", help="URL to share as a link card")
    po.add_argument("--link-title", help="title for the link card")
    po.add_argument("--link-description", help="description for the link card")
    po.add_argument("--dry-run", action="store_true", help="show the request without posting")
    po.set_defaults(func=cmd_post)

    q = sub.add_parser("queue", help="publish the next due row from a CSV queue")
    q.add_argument("file", help="path to the queue CSV")
    q.add_argument("--init", action="store_true", help="create an example queue file")
    q.add_argument("--dry-run", action="store_true", help="show what would be posted without posting")
    q.set_defaults(func=cmd_queue)

    args = p.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # emoji-safe on Windows
        except (AttributeError, ValueError):
            pass
    try:
        args.func(args)
    except LinkedInError as e:
        die(str(e))
    except KeyboardInterrupt:
        die("Cancelled.", 130)


if __name__ == "__main__":
    main()
