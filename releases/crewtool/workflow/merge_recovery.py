"""Explicit, local-only reconciliation of a configured PR across a history rewrite."""

import json
from pathlib import Path
import re

if __package__:
    from . import run as w
else:
    import run as w


TIMELINE = """
query($owner:String!, $name:String!, $number:Int!) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      state isCrossRepository baseRefName baseRefOid headRefOid
      timelineItems(first:100, itemTypes:[BASE_REF_FORCE_PUSHED_EVENT,HEAD_REF_FORCE_PUSHED_EVENT]) {
        pageInfo { hasNextPage }
        nodes {
          __typename
          ... on BaseRefForcePushedEvent { id beforeCommit { oid } afterCommit { oid } }
          ... on HeadRefForcePushedEvent { id beforeCommit { oid } afterCommit { oid } }
        }
      }
    }
  }
}"""


def oid(value):
    w.require(isinstance(value, str) and re.fullmatch("[a-f0-9]{40}", value), "Missing full commit ID")
    return value


def timeline(s, number):
    owner, name = s["repo"].split("/")
    result = w.gh("api", "graphql", "-f", "owner=" + owner, "-f", "name=" + name,
                  "-F", f"number={number}", "-f", "query=" + TIMELINE)
    w.require(not result.get("errors"), "Incomplete GitHub timeline")
    pr = result["data"]["repository"]["pullRequest"]
    events = pr["timelineItems"]
    w.require(pr["state"] == "MERGED" and pr["isCrossRepository"] is False
              and pr["baseRefName"] == s["target"] and events["pageInfo"]["hasNextPage"] is False,
              "Expected a complete timeline from a merged PR on the same target")
    changes = {}
    for event in events["nodes"]:
        kind = event["__typename"]
        w.require(kind in ("BaseRefForcePushedEvent", "HeadRefForcePushedEvent")
                  and kind not in changes and event["id"], "Ambiguous force-push history")
        changes[kind] = dict(id=event["id"], before=oid(event["beforeCommit"]["oid"]),
                             after=oid(event["afterCommit"]["oid"]))
    base = changes.get("BaseRefForcePushedEvent")
    w.require(base and base["after"] == pr["baseRefOid"] and base["before"] != base["after"],
              "Missing target rewrite evidence")
    if number == s["number"]:
        head = changes.get("HeadRefForcePushedEvent")
        w.require(head and head["before"] == s["verified"] and head["after"] == pr["headRefOid"],
                  "Missing ticket branch rewrite evidence")
    return changes


def tree(sha):
    return w.git("rev-parse", oid(sha) + "^{tree}")


def parents(sha):
    return w.git("show", "-s", "--format=%P", oid(sha)).split()


def confirm_merge(s, sha, parent, head):
    w.require(parents(sha) == [parent, head], "Wrong merge parents")
    commit = w.api(s, "/commits/" + sha)
    w.require(commit["sha"] == sha and [p["sha"] for p in commit["parents"]] == [parent, head]
              and commit["commit"]["tree"]["sha"] == tree(sha)
              == w.git("merge-tree", "--write-tree", parent, head),
              "Merge differs from the clean, ordered integration")


