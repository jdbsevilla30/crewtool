# Verification reference

Use the section for the profile reported by `crewtool.py --repo CHECKOUT info`. The wrapper's policy determines which selections are eligible and which evidence is accepted.

## Configured

Guarded is the only tier. The exact approved brief binds the published `.crewtool/project.json`, optional `.crewtool/project.md`, selected GitHub Actions workflow and target branch. Use the project's configured command and working directory for archive evidence. Map every acceptance ID. Cite the exact command and `archive-receipt` for a configured runner-owned check, or a complete observed output line for a worker-run check. Use additional read-only checks for criteria the archive results do not cover.

The wrapper requires a successful secret scan and validates every configured hosted job on the exact PR base and head. Use a manual merge commit with those two parents. Ticket closure requires the confirmed merge on the published target branch. Deployment and release procedures belong to the project.

For an externally completed ticket affected by a history rewrite, [rewritten merge recovery](usage.md#rewritten-merge-recovery) retains the original PR results and records fresh verification separately. The archived head and merge results each identify the commit actually tested.

## Guarded npm

Guarded is the only tier. The human approves the exact brief version. The wrapper validates host archive evidence for each acceptance ID and requires a successful secret scan. Hosted conventions and Automated tests must succeed for the exact PR base and head. Hosted Automated tests still runs root `npm test`. Preserve ticket commits in a manual merge commit.

Root `npm test` is the local default. Maintainers can publish `.crewtool/verification.json` on main to enable focused local npm scripts. The runner reads the file from the verified base commit. Set `fullSuite` to `true` if release rules require the full local suite. An approved brief requiring full local units also forces the full local suite. Unknown paths, uncertain impact, configuration changes and `broadPaths` fall back to the full suite.

```json
{
  "fullSuite": false,
  "broadPaths": ["src/bootstrap/*", "tests/integration/*"],
  "checks": {
    "test:orders": ["src/orders/*", "src/money/*", "tests/orders/*", "tests/helpers/*"],
    "test:billing": ["src/billing/*", "src/money/*", "tests/billing/*", "tests/helpers/*"]
  }
}
```

Each script must be an existing root npm script named `test:<name>` with a deterministic check. Patterns are case-sensitive, and `*` matches across directories. List all source, test, fixture, dependency and configuration inputs a script reads, including inputs reached through npm pre and post scripts. A change to a shared input selects every check that lists it. The approval can also require published focused scripts for a criterion regardless of which paths changed. Every changed path other than the root changelog must be covered to use focused verification. Use broad paths for changes whose impact cannot be proven with the focused scripts. Review the mapping whenever dependencies or test coverage change.

Successful focused results are reusable when the command, matching Git entries, archive configuration, runner and environment match. Recorded results retain their source revision and are bound to the current revision when admitted as evidence. A focused assertion failure triggers a base run of the same script. A matching base failure is existing, and a passing base followed by a matching head failure supports a code defect. A passing head probe after failure indicates a flaky check and remains diagnostic evidence. Environment and infrastructure errors stay at the failing stage. Ambiguous failures require investigation. Independent selected checks can still complete, and failed required checks block delivery.

## Legacy profile

| Tier | Local | Hosted |
| --- | --- | --- |
| Guarded | Root `npm test` and applicable mapped checks | Root `npm test` |
| Guided | Root `npm test` and applicable mapped checks | Full suite unless a valid authorization permits omission |
| UI Only | Approved rendering and interaction commands with observable results | Full suite unless a valid authorization permits omission |

Recommend Guarded for logic, mixed or uncertain changes. Reserved tickets, hosted requirements and control changes require Guarded. Guided requires locally provable acceptance. UI Only requires an explicitly selected cosmetic change limited to simple literal CSS colors or static display labels and associated changelog evidence. Changes to events, state, validation, accessibility behavior, tests, configuration, workflow or executable code disqualify it. Retain applicable build, integration, regression, data, conventions and scan checks at every tier.

Hosted omission is unavailable with the shipped signer registry. If signers are separately provisioned, follow the [hosted authorization procedure](usage.md#hosted-authorization).

## Acceptance evidence

Plan a concrete check for each acceptance ID. Identify the environment, prerequisites and observable result. Flag human-only observations whose evidence has no supported method under the proposed tier.

Verification cites the exact successful command and its runner receipt or a complete nonblank line from its latest worker-run output, preserving spacing and excluding the line ending. Root `npm test` must appear as its own mapped check when required. UI Only must map both approved commands. The wrapper binds the entire command output digest into local and signed evidence and checks the current base and head. Keep isolated failure probes separate from restored successful runs. A skipped check cannot substitute for required local evidence. Keep hosted results pending until observed. Review actual results and current hosted evidence before merge and after PR edits.
