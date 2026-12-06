# Changelog

<!-- version list -->

## v1.1.2 (2026-12-06)

### Bug Fixes

- Clear stale goal fingerprints on unrecognized judge prompts
  ([`27bcb55`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/27bcb55d25790634f933b700fe77f57a708f460b))

- Invalidate evidence when native contract changes mid-judge
  ([`c158ca5`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/c158ca5c0b25912a82a549baba7033fe3aee13db))

- Isolate auxiliary correlation by Hermes profile
  ([`cd76775`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/cd767756c55384bd17d3a2db373c176d29053fd5))

- Measure evidence freshness within its goal scope
  ([`f7e4cc9`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/f7e4cc9482c5f139a800f6d0af0e47a6f0339b4f))

- Reject ambiguous and unmatched auxiliary replies
  ([`d385276`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/d38527626c3cda7da94a96fbf8716c4266155391))

- Report a consistent snapshot before schema initialization
  ([`6069a1b`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/6069a1b0ad71d3a9f640220f17eab2f7ced6b938))

- Reset idle streaks across stale cycles and changed scope
  ([`ffec74c`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/ffec74cce72f1b578381c59bbafe62a168bf252f))

- Safely open and close read-only report databases
  ([`6ae0896`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/6ae0896c5e829aff38db6b0106de8d4b309482d8))

- Serialize cycle read-modify-write in one SQLite transaction
  ([`d573f0a`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/d573f0ab926ba532a22282bc2245587cea2a3270))

- Skip unconsumed auxiliary stream observations
  ([`8b59e67`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/8b59e675868ebb7a316e23ef8e76d8eed9cb4b46))


## v1.1.1 (2026-12-06)

### Bug Fixes

- Bound escaped judge feedback size
  ([`bea095b`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/bea095b4cd09f81f4361dcd4e38db4d244679777))

- Disclose capped tool evidence in criterion history
  ([`d1faac9`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/d1faac9bce8fc3985ee8cf2569818317a84777b8))

- Isolate contract history by native goal creation time
  ([`ef27a2f`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/ef27a2fde6b05554387ac2c4546c8c09d987b385))

- Normalize and bound structured todo snapshots
  ([`d08d03f`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/d08d03f62a8efd6e458a57d306c66d77b831cacb))

- Preserve case in explicit artifact fingerprints
  ([`f4b561b`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/f4b561b1dd3a81a916a53eb83e88465e0027c1ea))

- Reject invalid native todo identities and statuses
  ([`4c48a12`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/4c48a12246b0f79adba92899ed2aa29902c3edcf))

- Require exact unambiguous rendered goal for turnless judges
  ([`84113fb`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/84113fb312771f6d35eb377e64fe9cc8986d29d6))

- Share bounded judge reply parsing with audit metadata
  ([`7a646e4`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/7a646e4a8ce81ec2ccfa6f1b67a41a0f9299bd9c))

- Tolerate deeply nested tool observation payloads
  ([`0c2a1b9`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/0c2a1b9a7146c393b51b921a064836b9564e83b4))

- Validate integer wait targets conservatively
  ([`1366b00`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/1366b00dc59c17c8121be8abc1cc4c4734da7bde))


## v1.1.0 (2026-12-05)

### Features

- Relay goal judge feedback and detect cross-turn TODO replay
  ([`079c93f`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/079c93f4390183477789f160ce5ef42ac267c089))


## v1.0.0 (2026-12-02)


## v0.8.0 (2026-12-02)

- Initial public release of the existing plugin.
- Native goal integration, regression tests and release automation.
