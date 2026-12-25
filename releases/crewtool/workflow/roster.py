"""Deterministic, project-scoped Linear execution rosters for the installed launcher."""

from collections import defaultdict
from datetime import datetime, timezone
from http.client import HTTPException
import json
import re
import subprocess
from urllib.error import HTTPError
from urllib.parse import quote
from uuid import UUID, uuid5

if __package__:
    from . import project, project_schema, run
else:
    import project
    import project_schema
    import run


PAGE = "pageInfo{hasNextPage endCursor}"
RELATION = "nodes{id type issue{id} relatedIssue{id}} " + PAGE
FIELDS = "id identifier title url updatedAt state{name type} project{id}"
PROJECTS = """query Resolve($filter:ProjectFilter!){
  projects(first:2,filter:$filter){nodes{id name teams(first:2){nodes{id} pageInfo{hasNextPage}}}
  pageInfo{hasNextPage}}
}"""
ISSUES = """query Tickets($filter:IssueFilter!,$after:String){
  issues(first:25,filter:$filter,after:$after){nodes{
    %s relations(first:10){%s} inverseRelations(first:10){%s}
  } %s}
}""" % (FIELDS, RELATION, RELATION, PAGE)
MORE = """query Relations($id:String!,$after:String!){
  issue(id:$id){%s(first:50,after:$after){%s}}
}"""
EXTERNAL = """query External($filter:IssueFilter!,$after:String){
  issues(first:50,filter:$filter,after:$after,includeArchived:true){
    nodes{id identifier url state{name type}} %s}
}""" % PAGE
TRACKER = """query Tracker($id:ID!){
  issues(first:1,filter:{id:{eq:$id}},includeArchived:true){
    nodes{id title project{id} description} pageInfo{hasNextPage}}
}"""
CREATE = """mutation Create($input:IssueCreateInput!){
  issueCreate(input:$input){success issue{id title project{id} description}}
}"""
UPDATE = """mutation Update($id:String!,$input:IssueUpdateInput!){
  issueUpdate(id:$id,input:$input){success issue{id title project{id} description}}
}"""
NO_CHANGE = "Roster is up to date"
TERMINAL = {"completed", "canceled"}


def tracker_id(project_id):
    # Keep the namespace and name fixed across installations. Linear requires v4 bits.
    value = uuid5(UUID(project_id), "crewtool/execution-roster")
    return str(UUID(bytes=value.bytes, version=4))


def request(label, query, **variables):
    """One transport attempt, with errors safe to show outside the runner."""
    try:
        return run.linear(query, **variables)
    except KeyError as error:
        if error.args == ("LINEAR_API_KEY",):
            raise ValueError("Set LINEAR_API_KEY in the host environment and retry.") from None
        reason = "missing response data"
    except HTTPError as error:
        reason = f"HTTP {error.code}"
    except RuntimeError:
        reason = "GraphQL error"
    except (OSError, HTTPException, ValueError) as error:
        reason = type(error).__name__
    raise RuntimeError(f"Linear {label} failed ({reason})")


def read(label, query, **variables):
    for attempt in range(3):
        try:
            return request(label, query, **variables)
        except RuntimeError as error:
            if attempt == 2:
                raise ValueError(f"{error}. Check connectivity and Linear read access, then retry.") from None


def pages(fetch, first=None):
    seen = set()
    page = first if first is not None else fetch(None)
    while True:
        yield from page["nodes"]
        info = page["pageInfo"]
        if not info["hasNextPage"]:
            return
        cursor = info["endCursor"]
        if not cursor or cursor in seen:
            raise ValueError("Incomplete Linear pagination. Check the connection and retry.")
        seen.add(cursor)
        page = fetch(cursor)


def resolve(selector):
    if not selector:
        raise ValueError("Pass --project IDENTIFIER or publish linearProject in .crewtool/project.json.")
    project_schema.linear_project(selector)
    try:
        uid = str(UUID(selector))
    except ValueError:
        match = {"or": [{"slugId": {"eq": selector}}, {"customIdentifier": {"eq": selector}}]}
    else:
        match = {"id": {"eq": uid}}
    result = read("project lookup", PROJECTS, filter=match)["projects"]
    if len(result["nodes"]) != 1 or result["pageInfo"]["hasNextPage"]:
        raise ValueError("Missing or ambiguous Linear project. Check access and use --project with its UUID.")
    selected = result["nodes"][0]
    try:
        pid = str(UUID(selected["id"]))
    except ValueError:
        raise ValueError("Invalid Linear project ID. Verify the project UUID and retry.") from None
    if pid != selected["id"] or ("id" in match and pid != match["id"]["eq"]):
        raise ValueError("Linear returned a different project ID. Verify the project UUID and retry.")
    return selected


