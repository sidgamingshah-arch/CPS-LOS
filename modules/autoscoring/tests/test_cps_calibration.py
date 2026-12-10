"""The CPS calibration package: a published revision's grade scale and PDs.

CPS (config-service) pulls this package server-to-server to land an INACTIVE,
UNSIGNED RATING_PD_MAP draft that two named CPS humans must sign. So the route
has three duties, each tested here:

  * tell the truth -- the PDs, hashes and authors are the revision's own, a
    scale without PDs says so (publishes_pd false), a superseded revision says
    so and names its successor;
  * write nothing -- no row, no config.* audit event;
  * be reachable at analyst role and no lower, and refuse a draft.
"""
import hashlib
import json
import os
import sys
import threading
import unittest

from tests.helpers import ROOT, TEST_PASSWORD, ApiClient, raw_config, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import auth, config_service, db, server   # noqa: E402
from api.service import NotFound, ServiceError      # noqa: E402
from config.loader import config_hash               # noqa: E402
from seed_db import seed                            # noqa: E402

NOW = "2026-08-27T09:00:00Z"
SME_PATH = os.path.join(ROOT, "config", "models", "sme_manufacturing_v1.json")


def _fresh_db(name):
    path = os.path.join(ROOT, "var", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    return db.open_db(path)


def _count(conn, table):
    return db.one(conn, "SELECT COUNT(*) AS n FROM %s" % table)["n"]


def _digest(grades):
    canon = [{"grade": g["grade"], "pd": g["pd"]} for g in grades]
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


class ServiceLevel(unittest.TestCase):
    def setUp(self):
        self.conn = _fresh_db("test_cps_calibration_%s.db" % self._testMethodName)
        self.raw = raw_config()
        self.r1 = config_service.seed_from_file(self.conn, "CORP_V1", self.raw, NOW)

    def tearDown(self):
        self.conn.close()

    def test_the_corp_v1_package_is_the_files_scale_verbatim(self):
        pkg = config_service.cps_calibration(self.conn, "CORP_V1", self.r1["id"])
        self.assertEqual(pkg["kind"], "cps-calibration")
        self.assertEqual(pkg["package_version"], 1)
        self.assertEqual(pkg["revision_id"], self.r1["id"])
        self.assertEqual(pkg["revision"], 1)
        self.assertEqual(pkg["status"], "published")
        self.assertEqual(pkg["config_hash"], config_hash(self.raw))
        self.assertEqual(pkg["config_hash"], self.r1["config_hash"])
        self.assertTrue(pkg["publishes_pd"])
        self.assertFalse(pkg["superseded"])
        self.assertIsNone(pkg["superseded_by"])
        self.assertEqual(pkg["latest_published_revision_id"], self.r1["id"])
        expected = [(g["grade"], float(g["pd"])) for g in self.raw["rating_scale"]["grades"]]
        self.assertEqual([(g["grade"], g["pd"]) for g in pkg["grade_scale"]], expected)
        self.assertEqual(len(pkg["grade_scale"]), 8)
        self.assertEqual([g["grade"] for g in pkg["grade_scale"]],
                         ["AAA", "AA", "A", "BBB", "BB", "B", "C", "D"])
        self.assertEqual(pkg["created_by"], "config")
        self.assertEqual(pkg["published_by"], "config")
        self.assertEqual(pkg["entity_types"], ["corporate"])
        self.assertEqual(pkg["calibration_hash"], _digest(pkg["grade_scale"]))
        self.assertEqual(pkg["latest_published_calibration_hash"], pkg["calibration_hash"])

    def test_two_reads_are_identical(self):
        a = config_service.cps_calibration(self.conn, "CORP_V1", self.r1["id"])
        b = config_service.cps_calibration(self.conn, "CORP_V1", self.r1["id"])
        self.assertEqual(a, b)

    def test_it_writes_nothing(self):
        rows, audits = _count(self.conn, "model_config"), _count(self.conn, "audit_event")
        before = db.one(self.conn, "SELECT config_json FROM model_config WHERE id = ?",
                        (self.r1["id"],))["config_json"]
        config_service.cps_calibration(self.conn, "CORP_V1", self.r1["id"])
        self.assertEqual(_count(self.conn, "model_config"), rows)
        self.assertEqual(_count(self.conn, "audit_event"), audits)
        after = db.one(self.conn, "SELECT config_json FROM model_config WHERE id = ?",
                       (self.r1["id"],))["config_json"]
        self.assertEqual(before, after)

    def test_a_draft_is_refused_409_not_published(self):
        draft = config_service._insert(self.conn, "CORP_V1", dict(self.raw), status="draft",
                                       revision=2, source="workbook", notes="probe draft",
                                       actor="head.b", now=NOW)
        with self.assertRaises(ServiceError) as cm:
            config_service.cps_calibration(self.conn, "CORP_V1", draft["id"])
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(cm.exception.code, "not_published")

    def test_a_later_publish_supersedes_and_names_its_successor(self):
        r2 = config_service._insert(self.conn, "CORP_V1", dict(self.raw), status="published",
                                    revision=2, source="workbook", notes="r2",
                                    actor="head.b", now=NOW, publish_now=True)
        old = config_service.cps_calibration(self.conn, "CORP_V1", self.r1["id"])
        self.assertTrue(old["superseded"])
        self.assertEqual(old["superseded_by"], r2["id"])
        self.assertEqual(old["latest_published_revision_id"], r2["id"])
        # The PDs did not move, and the package says so.
        self.assertEqual(old["latest_published_calibration_hash"], old["calibration_hash"])
        new = config_service.cps_calibration(self.conn, "CORP_V1", r2["id"])
        self.assertFalse(new["superseded"])
        self.assertIsNone(new["superseded_by"])
        self.assertEqual(new["created_by"], "head.b")
        self.assertEqual(new["published_by"], "head.b")

    def test_unknown_or_other_models_revision_is_404(self):
        with self.assertRaises(NotFound):
            config_service.cps_calibration(self.conn, "CORP_V1", "MCFG-nope")
        with self.assertRaises(NotFound):
            config_service.cps_calibration(self.conn, "SME_MANUFACTURING_V1", self.r1["id"])

    def test_a_scale_without_pds_is_served_truthfully(self):
        with open(SME_PATH, encoding="utf-8") as fh:
            sme = json.load(fh)
        r = config_service.seed_from_file(self.conn, "SME_MANUFACTURING_V1", sme, NOW)
        pkg = config_service.cps_calibration(self.conn, "SME_MANUFACTURING_V1", r["id"])
        self.assertFalse(pkg["publishes_pd"])
        self.assertEqual(len(pkg["grade_scale"]), 13)
        self.assertTrue(all(g["pd"] is None for g in pkg["grade_scale"]))
        self.assertEqual(pkg["calibration_hash"], _digest(pkg["grade_scale"]))


class OverHttp(unittest.TestCase):
    """The router's role check, the same one every config read gets."""

    EMBEDDED = False

    @classmethod
    def setUpClass(cls):
        name = "test_cps_calibration_http%s.db" % ("_embedded" if cls.EMBEDDED else "")
        cls.db_path = os.path.join(ROOT, "var", name)
        conn = _fresh_db(name)
        seed(conn)
        seed_users(conn)
        if auth.by_username(conn, "approver.only") is None:
            auth.create_user(conn, "approver.only", TEST_PASSWORD, ["approver"], created_by="tests")
        cls.r1 = config_service.published(conn, "CORP_V1")
        conn.close()
        auth.reset_throttle()
        if cls.EMBEDDED:
            server.set_cps_embedded()
        else:
            server.clear_cps_embedded()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.path = "/api/models/CORP_V1/config/%s/cps-calibration" % cls.r1["id"]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.clear_cps_embedded()


class StandaloneHttp(OverHttp):
    def test_an_analyst_reads_it(self):
        status, body = ApiClient(self.port, "analyst.a").call("GET", self.path)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["revision_id"], self.r1["id"])
        self.assertTrue(body["publishes_pd"])

    def test_analyst_plus_approver_reads_it(self):
        status, _ = ApiClient(self.port, "head.b").call("GET", self.path)
        self.assertEqual(status, 200)

    def test_approver_alone_is_403(self):
        # approver does not imply analyst in this module's role model.
        status, body = ApiClient(self.port, "approver.only").call("GET", self.path)
        self.assertEqual(status, 403, body)

    def test_unauthenticated_is_401(self):
        status, body = ApiClient(self.port, username=None).call("GET", self.path)
        self.assertEqual(status, 401, body)

    def test_unknown_revision_is_404_not_found_not_no_route(self):
        status, body = ApiClient(self.port, "analyst.a").call(
            "GET", "/api/models/CORP_V1/config/MCFG-nope/cps-calibration")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")


class EmbeddedHttp(OverHttp):
    EMBEDDED = True

    def test_an_x_actor_with_no_roles_header_reads_it_as_analyst(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", self.path, headers={"X-Actor": "probe-cps.reader",
                                                    "Host": "127.0.0.1:%d" % self.port})
            resp = conn.getresponse()
            body = json.loads(resp.read().decode())
        finally:
            conn.close()
        self.assertEqual(resp.status, 200, body)
        self.assertEqual(body["revision_id"], self.r1["id"])

    def test_without_x_actor_the_route_still_matches_then_401(self):
        # CPS's capability probe relies on this: the route table is matched before
        # authentication, so an anonymous probe gets 401 (route exists), never no_route.
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", "/api/models/CPS-CAPABILITY-PROBE/config/MCFG-capability-probe/cps-calibration",
                         headers={"Host": "127.0.0.1:%d" % self.port})
            resp = conn.getresponse()
            body = json.loads(resp.read().decode())
        finally:
            conn.close()
        self.assertEqual(resp.status, 401, body)
        self.assertEqual(body["error"]["code"], "not_authenticated")


if __name__ == "__main__":
    unittest.main()
