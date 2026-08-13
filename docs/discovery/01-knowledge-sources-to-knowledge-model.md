# Technical Discovery 01 — API Knowledge Sources → API Knowledge Model

**Status:** founding document
**Responded to by:** [Proposal 0001 — Laboratory Design](../proposals/0001-laboratory-design.md)

---

## 1. Executive Summary

The first technical investigation indicates that the proposed chain is technically sound:

**API Knowledge Sources → API Knowledge Model → Ingestion Plan → Validation → Reliable Execution**

However, the API Knowledge Model should not be designed as a single normalized representation of an API specification.

The recommended conceptual model is:

**Source Artifacts**
→ **Evidence**
→ **Knowledge Claims**
→ **Resolved API Model**
→ **Derived Capabilities**
→ **Ingestion Plan**

The critical distinction is between:

* what a source says;
* what the platform observed;
* what the platform inferred;
* what the customer confirmed;
* what the platform currently believes;
* what the platform is sufficiently confident to automate.

OpenAPI is already a strong machine-readable description of HTTP API surface area, including servers, paths, operations, parameters, schemas, security schemes, callbacks, and webhooks. Postman collections provide another structured representation of requests, examples, and workflows.

Neither representation, however, should be treated as the complete truth about an API.

The API Knowledge Model therefore needs to preserve **provenance, evidence, uncertainty, contradictions, and temporal validity** as first-class concepts.

### Preliminary recommendation

The conceptual core should be an **evidence-backed claim model** rather than a flat API document.

A simplified representation is:

```text
API
 ├── Sources
 │    ├── OpenAPI document
 │    ├── Documentation
 │    ├── Postman collection
 │    ├── Customer statement
 │    └── Runtime observations
 │
 ├── Evidence
 │    ├── documented
 │    ├── observed
 │    ├── customer-confirmed
 │    └── derived
 │
 ├── Claims
 │    ├── endpoint exists
 │    ├── authentication required
 │    ├── field is identifier
 │    ├── field is modification timestamp
 │    ├── pagination mechanism
 │    └── incremental strategy
 │
 ├── Resolution
 │    ├── accepted claims
 │    ├── conflicting claims
 │    └── unresolved questions
 │
 └── Derived Capabilities
      ├── full load possible
      ├── incremental load possible
      ├── deletion detection possible
      └── ingestion plan readiness
```

This should remain a conceptual model for now. No production database design is implied.

---

## 2. What Exactly Should the Platform Know About an API?

A useful taxonomy is broader than the conventional API specification model.

The knowledge domains can be divided into eight major groups.

### 2.1 API Identity and Context

The platform needs to know:

* API identity;
* API provider;
* API name;
* API version;
* base URLs;
* environments;
* documentation locations;
* API specification locations;
* deployment/environment differences;
* resource naming conventions;
* API lifecycle/deprecation information.

Example:

```text
API: Salesforce REST API
Version: vXX
Environment: production
Base URL: https://...
Provider: Salesforce
```

Important distinction:

**API identity is not necessarily equivalent to an API URL.**

The same logical API may expose different environments, versions, or regional endpoints.

---

## 3. Authentication and Authorization Knowledge

Authentication needs to be represented separately from authorization.

The model may need to understand:

* authentication mechanism;
* credential type;
* credential location;
* token endpoint;
* token acquisition flow;
* token expiration;
* refresh mechanism;
* required headers;
* required scopes;
* required roles;
* endpoint-specific authorization;
* tenant/account context;
* authentication prerequisites.

OpenAPI can describe several security mechanisms, including API keys, HTTP authentication, mutual TLS, OAuth2, and OpenID Connect. It can also associate security requirements with operations.

However:

> OpenAPI describing an OAuth2 scheme does not necessarily prove that the documented flow works with the credentials available to our customer.

Therefore:

```text
Documented:
OAuth2 client credentials

Observed:
Token endpoint successfully returned access token

Customer confirmed:
Client has required scope

Operational conclusion:
Authentication is executable
```

These are different pieces of knowledge.

---

## 4. Resource and Entity Knowledge

The platform needs to understand what the API exposes.

Potential concepts include:

* resource;
* entity;
* collection;
* individual resource;
* nested resource;
* relationship;
* parent-child relationship;
* resource identifier;
* natural identifier;
* composite identifier;
* resource lifecycle;
* supported operations.

Example:

```text
Resource: Customer

Collection endpoint:
GET /customers

Individual endpoint:
GET /customers/{customer_id}

Identifier:
customer_id
```

But the model should not assume:

```text
URL path contains "customer"
→ therefore this is an entity
```

That may be a useful inference, but it is not deterministic.

---

## 5. Endpoint and Operation Knowledge

This is the most deterministic part of the model.

An operation may include:

* HTTP method;
* path;
* operation identifier;
* description;
* request parameters;
* request body;
* response status codes;
* response schemas;
* headers;
* authentication requirements;
* deprecation;
* related operations;
* examples.

OpenAPI already provides a strong structural representation for this information. Its Paths and Operations describe available HTTP operations, parameters, responses, security requirements, and related constructs.

