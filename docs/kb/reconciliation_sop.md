# Reconciliation SOP (illustrative synthetic procedure)

## Handling a missing settlement
Check the settlement status in the gateway dashboard. If it is marked paid and no credit appears after two business days, raise a ticket with the gateway attaching the settlement ID and expected amount.

## Handling an amount mismatch
Recompute expected settlement from fees, tax and refunds. If an extra fee pattern explains the gap, request the fee breakdown. If a single payment is missing from the batch, ask the gateway to confirm that payment's settlement status. If nothing explains the gap, escalate to finance operations.

## Handling an unreconciled bank entry
A bank entry with no matching settlement or ledger record must be traced to its remitter. Do not book it as revenue until it is identified. Unknown debits such as chargebacks need the dispute reference from the gateway.

## Handling an accounting mismatch
When the bank agrees with the gateway but the ledger does not, a sale was booked wrongly or not booked. Post a correcting journal entry for the difference and record the reason.

## Priority and escalation
Critical and High exceptions must be reviewed within one business day. Medium exceptions within three days. Low exceptions can be batched weekly.
