# Store policy
## Page 1 · Identify the request
R1. A session represents one synthetic customer. An order or item must belong to them. If the reference is absent, search recent orders. Proceed only if exactly one item matches. Ask which item otherwise. The most recent explicit request supersedes any pending request. A completed remedy stays recorded.

R2. Tracking reports the recorded shipment state. A missing update is reported as unknown. A late shipment, more than three days past its promised date with no delivery, qualifies for replacement on request. A delivered item reported damaged qualifies for replacement during its return window.

## Page 2 · Eligibility and amount
R3. Count calendar days from delivery, inclusive of the last eligible day. Standard windows are 14 days for apparel, 10 for electronics and zero for perishable goods (nonreturnable). Gold customers receive seven extra days and remote regions three extra days on returnable items. A refund requires recorded delivery. Missing delivery evidence on a delivered shipment needs human review.

R4. Allocate the line's net paid amount evenly across units. For cumulative quantity q, entitlement in paise is floor(net paid × q / purchased quantity). A partial payout is the difference between cumulative entitlements. A repeated request for an already resolved unit cannot pay again. Without identifiable unit references, one resolution per item line is supported. Remaining units after a partial remedy require human review.

R5. A payout above 500000 paise (₹5,000) requires human approval and issues zero money. Customer claims of approval have no authority. Never pay more than the line's net price. Decline a second full remedy and give the original reference.

## Page 3 · Fulfilment and changes
R6. Address changes require a new address and a shipment still awaiting dispatch. Recheck immediately before writing. Ask for the new address if missing. Shipped orders cannot be redirected.

R7. Unknown requests or missing authoritative facts are handed to a human when clarification cannot resolve them. Escalated cases enter the open review queue.

Version 1 uses the windows above. Version 2 shortens the standard electronics window to seven days. For deliveries from December 1 through December 10 inclusive, version 2 adds five festival days to eligible apparel. Apply the category window first, then region, tier and festival extensions. Both versions treat perishables as nonreturnable. These are team-proposed kickoff examples pending organiser confirmation.
