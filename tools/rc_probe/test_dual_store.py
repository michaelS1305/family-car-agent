from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import unittest

import test_receiver
from receiver import Probe, PLAY_PLANS


class DualStoreTests(unittest.TestCase):
    setUp = test_receiver.ReceiverTests.setUp
    post = test_receiver.ReceiverTests.post
    rows = test_receiver.ReceiverTests.rows
    deliveries = test_receiver.ReceiverTests.deliveries

    def dual(self):
        self.app = Probe(self.path, "dev", *self.keys, play_app_id="google")

    def android(self, **changes):
        data = dict(self.event, app_id="google", store="PLAY_STORE",
                    product_id="fca_dev_plus_family_s:monthly")
        data.update(changes)
        return json.dumps({"event": data}).encode()

    def play(self):
        with closing(sqlite3.connect(self.app.play_path)) as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchall(), [("ok",)])
            return ([json.loads(x[0]) for x in db.execute("select facts from observations")],
                    db.execute("select * from deliveries").fetchall())

    def test_no_google_by_default(self):
        self.assertEqual(self.post(raw=self.android()), 403)
        self.assertFalse(self.app.play_path.exists())

    def test_restart_and_legacy_evidence(self):
        self.assertEqual(self.post(), 200)
        old = self.rows(), self.deliveries()
        self.dual()
        self.assertEqual(self.post(raw=self.android()), 200)
        self.dual()
        self.assertEqual(old, (self.rows(), self.deliveries()))
        facts, deliveries = self.play()
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(facts[0]["app_user_id"], json.loads(old[0][0][1])["app_user_id"])
        self.assertEqual(facts[0]["store"], "PLAY_STORE")

    def test_interleaved_redelivery(self):
        self.dual()
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda i: self.post(raw=self.android() if i%2 else None),
                                    range(12)))
        self.assertEqual(results, [200]*12)
        g, d = self.play()
        self.assertEqual((len(self.rows()), len(self.deliveries()), len(g), len(d)), (1,6,1,6))

    def test_crossed_config(self):
        for app in ("", "dev", " "):
            with self.assertRaises(ValueError):
                Probe(self.path, "dev", *self.keys, play_app_id=app)
        self.dual()
        with self.assertRaises(ValueError):
            Probe(self.path, "dev", *self.keys, play_app_id="other")
        with self.assertRaises(ValueError):
            Probe(self.path, "dev", *self.keys, play_app_id="google", fail_initial_for="x")

    def test_misrouted_and_production(self):
        self.dual()
        for kw in [dict(app_id="dev"), dict(store="APP_STORE"), dict(store=None),
                   dict(app_id="unknown"), dict(environment="PRODUCTION"),
                   dict(type="TRANSFER",store="APP_STORE"), dict(type="TEST",app_id=None)]:
            self.assertEqual(self.post(raw=self.android(**kw)),403)
        self.assertFalse(self.rows())
        self.assertEqual(self.play(), ([],[]))

    def test_auth_and_time(self):
        self.dual()
        for args in [dict(offset=-400),dict(wrong_key=True),dict(auth=b""),dict(alter=True)]:
            self.assertEqual(self.post(raw=self.android(),**args),401)
        self.assertEqual(self.play(), ([],[]))

    def test_change_and_minimization(self):
        self.dual()
        for key in PLAY_PLANS:
            self.assertEqual(self.post(raw=self.android(type="PRODUCT_CHANGE",id=key,
                new_product_id=key, purchase_token="danger", offer_code="unsafe")),200)
        facts, _ = self.play()
        self.assertEqual({x["new_product_id"] for x in facts},set(PLAY_PLANS.values()))
        for x in facts:
            self.assertEqual(x["new_product_id_base_plan"],"monthly")
            self.assertEqual(x["type"],"PRODUCT_CHANGE")
        for marker in ("danger","unsafe","private","sensitive","subscriber_attributes"):
            self.assertNotIn(marker,str(facts))

    def test_unrecognized_not_mapped(self):
        self.dual()
        for product in ("fca_dev_plus_personal", "fca_dev_plus_personal:annual",
                        "fca_dev_plus_family_s_monthly"):
            self.assertEqual(self.post(raw=self.android(id=product, product_id=product)),200)
        facts, _ = self.play()
        self.assertEqual(len(facts),3)
        for x in facts:
            self.assertIsNone(x["product_id"])
            self.assertFalse(x["product_id_mapped"])

    def test_pause(self):
        self.dual()
        self.assertEqual(self.post(raw=self.android(type="SUBSCRIPTION_PAUSED",
                                                   auto_resume_at_ms=789)),200)
        facts, _ = self.play()
        self.assertEqual(facts[0]["auto_resume_at_ms"],789)
        self.assertEqual(facts[0]["type"],"SUBSCRIPTION_PAUSED")
