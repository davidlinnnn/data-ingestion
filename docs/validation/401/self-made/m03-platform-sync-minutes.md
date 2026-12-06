# Attendees

Platform team lead (chair), two platform engineers, the SRE on call this week, a product
manager for developer tools, and one observer from the security team. Notes taken by one of the
platform engineers.

## Agenda

1. Status of the container base image upgrade
2. Quota requests for the next quarter
3. Deprecating the old log shipper
4. Any other business

## 1. Container base image upgrade

- 64 of 81 services now build on the new base image. The remaining 17 are blocked on a native
  library that does not build on the new C library version.
- The security observer asked when the old image stops receiving patches. Answer: the vendor's
  support ends on 2026-09-30, so the upgrade must finish by the end of August to leave a month of
  margin.
- Decision: the platform team will publish a compatibility image with the old C library for the
  17 services, usable until 2026-08-31 only.
- Action: one platform engineer builds and documents the compatibility image by next week's sync.

## 2. Quota requests for the next quarter

- Requests total 2,400 CPU cores and 9 TB of memory, against 1,900 cores and 7 TB available.
- Most of the gap comes from two batch workloads that run only at night.
- Decision: batch workloads move to a separate node pool that scales to zero during the day.
  Their quota is granted on that pool only.
- The product manager will tell the two teams before the end of the week.

## 3. Deprecating the old log shipper

- 12 services still use the old shipper. It drops lines larger than 16 KB without warning.
- The SRE on call reported two incidents last month where stack traces were lost because of it.
- Decision: the old shipper is removed from the base image on 2026-07-01. Services that still
  need it after that date must ask for an exception, which needs the chair's approval.
- Action: the SRE on call sends the removal notice with migration steps today.

## 4. Any other business

- The next sync moves from Thursday to Wednesday because of a public holiday.
- Open question, not decided: whether quota reviews should be monthly instead of quarterly. To be
  discussed when the usage dashboards are ready.