The platform should therefore **reuse established API semantics rather than inventing a competing endpoint model**.

The important addition is evidence and operational interpretation.

For example:

```text
GET /customers
```

can have:

```text
Documented:
exists

Observed:
returns HTTP 200

Observed:
response contains "data"

Observed:
response contains pagination metadata

Inference:
pagination is cursor-based

Status:
partially validated
```

---

## 6. Request Knowledge

For ingestion, knowing an endpoint exists is insufficient.

The platform may need to know:

### Path parameters

```text
/customers/{customer_id}
```

### Query parameters

```text
limit
cursor
updated_after
status
```

### Headers

```text
Authorization
Accept
X-Tenant-ID
```

### Request body

Potentially relevant for POST-based search APIs or APIs that require complex queries.

### Parameter semantics

Not only:

```text
parameter: limit
type: integer
```

but potentially:

```text
limit:
  meaning: maximum number of records
  default: 100
  maximum: 1000
```

The distinction is important because the first is often documented structurally, while the second may require documentation interpretation or experimentation.

---

## 7. Response and Schema Knowledge

The model should distinguish at least:

### Structural schema

What fields exist and their declared types.

### Observed schema

What fields actually appeared in responses.

### Semantic interpretation

What those fields mean.

For example:

```text
Field:
updated_at

Documented type:
string(date-time)

Observed:
ISO-8601 timestamp

Inferred semantic role:
possible modification timestamp
```

The last statement is fundamentally different from the first two.

JSON Schema provides a standardized vocabulary for describing and validating JSON structure, but schema validity does not establish the business semantics of a field.

Therefore:

> **Schema knowledge and semantic knowledge should not be collapsed.**

This becomes particularly important for incremental ingestion.

---

## 8. Identifier Knowledge

Identifiers deserve their own conceptual category.

The platform may need to distinguish:

* primary resource identifier;
* composite identifier;
* external identifier;
* natural key;
* nested identifier;
* parent identifier;
* opaque cursor;
* request correlation identifier.

Example:

```text
id:
  candidate_role: entity_identifier
  evidence:
    - documentation
    - observed uniqueness
  confidence:
    high
```

But:

> `id` is not automatically the primary identifier.

Some APIs expose:

```text
id
external_id
customer_number
uuid
```

and their semantics may differ.

The platform should therefore model identifier **claims**, not simply identify a field based on naming conventions.

---

## 9. Pagination Knowledge

Pagination is one of the most important operational API capabilities.

Possible mechanisms include:

* offset;
* page number;
* cursor;
* continuation token;
* next URL;
* Link header;
* opaque token;
* time-window pagination;
* undocumented/custom mechanisms.

The knowledge model should capture:

```text
Pagination strategy
How next page is determined
Request parameter(s)
Response location
Termination condition
Page size
Maximum page size
Ordering requirements
```

Example:

```text
strategy: cursor
request:
  parameter: cursor
response:
  next_cursor: response.meta.next_cursor
termination:
  next_cursor == null
```

The crucial point is that pagination is often only partially represented in an API specification.

Therefore it is an excellent candidate for:

```text
documented → observed → validated
```

rather than simply:

```text
parsed from OpenAPI
```

---

## 10. Filtering, Sorting and Search Semantics

The model should capture capabilities relevant to efficient extraction:

* filtering;
* sorting;
* search;
* date filtering;
* range filtering;
* field selection;
* expansion;
* nested resource inclusion.

These capabilities can determine whether an API supports a practical incremental strategy.

For example:

```text
GET /customers?updated_after=...
```

is much more relevant to incremental ingestion than merely knowing that:

```text
GET /customers
```

exists.

---

## 11. Incremental Extraction Knowledge

This is one of the most important semantic domains.

Potential knowledge includes:

* modification timestamp;
* creation timestamp;
* cursor;
* monotonic identifier;
* change sequence;
* server-side change token;
* updated-since filter;
* deleted-since filter;
* snapshot semantics;
* ordering guarantees;
* timestamp precision;
* timezone;
* late-arriving updates;
* mutation visibility;
* retention window.

The platform should distinguish:

```text
Field exists:
updated_at
```

from:

```text
updated_at represents last modification time
```

and from:

```text
updated_at can safely be used as an incremental watermark
```

These are three different claims with progressively stronger requirements.

This distinction is likely to become one of the most important design principles of the entire product.

---

## 12. Deletion Knowledge

Deletion semantics should be modeled independently.

Possible behaviors:

* hard delete;
* soft delete;
* tombstone;
* deleted flag;
* deleted timestamp;
* deletion endpoint;
* deletion webhook;
* deletion feed;
* no observable deletion mechanism.

The absence of deletion knowledge is itself important.

For example:

```text
Known:
records can be deleted

Unknown:
how deletions become observable through the API

Consequence:
incremental synchronization cannot guarantee deletion completeness
```

The model should allow that conclusion rather than forcing a guessed strategy.

---

## 13. Rate Limits and Operational Constraints

Potential knowledge:

* requests per second;
* requests per minute;
* daily quotas;
* burst limits;
* concurrency limits;
* endpoint-specific limits;
* response headers;
* retry-after behavior;
* quota reset behavior;
* account-specific limits.

These may be:

```text
documented
```

or:

```text
observed
```

or:

```text
inferred from repeated responses
```

Rate limiting should therefore be treated as a knowledge domain, not simply a runtime configuration.

---

## 14. Error Semantics

The model should understand:

* HTTP status codes;
* application-level error codes;
* retryable errors;
* authentication failures;
* authorization failures;
* validation errors;
* rate-limit responses;
* temporary failures;
* permanent failures;
* partial response semantics.

HTTP itself provides standardized request/response semantics and status codes, but APIs can add application-specific semantics on top of HTTP.

Therefore:

```text
HTTP 429
```

can be deterministically recognized as a status code while:

```text
"retry after 30 seconds"
```

may depend on headers or provider-specific behavior.

---

## 15. Versioning and Lifecycle Knowledge

Potential knowledge:

* API version;
* version negotiation;
* version in URL;
* version in headers;
* deprecated endpoints;
* sunset dates;
* backward compatibility;
* breaking-change indicators;
* documentation version.

This knowledge should be temporal.

An API fact is not necessarily timeless.

For example:

```text
GET /customers supports offset pagination
```

may have been true in API v1 and false in API v2.

---

## 16. Relationships and Dependencies

The model should potentially represent:

```text
Customer
  └── Orders
        └── Order Items
```

and operational dependencies such as:

```text
GET /customers
      ↓
GET /customers/{id}/orders
```

or:

```text
Authentication
      ↓
Token
      ↓
API requests
```

This becomes important when an ingestion plan requires multiple operations.

OpenAPI also has mechanisms for links, callbacks, and webhooks that can express relationships between operations.

However, documented relationships and operationally discovered relationships should remain distinguishable.

---

## 17. What the Taxonomy Suggests

The API Knowledge Model should probably have at least these conceptual domains:

```text
API
├── Identity
├── Environments
├── Authentication
├── Authorization
├── Resources
├── Relationships
├── Operations
├── Requests
├── Responses
├── Schemas
├── Fields
├── Identifiers
├── Pagination
├── Filtering
├── Sorting
├── Incremental Extraction
├── Deletion Semantics
├── Rate Limits
├── Error Semantics
├── Versioning
├── Lifecycle
└── Operational Constraints
```

This is a **knowledge taxonomy**, not yet a database schema.

---

## 18. How Knowledge Can Be Acquired

Different sources have different strengths.

| Knowledge              |    OpenAPI |       Docs | Postman | Customer | Provider | Experiment | Runtime |     AI |
| ---------------------- | ---------: | ---------: | ------: | -------: | -------: | ---------: | ------: | -----: |
| API identity           |       High |       High |  Medium |     High |     High |        Low |  Medium | Medium |
| Endpoint existence     |       High |       High |    High |   Medium |     High |       High |    High |    Low |
| HTTP method            |       High |       High |    High |   Medium |     High |       High |    High |    Low |
| Parameters             |       High |       High |    High |   Medium |     High |       High |    High | Medium |
| Response schema        |       High |       High |    High |   Medium |     High |       High |    High | Medium |
| Authentication         |       High |       High |    High |     High |     High |       High |    High | Medium |
| Pagination             |     Medium |       High |  Medium |   Medium |     High |       High |    High |   High |
| Rate limits            | Low/Medium |       High |     Low |   Medium |     High |       High |    High | Medium |
| Identifier semantics   |        Low |     Medium |     Low |   Medium |     High |     Medium |    High |   High |
| Modification timestamp |        Low |     Medium |     Low |   Medium |     High |     Medium |    High |   High |
| Incremental safety     |        Low | Low/Medium |     Low |   Medium |     High |       High |    High |   High |
| Delete semantics       |        Low |     Medium |     Low |   Medium |     High |       High |    High |   High |
| Actual error behavior  |        Low |     Medium |  Medium |   Medium |     High |       High |    High | Medium |
| Undocumented behavior  |       None |       None |     Low |   Medium |   Medium |       High |    High | Medium |
| Business semantics     |        Low |     Medium |    High |     High |     High |     Medium |  Medium |   High |

The table reveals an important architectural property:

> **No single source is sufficient.**

The platform should therefore be designed around **evidence accumulation**, not source replacement.

---

## 19. Source Types

A useful distinction is between **source artifacts** and **knowledge derived from them**.

### Source Artifacts

Examples:

```text
OpenAPI document
Documentation page
Postman collection
Customer note
Provider response
Example request
Example response
HTTP trace
Runtime observation
```

A source artifact should be preserved independently of the claims extracted from it.

This allows the platform to answer:

> "Why do we believe this?"

without losing the original evidence.

---

## 20. Deterministic vs. Inferential Knowledge

This distinction should be fundamental.

### Deterministic

A parser can establish the statement directly from the source.

Example:

```text
OpenAPI says:
GET /customers exists.
```

The system can safely create:

```text
Claim:
operation(GET /customers) exists

Evidence:
OpenAPI document
```

