# Phase 4e: Static sites and drift detection

## Decisions taken for this increment (change via spec update)

| Question | Decision |
|---|---|
| Redis | **Deferred, not built.** moto cannot create ElastiCache replication groups and hangs deleting cache clusters; LocalStack supports ElastiCache only in its paid edition, which also needs Docker (unavailable in development). Rather than ship Redis untested, it waits until it can be tested (a real AWS account, or a supported emulator). |
| Static sites | A private S3 bucket per environment behind CloudFront (HTTPS on `*.cloudfront.net`, TLS 1.2+, HTTP redirects to HTTPS), reachable only through the distribution (origin access control, bucket policy limited to that distribution, TLS-only, public access blocked). |
| What gets published | The files under `/usr/share/nginx/html` of the release image, which is where Nimbora's static builds put them (Phase 3b). Read from Nimbora's registry with digests checked; layer whiteouts applied. Other image paths (nginx config) are never uploaded. Images without `index.html` there are refused. |
| Releases and rollback | Each release goes to `releases/v<N>/` once (a marker file records the digest). Deploying or rolling back switches the distribution's origin path and invalidates `/*`. |
| App or site | An environment is either an ECS app or a static site, never both (database index). |
| Drift | Reported, never fixed. A daily Temporal schedule (`NIMBORA_DRIFT_CHECK_INTERVAL_HOURS`, 0 turns it off) runs `tofu plan -refresh-only -lock=false` for every applied stack without an open plan, and members with `infra:write` can check one stack now. Findings list resources and attributes. "Plan again to restore" plans the stack with its last applied settings, through the usual approval. |
| Not drift | Attributes Nimbora changes on purpose (CloudFront origin path, ECS task definition and desired count), attributes that only mirror separate resources (S3 bucket policy and encryption, security group rules), and null vs. empty values. |
| Role template | `4e-1`: `nimbora-sites` policy (S3 buckets `nimbora-site-*`, CloudFront distributions created and changed only with the `managed-by=nimbora` tag, origin access controls) and reading the role's own tags. From `4e-1` on, verification reads the role's `nimbora-template` tag instead of probing resources. cfn-lint caught an invalid action name (`cloudfront:CreateDistributionWithTags`), now removed. |

## Tasks
- [x] 1. Template `4e-1`; verification reads the template tag.
- [x] 2. OpenTofu module `aws_site`.
- [x] 3. Stack kind `site` and drift columns (migration 0010), site plans, replans, drift checks,
  schedule (`CheckAllDrift`) and single checks (`CheckStackDrift`).
- [x] 4. Deployments to sites (`aws_sites.py`, `site_publish`, `site_wait`).
- [x] 5. Tests: `tests/integration/test_sites_drift.py` (3 tests), unit tests for drift
  summaries and module rules. Integration tests now reach moto over HTTPS with a test CA
  (`aws_ca_bundle`), which also exercises the CA bundle setting.
- [x] 6. Web: "Host as a static site on AWS", site and drift on the connection page with "Check
  for drift" and "Plan again to restore"; corrected the connection page's description of the
  role's permissions (it still described 4b).
- [x] 7. Docs.

## Verification notes
- Browser walkthrough: 7/7 (site plan, static deploy with a CloudFront URL, drift clean, a
  console change reported).
- Emulator differences, handled only when `aws_endpoint_url` is set: moto ignores bucket policy
  conditions (so its S3 would deny everything under the TLS-only statement; that statement is
  replaced in emulator runs and checked statically instead), returns extra CloudFront fields, and
  reports CloudFront `aliases` differently.
- The not-drift list was derived from moto runs and the provider's documented behaviour. Real
  AWS may show other spurious differences; that is **not verified**.
