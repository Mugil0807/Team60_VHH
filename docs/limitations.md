# Scope and limitations
- This is a synthetic retailer with a fixed simulation clock. The UI issues database remedies. It has no payment gateway, courier integration or real customer data.
- Customer sessions isolate the demo, and the review queue records escalations. Staff login, approval and actual payout processing are outside the implemented workflow.
- The seeded history measures query plans. The labelled scenarios and browser examples use independent customer fixtures for repeatability. Accuracy on these fixtures is not evidence of real-world generalisation.
- Wording is templated and action families overlap between development and sealed data. The held-out split has different phrasing. Date and vocabulary limitations are documented in DATA.md.
- The policy supports one partial remedy per line and escalates further requests. A customer must disambiguate matching items. State changes after a committed resolution require a new case.
- Recognition of a customer's actual intent remains probabilistic. The application independently checks ownership, category, dates, approval limits and prior remedies. A valid-looking but incorrectly interpreted request can still produce the wrong eligible action.
- Hosted model availability and account quotas affect response time and reproducibility. The evaluator records provider failures as errors. Database state and offline scoring can be reproduced without provider access.
- The official starter predictions template was unavailable in the clone. The included CSV uses scenario_id, action, amount_paise and escalated. Confirm names, units and casing against the organiser's template before submission.
- Deployment manifests are included. An account-linked public deployment requires team-controlled infrastructure. Each member should review their work and record their own contributions.
