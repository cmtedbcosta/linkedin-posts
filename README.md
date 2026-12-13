# Agent Platform LinkedIn series

Weekly LinkedIn posts on the theme "Agent Platform".

- [series-plan.md](series-plan.md): the 12-week content plan (topics, hooks, key points)
- `weekNN/`: each published or scheduled post
  - `post.txt`: the post text
  - `weekNN-image.jpg`: the image that goes with it

| Week | Topic | Status |
|------|-------|--------|
| [01](week01/post.txt) | What an agent platform is | Published 12 Dec 2026 ([LinkedIn](https://www.linkedin.com/feed/update/urn:li:share:7537541875709440001/)) |
| [02](week02/post.txt) | Always-on agents | Scheduled Mon 14 Dec 2026, 08:30 CET |

[schedule.csv](schedule.csv) is the source of truth for what is scheduled and what has gone out.

## Automatic publishing

The [Publish LinkedIn post](.github/workflows/publish-linkedin.yml) workflow posts each week to LinkedIn
through LinkedIn's official API, using [scripts/linkedin.py](scripts/linkedin.py).

**Scheduling a post**

1. Add `weekNN/post.txt` and, optionally, `weekNN/weekNN-image.jpg` (JPG, PNG or GIF).
2. In `schedule.csv`, set that week's `publish_at` (`YYYY-MM-DD HH:MM`, Amsterdam time), add `alt` text
   for the image, and change `status` from `draft` to `ready`. Only `ready` rows are ever published.
3. Push to `main`. The workflow checks every 15 minutes between 06:00 and 12:45 CET and publishes
   at most one due post per run. It writes `posted` and the post URL back into `schedule.csv`.

**Statuses:** `draft` (not approved), `ready` (will go out at `publish_at`), `publishing` (being posted
right now), `posted`, `failed` (see the `error` column; set back to `ready` to retry).

**Double-post guard:** the row is marked `publishing` and pushed before anything is sent to LinkedIn.
If a run ever stops half-way, publishing pauses and the workflow fails until you check your profile
and set the row to `posted` (it went out) or `ready` (it didn't).

**Testing:** Actions > Publish LinkedIn post > Run workflow, mode `check`. It verifies the token and
shows what is due, without posting anything.

**Setup (secrets)**

| Name | Where | Value |
|---|---|---|
| `LINKEDIN_ACCESS_TOKEN` | Settings > Secrets and variables > Actions > **Secrets** | the `access_token` from `python scripts/linkedin.py auth` |
| `LINKEDIN_TOKEN_EXPIRES_ON` | same page > **Variables** (optional) | token expiry date, `YYYY-MM-DD`; the workflow warns 7 days before |

LinkedIn access tokens last about 60 days. Run `python scripts/linkedin.py auth` again on your own
computer before then, and paste the new `access_token` into the secret. Never commit a token: this
repository is public.
