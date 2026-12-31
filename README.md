# Unganishwa Engine

Flask news aggregation backend for trusted East African sources. It provides RSS-first extraction, HTML fallback extraction, admin source curation, PostgreSQL analytics, monetization hooks, and the REST API used by the Flutter app.

## 1. Prerequisites

Install:

- Git
- Python 3.12 or newer
- PostgreSQL 14 or newer
- Visual Studio Code
- VS Code Python extension

Confirm the tools:

```powershell
git --version
py --version
psql --version
```

## 2. Clone in VS Code

Open VS Code, press `Ctrl+Shift+P`, choose `Git: Clone`, and enter:

```text
https://github.com/NickDawson/UnganishwaEngine.git
```

Choose a parent folder, then select `Open` when VS Code asks to open the cloned repository.

You can also clone from a terminal:

```powershell
git clone https://github.com/NickDawson/UnganishwaEngine.git
cd UnganishwaEngine
code .
```

## 3. Create the Python environment

In the VS Code terminal:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks activation, run the project interpreter directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In VS Code, press `Ctrl+Shift+P`, choose `Python: Select Interpreter`, and select `.venv`.

## 4. Create the PostgreSQL database

Create a database named `unganishwa_db` using pgAdmin or `psql`:

```powershell
psql -U postgres
CREATE DATABASE unganishwa_db;
\q
```

## 5. Configure environment variables

Set these variables in the same VS Code terminal before starting the app:

```powershell
$env:FLASK_SECRET_KEY="replace-with-a-long-random-secret"
$env:UNGANISHWA_ADMIN_USER="admin"
$env:UNGANISHWA_ADMIN_KEY="replace-with-a-strong-admin-password"
$env:DATABASE_URL="postgresql://postgres:YOUR_PASSWORD@localhost:5432/unganishwa_db"
```

URL-encode special password characters. For example, `@` becomes `%40`.

Optional monetization settings:

```powershell
$env:GOOGLE_ADS_CLIENT="ca-pub-..."
$env:GOOGLE_ADS_SLOT="..."
$env:SPONSOR_NAME="Sponsor name"
$env:SPONSOR_URL="https://sponsor.example"
$env:AFFILIATE_URL="https://affiliate.example"
```

For Google AdSense, set `GOOGLE_ADS_CLIENT` on the deployed Flask service to the
`ca-pub-...` value shown in AdSense. If omitted, the app uses its existing
Unganishwa publisher ID. The verification meta tag, ad script, and `/ads.txt`
all use that same account. Set `GOOGLE_ADS_SLOT` to a display ad unit ID for
the existing manual placements, or enable Auto ads in the AdSense dashboard.
After deployment, check `/ads.txt` on the public domain and request site
review in AdSense. Ads can serve after Google approves the site.

Home and edition pages show a display ad below the three featured stories
and another after the fourth story in the list below. Search shows a placement
after every five results. Run the web app with `GOOGLE_ADS_PREVIEW=1` to see those positions
with placeholder boxes and without loading the AdSense script. Unset it for
normal operation.

## 6. Migrate local SQLite data

If the repository contains existing SQLite data, migrate it after PostgreSQL is running:

```powershell
python migrate_to_postgres.py
```

The migration creates the analytics and trusted-source tables and preserves existing rows.

## 7. Run in VS Code

Start the Flask development server:

```powershell
python app.py
```

Open:

- Portal: `http://127.0.0.1:5000`
- Admin login: `http://127.0.0.1:5000/admin/login`
- API health: `http://127.0.0.1:5000/api/v1/health`
- Analytics: `http://127.0.0.1:5000/analytics`

Default admin username is `admin`. Use the value assigned to `UNGANISHWA_ADMIN_KEY` as the password.

## 8. API endpoints

- `GET /api/v1/health`
- `GET /api/v1/countries`
- `GET /api/v1/topics`
- `GET /api/v1/articles?country=tanzania&topic=Top%20Stories&page=1&limit=20`
- `GET /api/v1/search?q=business&page=1&limit=20`
- `POST /api/v1/subscribe`
- `POST /api/v1/notifications/subscribe`

## 9. Production run

```powershell
gunicorn app:app
```

Never commit passwords, connection strings, `.env` files, database files, or `.venv` directories.

### Country-specific translation