def tickets(pid, tracker, title):
    issues, edges, invalid = {}, set(), set()
    saw_tracker = False

    def fetch(after):
        return read("project issues", ISSUES, filter={"project": {"id": {"eq": pid}}}, after=after)["issues"]

    for item in pages(fetch):
        uid = item["id"]
        if uid == tracker:
            saw_tracker = True
            continue
        if uid in issues or (item["project"] or {}).get("id") != pid:
            raise ValueError("Inconsistent Linear project membership. Refresh the project and retry.")
        if item["title"] == title:
            raise ValueError("Another issue has the roster title. Check the canonical ID and resolve the collision.")
        issues[uid] = item
        for field in ("relations", "inverseRelations"):
            def more(after):
                return read("issue relations", MORE % (field, RELATION), id=uid, after=after)["issue"][field]

            for relation in pages(more, item.pop(field)):
                if relation["type"] != "blocks":
                    continue
                source = (relation.get("issue") or {}).get("id")
                target = (relation.get("relatedIssue") or {}).get("id")
                if tracker in (source, target):
                    continue
                owner = source if field == "relations" else target
                if not source or not target or owner != uid or not relation.get("id"):
                    invalid.add((uid, field, relation.get("id") or "unknown"))
                else:
                    edges.add((source, target))

    external = {}
    missing = sorted({a for a, b in edges if b in issues and a not in issues})
    for start in range(0, len(missing), 50):
        batch = missing[start:start + 50]

        def statuses(after):
            return read("external prerequisites", EXTERNAL, filter={"id": {"in": batch}}, after=after)["issues"]

        for item in pages(statuses):
            if item["id"] not in batch or item["id"] in external:
                raise ValueError("Inconsistent external prerequisite results. Check issue access and retry.")
            external[item["id"]] = item
    return (issues, edges, invalid, external), saw_tracker


def cyclic_nodes(graph):
    """Find cyclic components with two iterative DFS passes, even for long chains."""
    reverse = defaultdict(set)
    for node, neighbors in graph.items():
        for neighbor in neighbors:
            reverse[neighbor].add(node)
    seen, order = set(), []
    for root in graph:
        stack = [(root, False)]
        while stack:
            node, exiting = stack.pop()
            if exiting:
                order.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node, True))
                stack.extend((child, False) for child in graph[node] if child not in seen)
    seen.clear()
    for root in reversed(order):
        if root in seen:
            continue
        group, stack = set(), [root]
        while stack:
            node = stack.pop()
            if node not in seen:
                seen.add(node)
                group.add(node)
                stack.extend(reverse[node])
        if len(group) > 1:
            yield group


def link(item):
    url = quote(item["url"], safe=":/%.-_")
    if not url.startswith("https://"):
        raise ValueError("Invalid Linear URL. Check the issue and retry.")
    return f'[{item["identifier"]}]({url})'


def schedule(issues, edges, invalid, external):
    active = {k for k, v in issues.items() if v["state"]["type"] not in TERMINAL}
    waiting = {k: set() for k in active}
    children, conflicts = defaultdict(set), defaultdict(list)
    stopped = set()

    def ordered(ids):
        return sorted(ids, key=lambda k: issues[k]["identifier"])

    for uid, field, relation in sorted(invalid):
        conflicts[uid].append(f"invalid {field} edge {relation}")
        if field == "inverseRelations":
            stopped.add(uid)
    for source, target in sorted(edges):
        if source == target:
            conflicts[target].append("invalid self dependency")
            stopped.add(target)
            continue
        if target not in active:
            continue
        parent = issues.get(source) or external.get(source)
        if parent and parent["state"]["type"] == "completed":
            continue
        if source in active:
            waiting[target].add(source)
            children[source].add(target)
        else:
            stopped.add(target)
            if parent:
                scope = "external " if source in external else ""
                conflicts[target].append(f'{scope}{parent["state"]["type"]} blocker {link(parent)}')
            else:
                conflicts[target].append(f"unresolved external blocker {source}")

    waves = []
    frontier = {k for k in active if not waiting[k]} - stopped
    while frontier:
        waves.append(ordered(frontier))
        following = set()
        for uid in frontier:
            for child in children[uid]:
                waiting[child].remove(uid)
                if not waiting[child] and child not in stopped:
                    following.add(child)
        frontier = following

    remaining = {k: v for k, v in waiting.items() if v or k in stopped}
    for group in cyclic_nodes(remaining):
        for uid in group:
            conflicts[uid].append("cycle")
    for uid, parents in remaining.items():
        if parents:
            conflicts[uid].append("waiting for " + ", ".join(link(issues[p]) for p in ordered(parents)))
    problems = []
    for uid in ordered(conflicts):
        started = " (started)" if issues[uid]["state"]["type"] == "started" else ""
        problems.append(link(issues[uid]) + started + " — " + ", ".join(conflicts[uid]))
    return waves, problems


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def snapshot(pid, name, ready, issues, edges, invalid, external):
    def records(items):
        return {uid: [v["identifier"], v["state"]["type"], run.digest(compact(v))[:24]]
                for uid, v in items.items()}

    return dict(version=1, project=pid, name=name, ready=ready, issues=records(issues),
                external=records(external), edges=sorted(map(list, edges)), invalid=sorted(map(list, invalid)))


