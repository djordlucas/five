# Verification: code checks what the model says

The primary metric of the experiment (verified outputs per run) needs a
mechanism, not a hope. In the news-desk test case a *fact* is verified; in
general, an output is verified when **code** — not the model — confirms it.

## The rule

A claim the model produces is kept only if code can check it against
something the agent actually read:

1. The model proposes a claim with its evidence: the source (URL/path) and
   the exact sentence on that page containing the claim, with every number in
   it.
2. Code fetches (or reads from the page cache in the workspace) that source
   and checks: the sentence exists on the page, and the claim's numbers match
   the sentence's numbers.
3. Only then is the claim written to the workspace output (e.g. the story
   file under `news/stories/`), with its source and the quoted sentence
   attached.

The model never marks its own output as verified. A run that ships zero
verified outputs is a failed run (DESIGN.md guardrail).

## Mechanics

- Pages the agent read are cached in the workspace (`pages/`) with their
  fetch time, so verification is offline and repeatable.
- The check is a pure function over (claim, page text) — unit-testable
  without a model; the test suite verifies the checker, never the model.
- Duplicate suppression: a claim whose words substantially match one already
  in the story is skipped (code, not model memory).

## Limits

- Verification covers claims checkable against read sources; anything else
  (opinion, synthesis) is labelled as such, never counted as verified.
- The news-desk specifics (feeds, stories, research jobs) are the test
  harness for this mechanism, not part of five's core.
