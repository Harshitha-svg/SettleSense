"""Multi-source reconciliation engine.

Matching ladder (bank credit -> gateway settlement):
  L1_EXACT   bank.reference == settlement_id
  L2_AMOUNT  no reference: amount (+-tolerance) and date window, only if the candidate is unique
  L3_FUZZY   RapidFuzz partial match of the settlement id inside the bank description
Settlement-level maths (never done by an LLM):
  expected = gross - fees - taxes - refunds   vs   bank credit   vs   accounting net sales
"""
from __future__ import annotations

import re
from datetime import date

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from .config import AMOUNT_TOLERANCE, SLA_GRACE_DAYS

SEVERITY = {"MISSING_SETTLEMENT": 1.0, "UNRECONCILED_BANK_ENTRY": 0.9, "DUPLICATE_BANK_TRANSACTION": 0.8,
            "AMOUNT_MISMATCH": 0.7, "REFUND_MISMATCH": 0.6, "ACCOUNTING_MISMATCH": 0.5, "DELAYED_SETTLEMENT": 0.3}
EXTRA_FEE_RATES = (0.005, 0.01, 0.015, 0.02)
GST = 0.18


def inr(x: float) -> str:
    """Format a number as Indian-grouped rupees, e.g. 125000 -> ₹1,25,000."""
    x = round(float(x), 2)
    neg, x = x < 0, abs(x)
    whole, frac = f"{x:.2f}".split(".")
    if len(whole) > 3:
        head, tail, parts = whole[:-3], whole[-3:], []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    s = f"₹{whole}" + ("" if frac == "00" else f".{frac}")
    return "-" + s if neg else s


def _norm(s) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def build_settlements(gw: pd.DataFrame, merchants: pd.DataFrame):
    gw = gw.copy()
    gw["settlement_id"] = gw["settlement_id"].fillna("").astype(str)
    cap = gw[(gw.status != "FAILED") & (gw.settlement_id != "")].copy()
    cap["is_upi"] = (cap.payment_method == "UPI").astype(float)
    cap["net"] = (cap.amount - cap.fee - cap.tax - cap.refund_amount).round(2)
    s = cap.groupby("settlement_id").agg(
        merchant_id=("merchant_id", "first"), settlement_date=("settlement_date", "first"),
        txn_count=("transaction_id", "count"), gross=("amount", "sum"), fees=("fee", "sum"),
        taxes=("tax", "sum"), refunds=("refund_amount", "sum"), upi_share=("is_upi", "mean")).reset_index()
    for c in ("gross", "fees", "taxes", "refunds"):
        s[c] = s[c].round(2)
    s["expected_settlement"] = (s.gross - s.fees - s.taxes - s.refunds).round(2)
    s = s.merge(merchants[["merchant_id", "merchant_name"]], on="merchant_id", how="left")
    return s, cap


def match_bank(bank: pd.DataFrame, settlements: pd.DataFrame, tol: float) -> pd.DataFrame:
    credits = bank[bank.credit.fillna(0) > 0].copy()
    credits["reference"] = credits["reference"].fillna("").astype(str).str.strip().str.upper()
    sids = set(settlements.settlement_id)
    exp = settlements.set_index("settlement_id")
    sdates = pd.to_datetime(settlements.set_index("settlement_id").settlement_date)
    matches, done = [], set()

    for _, r in credits.iterrows():                                   # L1
        if r.reference in sids:
            matches.append((r.bank_txn_id, r.reference, "L1_EXACT")); done.add(r.bank_txn_id)
    matched_sids = {m[1] for m in matches}

    for _, r in credits[~credits.bank_txn_id.isin(done) & (credits.reference == "")].iterrows():   # L2
        bd = pd.Timestamp(r.date)
        cands = [sid for sid in exp.index if sid not in matched_sids
                 and abs(exp.at[sid, "expected_settlement"] - r.credit) <= tol
                 and abs((bd - sdates[sid]).days) <= 3]
        if len(cands) == 1:
            matches.append((r.bank_txn_id, cands[0], "L2_AMOUNT_DATE")); done.add(r.bank_txn_id); matched_sids.add(cands[0])

    open_sids = [s for s in exp.index if s not in matched_sids]
    norm_ids = {s: _norm(s) for s in open_sids}
    for _, r in credits[~credits.bank_txn_id.isin(done)].iterrows():   # L3
        if not norm_ids:
            break
        hits = process.extract(_norm(r.description), norm_ids, scorer=fuzz.partial_ratio, limit=2)
        if hits and hits[0][1] >= 92 and (len(hits) == 1 or hits[0][1] - hits[1][1] >= 4 or hits[0][1] == 100):
            sid = hits[0][2]
            matches.append((r.bank_txn_id, sid, "L3_FUZZY")); done.add(r.bank_txn_id)
            norm_ids.pop(sid, None); matched_sids.add(sid)

    out = pd.DataFrame(matches, columns=["bank_txn_id", "settlement_id", "match_level"])
    return out.merge(credits[["bank_txn_id", "date", "credit", "description"]], on="bank_txn_id", how="left")


