# Changelog

<!-- version list -->

## v1.4.0 (2026-12-06)

### Bug Fixes

- Keep quoted timestamps inside judge response evidence
  ([`a89be67`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/a89be67af52a5c47c54492e88729c7df54b1d417))

- Reset legacy stagnation streaks on native goal resume
  ([`4728055`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/47280556a26c6803ec8b935e20a2746ea8e854dd))

- Separate observed budget identity from verified final-response coverage
  ([`8390e12`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/8390e123f18e9f1f43f2f2fc1285ebccf418305e))

- Teach completion evidence to fit the native judge window
  ([`edee928`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/edee92888067cbdd7ac5a3be1bc3355e717abeec))

- Warn before the first completion report and disclose clipped evidence samples
  ([`0eb5aee`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/0eb5aee89d4da4cf4fe476437530e7dc02e6748c))

### Features

- Correlate asynchronous delegated child lifecycle with original goal scope
  ([`f425c3e`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/f425c3e7d49c1e481b386b7d656d3d0581c587e2))

- Detect rejected turns without new tool activity despite paraphrasing
  ([`9f75f99`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/9f75f9942e70d4a694cba40097beda7c9c36c5cc))

- Detect repeated exact observations across different tools
  ([`bdb0f2c`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/bdb0f2cbd4a37f726a12278a56cb36e37b3af688))

- Diagnose repeated native delegation input and browser errors
  ([`c08be3a`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/c08be3a2f14b48e5993090a57bc641871a36c3e4))

- Expose scoped session diagnostic coverage in local reports
  ([`17ee72e`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/17ee72e8e3eac6b078b6a6c417e0e0642aff76d4))

- Observe goal-turn API usage and provider failures independently
  ([`ca59264`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/ca59264a5562320659aa7f084755ef2598e5ff48))

- Preserve cycle-time delegation and wait observations
  ([`5798f5e`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/5798f5e4d6747e65323b612aad64e0ba505c0e40))

- Record and explain native judge evidence truncation
  ([`14210d2`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/14210d2995c2a20451d0bffd58d4b75b8ac157b2))

### Testing

- Exercise actual native judge truncation and rejected-turn feedback
  ([`6ab1f32`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/6ab1f32f828062adaaa7b057dec314358c913757))


## v1.3.1 (2026-12-06)

### Bug Fixes

- Bound judge message content assembly
  ([`2cf3a47`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/2cf3a478ee91f1be57a9692979dc15ba77f1d410))

- Expose bounded reference sampling and exclude incomplete trailing tokens
  ([`544f2db`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/544f2db4f66999cb94c18d47f649225e74a0b4c3))

- Handle malformed retained audit metadata in reports
  ([`e2c36a6`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/e2c36a69d4cbf55c6115b1707f38e6dd411bd53a))

- Honor the active Hermes home in standalone reports
  ([`c588b3d`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/c588b3ddea144421681c17f8875169cf7c69280b))

- Reject ambiguous judge reply JSON instead of promoting nested verdicts
  ([`cbff58e`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/cbff58e226bb5b86bc33c793b591e1ff4ef82ae9))

- Release consumed tool and judge state after failed persistence
  ([`e3ed261`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/e3ed261985d6c33d01c0bd5a6143dc70f66eeace))

- Treat invalid persisted timestamps as stale observations
  ([`50bd4f4`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/50bd4f4c98e5e50cc32418bb268a54d428215a32))

### Refactoring

- Model pending judge requests with immutable named fields
  ([`c9db5ae`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/c9db5ae0c43b725df87388b30075343e92732505))

### Testing

- Exercise native pre-LLM context collection and turn deduplication
  ([`e6700c9`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/e6700c9b91519d847fc72bc11487da8f27aa1e90))

- Verify concurrent SQLite observers preserve exact streaks and atomic evidence
  ([`9fd5e59`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/9fd5e5915f4351588b47b16c39c58e28a69889dd))


## v1.3.0 (2026-12-06)

### Bug Fixes

- Avoid duplicate retained judge report content in session state
  ([`0640130`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/0640130eb7dd225a2023b08f6d93490ce0c43475))

- Bound native state decoding and handle malformed rows
  ([`00f525f`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/00f525f83b1e99748e8bd711aa571b075a992db9))

- Initialize telemetry schema from persisted database version
  ([`a769ac1`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/a769ac128368022d008b6abd3b3352e35e7b9e3e))

- Reject auxiliary snapshots superseded by newer tool activity
  ([`6d8fd96`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/6d8fd967c2776c4d522c0159b4db1281ad5815d3))

- Resolve active goals without scanning all historical rows
  ([`b18d1a4`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/b18d1a4f4e09cc64b8737e539dc47c11730ce626))

### Documentation

- Explain scoped audit hardening and session report controls
  ([`a7118f4`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/a7118f43ad4aefb6702bc6891c8a9091106f7620))

### Features

- Expose TODO stagnation in verdict audit signals
  ([`286af22`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/286af22bf1f43231c08afab50716c4f6795a2e2b))

- Filter local goal reports by session and bounded history
  ([`1371f93`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/1371f93482aa5fcbf1deb1720d92b296b2d7faae))

### Testing

- Close SQLite transaction fixtures deterministically
  ([`2b48615`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/2b4861566bfe7cf372f401963f91744766bed99b))

- Exercise native plugin storage and preserve authoritative state
  ([`85a63fa`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/85a63fab3d98d51f694a21f49dfa9d0c8f4a64a0))


## v1.2.0 (2026-12-06)

### Bug Fixes

- Bound reference extraction before traversing tool payloads
  ([`3151e4a`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/3151e4a1a4a2e22d8fbd4c8704873a8d0045d878))

- Combine judge rejection feedback with idle stagnation advice
  ([`028d497`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/028d497562bc3ca3a15104cac0e2971a88f2cdce))

- Correlate retries with physical auxiliary attempt identity
  ([`444df53`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/444df532cd5875801648ee3936bd081a7af09f4c))

- Deduplicate native terminal tool hook identities
  ([`a5e3d9e`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/a5e3d9e986cf7d2faa1eb9caabaa4f470af4766b))

- Exclude judge transport and parse errors from feedback
  ([`adf9579`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/adf9579f57bce359df37cea6b19ad790bd529bf2))

- Expire abandoned auxiliary request snapshots
  ([`9614990`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/9614990c093070ce5c4c254b011a7d249be8359e))

- Hash malformed Unicode state without raising
  ([`08f22af`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/08f22af6be12da9c406a2c1e53f7581e8c794228))

- Isolate observed tool activity at native main-turn boundaries
  ([`823f61a`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/823f61a1d3add86e77628b2be558a0f166c22475))

- Reject boolean native gate exit codes as proof
  ([`761bfcb`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/761bfcb75400699749cfff998ac96d5be278f9ff))

### Features

- Distinguish blocked and cancelled tool observations
  ([`32f7d70`](https://github.com/isyuricunha/hermes-goal-supervisor/commit/32f7d70b10106b4bd4ecbd9c08a1ae97f210277e))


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
