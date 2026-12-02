## Setup

### 1. Create the Telegram bot and channel

1. In Telegram, open **@BotFather**, send `/newbot`, and follow the prompts. Copy the **bot token**. It looks like `123456789:AA...`
2. Create a channel. Public or private both work
3. Add the bot to the channel as an **administrator** with the **Post messages** permission
4. Get the **chat id**:
    - For a public channel, use `@your_channel_name`
    - For a private channel, post any message in the channel,
      then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and find `"chat":{"id":-100...}`.

### 2. Test locally (optional but recommended)

```bash
# Dry run: fetches live data and prints the last 3 uploads. No Telegram needed, state is not changed
DRY_RUN=1 START_FROM_CODE_ID=853 python3 code_upload_tracker.py

# Unit tests
python3 -m unittest discover -s tests -v

# Real post to your channel
cp env.example .env        # then edit .env
set -a && source .env && set +a
python3 code_upload_tracker.py
```

### 3. Add the secrets in GitHub

Go to **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret               | Value                        |
|----------------------|------------------------------|
| `TELEGRAM_BOT_TOKEN` | the token from BotFather     |
| `TELEGRAM_CHAT_ID`   | `-100...` or `@channel_name` |

Optional **Variables** go on the **Variables** tab:

| Variable                | Default                 |
|-------------------------|-------------------------|
| `COSMOS_REST_ENDPOINTS` | the built-in list       |
| `NOTIFY_ON_FAILOVER`    | `false`                 |

### 4. Allow the workflow to push state

The workflow commits `state/last_code_id` with the built-in `GITHUB_TOKEN`.
- **Settings → Actions → General → Workflow permissions** must allow write access,
  or keep the default and rely on `permissions: contents: write` in the workflow file.
- If `main` has branch protection that blocks direct pushes, allow `github-actions[bot]` to bypass it.

### 5. Run it once by hand

Go to the **Actions** tab, select **Cosmos Hub code upload tracker**, and click **Run workflow**.
- Tick *dry_run* and set *start_from_code_id* to e.g. `853` to preview messages in the log.
- Run again without *dry_run* and with *start_from_code_id* set to post real messages and move the state forward.

After that it runs every 15 minutes on its own.
