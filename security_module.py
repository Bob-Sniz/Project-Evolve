"""
PROJECT EVOLVE — Day 5
Security-tool pipeline: search -> understand -> verify -> patch -> report

This module extends evolve.py rather than replacing it. Every finding
this pipeline produces is recorded as a normal EVOLVE "experience" via
create_experience / record_experience, and folded into the shared
"knowledge" dictionary via update_knowledge. That is what lets EVOLVE's
existing similarity/consistency machinery learn from security findings
the same way it learns from any other problem.

Design note on scope (read this before extending "search"):
    This module identifies and verifies vulnerabilities using public,
    authoritative data (installed package inventories + the NVD CVE
    feed). It does NOT contain or generate exploit code, and the
    "verify" stage deliberately confirms a finding by matching version
    data against published CVE records rather than by attempting to
    trigger the vulnerability. That is a deliberate design choice, not
    a placeholder to fill in later -- keep it that way even as you
    extend "search" to cover more of your own systems.

    "Search" below only enumerates what's installed/listening locally.
    Point this at other machines only if you own them or have explicit
    authorization to test them (the architecture doesn't care where
    the inventory comes from -- feed it packages from a remote host's
    inventory the same way, collected through whatever authorized
    access you already have to that host).

Run:
    python security_module.py                 # scan + report, no patching
    python security_module.py --apply-patches  # also upgrade vulnerable
                                                # packages via pip

Requires network access to NVD (https://services.nvd.nist.gov) to run
the verify stage; without it, findings are reported as "unverified".
No third-party packages are required.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from importlib import metadata as importlib_metadata
from typing import Any, Optional

import evolve


NVD_API_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
NVD_REQUEST_DELAY_SECONDS = 6.0  # be polite to the public NVD rate limit


# ---------------------------------------------------------------------------
# 1. SEARCH — find things worth checking
# ---------------------------------------------------------------------------

def scan_installed_packages() -> list[dict[str, str]]:
    """Return every installed Python package and its version.

    This is the local-system half of "search". It is read-only: it only
    enumerates what importlib already knows is installed.
    """
    packages = []
    for distribution in importlib_metadata.distributions():
        name = distribution.metadata.get("Name")
        version = distribution.version
        if name and version:
            packages.append({"name": name, "version": version})

    packages.sort(key=lambda item: item["name"].lower())
    return packages


def scan_listening_ports() -> list[dict[str, Any]]:
    """Best-effort local listening-port inventory.

    Uses the OS's own tools (netstat on Windows, ss/netstat on
    POSIX) rather than opening any connections itself, so this stays
    a passive inventory step, not a network scanner.
    """
    results: list[dict[str, Any]] = []

    commands: list[list[str]]
    if sys.platform.startswith("win"):
        commands = [["netstat", "-ano"]]
    else:
        commands = [["ss", "-tulnp"], ["netstat", "-tulnp"]]

    output: Optional[str] = None
    used_command: list[str] = []
    for command in commands:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if completed.returncode == 0 and completed.stdout.strip():
                output = completed.stdout
                used_command = command
                break
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue

    if output is None:
        return results

    source_command = " ".join(used_command)
    line_pattern = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3}|\[?::1?\]?|\*):(\d+)")
    for line in output.splitlines():
        if "LISTEN" not in line.upper():
            continue
        match = line_pattern.search(line)
        if match:
            results.append({
                "address": match.group(1),
                "port": int(match.group(2)),
                "raw_line": line.strip(),
                "source_command": source_command,
            })

    return results


def search(include_ports: bool = True) -> dict[str, Any]:
    """Run the full search stage and return everything found."""
    findings: dict[str, Any] = {
        "timestamp": evolve.current_timestamp(),
        "packages": scan_installed_packages(),
    }
    if include_ports:
        findings["listening_ports"] = scan_listening_ports()
    return findings


# ---------------------------------------------------------------------------
# 2. UNDERSTAND — explain what a finding is, in plain language
# ---------------------------------------------------------------------------

def understand_package(package: dict[str, str]) -> dict[str, Any]:
    """Produce a plain-language description of a package finding.

    This stage does not yet say whether the package is vulnerable --
    that's the verify stage's job. It just frames what's being looked at.
    """
    return {
        "subject": f"{package['name']} {package['version']}",
        "description": (
            f"Installed Python package '{package['name']}', "
            f"version {package['version']}. Checking this version "
            "against published CVE records to see whether it's a "
            "known-vulnerable version."
        ),
    }


# ---------------------------------------------------------------------------
# 3. VERIFY — confirm against NVD, never by attempting exploitation
# ---------------------------------------------------------------------------

def _nvd_request(params: dict[str, str]) -> Optional[dict[str, Any]]:
    """Make one request to the NVD CVE API 2.0 and return parsed JSON."""
    query = urllib.parse.urlencode(params)
    url = f"{NVD_API_URL}?{query}"

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "project-evolve-security-module/0.1"},
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
        return {"error": str(error)}


def _version_in_range(version: str, config_node: dict[str, Any]) -> bool:
    """Check a version string against an NVD CPE match's version bounds.

    NVD gives bounds as plain dotted-version strings (versionStartIncluding,
    versionEndExcluding, etc). This does a best-effort tuple comparison;
    it intentionally errs toward "can't confirm" over a false positive.
    """
    def to_tuple(value: str) -> tuple:
        parts = re.split(r"[.\-+]", value)
        numeric_parts = []
        for part in parts:
            if part.isdigit():
                numeric_parts.append(int(part))
            else:
                break
        return tuple(numeric_parts) if numeric_parts else (0,)

    try:
        target = to_tuple(version)
    except Exception:
        return False

    start_inc = config_node.get("versionStartIncluding")
    start_exc = config_node.get("versionStartExcluding")
    end_inc = config_node.get("versionEndIncluding")
    end_exc = config_node.get("versionEndExcluding")

    if start_inc and target < to_tuple(start_inc):
        return False
    if start_exc and target <= to_tuple(start_exc):
        return False
    if end_inc and target > to_tuple(end_inc):
        return False
    if end_exc and target >= to_tuple(end_exc):
        return False

    return True


def verify_package(
    package: dict[str, str],
    max_results: int = 20,
) -> dict[str, Any]:
    """Query NVD for CVEs mentioning this package, then try to confirm
    whether the installed version falls inside an affected range.

    Returns a status of:
      - "confirmed_vulnerable": version falls in a published affected range
      - "possible_match_unconfirmed": package name appears in CVEs, but the
        version range couldn't be parsed/matched with confidence
      - "no_known_cve": no NVD records found for this package name
      - "verification_failed": the NVD request itself failed (e.g. no
        network access, rate limited)
    """
    name = package["name"]
    version = package["version"]

    response = _nvd_request({
        "keywordSearch": name,
        "resultsPerPage": str(max_results),
    })

    if response is None or "error" in response:
        return {
            "package": name,
            "version": version,
            "status": "verification_failed",
            "detail": response.get("error") if response else "no response",
            "cves": [],
        }

    vulnerabilities = response.get("vulnerabilities", [])
    if not vulnerabilities:
        return {
            "package": name,
            "version": version,
            "status": "no_known_cve",
            "detail": "No NVD records matched this package name.",
            "cves": [],
        }

    confirmed: list[dict[str, Any]] = []
    possible: list[dict[str, Any]] = []

    for item in vulnerabilities:
        cve = item.get("cve", {})
        cve_id = cve.get("id", "UNKNOWN")
        descriptions = cve.get("descriptions", [])
        summary = next(
            (d["value"] for d in descriptions if d.get("lang") == "en"),
            "",
        )

        matched_range = False
        range_found = False
        for configuration in cve.get("configurations", []):
            for node in configuration.get("nodes", []):
                for cpe_match in node.get("cpeMatch", []):
                    if not cpe_match.get("vulnerable"):
                        continue
                    criteria = cpe_match.get("criteria", "")
                    if name.lower() not in criteria.lower():
                        continue
                    has_bounds = any(
                        key in cpe_match
                        for key in (
                            "versionStartIncluding", "versionStartExcluding",
                            "versionEndIncluding", "versionEndExcluding",
                        )
                    )
                    if has_bounds:
                        range_found = True
                        if _version_in_range(version, cpe_match):
                            matched_range = True

        record = {"id": cve_id, "summary": summary[:300]}
        if matched_range:
            confirmed.append(record)
        elif range_found:
            # A version range existed but this install falls outside it.
            continue
        else:
            possible.append(record)

    if confirmed:
        status = "confirmed_vulnerable"
        cves = confirmed
    elif possible:
        status = "possible_match_unconfirmed"
        cves = possible
    else:
        status = "no_known_cve"
        cves = []

    return {
        "package": name,
        "version": version,
        "status": status,
        "detail": (
            "Version falls inside a published affected range."
            if status == "confirmed_vulnerable"
            else "CVE records reference this package, but version-range "
                 "data was insufficient to confirm a match -- treat as "
                 "needing manual review."
            if status == "possible_match_unconfirmed"
            else "No NVD records matched this package name."
        ),
        "cves": cves,
    }


# ---------------------------------------------------------------------------
# 4. PATCH — propose or apply a fix
# ---------------------------------------------------------------------------

def propose_patch(verification: dict[str, Any]) -> dict[str, Any]:
    """Build a patch recommendation for a verified finding.

    Does not pin a specific "fixed version" from NVD data (NVD doesn't
    reliably supply one) -- recommends upgrading to the latest available
    release and re-verifying, which is the safe default.
    """
    if verification["status"] not in (
        "confirmed_vulnerable", "possible_match_unconfirmed",
    ):
        return {"action": "none", "reason": "No verified issue to patch."}

    package = verification["package"]
    return {
        "action": "upgrade",
        "package": package,
        "command": [sys.executable, "-m", "pip", "install",
                    "--upgrade", package],
        "reason": (
            f"{len(verification['cves'])} CVE record(s) associated with "
            f"{package} {verification['version']}."
        ),
    }


def apply_patch(patch: dict[str, Any], apply: bool = False) -> dict[str, Any]:
    """Run (or simulate) the proposed patch command.

    apply=False (the default) performs a dry run only and never touches
    the system -- it just reports what would be run. Pass apply=True
    (wired to --apply-patches on the CLI) to actually execute pip.
    """
    if patch["action"] != "upgrade":
        return {"applied": False, "reason": "No actionable patch."}

    if not apply:
        return {
            "applied": False,
            "dry_run": True,
            "would_run": " ".join(patch["command"]),
        }

    try:
        completed = subprocess.run(
            patch["command"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return {
            "applied": completed.returncode == 0,
            "dry_run": False,
            "return_code": completed.returncode,
            "stdout_tail": completed.stdout[-800:],
            "stderr_tail": completed.stderr[-800:],
        }
    except subprocess.TimeoutExpired:
        return {"applied": False, "dry_run": False, "reason": "Timed out."}


# ---------------------------------------------------------------------------
# 5. REPORT — fold a finding back into EVOLVE as an experience
# ---------------------------------------------------------------------------

_finding_counter = 0


def _next_experience_id() -> str:
    global _finding_counter
    _finding_counter += 1
    return f"SEC-{_finding_counter:04d}"



def record_finding_as_experience(
    package: dict[str, str],
    explanation: dict[str, Any],
    verification: dict[str, Any],
    patch: dict[str, Any],
    patch_result: dict[str, Any],
) -> dict[str, Any]:
    """Wrap one security finding in EVOLVE's standard experience schema.

    Records the verification outcome separately from operational
    remediation so EVOLVE does not confuse missing evidence with success.
    """

    verification_status = verification["status"]

    # A security check is not proof that a package is secure.
    if verification_status == "confirmed_vulnerable":
        success = False
    else:
        success = None

    remediation = {
        "proposed": patch.get("action") == "upgrade",
        "attempted": not patch_result.get("dry_run", False)
        and patch.get("action") == "upgrade",
        "applied": patch_result.get("applied", False),
        "verified": False,
    }

    evaluation_notes = [
        verification["detail"],
        "No remediation is considered verified without a fresh "
        "vulnerability check after the upgrade.",
    ]

    if remediation["applied"]:
        evaluation_notes.append(
            "An upgrade command completed, but remediation remains "
            "unverified."
        )
    elif remediation["proposed"]:
        evaluation_notes.append(
            "An upgrade was proposed but not applied."
        )

    experience = evolve.create_experience(
        experience_id=_next_experience_id(),
        problem=explanation["subject"],
        operation={"name": "vulnerability_check", "type": "security"},
        context={
            "source": "Day 5 security pipeline",
            "package": package["name"],
            "version": package["version"],
        },
        strategy={
            "name": "nvd_cve_verification",
            "approach": explanation["description"],
        },
        process=[
            "Search: enumerate installed package and version.",
            "Understand: describe what the package is being checked for.",
            "Verify: query NVD CVE records and match version ranges.",
            "Patch: propose/apply an upgrade if a match was confirmed.",
            "Report: record the outcome as an EVOLVE experience.",
        ],
        result={
            **verification,
            "remediation": remediation,
        },
        success=success,
        performance={"steps": 5},
        evaluation={
            "evaluated": True,
            "outcome_accepted": success,
            "notes": evaluation_notes,
        },
    )

    stored = evolve.record_experience(experience)
    evolve.update_knowledge(stored)
    return stored



def build_report(experiences: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize a batch of recorded security experiences."""
    by_status: dict[str, int] = {}
    for exp in experiences:
        status = exp["result"]["status"]
        by_status[status] = by_status.get(status, 0) + 1

    return {
        "timestamp": evolve.current_timestamp(),
        "total_packages_checked": len(experiences),
        "by_status": by_status,
        "confirmed_vulnerable": [
            {
                "package": exp["context"]["package"],
                "version": exp["context"]["version"],
                "cves": [c["id"] for c in exp["result"]["cves"]],
            }
            for exp in experiences
            if exp["result"]["status"] == "confirmed_vulnerable"
        ],
        "needs_manual_review": [
            {
                "package": exp["context"]["package"],
                "version": exp["context"]["version"],
                "cves": [c["id"] for c in exp["result"]["cves"]],
            }
            for exp in experiences
            if exp["result"]["status"] == "possible_match_unconfirmed"
        ],
    }


