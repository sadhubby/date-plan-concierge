# Date Plan Concierge

The Python prototype reads the Google Sheets `Spot` tab with read-only
permissions, validates its rows, and stores a local SQLite snapshot. Google
Sheets remains the source of truth. Typed requests are answered by
Gemini when an API key is configured.

## Install

Use Python 3.11 or later:

```sh
python -m pip install -e .
```

## Configure Google Sheets access with a personal account

For local development with your own Google account, use user OAuth through
Application Default Credentials (ADC). This lets the app read sheets that
your account can already view; you do not need to create or share the sheet
with a separate service account.

1. Create or choose a Google Cloud project and
   [enable the Google Sheets API](https://console.cloud.google.com/flows/enableapi?apiid=sheets.googleapis.com).
2. In Google Auth Platform, configure the OAuth consent screen. For a personal
   Google account, choose **External**, keep the app in **Testing**, and add
   your Google account as a test user.
3. Create an OAuth client ID of type **Desktop app** and download its JSON
   file somewhere **outside this repository**.
4. Install the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install)
   if it is not already installed. In the terminal, authorize ADC with the
   scopes required by `gcloud` and the app:

   ```sh
   gcloud auth application-default login \
     --client-id-file="/absolute/path/to/oauth-client.json" \
     --scopes="https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/spreadsheets.readonly"
   ```

5. In the browser window, sign in with the personal account that can view the
   spreadsheet and approve the requested access. The app itself requests the
   read-only Sheets scope.
6. Set the spreadsheet ID (the part of the sheet's URL between `/d/` and
   `/edit`). Either put it in a `.env` file in the repository root, which is
   git-ignored and loaded automatically by `python -m date_plan_concierge`:

   ```sh
   cp .env.example .env    # then edit .env
   chmod 600 .env
   ```

   or export it in your shell, which takes precedence over `.env`:

   ```sh
   export SPOTS_SPREADSHEET_ID="your-spreadsheet-id"
   ```

The OAuth client JSON is used during the login flow. `gcloud` stores the
resulting ADC credentials in your home directory, where the application finds
them automatically. Do not commit the OAuth JSON or ADC credentials. If
`GOOGLE_APPLICATION_CREDENTIALS` is set, it takes precedence over the local ADC
login; unset it when you intend to use these personal-account credentials.

The app requests only the `spreadsheets.readonly` scope. The online bot's
scheduled sync uses a service account instead (see "Running online"); a
personal login is enough for local use.

## Typed requests with Gemini

The bot can also read typed messages ("cheap cafe in BGC") using Google's
Gemini. This is optional; without a key the bot is buttons only and typed
messages get a pointer to `/find`.

1. Get a free API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Put it in `.env` as `GEMINI_API_KEY=...` (never commit it).
3. Optional settings: `GEMINI_MODEL` (default `gemini-3.5-flash-lite`),
   `GEMINI_MAX_PER_MINUTE` (default 10) and `GEMINI_MAX_PER_DAY` (default
   200), each a positive whole number.
4. Try it in the terminal, without Telegram, against the synced snapshot:

   ```sh
   python -m date_plan_concierge chat
   ```

   Type a request at the `> ` prompt; press Ctrl+D or Ctrl+C to quit.

Google's terms for the free tier: Google may use messages sent to Gemini to
improve its products and may have them reviewed by people, so don't type
anything personal. Users must be 18 or older. Serving users in the EEA, the
UK or Switzerland requires Gemini's paid tier. See `docs/features/ai-chat.md`.

## Sync and run benchmarks

From the repository root:

```sh
python -m date_plan_concierge sync
python -m date_plan_concierge benchmarks
```

The sync reads `Spot!A:R`, validates the complete response, and atomically
replaces `data/spots.sqlite3`. No database changes are made if the API read or
validation fails. Re-run `sync` to refresh the snapshot.

For a specific date:

```sh
python -m date_plan_concierge benchmarks --today 2026-12-05
```

The default date and weekend calculations use Asia/Manila. For offline
benchmarking, the CSV workflow remains available:

```sh
python -m date_plan_concierge /path/to/Spot.csv
```

## Run the Telegram bot

1. In Telegram, message [@BotFather](https://t.me/BotFather), send `/newbot`,
   and follow the prompts to receive a bot token.
2. Put the token in `.env` as `TELEGRAM_BOT_TOKEN=...` (see `.env.example`),
   or export it in your shell. Never commit it:

   ```sh
   export TELEGRAM_BOT_TOKEN="123456:your-token-here"
   ```

3. Make sure a snapshot exists, then start the bot:

   ```sh
   python -m date_plan_concierge sync
   python -m date_plan_concierge bot
   ```

People can reach the bot only while this process runs. Stop it with Ctrl+C.

For more details, see the [local prototype guide](docs/guides/run-local-prototype.md)
and [architecture notes](docs/architecture/local-prototype.md).

## Running online

The bot can run on Vercel (free, no credit card), with Upstash holding the
spot list and chat state and a GitHub Actions workflow copying the sheet
every 30 minutes. Follow
[docs/guides/deploy-vercel-upstash.md](docs/guides/deploy-vercel-upstash.md) once to set it up.

Two commands support it:

```sh
# Copy the sheet into Upstash (needs UPSTASH_REDIS_REST_URL and
# UPSTASH_REDIS_REST_TOKEN); plain `sync` still writes local SQLite.
python -m date_plan_concierge sync --to upstash

# Point Telegram at the deployment (needs TELEGRAM_WEBHOOK_SECRET, the same
# value as on Vercel), check it, or remove it to run `bot` locally again.
python -m date_plan_concierge webhook set https://<project>.vercel.app/api/telegram
python -m date_plan_concierge webhook info
python -m date_plan_concierge webhook delete
```

Telegram delivers to the webhook or to a local `bot` process, not both.

## Tests

```sh
python -m unittest
```
