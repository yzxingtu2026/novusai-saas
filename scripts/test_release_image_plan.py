import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from release_image_plan import PlanInputError, build_plan, main


def digest(char: str) -> str:
    return "sha256:" + char * 64


def layer(char: str, size: int = 10) -> dict:
    return {"digest": digest(char), "size": size}


def target(role: str, layers: list[dict] | None = None) -> dict:
    return {"role": role, "ref": f"registry.example/{role}@{digest('a')}",
            "config": digest("b"), "layers": layers or []}


def present(value: dict) -> dict:
    return {"status": "present", "ref": value["ref"], "config": value["config"],
            "layers": value["layers"]}


class ReleaseImagePlanTests(unittest.TestCase):
    def test_empty_or_ambiguous_identity_is_not_a_ready_release(self):
        with self.assertRaises(PlanInputError):
            build_plan({"targets": [], "observations": {}})
        item = target("api")
        for ref in ("image", "bad path/api", "registry.example/api:tag",
                    "user@registry.example/api", "registry.example/../api"):
            bad = dict(item, ref=f"{ref}@{digest('a')}")
            with self.subTest(ref=ref), self.assertRaises(PlanInputError):
                build_plan({"targets": [bad], "observations": {"api": present(bad)}})
        for role in (" ", "x\ny", "--flag", "secret=value"):
            with self.subTest(role=role), self.assertRaises(PlanInputError):
                build_plan({"targets": [dict(item, role=role)],
                            "observations": {role: present(item)}})

    def test_same_exact_ref_cannot_have_conflicting_metadata_or_status(self):
        first = target("api", [layer("d")])
        second = dict(first, role="worker")
        with self.assertRaises(PlanInputError):
            build_plan({"targets": [first, second], "observations": {
                "api": present(first), "worker": {"status": "missing"}}})
        with self.assertRaises(PlanInputError):
            build_plan({"targets": [first, dict(second, config=digest("e"))],
                        "observations": {role: {"status": "missing"}
                                         for role in ("api", "worker")}})

    def test_duplicate_keys_and_malformed_numbers_fail_without_output(self):
        item = target("api")
        data = json.dumps({"targets": [item],
                           "observations": {"api": {"status": "missing"}}})
        for malformed in (data.replace('"status":', '"status":"timeout","status":'),
                          '{"x":' + '9' * 5000 + '}', '[' * 2000):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "input.json"
                path.write_text(malformed, encoding="utf-8")
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    self.assertEqual(main(["--input", str(path)]), 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("Traceback", stderr.getvalue())

    def test_four_roles_already_present_after_disconnect_transfer_nothing(self):
        targets = [target(f"role-{index}", [layer("c")]) for index in range(4)]
        plan = build_plan({"targets": targets,
                           "observations": {item["role"]: present(item) for item in targets}})
        self.assertEqual(plan["ready_roles"], [item["role"] for item in targets])
        self.assertEqual(plan["missing_roles"], [])
        self.assertEqual(plan["transfer_layers"], [])
        self.assertEqual(plan["transfer_bytes"], 0)

    def test_only_missing_layers_are_planned_and_verified_blobs_are_removed(self):
        item = target("api", [layer("c", 5), layer("d", 7)])
        plan = build_plan({"targets": [item], "observations": {"api": {"status": "missing"}},
                           "verified_blobs": [layer("c", 5)]})
        self.assertEqual(plan["transfer_layers"], [layer("d", 7)])
        self.assertEqual(plan["transfer_bytes"], 7)

    def test_shared_layers_are_deduplicated_across_roles(self):
        targets = [target("api", [layer("c", 5)]), target("worker", [layer("c", 5)])]
        plan = build_plan({"targets": targets,
                           "observations": {"api": {"status": "missing"},
                                            "worker": {"status": "missing"}}})
        self.assertEqual(plan["transfer_layers"], [layer("c", 5)])
        self.assertEqual(plan["transfer_bytes"], 5)

    def test_missing_observation_and_unknown_status_fail_closed(self):
        item = target("api")
        for observations in ({}, {"api": {"status": "timeout"}}):
            with self.subTest(observations=observations), self.assertRaises(PlanInputError):
                build_plan({"targets": [item], "observations": observations})

    def test_present_identity_and_layer_order_conflicts_fail(self):
        item = target("api", [layer("c"), layer("d")])
        reordered = present(item)
        reordered["layers"] = list(reversed(reordered["layers"]))
        wrong_config = present(item)
        wrong_config["config"] = digest("e")
        for observation in (reordered, wrong_config):
            with self.subTest(observation=observation), self.assertRaises(PlanInputError):
                build_plan({"targets": [item], "observations": {"api": observation}})

    def test_digest_size_conflict_fails(self):
        with self.assertRaises(PlanInputError):
            build_plan({"targets": [target("api", [layer("c", 3), layer("c", 4)])],
                        "observations": {"api": {"status": "missing"}}})

    def test_bad_input_does_not_echo_credentials_or_raw_input(self):
        secret = "credential-do-not-print"
        data = {"secret": secret, "targets": [{"role": secret}], "observations": {}}
        with self.assertRaises(PlanInputError) as caught:
            build_plan(data)
        self.assertNotIn(secret, str(caught.exception))

    def test_cli_success_and_failure_exit_status_and_no_input_echo(self):
        item = target("api")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps({"targets": [item],
                                        "observations": {"api": {"status": "missing"}}}),
                            encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(["--input", str(path)]), 0)
            self.assertEqual(json.loads(stdout.getvalue())["transfer_bytes"], 0)
            path.write_text('{"credential":"credential-do-not-print"}', encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(["--input", str(path)]), 2)
            self.assertEqual(stdout.getvalue(), "")
            self.assertNotIn("credential-do-not-print", stderr.getvalue())

    def test_input_read_exception_is_sanitized(self):
        with patch.object(Path, "open", side_effect=PermissionError("secret path")):
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(["--input", "/private/secret"]), 2)
            self.assertEqual(stdout.getvalue(), "")
            self.assertNotIn("secret path", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