The website language selector offers languages for the selected country. `Original`
keeps publisher text and the existing interface; selecting a language translates
visible news, menus, buttons, placeholders and accessibility labels using Google
Cloud Translation Basic v2. Source language is detected automatically. Links,
scripts and language option values stay intact. Arabic uses right-to-left layout.

Enable the Cloud Translation API in your Google Cloud project and configure
`GOOGLE_TRANSLATE_API_KEY` in the server environment (never in frontend code or Git),
then restart the app. Google billing and quotas apply. Setup reference:
https://docs.cloud.google.com/translate/docs/basic/translating-text

`GET /api/v1/countries` includes each country's language names and codes.
`GET /api/v1/articles?country=somalia&language=so` translates article titles and
summaries; a language name also works. Omit `language` or use `Original` for original
content. An incompatible language returns 400. A missing key or provider error
returns 503 with `code: translation_unavailable`; the website instead displays
original content with a visible notice. Search and admin pages remain unchanged.
Successful translations have a bounded in-memory cache per worker; restarting the
worker clears it. Tests mock Google responses and do not incur API charges:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

## Newsroom, daily categorization and WebSub

Newly collected or manually submitted articles are immediately visible on the
public website/API and automatically categorized when their subject is clear.
Uncertain stories remain **Uncategorized / Needs review**. A source's configured
`topic` does not categorize its articles. The newsroom inbox `/admin/news` defaults
to all arrivals **received today**, using `NEWSROOM_TIMEZONE` (default
`Africa/Nairobi`). Clear the date or select **Show all dates** to review older items.
The received timestamp is separate from the publisher's publication date.

The administrator signs in with `UNGANISHWA_ADMIN_USER` / `UNGANISHWA_ADMIN_KEY`,
then uses **People & permissions** to create accounts:

- **Categorizer:** adds news and assigns categories within assigned countries and
  categories. Uncategorized news for assigned countries is available to classify.
- **Editor:** also hides articles from readers or returns them to Uncategorized.
- **Administrator:** manages all news, users, sources, WebSub and analytics.

Moving an article to a category takes effect immediately. A change history records
actor, old/new category, timestamp and optional note. Concurrent edits produce a
409 conflict instead of silently overwriting each other. Disabling a user or
changing permissions/password revokes existing sessions. Staff accounts never use
plaintext password storage. Set a stable, random `FLASK_SECRET_KEY` in production;
the development fallback changes at process restart and is unsuitable for multiple
workers. Admin POST forms require their session CSRF token.

### Collecting and receiving news

The website reads stored news; it does not crawl on each page request. Start the
background worker alongside the web process:

```sh
python news_worker.py
```

`Procfile` defines separate `web` and `worker` process types; enable both on your
hosting platform. `NEWS_POLL_SECONDS` defaults to 300 (minimum 60) and
`NEWS_POLL_WORKERS` defaults to 4 (maximum 8). The worker polls active RSS/Atom feeds,
falls back to the source website where configured, and renews WebSub leases hourly.
On existing installations the new inbox starts empty until collection runs; demo
stories and request-time source categories are no longer shown.

Sports coverage includes Mwanaspoti story cards and **Azam TV Videos**, the official
Azam TV YouTube Atom feed linked from azamtv.com. New installations and restarts
add the video source without changing existing administrator edits or paused sources.
With the default local classifier, Mwanaspoti sports-section URLs and distinctive
sports headlines are assigned to Sports; other Azam programming is classified
separately or left for review. Readers see headlines, excerpts, source names and
links to the original report or video at `/news/tanzania/sports`.
After deployment, restart the web and worker processes, then collect these two
sources in **Sources → Collect news**, or wait for the next worker polling cycle.

For a one-off collection use **Sources → Collect news**, or:

```sh
flask --app app collect-news
flask --app app renew-websub
```

In **WebSub**, connect an active feed. The publisher must advertise a hub and self
URL in HTTP Link headers or feed/HTML links. `PUBLIC_SITE_URL` must be the publicly
reachable HTTPS site address; allow GET/POST to `/websub/callback/<id>` through the
proxy. A connection is active only after the hub verifies the challenge. Signed
RSS/Atom deliveries use automatic categorization; duplicate URLs within a country do not
reset editorial decisions. Invalid signatures, expired subscriptions and paused
sources are rejected. **Disconnect** requests hub unsubscribe verification.
Publishers without WebSub continue through polling. Implemented against:
https://www.w3.org/TR/websub/