def changes(before, after, *, full=False):
    previous = before or {}
    old, new = previous.get("issues", {}), after["issues"]
    groups = defaultdict(list)
    for uid in new.keys() - old.keys():
        groups["Added"].append(new[uid][0])
    for uid in old.keys() - new.keys():
        groups["Removed"].append(old[uid][0])
    for uid in old.keys() & new.keys():
        key, state, _ = new[uid]
        was = old[uid][1]
        if state != was and state in TERMINAL:
            groups[state.capitalize()].append(key)
        elif was in TERMINAL and state not in TERMINAL:
            groups["Reopened"].append(key)
        elif new[uid] != old[uid]:
            groups["Modified"].append(key)
    prior, current = previous.get("external", {}), after["external"]
    for uid in prior.keys() | current.keys():
        if prior.get(uid) != current.get(uid):
            groups["External changes"].append((current.get(uid) or prior[uid])[0])
    labels = prior | old | current | new

    def label(uid):
        return labels[uid][0] if uid in labels else uid

    past = set(map(tuple, previous.get("edges", [])))
    now = set(map(tuple, after["edges"]))
    for heading, edges in (("Dependencies added", now - past), ("Dependencies removed", past - now)):
        groups[heading].extend(f"{label(a)} → {label(b)}" for a, b in edges)
    if previous.get("invalid", []) != after["invalid"]:
        groups["Changed"].append("invalid relations")
    if before and (before["name"], before["ready"]) != (after["name"], after["ready"]):
        groups["Changed"].append("project name or ready state")
    lines = []
    for heading, values in sorted(groups.items()):
        if values:
            values.sort()
            shown = values if full else [v if len(v) <= 80 else v[:79] + "…" for v in values[:3]]
            extra = "" if len(shown) == len(values) else f" (+{len(values) - len(shown)})"
            lines.append(f"- {heading} ({len(values)}) — {', '.join(shown)}{extra}")
    return "\n".join(lines) or ("Initial roster" if before is None else NO_CHANGE)


def render(title, issues, waves, conflicts, ready, summary, preview):
    opened = [v for v in issues.values() if v["state"]["type"] not in TERMINAL]
    started = sum(v["state"]["type"] == "started" for v in opened)
    first = waves[0] if waves else []

    def is_ready(uid):
        state = issues[uid]["state"]
        return state["type"] == "unstarted" and state["name"] == ready

    def status(uid, wave):
        state = issues[uid]["state"]
        if state["type"] == "started":
            return "started"
        if is_ready(uid):
            return "ready" if wave == 0 else "conditionally ready"
        return state["name"].replace("|", "\\|")

    def listed(ids):
        return ", ".join(link(issues[k]) for k in ids) or "—"

    available = [k for k in first if is_ready(k)]
    if preview == "next":
        return listed(available) if available else "No ready Wave 1 tickets"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [f"# {title}", "", f"Last sync: {stamp}", "",
             f"Actionable: {len(opened)} · Ready: {len(available)} · In progress: {started} · "
             f"Blocked: {len(opened) - len(first)} · Waves: {len(waves)}", "",
             "| Wave | Tickets | Unblocks |", "| --- | --- | --- |"]
    for i, wave in enumerate(waves):
        entries = ", ".join(f"{link(issues[k])} ({status(k, i)})" for k in wave)
        unblocks = listed(waves[i + 1]) if i + 1 < len(waves) else "—"
        lines.append(f"| {i + 1} | {entries} | {unblocks} |")
    lines += ["", "Later waves are conditional. Declared independence does not rule out implementation conflicts.",
              "", "## Unresolved blockers and dependency conflicts", ""]
    lines.extend([f"- {problem}" for problem in conflicts] or ["None"])
    lines += ["", "## Changes", "", summary]
    return "\n".join(lines)


def valid_rows(rows, size):
    return all(isinstance(row, list) and len(row) == size
               and all(isinstance(v, str) and v and v.isprintable() for v in row) for row in rows)


