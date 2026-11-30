"""Synthetic, Razorpay-inspired payment data. No real payment data is used anywhere.

Three independent sources are produced:
  gateway    -> one row per payment attempt (fees, tax, refunds, settlement id)
  bank       -> settlement-level credits (+ a few unknown credits/debits)
  accounting -> one journal line per sale / refund

A realistic mix of problems is injected (missing, duplicate, short-paid, refund and
accounting mismatches, delays, messy bank descriptions) so the engine has real work to do.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

# id, name, category, daily-volume factor, average ticket (INR)
MERCHANTS = [
    ("M1001", "Kiran Electronics", "Electronics", 1.4, 6500),
    ("M1002", "Saffron Table", "Food & Beverage", 1.8, 650),
    ("M1003", "Nilgiri Apparel", "Fashion", 1.2, 1800),
    ("M1004", "Quickbasket Grocers", "Grocery", 2.0, 900),
    ("M1005", "Lotus Pharmacy", "Healthcare", 1.0, 700),
    ("M1006", "Skyline Travels", "Travel", 0.8, 9000),
    ("M1007", "BrightPath Edtech", "Education", 1.1, 4200),
    ("M1008", "Urban Nest Decor", "Home & Living", 0.9, 3200),
    ("M1009", "Pixel Arcade", "Gaming", 1.5, 450),
    ("M1010", "Greenleaf Organics", "Grocery", 0.9, 1100),
    ("M1011", "Meridian Fitness", "Fitness", 0.7, 2400),
    ("M1012", "Coastal Cabs", "Mobility", 1.6, 380),
]
FEE_RATE = {"CARD": 0.02, "NETBANKING": 0.018, "WALLET": 0.015, "UPI": 0.004}
GST = 0.18
FILES = {"gateway": "gateway_transactions.csv", "bank": "bank_statements.csv",
         "accounting": "accounting_records.csv", "merchants": "merchants.csv"}


def generate(seed: int = 42, days: int = 21, end: date = date(2026, 11, 26)) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    start = end - timedelta(days=days - 1)

    # ---------------- gateway ----------------
    rows, n = [], 1
    for di in range(days):
        d = start + timedelta(days=di)
        for mid, _name, _cat, vol, avg in MERCHANTS:
            for _ in range(max(1, int(rng.poisson(5 * vol)))):
                amt = round(float(np.clip(rng.lognormal(np.log(avg), 0.6), 99, 150000)), 2)
                pm = str(rng.choice(["UPI", "CARD", "NETBANKING", "WALLET"], p=[.52, .30, .12, .06]))
                r = rng.random()
                status = ("FAILED" if r < .06 else "REFUNDED" if r < .09
                          else "PARTIALLY_REFUNDED" if r < .12 else "SUCCESS")
                ts = datetime.combine(d, datetime.min.time()) + timedelta(seconds=int(rng.integers(8 * 3600, 23 * 3600)))
                fee = tax = refund = 0.0
                sid = sdate = ""
                if status != "FAILED":
                    fee = round(amt * FEE_RATE[pm], 2)
                    tax = round(fee * GST, 2)
                    if status == "REFUNDED":
                        refund = amt
                    elif status == "PARTIALLY_REFUNDED":
                        refund = round(amt * float(rng.choice([.25, .5])), 2)
                    sd = d + timedelta(days=1)
                    sid, sdate = f"SETL_{mid}_{sd:%Y%m%d}", sd.isoformat()
                rows.append(dict(
                    transaction_id=f"TX{100000 + n}", order_id=f"ORD{200000 + n}", merchant_id=mid,
                    amount=amt, payment_method=pm, status=status, customer_ref=f"CUST{int(rng.integers(1000, 9999))}",
                    transaction_time=ts.isoformat(sep=" "), refund_amount=refund, fee=fee, tax=tax,
                    settlement_id=sid, settlement_date=sdate))
                n += 1
    gw = pd.DataFrame(rows)

    # ---------------- bank ----------------
    cap = gw[gw.status != "FAILED"].copy()
    cap["net"] = (cap.amount - cap.fee - cap.tax - cap.refund_amount).round(2)
    bank, accounting_bad = [], set()
    for sid, g in cap.groupby("settlement_id"):
        sdate = date.fromisoformat(g.settlement_date.iloc[0])
        gross, refunds = g.amount.sum(), g.refund_amount.sum()
        expected = round(float(g.net.sum()), 2)
        scen = "normal"
        if refunds > 0 and rng.random() < .06:
            scen = "refund"
        else:
            r, cum = rng.random(), 0.0
            for name, p in [("missing", .03), ("duplicate", .025), ("fee_extra", .03),
                            ("txn_excluded", .025), ("unexplained", .02), ("delay", .05)]:
                cum += p
                if r < cum:
                    scen = name
                    break
        if scen == "txn_excluded" and (g.net > 0).sum() < 2:
            scen = "normal"
        amount, delay = expected, 0 if rng.random() < .9 else 1
        if scen == "fee_extra":
            amount = round(expected - gross * float(rng.choice([.005, .01, .02])) * (1 + GST), 2)
        elif scen == "txn_excluded":
            pick = g[g.net > 0].iloc[int(rng.integers(0, int((g.net > 0).sum())))]
            amount = round(expected - float(pick.net), 2)
        elif scen == "unexplained":
            amount = round(expected - gross * float(rng.uniform(.01, .06)), 2)
        elif scen == "refund":
            amount = round(expected + (refunds if rng.random() < .5 else refunds / 2), 2)
        elif scen == "delay":
            delay = int(rng.integers(3, 6))
        if rng.random() < .04:
            accounting_bad.add(sid)
        if scen == "missing":
            continue
        style = str(rng.choice(["exact", "fuzzy", "noref"], p=[.78, .12, .10]))
        if style == "noref" and (scen != "normal" or delay != 0):
            style = "exact"
        tag = sid.replace("_", " ")
        if style == "exact":
            ref, desc = sid, f"RAZORPAY SETTLEMENT {sid}"
        elif style == "fuzzy":
            ref, desc = "", str(rng.choice([f"RZP SETTL {tag} NEFT", f"neft-razorpay-{sid.replace('_', '-').lower()}",
                                            f"IMPS/RAZORPAY SOFTWARE/{sid.replace('_', '')}"]))
        else:
            ref, desc = "", "NEFT CR RAZORPAY SOFTWARE PVT LTD"
        bdate = (sdate + timedelta(days=delay)).isoformat()
        for _ in range(2 if scen == "duplicate" else 1):
            bank.append(dict(date=bdate, description=desc, credit=amount, debit=0.0, reference=ref))
    for i in range(5):   # credits nobody can explain
        d = start + timedelta(days=int(rng.integers(2, days)))
        bank.append(dict(date=d.isoformat(), description=f"IMPS CR UNKNOWN PAYER {int(rng.integers(10000, 99999))}",
                         credit=float(round(rng.uniform(5000, 45000), 2)), debit=0.0, reference=f"UNK{int(rng.integers(1000, 9999))}"))
    for i in range(2):   # debits nobody can explain
        d = start + timedelta(days=int(rng.integers(2, days)))
        bank.append(dict(date=d.isoformat(), description=f"CHARGEBACK DEBIT RZP CB-{int(rng.integers(1000, 9999))}",
                         credit=0.0, debit=float(round(rng.uniform(1500, 12000), 2)), reference=""))
    bank = pd.DataFrame(bank).sort_values("date", kind="stable").reset_index(drop=True)
    bank.insert(0, "bank_txn_id", [f"B{i + 1:06d}" for i in range(len(bank))])

    # ---------------- accounting ----------------
    acc, j = [], 1
    for _, t in cap.iterrows():
        d = t.transaction_time[:10]
        amt = t.amount
        if t.settlement_id in accounting_bad and rng.random() < .35:
            if rng.random() < .5:
                continue                      # sale never booked
            amt = round(amt * float(rng.choice([.9, 1.1])), 2)   # booked wrongly
        acc.append(dict(journal_id=f"J{j:06d}", invoice_id=t.order_id, merchant_id=t.merchant_id, date=d,
                        amount=amt, type="CREDIT", account="Sales")); j += 1
        if t.refund_amount > 0:
            acc.append(dict(journal_id=f"J{j:06d}", invoice_id=t.order_id, merchant_id=t.merchant_id, date=d,
                            amount=t.refund_amount, type="DEBIT", account="Refunds")); j += 1
    merchants = pd.DataFrame([dict(merchant_id=m[0], merchant_name=m[1], category=m[2]) for m in MERCHANTS])
    return dict(gateway=gw, bank=bank, accounting=pd.DataFrame(acc), merchants=merchants)


def save_csvs(data: dict[str, pd.DataFrame], folder: Path) -> None:
    for k, fname in FILES.items():
        if k in data:
            data[k].to_csv(Path(folder) / fname, index=False)


def load_csvs(folder: Path) -> dict[str, pd.DataFrame]:
    folder = Path(folder)
    data = {k: pd.read_csv(folder / f) for k, f in FILES.items() if (folder / f).exists()}
    if "merchants" not in data and "gateway" in data:
        ids = sorted(data["gateway"].merchant_id.unique())
        data["merchants"] = pd.DataFrame(dict(merchant_id=ids, merchant_name=ids, category="Unknown"))
    return data