def lineage(s, pr, witness, main):
    """The PR may have merged before the rewrite, or stayed open across it."""
    events = timeline(s, witness)
    before, after = (events["BaseRefForcePushedEvent"][k] for k in ("before", "after"))
    old, verified = oid(s["base"]), oid(s["verified"])
    current = oid(w.head())
    pr_merge = oid(pr["mergeCommit"]["oid"])
    current_parents = parents(current)
    w.require(current != verified and parents(verified) == [old] and len(current_parents) == 1
              and w.published_branch("refs/heads/" + s["branch"]) == current,
              "Expected the published, rewritten single ticket commit")
    base, = current_parents
    if witness == s["number"]:
        w.require(pr["headRefOid"] == events["HeadRefForcePushedEvent"]["after"] == current
                  and pr["baseRefOid"] == after and w.git("merge-base", before, verified) == old
                  and w.git("merge-base", after, current) == base, "PR rewrite coordinates changed")
        parent, merge = after, pr_merge
    else:
        # The target's *before* OID must be the original confirmed PR merge.
        w.validate_pr(s, pr)
        w.require(pr["baseRefOid"] == old and before == pr_merge, "Unrelated target rewrite")
        confirm_merge(s, before, old, verified)
        parent, merge = base, after
    confirm_merge(s, merge, parent, current)
    w.git("merge-base", "--is-ancestor", merge, main)
    # Require byte-exact forward and inverse replay, including modes and unrelated files.
    for source, dest, commit, expected in ((old, base, verified, current), (base, old, current, verified)):
        w.require(w.git("merge-tree", "--write-tree", "--merge-base=" + source, dest, commit)
                  == tree(expected), "The rewritten ticket does not replay exactly")
    for ref in {old, verified, base, current, parent, merge, main, before, after}:
        w.project_contract(s, base=ref)
    for start, end in ((old, verified), (base, current), (parent, merge)):
        paths = w.implementation.changed_paths(start, end)
        w.require(paths == s["paths"] and w.allowed_paths(paths, s["plan"]["paths"], "guarded")
                  and w.policy.safe_scope(start, end, paths, "guarded"), "Ticket scope changed")
    w.check_commits(base, current, s["key"])
    return dict(witness=witness, events=events, originalBase=old, originalHead=verified,
                prMerge=pr_merge, base=base, head=current, parent=parent, merge=merge, targetTip=main)


def complete(page, field):
    items = page[field]
    w.require(isinstance(items, list) and 0 < len(items) == page["total_count"] <= 100,
              "Incomplete or empty hosted evidence")
    return items


def hosted(s, base, head, rollup=None):
    """Every run, job and check must agree. Multiple runs may have the same job name."""
    config = w.project_contract(s)
    runs = complete(w.api(s, f"/actions/workflows/{config.workflow}/runs"
                          f"?event=pull_request&head_sha={head}&per_page=100"), "workflow_runs")
    checks = complete(w.api(s, f"/commits/{head}/check-runs?per_page=100"), "check_runs")
    expected = {}
    receipts = {}
    for run in runs:
        rid = run["id"]
        w.require(type(rid) is int and rid > 0 and str(rid) not in receipts
                  and type(run["run_attempt"]) is int and run["run_attempt"] > 0
                  and type(run["check_suite_id"]) is int and run["check_suite_id"] > 0
                  and run["event"] == "pull_request" and run["head_sha"] == head
                  and run["head_branch"] == s["branch"] and run["head_repository"]["full_name"] == s["repo"]
                  and run["path"] == w.project.WORKFLOWS + config.workflow
                  and run["display_title"] == f"PR {s['number']} at {base}..{head}"
                  and run["status"] == "completed" and run["conclusion"] == "success",
                  "Unexpected, stale or unsuccessful PR run")
        jobs = complete(w.api(s, f"/actions/runs/{rid}/jobs?filter=latest&per_page=100"), "jobs")
        w.require(sorted(j["name"] for j in jobs) == sorted(config.jobs), "Missing or duplicate hosted jobs")
        urls = {}
        for job in jobs:
            url = f"https://github.com/{s['repo']}/actions/runs/{rid}/job/{job['id']}"
            w.require(type(job["id"]) is int and job["id"] > 0
                      and job["id"] not in expected and job["html_url"] == url
                      and job["run_id"] == rid and job["run_attempt"] == run["run_attempt"]
                      and job["head_sha"] == head and job["status"] == "completed"
                      and job["conclusion"] == "success", "Conflicting hosted job")
            expected[job["id"]] = (job["name"], url, run["check_suite_id"])
            urls[job["name"]] = url
        receipts[str(rid)] = dict(attempt=run["run_attempt"], jobs=urls)
    w.require(len(checks) == len(expected) and {c["id"] for c in checks} == expected.keys()
              and all(c["app"]["slug"] == "github-actions" and c["head_sha"] == head
                      and c["status"] == "completed" and c["conclusion"] == "success"
                      and (c["name"], c["details_url"], c["check_suite"]["id"]) == expected[c["id"]]
                      for c in checks), "Missing or conflicting commit checks")
    if rollup is not None:
        w.require(all(c["status"] == "COMPLETED" and c["conclusion"] == "SUCCESS" for c in rollup)
                  and sorted((c["name"], c["detailsUrl"]) for c in rollup)
                  == sorted((name, url) for name, url, _ in expected.values()), "PR rollup differs from jobs")
    return dict(base=base, head=head, runs=receipts)


