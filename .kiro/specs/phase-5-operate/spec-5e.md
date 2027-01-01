# Phase 5e: Security scanning

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Images | Every successful build's image is scanned with Trivy (vulnerabilities in OS packages and language dependencies found in the image). Scans run on the worker after the build, never block it, and can be repeated on demand. A daily schedule (`nimbora-image-rescans`, `IMAGE_RESCAN_INTERVAL_HOURS`, 0 turns it off) rescans every live release, because new vulnerabilities are published for old packages. |
| Trivy | Pinned version, checksum-verified, shipped in the worker image only. Its vulnerability database is downloaded by Trivy into the worker's cache (from `ghcr.io` by default; `TRIVY_DB_REPOSITORY` for a mirror; `TRIVY_SKIP_DB_UPDATE` for offline installs that update it themselves). Unset `TRIVY_PATH`: scanning is off and the UI says so. |
| Results | Stored per scan: counts per severity, up to 500 findings (critical first: ID, package, installed and fixed versions, title, link), Trivy and database versions. Nothing from the image itself is stored. |
| Blocking | Per environment, **Block critical vulnerabilities** (off by default; changed by whoever may change protection). When on, a deployment or rollback is refused unless the release's latest scan succeeded with no critical findings. While scanning is off or the scan has not finished, it is refused too, with the reason. |
| Permissions | Viewing scans: `project:read`. Rescanning: `deployment:write`. |
| Nimbora's own code | CI scans Nimbora's OpenTofu modules (`trivy config`, high and critical) and fails on new findings. Accepted findings are listed with a reason in `.trivyignore.yaml`. Dependencies are already audited in CI (Phase 1). |
| Not verified | Image scans run against images the tests push to a real registry with known vulnerable package metadata; Trivy and its database are real. |

## Tasks
- [x] 1. Module `nimbora.modules.scans`: model (migration 0014, RLS), Trivy runner, workflows (after build, rescans), API.
- [x] 2. Environment setting and the deployment gate.
- [x] 3. Worker image and CI: Trivy, database download, IaC scan with accepted exceptions.
- [x] 4. Web: scan results on builds and releases; the environment setting.
- [x] 5. Tests and docs.
