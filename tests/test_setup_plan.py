"""Setup contract at the boundary between an installed launcher and providers."""
from collections import UserDict
from dataclasses import replace
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import MappingProxyType
import unittest
from unittest.mock import patch

from plugins.crewtool import crewtool
from plugins.crewtool.setup import plan
from plugins.crewtool.setup import execute
from plugins.crewtool.workflow import capabilities as cap, stages


def found(value):
    return cap.Result(cap.Outcome.FOUND, value)


class SetupFixtures:
    def setUp(self):
        self.account = cap.Identity("tracker", "org", "user", "alice")
        self.target = cap.Identity("tracker", "org", "project", "demo")
        self.coverage = ("tracker", "org", "project")
        self.record = cap.Record(self.target, "r1", {"name": "demo"})
        self.selection = plan.Selection(
            "configured", {"tracker": self.account}, ("git",),
            (plan.Operation(self.target, {"name": "demo"}),), {"branch": "main", "stack": "pending"})
        self.discovery = plan.Discovery(
            accounts={"tracker": found(self.account)}, access={self.target: found(True)},
            tools={"git": found("2")}, active_runs=found(()), conflicts=found(()),
            compatible_profiles=found(("configured",)), merge_methods=found(("merge", "squash")),
            reads={}, listings={self.coverage: found(cap.Listing(*self.coverage, (), True))})