def completed(state, name):
    stage = state["stages"][name]
    w.require(stage["status"] == "completed" and w.stages.checksum(stage["result"]) == stage["resultDigest"],
              f"Missing or changed {name} evidence")
    return stage["result"]


def original_evidence(folder, s, ticket, pr, brief):
    title, body = w.publication_material(folder, s, ticket, brief)
    w.validate_pr_report(s, pr)
    w.require(title == pr["title"] == w.git("show", "-s", "--format=%s", "HEAD")
              and w.digest(body) == s["prEvidence"] and w.policy.MARKER not in body,
              "Original publication evidence changed")
    local = s["local"]
    archive = completed(s, "archive-units")
    review = completed(s, "verification-review")
    completed(s, "verification-scan")
    completed(s, "commit-checks")
    command = w.project_contract(s).command
    checks = local["checks"]
    w.require(review["ok"] is True and review["local"] == local
              and w.digest(w.policy.canonical(local)) == s["localDigest"]
              and local["base"] == s["base"] and local["head"] == s["verified"] == s["head"]
              and local["diff"] == w.policy.changes(s["base"], s["head"])[0]
              and local["ticket"] == s["key"] and local["version"] == s["approval"]
              and local["decision"] == s["decision"] and local["tier"] == "guarded"
              and local["publicationAssessment"] == w.PUBLICATION_ASSESSMENT
              and {c["id"] for c in checks} == set(s["criteria"])
              and all(c["outcome"] == "passed" and c["outputDigest"] for c in checks)
              and archive["head"] == s["head"] and archive["command"] == command
              and any(c["command"] == command and c["archiveHead"] == s["head"]
                      and c["inputDigest"] == s["stages"]["archive-units"]["input"]
                      and c["outputDigest"] == w.output_digest(archive["aggregated_output"])
                      and w.valid_observation(archive, c["result"]) for c in checks),
              "Incomplete original verification evidence")


def snapshot(folder, s, witness):
    w.require(w.crewtool_profile() == w.project.PROFILE and s["phase"] == "publish"
              and s["auto"] is False and s["armed"] is False and not s.get("previouslyArmed")
              and s["status"] == w.tracker_states(s)[1] and s["key"] == folder.name
              and not {"pendingStatus", "pendingEvidence", "pendingPrReceipt", "mergeSHA", "legacyAttestation",
                       "revalidatingPR", "pendingTree", "pendingDraft", "rewriteEvidence"}.intersection(s)
              and not s.get("blocked") and w.selection(s) == "guarded",
              "Expected a published manual Guarded checkpoint awaiting confirmation")
    w.validate_history(s)
    brief = w.approved(folder, s)
    w.require(str(Path.cwd()) == s["worktree"] and w.origin() == s["repo"]
              and Path(w.git("rev-parse", "--git-common-dir")).resolve() == folder.parent.parent
              and w.git("branch", "--show-current") == s["branch"] == "feature/" + s["key"]
              and not w.git("replace", "--list"), "Unexpected recovery checkout")
    w.clean()
    ticket = w.ticket(s["key"])
    done = w.tracker_states(s)[2]
    w.eligible(ticket, done, s["key"])
    w.require(ticket["state"] == dict(name=done, type="completed") and w.fingerprint(ticket) == s["inputs"],
              "Original ticket inputs or external completion changed")
    pr = w.pr(s)
    w.require(pr["state"] == "MERGED" and pr["baseRefName"] == s["target"] == w.target_branch()
              and pr["headRefName"] == s["branch"] and pr["isCrossRepository"] is False
              and not pr["autoMergeRequest"] and pr["url"] == s["url"]
              == f"https://github.com/{s['repo']}/pull/{s['number']}", "Unexpected merged PR")
    original_evidence(folder, s, ticket, pr, brief)
    proof = lineage(s, pr, witness, w.fetch_main(folder))
    changed_pr = pr["headRefOid"] != s["verified"]
    rollup = pr["statusCheckRollup"]
    w.require(isinstance(rollup, list) and rollup, "Missing PR checks")
    proof["originalCI"] = hosted(s, s["base"], s["verified"], None if changed_pr else rollup)
    if changed_pr:
        proof["mergedCI"] = hosted(s, proof["parent"], proof["head"], rollup)
    return proof, ticket, brief


