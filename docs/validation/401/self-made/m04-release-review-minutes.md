# Release 4.2 go or no-go review, 2026-06-18

Present: release manager (chair), QA lead, engineering leads for the API and the mobile app,
support lead, and the documentation writer.

## Test status

- Regression suite: 4,812 tests, 4,806 passed, 6 failed. Of the 6 failures, 4 are known flaky
  tests that also fail on the previous release; 2 are new and come from the same defect in the
  export feature.
- Performance: p95 latency of the search endpoint is 240 ms, against a target of 300 ms and 260
  ms in release 4.1.
- The mobile app passed review in both stores. It is held, not published.

## Open defects

- Export to spreadsheet drops the last row when a report has more than 10,000 rows. Severity
  high. A fix is ready but has not been through the full regression suite.
- Dark mode shows the wrong colour on the settings page. Severity low. Will ship in 4.2.1.

## Support readiness

- The support lead confirmed that the help center articles for the new sharing feature are
  translated into all 6 supported languages.
- Support asked for a known-issues note about the export defect if the release goes ahead
  without the fix.

## Decision

- No-go for 2026-06-19. The release moves to 2026-06-23, so that the export fix can run through
  the full regression suite on 2026-06-22.
- If the fix fails the suite, the release goes ahead on 2026-06-23 without it, with the export
  limited to 10,000 rows and a known-issues note.

## Actions

- API engineering lead: merge the export fix into the release branch by 2026-06-20.
- QA lead: full regression run on 2026-06-22 and a report to the chair by 17:00.
- Documentation writer: draft the known-issues note in case it is needed.
- Release manager: tell customers with scheduled upgrades about the new date.