class SetupContractTests(SetupFixtures, unittest.TestCase):
    def test_discovery_requires_positive_evidence(self):
        initial = plan.preview(self.selection, self.discovery)
        self.assertEqual(initial.steps, (plan.Step(self.target, "create", (plan.Diff("name", None, "demo"),),
                                                   requires_absence=True),))
        consent = plan.Consent(initial.scope, True)
        complete = self.discovery.listings[self.coverage].value
        for listing in (replace(complete, scope="other"), replace(complete, complete=False),
                        replace(complete, complete=False, records=(self.record,)),
                        replace(complete, records=(self.record, self.record))):
            discovery = replace(self.discovery, listings={self.coverage: found(listing)})
            self.assertEqual(plan.preview(self.selection, discovery).steps[0].action, "blocked")
        for outcome in (cap.Outcome.FORBIDDEN, cap.Outcome.UNSUPPORTED,
                        cap.Outcome.INCONCLUSIVE, cap.Outcome.CONFLICT, cap.Outcome.ABSENT):
            unknown = cap.Result(outcome)
            for changes in (dict(listings={self.coverage: unknown}), dict(accounts={"tracker": unknown}),
                            dict(access={self.target: unknown}), dict(tools={"git": unknown}),
                            dict(active_runs=unknown), dict(conflicts=unknown),
                            dict(compatible_profiles=unknown), dict(merge_methods=unknown)):
                with self.subTest(outcome=outcome, field=next(iter(changes))):
                    discovery = replace(self.discovery, **changes)
                    self.assertIsNone(plan.preview(self.selection, discovery).scope)
                    with self.assertRaises(ValueError):
                        plan.validate_consent(self.selection, discovery, consent)

    def test_read_identity_revision_and_listing_agreement(self):
        direct = replace(self.discovery, listings={})
        for result in (cap.Result(cap.Outcome.FORBIDDEN), cap.Result(cap.Outcome.UNSUPPORTED),
                       found(replace(self.record, identity=self.account)), found(replace(self.record, revision=""))):
            discovery = replace(direct, reads={self.target: result})
            self.assertIsNone(plan.preview(self.selection, discovery).scope)
        self.assertIsNone(plan.preview(self.selection, direct).scope)
        absent = replace(direct, reads={self.target: cap.Result(cap.Outcome.ABSENT)})
        self.assertEqual(plan.preview(self.selection, absent), plan.preview(self.selection, self.discovery))
        conflict = replace(self.discovery, reads={self.target: found(self.record)})
        self.assertIsNone(plan.preview(self.selection, conflict).scope)
        listed = replace(conflict, listings={self.coverage: found(cap.Listing(*self.coverage, (self.record,), True))})
        step, = plan.preview(self.selection, listed).steps
        self.assertEqual(step, plan.Step(self.target, "reuse", (), cap.Precondition(self.target, "r1")))

    def test_stronger_policy_and_incompatible_merge(self):
        policy = replace(self.target, kind="policy")
        stronger = {"strict": "true", "enforce_admins": "true", "reviews": "3",
                    "required_checks": '["tests","lint"]', "custom": "keep"}
        requested = {"strict": "false", "enforce_admins": "false", "reviews": "1",
                     "required_checks": '["tests"]'}
        record = cap.Record(policy, "v2", stronger)
        discovery = replace(self.discovery, reads={policy: found(record)}, listings={}, access={policy: found(True)})
        selection = replace(self.selection, operations=(plan.Operation(policy, requested),))
        result = plan.preview(selection, discovery)
        self.assertEqual(result.steps, (plan.Step(policy, "reuse", (), cap.Precondition(policy, "v2"),
                                                  current_policy=tuple(sorted(stronger.items()))),))
        consent = plan.Consent(result.scope, True)
        self.assertEqual(plan.validate_consent(selection, discovery, consent), ())
        changed = replace(record, fields=dict(stronger, reviews="4"))
        with self.assertRaisesRegex(ValueError, "delta"):
            plan.validate_consent(selection, replace(discovery, reads={policy: found(changed)}), consent)
        for changes in ({"linear_history": "true"}, {"reviews": "unknown"}, {"required_checks": "unreadable"}):
            current = replace(record, fields={**stronger, **changes})
            self.assertIsNone(plan.preview(selection, replace(discovery, reads={policy: found(current)})).scope)
        self.assertIsNone(plan.preview(replace(selection, merge_method="squash"), discovery).scope)

    def test_canonical_consent_and_enrollment_isolation(self):
        with (patch.object(crewtool, "checkout", side_effect=AssertionError("checkout")),
              patch.object(crewtool, "enrollment", side_effect=AssertionError("enrollment")),
              patch.object(crewtool, "save", side_effect=AssertionError("approval write"))):
            first = plan.preview(self.selection, self.discovery)
            reordered = replace(self.selection, inputs=dict(reversed(self.selection.inputs.items())))
            self.assertEqual(first, plan.preview(reordered, self.discovery))
            self.assertEqual(json.loads(first.scope)["version"], 1)
            consent = plan.Consent(first.scope, True)
            self.assertEqual(plan.validate_consent(reordered, self.discovery, consent), first.steps)
            self.selection.operations[0].fields["name"] = "changed"
            with self.assertRaisesRegex(ValueError, "delta"):
                plan.validate_consent(self.selection, self.discovery, consent)

    def test_equivalent_mappings_preserve_consent_and_detect_drift(self):
        expected = plan.preview(self.selection, self.discovery)
        consent = plan.Consent(expected.scope, True)
        operation, = self.selection.operations
        for mapping in (MappingProxyType, UserDict):
            with self.subTest(mapping=mapping):
                wrapped = replace(operation, fields=mapping(operation.fields))
                selection = replace(self.selection, accounts=mapping(self.selection.accounts),
                                    operations=(wrapped,), inputs=mapping(self.selection.inputs))
                self.assertEqual(plan.preview(selection, self.discovery), expected)
                self.assertEqual(plan.validate_consent(selection, self.discovery, consent), expected.steps)

                other = replace(self.account, key="bob")
                changed = replace(wrapped, fields=mapping({"name": "other"}))
                for request, discovery in (
                    (replace(selection, accounts=mapping({"tracker": other})),
                     replace(self.discovery, accounts={"tracker": found(other)})),
                    (replace(selection, operations=(changed,)), self.discovery),
                    (replace(selection, inputs=mapping(dict(selection.inputs, branch="release"))), self.discovery),
                ):
                    self.assertFalse(plan.preview(request, discovery).blockers)
                    with self.assertRaisesRegex(ValueError, "delta"):
                        plan.validate_consent(request, discovery, consent)

    def test_valid_expansion_still_needs_consent(self):
        first = plan.preview(self.selection, self.discovery)
        consent = plan.Consent(first.scope, True)
        extra = replace(self.target, key="extra")
        discovery = replace(self.discovery, access={**self.discovery.access, extra: found(True)})
        added = plan.Operation(extra, {"name": "extra"})
        for operations in ((added,), (*self.selection.operations, added)):
            changed = replace(self.selection, operations=operations)
            self.assertFalse(plan.preview(changed, discovery).blockers)
            with self.assertRaisesRegex(ValueError, "delta"):
                plan.validate_consent(changed, discovery, consent)
        duplicate = replace(self.selection, operations=self.selection.operations * 2)
        self.assertIsNone(plan.preview(duplicate, discovery).scope)

    def test_installed_import_without_checkout_or_workflow_runner(self):
        script = """
import sys
sys.path.insert(0, sys.argv[1])
from setup import execute, plan
from workflow import capabilities
assert plan.cap is execute.cap is capabilities
assert 'crewtool' not in sys.modules and 'workflow.run' not in sys.modules
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", script, str(crewtool.PACKAGE)], check=True)

    def test_installation_pins_plan_and_capabilities(self):
        original = crewtool.install_digest()
        read = Path.read_bytes
        for name in ("setup/plan.py", "setup/execute.py", "workflow/capabilities.py"):
            def changed(path):
                return read(path) + (b"changed" if path == crewtool.PACKAGE / name else b"")

            with self.subTest(name=name), patch.object(Path, "read_bytes", changed):
                self.assertNotEqual(crewtool.install_digest(), original)


class ExecutionFixture(SetupFixtures):
    def setUp(self):
        super().setUp()
        self.records = {}
        self.writes = []
        self.generation = 0
        self.fail = set()
        self.lost = set()
        outer = self

        class Adapter:
            atomic_create = True

            def discover(self):
                listings = {}
                for coverage, result in outer.discovery.listings.items():
                    if result.outcome is cap.Outcome.FOUND:
                        records = tuple(record for record in outer.records.values()
                                        if (record.identity.provider, record.identity.scope,
                                            record.identity.kind) == coverage)
                        listings[coverage] = found(replace(result.value, records=records))
                    else:
                        listings[coverage] = result
                return replace(outer.discovery, listings=listings)

            def condition(self, target):
                return outer.generation

            def create_guarded(self, target, fields):
                outer.writes.append(target)
                if target in outer.fail:
                    raise RuntimeError("provider failure")
                if target in outer.records:
                    raise RuntimeError("already exists")
                outer.records[target] = cap.Record(target, "r1", dict(fields))
                if target in outer.lost:
                    raise TimeoutError()

            def update(self, precondition, fields):
                raise AssertionError("unexpected update")

        self.adapter = Adapter()


class SetupExecutionTests(ExecutionFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "setup"

    def start(self, identifier="one"):
        consent = plan.Consent(plan.preview(self.selection, self.discovery).scope, True)
        return execute.start(identifier, self.selection, self.discovery, consent, self.adapter, root=self.root)

    def resume(self, identifier="one", *, retry=None):
        return execute.resume(identifier, self.adapter, retry=retry, root=self.root)

    def journal(self, identifier="one"):
        return json.loads((self.root / identifier / "state.json").read_text(encoding="utf-8"))

    def add_team(self):
        team = replace(self.target, kind="team", key="other")
        coverage = team.provider, team.scope, team.kind
        self.selection = replace(self.selection, operations=(
            *self.selection.operations, plan.Operation(team, {"name": "other"})))
        self.discovery = replace(self.discovery, access={**self.discovery.access, team: found(True)},
                                 listings={**self.discovery.listings, coverage: found(
                                     cap.Listing(*coverage, (), True))})
        return team

    def test_lost_create_is_reconciled_once(self):
        self.lost.add(self.target)
        result = self.start()
        self.assertEqual(result["operations"][0]["status"], "success")
        self.assertEqual(result["command"], "setup resume one")
        self.assertEqual(result["retry_command"], "setup resume one --retry-operation <index>")
        self.resume()
        self.generation += 1
        self.records[self.target] = replace(self.record, fields={})
        self.assertEqual(self.resume()["operations"][0]["status"], "held")
        with patch.object(self.adapter, "discover", side_effect=RuntimeError("private")):
            self.assertTrue(self.resume()["operations"][0]["completed"])
        self.records.clear()
        item, = self.resume()["operations"]
        self.assertEqual(item["status"], "held")
        self.assertTrue(item["completed"])
        self.assertNotIn("retry_command", item)
        with self.assertRaises(ValueError):
            self.resume(retry=0)
        self.assertEqual(self.writes, [self.target])

        # A competing creator wins between discovery and the atomic guard.
        create = self.adapter.create_guarded
        for name, fields in (("match", {"name": "demo"}), ("mismatch", {"name": "wrong"})):
            self.records.clear()

            def race(target, patch):
                self.records[target] = cap.Record(target, "external", fields)
                create(target, patch)

            self.adapter.create_guarded = race
            item, = self.start(name)["operations"]
            self.assertEqual(item["status"], "success" if name == "match" else "held")
            self.assertEqual(self.records[self.target].revision, "external")
        self.assertEqual(self.writes, [self.target] * 3)

    def test_concurrent_resume_has_one_writer(self):
        # Stage both approvals without consuming an attempt. Keep the writer
        # inside the adapter until the other thread actually meets the lock.
        for second in ("one", "two"):
            with self.subTest(second=second):
                self.root = Path(self.temp.name) / second
                self.records.clear()
                self.writes.clear()
                self.adapter.atomic_create = False
                self.start()
                if second != "one":
                    self.start(second)
                self.adapter.atomic_create = True
                entered = threading.Event()
                contended = threading.Event()
                release = threading.Event()
                errors, results = [], []
                create = self.adapter.create_guarded
                try_lock = execute._try_lock

                def delayed(target, fields):
                    entered.set()
                    if not release.wait(4):
                        errors.append(TimeoutError("writer was not released"))
                    create(target, fields)

                def attempt(stream):
                    try:
                        try_lock(stream)
                    except OSError:
                        contended.set()
                        raise

                def run(identifier):
                    try:
                        results.append(self.resume(identifier))
                    except BaseException as error:
                        errors.append(error)

                threads = [threading.Thread(target=run, args=(name,), daemon=True)
                           for name in ("one", second)]
                with (patch.object(self.adapter, "create_guarded", delayed),
                      patch.object(execute, "_try_lock", attempt)):
                    threads[0].start()
                    ready = entered.wait(3)
                    threads[1].start()
                    blocked = contended.wait(2)
                    release.set()
                    for thread in threads:
                        thread.join(7)
                        self.assertFalse(thread.is_alive(), "resume did not terminate")
                if errors:
                    raise errors[0]
                self.assertTrue(ready and blocked)
                self.assertEqual([r["operations"][0]["status"] for r in results], ["success"] * 2)
                self.assertEqual(self.writes, [self.target])
                self.assertEqual(len(self.records), 1)
                self.assertEqual(len(list((self.root / "locks").glob("target-*"))), 1)

    def test_lock_errors_are_bounded(self):
        busy = errno.EACCES if os.name == "nt" else errno.EAGAIN
        for code, exception in ((busy, TimeoutError), (errno.EIO, OSError)):
            with (patch.object(execute, "_LOCK_TIMEOUT", 0),
                  patch.object(execute, "_try_lock", side_effect=OSError(code, "lock")) as attempt,
                  self.assertRaises(exception) as raised):
                self.start()
            attempt.assert_called_once()
            if code == errno.EIO:
                self.assertEqual(raised.exception.errno, errno.EIO)
        self.assertFalse(self.writes)

    def test_partial_failure_keeps_approval_and_siblings(self):
        other = self.add_team()
        self.fail.add(self.target)
        scope = plan.preview(self.selection, self.discovery).scope
        result = self.start()
        self.assertEqual([x["status"] for x in result["operations"]], ["failed", "success"])
        self.assertEqual(result["command"], "setup resume one")
        self.assertEqual(result["operations"][0]["retry_command"], "setup resume one --retry-operation 0")
        self.fail.clear()
        self.generation += 1
        original = self.discovery
        for changes in (dict(accounts={"tracker": found(replace(self.account, key="bob"))}),
                        dict(access={self.target: found(True), other: found(False)}),
                        dict(access={self.target: found(False), other: found(True)}),
                        dict(active_runs=found(("busy",))), dict(conflicts=found(("conflict",))),
                        dict(tools={"git": found("3")}), dict(merge_methods=found(("merge",)))):
            self.discovery = replace(original, **changes)
            result = self.resume(retry=0)
            self.assertEqual(result["operations"][0]["status"], "held")
            self.assertTrue(result["operations"][1]["completed"])
            self.assertEqual(self.writes, [self.target, other])
        self.discovery = original
        self.records[self.target] = replace(self.record, fields={"name": "changed"})
        self.assertEqual(self.resume(retry=0)["operations"][0]["status"], "held")
        self.records.clear()
        self.assertEqual(self.resume(retry=0)["operations"][0]["status"], "held")
        self.records[other] = cap.Record(other, "r1", {"name": "other"})
        result = self.resume(retry=0)
        self.assertEqual([x["status"] for x in result["operations"]], ["success", "success"])
        self.assertEqual(self.writes, [self.target, other, self.target])
        state = self.journal()
        self.assertIs(state["approval"], True)
        self.assertEqual(state["scope"], scope)
        self.assertEqual(state["selection"], json.loads(scope)["selection"])

    def test_retry_budget_survives_restart(self):
        self.fail.add(self.target)
        self.start()
        script = """
