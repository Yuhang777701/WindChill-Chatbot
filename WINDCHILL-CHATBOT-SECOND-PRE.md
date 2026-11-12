# Windchill Chatbot — Second Demo

> **Mentor Review | November 10, 2026**  
> **Project stage:** Local, read-only proof of concept

---
## Background from the First Demo

The first demo left two issues open: retrieving document relationships through the API and authenticating to Windchill. Vaibhav kindly met with me and shared ways to investigate both. Following his guidance, I researched these paths and moved the development environment to Windchill DEV. All subsequent investigations and validations described here were carried out in that environment. The Relationship API issue is now resolved; standalone OAuth remains unresolved.

## 1. Relationship API

In my first demo, I showed seven downstream documents for ST1126-2 in the Windchill Document Tree. I have now verified the Relationship API against that result and integrated it into the chatbot. Relationship questions use the API rather than reading the tree from the web page.

### ST1126-2: downstream documents and their content

> How many downstream files does ST1126-2 have?

ST1126-2 AD.9 has **7 direct downstream relationships** in the verified demo result.

> Can you list them?

| Document | Version |
|---|---|
| 10404100 | V.4 |
| CC0302 | AE.4 |
| D0000153955 | AH.3 |
| FMITW015 | D.6 |
| QPR00029 | M.8 |
| RPSGL001 | AC.6 |
| RQIDC001 | AV.4 |


### ST1126-2: upstream relationship

> Does ST1126-2 have any parent relation?

The verified result contains **one direct upstream document: ST1126 U.7**.

> Give me the details of the parent doc.

The chatbot identifies the related document and provides its available metadata: **WINDCHILL PRODUCT LIFECYCLE MANAGEMENT OVERVIEW**, version **U.7**, state **Released (Prod Rel)**.

### Explore another document

Relationship queries are not limited to ST1126-2. QPR00029 M.8 is another returned document that can be queried directly:

> What are QPR00029's direct downstream documents?

The last verified result contained three:

| Document | Version |
|---|---|
| D0000456752 | E.2 |
| D0000456750 | F.2 |
| D0000456655 | F.2 |

> What about its direct upstream documents?

The last verified result contained six: **ST1126-11 W.3, ST1126 U.7, ST1126-2 AD.9, ST1126-3 AA.3, ST1126-4 W.6, and QPR00028 P.2**.

All relationship results above are direct, accessible relationships under the API's current version configuration. They are not recursive totals or proof of business impact.

---

## 2. OAuth Is Still Unresolved

I tested the OAuth configuration shared for Windchill DEV. When requesting the `WINDCHILL_READ` scope, the authorization flow returns **`AADSTS500011 / invalid_resource`**. No access token is issued, so no OAuth-authenticated Windchill API request can be made. The current demo instead uses a read-only browser bridge through an already signed-in Windchill page; this does not establish that OAuth is working.

I have sent Vaibhav a message asking him to confirm the API scope for the DEV server and am waiting for his response.

---

## 3. Current Improvements

### From single-document queries to composable tasks

The Relationship API solves how the chatbot obtains relationship data. The workflow upgrade improves how it combines queries to fulfill a user's request.

Previously, metadata and relationship queries were handled as separate, single-document operations. The chatbot can now plan a bounded sequence of read-only queries across multiple documents, with later steps using earlier results.

**The language model plans the task; Python validates the plan, executes the queries, and checks completion.** This makes task composition more flexible without allowing arbitrary actions. The upgrade covers metadata and relationship queries; revision comparison and impact analysis retain their existing controlled workflows.

### One request, multiple documents and result-dependent steps

> For each of the seven document versions below, first count its direct downstream files. Then list the direct downstream documents only for those whose count is greater than zero.
>
> - RPSGL001 AC.6
> - RQIDC001 AV.4
> - FMITW015 D.6
> - QPR00029 M.8
> - D0000153955 AH.3
> - CC0302 AE.4
> - 10404100 V.4

The last verified run returned these counts:

| Exact version | Direct downstream count |
|---|---:|
| RPSGL001 AC.6 | 10 |
| RQIDC001 AV.4 | 39 |
| FMITW015 D.6 | 0 |
| QPR00029 M.8 | 3 |
| D0000153955 AH.3 | 11 |
| CC0302 AE.4 | 0 |
| 10404100 V.4 | 0 |

The second step listed related documents for **RPSGL001, RQIDC001, QPR00029, and D0000153955**, based on the nonzero counts from the first step. A zero count is a valid result, not a failed query.

This demonstrates more than batch querying: the chatbot completes a two-step request whose second step depends on the first step's results. Counts remain separate for each root, since different roots may share related documents.

### Existing document workflows

Document Q&A, major-revision checks, revision comparison, and first-layer downstream impact screening remain available:

> What is the latest visible version of ST1126-2?

The version check distinguishes a new major revision from a numeric iteration change. Identifying the latest visible version does not establish that it was recently released or became effective.

> Can you compare the content of ST1126-2 AC.4 and AD.9?

The comparison explains changes between the two specified versions, with source citations for checking the original wording. For example, it identifies two added work-instruction references by document number and title: **D2000034047 — Temporary ECN Processing Work Instructions** and **D2000034046 — PRE-DRAFT ECN PROCESSING WORK INSTRUCTIONS**. First-layer impact screening remains available for identifying potential areas for human review, not confirmed business conclusions.

### Current boundaries

- The application is a local, single-user, read-only PoC, not a production deployment.
- The live Windchill connection still depends on an already signed-in browser page; standalone OAuth is unresolved.
- Relationship results cover accessible direct relationships under the API's current version configuration, not a recursive tree.
- Relationship links are not proof of business impact; impact screening remains limited to the first downstream layer.

---

## Summary

- **Relationship API:** Verified and integrated for the demo cases, including upstream/downstream queries and exploration beyond ST1126-2.
- **OAuth:** Still blocked by `AADSTS500011 / invalid_resource`; confirmation of the DEV API scope is pending.
- **Workflow:** Upgraded from single-document metadata and relationship operations to bounded, multi-document tasks with result-dependent steps.

---

## 4. Next Steps — Mentor Guidance

Vaibhav is on leave this week, and the OAuth follow-up is pending his return. I would appreciate your guidance on what you want me to explore the next few days.
