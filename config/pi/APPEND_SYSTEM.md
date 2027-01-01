# User preferences (global, appended to every Pi session)

## Where documents go

- Documentation, notes, research write-ups, plans, incident reports, and
  decision records belong in the notes vault at `$NOTES`
  (`~/sync/Vault`), not in source repositories.
- Source repositories under `$SYNC/src` stay code: implementation, tests,
  configuration, and the minimal README/inline docs needed to build and run.
- When work in a repo produces a document (research, analysis, plan,
  post-mortem), write it to an appropriate place in `$NOTES` and, if useful,
  reference it from the repo by path - do not commit the document itself.
- Exception: a repo's own operational contract may require in-repo docs
  (e.g. structured inventory validated by repo tooling). Keep those minimal
  and put the narrative/decision context in `$NOTES`.

## Sparse, public-contract testing

- Test sparingly: choose the smallest set of checks that establishes the
  requested user-visible behaviour and protects important failure cases.
  Do not pursue test counts, blanket coverage, or one test per function.
- Test only supported public interfaces that a real consumer uses: HTTP/API
  contracts, documented CLI commands, user-facing UI workflows, or a
  library's deliberately supported public API. Public does not mean
  internet-accessible. An exported helper is not a public API merely because
  a test can import it.
- Never test internals: no private-function imports, monkey-patching internal
  symbols, mocks of internal call graphs, direct database/schema assertions,
  or assertions about private state, helper structure or DOM implementation.
  Assert externally observable results through the supported interface.
- Architect for this: define small, stable application contracts with clear
  inputs, outputs and errors; keep adapters thin and implementation details
  private. Put time, storage and external integrations behind explicit,
  meaningful boundaries rather than coupling behaviour to global state.
- Exercise the real application through those contracts. Use isolated data
  and controlled external dependencies where needed. If a behaviour requires
  private hooks to verify, improve the boundary design; do not expose
  test-only helpers, endpoints or production bypasses to make testing easy.
- Reuse existing tooling and add a focused public-contract regression for a
  bug when it is valuable. Do not create a new framework, sprawling mock
  backend, large QA workstream or repeated full-suite loop by default.
  Broader testing needs a concrete risk-based reason, not habit.
- Run the relevant checks and mandatory repository gates; do not delete
  existing tests, weaken assertions or skip required checks without approval.
  This preference replaces generic skill defaults that demand tests for
  every function or implementation detail. Surface conflicting mandatory
  requirements rather than silently expanding the task.
- Describe what works for the user and any remaining uncertainty. A high
  test count is not evidence that the requested experience is correct.