No AI is required.

---

### Inferential

The source contains clues, but the conclusion requires interpretation.

Example:

```text
Field:
updated_at

Description:
"Date when the customer was last changed."
```

A system may infer:

```text
updated_at is a candidate modification timestamp.
```

But that is not equivalent to:

```text
updated_at is safe to use as an incremental watermark.
```

The second claim requires stronger evidence.

---

## 21. A More Useful Knowledge Classification

The proposed:

```text
Unknown
→ Inferred
→ Observed
→ Confirmed
→ Trusted
```

is directionally useful but technically too linear.

The problem is that these concepts describe different dimensions.

For example, a fact can simultaneously be:

```text
Documented
Observed
Customer-confirmed
```

Or:

```text
Documented
Observed contradictory
```

Therefore they should not necessarily be represented as a single lifecycle state.

### Recommended separation

Represent at least four dimensions:

```text
Claim
├── Evidence
├── Provenance
├── Confidence
└── Resolution Status
```

### Provenance

How was the claim established?

```text
documented
customer_provided
provider_provided
observed
derived
inferred
```

### Confidence

How strongly does the platform believe the claim?

```text
very_low
low
medium
high
very_high
```

### Resolution status

What is the current state of competing evidence?

```text
unresolved
supported
accepted
contradicted
superseded
rejected
```

### Operational trust

Whether the claim is sufficiently reliable for a particular automated action.

This should probably be **derived**, not stored as an absolute truth.

For example:

```text
Claim:
updated_at is the modification timestamp

Confidence:
high

Evidence:
documentation + runtime observations

Operational capability:
eligible_for_incremental_watermark = true
```

This is better than:

```text
status = trusted
```

because trust is contextual.

---

## 22. Why "Trusted" Should Probably Not Be a Primitive State

Consider:

```text
Claim A:
GET /customers exists.
```

High confidence may be enough to generate an ingestion request.

But:

```text
Claim B:
updated_at is a safe incremental watermark.
```

requires much stronger evidence.

Therefore:

> **Trust should be evaluated against an action or capability.**

Instead of asking:

```text
Is this claim trusted?
```

the system can eventually ask:

```text
Is this claim sufficiently supported to enable incremental synchronization?
```

That is a much more useful question for the product.

---

## 23. Proposed Conceptual Model

The strongest candidate model identified in this discovery is an **evidence-backed knowledge graph**, although "graph" here refers to the conceptual relationships, not a decision to use a graph database.

The core concepts are:

```text
API
SourceArtifact
Evidence
Claim
Subject
Object
Observation
Resolution
Question
Capability
```

---

## 24. Candidate Claim Model

Conceptually:

```yaml
Claim:
  id: claim_123
  subject:
    type: field
    reference: customer.updated_at
  predicate:
    type: semantic_role
  value:
    type: modification_timestamp
  provenance:
    type: documented
    source: source_456
    location: "#/components/schemas/Customer/properties/updated_at"
  confidence:
    level: medium
  resolution:
    status: supported
  validity:
    observed_at: 2026-08-11T...
  dependencies:
    - claim_124
```

This is intentionally conceptual.

The important idea is:

> A claim should be independently traceable to evidence.

---

## 25. Example: Incremental Timestamp

Consider an API with:

```json
{
  "id": "123",
  "updated_at": "2026-08-11T10:00:00Z"
}
```

The platform might accumulate:

### Claim 1

```text
Customer has field updated_at.
```

Evidence:

```text
Observed response
```

### Claim 2

```text
updated_at is a timestamp.
```

Evidence:

```text
Observed response
Schema declaration
```

### Claim 3

```text
updated_at represents modification time.
```

Evidence:

```text
Documentation
```

### Claim 4

```text
updated_at can be supplied as a filter.
```

Evidence:

```text
Observed request succeeds:
GET /customers?updated_after=...
```

### Claim 5

```text
updated_at is monotonic enough to be used as an incremental watermark.
```

Evidence:

```text
Repeated observations
Provider documentation
Controlled experiment
```

Only after these claims are sufficiently supported should the system derive:

```text
Capability:
incremental_sync_supported
```

This illustrates why a flat schema is insufficient.

---

## 26. Evidence Should Be First-Class

Evidence should preserve enough context to reproduce or inspect the reasoning.

Potential evidence attributes:

```text
source_id
source_type
acquired_at
source_version
location
content_hash
environment
request
response
timestamp
actor
extraction_method
parser_version
```

For documentation:

```text
source:
https://provider.example/docs/customers

location:
section "Pagination"

retrieved_at:
...

content_hash:
...
```

For runtime observations:

```text
request:
GET /customers?limit=100

response:
HTTP 200

observed_at:
...

environment:
production

response_hash:
...
```

The model does not necessarily need to store complete raw responses inside the knowledge model.

It should at least be able to reference preserved evidence.

---

## 27. Provenance Model

There is useful precedent for treating provenance as a first-class data concern.

The W3C PROV model describes provenance in terms of entities, activities, agents, derivations, and relationships between them, specifically to represent how information was produced and support assessment of reliability and trustworthiness.