import json, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from test_setup_plan import ExecutionFixture
from plugins.crewtool.setup import execute
fixture = ExecutionFixture()
fixture.setUp()
fixture.fail.add(fixture.target)
fixture.generation = int(sys.argv[4])
result = execute.resume("one", fixture.adapter, root=sys.argv[3], retry=json.loads(sys.argv[5]))
print(json.dumps([len(fixture.writes), result["operations"][0]]))
"""
        tests = Path(__file__).resolve().parent
        count = len(self.writes)
        for generation, retry, expected in ((0, 0, 0), (1, None, 0), (1, 0, 1)):
            child = subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(tests.parent), str(tests),
                 str(self.root), str(generation), json.dumps(retry)],
                text=True, capture_output=True, check=True, timeout=20)
            writes, item = json.loads(child.stdout)
            self.assertEqual(writes, expected)
            count += writes
            self.assertEqual(item["status"], "held")
            self.assertEqual(self.journal()["operations"][0]["attempts"], count)
        self.assertEqual(count, 2)
        self.assertIn("exhausted", item["reason"])
        self.assertNotIn("retry_command", item)
        with self.assertRaises(ValueError):
            self.resume(retry=0)
        self.assertEqual(self.journal()["operations"][0]["attempts"], 2)
        self.records[self.target] = self.record
        self.assertEqual(self.resume()["operations"][0]["status"], "success")
        self.assertEqual(len(self.writes), 1)

    def test_setup_recovery_is_independent_of_worker_and_ticket(self):
        self.fail.add(self.target)
        with (patch.object(stages, "Recovery") as recovery,
              patch.object(crewtool, "save") as enrollment,
              patch.object(crewtool, "checkout") as checkout):
            self.start()
            self.generation += 1
            self.resume(retry=0)
            recovery.assert_not_called()
            enrollment.assert_not_called()
            checkout.assert_not_called()
        self.assertEqual(self.journal()["operations"][0]["attempts"], stages.MAX_ATTEMPTS)
        self.assertTrue({"ticket", "stages", "stageFailures", "phase"}.isdisjoint(self.journal()))
        self.assertEqual({p.name for p in self.root.iterdir()}, {"one", "locks"})

    def test_protected_creation_including_parents(self):
        self.root = self.root / "nested" / "private setup"
        mkdir = os.mkdir
        modes = {}

        def observe(path, mode=0o777, **kwargs):
            mkdir(path, mode, **kwargs)
            modes[Path(path)] = mode
            execute._verify(Path(path), directory=True)

        with patch.object(os, "mkdir", observe):
            self.start()
        directories = {self.root.parent.parent, self.root.parent, self.root,
                       self.root / "locks", self.root / "one"}
        self.assertEqual(modes, dict.fromkeys(directories, 0o700))
        for path in (self.root / "one" / "state.json", *(self.root / "locks").iterdir()):
            execute._verify(path)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            if path.parent.name == "locks":
                self.assertEqual(path.stat().st_size, 0)

    @unittest.skipUnless(os.name == "nt", "Windows protected mkdir")
    def test_unsupported_windows_runtime_refused_before_creation(self):
        with patch.object(sys, "version_info", (3, 12)), self.assertRaises(RuntimeError):
            self.start()
        self.assertFalse(self.root.exists())

    def test_unsafe_storage_and_paths_refused(self):
        for identifier in ("", "..", "../outside", "a/b", "a\\b", "x:y", "locks", "CON", "-x", "x" * 81):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.start(identifier)
        with self.assertRaises(ValueError):
            execute.resume("one", self.adapter, root=self.root / ".." / "outside")
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        if os.name == "posix":
            self.root.chmod(0o755)
        with self.assertRaises(PermissionError):
            self.start()
        self.assertEqual(list(self.root.iterdir()), [])
        self.root = self.root.parent / "private"
        self.start()
        path = self.root / "one" / "state.json"
        (self.root / "alias").hardlink_to(path)
        with self.assertRaises(PermissionError):
            self.resume()
        self.assertEqual(self.writes, [self.target])

    @unittest.skipUnless(os.name == "posix", "POSIX link and permission checks")
    def test_symlink_and_public_lock_refused(self):
        alias = self.root.parent / "alias"
        alias.symlink_to(self.root.parent, target_is_directory=True)
        with self.assertRaises(PermissionError):
            execute.resume("one", self.adapter, root=alias / "setup")
        self.start()
        lock = self.root / "locks" / "session-one"
        lock.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.resume()
        lock.unlink()
        lock.symlink_to(self.root / "one" / "state.json")
        with self.assertRaises(PermissionError):
            self.resume()

    def test_intent_precedes_write_and_interrupted_replacement_is_recoverable(self):
        create = self.adapter.create_guarded
        replace_file = os.replace
        calls, intents = [], []

        def replace_journal(source, destination):
            status = json.loads(Path(source).read_text(encoding="utf-8"))["operations"][0]["status"]
            calls.append(status)
            if status == "success":
                raise OSError("interrupted")
            replace_file(source, destination)

        def create_after_checkpoint(target, fields):
            intents.append(self.journal())
            create(target, fields)

        with (patch.object(self.adapter, "create_guarded", create_after_checkpoint),
              patch.object(os, "replace", replace_journal),
              patch.object(os, "fsync", wraps=os.fsync) as sync,
              self.assertRaisesRegex(OSError, "interrupted")):
            self.start()
        self.assertGreaterEqual(sync.call_count, 3)
        self.assertEqual(calls, ["pending", "intent", "success"])
        self.assertEqual(intents, [self.journal()])
        intent, = self.journal()["operations"]
        self.assertEqual((intent["attempts"], intent["status"], intent["action"]), (1, "intent", "create"))
        self.assertEqual(intent["target"], json.loads(self.journal()["scope"])["steps"][0]["target"])
        self.assertFalse(list((self.root / "one").glob(".state-*")))
        self.assertEqual(self.resume()["operations"][0]["status"], "success")
        self.assertEqual(self.writes, [self.target])

    def test_failed_intent_save_prevents_provider_call(self):
        replace_file = os.replace

        def interrupt(source, destination):
            if Path(destination).exists():
                raise KeyboardInterrupt()
            replace_file(source, destination)

        with patch.object(os, "replace", interrupt), self.assertRaises(KeyboardInterrupt):
            self.start()
        self.assertFalse(self.writes)
        self.assertEqual(self.journal()["operations"][0]["attempts"], 0)
        self.assertEqual(self.resume()["operations"][0]["status"], "success")

    def test_mapping_snapshots_reload_and_invalid_retries(self):
        scope = plan.preview(self.selection, self.discovery).scope
        for mapping in (MappingProxyType, UserDict):
            name = mapping.__name__
            operation, = self.selection.operations
            selection = replace(self.selection, accounts=mapping(self.selection.accounts),
                                inputs=mapping(self.selection.inputs),
                                operations=(replace(operation, fields=mapping(operation.fields)),))
            self.records.clear()
            self.fail.add(self.target)
            self.generation = mapping({"v": 1})
            execute.start(name, selection, self.discovery, plan.Consent(scope, True), self.adapter, root=self.root)
            for invalid in (-1, True, 1, 0.0, "0"):
                with self.assertRaises(ValueError):
                    self.resume(name, retry=invalid)
            self.generation = mapping({"v": 2})
            self.fail.clear()
            self.assertEqual(self.resume(name, retry=0)["operations"][0]["status"], "success")
            self.assertEqual(self.journal(name)["scope"], scope)
            with self.assertRaises(ValueError):
                self.resume(name, retry=0)
        self.assertEqual(len(self.writes), 4)

    def test_altered_approval_and_operation_order_are_rejected(self):
        self.add_team()
        self.adapter.atomic_create = False
        self.start()
        self.adapter.atomic_create = True
        path = self.root / "one" / "state.json"
        original = path.read_text(encoding="utf-8")
        for field in ("selection", "scope", "operations", "approval"):
            state = json.loads(original)
            if field == "selection":
                state[field]["inputs"]["branch"] = "other"
            elif field == "scope":
                state[field] = state[field].replace("demo", "changed")
            elif field == "operations":
                state[field].reverse()
            else:
                state[field] = False
            path.write_text(json.dumps(state), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.resume()
        self.assertFalse(self.writes)

    def test_revision_guard_and_exact_patch(self):
        self.selection = replace(self.selection, operations=(
            plan.Operation(self.target, {"name": "demo", "description": "new"}),))
        existing = replace(self.record, fields={"name": "demo", "description": "old"})
        self.records[self.target] = existing
        self.discovery = self.adapter.discover()
        calls = []

        def update(guard, fields):
            calls.append((guard, fields))
            self.records[self.target] = replace(existing, revision="r2", fields={**existing.fields, **fields})
            raise TimeoutError("private response")

        self.adapter.update = update
        for index, changed in enumerate((replace(existing, revision=""), replace(existing, revision="r2"),
                                         replace(existing, fields={"name": "demo", "description": "different"}))):
            self.records[self.target] = changed
            result = self.start() if index == 0 else self.resume()
            self.assertEqual(result["operations"][0]["status"], "held")
            self.assertFalse(calls)
        self.records[self.target] = existing
        self.assertEqual(self.resume()["operations"][0]["status"], "success")
        self.resume()
        self.assertEqual(calls, [(cap.Precondition(self.target, "r1"), {"description": "new"})])

    def test_policy_readback_preserves_stronger_controls_and_untouched_fields(self):
        policy = replace(self.target, kind="policy")
        current = {"reviews": "3", "strict": "false", "custom": "keep"}
        self.records[policy] = cap.Record(policy, "r1", current)
        self.selection = replace(self.selection, operations=(
            plan.Operation(policy, {"reviews": "1", "strict": "true"}),))
        coverage = policy.provider, policy.scope, policy.kind
        self.discovery = replace(self.discovery, access={policy: found(True)},
                                 listings={coverage: found(cap.Listing(*coverage, (), True))})
        self.discovery = self.adapter.discover()
        updates = []

        def update(guard, fields):
            updates.append((guard, fields))
            self.records[policy] = cap.Record(policy, "r2", {"reviews": "1", **fields})

        self.adapter.update = update
        self.assertEqual(self.start()["operations"][0]["status"], "held")
        self.records[policy] = cap.Record(policy, "r3", {"reviews": "3", "strict": "true"})
        self.assertEqual(self.resume()["operations"][0]["status"], "held")
        self.records[policy] = cap.Record(policy, "r4", dict(current, strict="true"))
        self.assertEqual(self.resume()["operations"][0]["status"], "success")
        self.assertEqual(updates, [(cap.Precondition(policy, "r1"), {"strict": "true"})])

    def test_inconclusive_readback_requires_fresh_unique_identity(self):
        for name in ("duplicate", "partial", "conflict", "wrong", "revision"):
            self.records.clear()
            self.writes.clear()
            discover = self.adapter.discover

            def uncertain():
                if not self.writes:
                    return discover()
                if name == "wrong":
                    return replace(self.discovery, listings={}, reads={
                        self.target: found(replace(self.record, identity=self.account))})
                if name == "conflict":
                    return replace(discover(), reads={self.target: cap.Result(cap.Outcome.ABSENT)})
                records = ((self.record,) * 2 if name == "duplicate" else
                           (replace(self.record, revision="") if name == "revision" else self.record,))
                return replace(self.discovery, listings={
                    self.coverage: found(cap.Listing(*self.coverage, records, name != "partial"))})

            with self.subTest(name=name), patch.object(self.adapter, "discover", uncertain):
                self.assertEqual(self.start(name)["operations"][0]["status"], "held")
                self.generation += 1
                self.assertEqual(self.resume(name, retry=0)["operations"][0]["status"], "held")
            self.assertEqual(self.resume(name, retry=0)["operations"][0]["status"], "success")
            self.assertEqual(self.writes, [self.target])

    def test_provider_errors_redacted_and_siblings_continue(self):
        other = self.add_team()
        discover = self.adapter.discover
        create = self.adapter.create_guarded
        secret = "private-provider-details"
        for failure in ("discovery", "condition", "write", "readback"):
            self.records.clear()
            self.writes.clear()
            calls = 0

            def observe():
                nonlocal calls
                calls += 1
                if (failure == "discovery" and calls == 1) or (failure == "readback" and calls == 2):
                    raise RuntimeError(secret)
                return discover()

            def condition(target):
                if failure == "condition" and target == self.target:
                    raise RuntimeError(secret)
                return secret

            def write(target, fields):
                if failure == "write" and target == self.target:
                    raise RuntimeError(secret)
                create(target, fields)

            with (self.subTest(failure=failure), patch.object(self.adapter, "discover", observe),
                  patch.object(self.adapter, "condition", condition),
                  patch.object(self.adapter, "create_guarded", write)):
                result = self.start(failure)
                self.assertNotIn(secret, json.dumps(result))
                self.assertNotIn(secret, json.dumps(self.journal(failure)))
                first, sibling = result["operations"]
                self.assertEqual(first["status"], "failed" if failure == "write" else "held")
                self.assertEqual(sibling["status"], "success")
            result = self.resume(failure, retry=0 if failure == "write" else None)
            self.assertEqual([item["status"] for item in result["operations"]], ["success", "success"])
            self.assertEqual(self.writes.count(other), 1)
            self.assertEqual(self.writes.count(self.target), 1)

    def test_create_requires_adapter_guard(self):
        self.adapter.atomic_create = False
        result = self.start()
        self.assertEqual(result["operations"][0]["reason"], "atomic create unavailable")
        self.assertFalse(self.writes)

    def test_unchanged_approved_field_drift_blocks_sibling(self):
        other = replace(self.target, key="other")
        self.selection = replace(self.selection, operations=(
            plan.Operation(self.target, {"name": "demo", "description": "new"}),
            plan.Operation(other, {"name": "other"})))
        existing = cap.Record(self.target, "r1", {"name": "demo", "description": "old"})
        self.records[self.target] = existing
        self.discovery = replace(self.discovery, access={self.target: found(True), other: found(True)},
            listings={self.coverage: found(cap.Listing(*self.coverage, (existing,), True))})
        def update(precondition, fields):
            self.records[self.target] = cap.Record(self.target, "r2", {"name": "drift", **fields})
        self.adapter.update = update
        result = self.start()
        self.assertNotEqual(result["operations"][0]["status"], "success")
        self.assertEqual(result["operations"][1]["status"], "held")
        self.assertNotIn(other, self.writes)

    def test_inconclusive_target_does_not_block_independent_sibling(self):
        other = replace(self.target, kind="team", key="other")
        self.selection = replace(self.selection, operations=(*self.selection.operations,
            plan.Operation(other, {"name": "other"})))
        self.discovery = replace(self.discovery, access={self.target: found(True), other: found(True)},
            reads={other: cap.Result(cap.Outcome.ABSENT)})
        discover = self.adapter.discover
        def uncertain():
            return replace(discover(), listings={self.coverage: cap.Result(cap.Outcome.INCONCLUSIVE)},
                           reads={other: found(self.records[other]) if other in self.records else cap.Result(cap.Outcome.ABSENT)})
        self.adapter.discover = uncertain
        result = self.start()
        self.assertEqual([item["status"] for item in result["operations"]], ["held", "success"])
        self.assertEqual(self.writes, [other])

    def test_interrupted_intent_reconciles_without_replay(self):
        self.fail.add(self.target)
        self.start()
        path = self.root / "one" / "state.json"
        state = json.loads(path.read_text())
        state["operations"][0]["status"] = "intent"
        path.write_text(json.dumps(state))
        self.records[self.target] = cap.Record(self.target, "r2", {"name": "demo"})
        result = execute.resume("one", self.adapter, root=self.root)
        self.assertEqual(result["operations"][0]["status"], "success")
        self.assertEqual(len(self.writes), 1)

    def test_ambiguous_match_is_held(self):
        record = cap.Record(self.target, "r1", {"name": "demo"})
        self.adapter.discover = lambda: replace(self.discovery, listings={self.coverage: found(
            cap.Listing(*self.coverage, (record, record), True))})
        result = self.start()
        self.assertEqual(result["operations"][0]["status"], "held")
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