def _explain_short(d, s, cap_rows, tol):
    """Try to explain a bank shortfall/excess with deterministic hypotheses."""
    gap = abs(d)
    if d < 0:
        for rate in EXTRA_FEE_RATES:
            cand = s.gross * rate * (1 + GST)
            if abs(gap - cand) <= max(tol, 0.002 * cand):
                return ("EXTRA_FEE", f"Consistent with an extra {rate*100:g}% processing fee plus 18% GST on "
                        f"gross {inr(s.gross)} ({inr(cand)}). Gateway record does not show this fee.")
        for _, t in cap_rows.iterrows():
            if t.net > 0 and abs(gap - t.net) <= tol:
                return ("TXN_EXCLUDED", f"Equals the net amount of {t.transaction_id} ({inr(t.net)}), "
                        "so that payment was likely left out of this settlement batch.")
    return ("UNEXPLAINED", "No fee, tax, refund or excluded-payment pattern accounts for this difference.")


def reconcile(data: dict, tol: float = AMOUNT_TOLERANCE, grace: int = SLA_GRACE_DAYS) -> dict:
    gw, bank, acct, merchants = data["gateway"], data["bank"], data["accounting"], data["merchants"]
    bank = bank.copy()
    bank["credit"] = bank["credit"].fillna(0.0); bank["debit"] = bank["debit"].fillna(0.0)
    s, cap = build_settlements(gw, merchants)
    mname = dict(zip(merchants.merchant_id, merchants.merchant_name))

    bm = match_bank(bank, s, tol)

    # accounting net per settlement
    order2s = dict(zip(cap.order_id, cap.settlement_id))
    a = acct.copy()
    a["settlement_id"] = a.invoice_id.map(order2s)
    a = a.dropna(subset=["settlement_id"])
    a["signed"] = np.where(a.type == "CREDIT", a.amount, -a.amount)
    acct_net = a.groupby("settlement_id").signed.sum().round(2)

    refund_rows = cap[cap.refund_amount > 0].groupby("settlement_id")
    srows, erows = [], []
    for _, r in s.iterrows():
        mine = bm[bm.settlement_id == r.settlement_id]
        n_bank = len(mine)
        bank_total = round(float(mine.credit.sum()), 2)
        bank_first = float(mine.credit.iloc[0]) if n_bank else np.nan
        bank_date = mine.date.min() if n_bank else None
        level = mine.match_level.iloc[0] if n_bank else None
        delay = (pd.Timestamp(bank_date) - pd.Timestamp(r.settlement_date)).days if n_bank else 0
        net_sales = round(r.gross - r.refunds, 2)
        a_net = float(acct_net.get(r.settlement_id, 0.0))
        cap_rows = cap[cap.settlement_id == r.settlement_id]
        refund_list = list(cap_rows[cap_rows.refund_amount > 0].refund_amount)

        cat, diff, reason_code, reason, amount = None, 0.0, None, None, 0.0
        if n_bank == 0:
            cat, diff, amount = "MISSING_SETTLEMENT", -r.expected_settlement, r.expected_settlement
            reason_code, reason = "NO_BANK_CREDIT", "No bank credit was matched by reference, amount/date or description."
        elif n_bank > 1:
            cat, diff = "DUPLICATE_BANK_TRANSACTION", round(bank_total - r.expected_settlement, 2)
            amount = abs(diff)
            reason_code, reason = "DUPLICATE_CREDIT", f"{n_bank} bank credits match this settlement; the extra {inr(bank_first)} looks like a double credit."
        else:
            diff = round(bank_first - r.expected_settlement, 2)
            if abs(diff) > tol:
                amount = abs(diff)
                cands = ([r.refunds, r.refunds / 2] + refund_list + [x / 2 for x in refund_list]) if r.refunds > 0 else []
                if any(abs(abs(diff) - c) <= tol for c in cands):
                    cat, reason_code = "REFUND_MISMATCH", "REFUND_DIFF"
                    reason = (f"Gateway refunds total {inr(r.refunds)} but the bank settlement differs by {inr(abs(diff))}, "
                              "matching a full or half refund amount - the bank applied refunds differently.")
                else:
                    cat = "AMOUNT_MISMATCH"
                    reason_code, reason = _explain_short(diff, r, cap_rows.assign(net=cap_rows.net), tol)
        acc_diff = round(a_net - net_sales, 2)
        secondary = None
        if abs(acc_diff) > tol:
            secondary = f"Accounting net sales {inr(a_net)} differ from gateway net sales {inr(net_sales)} by {inr(acc_diff)}."
            if cat is None:
                cat, diff, amount = "ACCOUNTING_MISMATCH", acc_diff, abs(acc_diff)
                reason_code, reason = "LEDGER_DIFF", secondary
        if cat is None and delay > grace:
            cat, diff, amount = "DELAYED_SETTLEMENT", 0.0, r.expected_settlement
            reason_code, reason = "SLA_BREACH", f"Bank credit arrived {delay} days after the expected date (grace {grace})."

        srows.append(dict(
            settlement_id=r.settlement_id, merchant_id=r.merchant_id, merchant_name=r.merchant_name,
            settlement_date=r.settlement_date, bank_date=bank_date, txn_count=int(r.txn_count), gross=r.gross,
            fees=r.fees, taxes=r.taxes, refunds=r.refunds, expected_settlement=r.expected_settlement,
            bank_amount=None if n_bank == 0 else bank_total, accounting_net=a_net, gateway_net_sales=net_sales,
            difference=round(diff, 2), delay_days=delay, bank_entries=n_bank, match_level=level,
            upi_share=round(r.upi_share, 3), status="MATCHED" if cat is None else "EXCEPTION", exception_category=cat))
        if cat:
            erows.append(dict(
                settlement_id=r.settlement_id, merchant_id=r.merchant_id, merchant_name=r.merchant_name, category=cat,
                settlement_date=r.settlement_date, bank_date=bank_date, gross=r.gross, fees=r.fees, taxes=r.taxes,
                refunds=r.refunds, txn_count=int(r.txn_count), expected_settlement=r.expected_settlement,
                bank_amount=None if n_bank == 0 else bank_total, accounting_net=a_net, gateway_net_sales=net_sales,
                difference=round(diff, 2), exception_amount=round(float(amount), 2), delay_days=delay,
                reason_code=reason_code, likely_reason=reason, secondary_note=secondary, match_level=level, status="OPEN"))

    # bank rows nobody claimed
    claimed = set(bm.bank_txn_id)
    for _, b in bank[~bank.bank_txn_id.isin(claimed)].iterrows():
        amt = float(b.credit) if b.credit > 0 else float(b.debit)
        kind = "credit" if b.credit > 0 else "debit"
        erows.append(dict(
            settlement_id=f"BANK:{b.bank_txn_id}", merchant_id=None, merchant_name="Unknown", category="UNRECONCILED_BANK_ENTRY",
            settlement_date=b.date, bank_date=b.date, gross=0.0, fees=0.0, taxes=0.0, refunds=0.0, txn_count=0,
            expected_settlement=0.0, bank_amount=amt if kind == "credit" else -amt, accounting_net=0.0, gateway_net_sales=0.0,
            difference=amt if kind == "credit" else -amt, exception_amount=round(amt, 2), delay_days=0,
            reason_code="NO_SOURCE_RECORD",
            likely_reason=f"Bank {kind} of {inr(amt)} ('{b.description}') has no gateway settlement or ledger entry.",
            secondary_note=None, match_level=None, status="OPEN"))

    settlements = pd.DataFrame(srows)
    exceptions = pd.DataFrame(erows)
    return dict(settlements=settlements, exceptions=exceptions, bank_matches=bm, bank=bank, gateway=gw,
                accounting=acct, merchants=merchants)
