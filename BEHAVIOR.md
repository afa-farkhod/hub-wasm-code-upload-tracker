## Behavior

- **Schedule:** every 15 minutes, set in `.github/workflows/hub-wasm-code-upload-tracker.yml`.
  GitHub may start scheduled runs a few minutes late under load. Can also run manually.
- **What is posted:** one message per new code upload, oldest first. Each upload is posted once.
- **No new uploads:** nothing is posted.
- **State:** the last reported code ID is kept in `state/last_code_id`. When it changes, the workflow
  commits it back to the repo as `github-actions[bot]`. To start over from the current latest code, delete the file;
  the next run saves the latest code ID and posts nothing.
- **Mainnet only:** before an endpoint is used, its chain-id must be `cosmoshub-4`, otherwise the next endpoint is tried.
- **Lagging endpoint:** if an endpoint reports a latest code ID lower than the saved one, nothing happens and the state never goes back.
- **Endpoint failover:** the endpoints are tried in order.
  - If an endpoint fails and a later one works, the run continues. A ⚠️ warning is posted only if `NOTIFY_ON_FAILOVER=true`
    (off by default, because the job runs 96 times a day).
  - If all endpoints fail, a ❌ error listing each failure is posted and the run is marked failed.
- **Telegram failures:** each send is retried and Telegram's rate limits are respected. If an HTML message is rejected,
  it is resent as plain text. If it still fails, the run stops there, the state is saved up to the last posted code,
  and a ❌ notice is posted. The remaining codes are retried on the next run, so nothing is lost.
  If the script crashes, or a workflow step fails before the script can report it,
  the last workflow step sends a ❌ notice with a link to the run.

## Message details

| Field                    | Source                                                                   |
|--------------------------|--------------------------------------------------------------------------|
| `code_id`, `creator`, `checksum`, `instantiate_permission` | `/cosmwasm/wasm/v1/code`               |
| `time`, `height`, `tx`, `memo` | tx search `store_code.code_id=<id>` (best effort)                  |

## Extra flags

- 🏛 The creator is the x/gov module account, so the code was stored through a governance proposal.
  These uploads have no normal transaction, so `tx: not found` is expected.
- 🚩 The transaction sender is different from the code's creator.

> [!IMPORTANT]
> **60-day inactivity rule:** GitHub turns off scheduled workflows in public repos after 60 days with
> no repository activity. State commits count as activity, but if there are no uploads for 60 days
> GitHub emails the repo owner first, and the workflow can be re-enabled in the Actions tab.
