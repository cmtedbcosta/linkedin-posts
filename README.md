# Agent Platform LinkedIn series

Weekly LinkedIn posts on the theme "Agent Platform".

- [series-plan.md](series-plan.md): the 12-week content plan (topics, hooks, key points)
- `weekNN/`: each published or scheduled post
  - `post.txt`: the post text
  - `weekNN-image.jpg`: the image that goes with it

<!-- status-table:start -->
| Week | Topic | Status |
|------|-------|--------|
| [01](week01/post.txt) | What an agent platform is | Published 12 Dec 2026 ([LinkedIn](https://www.linkedin.com/feed/update/urn:li:share:7537541875709440001/)) |
| [02](week02/post.txt) | Always-on agents | Published 14 Dec 2026 ([LinkedIn](https://www.linkedin.com/feed/update/urn:li:share:7538146992657498112/)) |
| [03](week03/post.txt) | 2026 in review | Published 21 Dec 2026 ([LinkedIn](https://www.linkedin.com/feed/update/urn:li:share:7540714724846358529/)) |
| [04](week04/post.txt) | The agent platform stack for 2027 | Published 28 Dec 2026 ([LinkedIn](https://www.linkedin.com/feed/update/urn:li:share:7543220182576623616/)) |
| [05](week05/post.txt) | MCP and A2A | Draft for Mon 4 Jan 2027, awaiting approval |
| [06](week06/post.txt) | Agent identity | Draft for Mon 11 Jan 2027, awaiting approval |
| [07](week07/post.txt) | Containment and blast radius | Draft for Mon 18 Jan 2027, awaiting approval |
| [08](week08/post.txt) | Evals and observability | Draft for Mon 25 Jan 2027, awaiting approval |
| [09](week09/post.txt) | The EU AI Act for agent builders | Draft for Mon 1 Feb 2027, awaiting approval |
| [10](week10/post.txt) | Memory and context | Draft for Mon 8 Feb 2027, awaiting approval |
| [11](week11/post.txt) | Agent economics | Draft for Mon 15 Feb 2027, awaiting approval |
| [12](week12/post.txt) | Agents as customers | Draft for Mon 22 Feb 2027, awaiting approval |
<!-- status-table:end -->

[schedule.csv](schedule.csv) is the source of truth for what is scheduled and what has gone out.

## Automatic publishing

The [Publish LinkedIn post](.github/workflows/publish-linkedin.yml) workflow posts each week to LinkedIn
through LinkedIn's official API, using [scripts/linkedin.py](scripts/linkedin.py).

**Scheduling a post**

1. Add `weekNN/post.txt` and, optionally, `weekNN/weekNN-image.jpg` (JPG, PNG or GIF).
2. In `schedule.csv`, set that week's `publish_at` (`YYYY-MM-DD HH:MM`, Amsterdam time), add `alt` text
   for the image, and change `status` from `draft` to `ready`. Only `ready` rows are ever published.
3. Push to `main`. The workflow checks every 15 minutes, all day, and publishes at most one due post
   per run. It writes `posted`, the post URL and the time back into `schedule.csv`, and updates the
   status table above. Editing `schedule.csv` by hand also refreshes that table.

**If GitHub skips runs:** GitHub's scheduler is best effort and sometimes skips or delays runs. Because
the workflow runs all day, a post that wasn't published on time goes out at the next run that does
start. To publish right away, use Actions > Publish LinkedIn post > Run workflow, mode `publish`.
Catch-up posts are spaced at least 20 hours apart (`MIN_GAP_HOURS`), so a backlog never floods your feed.

**Daily health check:** at 18:41 CET, if a post is due in the next 36 hours, the workflow checks that
the post files exist and the token still works. If not, the run fails and GitHub emails you a day ahead.

**Statuses:** `draft` (not approved), `ready` (will go out at `publish_at`), `publishing` (being posted
right now), `posted`, `failed` (see the `error` column; set back to `ready` to retry).
Temporary LinkedIn errors (timeouts, 429, 5xx) are retried for the token check and image upload. The
post itself is sent only once, because a retry after a timeout could publish it twice.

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
