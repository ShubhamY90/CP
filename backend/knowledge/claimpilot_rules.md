# ClaimPilot claim rules

These are the rules the deterministic claim engine (backend/app/services/claims.py, engine version claims-1.0) applies to every rainfall policy. The agents explain them; they never change an amount.

# Severity and payout

Severity is the share of the way rainfall has moved from the policy trigger to the full-payout level: severity = clip((rainfall - trigger) / (full payout level - trigger), 0, 1). The entitlement is the sum insured multiplied by severity. When a policy gives no full-payout level, or one that is not above the trigger, the full-payout level defaults to 1.5 times the trigger.

# Caps and prior payments

The payable amount never exceeds the sum insured or the payout limit, whichever is lower, minus amounts already approved, being paid or paid on the same policy. When the cap is fully used, nothing further is payable.

# Uncertainty and outcomes

Rainfall estimates carry an uncertainty. The engine checks an 80 percent one-sided confidence bound (z = 1.2816). PAY: the trigger is crossed even at the lower bound and sensor trust is at least 0.6; the full payable amount is recommended. ADVANCE: the point estimate crosses the trigger but the lower bound does not; a bounded advance of 50 percent of the payable amount is recommended and the claim needs investigation. HOLD: sensor trust is below 0.6, or the evidence is inconclusive; nothing is recommended until a person investigates. NONE: even the upper bound is below the trigger, the policy is not active, the event is outside the coverage period, or the policy has no trigger.

# Eligibility

A claim is eligible only when the policy status is active, the event date is within the coverage start and end dates, a rainfall trigger is configured and the sum insured is positive.

# One claim per farm, event and policy

Every claim has an idempotency key made of farm id, event id and policy id. The same storm always produces the same event id, so re-running an investigation can never create a second claim for the same farm, event and policy.

# Compliance checks before a person sees a claim

The Compliance and Audit agent checks for duplicates, the policy limit, evidence completeness, whether sensor evidence is verified, the per-run payout budget, and large claims (at or above Rs 50,000) that need senior review. A failed hard check blocks the claim. Claims that pass wait for a human decision.

# Human approval

Agents never approve or pay. An authorised insurer sends checked claims to the review queue; a person approves, holds, rejects or sends each claim for investigation. Payments in this prototype are simulated or run in Razorpay test mode.

# Disputes

A farmer can dispute a decision. A person resolves the dispute; an upheld dispute returns the claim to approval and never pays by itself.
