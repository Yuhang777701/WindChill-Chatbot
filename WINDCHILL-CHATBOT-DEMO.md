# Windchill Chatbot Demo

> **2026-11-09 implementation update:** The WRS default server is now `windchilldev`. Relationship lookup uses Structure APIs, supports either direction and any visible document root, and can drill into another layer through follow-up questions. Word downloads are not restricted to the nine uploaded sample files. Browser-session authentication is still required; OAuth is unresolved. See the [current usage and boundaries](./demo/README.md#development-server-chat-and-api-relations). The original demonstration below is historical sample context.

**Mentor Review | November 3, 2026**

---

## 1. What I Want to Build

I want to build a **Windchill chatbot** that lets users ask questions, retrieves documents they are authorized to access, and answers using the source content.

I started with a local, read-only Demo. It supports **document Q&A, version comparison, and potential impact screening** within a defined scope.

For this Demo, I use **ST1126-2**, as the main document.

The test case includes:

- **Two selected revisions: AC and AD**, using versions ST1126-2 AC.4 and ST1126-2 AD.9 for comparison.
- **Seven direct child documents**, as shown in Windchill's Document Tree.

I will first show what it can do, then explain the architecture and current challenges.

---

## 2. Live Demo: A Natural Conversation

### Start with Everyday Conversation

I can talk to the chatbot normally, without starting with a document request.

> Hi! How are you today?

> What can you help me with?

Ordinary conversation does not require a Windchill read. When I move to a document question, the system selects the relevant workflow.

### Ask About Downstream Files

I can ask in everyday language, without naming an API or a page filter.

> How many downstream files does ST1126-2 have?

> Can you list them?

> What is CC0302 about?

The second question follows the first one, so I do not need to repeat the document number.

For this Demo, "downstream files" means the **direct children in Document Tree**. Seven were verified previously. The scope does not include every deeper-level document.

The current list comes from the Windchill page view, not from a verified reverse-relationship WRS endpoint.


### Ask About Updates and Changes

Returning to the main document, I can ask:

> Has ST1126-2 been updated recently?

Once the relevant revisions are identified, I can follow up:

> Has ST1126-2 been updated recently?

I do not need to begin by typing exact version identifiers. The system resolves the comparison pair from the available version information and asks for clarification when needed.

**AC to AD is a revision change; AD.8 to AD.9 is an iteration within the same revision.** A newer version does not automatically mean it is effective, so the lifecycle state also matters.

The program computes a deterministic text diff, and the model explains the changes with evidence from the selected versions.

### Follow Up on Potential Impact

After the comparison, I can continue:

> Could these changes affect the downstream files?

The system uses the comparison and the established direct-child scope to retrieve relevant passages and produce cited candidates.

**These are potential impacts for human review, not confirmed business conclusions.** Missing documents and evidence gaps must remain explicit.

---

## 3. Document Library

The **Document Library** is a shared local collection of retrieved documents.

I separated it from individual conversations so exact versions can be reused across chats without repeatedly downloading the same content.

### Search, Preview, and Download

I can search by **document number, name, or version**.

**Preview** shows extracted paragraphs and tables, with text-search highlighting. It does not reproduce the full Word layout.

For complete formatting, **Download** provides the locally saved original file.

### Ask, Compare, and Delete

- **Ask** prepares a question for the selected file and version. I can edit it before sending.
- **Compare** lets me choose two saved versions of the same document.
- **Delete** removes a local library version only. It does not delete the Windchill original or erase evidence in previous conversations.

### Version Reuse and Evidence

SQLite stores the catalog and source metadata. The original Word files remain on the local filesystem.

### Preparing for Future Storage

I also designed the library with a possible future move to **PostgreSQL** in mind.

Documents, versions, and source metadata are managed as persistent records, independently of individual conversations. This gives the local Demo a data-management approach similar to what I would need with a centralized database.

My intention is to **preserve the same logic while changing the storage implementation**, making a future upgrade more straightforward.

PostgreSQL is not used in the current Demo, and migration would still require implementation and validation. The storage location for original files would be a separate decision; they would not necessarily be stored inside PostgreSQL.

**A saved version is not necessarily the latest online version.** If I need current information, the system must check Windchill again.


---

## 4. How It Works

The chatbot currently uses **GPT-6 Luna** for intent understanding and answer generation.

The model first proposes an allowed tool workflow. **It selects an operation, not another model.** Python validates the parameters and executes the operation.

```text
User question
      |
GPT-6 Luna proposes an allowed tool plan
      |
Python validates operation, document, version, and scope
      |
      +-- General conversation: no Windchill read
      |
      +-- Document workflow
              |
              +-- Saved version -> Document Library
              |
              +-- Live read -> Signed-in page bridge
                                  |
                                  +-- WRS metadata and files
                                  +-- Document Tree page adapter
              |
              Text retrieval or deterministic version diff
              |
              Model explanation + citation checks
              |
              Answer and saved evidence snapshot
```


---

## 5. Current Challenges

### Authentication

The first challenge was **how to let the chatbot access Windchill as an authorized user**.

Being signed in to Windchill in my browser does not automatically give my Python application the same access. When the application tried to call WRS directly, it was redirected to the company sign-in page instead of receiving API data.

For this Demo, I use a **browser bridge**: the already signed-in Windchill page makes the read-only API requests and passes the results back to the chatbot.

This lets me demonstrate document retrieval and Q&A, but it depends on keeping that page connected. It is not yet a standalone integration.

I would like guidance on **the company-supported way for an application to authenticate to WRS**.

### Relationship APIs

The second challenge is relationship.

In Windchill, the Document Tree showed seven direct children for ST1126-2. I want the chatbot to retrieve that same list through an API, rather than depend on reading the page.

I tried two relationship APIs, `DocUsageLinks` and `GetDocStructure`. Both worked, but did not return those seven child documents.

For now, the Demo reads the direct-child list from the signed-in Windchill page, then uses WRS to retrieve the selected documents.

I would like guidance on **which supported API can find the documents that use ST1126-2**, with the same relationship and version-selection rules as the page. That would let me replace the page-based step with an API-based workflow.

### Model Rate and Quota Limits

I have encountered **HTTP 429** responses related to model rate or quota limits. These can interrupt question routing or answer generation; they do not necessarily indicate a Windchill API failure.

I have applied for **GenAI Tier 2 access**, and I think it's gonna be solved


---

## 6. Current Limitations

**Limited validation scope.** Testing is centered on ST1126-2 and related documents. I have not yet established how well the workflow generalizes to other document types and relationships.

**Retrieval and interpretation quality.** Lexical matching may miss relevant passages with different wording. A retrieved match does not prove impact, and no match does not prove the absence of impact.

**Production authentication, multi-user access control.**

---
