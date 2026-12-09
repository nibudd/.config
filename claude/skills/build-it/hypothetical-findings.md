# Hypothetical findings

Read this file before you report or judge a finding. It sets which findings about future change are in scope.

## The test

Ask: does the failure occur with the code as it is now, or only after someone edits it?

## Keep

- A defect that the current code has.
- A finding about architecture or code structure that directs a future change to the correct place.
- A gap in test coverage. An acceptance criterion or a behaviour that the diff adds has no test that runs it. Or its test passes when you delete the logic.

## Drop

- A test, an assertion, or guard code for a situation that the current code cannot reach. The failure needs a named future edit to code that is correct now.

## Examples

Keep: a function returns the wrong value for an input that a caller passes today.

Keep: a new branch has no test, and a test that claims to cover it passes when you delete the branch.

Drop: "If someone later changes the loop to run in parallel, the shared counter races. Add a test that fails then." The loop is sequential now and the counter is correct.

Drop: "Add a guard in case a caller passes `None`." No caller passes `None`, and the signature does not allow it.