# ---------------------------------------------------------------------------
# Pipeline orchestration
# ---------------------------------------------------------------------------

def run_pipeline(
    apply_patches: bool = False,
    limit_packages: Optional[int] = None,
    delay_between_requests: float = NVD_REQUEST_DELAY_SECONDS,
) -> dict[str, Any]:
    """Run search -> understand -> verify -> patch -> report end to end."""
    evolve.print_section("PROJECT EVOLVE — DAY 5: SECURITY PIPELINE")

    print("SEARCH: enumerating installed packages...")
    found = search(include_ports=True)
    packages = found["packages"]
    if limit_packages:
        packages = packages[:limit_packages]
    print(f"  {len(packages)} package(s) to check "
          f"(of {len(found['packages'])} installed).")
    print(f"  {len(found.get('listening_ports', []))} listening port(s) "
          "observed locally (informational only; not checked against CVEs "
          "in this pass).")

    recorded = []
    for index, package in enumerate(packages, start=1):
        print(f"\n[{index}/{len(packages)}] {package['name']} "
              f"{package['version']}")

        print("  UNDERSTAND...")
        explanation = understand_package(package)

        print("  VERIFY (querying NVD)...")
        verification = verify_package(package)
        print(f"    status: {verification['status']}")

        print("  PATCH...")
        patch = propose_patch(verification)
        patch_result = apply_patch(patch, apply=apply_patches) \
            if patch["action"] == "upgrade" else {"applied": False}

        print("  REPORT (recording experience)...")
        experience = record_finding_as_experience(
            package, explanation, verification, patch, patch_result,
        )
        recorded.append(experience)

        if index < len(packages):
            time.sleep(delay_between_requests)

    report = build_report(recorded)

    evolve.print_section("SECURITY REPORT")
    print(json.dumps(report, indent=4, ensure_ascii=False))

    return report


if __name__ == "__main__":
    run_pipeline(apply_patches="--apply-patches" in sys.argv)