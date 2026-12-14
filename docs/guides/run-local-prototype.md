# Run and Sync the Local Prototype

Status: In-Progress
Last Updated: 2026-12-14

## Requirements

- Python 3.11 or later
- A Google Cloud project with the Google Sheets API enabled (for API sync)

Install the project and its Google API dependencies from the repository root:

```sh
python -m pip install -e .
```

## Configure a personal Google account

For a local test using your own Google account, authorize user OAuth through
Application Default Credentials (ADC). The account you sign in with must
already have permission to view the spreadsheet.

1. Create or choose a Google Cloud project and enable the
   [Google Sheets API](https://console.cloud.google.com/flows/enableapi?apiid=sheets.googleapis.com).
2. In Google Auth Platform, configure the consent screen. Choose **External**
   for a personal Google account, leave the app in **Testing**, and add your
   account as a test user.
3. Create an OAuth client ID with application type **Desktop app**. Download
   its JSON file outside the repository.
4. Install the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install)
   if needed, then run:

   ```sh
   gcloud auth application-default login \
     --client-id-file="/absolute/path/to/oauth-client.json" \
     --scopes="https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/spreadsheets.readonly"
   ```

5. Complete the browser sign-in with the Google account that can view the
   sheet and approve the requested access. The app itself requests the
   read-only Sheets scope. This creates local ADC credentials
   under your home directory; the app discovers them without a credentials
   path.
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

The OAuth client JSON and generated ADC file must stay out of source control.
Do not set `GOOGLE_APPLICATION_CREDENTIALS` for this login method; if it is
already set, unset it so ADC uses the user login instead.

The app requests only the Sheets read-only scope. A service account is another
option, mainly for a hosted bot, but it is not required for this personal
local test.

## Sync and query

```sh
python -m date_plan_concierge sync
python -m date_plan_concierge benchmarks
```

The first command reads the `Spot` tab and replaces `data/spots.sqlite3` with
a validated snapshot. The database is local and ignored by Git. Run `sync`
again whenever you want to refresh it. The benchmark command asks for the
budget basis (per item, per person, or per group). Add new listings as rows in
the Google Sheet's `Spot` tab, then run `sync` again to refresh the local
snapshot. New rows must follow the existing columns and validation rules.

Pass a spreadsheet ID explicitly if you do not want to set the environment
variable:

```sh
python -m date_plan_concierge sync --spreadsheet-id "your-spreadsheet-id"
```

To run benchmarks against a specific date:

```sh
python -m date_plan_concierge benchmarks --today 2026-12-05
```

The default date is determined in Asia/Manila. “This weekend” means the
Saturday and Sunday calculated from that date.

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

## Running online

The bot can run on Vercel (free, no credit card), with Upstash holding the
spot list and chat state and a GitHub Actions workflow copying the sheet
every 30 minutes. Follow
[the deployment guide](deploy-vercel-upstash.md) once to set it up.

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

## CSV fallback

For offline testing, export the `Spot` tab as CSV and run:

```sh
python -m date_plan_concierge /path/to/Spot.csv --today 2026-12-05
```

## Tests

Run all unit tests from the repository root:

```sh
python -m unittest
```

## Input and output notes

- The sync uses the API in read-only mode; the program never edits the sheet.
- The parser accepts comma-formatted numeric values such as `2,499`.
- Invalid rows or API failures produce an error. Because validation happens
  before the SQLite transaction, failed syncs do not replace the last good
  snapshot.
- The script reports possibilities and missing evidence explicitly; it does
  not look up live hours, distance, prices, or event announcements.
