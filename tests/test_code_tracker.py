"""
offline unit tests: python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import code_upload_tracker as ct  # noqa: E402

EP = "https://rest.example"


def code(cid, creator="cosmos1creator", perm=None):
    return {
        "code_id": str(cid),
        "creator": creator,
        "data_hash": f"HASH{cid}",
        "instantiate_permission": perm or {"permission": "Everybody", "addresses": []},
    }


def fake_chain(latest, page_limit=3, network="cosmoshub-4"):
    """
    Fake REST server: codes 1..latest, newest first, paginated by page_limit
    pagination.key is simply the next code_id to return.
    """
    def get(url, timeout):
        if url.endswith(ct.NODE_INFO_PATH):
            return {"default_node_info": {"network": network}}
        if ct.CODES_PATH in url:
            q = ct.urllib.parse.parse_qs(ct.urllib.parse.urlparse(url).query)
            start = int(q.get("pagination.key", [latest])[0])
            ids = list(range(start, max(start - page_limit, 0), -1))
            nxt = ids[-1] - 1 if ids and ids[-1] > 1 else None
            return {"code_infos": [code(i) for i in ids], "pagination": {"next_key": str(nxt) if nxt else None}}
        if ct.TX_SEARCH_PATH in url:
            return {"tx_responses": [{
                "txhash": "ABC", "height": "100", "timestamp": "2026-12-01T18:49:41Z", "code": 0,
                "tx": {"body": {"memo": "hi", "messages": [{"@type": "/cosmwasm.wasm.v1.MsgStoreCode",
                                                            "sender": "cosmos1creator"}]}},
            }]}
        raise AssertionError(url)
    return get


class TestFetch(unittest.TestCase):
    def test_walks_pages_until_last_seen(self):
        with mock.patch.object(ct, "http_get_json", fake_chain(20, page_limit=3)):
            found, latest = ct.fetch_codes_since(EP, 13, timeout=1)
        self.assertEqual(latest, 20)
        self.assertEqual([int(c["code_id"]) for c in found], list(range(14, 21)))

    def test_nothing_new(self):
        with mock.patch.object(ct, "http_get_json", fake_chain(20)):
            found, latest = ct.fetch_codes_since(EP, 20, timeout=1)
        self.assertEqual((found, latest), ([], 20))

    def test_bootstrap_reads_one_page(self):
        calls = []
        base = fake_chain(20)
        def get(url, timeout):
            calls.append(url)
            return base(url, timeout)
        with mock.patch.object(ct, "http_get_json", get):
            found, latest = ct.fetch_codes_since(EP, None, timeout=1)
        self.assertEqual((found, latest, len(calls)), ([], 20, 1))

    def test_wrong_chain_fails_over(self):
        good = fake_chain(5)
        def get(url, timeout):
            if url.startswith("https://testnet") and url.endswith(ct.NODE_INFO_PATH):
                return {"default_node_info": {"network": "theta-testnet-001"}}
            return good(url, timeout)
        with mock.patch.object(ct, "http_get_json", get):
            res = ct.fetch(["https://testnet", EP], 3, timeout=1)
        self.assertEqual(res.endpoint, EP)
        self.assertEqual(len(res.errors), 1)
        self.assertIn("wrong chain id", res.errors[0][1])
        self.assertEqual([c["code_id"] for c in res.codes], ["4", "5"])

class TestMessage(unittest.TestCase):
    def test_message_contents(self):
        tx = {"txhash": "ABC", "height": "100", "timestamp": "2026-12-01T18:49:41Z", "memo": "<x>", "sender": "cosmos1creator"}
        msg = ct.build_message(code(856, perm={"permission": "AnyOfAddresses", "addresses": ["cosmos1a"]}), tx)
        self.assertIn("CosmWasm code <b>856</b>", msg)
        self.assertIn("AnyOfAddresses (cosmos1a)", msg)
        self.assertIn("2026-12-01 18:49:41 UTC", msg)
        self.assertIn("&lt;x&gt;", msg)  # memo is escaped
        self.assertIn("mintscan.io/cosmos/tx/ABC", msg)
        self.assertNotIn("🚩", msg)

    def test_gov_and_no_tx(self):
        msg = ct.build_message(code(9, creator=ct.GOV_MODULE_ADDRESS), None)
        self.assertIn("governance", msg)
        self.assertIn("tx:</b> not found", msg)

    def test_sender_mismatch_flag(self):
        msg = ct.build_message(code(9), {"txhash": "A", "sender": "cosmos1other"})
        self.assertIn("🚩", msg)


class TestMain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state", "last_code_id")
        self.env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c", "STATE_FILE": self.state,
                    "COSMOS_REST_ENDPOINTS": EP, "DRY_RUN": "0", "START_FROM_CODE_ID": ""}
        self.sleep = mock.patch.object(ct.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        self.tmp.cleanup()

    def run_main(self, latest, send):
        with mock.patch.dict(os.environ, self.env), \
             mock.patch.object(ct, "http_get_json", fake_chain(latest)), \
             mock.patch.object(ct.Notifier, "send", send):
            return ct.main()

    def test_bootstrap_writes_latest_and_posts_nothing(self):
        send = mock.Mock(return_value=(True, ""))
        self.assertEqual(self.run_main(10, send), 0)
        self.assertEqual(ct.read_state(self.state), 10)
        send.assert_not_called()

    def test_posts_new_codes_and_advances_state(self):
        ct.write_state(self.state, 7)
        send = mock.Mock(return_value=(True, ""))
        self.assertEqual(self.run_main(10, send), 0)
        self.assertEqual(send.call_count, 3)
        self.assertEqual(ct.read_state(self.state), 10)

    def test_send_failure_keeps_unposted_codes(self):
        ct.write_state(self.state, 7)
        posted = []
        def send(_self, text, html_mode=True, retries=3):
            if "code <b>9</b>" in text or "code 9 " in text:
                return False, "boom"
            posted.append(text)
            return True, ""
        self.assertEqual(self.run_main(10, send), 1)
        self.assertEqual(ct.read_state(self.state), 8)  # 9 and 10 are retried next run

    def test_lagging_node_does_not_rewind(self):
        ct.write_state(self.state, 12)
        send = mock.Mock(return_value=(True, ""))
        self.assertEqual(self.run_main(10, send), 0)
        self.assertEqual(ct.read_state(self.state), 12)
        send.assert_not_called()

    def test_dry_run_does_not_touch_state(self):
        ct.write_state(self.state, 7)
        self.env.update(DRY_RUN="1", TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID="")
        with mock.patch.dict(os.environ, self.env), \
             mock.patch.object(ct, "http_get_json", fake_chain(10)), \
             mock.patch("builtins.print"):
            self.assertEqual(ct.main(), 0)
        self.assertEqual(ct.read_state(self.state), 7)

if __name__ == "__main__":
    unittest.main()
