"""Private checkpoints for connector-driven workflows."""

import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .scheduler import lock, read
from .stages import checksum


def specification(approved, receipt):
    description = approved["description"].replace("\r\n", "\n")
    return (f"# {receipt['key']} {approved['title']}\n\n{receipt['url']}\n\n"
            f"{receipt['state']}\n\n{description}\n")


def run(args, origin, repo, home, save):
    root = Path(home, ".crewtool", "intake")
    if args.intake_action == "list":
        records = []
        for path in sorted(root.glob("*/state.json")):
            state = read(path.parent)
            if state.get("origin") == origin:
                records.append(filing_checkpoint(state))
        print(json.dumps(records, sort_keys=True))
        return 0
    if args.intake_action == "claim":
        draft = json.loads(args.draft.read_text(encoding="utf8"))
        expected = {"team", "project", "state", "priority", "title", "description"}
        if (type(draft) is not dict or set(draft) not in (expected, expected | {"workspace"})
                or not isinstance(draft["team"], str) or not re.fullmatch(r"[A-Z][A-Z0-9]*", draft["team"])
                or ("workspace" in draft and (not isinstance(draft["workspace"], str)
                    or not re.fullmatch(r"[a-zA-Z0-9-]+", draft["workspace"])))
                or draft["state"] != "Backlog"
                or not all(isinstance(draft[key], str) and draft[key].strip() for key in ("title", "description"))
                or (draft["project"] is not None and not isinstance(draft["project"], str))
                or type(draft["priority"]) is not int or not 0 <= draft["priority"] <= 4):
            raise ValueError("Supply the exact approved Linear draft and its destination.")
        team = draft["team"]
        intent = checksum([origin, draft])
    else:
        intent = args.intent
        if not re.fullmatch(r"[a-f0-9]{64}", intent):
            raise ValueError("Invalid filing intent")
    folder = root / intent
    folder_state = folder / "state.json"
    approved_draft = folder / "approved.json"
    if args.intake_action != "claim" and not folder_state.is_file():
        raise ValueError("Missing filing intent")
    with lock(folder):
        state = read(folder)
        if not state:
            if args.intake_action != "claim":
                raise ValueError("Missing filing intent. Use intake list to find the saved checkpoint.")
            if "workspace" not in draft:
                raise ValueError("New filing intents require the approved Linear workspace slug.")
            state = dict(intent=intent, origin=origin, team=team, disposition="reconcile",
                         workspace=draft["workspace"])
            # Only the invocation that records filing intent may send the create.
            save(approved_draft, draft)
            save(folder_state, state)
            print(json.dumps(dict(state, disposition="create-once", draftPath=str(approved_draft)), sort_keys=True))
            return 0
        if state["origin"] != origin:
            raise ValueError("Filing intent belongs to a different repository")
        approved = json.loads(approved_draft.read_text(encoding="utf8"))
        if checksum([origin, approved]) != intent:
            raise ValueError("Approved filing draft changed")
        if args.intake_action == "receipt":
            url = urlsplit(args.url)
            if (not re.fullmatch(re.escape(state["team"]) + r"-[1-9][0-9]*", args.key)
                    or url.scheme != "https" or url.netloc != "linear.app"
                    or not re.search(r"/issue/" + re.escape(args.key) + r"(?:/|$)", url.path)
                    or ("workspace" in approved and not url.path.startswith(f"/{approved['workspace']}/issue/"))
                    or args.state != "Backlog"):
                raise ValueError("Receipt must identify a confirmed Backlog issue in the approved destination.")
            receipt = dict(key=args.key, url=args.url, state=args.state)
            if state.get("receipt") not in (None, receipt):
                raise ValueError("Filing intent already has a different receipt")
            if not state.get("receipt"):
                state.update(disposition="export", receipt=receipt)
                state.pop("blocker", None)
                save(folder_state, state)
        changed = {}
        if args.intake_action == "blocked":
            if state["disposition"] == "done":
                raise ValueError("This filing and export are already complete.")
            changed = {"changed": state.get("blocker") != args.category}
            if changed["changed"]:
                state["blocker"] = args.category
                save(folder_state, state)
        if args.intake_action == "exported":
            receipt = state.get("receipt")
            if not receipt:
                raise ValueError("Confirm the Linear receipt before completing the export.")
            path = repo / "specs" / "features" / (receipt["key"] + ".md")
            if path.resolve() != path.absolute() or path.read_text(encoding="utf8") != specification(approved, receipt):
                raise ValueError("The specification differs from the approved draft or confirmed receipt.")
            if state["disposition"] != "done":
                state.update(disposition="done", specification=path.relative_to(repo).as_posix())
                state.pop("blocker", None)
                save(folder_state, state)
        print(json.dumps(dict(filing_checkpoint(state), draftPath=str(approved_draft), **changed), sort_keys=True))
    return 0


def filing_checkpoint(state):
    if state["disposition"] == "done":
        return state
    intent = state["intent"]
    if state["disposition"] == "reconcile":
        recovery = dict(category="submission",
                        safeWork="Read the approved draft and search the approved Linear destination.",
                        recommendation="Confirm one exact matching Backlog issue through the connector.",
                        action=f"intake receipt {intent} KEY URL Backlog")
    else:
        key = state["receipt"]["key"]
        recovery = dict(category="export", safeWork="Read the confirmed receipt and approved draft.",
                        recommendation="Preserve any differing local specification and resolve the conflict.",
                        action=f"Export the approved draft to specs/features/{key}.md, then run intake exported {intent}.")
    if state.get("blocker"):
        recovery["category"] = state["blocker"]
        if state["blocker"] == "provider":
            recovery["recommendation"] = ("Restore the authenticated Linear connection and search the approved destination"
                                          if state["disposition"] == "reconcile"
                                          else "Use the saved receipt and approved draft to finish the local export")
        elif state["blocker"] == "permissions":
            recovery["recommendation"] = ("Restore read access to the approved Linear destination"
                                          if state["disposition"] == "reconcile"
                                          else "Restore write access to the approved specification directory")
    return dict(state, recovery=recovery)


def refine(args, origin, common, save):
    if not re.fullmatch(r"[A-Z][A-Z0-9]*-[1-9][0-9]*", args.key):
        raise ValueError("Invalid Linear ID")
    folder = common / "ticket-refinements" / args.key
    if args.checkpoint is None:
        current = read(folder)
        if current and current["origin"] != origin:
            raise ValueError("Refinement checkpoint belongs to a different repository")
        print(json.dumps(current, sort_keys=True))
        return 0
    checkpoint = json.loads(args.checkpoint.read_text(encoding="utf8"))
    expected = {"category", "cause", "safeWork", "recommendation", "action"}
    if (type(checkpoint) is not dict or set(checkpoint) != expected
            or checkpoint["category"] not in ("provider", "permissions", "dependency", "requirements", "resolved")
            or any(not isinstance(checkpoint[key], str) or len(checkpoint[key]) > 600
                   or not checkpoint[key].strip() for key in expected - {"category"})):
        raise ValueError("Supply a classified refinement checkpoint and exact recovery action.")
    from .run import redact
    checkpoint = {key: redact(value) for key, value in checkpoint.items()}
    with lock(folder):
        current = read(folder)
        if current and current["origin"] != origin:
            raise ValueError("Refinement checkpoint belongs to a different repository")
        state = dict(origin=origin, key=args.key, **checkpoint)
        changed = current != state
        if changed:
            save(folder / "state.json", state)
        print(json.dumps(dict(state, changed=changed), sort_keys=True))
    return 0
