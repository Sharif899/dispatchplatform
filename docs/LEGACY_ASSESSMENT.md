# Legacy Assessment

## Purpose

This assessment describes the system in use today, why it no longer meets the needs of dispatchers, carriers and drivers, and what the replacement must protect. It is the first deliverable of the new platform. It is based on the written specification and on the known behaviour of the current system. It does not invent outage numbers or load numbers beyond what the specification states.

## The System Today

The current system is a single .NET monolith that has been in service for 15 years. It holds dispatch, tracking, billing and reporting in one codebase and one database. It was a reasonable choice when the fleet was smaller and the work was simpler. It is now the main limit on growth.

Trucks report GPS positions that reach a dispatcher 4 to 9 minutes after the fix. A dispatcher who looks at the map sees where a truck was, not where it is. That lag makes live decisions unreliable. A dispatcher cannot trust the map to tell whether a truck has arrived, whether it is stuck in traffic, or whether it can take a new load nearby. Phone calls fill the gap. Dispatchers call drivers to ask where they are, and drivers call dispatchers to ask what is next. The map becomes a record, not a tool.

The monolith fails at peak. When many trucks report at once and many dispatchers work at once, the system slows and at times stops. A stop at peak is the worst time to stop, because that is when loads are moving and decisions matter most. Recovery is slow because a failure in one area can take the whole system down. There is no clean way to scale only the busy part, because there is only one part.

Spreadsheets fill the gaps the system leaves. Dispatchers keep their own sheets for loads, carriers, rates and driver notes. Those sheets are not shared in a reliable way, they go stale, and two dispatchers can hold two different versions of the truth about the same load. A load can be promised twice. A rate can be quoted from an old sheet. A driver note can sit in one sheet and never reach the person who needs it. The business runs on knowledge that lives outside the system of record.

Data is hard to trust and hard to move. Carrier records, lane history, rate history and proof of delivery live in forms that were added over time without a shared model. Exporting a clean list for audit or for billing takes manual work. The old system has no reliable audit trail that shows who changed a load, when, and why. That matters for billing disputes and for the SOC 2 audit the new platform must pass.

## Three Failed Rebuilds

The specification records three earlier attempts to replace the monolith. All three failed. The reasons repeat, and the new plan must answer each one directly.

### Failure 1: No Clear Architecture Owner

The first rebuild had no single person accountable for architecture. Decisions were made in separate teams and were never reconciled. One team chose a data model, another chose a different one, and the integration work was left until late. When the parts did not fit, there was no owner with the authority to choose one direction and make it stick. The project drifted, then stalled.

Lesson for this build: one architecture owner, one written architecture document, and one data model that every service uses. The architecture document in this repo is that record. Changes to it are reviewed, not made in passing.

### Failure 2: Scope That Kept Growing

The second rebuild started with a clear scope and then accepted new scope at every review. Each addition looked small on its own. Together they doubled the work and pushed the delivery date past the point where the business could wait. The team built features no dispatcher had asked for, while the core work of GPS and matching stayed unfinished.

Lesson for this build: the 12 deliverables in the roadmap are fixed in order. New scope waits for a later deliverable unless the architecture owner and the business agree in writing that it replaces something of equal size. GPS under 5 seconds, auto matching, and a dashboard dispatchers can trust come first. Nice additions wait.

### Failure 3: No Automated Testing and Trying to Replace Everything at Once

The third rebuild had no automated test suite that the team trusted. Changes were checked by hand, so regressions reached production and confidence fell. At the same time the plan tried to replace the whole monolith in one cutover. That is the highest risk way to replace a system that the business depends on every day. When the cutover slipped, there was no safe way back, and the project was stopped rather than shipped in part.

Lesson for this build: every service ships with tests, CI runs those tests on every change, and coverage stays at or above 90 percent. The legacy system keeps running until each hub is migrated. The new platform grows hub by hub beside the old system, under a strangler fig plan, so a failure in one hub does not stop the rest of the network.

## Main Risks

* GPS lag becomes normal. If the new ingestion path is slow or unreliable, dispatchers will go back to phones and sheets, and the platform will lose trust in its first month. Mitigation: measure GPS age on every fix, alert when age rises, and load test ingestion at full fleet size before pilot.
* Data migration corrupts history. Carrier, lane and rate history in the old system is messy. A careless import will carry errors into the new system and billing will be wrong. Mitigation: migrate hub by hub, reconcile counts and totals after each hub, and keep the legacy record as the source of truth until reconciliation passes.
* Auto matching is trusted too soon or not at all. If early matches are poor, dispatchers will override every suggestion and the 70 percent target will never be reached. If matches are accepted without review before they are ready, a bad match will strand a load. Mitigation: score every match, show the score and the reason to the dispatcher, and raise the auto share only as measured accuracy improves.
* Peak load repeats the old failure. The new system must handle all trucks reporting at once without slowing the dashboard. Mitigation: separate ingestion from the dashboard read path, queue GPS fixes, and test at peak plus margin before each hub migration.
* Security and audit gaps block SOC 2. A platform that moves money and holds driver data must prove who did what and when. Mitigation: authentication on every service, an audit log that cannot be edited in place, encryption in transit and at rest, and least privilege access from the first service onward.
* Scope grows again. Every stakeholder has a real need, and each one can sound urgent. Mitigation: the roadmap is the scope control. Requests go into a later deliverable or replace agreed work, in writing.
* The legacy system is retired too early. If a hub is cut over before its dispatchers are ready, the business loses its fallback. Mitigation: no hub retires its legacy access until the pilot criteria for that hub are met and the dispatchers for that hub agree the new system is ready.

## What to Keep

* The lane knowledge held by dispatchers. Lanes, seasonal patterns and carrier preferences are real business knowledge. Capture them in the carrier and lane model, not in sheets.
* The carrier relationships. Carriers who have hauled reliably for years are an asset. The matching engine must respect compliance status, capacity and rate history, not treat every carrier as interchangeable.
* The proof of delivery habit. Signed proof, with a note and a file where one exists, is the record that settles billing disputes. Keep it, and make it easier to capture on a phone.
* The hub structure. Hubs are the natural unit for migration. Keep the hub as a first class concept, with Joliet as the pilot hub.
* The EDI message types in use today. Tender, status and invoice messages, known as 204, 214 and 210, are how partners already talk to the business. Keep those message types and build the new EDI handling around them.

## What to Drop

* Spreadsheets as a system of record. Sheets can remain a personal scratch pad, but a load, a rate or a driver note that matters must live in the platform, where it is shared, versioned and auditable.
* Phone calls as the position source. Calls stay for exceptions and for human judgement. Routine position updates must come from GPS, in seconds, not from a driver reporting by phone.
* The single database and single deployable unit for everything. The new platform separates ingestion, loads, matching, drivers, EDI and billing so each can scale and fail independently.
* Manual rekeying between systems. Loads, status updates and invoices must flow between systems by API and by EDI, not by a person typing the same facts twice.
* Silent failures. The old system could be down or stale without a clear signal. The new platform must show health, GPS age and queue depth on the dashboard, so a problem is visible before a dispatcher has to discover it by phone.

## Assessment Conclusion

The legacy system is not failing because the people using it are careless. It is failing because a 15 year old single unit cannot deliver positions in seconds, cannot scale at peak, and cannot prove its own history. The replacement must earn trust one hub at a time, with tests, with measured GPS age, with reconciled migration, and with a scope that stays fixed long enough to ship. This repo is the foundation for that replacement.
