from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("validate_deploy_target.py")
BASE_TARGET = """\
GCP_PROJECT_ID=correct-project
GCP_REGION=asia-southeast1
CLOUD_RUN_SERVICE=agreement-dashboard
ARTIFACT_REPOSITORY=agreement-app
BUILD_SOURCE_BUCKET=correct-project-agreement-build-source
BUILD_SERVICE_ACCOUNT=agreement-build@correct-project.iam.gserviceaccount.com
CLOUD_SQL_INSTANCE=agreement-db
DATABASE_URL_SECRET=agreement-database-url
APP_SECRET_KEY_SECRET=agreement-app-secret
RUNTIME_SERVICE_ACCOUNT=agreement-dashboard@correct-project.iam.gserviceaccount.com
"""
BASE_LOCK = hashlib.sha256(BASE_TARGET.encode("utf-8")).hexdigest()


class DeployTargetValidationTests(unittest.TestCase):
    def run_validator(self, target: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            target_path = Path(directory, "target.env")
            target_path.write_text(target, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(SCRIPT), "--target", str(target_path), *arguments],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_complete_target_and_matching_lock_pass(self):
        result = self.run_validator(
            BASE_TARGET,
            "--expected-lock",
            BASE_LOCK,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_target_lock_fails_closed(self):
        result = self.run_validator(
            BASE_TARGET,
            "--expected-lock",
            "0" * 64,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("target lock mismatch", result.stderr)

    def test_lock_covers_build_database_and_runtime_coordinates(self):
        changed_build_target = BASE_TARGET.replace(
            "BUILD_SERVICE_ACCOUNT=agreement-build@correct-project.iam.gserviceaccount.com",
            "BUILD_SERVICE_ACCOUNT=other-build@correct-project.iam.gserviceaccount.com",
        )
        changed_target = BASE_TARGET.replace(
            "CLOUD_SQL_INSTANCE=agreement-db",
            "CLOUD_SQL_INSTANCE=other-db",
        )
        build_result = self.run_validator(changed_build_target, "--expected-lock", BASE_LOCK)
        result = self.run_validator(changed_target, "--expected-lock", BASE_LOCK)
        self.assertNotEqual(build_result.returncode, 0)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("target lock mismatch", build_result.stderr)
        self.assertIn("target lock mismatch", result.stderr)

    def test_external_database_target_uses_explicit_none(self):
        external_target = BASE_TARGET.replace(
            "CLOUD_SQL_INSTANCE=agreement-db",
            "CLOUD_SQL_INSTANCE=none",
        )
        result = self.run_validator(external_target)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_build_substitution_fails_closed(self):
        result = self.run_validator(
            BASE_TARGET,
            "--expect",
            "GCP_PROJECT_ID=wrong-project",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match reviewed GCP_PROJECT_ID", result.stderr)

    def test_placeholder_is_allowed_only_for_ci_syntax_check(self):
        placeholder_target = BASE_TARGET.replace(
            "BUILD_SOURCE_BUCKET=correct-project-agreement-build-source",
            "BUILD_SOURCE_BUCKET=REPLACE_ME",
        ).replace("correct-project", "REPLACE_ME")
        blocked = self.run_validator(placeholder_target)
        allowed = self.run_validator(placeholder_target, "--allow-placeholders")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_unknown_or_duplicate_keys_are_rejected(self):
        unknown = self.run_validator(BASE_TARGET + "EXTRA=value\n", "--allow-placeholders")
        duplicate = self.run_validator(BASE_TARGET + "GCP_REGION=us-central1\n", "--allow-placeholders")
        self.assertNotEqual(unknown.returncode, 0)
        self.assertNotEqual(duplicate.returncode, 0)


if __name__ == "__main__":
    unittest.main()
