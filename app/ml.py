"""Anomaly detection (Isolation Forest) + exception prioritisation."""
from __future__ import annotations

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from .config import MODEL_DIR
from .matching import SEVERITY

FEATURES = ["gross", "abs_diff", "diff_pct", "delay_days", "refund_ratio", "txn_count",
            "upi_share", "dow", "merchant_prev_exceptions", "merchant_hist_abs_diff"]


def _features(s: pd.DataFrame) -> pd.DataFrame:
    s = s.sort_values("settlement_date").copy()
    s["abs_diff"] = s["difference"].abs()
    s["diff_pct"] = s.abs_diff / s.expected_settlement.clip(lower=1)
    s["refund_ratio"] = s.refunds / s.gross.clip(lower=1)
    s["dow"] = pd.to_datetime(s.settlement_date).dt.dayofweek
    has = (s.status != "MATCHED").astype(int)
    s["merchant_prev_exceptions"] = has.groupby(s.merchant_id).cumsum() - has
    s["merchant_hist_abs_diff"] = s.groupby("merchant_id").abs_diff.transform(lambda x: x.expanding().mean().shift(1)).fillna(0)
    s["delay_days"] = s.delay_days.fillna(0)
    return s


def score(res: dict) -> dict:
    s, e = _features(res["settlements"]), res["exceptions"].copy()

    model = IsolationForest(n_estimators=200, contamination=0.08, random_state=42)
    X = s[FEATURES].astype(float).values
    model.fit(X)
    raw = -model.score_samples(X)
    s["anomaly_score"] = ((raw - raw.min()) / (raw.max() - raw.min() + 1e-9)).round(3)
    joblib.dump({"model": model, "features": FEATURES}, MODEL_DIR / "anomaly_model.pkl")

    # merchant risk = share of settlements with an exception
    risk = s.groupby("merchant_id").status.apply(lambda x: (x != "MATCHED").mean())
    risk = (risk / max(risk.max(), 1e-9)).to_dict()

    an = dict(zip(s.settlement_id, s.anomaly_score))
    amt_max = max(np.log1p(e.exception_amount).max(), 1e-9)
    e["amount_impact"] = (np.log1p(e.exception_amount) / amt_max).round(3)
    e["anomaly_score"] = [an.get(sid) if sid in an else None for sid in e.settlement_id]
    # unknown bank entries have no history: treat larger ones as more suspicious
    unk = e.anomaly_score.isna()
    e.loc[unk, "anomaly_score"] = (0.55 + 0.45 * e.loc[unk, "amount_impact"]).round(3)
    e["severity"] = e.category.map(SEVERITY)
    e["merchant_risk"] = e.merchant_id.map(risk).fillna(0.5).round(3)
    e["delay_norm"] = (e.delay_days.clip(0, 5) / 5).round(3)
    e["priority_score"] = (0.30 * e.amount_impact + 0.25 * e.anomaly_score + 0.20 * e.severity
                           + 0.15 * e.merchant_risk + 0.10 * e.delay_norm).round(3)
    e["priority_label"] = pd.cut(e.priority_score, [-1, .45, .6, .72, 2], labels=["Low", "Medium", "High", "Critical"]).astype(str)
    e = e.sort_values("priority_score", ascending=False).reset_index(drop=True)
    e.insert(0, "exception_id", [f"EXC-{i + 1:04d}" for i in range(len(e))])
    res["settlements"], res["exceptions"] = s.sort_values("settlement_date").reset_index(drop=True), e
    return res
