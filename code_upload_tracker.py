#!/usr/bin/env python3
"""
Cosmos Hub (cosmoshub-4, mainnet only) CosmWasm code upload tracker

Code IDs are assigned sequentially, so the tracker keeps the highest code ID it
has already reported in STATE_FILE and posts every code with a higher ID to Telegram
The workflow commits the updated state file back to the repo
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Public Cosmos Hub REST (LCD) endpoints, tried in order
# Override with COSMOS_REST_ENDPOINTS env variable / GitHub variable
DEFAULT_ENDPOINTS = [
    "https://cosmos-rest.publicnode.com",
    "https://rest.cosmos.directory/cosmoshub",
    "https://cosmos-api.polkachu.com",
    "https://rest-cosmoshub.ecostake.com",
    "https://api.cosmos.nodestake.org",
]

# Mainnet only: every endpoint must report this chain-id before it is used
CHAIN_ID = "cosmoshub-4"

PAGE_LIMIT = 50
# Safety cap on how many pages are walked back in one run (PAGE_LIMIT * MAX_PAGES codes)
MAX_PAGES = 20

CODES_PATH = "/cosmwasm/wasm/v1/code"
NODE_INFO_PATH = "/cosmos/base/tendermint/v1beta1/node_info"
TX_SEARCH_PATH = "/cosmos/tx/v1beta1/txs"

# x/gov module account on cosmoshub-4.
# Codes stored through governance proposal have this address as creator
GOV_MODULE_ADDRESS = "cosmos10d07y265gmmuvt4z0w9aw880jnsr700j6zn9kn"

MINTSCAN_TX_URL = "https://www.mintscan.io/cosmos/tx/{hash}"
PINGPUB_TX_URL = "https://ping.pub/cosmos/tx/{hash}"
MINTSCAN_ACCOUNT_URL = "https://www.mintscan.io/cosmos/address/{addr}"

TELEGRAM_MAX_CHARS = 4096
USER_AGENT = "cosmoshub-wasm-code-upload-tracker/1.0"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "y", "on")

def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC] {msg}", flush=True)

def http_get_json(url: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
    return json.loads(body)

def http_post_json(url: str, payload: dict, timeout: float) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error_code": e.code, "description": str(e)}

def fmt_time(value: str | None) -> str:
    if not value:
        return "-"
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return value
    if not dt.tzinfo:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

def esc(s: str) -> str:
    return html.escape(s or "", quote=False)

def truncate(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def read_state(path: str) -> int | None:
    try:
        with open(path) as f:
            raw = f.read().strip()
    except FileNotFoundError:
        return None
    return int(raw) if raw else None

def write_state(path: str, code_id: int) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(f"{code_id}\n")
    os.replace(tmp, path)

# ---------------------------------------------------------------------------
# Fetching with failover
# ---------------------------------------------------------------------------

@dataclass
class FetchResult:
    codes: list[dict] | None = None      # new codes, ascending by code_id
    latest_id: int | None = None         # highest code_id on chain
    endpoint: str | None = None
    errors: list[tuple[str, str]] = field(default_factory=list)

def codes_page_url(ep: str, next_key: str | None) -> str:
    params = {"pagination.reverse": "true", "pagination.limit": str(PAGE_LIMIT)}
    if next_key:
        params["pagination.key"] = next_key
    return f"{ep}{CODES_PATH}?{urllib.parse.urlencode(params)}"

def fetch_codes_since(ep: str, last_id: int | None, timeout: float) -> tuple[list[dict], int | None]:
    """
    Walk the code list newest → oldest until reaching last_id
    Returns (codes with code_id > last_id ascending, latest code_id on chain)
    With last_id None only the first page is read (bootstrap)
    """
    found: list[dict] = []
    latest: int | None = None
    next_key: str | None = None
    for _ in range(MAX_PAGES):
        data = http_get_json(codes_page_url(ep, next_key), timeout)
        if "code_infos" not in data:
            raise RuntimeError(f"unexpected response: {truncate(json.dumps(data), 200)}")
        infos = data["code_infos"] or []
        reached = False
        for c in infos:
            cid = int(c["code_id"])
            if latest is None or cid > latest:
                latest = cid
            if last_id is None or cid <= last_id:
                reached = True
                continue
            found.append(c)
        next_key = (data.get("pagination") or {}).get("next_key")
        if reached or not next_key or not infos:
            break
    else:
        if found:
            log(f"WARNING: stopped after {MAX_PAGES} pages; codes {last_id + 1}..{min(int(c['code_id']) for c in found) - 1} are skipped")
    found.sort(key=lambda c: int(c["code_id"]))
    return found, latest

def fetch(endpoints: list[str], last_id: int | None, timeout: float) -> FetchResult:
    result = FetchResult()
    for ep in endpoints:
        ep = ep.rstrip("/")
        try:
            info = http_get_json(ep + NODE_INFO_PATH, timeout)
            network = (info.get("default_node_info") or {}).get("network")
            if network != CHAIN_ID:
                raise RuntimeError(f"wrong chain id: expected {CHAIN_ID}, got {network!r}")
            codes, latest = fetch_codes_since(ep, last_id, timeout)
            result.codes, result.latest_id, result.endpoint = codes, latest, ep
            log(f"OK   {ep} - latest code_id={latest}, new={len(codes)}")
            return result
        except Exception as e:  # noqa: BLE001 - any failure → try next endpoint
            err = f"{type(e).__name__}: {truncate(str(e), 200)}"
            log(f"FAIL {ep} - {err}")
            result.errors.append((ep, err))
    return result

def find_store_tx(endpoints: list[str], code_id: int | str, timeout: float) -> dict | None:
    """
    Best-effort lookup of the tx that stored the code. Returns small dict
    (txhash, height, timestamp, memo, sender, code) or None
    Codes stored via governance proposal have no matching tx (the event is emitted at EndBlock)
    """
    query = urllib.parse.urlencode({"query": f"store_code.code_id={code_id}", "pagination.limit": "1"})
    for ep in endpoints:
        ep = ep.rstrip("/")
        try:
            data = http_get_json(f"{ep}{TX_SEARCH_PATH}?{query}", timeout)
            txs = data.get("tx_responses") or []
            if not txs:
                return None
            tx = txs[0]
            body = (tx.get("tx") or {}).get("body") or {}
            sender = next((m.get("sender") for m in body.get("messages") or [] if m.get("sender")), None)
            return {
                "txhash": tx.get("txhash"),
                "height": tx.get("height"),
                "timestamp": tx.get("timestamp"),
                "memo": body.get("memo") or "",
                "sender": sender,
                "code": tx.get("code", 0),
            }
        except Exception as e:  # noqa: BLE001
            log(f"tx lookup for code {code_id} failed on {ep}: {type(e).__name__}: {truncate(str(e), 150)}")
    return None

# ---------------------------------------------------------------------------
# Message
# ---------------------------------------------------------------------------

def fmt_permission(perm: dict | None) -> str:
    if not perm:
        return "-"
    p = perm.get("permission", "?")
    addrs = perm.get("addresses") or []
    return f"{p} ({', '.join(addrs)})" if addrs else p

def build_message(code: dict, tx: dict | None) -> str:
    cid = code.get("code_id", "?")
    creator = code.get("creator", "")
    lines: list[str] = []
    lines.append(f"📦 <b>WasmCodeUploaded:</b> CosmWasm code <b>{esc(str(cid))}</b> was stored on Cosmos Hub")
    lines.append("")
    if creator == GOV_MODULE_ADDRESS:
        lines.append("🏛 Stored via governance proposal")
        lines.append("")
    lines.append(f"<b>code_id:</b> {esc(str(cid))}")
    lines.append(f"<b>creator:</b> <code>{esc(creator)}</code>")
    lines.append(f"<b>checksum:</b> <code>{esc(code.get('data_hash', ''))}</code>")
    lines.append(f"<b>instantiate_permission:</b> {esc(fmt_permission(code.get('instantiate_permission')))}")
    if tx:
        lines.append(f"<b>time:</b> {fmt_time(tx.get('timestamp'))}")
        lines.append(f"<b>height:</b> {esc(str(tx.get('height', '-')))}")
        lines.append(f"<b>tx:</b> <code>{esc(tx.get('txhash', ''))}</code>")
        if tx.get("sender") and tx["sender"] != creator:
            lines.append(f"🚩 tx sender <code>{esc(tx['sender'])}</code> differs from creator")
        if tx.get("memo"):
            lines.append(f"<b>memo:</b> {esc(truncate(tx['memo'], 300))}")
    else:
        lines.append("<b>tx:</b> not found")
    lines.append("")
    links = [f'<a href="{MINTSCAN_ACCOUNT_URL.format(addr=creator)}">Creator</a>']
    if tx and tx.get("txhash"):
        links.append(f'<a href="{MINTSCAN_TX_URL.format(hash=tx["txhash"])}">Mintscan tx</a>')
        links.append(f'<a href="{PINGPUB_TX_URL.format(hash=tx["txhash"])}">ping.pub tx</a>')
    lines.append(" | ".join(links))
    msg = "\n".join(lines)
    if len(msg) > TELEGRAM_MAX_CHARS:
        msg = msg[: TELEGRAM_MAX_CHARS - 20] + "\n…(truncated)"
    return msg

# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------

class Notifier:
    def __init__(self, token: str | None, chat_id: str | None, dry_run: bool, timeout: float):
        self.token = token
        self.chat_id = chat_id
        self.dry_run = dry_run
        self.timeout = timeout

    def send(self, text: str, html_mode: bool = True, retries: int = 3) -> tuple[bool, str]:
        if self.dry_run:
            print("\n" + "=" * 70 + "\n" + text + "\n" + "=" * 70, flush=True)
            return True, "dry-run"
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        payload = {"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True}
        if html_mode:
            payload["parse_mode"] = "HTML"
        last_err = ""
        for attempt in range(1, retries + 1):
            try:
                resp = http_post_json(url, payload, self.timeout)
                if resp.get("ok"):
                    return True, ""
                last_err = f"{resp.get('error_code')}: {resp.get('description')}"
                retry_after = (resp.get("parameters") or {}).get("retry_after")
                if retry_after:
                    time.sleep(min(int(retry_after) + 1, 60))
                    continue
                if resp.get("error_code") in (400, 401, 403, 404):
                    break
            except Exception as e:  # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
            time.sleep(2 * attempt)
        if self.token:
            last_err = last_err.replace(self.token, "***")
        return False, last_err

def write_notified_marker() -> None:
    path = os.getenv("NOTIFIED_MARKER_FILE")
    if path:
        try:
            with open(path, "w") as f:
                f.write("1")
        except OSError:
            pass

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run_url() -> str:
    server = os.getenv("GITHUB_SERVER_URL")
    repo = os.getenv("GITHUB_REPOSITORY")
    run_id = os.getenv("GITHUB_RUN_ID")
    if server and repo and run_id:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return ""

def main() -> int:
    dry_run = env_bool("DRY_RUN", False)
    timeout = float(os.getenv("REQUEST_TIMEOUT", "30"))
    state_file = os.getenv("STATE_FILE", "").strip() or "state/last_code_id"
    notify_failover = env_bool("NOTIFY_ON_FAILOVER", False)
    endpoints_env = os.getenv("COSMOS_REST_ENDPOINTS", "").strip()
    endpoints = [e.strip() for e in endpoints_env.split(",") if e.strip()] or DEFAULT_ENDPOINTS
    # START_FROM_CODE_ID: report codes with id > this, ignoring the state file
    # (e.g. START_FROM_CODE_ID=853 with DRY_RUN=1 to preview the last 3 uploads)
    start_from = os.getenv("START_FROM_CODE_ID", "").strip()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not dry_run and (not token or not chat_id):
        log("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set (or use DRY_RUN=1).")
        return 1

    notifier = Notifier(token, chat_id, dry_run, timeout)
    link = run_url()
    footer = f"\nRun: {link}" if link else ""

    def report_error(text: str) -> None:
        ok, err = notifier.send(text, html_mode=False)
        if ok:
            write_notified_marker()
        else:
            log(f"ERROR: could not deliver error notice to Telegram: {err}")

    try:
        last_id = int(start_from) if start_from else read_state(state_file)
        log(f"Checking {CHAIN_ID} via {len(endpoints)} endpoint(s); last reported code_id={last_id}")

        res = fetch(endpoints, last_id, timeout)
        if res.codes is None:
            details = "\n".join(f"- {ep}: {err}" for ep, err in res.errors)
            report_error(f"❌ Cosmos Hub code upload tracker: ALL endpoints failed - uploads NOT checked.\n\n{details}{footer}")
            return 1

        if res.errors and notify_failover:
            details = "\n".join(f"- {ep}: {err}" for ep, err in res.errors)
            report_error(f"⚠️ Cosmos Hub code upload tracker: endpoint failover happened (data fetched from {res.endpoint}).\n\n{details}{footer}")

        if last_id is None:
            # First run with no state: start tracking from the current latest code, don't flood the channel
            if res.latest_id is None:
                log("No codes on chain?! Not writing state")
                return 1
            if not dry_run:
                write_state(state_file, res.latest_id)
            log(f"Bootstrap: no state, starting from latest code_id={res.latest_id}")
            return 0

        if res.latest_id is not None and res.latest_id < last_id:
            log(f"WARNING: endpoint latest code_id={res.latest_id} < state {last_id} (lagging node?) - nothing to do")
            return 0

        if not res.codes:
            log("No new code uploads")
            return 0

        posted_up_to = last_id
        failures: list[tuple[str, str]] = []
        for code in res.codes:
            cid = int(code["code_id"])
            tx = find_store_tx([res.endpoint] + [e for e in endpoints if e.rstrip("/") != res.endpoint], cid, timeout)
            msg = build_message(code, tx)
            ok, err = notifier.send(msg)
            if not ok:
                log(f"Telegram HTML send failed for code {cid}: {err} - retrying as plain text")
                plain = html.unescape(re.sub(r"<[^>]+>", "", msg))
                ok, err2 = notifier.send(plain, html_mode=False)
                if not ok:
                    failures.append((str(cid), f"{err} / {err2}"))
                    break  # keep order: retry this and later codes next run
            log(f"Posted code {cid}")
            posted_up_to = cid
            time.sleep(1)

        if not dry_run and posted_up_to != last_id:
            write_state(state_file, posted_up_to)
            log(f"State updated: last reported code_id={posted_up_to}")

        if failures:
            details = "\n".join(f"- code {cid}: {err}" for cid, err in failures)
            report_error(f"❌ Cosmos Hub code upload tracker: failed to post to Telegram; will retry next run.\n\n{details}{footer}")
            return 1

        log(f"Done - posted {len(res.codes)} code upload(s)")
        return 0

    except Exception as e:  # noqa: BLE001
        log(f"UNEXPECTED ERROR: {type(e).__name__}: {e}")
        report_error(f"❌ Cosmos Hub code upload tracker crashed: {type(e).__name__}: {truncate(str(e), 500)}{footer}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