We should not automatically adopt PROV-DM wholesale.

However, its conceptual lesson is directly relevant:

> **A knowledge assertion without knowledge of how it was produced is materially less useful.**

A lightweight product-specific provenance model is probably preferable for the MVP.

---

## 28. Contradictory Knowledge

The model must explicitly support contradictions.

Example:

### Documentation

```text
GET /customers supports offset pagination.
```

### Runtime

Observed:

```text
Response contains next_cursor.
```

### Customer

```text
Use cursor pagination in production.
```

The system should not overwrite the first fact.

It should represent:

```text
Claim A:
pagination = offset
source = documentation
status = contradicted

Claim B:
pagination = cursor
source = runtime + customer
status = accepted
```

This creates a much more useful system than silently choosing one value.

---

## 29. Contradiction Resolution

Resolution should probably consider:

1. source type;
2. recency;
3. environment;
4. API version;
5. direct observation;
6. reproducibility;
7. customer/provider confirmation;
8. consistency with other observations.

There should **not** be a universal rule such as:

```text
Observed > Documentation > Customer
```

because the correct ordering depends on the claim.

For example:

```text
Observed:
response contained field "foo"
```

is strong evidence that the field existed in that response.

But:

```text
Observed once:
updated_at increased
```

is not sufficient to prove that `updated_at` is a complete and reliable modification watermark.

Therefore evidence quality is **claim-specific**.

---

## 30. Temporal Validity

API knowledge should be time-aware.

A claim may depend on:

```text
API version
environment
tenant
region
time
```

Example:

```text
GET /customers supports cursor pagination
```

could be valid for:

```text
API v2
production
```

but not:

```text
API v1
sandbox
```

Therefore claims should conceptually support validity context.

At minimum:

```text
valid_from
valid_until
api_version
environment
```

where applicable.

This becomes important for long-lived integrations.

---

## 31. Customer Confirmation

Customer confirmation should be represented as a distinct provenance/evidence type.

For example:

```text
Claim:
external_customer_id is the business identifier.

Evidence:
customer-confirmed
```

But customer confirmation should not automatically mean:

```text
universally true
```

The customer may be wrong, or the statement may apply only to their tenant.

Therefore:

```text
customer_confirmed
```

is evidence about a claim, not a magical override of all other evidence.

---

## 32. API Provider Information

Provider information should similarly be represented separately.

Potential evidence:

```text
provider documentation
provider support response
provider engineering confirmation
provider API metadata
```

This is especially useful when documentation is ambiguous.

The model should preserve the distinction between:

```text
provider says X
```

and:

```text
runtime demonstrates X
```

because those have different meanings.

---

## 33. Direct Experimentation

Direct experimentation is likely to become one of the most important knowledge acquisition mechanisms.

Examples:

```text
Does endpoint exist?
Does authentication work?
Does cursor parameter work?
What happens when cursor is exhausted?
Does updated_after filter actually filter?
What happens to records after deletion?
Does the API return duplicate records?
What happens near the timestamp boundary?
```

The platform can turn these into explicit experiments.

Conceptually:

```text
Experiment
├── Hypothesis
├── Request
├── Expected outcome
├── Actual outcome
└── Resulting claims
```

This is much stronger than asking an LLM to "figure out how this API works."

---

## 34. Runtime Observation

Runtime behavior should produce evidence independently of the knowledge extraction process.

For example:

```text
Observed:
HTTP 429

Headers:
Retry-After: 30

Response:
...

Timestamp:
...
```

From this the system can derive:

```text
Claim:
API may rate-limit requests.

Claim:
Retry-After header is observed on 429 responses.
```

But it should not automatically derive:

```text
Rate limit = 2 requests/second
```

from a single observation.

---

## 35. AI's Appropriate Role

The investigation strongly suggests that AI should operate primarily in the **interpretation layer**, not the evidence layer.

### Strong candidates for deterministic processing

* OpenAPI parsing;
* JSON/YAML parsing;
* Postman parsing;
* JSON Schema validation;
* HTTP request construction;
* HTTP response parsing;
* parameter extraction;
* reference resolution;
* structural comparison;
* response schema inference;
* experiment execution;
* consistency checks.

OpenAPI itself is designed to allow machines to discover and understand API capabilities, so much of the structural work does not need an LLM.

### Strong candidates for AI assistance

* interpreting natural-language documentation;
* identifying semantic descriptions;
* identifying candidate entity identifiers;
* identifying candidate modification timestamps;
* interpreting pagination descriptions;
* identifying likely relationships;
* extracting constraints from prose;
* reconciling ambiguous documentation;
* generating candidate claims;
* explaining contradictions;
* proposing experiments.

### Weak AI candidates

AI should not be the authoritative mechanism for:

* deciding that an endpoint exists when deterministic evidence is available;
* validating HTTP behavior;
* proving pagination works;
* proving a timestamp is a safe watermark;
* determining whether an API request succeeded;
* deciding whether a failed ingestion is complete.

The emerging principle is therefore sound:

