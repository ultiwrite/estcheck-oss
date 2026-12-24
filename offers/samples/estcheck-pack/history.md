# Commercial history

1 change(s) between 8 observation(s) across 1 surface(s).

| counterparty | surface | consequence | verdict | observed before | observed after | interval (h) |
|---|---|---|---|---|---|---|
| acme-payments.example | pricing | uncertain_consequence | unconfirmed_change | 2026-12-01T10:00:00Z | 2026-12-01T14:00:00Z | 4.0 |

**Reading the verdict column.** 1 unconfirmed change.

- `settled change`: an assertion moved and has not been seen to move back.
- `oscillating assertion`: the surface was seen returning to a state it had already left, so it is reported as instability rather than as commerce.
- `unconfirmed change`: content differs but nothing is marked material in either direction, so no commercial consequence is claimed.
- `unstable acquisition` / `presentation change`: no assertion moved at all.

A change is dated to the interval between the two observations that disagree. No effective date is claimed for any row: the source said nothing about when the new wording took effect, and neither does this table.

## What this history does not establish

- that every row is a commercial change: rows classified unstable_acquisition carry no assertion delta and repeat without consequence, which is what a changing render looks like rather than a changing policy
- that a change is still in force, or that anything changed during an unobserved interval
- that a change was effective on the observation date rather than before it
- that the surfaces listed are every surface the counterparty operates
