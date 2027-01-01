"""Summarizing Trivy reports, the arguments Nimbora passes, and the deployment gate."""

from __future__ import annotations

from pathlib import Path

from nimbora.core.config import Settings
from nimbora.modules.builds.service import pinned_image
from nimbora.modules.scans import trivy
from nimbora.modules.scans.models import ImageScan
from nimbora.modules.scans.service import gate_problem


def vuln(vid: str, sev: str, pkg: str = "p", fixed: str | None = "2") -> dict[str, object]:
    return {"VulnerabilityID": vid, "PkgName": pkg, "InstalledVersion": "1", "FixedVersion": fixed,
            "Severity": sev, "Title": "t" * 400, "PrimaryURL": "https://avd.aquasec.com/x"}  # fmt: skip


def test_summary_counts_dedupes_and_orders() -> None:
    report = {
        "Results": [
            {"Target": "os", "Vulnerabilities": [vuln("CVE-3", "LOW"), vuln("CVE-1", "CRITICAL", fixed=None)]},
            {"Target": "python", "Vulnerabilities": [vuln("CVE-2", "HIGH"), vuln("CVE-0", "CRITICAL"),
                                                     vuln("CVE-3", "LOW"), vuln("X", "WEIRD")]},
            {"Target": "empty", "Vulnerabilities": None},
        ]
    }  # fmt: skip
    s = trivy.summarize(report)
    assert s.counts == {"CRITICAL": 2, "HIGH": 1, "MEDIUM": 0, "LOW": 1, "UNKNOWN": 1}
    assert s.total == 5
    # Critical first; among equals, fixable ones first.
    assert [f["id"] for f in s.findings] == ["CVE-0", "CVE-1", "CVE-2", "CVE-3", "X"]
    assert len(s.findings[0]["title"]) == 300
    assert trivy.summarize({}).total == 0


def test_findings_are_capped() -> None:
    many = {
        "Results": [
            {
                "Target": "x",
                "Vulnerabilities": [vuln(f"C{i}", "LOW", pkg=str(i)) for i in range(800)],
            }
        ]
    }
    s = trivy.summarize(many)
    assert (s.total, len(s.findings), s.counts["LOW"]) == (800, trivy.MAX_FINDINGS, 800)


def test_arguments_and_environment() -> None:
    settings = Settings(
        _env_file=None, trivy_path="/usr/local/bin/trivy", trivy_cache_dir=Path("/var/trivy"),
        trivy_skip_db_update=True, trivy_db_repository="mirror.example/trivy-db",
        registry_username="nimbora", registry_password="reg-pass", registry_insecure=True,
    )  # type: ignore[call-arg]  # fmt: skip
    args = trivy.image_args(settings, "registry:5000/nimbora/o/p@sha256:" + "a" * 64)
    assert args[:6] == ["image", "--format", "json", "--quiet", "--scanners", "vuln"]
    assert "--skip-db-update" in args
    assert args[args.index("--db-repository") + 1] == "mirror.example/trivy-db"
    assert args[-2:] == ["--", "registry:5000/nimbora/o/p@sha256:" + "a" * 64]  # never an option
    env = trivy.environment(settings)
    assert (env["TRIVY_USERNAME"], env["TRIVY_PASSWORD"], env["TRIVY_INSECURE"]) == (
        "nimbora", "reg-pass", "true",
    )  # fmt: skip
    assert "reg-pass" not in " ".join(args)  # credentials only in the environment


def test_pinned_image_drops_the_tag() -> None:
    d = "sha256:" + "b" * 64
    assert pinned_image("registry:5000/nimbora/o/p:abc", d) == f"registry:5000/nimbora/o/p@{d}"


def test_gate_messages() -> None:
    on = Settings(_env_file=None, trivy_path="trivy")  # type: ignore[call-arg]
    off = Settings(_env_file=None)  # type: ignore[call-arg]
    clean = ImageScan(status="succeeded", critical=0)
    assert gate_problem(clean, on) is None
    assert "scanning is off" in (gate_problem(clean, off) or "")
    assert "not been scanned" in (gate_problem(None, on) or "")
    assert "not been scanned" in (gate_problem(ImageScan(status="running", critical=0), on) or "")
    assert "scan failed" in (
        gate_problem(ImageScan(status="failed", critical=0, error="x"), on) or ""
    )
    assert "1 critical vulnerability" in (
        gate_problem(ImageScan(status="succeeded", critical=1), on) or ""
    )
