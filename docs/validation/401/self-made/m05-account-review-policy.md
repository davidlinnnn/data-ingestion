# Scope

This applies to every production system that stores customer data, and to every account that can
read, change or delete that data: user accounts, service accounts, and break-glass accounts.

## Quarterly review

- Each system owner reviews the list of accounts with access to their system once a quarter, in
  the first two weeks of January, April, July and October.
- For each account the owner confirms that the person or service still needs the access, at the
  level it has. Anything not confirmed is removed within 5 working days of the end of the review.
- The security team publishes the lists on the first working day of the review and tracks
  completion. A system whose review is not completed on time has all non-owner access suspended
  until it is.

## Joiners, movers and leavers

- Access is requested through the access portal, with a reason, and approved by the system owner.
  Access granted by any other route is removed when found.
- When a person changes team, access granted for the old team ends after 30 days unless the new
  manager approves it again.
- When a person leaves, all access ends on their last working day. Shared credentials they knew
  are rotated within 2 working days.

## Service accounts

- Every service account has a named owning team. An account without one is disabled at the next
  review.
- Service account keys expire after 90 days at most. Keys that cannot expire need a written
  exception from the security team, renewed every year.

## Break-glass accounts

- Break-glass accounts are used only when normal access is unavailable during an incident.
- Every use is logged automatically and reviewed by the security team within 2 working days. The
  password is rotated after each use.

## Exceptions

Exceptions are requested from the security team in writing, with a reason and an end date of at
most 12 months. The security team keeps the list of exceptions and reviews it every quarter
together with the access lists.