The database automatically adds `newsroom_users`, `newsroom_articles`,
`newsroom_audit` and `websub_subscriptions` tables. SQLite and PostgreSQL use the
same application workflow. `UNGANISHWA_DATA_DIR` optionally changes the existing
SQLite database directory (must exist); it is also used to isolate automated tests.
Run a single collection worker per deployment. Collection errors are logged by
source ID; no provider credentials or fetched payloads are logged.

## Visitor-country analytics

**Analytics → Where visitors come from** measures the approximate visitor origin,
separately from **Region activity**, which describes the news edition selected.
New tables store country totals and anonymous browser hashes, not raw IP addresses.
Unknown/private addresses and unavailable geolocation are labeled **Unknown
country**. Country codes outside the covered news countries are displayed as ISO
codes. Historical visits cannot be geolocated retroactively.

Ad clicks use the bundled GeoIP2Fast IPv4/IPv6 country database when no
GEOIP_DATABASE_PATH is set and no trusted country header is available.
Update the bundled data periodically by upgrading the pinned package.
When geolocation fails, banner links supply the page edition used by Top editions.
Older links without an edition use the last edition saved in the session when available.
Ads Manager labels these counts "(edition)" and stores them separately from
visitor countries because readers can browse another country's edition. Existing Unknown clicks
cannot be recovered. Behind a reverse proxy, configure GEO_TRUSTED_PROXY_CIDRS
for the actual proxy hops and ensure they append the client IP to X-Forwarded-For.
Otherwise clicks may show Unknown or the proxy's country.

For page analytics or to override the bundled ad lookup, choose one setup:

1. **Cloudflare:** enable IP Geolocation and set `GEO_COUNTRY_HEADER=CF-IPCountry`.
   Set `GEO_TRUSTED_PROXY_CIDRS` to the comma-separated CIDRs of the immediate
   trusted proxy connections. The origin must accept these headers only from a
   proxy that overwrites them with verified Cloudflare values; block direct origin
   access or strip client-supplied headers. Do not trust arbitrary forwarding
   headers or configure a wildcard proxy range.
2. **Local GeoIP:** install requirements and set `GEOIP_DATABASE_PATH` to your
   maintained MaxMind GeoLite2 Country `.mmdb` file. Obtain that file through your
   MaxMind account. Direct requests use the peer IP; deployments behind proxies
   also need `GEO_TRUSTED_PROXY_CIDRS` so the verified forwarding chain can be used.

Country detection does not request browser GPS permission or send visitor IPs to
an external lookup service. VPNs/proxies can change the inferred country. The
same anonymous browser can appear under multiple countries over time.
Cloudflare setup: https://developers.cloudflare.com/network/ip-geolocation/
GeoLite data: https://dev.maxmind.com/geoip/geolite2-free-geolocation-data/

### Automatic news categories

New arrivals from feeds, WebSub, source collection and manual entry are classified
from their cleaned title and summary. The default `NEWS_AUTO_CATEGORIZE=local`
uses conservative English/Swahili keyword rules, requiring multiple distinct
signals and a clear lead. These rules are heuristics, not semantic AI, and may
miss paraphrases or misread context. Ambiguous articles stay `uncategorized`
(shown as **Needs review**) and remain visible in Top Stories as before.
Admins can correct categories; decisions and explanations appear in Change history.
Redelivered articles never overwrite a decision, including manual resets/hides.
Existing articles are not reclassified.

For semantic AI classification, configure on the server and restart the web app
and news worker:

- `NEWS_AUTO_CATEGORIZE=ai`
- `OPENAI_API_KEY` (secret; never commit it)
- `NEWS_CATEGORY_MODEL=gpt-4.1-mini` (optional model override)

