# Cosmos Hub Code Upload Tracker

This runs every 15 minutes as a GitHub Action. It checks **cosmoshub-4** (mainnet only) for new
CosmWasm code uploads (`/cosmwasm.wasm.v1.MsgStoreCode`) and posts each one to a Telegram channel.

## Why

Code upload on Cosmos Hub is currently open to everyone (`code_upload_access: Everybody`) and
costs only a normal transaction fee. Uploading code does not run anything
by itself, but it is the first step before a contract can be instantiated, so it is worth watching.

## How it works

Code IDs are a single counter that only goes up (1, 2, … 856, 857 …). Codes cannot be deleted and IDs
are never reused, so "any code ID higher than the last one reported" means a new upload.

1. Read the last reported code ID from `state/last_code_id`
2. Fetch the newest codes from `/cosmwasm/wasm/v1/code` and keep the ones with a higher ID
3. For each new code, look up the upload transaction (`store_code.code_id=<id>`) for time, height, hash and memo
4. Post one Telegram message per code, oldest first
5. Save the highest posted code ID; the workflow commits `state/last_code_id` back to the repo

## Example alert

```
📦 WasmCodeUploaded: CosmWasm code 856 was stored on Cosmos Hub

code_id: 856
creator: cosmos1kdm6y4yhrpswttaknr07tkrvrzsyu0yvjns89t
checksum: 8694C1EB0AF51AABCC2F718999B505BF45ADCCA9F930E64D96742987B331DC6C
instantiate_permission: AnyOfAddresses (cosmos1kdm6y4yhrpswttaknr07tkrvrzsyu0yvjns89t)
time: 2026-12-01 18:49:41 UTC
height: 34130369
tx: 3F21E1DCE0E970322CF78E7922A7EFBAB5A9A443690BA0D1FBECFD828D684A63

Creator | Mintscan tx | ping.pub tx
```

### About "RPC" vs REST

The tool uses the Cosmos SDK **REST (LCD) API** on public endpoints, which returns plain JSON.
Default public endpoints:

```
https://cosmos-rest.publicnode.com
https://rest.cosmos.directory/cosmoshub
https://cosmos-api.polkachu.com
https://rest-cosmoshub.ecostake.com
https://api.cosmos.nodestake.org
```

> [!NOTE]
> Can replace the list without editing code. Set the repository variable `COSMOS_REST_ENDPOINTS` to a comma-separated list.

See [BEHAVIOR.md](BEHAVIOR.md) for details and [SETUP.md](SETUP.md) for setup.