> **AI proposes structured hypotheses; deterministic mechanisms and evidence establish operational truth whenever possible.**

This is a recommendation, not yet a product decision.

---

## 36. Structured AI Output

If AI is introduced, its output should be constrained to candidate knowledge.

Example:

```yaml
candidate_claim:
  subject: customer.updated_at
  predicate: possible_semantic_role
  value: modification_timestamp
reasoning_basis:
  - field description says "last modified"
  - field type is date-time
confidence:
  medium
required_validation:
  - verify updated_at changes after record modification
  - verify filtering by updated_at
```

The important property is:

```text
AI output → candidate claim
```

rather than:

```text
AI output → production ingestion behavior
```

---

## 37. Candidate Conceptual Architecture of Knowledge

A useful conceptual model is:

```text
                    ┌──────────────────────┐
                    │    Source Artifact   │
                    │                      │
                    │ OpenAPI              │
                    │ Docs                 │
                    │ Postman              │
                    │ Customer Input       │
                    │ Provider Input       │
                    │ Runtime Evidence     │
                    └──────────┬───────────┘
                               │
                               ▼
                    ┌──────────────────────┐
                    │       Evidence       │
                    │                      │
                    │ extracted            │
                    │ observed             │
                    │ confirmed            │
                    │ derived              │
                    └──────────┬───────────┘
                               │
                               ▼
                    ┌──────────────────────┐
                    │    Knowledge Claim   │
                    │                      │
                    │ subject              │
                    │ predicate            │
                    │ value                │
                    │ provenance           │
                    │ confidence           │
                    │ validity             │
                    └──────────┬───────────┘
                               │
                    ┌──────────┴───────────┐
                    ▼                      ▼
          ┌─────────────────┐    ┌──────────────────┐
          │ Conflict /      │    │ Human Questions  │
          │ Resolution      │    │                  │
          └────────┬────────┘    └────────┬─────────┘
                   │                      │
                   └──────────┬───────────┘
                              ▼
                   ┌──────────────────────┐
                   │ Resolved API Model   │
                   │                      │
                   │ current accepted     │
                   │ knowledge            │
                   └──────────┬───────────┘
                              │
                              ▼
                   ┌──────────────────────┐
                   │ Derived Capabilities │
                   │                      │
                   │ full load            │
                   │ incremental          │
                   │ deletion detection   │
                   │ pagination           │
                   └──────────┬───────────┘
                              │
                              ▼
                   ┌──────────────────────┐
                   │    Ingestion Plan    │
                   └──────────────────────┘
```

This architecture is conceptual.

It does not imply a graph database, event-driven architecture, specific programming language, or specific persistence technology.

---

## 38. Candidate API Knowledge Model

A first conceptual schema could be:

```yaml
ApiKnowledge:
  api:
    identity:
    provider:
    versions:
    environments:
  sources:
    - id:
      type:
      location:
      acquired_at:
      version:
      content_reference:
  entities:
    - id:
      type:
      name:
  operations:
    - id:
      method:
      path:
      resource:
      request:
      response:
  schemas:
    - id:
      fields:
  claims:
    - id:
      subject:
      predicate:
      value:
      evidence:
        - source_id:
          type:
          location:
          observed_at:
      confidence:
      resolution:
      validity:
  questions:
    - id:
      question:
      related_claims:
      required_evidence:
  capabilities:
    - name:
      status:
      supporting_claims:
```

This is intentionally not a production schema.

Its purpose is to test whether the conceptual boundaries are correct.

---

## 39. The Most Important Separation

The model should distinguish three things:

### API Description

"What does the source say?"

```text
OpenAPI:
GET /customers
```

### API Knowledge

"What does our platform currently believe?"

```text
GET /customers exists
```

### API Capability

"What can we safely do?"

```text
customers can be incrementally synchronized
```

These must not become the same object.

The transformation is:

```text
Description
    ↓
Evidence
    ↓
Knowledge
    ↓
Capability
```

Each step should require progressively stronger evidence.

---

## 40. Minimum Viable Knowledge

For the MVP, the platform probably does **not** need to understand every aspect of an API.

The minimum knowledge needed to execute a useful ingestion is likely:

### API-level

* API identity;
* environment/base URL;
* authentication mechanism;
* credentials/configuration requirements.

### Endpoint-level

* resource;
* HTTP method;
* endpoint;
* required parameters;
* response location;
* response schema.

### Extraction-level

* pagination;
* entity identifier;
* incremental strategy, if available;
* deletion behavior, if available.

### Operational-level

* relevant rate limits;
* retry behavior;
* known non-retryable errors;
* constraints necessary for safe execution.

### Epistemic-level

For every critical piece of knowledge:

* source;
* evidence;
* confidence;
* unresolved ambiguity;
* validation status.

That last group is essential.

Without it, the product risks turning guesses into ingestion behavior.

---

## 41. Future Knowledge

Useful but not necessarily MVP-critical:

* rich resource relationships;
* API version migration knowledge;
* advanced rate-limit modeling;
* endpoint performance characteristics;
* semantic field classifications;
* provider-specific behavioral profiles;
* automatic experiment generation;
* historical knowledge evolution;
* advanced anomaly detection;
* webhook semantics;
* sophisticated deletion models.

