# Customer authorization for document AI

Real document egress is closed by default. A project administrator can reference a customer authorization in a project grant event, but cannot create the customer authorization through that API. The server checks the reference when it records the grant and again immediately before sending. The latest project event must be a grant, and its referenced record must match the tenant and project, be within its validity period, and not be revoked. A UUID alone is not evidence.

The customer authorization registry is empty after migration. The runtime has tenant-scoped read access, with no write policy or API endpoint. Before any real use, an authorized evidence custodian must verify the customer authorization and record its opaque reference, verifier and validity window using a separate privileged process. Do not store the customer's contract or authorization text in this table. This change does not approve a custodian, provision a real authorization or activate real traffic. The provider account and transport must still satisfy the separate attestation checks.

A revocation sets a server timestamp and cannot be reversed on that record. The project lock serializes authorization changes with dispatch. If a revocation attempt reports that the project lock is busy, the revocation has not yet taken effect and must be retried. Missing document context blocks even when the provider destination is allowed. Only a document revision verified against the operator-managed synthetic inventory can proceed without a customer authorization; it still needs valid source context and an allowed destination.

See the [document egress inventory](document-egress-inventory.md) for transport-level coverage.
