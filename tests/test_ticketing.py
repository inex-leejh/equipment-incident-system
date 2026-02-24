import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib import parse, request

import ticketing


class TicketingApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "test.db"
        ticketing.init_db(cls.db_path)

        cls.port = 18999
        cls.thread = threading.Thread(
            target=ticketing.run_server,
            kwargs={"host": "127.0.0.1", "port": cls.port, "db_path": cls.db_path},
            daemon=True,
        )
        cls.thread.start()
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def api(self, method, path, body=None):
        safe_path = path
        if "?" in path:
            base, query = path.split("?", 1)
            safe_path = base + "?" + parse.quote(query, safe="=&")
        url = f"http://127.0.0.1:{self.port}{safe_path}"
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = request.Request(url, method=method, data=data, headers=headers)
        with request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_end_to_end_flow(self):
        status, ticket = self.api(
            "POST",
            "/tickets",
            {
                "occurred_at": "2026-02-23T10:30:00",
                "site": "서울강남점",
                "equipment_category": "POS",
                "equipment_id": "POS-10.0.1.21",
                "symptom_summary": "결제 승인 지연",
                "symptom_detail": "응답 지연",
                "priority": "HIGH",
                "assignee": "kim.ops",
                "tags": ["결제", "지연"],
            },
        )
        self.assertEqual(status, 201)
        ticket_no = ticket["ticket_no"]
        self.assertEqual(ticket["status"], "NEW")

        status, triaged = self.api(
            "PATCH",
            f"/tickets/{ticket_no}/triage",
            {
                "equipment_category": "POS",
                "priority": "CRITICAL",
                "assignee": "park.field",
                "actor": "dispatcher",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(triaged["status"], "TRIAGE_ASSIGNED")

        status, progressed = self.api(
            "POST",
            f"/tickets/{ticket_no}/actions",
            {
                "actor": "park.field",
                "work_detail": "원격 점검 시작",
                "result": "네트워크 불안정",
                "new_status": "IN_PROGRESS",
                "cause_category": "NETWORK",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(progressed["status"], "IN_PROGRESS")

        status, held = self.api(
            "POST",
            f"/tickets/{ticket_no}/actions",
            {
                "actor": "park.field",
                "work_detail": "부품 교체 필요",
                "next_action": "부품 입고 후 재방문",
                "new_status": "ON_HOLD",
                "hold_reason": "PARTS_WAIT",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(held["status"], "ON_HOLD")

        status, resolved = self.api(
            "POST",
            f"/tickets/{ticket_no}/actions",
            {
                "actor": "park.field",
                "work_detail": "부품 교체 및 테스트",
                "result": "정상 동작 확인",
                "new_status": "RESOLVED",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(resolved["status"], "RESOLVED")
        self.assertIsNotNone(resolved["completed_at"])

        status, closed = self.api(
            "POST",
            f"/tickets/{ticket_no}/actions",
            {
                "actor": "supervisor",
                "work_detail": "고객 확인 완료",
                "new_status": "CLOSED",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(closed["status"], "CLOSED")

        status, reopened = self.api(
            "POST",
            f"/tickets/{ticket_no}/actions",
            {
                "actor": "callcenter",
                "work_detail": "동일 증상 재발",
                "new_status": "REOPENED",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(reopened["status"], "REOPENED")
        self.assertGreaterEqual(len(reopened["actions"]), 6)

        status, by_tag = self.api("GET", "/tickets?tag=결제")
        self.assertEqual(status, 200)
        self.assertTrue(any(t["ticket_no"] == ticket_no for t in by_tag))


if __name__ == "__main__":
    unittest.main()
