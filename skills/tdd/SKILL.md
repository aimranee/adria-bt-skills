---
name: tdd
description: Test-driven development, the red-green loop and what makes a test worth keeping. Use whenever a feature is built or a bug fixed test-first, whenever tests are written or changed, or when the user says "TDD", "red-green-refactor", "write the tests first", "add integration tests", "écris les tests d'abord", "en TDD" or "ajoute des tests".
---

# Test-Driven Development

TDD is the red → green loop. This skill is the reference that makes that loop produce tests worth keeping: what a good test is, where tests go, the anti-patterns, and the rules of the loop. Every section applies on every cycle: consult them before and during the loop, not after.

When exploring the codebase, read `GLOSSARY.md` (if it exists) so test names and interface vocabulary match the project's domain language, and respect the decision records in `docs/adr/` for the area you are touching.

Speak to the user in the language they write in, French or English. Test names follow the language the repository's tests already use.

## Asking the user

Ask one question at a time, in the user's language, with the AskUserQuestion tool. Look the answer up first, then offer what you found:

- **Options**: at most three, each naming its outcome ("Start DEMO-14", not "Yes"). The recommended one comes first, with `(Recommended)` (`(Recommandé)` in French) at the end of its label and the reason in its description. With no basis for a recommendation, leave the mark out.
- **The user's own answer**: the tool adds that row itself, so never add one.
- **A single proposal**: the second option is what happens without it, such as "Leave this day out".
- **More than three candidates**: offer the best three, list the others above, and say in the question that they can be typed.
- **Nothing to propose**: ask in plain text.
- **What the question says**: the user may see nothing else while it is open, so it names what is decided: the ticket, the day, the person.

If the tool is not available, ask in plain text with numbered options.

## What a good test is

Tests verify behaviour through public interfaces, not implementation details. Code can change entirely; tests shouldn't. A good test reads like a specification: "user can checkout with valid cart" tells you exactly what capability exists, and it survives refactors because it doesn't care about internal structure.

See [tests.md](tests.md) for examples and [mocking.md](mocking.md) for mocking guidelines.

## Which behaviours to test

When the work has a ticket, its acceptance criteria are the behaviours to start from. If the ticket is not already in the conversation, take the key the user gave, else the one in the current branch name, and run `adria ticket get <KEY>`. If `adria` is not found, run `python "${CLAUDE_PLUGIN_ROOT}/cli/adria.py" ticket get <KEY>` instead.

When that fails, show its `error:` line and run `adria context --json`: if `ready` is false, name what is in `missing` and suggest `/adria-bt:setup`. Then carry on from what the user described, saying the ticket was not read. The loop needs no Jira.

## Seams: where tests go

A **seam** is the public boundary you test at: the interface where you observe behaviour without reaching inside. Tests live at seams, never against internals.

**Test only at pre-agreed seams.** Before writing any test, write down the seams under test and confirm them with the user. You can't test everything, so agreeing the seams up front is how testing effort lands on the critical paths and complex logic instead of every edge case.

Seams already agreed count as confirmed: those settled in this conversation, and those under "Testing Decisions" in the feature's spec, `.scratch/<feature>/spec.md` in the product folder (the working folder, or its parent when the working folder is one of several sibling repositories). Ask only about what they leave out.

Otherwise, propose the seams in one question, recommending your choice, with a one-line note for each on what it catches and what it misses. "Seam" is your word, not the user's: name what the tests will call and what they will check, for example "Shall the tests call the `GET /invoices.csv` handler and check the status and the CSV text, and nothing below it?" Prefer an existing seam to a new one, and the highest one that still reaches the behaviour.

When the shape of the interface is itself in question, aim for a **deep module**: a lot of behaviour behind a small interface, where the interface is everything a caller must know (signature, ordering, error modes, configuration), not only the signature. Callers and tests cross the same seam, so wanting to test _past_ the interface usually means the module has the wrong shape. Accept dependencies instead of creating them, return results instead of producing side effects, and add a seam only where something really varies across it.

## Anti-patterns

- **Implementation-coupled**: mocks internal collaborators, tests private methods, or verifies through a side channel (querying the database instead of using the interface). The tell: the test breaks when you refactor but behaviour hasn't changed.
- **Tautological**: the assertion recomputes the expected value the way the code does (`expect(add(a, b)).toBe(a + b)`, a snapshot derived by hand the same way, a constant asserted equal to itself), so it passes by construction and can never disagree with the code. Expected values must come from an independent source of truth: a known-good literal, a worked example, an acceptance criterion, the spec.
- **Horizontal slicing**: writing all tests first, then all implementation. Bulk tests verify _imagined_ behaviour: you test the _shape_ of things rather than user-facing behaviour, the tests go insensitive to real changes, and you commit to test structure before understanding the implementation. Work in **vertical slices** instead: one test → one implementation → repeat, each test a **tracer bullet** that responds to what the last cycle taught you.

## Rules of the loop

- **Red before green.** Write the failing test first, run it and see it fail for the reason you expect, then write only enough code to pass it. Don't anticipate future tests or add speculative features.
- **One slice at a time.** One seam, one test, one minimal implementation per cycle.
- **Refactoring is not part of the loop.** It belongs to the review stage (`adria-bt:code-review`), not the red → green implementation cycle.

The loop is over when every behaviour agreed for this work has a test that was red and is now green. One that has to stay as it is has a test that was green before the change and still is.

## Next

When another skill called this one, return to it. When the user asked for it directly, say in a few lines what is now covered and what is not, then propose the next step and stop: a bulleted list, one option per item, any slash command in backticks, with a few words on what it does.

- `/adria-bt:code-review` reviews the changes against the ticket and the repository's standards, and is where refactoring comes up.
