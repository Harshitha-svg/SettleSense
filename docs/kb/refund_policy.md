# Refund handling (illustrative synthetic policy)

## Where refunds are deducted
Refunds are netted off the settlement of the day they are processed. The gateway reports a refund amount per payment; the bank credit should already be net of it.

## Refund mismatch
A refund mismatch occurs when the bank credit differs from the expected settlement by exactly the refund amount or half of it. This usually means the bank applied the refund to a different batch or partially reversed it. Confirm refund status in the gateway dashboard, then ask the bank for the refund trace.

## Partial refunds
Partial refunds reduce the settlement by the refunded part only. The fee on the original payment stays unchanged.
