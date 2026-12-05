# Security policy

Report suspected vulnerabilities privately through [GitHub security advisories](https://github.com/isyuricunha/hermes-goal-supervisor/security/advisories/new). Do not post credentials, private goals, session data, tool output or database contents in public issues.

The plugin is an opt-in extension that runs with the Hermes process's permissions. It does not override native approvals, contracts, or judge verdicts. Native judge rejection feedback is quoted as untrusted data within bounded
continuation context; it never authorizes a tool, changes a contract or
overrides a verdict. The plugin does not store raw reasons. Hermes itself
may retain turn context according to its normal history policy.
Keep Hermes and the plugin updated.