AI mode sends the title, up to 6,000 summary characters and edition country to
OpenAI using the [Responses structured output API](https://developers.openai.com/api/docs/guides/structured-outputs).
Only allowed categories with model-reported confidence >= 0.85 are assigned;
this confidence is not a measured accuracy guarantee. Missing credentials,
timeouts, refusals and invalid responses leave stories for review. Requests use
connect/read timeouts of 3/12 seconds without retries. Classification runs after
arrivals have been committed, outside database transactions; large AI batches
add processing time. Run collection through the existing news worker for feeds.
An interrupted classification leaves the already saved story for manual review.
Set `NEWS_AUTO_CATEGORIZE=off` to keep all new arrivals for manual categorization.

### Local semantic classification with Ollama

Install and start [Ollama on Linux](https://docs.ollama.com/linux) on the same
host as UnganishwaEngine. Keep its API listening on loopback. For a first trial,
download a local model with `ollama pull qwen2.5:1.5b`.

Set the following environment variables on both the web and collection worker
services and restart them:

```ini
NEWS_AUTO_CATEGORIZE=ollama
NEWS_CATEGORY_MODEL=qwen2.5:1.5b
```

Unganishwa calls the local [Ollama chat API](https://docs.ollama.com/api/chat)
at `127.0.0.1:11434` with the same category allowlist and confidence threshold
as cloud AI mode. Incomplete or unavailable results stay in **Needs review**.
The admin inbox identifies successful assignments as **Categorized by Ollama (AI)**,
and the story's change history records the model's reason. The publisher's text
and article eligibility rules remain unchanged. Ollama has a 3-second connect
timeout and a 25-second read timeout per story, so test throughput on the
production hardware before running a large archive batch.

### Reclassify the Uncategorized archive

Local rules now recognize specific English/Swahili headline subjects even when
feeds supply no useful summary (for example mikopo, wakulima, magonjwa). Mixed
subjects still require review. This remains a heuristic, not semantic AI.

Run with the **same database and environment as the web/worker service**:

```sh
python -m flask --app app categorize-news --country tanzania --limit 10000
python -m flask --app app categorize-news --country tanzania --limit 10000 --apply
```

The first command previews; `--apply` saves assignments and audit history. Omit
`--country` to process every edition. Only untouched Uncategorized records are
eligible: manual edits, resets, hidden stories and existing categories are
preserved. Concurrent editorial edits take priority. Unresolved stories remain
for manual review. Re-running does not overwrite previously assigned stories.
With AI mode enabled, each attempted classification uses the configured API and
may incur charges; use a small limit first. The local default needs no API key.

### Google Translate website fallback

Without `GOOGLE_TRANSLATE_API_KEY`, the public edition language selector opens
Google Translate's website viewer for the selected language. It sends only the
public edition URL, preserving category, page and search, with `language=Original`
to avoid recursive translation. This is an external Google page, not in-site
translation; Google may limit availability by region/browser. The selector labels
this behavior. If configured Cloud Translation fails, the original page stays
visible with an explicit **Translate with Google** link. Feedback stays on the
original site. For translation directly inside Unganishwa, enable the Cloud
Translation API, configure its API key in the web service environment and restart.

### Publisher images on Unganishwa Web

Set `NEWS_IMAGE_HOSTS` to a comma-separated list of exact publisher or CDN hostnames
whose owners have authorized direct display of their feed images. Set the same value
for the web service and the collection worker. An empty list leaves stories text-only.

RSS and Atom image URLs may be attached during collection. Recollect a feed to
attach images to existing stories it still includes. Unganishwa stores the HTTPS URL
and the browser loads the image from the publisher. The homepage lead uses the
text layout when no image is available, it fails to load, or it is smaller than
800 × 450 pixels.

## Unganishwa Studio

Open **Unganishwa Studio** from the newsroom sidebar at `/admin/studio/`. The ingestion worker, WebSub, mobile API and public editions continue to use the newsroom archive. Studio stores drafts, creatives, schedules and attribution separately in the existing newsroom database.

1. Choose a published story. If it has no public share page, publish its original Unganishwa summary from the newsroom first.
2. Choose a platform, language, campaign and creative format. Generate a draft with Ollama or enter the seven copy fields manually.
3. Render a poster, three-slide carousel, story or silent 15-second MP4. Optionally upload a JPEG or PNG you have rights to redistribute and provide a credit. The renderer does not fetch feed images. Video narration is provided as editable script text.
4. Review the source, copy and creative, then approve and schedule. Editing copy or imagery clears approval. If the newsroom story changes, review and save a fresh draft before publishing.
5. Use the Publishing Center to confirm assisted publication, view API results or reconcile uncertain deliveries. Keep the supplied tracked URL in the platform’s supported link placement.
6. Review campaign visits, delivery history, reach and engagement in Analytics. Reach and engagement are staff-entered platform totals. Recommendations use visits per published post and require at least three comparable posts for the platform, language and recommendation.

### Runtime and migration

- Install `requirements.txt`. Pillow renders PNG files and `imageio-ffmpeg` supplies FFmpeg for supported wheels. Set `IMAGEIO_FFMPEG_EXE` to a compatible local FFmpeg binary on other hosts.
- Start local Ollama on `127.0.0.1:11434` and provision the structured-output model named in `STUDIO_OLLAMA_MODEL` (default `qwen3.5:9b`). Drafting works manually when Ollama is unavailable. Set web and reverse-proxy request timeouts to accommodate generation and MP4 rendering. The supplied Procfile gives Gunicorn 120 seconds.
- Run `python news_worker.py` for ingestion and `python studio_worker.py` for due schedules. Both use the same deployment environment and database as the web app. The publishing poll defaults to 20 seconds via `STUDIO_POLL_SECONDS`. `STUDIO_TIMEZONE` defaults to `Africa/Dar_es_Salaam`; scheduled times are stored in UTC.
- Studio applies the versioned SQL in `distribution/migrations/` during app initialization and records it in `studio_schema`. Use `flask --app app routes` to apply and check the migration before starting processes. Back up the existing database and set `DATABASE_URL` or `UNGANISHWA_DATA_DIR` before running it. The schema is compatible with SQLite and PostgreSQL. Keep the deployment’s SQLite directory persistent and shared by web and workers, or use PostgreSQL. Studio creatives are stored in the database and included in backups. The older SQLite-to-PostgreSQL importer predates Studio and does not transfer its tables.
- Set a shared, persistent `FLASK_SECRET_KEY` and the public HTTPS origin via `PUBLIC_SITE_URL`. Trackable links target the existing `/story/<article_id>` route with `utm_source`, `utm_medium`, `utm_campaign` and `utm_content`. The Studio count is one attributed visit per browser cookie, post and local day. Per-day pseudonyms are keyed with the Flask secret. The public portal’s existing analytics remain available.
- Optionally set `STUDIO_FONT_REGULAR` and `STUDIO_FONT_BOLD` to deployment-local TrueType files with the required language glyphs. The creative templates default to Pillow’s bundled font.

### Social accounts

`STUDIO_LIVE_PUBLISHING` is off by default. For direct delivery, authorize the real account through the provider, put the credentials in deployment secrets and set that provider's `STUDIO_<PLATFORM>_AUTHORIZED=1`. Then set `STUDIO_LIVE_PUBLISHING=1` and select API delivery on the approved post. Keep both switches off until the account, destination and permissions are verified. The deployment operator provisions and rotates credentials. Studio shows readiness and never displays access tokens.

| Platform | Direct publishing | Assisted publishing |
| --- | --- | --- |
| Facebook | Page link post using `STUDIO_FACEBOOK_TOKEN`, numeric Page ID `STUDIO_FACEBOOK_DESTINATION`, and supported `STUDIO_META_GRAPH_VERSION`. The Page token needs publishing permission. | Copy the caption and link or upload the creative. |
| Telegram | Channel text post using `STUDIO_TELEGRAM_TOKEN` and `STUDIO_TELEGRAM_DESTINATION` (channel ID or @username). Grant the bot channel posting permission. | Copy the caption and link or attach the creative. |
| X | Text post using `STUDIO_X_TOKEN` (user-context access token with identity and post write permissions) and numeric account ID `STUDIO_X_DESTINATION`. Studio verifies the account before sending. | Copy the caption and link or attach the creative. |
| WhatsApp | Cloud API template message to one explicitly opted-in destination. See configuration below. An accepted API response records a message ID. | Post to WhatsApp Channels from the WhatsApp app or share with a consenting audience. |
| TikTok | TikTok Direct Post excludes tools limited to accounts managed by the deploying team. | Download the creative and publish from the TikTok app. Use a supported profile link if captions cannot link out. |
| Instagram | Assisted workflow. | Upload the creative and use a Story link sticker or an applicable profile link. |
| YouTube Shorts | Public MP4 upload using `STUDIO_YOUTUBE_TOKEN` (user OAuth token with channel read and video upload access) and channel ID `STUDIO_YOUTUBE_DESTINATION`. Confirm project upload visibility and that the news content is intended for a general audience. | Upload in YouTube Studio and use a supported channel link placement. |

For **WhatsApp Cloud API**, configure `STUDIO_WHATSAPP_TOKEN` with the WhatsApp Business messaging permission, `STUDIO_WHATSAPP_DESTINATION` as the Phone Number ID, `STUDIO_META_GRAPH_VERSION`, and `STUDIO_WHATSAPP_RECIPIENT` as the opted-in destination number in international digits. Set `STUDIO_WHATSAPP_RECIPIENT_OPTED_IN=1` only while that consent is valid. Provision an approved template for each enabled language with two positional BODY variables in order, factual hook then full tracked URL. Set `STUDIO_WHATSAPP_EN_TEMPLATE` and/or `STUDIO_WHATSAPP_SW_TEMPLATE` to the approved template name. Set `STUDIO_WHATSAPP_EN_LOCALE` or `STUDIO_WHATSAPP_SW_LOCALE` if the actual approved locale differs from `en` or `sw`. Changing the recipient, template or locale invalidates existing direct schedules for that binding. The Cloud API adapter is for individual template messages; channel posts use the assisted handoff.

A connection timeout or rate limit can trigger bounded retry. An ambiguous send, provider 5xx or expired in-progress claim enters **Uncertain**. An administrator checks the destination and records the existing provider reference or verifies that it was undelivered. After the latter, reopen the draft and approve a fresh schedule. API acceptance and verified manual publication are recorded as published. Delivery receipts and remote metrics synchronization are outside the current integration.

Official references are available from [Meta Pages](https://developers.facebook.com/documentation/pages-api/posts), [Telegram Bot API](https://core.telegram.org/bots/api), [X Create Post](https://docs.x.com/x-api/posts/create-post), [WhatsApp Message Templates](https://developers.facebook.com/docs/graph-api/reference/whats-app-business-hsm/), [TikTok Content Sharing Guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines), and [YouTube video uploads](https://developers.google.com/youtube/v3/docs/videos/insert).

### Staff endpoints and tests

- `GET /admin/studio/api/trends` returns scoped story signals. It supports `country` and `topic` ranking preferences.
- `GET /admin/studio/api/posts/<post_id>` returns the scoped draft, current version and tracking link.
- `POST /admin/studio/posts/new`, `POST /admin/studio/posts/<post_id>/actions`, and `POST /admin/studio/campaigns` are the Studio form endpoints. They use existing staff sessions and form CSRF tokens. Mutations on a post require its current version. Campaign creation and uncertain-delivery reconciliation require administrator access.
- Run `python -m unittest discover -s tests`. Studio tests use isolated SQLite files, real media rendering, and mocked outbound social requests. A configured PostgreSQL environment and authorized provider test accounts are needed for deployment-side verification.

Local verification passed all 52 tests, including both publishing paths with mocked providers and real PNG, ZIP and MP4 output. Live provider publishing and PostgreSQL deployment verification require the corresponding accounts and runtime.

## News categories and subcategories

The newsroom and public API share 14 primary categories with stable IDs and English and Kiswahili labels. Existing category keys (for example, `Business`) and country URLs (for example, `/news/tanzania/business`) are still accepted. New taxonomy slugs such as `/news/tanzania/business-economy` are also accepted. Browse a subcategory at a country URL such as `/news/tanzania/business-economy/fintech`.

- Administrators manage bilingual subcategory names and visibility under **Administration → News taxonomy**. Each slug is assigned at creation. Inactivating or archiving a subcategory hides it from discovery and preserves its article assignments.
- Staff can select multiple subcategories on a story after assigning its primary category. Existing country and category permissions apply. Edits are recorded in the story history. New articles and the existing `categorize-news --apply` workflow add subcategories automatically when explicit evidence is available. Previously assigned primary categories are retained.
- `GET /api/v1/topics` exposes the tree in a new `categories` field alongside the legacy `topics` array. `GET /api/v1/articles?country=tanzania&topic=Business&subcategory=fintech` filters by a subcategory slug under the requested primary category.
- The app installs and seeds the taxonomy tables at startup on the configured newsroom database. CMS label and visibility edits are retained across restarts.

### Private sports analysis

Admin → Sports Intelligence → AI analysis reads the current Sports articles, excluding rejected
stories. Each draft uses only the headline and up to 3,500 characters of the source summary.
Check names, event and quote before approval. A new newsroom version requires a fresh review.
No analysis goes to public pages, predictions or social publishing.

Start local Ollama on the app host with a locally installed model. Set
`SPORTS_OLLAMA_MODEL` explicitly or the app uses `STUDIO_OLLAMA_MODEL`, then
`NEWS_CATEGORY_MODEL`, then `qwen3.5:9b`. Use the same database configuration and
virtual environment as Gunicorn. Restart the web service after deploying.

Run a small batch with `python -m flask --app app sports-analyze --limit 2`.
For automatic processing, supervise one separate process running
`python -m flask --app app sports-analyze --watch`. It processes up to five pending
stories per pass, newest first, and waits five minutes between passes. Use
`--limit N` to adjust the batch size (1–100). If Ollama is unreachable the batch
stops and pending stories remain available. Invalid outputs go to Failed for manual retry.

### Sports directory (admin only)

Create competitions in Sports Intelligence → Competitions, then add Teams and check
the competitions each team participates in. Enter one alias per line. The directory starts
empty and uses the existing newsroom database. Archiving keeps historical links intact.

In AI analysis → Approved, check each suggested name against the source. Matching
ignores case and extra whitespace. A shared alias is ambiguous and requires a selection.
Confirm saves a link only for that analysis revision. Select “No confirmed link” and
update to remove it. Editing the source invalidates old analysis links for the new version.
Open a team or competition to see up to ten recent confirmed reports.

### Fixtures and live scores (admin only)

After pulling, install requirements in the service virtual environment and restart
Gunicorn and the football worker. Open Admin → Sports Intelligence → Settings
over HTTPS. Paste a direct API-Sports key from Account → My Access, then click
Test & save. Verification uses the provider's /status endpoint before replacing a key.
The saved credential takes precedence over the optional API_FOOTBALL_KEY environment
variable. Removing the stored credential restores that fallback if present. Rotate
a compromised key on the provider dashboard, including any old environment fallback.

The encrypted credential is shared through the newsroom database. The first save
creates a private 0600 Fernet key file named .sports-master.key beside the newsroom
database path in UNGANISHWA_DATA_DIR (the app directory by default). Set
SPORTS_MASTER_KEY_FILE to an absolute private persistent path outside the web root
to override it. Its parent directory must exist. The web process must be able to
create the file on first save, and both services must read the same file, including
when using PostgreSQL or multiple hosts. Back it up separately from the database.
Without this file the stored credential cannot be read. Never publish the file or
include it in a deployment artifact.

In Admin → Sports Intelligence →
Fixtures & live scores, choose an EAT date and click Sync once, or run
`python -m flask --app app sports-fixtures` for today. Use `--day YYYY-MM-DD` for one date.

For automation supervise `python -m flask --app app sports-fixtures --watch` with the same
virtual environment and database settings. It fetches today's fixtures every 1,200
seconds by default, adds adjacent dates at startup and on date change, and rechecks
yesterday before 03:00 EAT for late games. Each date costs one request. The browser
checks the local snapshot every minute on today's page. Status and elapsed minutes
come from the last successful sync, not a live clock. The default schedule is for
evaluation, not minute-by-minute scoring.

- `FOOTBALL_DAILY_LIMIT` defaults to 90 attempts per UTC day across this database.
  Failed and manual requests count. Other users of the same provider key are not tracked.
- `FOOTBALL_SYNC_SECONDS` is at least 60. For faster feeds budget for adjacent dates,
  retries and manual calls before changing this or increasing the cap.
- `FOOTBALL_LEAGUE_IDS` optionally replaces the default country and name filters with
  comma-separated API-Football league IDs. The default list is in sports_fixtures.py.
  Availability varies by league, season and subscription. Verify permitted usage with
  the provider before wider distribution.
- Stable provider IDs preserve subsequent team and competition edits. Initial matching
  uses a unique local name or alias within the same sport and region. A domestic league's
  country is a provisional team region. Review international entries marked Unverified.
  Membership records reflect participation, not a season-specific squad list.

### Match statistics (admin only)

Statistics use the same Sports settings as fixtures.

Open Fixtures & live scores → Stats. Sync statistics calls /fixtures/statistics
once for a live or completed match. Follow match opts a fixture into automatic
refresh by the existing sports-fixtures --watch worker. It costs an extra request
per followed match per live cycle, plus one final attempt after completion.
Following is shared by admins. Stop following turns off automatic updates.
The score and statistics have independent timestamps. If coverage is missing
or a request fails, previous figures stay visible with their original timestamp.
The one-minute browser refresh reads only the database. Restart both processes
after deploying. With a small daily quota, start with one manual sync.

### Market Odds (admin only)

Sync fixtures for the selected EAT date first. Open Market Odds or the Odds link
beside a match. Select a scheduled fixture before kickoff and click Sync odds.
The app requests pre-match /odds pages for that fixture using the shared daily
quota, up to ten pages. Browsing saved prices does not call API-Football.
Incomplete responses retain the previous snapshot. Rescheduled matches and changed
participants require a fresh snapshot. Market availability depends on the provider.
Only decimal full-time 1X2, total goals lines, both teams to score and double chance
are displayed. No live odds or model probabilities are published.

### Predictions and private PNG slips

Install requirements (including ReportLab) in the web service virtual environment.
Restart the web app to initialise the slip table. Use Sports Intelligence → Predictions.
Load previous match dates using Fixtures & live scores or the existing sports-fixtures
CLI. The model reads stored data only. Calculation and PNG export make no API calls.

Poisson v1 uses regulation FT scores in the same competition over the preceding
365 days. Minimums are 10 completed fixtures, 3 for each team, and positive league
home and away scoring averages. Each team's latest 10 results, including both venues,
supply attack and defence ratios relative to overall league scoring. Five matches of
league-average scoring are added to each sample. The home/away league goal rate is
multiplied by the team's scoring and opponent's conceding ratios, capped at six.
Independent Poisson counts are normalised over 0–30 goals per side. The model has
not been calibrated or backtested and does not yet use injuries, news or lineups.

Compare with a chosen bookmaker or the one with the most complete supported outcomes
per match. Each complete market's inverse prices are normalised to sum to one (two
for overlapping double chance). Partial prices display without an implied probability.
The gap is in percentage points. Totals use only 2.5 goals to avoid push ambiguity.

Choose one outcome per match, then save 1–50 selections before kickoff. Reload the
preview if a price or fixture changes. Saved slips retain their original probabilities,
market data and selection. Select the original match day to retrieve older slips.
Sync that date's fixtures after full time to update grading before re-exporting a PNG.
Changed identities or kickoffs, missing records and nonstandard endings require review.
A slip is an admin report only. It does not place a bet or publish predictions.

### Historical import and daily prediction PNG images

Run **one** existing `python -m flask --app app sports-fixtures --watch` process under
a supervisor. Restart it and Gunicorn after deployment. The worker checks automation
after each fixture cycle (default 20 minutes). No browser session is required.
If disconnected it checks cached schedules only. To run a single scheduled pass on
already synced fixtures, use `python -m flask --app app sports-daily`.

The Daily images page at `/admin/sports/daily` shows the last automation check, import attempts,
FT count and private archive. Defaults are 07:00 EAT, six score predictions and five historical
date attempts per UTC day. The first eligible pass at or after the configured time
saves one pre-match PNG. Generate now bypasses the schedule using the local database.
Saving locks the day's original, even if settings change. Results PNG grades the same
picks against the latest stored scores at download. Original PNG is stored privately
in the newsroom database, not in the static directory. No messages are sent.

History uses the configured competition filter, shared football quota and existing
date sync, working backwards up to 365 days. A date synced after 03:00 EAT the following
day is treated as collected. Failed dates can be retried the next UTC day. Set history
requests to zero to pause imports independently of daily PNG creation. A new installation
may need several days of permitted data to meet the model thresholds. No qualifying
fixtures means no slip and an automatic retry on the next cycle that day.

Only scheduled matches before kickoff qualify. Each match contributes its most probable
outcome in the configured market. Ties use the model's outcome order. Highest probabilities
are selected first and printed in kickoff order. Odds come from saved snapshots only.
No automatic odds requests are made. Predictions are uncalibrated estimates.