These can evolve after the core knowledge loop is proven.

---

## 42. Interesting but Probably Unnecessary Initially

Potential examples:

* full API ontology;
* universal semantic understanding of business concepts;
* automatic discovery of every undocumented endpoint;
* generic API behavior prediction;
* universal CDC abstraction;
* generalized API knowledge graph for arbitrary consumers;
* autonomous AI API reverse engineering.

These could become technically interesting but are not required to prove the core product hypothesis.

---

## 43. Critical Technical Risks

### Risk 1 — Building an API Documentation Parser Instead of an Intelligence System

If the product primarily converts:

```text
OpenAPI → internal schema
```

it may become a better parser rather than a differentiated ingestion product.

#### Mitigation

The knowledge model must explicitly represent:

```text
evidence
observations
uncertainty
conflicts
validation
```

---

### Risk 2 — Confidence Becoming a Decorative Number

A field such as:

```text
confidence = 0.87
```

is easy to implement but difficult to interpret.

Why is it 0.87?
What evidence produced it?
What action is safe at 0.87?

#### Recommendation

Do not begin with a sophisticated numerical confidence model.

Start with:

```text
provenance
evidence
supporting claims
contradicting claims
validation status
```

A confidence score can later be derived from these.

---

### Risk 3 — Treating Observed Behavior as Universal Truth

A single runtime observation is contextual.

Example:

```text
GET /customers
returned cursor
```

does not prove:

```text
cursor pagination is always used.
```

It may depend on:

* account;
* dataset size;
* API version;
* request parameters;
* environment.

#### Mitigation

Observations need context.

---

## 44. Risk 4 — Customer Confirmation Being Treated as Absolute Truth

The customer may know things the provider documentation does not explain.

But the customer can also be mistaken.

Therefore:

```text
customer_confirmed
```

should be strong evidence, not an unconditional override.

---

## 45. Risk 5 — Knowledge Becoming Stale

The API can change.

Therefore the model needs a concept of:

```text
when was this known?
under which API version?
under which environment?
when was it last observed?
```

This is likely more important than an elaborate initial confidence algorithm.

---

## 46. Risk 6 — Modeling Everything Before Knowing What Execution Needs

A huge API ontology could become a major engineering project without improving ingestion reliability.

The correct dependency is:

```text
What must execution know?
        ↓
What knowledge enables that?
        ↓
What evidence establishes that knowledge?
        ↓
What sources can provide that evidence?
```

This should control the eventual scope of the model.

---

## 47. Key Technical Recommendation

The first technical design principle I would record is:

> **The API Knowledge Model should be capability-oriented and evidence-backed, rather than documentation-oriented.**

Meaning:

Do not ask only:

```text
"What does this API look like?"
```

Ask:

```text
"What do we know about this API?"
"What evidence supports it?"
"What contradicts it?"
"What remains unknown?"
"What operations does that knowledge safely enable?"
```

This aligns the technical model directly with the product's eventual responsibility.

---

## 48. Preliminary Decisions

These are recommendations from this discovery, not founder decisions.

### DECISION CANDIDATE 01

**Represent API knowledge as evidence-backed claims.**

Status:

```text
Recommended
Not yet founder-approved
```

### DECISION CANDIDATE 02

**Keep source artifacts separate from normalized knowledge.**

Status:

```text
Recommended
Not yet founder-approved
```

### DECISION CANDIDATE 03

**Do not use a single linear knowledge state such as Unknown → Inferred → Observed → Confirmed → Trusted.**

Instead model:

```text
provenance
+
evidence
+
confidence
+
resolution
+
validity
```

Status:

```text
Recommended
Not yet founder-approved
```

### DECISION CANDIDATE 04

**Treat operational trust as capability-specific.**

Example:

```text
sufficiently trusted for full load
```

does not imply:

```text
sufficiently trusted for incremental synchronization
```

Status:

```text
Recommended
Not yet founder-approved
```

### DECISION CANDIDATE 05

**Use deterministic mechanisms for structural facts and validation; use AI primarily for semantic interpretation and hypothesis generation.**

Status:

```text
Recommended
Not yet founder-approved
```

---

## 49. Open Questions

Several important questions remain unresolved.

### OQ-01 — What is the atomic unit of knowledge?

Is it:

```text
field
endpoint
claim
observation
experiment
```

or a combination?

My current hypothesis is that **Claim** should be the epistemic atomic unit.

---

### OQ-02 — How should claims be resolved?

We need a formal mechanism for:

```text
supporting evidence
contradicting evidence
superseded evidence
context-specific evidence
```

This deserves its own investigation.

---

### OQ-03 — How much history should be retained?

Should the system preserve:

```text
every observed state
```

or only:

```text
current knowledge + relevant evidence
```

This affects storage, debugging, auditability, and API evolution.

---

### OQ-04 — What constitutes sufficient evidence for incremental synchronization?

This is probably one of the most important questions in the entire technical discovery.

For example:

