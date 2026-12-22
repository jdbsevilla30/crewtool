"""Setup contract at the boundary between an installed launcher and providers."""
from collections import UserDict
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from types import MappingProxyType
import unittest
from unittest.mock import patch

from plugins.crewtool import crewtool
from plugins.crewtool.setup import plan
from plugins.crewtool.workflow import capabilities as cap


def found(value):
    return cap.Result(cap.Outcome.FOUND, value)


class SetupContractTests(unittest.TestCase):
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
from setup import plan
from workflow import capabilities
assert plan.cap is capabilities
assert 'crewtool' not in sys.modules and 'workflow.run' not in sys.modules
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", script, str(crewtool.PACKAGE)], check=True)

    def test_installation_pins_plan_and_capabilities(self):
        original = crewtool.install_digest()
        read = Path.read_bytes
        for name in ("setup/plan.py", "workflow/capabilities.py"):
            def changed(path):
                return read(path) + (b"changed" if path == crewtool.PACKAGE / name else b"")

            with self.subTest(name=name), patch.object(Path, "read_bytes", changed):
                self.assertNotEqual(crewtool.install_digest(), original)


if __name__ == "__main__":
    unittest.main()