def stored(item, pid, tracker):
    if item["id"] != tracker or (item["project"] or {}).get("id") != pid:
        raise ValueError("Roster ownership mismatch. Verify the canonical issue ID and project before retrying.")
    matches = re.findall(r"^```(?:json)?\s*\ncrewtool-roster-v1 (.+)\n```\s*$",
                         item["description"] or "", re.MULTILINE)
    try:
        data = json.loads(matches[0]) if len(matches) == 1 else None
        if (isinstance(data, dict) and data["version"] == 1 and data["project"] == pid
                and all(isinstance(data[k], dict) and valid_rows(data[k].values(), 3)
                        for k in ("issues", "external"))
                and isinstance(data["edges"], list) and valid_rows(data["edges"], 2)
                and isinstance(data["invalid"], list) and valid_rows(data["invalid"], 3)
                and isinstance(data["ready"], str) and isinstance(data["name"], str)):
            return data
    except (KeyError, ValueError):
        pass
    raise ValueError("Missing or invalid roster marker. Restore the last verified roster description and retry.")


def lookup(pid, tracker):
    result = read("canonical roster lookup", TRACKER, id=tracker)["issues"]
    if result["pageInfo"]["hasNextPage"] or len(result["nodes"]) > 1:
        raise ValueError("Ambiguous roster ID. Verify the canonical Linear issue before retrying.")
    if not result["nodes"]:
        return None, None
    issue = result["nodes"][0]
    return issue, stored(issue, pid, tracker)


def sync(item, data, tracker, teams, title, report):
    pid = data["project"]
    payload = dict(title=title, description=report + "\n\n```\ncrewtool-roster-v1 " + compact(data) + "\n```")
    if item is None:
        if len(teams["nodes"]) != 1 or teams["pageInfo"]["hasNextPage"]:
            raise ValueError("Missing or ambiguous roster team. Verify a single Linear project team before creation.")
        payload.update(id=tracker, projectId=pid, teamId=teams["nodes"][0]["id"])
        action, query, variables = "issueCreate", CREATE, dict(input=payload)
    else:
        action, query, variables = "issueUpdate", UPDATE, dict(id=tracker, input=payload)

    for _ in range(3):
        try:
            response = request(action, query, **variables)
        except RuntimeError as error:
            failure = str(error)
            result = {}
        else:
            result = (response or {}).get(action) or {}
            failure = f"Linear {action} returned no confirmed success"
        saved = result.get("issue") or {}
        # A successful mutation can still return null fields. Verify incomplete
        # responses against the canonical issue before diagnosing ownership or marker errors.
        if (result.get("success") and saved.get("id") and saved.get("title")
                and saved.get("description") and (saved.get("project") or {}).get("id")):
            if stored(saved, pid, tracker) == data and saved["title"] == title:
                return

        # A timeout or duplicate error can follow a committed mutation. Never
        # create a second ID or overwrite a competing writer's different snapshot.
        try:
            current, actual = lookup(pid, tracker)
        except ValueError as error:
            raise ValueError(f"{failure}. Cannot reconcile roster {tracker}. {error}") from None
        if current and actual == data and current["title"] == title:
            return
        if current != item or result.get("success"):
            break
        if item is not None and result.get("success") is not False:
            # An ambiguous update might still be in flight.
            break
    raise ValueError(f"{failure}. Check write access and inspect roster {tracker} with --dry-run before retrying.")


def generate(target, override, preview):
    selector, ready = override, project.LINEAR_STATES[0]
    if target:
        try:
            base = run.published_branch("refs/heads/" + target)
            if not base:
                raise RuntimeError()
            config = run.project_config(base)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            raise ValueError("Cannot read the published project. Check origin, fetch the target and retry.") from None
        selector = config.linear_project if override is None else override
        ready = config.states[0]
    try:
        selected = resolve(selector)
        pid, name = selected["id"], selected["name"]
        tracker = tracker_id(pid)
        title = f"Execution Roster — {name}"
        inputs, saw_tracker = tickets(pid, tracker, title)
        item, before = lookup(pid, tracker)
        if saw_tracker and not item:
            raise ValueError("Canonical roster disappeared during lookup. Verify issue access and retry.")
        data = snapshot(pid, name, ready, *inputs)
        if not preview and before == data and item["title"] == title:
            return NO_CHANGE
        summary = changes(before, data, full=preview == "diff")
        if preview == "diff":
            return summary
        waves, conflicts = schedule(*inputs)
        report = render(title, inputs[0], waves, conflicts, ready, summary, preview)
        if not preview:
            sync(item, data, tracker, selected["teams"], title, report)
        return report
    except (AttributeError, IndexError, KeyError, TypeError):
        raise ValueError("Incomplete Linear response or roster data. Verify access and the canonical issue, then retry.") from None