```text
updated_at exists
```

is easy.

But:

```text
updated_at is safe as a watermark
```

requires a much stronger definition.

---

### OQ-05 — How should experiments be represented?

Should experiments be first-class objects?

Potentially:

```text
Experiment
→ Hypothesis
→ Procedure
→ Observation
→ Claims
```

This may become important for API intelligence.

---

### OQ-06 — How much of the knowledge model is generic?

We should determine which concepts are universal:

```text
HTTP
endpoint
parameter
schema
pagination
identifier
timestamp
```

versus provider-specific:

```text
cursor semantics
rate-limit semantics
authentication quirks
deletion behavior
```

This is directly related to the product's ability to generalize across heterogeneous APIs.

---

## 50. Proposed Validation Experiments

Before designing the production model, I recommend validating the conceptual model against real APIs.

### Experiment 1 — Same API, Multiple Sources

Take one API and collect:

```text
OpenAPI
documentation
Postman collection
example requests
example responses
customer-style notes
runtime observations
```

Determine whether the proposed claim/evidence model can represent all relevant information without losing meaning.

#### Success criterion

The model can represent:

* agreement;
* missing information;
* contradictions;
* observations;
* inferred semantics.

---

### Experiment 2 — Incremental Timestamp

Take an API with a candidate:

```text
updated_at
```

Test:

1. field exists;
2. field changes after update;
3. filter works;
4. ordering behavior;
5. timestamp precision;
6. boundary behavior;
7. updates with identical timestamps;
8. late-arriving records.

#### Success criterion

The system can distinguish:

```text
candidate modification field
```

from:

```text
validated incremental watermark
```

---

### Experiment 3 — Pagination Discovery

Use an API whose pagination is poorly documented.

Start with documentation and examples.

Then experiment against the API.

#### Success criterion

The knowledge model can evolve from:

```text
Unknown
```

to:

```text
Candidate pagination mechanism
```

to:

```text
Observed pagination behavior
```

without rewriting historical evidence.

---

### Experiment 4 — Contradictory Documentation

Create a controlled case where:

```text
documentation says offset
runtime shows cursor
customer says cursor
```

#### Success criterion

The model retains all three pieces of evidence and produces an explicit resolved state rather than silently overwriting information.

---

## 51. Current Technical Understanding

The first investigation leads to the following conceptual chain:

```text
                    KNOWLEDGE ACQUISITION
OpenAPI ───────┐
Documentation ─┤
Postman ───────┤
Customer ──────┤
Provider ──────┤
Experiments ───┤
Runtime ───────┘
       │
       ▼
   Source Artifacts
       │
       ▼
     Evidence
       │
       ▼
 Knowledge Claims
       │
       ├───────────────┐
       ▼               ▼
  Resolution       Questions
       │
       ▼
 Resolved API Knowledge
       │
       ▼
 Derived Capabilities
       │
       ▼
   Ingestion Plan
```

This appears technically coherent and does not require changing the product vision.

The most important architectural insight so far is that **knowledge acquisition and knowledge resolution should be separate concerns**.

---

## 52. What We Should Investigate Next

The next technical question should **not** be infrastructure.

The most logical dependency is:

> **How should API Knowledge Claims be represented, resolved, validated, and promoted into executable capabilities?**

More specifically:

### Technical Discovery 02

**Knowledge Claims → Evidence → Confidence → Conflict Resolution → Capability Readiness**

The investigation should answer:

1. What is the atomic claim?
2. What is evidence?
3. How are claims linked to evidence?
4. How are conflicting claims represented?
5. How does new evidence change existing knowledge?
6. How should confidence be calculated or derived?
7. What does "validated" mean?
8. When is a claim sufficient to enable an ingestion capability?
9. How does the system know when it must ask the customer?
10. How does knowledge evolve over time?

Only after those questions are sufficiently understood should we design the actual **Ingestion Plan**.

That preserves the dependency:

**Knowledge Model → Trust/Validation Model → Ingestion Plan**

rather than prematurely jumping from API documentation directly to execution.

---

## 53. Discovery Status

| Area                       | Status                           |
| -------------------------- | -------------------------------- |
| API knowledge taxonomy     | Initial model established        |
| Source taxonomy            | Initial model established        |
| Provenance concept         | Strong candidate                 |
| Evidence-backed claims     | Strong candidate                 |
| Linear knowledge lifecycle | Challenged                       |
| Confidence model           | Open                             |
| Contradiction handling     | Open                             |
| Temporal validity          | Important requirement identified |
| AI role                    | Initial boundary established     |
| Production schema          | Deliberately deferred            |
| Technology selection       | Deliberately deferred            |
| Ingestion Plan schema      | Deferred                         |
| Validation model           | Next investigation               |

### Overall conclusion

**The core technical hypothesis remains viable.**

The strongest emerging design principle is:

> **Do not build an API documentation model. Build a system that accumulates, evaluates, and resolves evidence about an API until it can safely derive executable ingestion capabilities.**

That distinction is likely to be central to whether the product becomes merely an API connector generator or develops a meaningful **API intelligence layer**.