def verify(folder, s, proof, ticket, brief, retry):
    """Keep the historical publication separate from evidence for the new head."""
    folder.mkdir(exist_ok=True, mode=0o700)
    w.require(folder.resolve() == folder, "Unexpected recovery directory")
    state = {k: s[k] for k in (
        "key", "repo", "worktree", "branch", "target", "project", "auto", "status", "transitions", "inputs",
        "plan", "recommendation", "decision", "approvedDecision", "approval", "version", "revision", "criteria")}
    state.update(phase="verification", base=proof["base"], head=proof["head"],
                 rewrite={k: proof[k] for k in ("originalBase", "originalHead", "parent", "merge")})
    state["binding"] = w.stages.checksum(state)
    saved = folder / "state.json"
    if saved.exists():
        previous = w.decisions.checkpoint(json.loads(saved.read_text(encoding="utf8")))
        w.require(all(previous.get(k) == v for k, v in state.items())
                  and previous["sessions"][:len(s["sessions"])] == s["sessions"],
                  "Recovery inputs changed. Preserve the previous evidence for inspection.")
        # A completed review can outlive a failed scan. Restore the worker's
        # evidence as well as its stage, without importing any publication state.
        for key in ("checkpointSchema", "stages", "currentStage", "sessions", "workerCheckpoint", "implementationContext",
                    "inspectionEvidence"):
            if key in previous:
                state[key] = previous[key]
    else:
        state.update(stages={}, sessions=list(s["sessions"]))
    if retry:
        w.require(state["stages"].get(retry, {}).get("status") in ("failed", "running"),
                  "That recovery stage is not awaiting a retry")
    w.check(dict(state, **{k: s[k] for k in ("ticketContract",) if k in s}), external_done=True, snapshot=ticket)
    config = w.project_contract(state)
    ledger = w.stages.Recovery(folder, state, w.save, w.redact, retry)
    merge = proof["merge"]
    inputs = [w.full_archive_inputs(state, w.archive_environment(config)), proof["parent"], merge]
    integration = ledger.run("archive-merge", inputs, lambda: w.observed_archive_check(
        "archive-merge", merge, config=config, merge_parent=proof["parent"]))
    w.require(integration["head"] == merge and integration["command"] == config.command
              and integration["exit_code"] == 0 and integration["status"] == "completed"
              and integration["aggregated_output"].strip(), "Invalid merge archive evidence")
    units, supplements = w.run_host_checks(state, ledger, s["paths"])
    # Scan both immutable ranges before review. Repeat on resume, but bind the
    # review to the checked ranges and tool inputs, not the wall-clock time.
    scans = []
    for base, head in ((state["base"], state["head"]), (proof["parent"], merge)):
        subject = dict(state, base=base, head=head)
        scans.append(dict(base=base, head=head, inputs=w.stages.checksum(w.scan_inputs(subject)),
                          **w.scan(subject)))
    title, body = w.publication_material(folder.parent, s, ticket, brief)
    w.require(w.digest(body) == s["prEvidence"], "Original PR body changed before review")
    evidence = dict(originalPR=dict(title=title, url=s["url"], body=body),
                    passedScans=[dict(base=r["base"], head=r["head"], inputs=r["inputs"]) for r in scans],
                    passedCI={key: proof[key] for key in ("originalCI", "mergedCI") if key in proof})
    choice = w.worker_selection("verification-review", state, ticket, w.routing_config())
    review_inputs = w.stage_input(
        state, w.agent_environment(), state["binding"], units["inputDigest"],
        w.output_digest(units["aggregated_output"]), w.output_digest(integration["aggregated_output"]),
        w.stages.checksum(evidence),
        producer=["rewrite-review", w.WORKER_REVIEW_CONTRACT, w.PUBLICATION_ASSESSMENT])

    if supplements:
        review_inputs.append([[entry["command"], entry["inputDigest"], w.output_digest(entry["aggregated_output"])]
                              for entry in supplements])

    def review():
        result = w.session(folder, state, ticket, brief, units=units, supplements=supplements, task="verification-review",
                           selection=choice, recovery_evidence=evidence)
        if not result["ok"]:
            raise w.stages.StageFailed(result["report"], category="verification")
        w.changelog(state["base"], state["head"], result["report"].replace("\r\n", "\n"))
        return result

    result = ledger.run("verification-review", review_inputs, review, worker=w.routing_receipt(choice))
    w.require(result["ok"] is True, "Verification did not pass")
    report = result["report"].replace("\r\n", "\n")
    local = result["local"]
    fresh = dict(state, phase="delivery", verified=state["head"], local=local,
                 localDigest=w.digest(w.policy.canonical(local)))
    w.reassess(folder, fresh)
    return dict(localDigest=fresh["localDigest"], reportDigest=w.digest(report), scans=scans,
                archiveDigest=w.output_digest(integration["aggregated_output"]),
                ledgerDigest=w.stages.checksum(state))


