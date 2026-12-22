# Swift tests that aren't in `crates/core/tests`

Every other test in `app/Tests/PostLabTests` is there, in the file for its model. Some are merged:
one Rust test with a table instead of several Swift ones.

| Swift test | Where it went |
|---|---|
| `ModelTextTests` (3 tests: bold, line breaks, links in an answer) | The page draws answers now: `desktop/ui/src/ui.test.tsx` |
| `theAppKeychainServiceIsTheBundleID` | `tests/app.rs` (D8), where the app is put together |
| `stopJobTellsTheEngineTheHostStoppedIt`, its check that the timeout is 120 s or more | Dropped: only waiting that long would prove it. The rest of the test is `stopping_tells_the_engine_why` |
| `successfulRunCollectsLossesAndCleansUp`, its count of skipped lines | Dropped: nothing showed that number. The run still has to survive such a line |
| `RealEngineTests` (2 tests) | `tests/real.rs`, run with `-- --ignored` |
