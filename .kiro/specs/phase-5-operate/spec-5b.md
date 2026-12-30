# Phase 5b: Custom domains with HTTPS (AWS targets)

## Decisions (change via spec update)

| Question | Decision |
|---|---|
| Where | Environments that run on AWS: ECS (behind the network's load balancer) and static sites (CloudFront). Local Docker environments get custom domains later: Caddy would need public ACME, which cannot be tested here. |
| DNS | Nimbora never edits DNS. It shows the records to create: one CNAME per name for certificate validation, and one record per name pointing at the load balancer or the CloudFront distribution (CNAME; ALIAS/ANAME at a zone apex). Route 53 automation is later. |
| Certificates | ACM, DNS-validated, requested by the worker through the AWS API (free, outside OpenTofu). One certificate per environment covering all its names (ACM reuses the same validation CNAME for a name in an account, so adding a name only needs records for the new name). In the service's region for ECS; in `us-east-1` for CloudFront. Nimbora polls ACM until the certificate is issued, fails, or times out (ACM gives up after 72 hours). |
| Proof of control | A name serves traffic only after ACM issued a certificate for it, which requires the validation record in the name's DNS. Names are unique per organization (one load balancer per network; CloudFront itself refuses names used elsewhere). |
| Attaching | Through the normal plan and approval flow: the domain plan changes the service or site stack (listener certificate and host rule on the load balancer, or aliases and certificate on CloudFront). The first domain in a network first needs a network plan that adds the HTTPS listener. |
| HTTPS listener | One per load balancer on port 443 (TLS 1.2+ policy), plus port 80 redirecting to HTTPS. Its default certificate is a self-signed placeholder created by OpenTofu (served only to clients asking for a name Nimbora does not host, with a 404). Its private key lives only in the customer's state bucket. |
| Removing | Removing a name changes the desired set; a domain plan detaches it. Certificates no longer attached are deleted from ACM after the plan applies; superseded certificates that were never attached are deleted right away. |
| Limits | Up to 5 names per environment (one load balancer rule holds 5 host values). Lowercase ASCII host names (convert international names to punycode), at least two labels, no wildcards, not under Nimbora's apps domain or AWS's own domains. About 25 environments with domains per load balancer (ACM certificates per listener quota). |
| Permissions | Viewing domains and DNS records: `environment:read`. Adding, removing, and planning: `infra:write` (admins). |
| Role template | `5b-1`: request, tag, describe, and delete ACM certificates tagged `managed-by=nimbora`; import the placeholder certificate; manage listener certificates and rules on Nimbora's load balancers. |
| Not verified | Everything AWS-side runs against moto. A real-AWS checklist is added. |

## Tasks
- [x] 1. Module `nimbora.modules.domains`: models (migration 0012, RLS), name rules, service, router.
- [x] 2. Certificate workflow (request, poll, delete) and attach workflow (wait for the plan, retire old certificates).
- [x] 3. OpenTofu: network HTTPS listener (tls provider in the mirror and lock files), service listener certificate and host rule, site aliases and certificate.
- [x] 4. Template `5b-1`.
- [x] 5. Web: Domains on the environment card with the DNS records to create.
- [x] 6. Tests (moto, real OpenTofu) and docs.
