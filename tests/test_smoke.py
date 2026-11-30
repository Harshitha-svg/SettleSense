"""Run with:  pytest -q   (uses a throw-away SQLite file)."""
import os, tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATA_DIR"] = _tmp
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"

from fastapi.testclient import TestClient  # noqa: E402
from app import datagen, matching  # noqa: E402
from app.main import app  # noqa: E402


def test_engine_finds_every_category():
    res = matching.reconcile(datagen.generate())
    cats = set(res["exceptions"].category)
    assert {"MISSING_SETTLEMENT", "DUPLICATE_BANK_TRANSACTION", "AMOUNT_MISMATCH", "REFUND_MISMATCH",
            "ACCOUNTING_MISMATCH", "UNRECONCILED_BANK_ENTRY", "DELAYED_SETTLEMENT"} <= cats
    assert set(res["bank_matches"].match_level) == {"L1_EXACT", "L2_AMOUNT_DATE", "L3_FUZZY"}


def test_api_flow():
    with TestClient(app) as c:
        s = c.get("/api/summary").json()
        assert s["open_exceptions"] > 0 and 0 < s["reconciliation_rate"] < 100
        first = c.get("/api/exceptions?limit=1").json()["items"][0]
        assert c.get(f"/api/exceptions/{first['exception_id']}").status_code == 200
        r = c.post("/api/assistant", json={"question": "Show unresolved mismatches above 10,000"}).json()
        assert "open exceptions" in r["answer"]
        assert c.get("/api/export/exceptions.csv").status_code == 200
