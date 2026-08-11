#!/usr/bin/env python3
"""Validate and export the reviewed production deployment target."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import re
from pathlib import Path


REQUIRED_KEYS = (
    "GCP_PROJECT_ID",
    "GCP_REGION",
    "CLOUD_RUN_SERVICE",
    "ARTIFACT_REPOSITORY",
    "BUILD_SOURCE_BUCKET",
    "BUILD_SERVICE_ACCOUNT",
    "CLOUD_SQL_INSTANCE",
    "DATABASE_URL_SECRET",
    "APP_SECRET_KEY_SECRET",
    "RUNTIME_SERVICE_ACCOUNT",
)
PLACEHOLDERS = {"", "REPLACE_ME", "CHANGEME", "TODO"}
PROJECT_RE = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
REGION_RE = re.compile(r"^[a-z]+(?:-[a-z0-9]+)+[0-9]$")
RESOURCE_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
SECRET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,254}$")


class TargetValidationError(ValueError):
    pass


def parse_target(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise TargetValidationError(f"{path}:{line_number}: expected KEY=value")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key not in REQUIRED_KEYS:
            raise TargetValidationError(f"{path}:{line_number}: unexpected key {key!r}")
        if key in values:
            raise TargetValidationError(f"{path}:{line_number}: duplicate key {key!r}")
        if any(character in value for character in ("\n", "\r", "\x00")):
            raise TargetValidationError(f"{path}:{line_number}: invalid control character")
        values[key] = value

    missing = [key for key in REQUIRED_KEYS if key not in values]
    if missing:
        raise TargetValidationError(f"Missing target keys: {', '.join(missing)}")
    return values


def validate_target(values: dict[str, str], *, allow_placeholders: bool) -> str:
    placeholders = [key for key, value in values.items() if value.upper() in PLACEHOLDERS]
    if placeholders and not allow_placeholders:
        raise TargetValidationError(
            "Production deployment is locked: replace placeholders for " + ", ".join(placeholders)
        )

    checks = {
        "GCP_PROJECT_ID": PROJECT_RE,
        "GCP_REGION": REGION_RE,
        "CLOUD_RUN_SERVICE": RESOURCE_RE,
        "ARTIFACT_REPOSITORY": RESOURCE_RE,
        "BUILD_SOURCE_BUCKET": RESOURCE_RE,
        "CLOUD_SQL_INSTANCE": RESOURCE_RE,
        "DATABASE_URL_SECRET": SECRET_RE,
        "APP_SECRET_KEY_SECRET": SECRET_RE,
    }
    for key, pattern in checks.items():
        value = values[key]
        if value.upper() in PLACEHOLDERS and allow_placeholders:
            continue
        if not pattern.fullmatch(value):
            raise TargetValidationError(f"Invalid {key}: {value!r}")

    project = values["GCP_PROJECT_ID"]
    service_account_pattern = re.compile(
        rf"^[a-z][a-z0-9-]{{4,28}}[a-z0-9]@{re.escape(project)}\.iam\.gserviceaccount\.com$"
    )
    for key in ("BUILD_SERVICE_ACCOUNT", "RUNTIME_SERVICE_ACCOUNT"):
        service_account = values[key]
        if service_account.upper() in PLACEHOLDERS:
            continue
        if not service_account_pattern.fullmatch(service_account):
            raise TargetValidationError(
                f"{key} must belong to the reviewed GCP project"
            )

    return f"{project}/{values['GCP_REGION']}/{values['CLOUD_RUN_SERVICE']}"


def target_fingerprint(values: dict[str, str]) -> str:
    canonical = "".join(f"{key}={values[key]}\n" for key in REQUIRED_KEYS)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def export_github_env(values: dict[str, str], destination: Path) -> None:
    with destination.open("a", encoding="utf-8") as output:
        for key in REQUIRED_KEYS:
            output.write(f"{key}={values[key]}\n")


def export_github_output(values: dict[str, str], target_lock: str, destination: Path) -> None:
    with destination.open("a", encoding="utf-8") as output:
        for key in REQUIRED_KEYS:
            output.write(f"{key.lower()}={values[key]}\n")
        output.write(f"target_lock={target_lock}\n")


def validate_expected_values(values: dict[str, str], expected_items: list[str]) -> None:
    for item in expected_items:
        if "=" not in item:
            raise TargetValidationError(f"Invalid --expect value {item!r}; expected KEY=value")
        key, expected = item.split("=", 1)
        if key not in REQUIRED_KEYS:
            raise TargetValidationError(f"Invalid --expect key {key!r}")
        if not hmac.compare_digest(values[key], expected):
            raise TargetValidationError(f"Deployment substitution does not match reviewed {key}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--expected-lock")
    parser.add_argument("--github-env", type=Path)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--expect", action="append", default=[])
    parser.add_argument("--allow-placeholders", action="store_true")
    parser.add_argument("--print-lock", action="store_true")
    args = parser.parse_args()

    try:
        values = parse_target(args.target)
        target_display = validate_target(values, allow_placeholders=args.allow_placeholders)
        target_lock = target_fingerprint(values)
        validate_expected_values(values, args.expect)
        if args.expected_lock is not None:
            if not args.expected_lock:
                raise TargetValidationError("DEPLOY_TARGET_LOCK is not configured")
            if not hmac.compare_digest(args.expected_lock, target_lock):
                raise TargetValidationError(
                    f"Deployment target lock mismatch for reviewed target {target_display}"
                )
        if args.github_env:
            export_github_env(values, args.github_env)
        if args.github_output:
            export_github_output(values, target_lock, args.github_output)
    except (OSError, TargetValidationError) as error:
        parser.error(str(error))

    print(f"Validated deployment target: {target_display}")
    if args.print_lock:
        print(f"DEPLOY_TARGET_LOCK={target_lock}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
