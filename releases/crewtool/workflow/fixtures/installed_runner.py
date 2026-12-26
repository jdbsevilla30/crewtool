"""External service fixtures for the installed runner subprocess."""

import hashlib
import json
import os
from pathlib import Path
import sys
from uuid import uuid4


root = Path(os.environ["CREW_FIXTURE"])


def event(**fields):
    with (root / "events.jsonl").open("a", encoding="utf8") as stream:
        stream.write(json.dumps(fields) + "\n")


def install(w):
    def linear(query, **variables):
        started = root / "started"
        states = [dict(id=str(i), name=name, type=kind) for i, (name, kind) in enumerate(
            zip(("Ready for AI", "In Progress", "Done"), ("unstarted", "started", "completed")))]
        if "mutation" in query:
            assert variables["state"] == "1", variables
            started.touch()
            return {"issueUpdate": {"success": True}}
        connection = dict(nodes=[], pageInfo={"hasNextPage": False})
        return {"issue": dict(identifier="EX-1", id="fixture", title="Add fixture behavior",
                              description="Implement AC1", url="https://example.test/EX-1",
                              assignee=dict(id="fixture", name="Fixture"), comments=connection,
                              inverseRelations=connection, state={key: value for key, value in
                                   states[int(started.exists())].items() if key != "id"},
                              team=dict(key="EX", states=dict(connection, nodes=states)))}

    def model(args, prompt, env, log):
        job = json.loads(prompt.splitlines()[-1])
        phase = job["phase"]
        changed = Path("edit.txt")
        fixture = os.environ["CREW_FIXTURE_MODE"]
        changed_dependency = fixture == "changed-dependency"
        context = dict(inspected=[], dependencies=[], symbols=[], decisions=[], components=[],
                       expansion="", blocker="", resolution="")
        result = dict(ok=True, report="AC1 fixture behavior", paths=["edit.txt"], escalation="")
        commands = []
        role = "draft-review" if job.get("reviewDraft") else phase
        event(worker=role, head=job["head"])
        if phase == "planning":
            result.update(impact="logic", reason="Fixture logic", hosted=True, units=True,
                          render="", interaction="", criteria=["AC1"])
            if changed_dependency:
                result["paths"].append("dep.txt")
        elif phase == "implementation":
            result.update(context=context, report="AC1 fixture\nCommit: test: update fixture (EX-1)")
            if not job.get("reviewDraft"):
                changed.write_text("correction" if changed.exists() else "initial", encoding="utf8")
                if changed.read_text() == "correction" and fixture != "passing":
                    if changed_dependency:
                        Path("dep.txt").write_text("changed dependency\n", encoding="utf8")
                    os._exit(88)
            elif changed_dependency:
                result["paths"].append("dep.txt")
        elif phase == "verification":
            result.update(context=context, report="AC1 reviewed\nChangelog: skip - fixture only", checks=[])
            command = "git show HEAD:dep.txt"
            reusable = job.get("reusableChecks", [])
            if reusable:
                result["checks"].append({key: reusable[0][key] for key in ("id", "command", "result")})
            else:
                event(inspection=command)
                line = w["git"]("show", "HEAD:dep.txt")
                commands.append(dict(type="item.completed", item=dict(type="command_execution",
                    command=command, exit_code=0, status="completed",
                    aggregated_output=line + "\n")))
                result["checks"].append(dict(id="AC1", command=command, result=line))
            if fixture not in ("passing", "writer-complete"):
                result.update(ok=False, report=f"AC1 {changed.read_text()} failed")
                context.update(blocker="code-defect", resolution="Correct the reproduced AC1 failure")
            elif job.get("pendingArchives"):
                result["checks"].extend(dict(id="AC1", command=item["command"], result="pending")
                                        for item in job["pendingArchives"])
            else:
                raise AssertionError(job)
        else:
            raise AssertionError(job)
        log.with_suffix(".jsonl").write_text("\n".join(map(json.dumps, [
            dict(type="thread.started", thread_id=uuid4().hex), *commands,
            dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(result))),
            dict(type="turn.completed"),
        ])), encoding="utf8")
        if fixture == "writer-complete" and phase == "implementation":
            seal = w["NATIVE_DRAFT_CAPTURE"].get()()
            transcript = log.with_suffix(".jsonl").read_bytes()
            log.with_suffix(".exit").write_text(json.dumps(
                dict(exit=0, stdout=hashlib.sha256(transcript).hexdigest(), draftSeal=seal)), encoding="ascii")
            os._exit(90)
        return 0

    original_archive = w["observed_archive_check"]

    def archive(stage, revision, *args, **kwargs):
        event(archive=stage, head=revision)
        marker = root / "archive-interrupted"
        if os.environ["CREW_FIXTURE_MODE"] == "passing" and stage == "archive-check-first" and not marker.exists():
            marker.touch()
            os._exit(89)
        return original_archive(stage, revision, *args, **kwargs)

    def github(*args):
        event(hosted=list(args[:2]))
        raise w["stages"].StageFailed("Fixture stopped at GitHub boundary", category="hosted")

    original_git = w["git"]

    def git(*args):
        if args[0] in ("fetch", "ls-remote", "push"):
            args = tuple(str(root / "remote.git") if arg == "origin" else arg for arg in args)
        return original_git(*args)

    w.update(linear=linear, gh=github, git=git, execute_session=model, observed_archive_check=archive)
    # Keep production launch bookkeeping and disable only the fixture's model caps.
    original_reserve = w["routing"].reserve

    def reserve(*args):
        return original_reserve(*args[:-1], dict.fromkeys(args[-1], sys.maxsize))

    w["routing"].reserve = reserve
    codex = w["providers"].ADAPTERS["codex"]
    codex.executable = lambda: sys.executable
    codex.authenticate = lambda *args: None
    codex.preflight = lambda *args, **kwargs: None


def start(frame, kind, argument):
    if (kind == "call" and frame.f_code.co_name == "main"
            and Path(frame.f_code.co_filename).name == "run.py"):
        sys.settrace(None)
        install(frame.f_globals)
        import run
        install(vars(run))
    return start


sys.settrace(start)