def recover(folder, s, witness, retry=None):
    action = f"recover-merge {s['key']} {witness}"
    private = folder / "merge-recovery"
    try:
        proof, ticket, brief = snapshot(folder, s, witness)
        receipt = verify(private, s, proof, ticket, brief, retry)
        w.require(snapshot(folder, s, witness) == (proof, ticket, brief),
                  "Recovery evidence changed during verification")
        w.clean()
        w.require(w.head() == proof["head"] and w.git("branch", "--show-current") == s["branch"],
                  "Checkout changed during recovery")
        w.require(json.loads((folder / "state.json").read_text(encoding="utf8")) == s
                  and w.stages.checksum(json.loads((private / "state.json").read_text(encoding="utf8")))
                  == receipt["ledgerDigest"], "Checkpoint changed during recovery")

        # One local transition. Leave all original verification and publication evidence intact.
        evidence = dict(proof, verification=receipt, approval=s["approval"], originalLocal=s["localDigest"])
        candidate = dict(s, rewriteEvidence=evidence, rewriteDigest=w.stages.checksum(evidence),
                         mergeSHA=proof["merge"], prStatus="MERGED", transitions=list(s["transitions"]))
        for name in ("blocker", "mergeBlocker"):
            candidate.pop(name, None)
        w.record_transition(folder, candidate, w.tracker_states(s)[2])
    except (RuntimeError, OSError, ValueError, TypeError, KeyError, w.subprocess.SubprocessError) as error:
        stage = getattr(error, "stage", None)
        if stage in ("archive-merge", "archive-units", "verification-review") or w.project.archive_check_stage(stage):
            record = json.loads((private / "state.json").read_text(encoding="utf8"))["stages"][stage]
            if w.stages.stage_retryable(stage, record):
                action += " --retry-stage " + stage
        raise w.stages.StageFailed(
            w.operator_error(error), category=getattr(error, "category", "evidence"),
            recommendation="Resolve the recorded discrepancy before retrying recovery", action=action) from error

    print(s["url"], proof["merge"], "Confirmed external completion after verified recovery")


def confirmed_merge(folder, s):
    proof = s.get("rewriteEvidence")
    w.validate_history(s)
    w.require(isinstance(proof, dict) and w.stages.checksum(proof) == s.get("rewriteDigest")
              and s["phase"] == "done" and s["status"] == w.tracker_states(s)[2]
              and s["mergeSHA"] == proof["merge"]
              and proof["originalHead"] == s["verified"] == s["head"] and s["base"] == proof["originalBase"]
              and w.digest(w.policy.canonical(s["local"])) == s["localDigest"] == proof["originalLocal"]
              and s["approval"] == proof["approval"],
              "Recovered merge identity changed")
    w.approved(folder, s)
    ledger = json.loads((folder / "merge-recovery/state.json").read_text(encoding="utf8"))
    w.require(w.stages.checksum(ledger) == proof["verification"]["ledgerDigest"]
              and ledger["head"] == proof["head"] and ledger["base"] == proof["base"]
              and ledger["approval"] == s["approval"], "Recovered verification changed")
    return s["mergeSHA"]
