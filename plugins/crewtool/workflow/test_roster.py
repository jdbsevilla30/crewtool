"""Roster graph and transport regressions. All Linear traffic is simulated."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile
from threading import Barrier, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import UUID

import roster as r


PID = "760329b7-c2dc-4871-aea6-8bc665fb03f9"
TRACKER = r.tracker_id(PID)
READY = "Ready for AI"


def page(nodes, cursor=None):
    return dict(nodes=nodes, pageInfo=dict(hasNextPage=bool(cursor), endCursor=cursor))


def issue(key, kind="unstarted", name=None):
    return dict(id=key, identifier=key, url="https://linear.app/i/" + key, title="Title " + key,
                state=dict(type=kind, name=name or (READY if kind == "unstarted" else kind)),
                updatedAt="today", project=dict(id=PID), team=dict(id="team"),
                relations=page([]), inverseRelations=page([]))


def edge(a, b, kind="blocks"):
    return dict(id=f"{a}-{b}", type=kind, issue=dict(id=a), relatedIssue=dict(id=b))


class Scheduling(unittest.TestCase):
    def test_waves_and_complete_unblocks(self):
        issues = {k: issue(k) for k in "EDCBA"}
        issues.update(B=issue("B", "started"), F=issue("F", "completed"), G=issue("G", "canceled"))
        edges = {("A", "C"), ("A", "D"), ("B", "C"), ("C", "D"), ("F", "A")}
        waves, conflicts = r.schedule(issues, edges, set(), {})
        self.assertEqual(waves, [["A", "B", "E"], ["C"], ["D"]])
        self.assertEqual(conflicts, [])
        report = r.render("Execution Roster — Demo", issues, waves, conflicts, READY, "Added", None)
        for text in ("Execution Roster — Demo", "UTC", "Last sync:", "Actionable: 5", "Ready: 2",
                     "In progress: 1", "Blocked: 2", "Waves: 3", "| Wave | Tickets | Unblocks |",
                     "[B](https://linear.app/i/B) (started)", "[C](https://linear.app/i/C) (conditionally ready)",
                     "## Changes", "Added", "implementation conflicts", "Unresolved blockers and dependency conflicts"):
            self.assertIn(text, report)
        rows = [line for line in report.splitlines() if line.startswith(("| 1", "| 2", "| 3"))]
        self.assertEqual([row.split("|")[3].strip() for row in rows],
                         [r.link(issues["C"]), r.link(issues["D"]), "—"])

    def test_cycles_invalid_external_and_unaffected(self):
        issues = {k: issue(k) for k in "ABCDEFGHIJKL"}
        issues["K"] = issue("K", "canceled")
        external = {"X": issue("X", "started"), "Y": issue("Y", "completed")}
        edges = {tuple(pair) for pair in ("AB", "BA", "BC", "DE", "ED", "FF", "XG", "YH", "ZI", "KJ", "JL")}
        waves, conflicts = r.schedule(issues, edges, set(), external)
        self.assertEqual(waves, [["H"]])
        log = "\n".join(conflicts)
        self.assertEqual(log.count("cycle"), 4)
        for text in ("invalid self", "external started", "unresolved external blocker Z", "canceled blocker",
                     "waiting for [B]", "waiting for [J]"):
            self.assertIn(text, log)

    def test_long_chain(self):
        issues = {str(i): issue(str(i)) for i in range(1200)}
        edges = {(str(i), str(i+1)) for i in range(1199)}
        self.assertEqual(len(r.schedule(issues, edges, [], {})[0]), 1200)
        edges.add(("1199", "0"))
        self.assertEqual(len(r.schedule(issues, edges, [], {})[1]), 1200)


class Linear:
    def __init__(self):
        self.projects = [dict(id=PID, name="Demo", teams=page([dict(id="team")]))]
        self.states = {None: page([dict(name=READY, type="unstarted"), dict(name="Doing", type="started")])}
        self.items = [issue("A"), issue("B")]
        self.other = {}
        self.more = {}
        self.tracker = None
        self.calls = Counter()
        self.writes = []
        self.commits = 0
        self.fail = set()
        self.lost = False
        self.barrier = None
        self.lock = Lock()

    def __call__(self, query, **args):
        self.calls[query] += 1
        if query in self.fail:
            raise TimeoutError("private transport detail")
        if query == r.PROJECTS:
            return dict(projects=page(self.projects))
        if query == r.STATES:
            assert args["id"] == "team"
            return dict(team=dict(id="team", states=self.states[args["after"]]))
        if query == r.TRACKER:
            assert args["id"] == TRACKER
            return dict(issues=page([deepcopy(self.tracker)] if self.tracker else []))
        if query == r.ISSUES:
            assert args["filter"] == {"project": {"id": {"eq": PID}}}
            if not args["after"] and len(self.items) > 1:
                return dict(issues=page(deepcopy(self.items[:1]), "next"))
            return dict(issues=page(deepcopy(self.items[1:] if args["after"] else self.items)))
        if query.startswith("query Relations"):
            return dict(issue=self.more[(args["id"], args["after"])])
        if query == r.EXTERNAL:
            ids = args["filter"]["id"]["in"]
            assert len(ids) <= 50
            return dict(issues=page([self.other[k] for k in ids if k in self.other]))
        if query not in (r.CREATE, r.UPDATE):
            raise AssertionError(query)
        payload = args["input"]
        self.writes.append(payload)
        if self.barrier:
            self.barrier.wait(timeout=5)
        with self.lock:
            if query == r.CREATE:
                assert payload["id"] == TRACKER
                assert payload["teamId"] == "team" and payload["projectId"] == PID
                if self.tracker:
                    raise RuntimeError("duplicate")
                action = "issueCreate"
            else:
                assert args["id"] == TRACKER and self.tracker
                assert set(payload) == {"title", "description"}
                action = "issueUpdate"
            self.tracker = dict(id=TRACKER, title=payload["title"], project=dict(id=PID), team=dict(id="team"),
                                description=payload["description"])
            self.commits += 1
            if self.lost:
                raise TimeoutError("lost response")
            return {action: dict(success=True, issue=deepcopy(self.tracker))}


class RosterLauncher(unittest.TestCase):
    def test_explicit_project_from_non_git_directory(self):
        package = Path(__file__).resolve().parents[1]
        api = Linear()
        api.items.append(issue("C"))
        api.items[0]["relations"] = page([edge("A", "B")])
        api.items[1]["inverseRelations"] = page([edge("A", "B")])
        folder = tempfile.gettempdir()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder)
        with patch.object(sys, "path", [str(package), *sys.path]), \
                patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")) as process:
            import crewtool
            from workflow import run
            self.assertEqual(crewtool.PACKAGE, package)
            with patch.object(run, "linear", side_effect=api), patch("builtins.print") as output, \
                    patch.object(run, "published_branch", return_value=None) as branch, \
                    patch.object(crewtool, "enrollment", side_effect=AssertionError("unexpected enrollment")):
                args = ["generate-roster", "--project", PID]
                for prefix in ([], ["--repo", folder]):
                    for flag, expected in (("--dry-run", "Waves: 2"), ("--next", "[C]"),
                                           ("--diff", "Dependencies added (1)")):
                        self.assertEqual(crewtool.main(prefix + args + [flag]), 0)
                        self.assertIn(expected, output.call_args.args[0])
                        if flag == "--next":
                            self.assertEqual(output.call_args.args[0], ", ".join(map(r.link, api.items[::2])))
                        self.assertEqual(api.writes, [])
                self.assertEqual(crewtool.main(args), 0)
                api.items[0]["state"] = dict(name="Done", type="completed")
                self.assertEqual(crewtool.main(["--repo", folder, *args, "--ready-state", READY]), 0)
                self.assertIn("Waves: 1", api.tracker["description"])
                self.assertEqual(api.tracker["id"], TRACKER)
                self.assertEqual((api.calls[r.CREATE], api.calls[r.UPDATE]), (1, 1))
                self.assertEqual(Path.cwd(), Path(folder).resolve())
                branch.assert_not_called()
                process.assert_not_called()


class Synchronization(unittest.TestCase):
    def setUp(self):
        self.api = Linear()
        mock = patch.object(r.run, "linear", side_effect=self.api)
        self.transport = mock.start()
        self.addCleanup(mock.stop)

    def generate(self, preview=None):
        return r.generate(None, PID, preview)

    def test_default_override_and_ambiguity(self):
        config = SimpleNamespace(linear_project="DEFAULT", states=("Todo", "Doing", "Done"))
        self.api.items[0]["state"]["name"] = "Todo"
        self.api.states[None]["nodes"].append(dict(name="Todo", type="unstarted"))
        with patch.object(r.run, "published_branch", return_value="base") as branch, patch.object(
                r.run, "project_config", return_value=config):
            self.assertEqual(r.generate("trunk", None, "next"), r.link(self.api.items[0]))
            branch.assert_called_once_with("refs/heads/trunk")
            self.assertIn("DEFAULT", str(self.transport.call_args_list[0]))
            self.transport.reset_mock()
            r.generate("trunk", PID, "diff", ready=READY)
            branch.assert_called_once()
            self.assertEqual(self.transport.call_args_list[0].kwargs["filter"], {"id": {"eq": PID}})
            config.states = ("Doing", "Todo", "Done")
            with self.assertRaisesRegex(ValueError, "linearStates"):
                r.generate("trunk", None, None)
        with patch.object(r.run, "published_branch", return_value=None) as branch:
            with self.assertRaisesRegex(ValueError, "fetch.*--project"):
                r.generate("trunk", None, None)
        with self.assertRaisesRegex(ValueError, "--project"):
            r.generate(None, None, None)
        self.api.projects *= 2
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.generate()
        self.api.projects = []
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.generate()
        self.assertEqual(self.api.writes, [])

    def test_explicit_selector_ignores_unavailable_target_in_every_mode(self):
        with patch.object(r.run, "published_branch", return_value=None) as branch, \
                patch.object(r.run, "project_config") as config, patch.object(r.run, "git") as git:
            for mode in ("next", "diff", "dry-run", None):
                with self.subTest(mode=mode):
                    self.assertTrue(r.generate("trunk", PID, mode))
            branch.assert_not_called()
            config.assert_not_called()
            git.assert_not_called()
        self.assertEqual(len(self.api.writes), 1)

    def test_unique_and_explicit_team_state_across_pages(self):
        self.api.items[0]["state"]["name"] = "Todo"
        self.api.states = {None: page([dict(name="Todo", type="unstarted")], "more"),
                           "more": page([dict(name="Doing", type="started")])}
        self.assertEqual(self.generate("next"), r.link(self.api.items[0]))
        self.api.states["more"]["nodes"].append(dict(name=READY, type="unstarted"))
        for mode in (None, "dry-run", "next", "diff"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "Multiple.*--ready-state"):
                self.generate(mode)
        for invalid in ("", "Doing", "Missing", "todo"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "exactly one.*--ready-state"):
                r.generate(None, PID, None, ready=invalid)
        self.assertEqual(self.api.writes, [])
        self.assertEqual(r.generate(None, PID, "next", ready=READY), r.link(self.api.items[1]))
        self.assertIn("Ready: 1", r.generate(None, PID, None, ready="Todo"))
        self.assertEqual(r.stored(self.api.tracker, PID, TRACKER)["ready"], "Todo")

    def test_missing_duplicate_or_inconsistent_team_data_stops_updates(self):
        self.generate()
        original = deepcopy(self.api.tracker)
        self.api.items.pop()
        for teams in (page([]), page([dict(id="team")], "more"), page([dict(id="team"), dict(id="two")])):
            with patch.dict(self.api.projects[0], teams=teams), self.assertRaisesRegex(ValueError, "single-team"):
                r.generate(None, PID, None, ready=READY)
        for states in ([], [dict(name=READY, type="backlog")], [dict(name=READY, type="unstarted")] * 2,
                       [dict(name=READY, type=kind) for kind in ("unstarted", "started")]):
            with patch.dict(self.api.states, {None: page(states)}), self.assertRaisesRegex(ValueError, "unstarted"):
                r.generate(None, PID, None, ready=READY)
        for item in (self.api.items[0], self.api.tracker):
            with patch.dict(item, team=dict(id="other")), self.assertRaisesRegex(ValueError, "team"):
                self.generate()
        self.assertEqual(self.api.calls[r.UPDATE], 0)
        self.assertEqual(self.api.tracker, original)

    def test_incomplete_team_or_state_pagination_never_authorizes_sync(self):
        for connection in (self.api.projects[0]["teams"], self.api.states[None]):
            with patch.dict(connection["pageInfo"], hasNextPage=None), self.assertRaisesRegex(ValueError, "pagination"):
                self.generate()
        self.assertEqual(self.api.writes, [])

    def test_state_lookup_must_return_the_project_team(self):
        def wrong_team(query, **args):
            response = self.api(query, **args)
            if query == r.STATES:
                response["team"]["id"] = "other"
            return response

        self.transport.side_effect = wrong_team
        with self.assertRaisesRegex(ValueError, "team states.*access"):
            r.generate(None, "demo-slug", None, ready=READY)
        self.assertEqual(self.api.writes, [])

    def test_authentication_and_access_errors_are_actionable_and_sanitized(self):
        for error, correction in ((KeyError("LINEAR_API_KEY"), "LINEAR_API_KEY"),
                                  (r.run.stages.StageFailed("private", category="configuration"), "LINEAR_API_KEY"),
                                  (HTTPError("private", 401, "private", {}, None), "LINEAR_API_KEY"),
                                  (HTTPError("private", 403, "private", {}, None), "read access")):
            self.transport.side_effect = error
            with self.subTest(error=type(error)):
                with self.assertRaisesRegex(ValueError, "project lookup.*" + correction) as failure:
                    self.generate()
                self.assertNotIn("private", str(failure.exception))
        self.transport.side_effect = self.api
        self.api.fail = {r.STATES}
        with self.assertRaisesRegex(ValueError, "team states.*read access"):
            self.generate()
        self.assertEqual(self.api.writes, [])

    def test_preview_create_exclusion_noop_and_update(self):
        self.api.items += [issue("C", "started"), issue("D", "backlog")]
        self.api.items[0]["relations"] = page([edge("A", "B"), edge("D", "A", "related")])
        self.api.items[1]["inverseRelations"] = page([edge("A", "B")])
        self.assertIn("Waves: 2", self.generate("dry-run"))
        self.assertEqual(self.generate("next"), r.link(self.api.items[0]))
        self.assertIn("Dependencies added (1)", self.generate("diff"))
        self.assertEqual(self.api.writes, [])
        report = self.generate()
        self.assertIn(report, self.api.tracker["description"])
        self.assertEqual(self.api.tracker["title"], "Execution Roster — Demo")
        self.assertEqual(UUID(TRACKER).version, 4)
        self.assertNotEqual(TRACKER, r.tracker_id("87b2ddb6-8292-4192-8778-e988a08a0be2"))
        self.api.items += [issue(TRACKER)]
        self.api.items[0]["inverseRelations"] = page([edge(TRACKER, "A")])
        self.api.items[1]["relations"] = page([edge("B", TRACKER)])
        self.api.items.reverse()
        self.assertEqual(self.generate(), "Roster is up to date")
        self.assertEqual(self.generate("diff"), "Roster is up to date")
        self.assertEqual(len(self.api.writes), 1)
        self.api.items[-1]["state"] = dict(type="completed", name="Done")
        self.assertIn("Waves: 1", self.generate())
        self.assertEqual(self.api.calls[r.CREATE], 1)
        self.assertEqual(self.api.calls[r.UPDATE], 1)
        self.assertEqual(self.generate(), r.NO_CHANGE)

    def test_all_changes_and_bounded_summary(self):
        self.api.items += [issue("C", "completed"), issue("D"), issue("E")]
        self.api.items[0]["relations"] = page([edge("A", "B")])
        self.generate()
        self.api.items = [issue("A", "completed"), issue("B", "canceled"), issue("C"), issue("D")]
        self.api.items[-1]["updatedAt"] = "tomorrow"
        self.api.items += [issue("T-" + str(i)) for i in range(100)]
        self.api.items[2]["relations"] = page([edge("C", "D")])
        diff = self.generate("diff")
        for phrase in ("Added (100)", "T-99", "Removed (1) — E", "Completed (1) — A", "Canceled (1) — B",
                       "Reopened (1) — C", "Modified (1) — D", "Dependencies added (1) — C → D",
                       "Dependencies removed (1) — A → B"):
            self.assertIn(phrase, diff)
        self.assertEqual(self.api.commits, 1)
        self.assertIn("(+97)", self.generate().split("## Changes")[1])

    def test_relation_pages_and_batches(self):
        self.api.items[0]["relations"] = page([], "out")
        self.api.items[1]["inverseRelations"] = page([], "in")
        self.api.more["A", "out"] = dict(relations=page([edge("A", "B")]))
        links = [edge("A", "B"), edge(None, "B")]
        for n in range(51):
            key = f"X-{n}"
            links.append(edge(key, "B"))
            self.api.other[key] = issue(key, "completed")
        self.api.more["B", "in"] = dict(inverseRelations=page(links))
        report = self.generate("dry-run")
        self.assertIn("invalid inverseRelations", report)
        self.assertIn("Waves: 1", report)
        self.assertEqual(self.api.calls[r.EXTERNAL], 2)
        self.assertEqual(self.api.calls[r.ISSUES], 2)
        self.assertNotIn("description", r.ISSUES)
        self.assertEqual(self.api.writes, [])

    def test_concurrent_duplicate_create(self):
        self.api.barrier = Barrier(2)
        with ThreadPoolExecutor(2) as clients:
            results = list(clients.map(self.generate, [None, None]))
        self.assertTrue(all("Demo" in result for result in results))
        self.assertEqual(self.api.commits, 1)
        self.assertEqual([p["id"] for p in self.api.writes], [TRACKER, TRACKER])
        self.assertEqual(self.api.calls[r.TRACKER], 3)

    def test_external_completion_changes_waves_without_project_edit(self):
        self.api.items[0]["inverseRelations"] = page([edge("X", "A")])
        self.api.items[0]["relations"] = page([edge("A", "B")])
        self.api.other["X"] = issue("X", "canceled")
        self.assertIn("external canceled blocker", self.generate())
        self.assertEqual(self.generate("next"), "No ready Wave 1 tickets")
        self.api.other["X"] = issue("X", "completed")
        self.assertIn("External changes (1) — X", self.generate("diff"))
        self.assertEqual(self.generate("next"), r.link(self.api.items[0]))
        self.assertEqual(self.api.commits, 1)
        self.assertIn("Waves: 2", self.generate())

    def test_unavailable_reconciliation_stops_writes(self):
        def unavailable(query, **args):
            if query == r.CREATE:
                self.api.fail.add(r.TRACKER)
            return self.api(query, **args)

        self.api.lost = True
        self.transport.side_effect = unavailable
        with self.assertRaisesRegex(ValueError, "issueCreate.*Cannot reconcile.*lookup"):
            self.generate()
        self.assertEqual(self.api.calls[r.TRACKER], 4)
        self.assertEqual(len(self.api.writes), 1)

    def test_lost_responses_reconciled_by_id(self):
        self.api.lost = True
        self.generate()
        self.api.items[0]["title"] = "Edited"
        self.generate()
        self.assertEqual(self.api.calls[r.TRACKER], 4)
        self.assertEqual(self.api.calls[r.CREATE], 1)
        self.assertEqual(self.api.calls[r.UPDATE], 1)
        self.assertEqual(self.generate(), r.NO_CHANGE)

    def test_partial_success_reconciled_without_second_write(self):
        def incomplete(query, **args):
            response = self.api(query, **args)
            if query == r.CREATE:
                return dict(issueCreate=dict(success=True, issue=dict(id=TRACKER)))
            return response

        self.transport.side_effect = incomplete
        self.generate()
        self.assertEqual(self.api.calls[r.TRACKER], 2)
        self.assertEqual(len(self.api.writes), 1)
        self.api.tracker = None
        self.api.items.append(issue(TRACKER))
        with self.assertRaisesRegex(ValueError, "disappeared"):
            self.generate()
        self.assertEqual(len(self.api.writes), 1)

    def test_null_mutation_fields_reconciled_without_second_write(self):
        def incomplete(query, **args):
            response = self.api(query, **args)
            if query in (r.CREATE, r.UPDATE):
                action = "issueCreate" if query == r.CREATE else "issueUpdate"
                response[action]["issue"].update(fields)
            return response

        self.transport.side_effect = incomplete
        for fields in (dict(description=None), dict(project=None), dict(project=dict(id=None)),
                       dict(id=None), dict(title=None), dict(description="damaged"), dict(id="wrong")):
            with self.subTest(fields=fields):
                self.api = Linear()
                self.generate()
                self.api.items.pop()
                self.generate()
                self.assertEqual(self.api.calls[r.TRACKER], 4)
                self.assertEqual(self.api.calls[r.CREATE], 1)
                self.assertEqual(self.api.calls[r.UPDATE], 1)
                self.assertEqual(self.api.commits, 2)
                self.assertEqual(self.generate(), r.NO_CHANGE)

    def test_null_description_on_canonical_read_fails_closed(self):
        def missing_marker(query, **args):
            response = self.api(query, **args)
            if query == r.CREATE:
                response["issueCreate"]["issue"]["description"] = None
                self.api.tracker["description"] = None
            return response

        self.transport.side_effect = missing_marker
        with self.assertRaisesRegex(ValueError, "issueCreate.*Cannot reconcile.*marker"):
            self.generate()
        self.assertEqual(self.api.calls[r.TRACKER], 2)
        self.assertEqual(len(self.api.writes), 1)

    def test_ambiguous_update_and_competing_snapshot_fail_closed(self):
        self.generate()
        original = deepcopy(self.api.tracker)
        self.api.items.pop()
        self.api.fail = {r.UPDATE}
        with self.assertRaisesRegex(ValueError, "issueUpdate"):
            self.generate()
        self.assertEqual(self.api.calls[r.UPDATE], 1)
        self.assertEqual(original, self.api.tracker)

        def competing(query, **args):
            if query == r.CREATE:
                self.api.tracker = original
                raise RuntimeError("duplicate")
            return self.api(query, **args)

        self.api.tracker = None
        self.transport.side_effect = competing
        with self.assertRaisesRegex(ValueError, "issueCreate"):
            self.generate()
        self.assertEqual(self.api.tracker, original)
        self.assertEqual(self.api.calls[r.UPDATE], 1)

    def test_fail_closed(self):
        self.api.projects[0]["teams"] = page([dict(id="t"), dict(id="u")])
        with self.assertRaisesRegex(ValueError, "ambiguous roster team"):
            self.generate()
        self.api.projects[0]["teams"] = page([dict(id="team")])
        self.api.items[0]["title"] = "Execution Roster — Demo"
        with self.assertRaisesRegex(ValueError, "collision"):
            self.generate()
        self.api.items[0]["title"] = "Example"
        self.generate()
        for bad in (dict(project=dict(id="foreign")), dict(description="missing"), dict(id="other")):
            with patch.dict(self.api.tracker, bad), self.assertRaisesRegex(ValueError, "ownership|marker"):
                self.generate()
        self.assertEqual(len(self.api.writes), 1)

    def test_retries_are_local_and_preserve_previous_roster(self):
        self.api.fail = {r.ISSUES}
        with self.assertRaisesRegex(ValueError, "project issues.*retry") as failure:
            self.generate()
        self.assertNotIn("private", str(failure.exception))
        self.assertEqual(self.api.calls[r.ISSUES], 3)
        self.assertEqual(self.api.calls[r.PROJECTS], 1)
        self.api.fail = {r.CREATE}
        with self.assertRaisesRegex(ValueError, "issueCreate.*dry-run"):
            self.generate()
        self.assertEqual(self.api.calls[r.CREATE], 3)
        self.assertEqual(self.api.calls[r.PROJECTS], 2)
        self.api.fail.clear()
        self.generate()
        original = deepcopy(self.api.tracker)
        self.api.items.pop()

        def rejected(query, **args):
            if query == r.UPDATE:
                self.api.calls[query] += 1
                return {"issueUpdate": {"success": False}}
            return self.api(query, **args)

        self.transport.side_effect = rejected
        with self.assertRaisesRegex(ValueError, "issueUpdate.*dry-run"):
            self.generate()
        self.assertEqual(self.api.calls[r.UPDATE], 3)
        self.assertEqual(self.api.tracker, original)
        self.assertEqual(self.api.calls[r.PROJECTS], 4)
