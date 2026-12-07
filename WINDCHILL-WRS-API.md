# Windchill WRS API Integration Reference

Research date: 2026-10-30

Applicable projects: WindChill Chatbot / Windchill Impact Copilot.

> **2026-11-09 implementation update:** The Demo's default environment has switched to `windchilldev`; relationships now use the Structure `ancestors` / `descendants` APIs instead of reading the Document Tree page. DocMgmt v5 resolves numbers, versions, and states from the exact OR IDs returned by the structure API. Any visible document can serve as the query root, and follow-up questions can continue to the next level. Requests retain browser-session authentication; OAuth is not yet working. The nine uploaded files are not a download allowlist: other documents with authorized Word primary content can also be retrieved. See [Demo usage instructions](./demo/README.md#development-server-chat-and-api-relations) for server-origin isolation and query boundaries. The v7 and page-tree descriptions below are historical validation records.

> **2026-11-06 read-only validation addendum:** For the actual VR of ST1126-2 AD.9, both DocMgmt v5 `DocUsageLinks/DocUses` and REST Structure `descendants` returned ST1126 U.7. REST Structure **`ancestors`** returned seven objects; WRS lookups by their exact IDs produced numbers and versions matching all seven earlier Document Tree / Latest records. This is a sample validation of the reverse-discovery entry point; it had not yet been integrated into the Demo, the current UI was not rechecked, and backend OAuth was not thereby established. For requests, object identities, states, and environmental limitations, see [meeting notes, Section 8](./api_meeting/MEETING-NOTES.md#8-subsequent-read-only-tests-on-2026-11-06-reverse-structure-entry-point). Earlier statements below that the reverse entry point remained to be confirmed are retained as historical records.

> **OAuth target confirmed:** The mentor specified `https://windchilldev.seagate.com/Windchill/` as the environment for backend OAuth integration; the application uses the registered `http://localhost:8501/callback`. Do not assume that other Windchill environments have the same OAuth configuration. The exact-version matches for the seven items above came from `windchill13` and cannot be treated as validation of `windchilldev`; objects, iterations, states, and content must be checked separately in each environment. See [meeting notes, Section 3](./api_meeting/MEETING-NOTES.md#3-oauth-login-and-application-integration) for configuration details.

> This document records WRS interface definitions reviewed in the current internal environment and integration recommendations for document-change impact analysis. It is not a complete manual for every WRS interface.
>
> The initial investigation read authenticated documentation, generated API definitions, and DocMgmt metadata. Three sample downloads returned HTTP 500 in the morning; after a user upload, AC.4 returned HTTP 200 with complete DOCX bytes. These results concern different iterations and are not interchangeable. The early standalone Edge-login and manual-file-package prototypes have been retired; they do not establish enterprise server-side authentication for the backend.
>
> The original local-file launch mode remains. Current WRS chat retrieves data through a read-only bridge on an authenticated page; standalone Edge login and manual import are no longer offered. Direct backend authentication still awaits administrator confirmation.

## 1. Conclusions and Integration Scope

WRS is Windchill REST Services: it provides Windchill REST/OData interfaces, not a large-language-model API.

Responsibilities in this project:

- **Windchill / WRS:** Supply object identities, versions, states, system relationships, and access to file content.
- **Existing analysis program:** Extract document text, compare parent-document versions deterministically, and retrieve relevant downstream clauses.
- **Company-approved model service:** Explain changes and potential impacts from authorized evidence.
- **Business users:** Verify relationship semantics, applicability, and whether controlled documents require formal changes.

The recommended first phase covers only one known case: revisions AC and AD of parent document `ST1126-2` and the seven currently confirmed downstream documents. The goal is to validate the actual data-retrieval path, not immediately build a complete Windchill mirror or automatically edit controlled files.

For the current local implementation, see [Demo usage instructions](./demo/README.md), [Architecture and Implementation](./demo/ARCHITECTURE.md), and [scenario configuration](./demo/scenario.json).

## 2. Environment and Evidence Levels

### 2.1 Known entry points

| Item | Address or identifier |
|---|---|
| WRS documentation catalog | <https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/doc.html> |
| Domain reviewed | `PTC.DocMgmt`, API Version `7` |
| Service root for that version | `https://windchill13.seagate.com/Windchill/servlet/odata/v7/DocMgmt` |
| Metadata for that version | <https://windchill13.seagate.com/Windchill/servlet/odata/v7/DocMgmt/$metadata> |
| Observed web authentication entry point | Corporate Microsoft SSO login |

`v7` is the **DocMgmt domain API version** reviewed here, not the Windchill product version. Versions of other domains must be confirmed separately; do not configure every domain as `v7` by assumption. Confirm supported and recommended versions with an administrator before development.

### 2.2 What “confirmed” means here

| Evidence level | Work completed | What cannot be inferred |
|---|---|---|
| Domain documentation reviewed | Read the relevant module documentation | Every endpoint was tested, or business access was granted for every module |
| API definition confirmed | Read the DocMgmt v7 API definition generated by this environment | Example requests can necessarily be authenticated from a script |
| Metadata confirmed | Read DocMgmt v7 `$metadata` in an authenticated browser | Target business documents necessarily exist, are visible, or have complete relationships |
| Sample objects and primary-content records verified | Queried AC.3 and AD.8 of `ST1126-2` and V.3 of `10404100`, and read their primary-content information | Document bytes were obtained, or system relationships were checked |
| Historical sample downloads failed | Three specified versions returned HTTP 500 in the morning; see Section 13 | All Windchill files are undownloadable, or the specific root cause in server configuration is known |
| AC.4 file bytes verified | After a user upload, the specified AC.4 returned HTTP 200 and 1413652 bytes, with a matching size and DOCX header | AC.3 and AD.8 have recovered, or all historical iterations contain content |
| Sample relationships verified | In an authenticated browser, tested structural links for seven test documents whose endpoint numbers included ST1126-2; also checked both custom-reference directions; see Section 17 | Automatic discovery of all downstream documents from the parent, download of all document text, or backend authentication has been achieved |

## 3. Modules Relevant to This Project

| Module | Capabilities reviewed | Intended use here | Current validation |
|---|---|---|---|
| Document Management | Document objects, versions, content, and document structures | Main data entry point for the current phase | Sample metadata, AC.4 bytes, and structural links for seven test documents verified; reverse structural discovery still awaited implementation |
| Configurable Links | Read-only queries and navigation of custom object relationships | Check company-specific document references | Both directions and link endpoints tested; this environment uses v1 of the domain, which does not cover every test document's structural relationships |
| Product Management | Parts, BOMs, usages, units, and associated documents | Later expansion: “part/BOM → document → content analysis” | Domain documentation reviewed; business data not tested |
| Change Management | Change objects and navigation to affected and resulting objects | Later expansion: “change notice → object → document analysis” | Domain documentation reviewed; business data not tested |

Product Management documentation describes part/document navigation such as `DescribedBy` and `References`. Change Management documentation describes navigation such as `AffectedObjects`, `AffectedByObjects`, and `ResultingObjects`. These are not validated end-to-end call chains; requests and actual responses must be added for the selected domain versions later.

## 4. Core DocMgmt v7 Endpoints

The following paths are relative to the DocMgmt v7 service root in Section 2. `{DOCUMENT_ID}` is a placeholder for an actual returned document object ID, not a document number or filename; replace it before making a request.

| Method | Relative path | Purpose and evidence |
|---|---|---|
| GET | `/Documents` | Query the document collection; API definition confirmed |
| GET | `/Documents('{DOCUMENT_ID}')` | Query a specific document-version object; API definition confirmed |
| GET | `/Documents('{DOCUMENT_ID}')/Revisions` | Query the revision-related collection; API definition and metadata confirmed |
| GET | `/Documents('{DOCUMENT_ID}')/Versions` | Query the version-related collection; API definition and metadata confirmed |
| GET | `/Documents('{DOCUMENT_ID}')/PrimaryContent` | Query primary-content information; API definition and metadata confirmed |
| GET | `/Documents('{DOCUMENT_ID}')/Attachments` | Query attachment information; API definition and metadata confirmed |
| GET | `/Documents('{DOCUMENT_ID}')/ReferencesSeaDocumentReferenceLink` | Query custom-reference links in this direction; API definition and metadata confirmed |
| GET | `/Documents('{DOCUMENT_ID}')/ReferencedBySeaDocumentReferenceLink` | Query custom-reference links in the opposite direction; API definition and metadata confirmed |
| POST | `/Documents('{DOCUMENT_ID}')/PTC.DocMgmt.GetDocStructure` | Action to query document structure; API definition confirmed |

The metadata also confirms the `DocUsageLinks` navigation of type `Collection(PTC.DocMgmt.DocumentUsageLink)`. This establishes a standard document-structure entry point in the model, but its precise invocation, expansion, and use in the target case had yet to be validated.

### 4.1 Query parameters and pagination

The API definition for `GET /Documents` lists:

```text
$select
$filter
$top
$skip
$count
$orderby
$expand
```

Guidelines:

- Query document numbers exactly and select only needed fields; do not retrieve the entire document collection as a first step.
- Handle service pagination; if `@odata.nextLink` is present, continue using the service-provided link rather than treating the first page as complete.
- Do not interpret `$top` as a guarantee of “all results,” or an empty collection as immediate proof that the business document does not exist.
- Use the HTTP library's URL-encoding facilities for queries; do not concatenate user input directly into OData expressions. Characters such as single quotes in strings must follow OData rules.
- A future client should cap page counts, timeouts, and traversal scope; report “results not fully retrieved” explicitly upon hitting a limit rather than silently truncating them.

### 4.2 Special considerations for `GetDocStructure`

This endpoint uses **POST**, but the documentation describes it as reading document structure. Business-level read-only behavior cannot simply mean “GET only”; a future client should maintain an explicit allowlist based on endpoint semantics.

The generated definition reviewed here lists:

- Path parameter: `DocumentId`.
- Query parameters: `$select`, `$expand`.
- Required header: `CSRF_NONCE`.
- Successful response type: `PTC.DocMgmt.DocStructure`.

The definition does not list a `requestBody`. Do not invent a structure-query payload; determine depth, expansion, and version-resolution rules from full documentation and actual validation.

On 2026-11-03, the nonce endpoint was confirmed from Common Domain v5 metadata and this read-only action was executed successfully; see Section 17.6. The earlier record of the definition does not imply that it had been executed at that earlier point.

## 5. Important Confirmed Data Fields

### 5.1 Document identity and version

The `PTC.DocMgmt.Document` definition in this environment includes:

| Field | Confirmed type or property | Usage caveat |
|---|---|---|
| `ID` | Read-only string | Identifies the returned document object; use its actual ID in subsequent calls |
| `Number` | String | Business document number; not a substitute for a specific version's object ID |
| `Name`, `Title` | Strings | Display information; also subject to access permissions |
| `MasterID` | Read-only string | Helps associate a stable object identity; verify exact semantics against instances |
| `Revision` | Read-only string | Do not infer it from filenames or split it independently |
| `Version`, `VersionID` | Read-only strings | Preserve the service's original values; verify how revision / iteration is represented |
| `Latest` | Read-only Boolean | Multiple different revisions had `true` in sample queries; it cannot select the globally latest, latest released, or currently applicable version by itself |
| `SeaLatestReleased` | String | A custom field in this instance, not a Boolean; meaning and values require confirmation |
| `State` | Enum-type reference | Sample responses contained an object with `Value` and `Display`, not a simple string |
| `LastModified` | Date-time | Record provenance time, but do not determine the applicable version from this field alone |
| `SeaSecurity_Classification`, `SeaTypeAccessRestriction` | Custom fields present in the definition | Not a complete effective-authorization decision; do not grant access on this basis |

Both `Revisions` and `Versions` return document collections in the metadata. Their actual coverage of historical revisions, iterations, and working copies still requires validation; endpoint names alone do not guarantee “all historical files.”

### 5.2 Primary content and file downloads

The declared return type of `PrimaryContent` is `PTC.ContentItem`. The definition also includes `PTC.ApplicationData` with:

```text
FileName
MimeType
FileSize
Content
```

`Content` references `PTC.Hyperlink`, which has `URL` and `Label` fields.

The expected integration sequence is therefore:

1. Read `PrimaryContent` for the selected exact version.
2. Check the actual `@odata.type` and fields to confirm that it is file content and whether casting or another query method is needed.
3. Obtain the content URL from the actual response rather than constructing a download address.
4. Retrieve the file under approved download-origin and authentication rules, checking the response type so an SSO login HTML page is not saved as Word/PDF.
5. Confirm that the file belongs to the selected version before passing it to the existing text-extraction flow.

All three initial sample `PrimaryContent` responses were actually `#PTC.ApplicationData` and included filenames, sizes, and `Content.URL`. Requests to those URLs returned HTTP 500 and `Cannot complete action. Content file not found`; no valid file was obtained then. Readable metadata does not guarantee available content bytes. Other objects may lack primary content, have incompatible types, or be subject to content-access restrictions.

**Primary content, attachments, and representations are not automatically child documents.** They may belong to the same controlled object and must not simply be added to the downstream-document list.

## 6. Key Investigation: What Kind of Link Defines the Parent–Child Relationship?

### 6.1 Standard document structure

Document Management documentation describes:

- `DocumentUsageLink`: Used to expand a document structure.
- `DocStructure`: Represents parent and child documents and path information.
- `DocumentUse`: Represents a usage link between parent and child documents.
- `DocUsedBy`, `DocUses`: Structural navigation directions listed in the documentation.

The current DocMgmt v7 metadata also confirms `Document.DocUsageLinks`. Whether the target business case uses standard document structure had not yet been confirmed at this stage.

### 6.2 Custom reference relationships in this environment

The API definition in this environment actually contains:

```text
PTC.ConfigurableLinks.SeaDocumentReferenceLink
Document.ReferencesSeaDocumentReferenceLink
Document.ReferencedBySeaDocumentReferenceLink
```

These are exposed types and navigation names in this environment, not guesses based solely on generic PTC capabilities.

Configurable Links documentation states:

- Read-only querying and navigation of custom relationships are supported.
- Relationships connect RoleA and RoleB; exact navigation depends on type configuration.
- The domain defines entity types only, without an independent entity set; do not assume a directly enumerable `/ConfigurableLinks/Links` endpoint exists.

Use a known related parent–child pair to verify:

1. The tab and business name of the relationship in the Windchill UI.
2. Whether it is a standard structure or a custom link such as `SeaDocumentReferenceLink`.
3. Which navigation goes from upper to lower level and which returns upper-level referrers.
4. Whether link endpoints bind to a particular version, revision, or master.
5. Whether the version-resolution rule is “latest,” “latest released,” or another configuration.
6. Whether known downstream documents missing from API results reflect unmaintained links, lack of visibility, or the wrong relationship type or direction.

Do not equate “references,” “referenced by,” and the business concept “parent requirement → downstream implementation.” System relationships define candidate scope; textual evidence determines actual impact. Content similarity cannot replace authoritative relationships.
## 7. Illustrative Requests: For Future Validation Only

The following HTTP requests are relative to the service root and **do not mean the whole call chain has been validated**. The initial probe only queried numbers and primary-content information; later file-download and relationship checks appear in Sections 14 and 17. Replace IDs in braces; authentication information is deliberately omitted. Collection queries do not assume a single version in the response.

### 7.1 Query by number

```http
GET /Documents?$filter=Number%20eq%20%27ST1126-2%27&$select=ID,Number,Name,Revision,Version,State,MasterID&$top=20
Accept: application/json
```

First check the returned number, type, version, and container context. If multiple objects or versions are returned, select explicitly rather than taking the first one.

### 7.2 Query version-related collections

```http
GET /Documents('{DOCUMENT_ID}')/Revisions
Accept: application/json
```

```http
GET /Documents('{DOCUMENT_ID}')/Versions
Accept: application/json
```

The goal is to locate AC and AD and their respective iterations accurately, recording their states and object IDs rather than treating “last modified” as “latest released.”

### 7.3 Query primary content

```http
GET /Documents('{EXACT_VERSION_DOCUMENT_ID}')/PrimaryContent
Accept: application/json
```

This reads content information; the response itself is not necessarily file bytes.

### 7.4 Check both custom-relationship directions

```http
GET /Documents('{DOCUMENT_ID}')/ReferencesSeaDocumentReferenceLink
Accept: application/json
```

```http
GET /Documents('{DOCUMENT_ID}')/ReferencedBySeaDocumentReferenceLink
Accept: application/json
```

Inspect actual link responses and related type definitions before deciding how to expand target objects. This document does not offer an unverified nested `$expand` expression or assume collection members are directly downloadable child documents.

## 8. Authentication, Authorization, and Error Handling

### 8.1 Authentication boundaries

- A successful corporate browser SSO login does not mean a Python client can authenticate.
- Ask an administrator to confirm approved script/application authentication, propagation of user identity, session or credential lifetime, and CSRF nonce requirements.
- Do not copy browser cookies as a long-term solution or ask users to send passwords, verification codes, or tokens in chat.
- Windchill credentials and the existing GenAI token serve different purposes; do not assume they are interchangeable.
- Keep credentials on the backend, not in the frontend, model, Git repository, or ordinary logs.
- Retain HTTPS and TLS certificate verification; resolve enterprise-certificate issues using approved trust configuration rather than disabling verification.
- Download redirects and destination hosts must follow administrator-approved rules; do not blindly forward authentication headers to other domains. Treat temporary signed download URLs as sensitive too.

### 8.2 Data-access boundaries

- Object queries, relationship traversal, file downloads, and displayed citations must respect the current user's effective read permissions.
- Data retrieved with a privileged service account is not necessarily viewable by every Chatbot user.
- Security-classification fields are not complete authorization results; access to a parent does not automatically grant access to every child.
- Do not indirectly disclose names, numbers, counts, or text of invisible objects via logs, caches, or conversation history.
- Local caches and analysis snapshots must account for permission revocation and expiration; offline caches do not inherently provide real-time authorization.

### 8.3 Cases the client must handle explicitly

| Case | Required behavior |
|---|---|
| Authentication failure, expired session, or SSO redirect | Report an authentication problem; inspect redirects and content type rather than accepting `200 + HTML` as successful JSON |
| `403` or other access denial | Report insufficient permission, not “no related documents” |
| `404` or empty collection | Check ID, version, query scope, and visibility before inferring that a business object does not exist |
| `429`, server failure, or timeout | Limit calls; bound retries of reads explicitly, and do not blindly retry business write operations |
| Incomplete pagination or structural traversal | Mark coverage as incomplete; do not claim “all downstream documents checked” |
| Missing primary content, type mismatch, or download error | Stop text analysis for that file and report the gap; do not return an empty file or analysis that looks successful |
| Metadata, field, or relationship definition changes | Raise an explicit error or require adaptation; do not conceal contract changes behind silent defaults |

## 9. Integration Recommendations for the Existing Demo

These are recommendations for a later experimental branch, not changes implemented in the initial investigation.

```text
Enter document number and explicit comparison scope
    ↓
Authenticate and query object identity, exact versions, and states
    ↓
Read business-confirmed structural/reference relationships
    ↓
Determine each downstream document's exact version and read permissions
    ↓
Download old and new parent versions and authorized downstream files
    ↓
Reuse existing text extraction, parent-document diff, downstream retrieval, and model analysis
    ↓
Produce analysis with object identities, versions, relationship provenance, and text citations
```

Implementation constraints:

- Validate read-only retrieval independently before integrating with the existing flow; do not rewrite the analysis core at the outset.
- Preserve the existing local-file method as an explicit selectable mode; do not silently fall back to old local files on an API failure and present them as live results.
- Do not automatically download the entire repository, traverse unbounded levels recursively, or launch bulk model or embedding requests automatically.
- Check relationships and versions against the known case first; do not fill system gaps with AI-inferred relationships.
- Save bounded file or relationship snapshots only when needed for reproducibility, offline processing, or avoiding repeated calls; a complete relationship database is not a prerequisite.
- Use de-identified/synthetic fixtures and mocked transport in automated tests; run real-environment requests only as separately authorized, explicit checks.
- The first release must not create, edit, or delete objects; check files out/in; change lifecycle states; or initiate or approve change processes.

### 9.1 Provenance to retain for each analysis

In authorized local analysis records, retain:

- Environment, domain and API version, and retrieval time.
- Document number, object ID, master identity, original revision / iteration values, and lifecycle state.
- Exact object IDs of the parent document before and after the change.
- Each downstream document's exact version and version-selection rule.
- Relationship type, link ID, direction, endpoint identities, and structural path or traversal scope.
- Filename, content type, content identifier, and file digest; do not save credentials or temporary signed download URLs.
- Missing objects, failed requests, and unfinished pagination/traversal scope.

These records provide traceability for the analysis; they do not form a second authoritative set of Windchill relationships.

## 10. First-Phase Validation Checklist

| Stage | Check | Pass criteria |
|---|---|---|
| Authentication | Access the selected domain from the backend through an approved method | Distinguish valid authentication, expired sessions, and access denial; do not rely on a hardcoded browser cookie |
| Object query | Find `ST1126-2` | Number, object type, identity, and context match the Windchill UI |
| Version identification | Find AC and AD | Object IDs, revision / iteration, and states of both versions can be checked unambiguously |
| File retrieval | Get primary files for both parent versions | Retrieve valid files for the respective versions, not a login page or the same latest file twice |
| Relationship check | Compare against the seven existing downstream documents individually | Evidence supports each document's relationship type, direction, and version resolution; gaps have explicit reasons or follow-up items |
| Scope control | Check pagination, depth, duplicates, and cycles | Traversal is bounded, completion can be reported, and partial results are not treated as a complete relationship set |
| Downstream files | Retrieve files of identified versions with read authorization | Associate every file with its exact object and version; failed items do not enter the success list |
| Analysis reuse | Run the existing flow on same-version files obtained by API | Extraction and deterministic diff of identical files remain verifiable; model wording need not match verbatim |
| Permissions and failures | Simulate or test authorized denial, timeout, missing content, etc. | Do not leak invisible information or silently downgrade results to “no impact” |

If system links do not cover the current seven downstream documents, record actual coverage and gaps; do not fabricate links or claim validation succeeded. The manually confirmed set is a comparison sample, not proof of the complete system downstream set.

## 11. Questions for Colleagues or Administrators

1. **Authentication:** Which approved authentication method should the Python/backend application use? How should end-user identity and permissions be represented? Confirm the specific method with a Windchill administrator.
2. **Domain versions:** Which DocMgmt version should development pin? Which versions should Product Management and Change Management use later?
3. **Relationships:** What is the UI name of the relationship for known parent and child documents? Is it standard structure or `SeaDocumentReferenceLink`? How are RoleA/RoleB and navigation directions defined?
4. **Versions:** AC.3 returned `Released (Prod Rel)` and AD.8 returned `Released (Inactive)`; which iterations should the business use, and how should AD's inactive state be interpreted? What identity do links target? What is the authoritative “latest released” resolution rule?
5. **Custom field:** What are the business meaning, actual values, and scope of `SeaLatestReleased`?
6. **Content:** All three initial samples reported missing content files. Ask an administrator to check this environment's vault content, mounts, migration/synchronization, and download routes. Were historical versions migrated? Can other files be downloaded manually in the same environment? Does the download URL require additional authentication, a specific network, or access to a file server?
7. **Operational limits:** What are the pagination maximum, rate limits, allowed batch scope, structure-traversal limits, and service support window?
8. **Data policy:** Which files may be cached, for how long, and may they be sent to the currently company-approved model and embedding services?

Provide credentials through approved secure corporate channels, not in this document, screenshots, example responses, or Git commits.

## 12. References and Updating This Record

These original resources require the corporate network and appropriate login access:

- [WRS catalog](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/doc.html)
- [Document Management domain documentation](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/docmgmtdomain.html)
- [Document Management API Version 7](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/index.html?v=7&d=DocMgmt#/Service32Endpoints)
- [DocMgmt v7 metadata](https://windchill13.seagate.com/Windchill/servlet/odata/v7/DocMgmt/$metadata)
- [Configurable Links domain documentation](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/ConfigurableLinkdomain.html)
- [Product Management domain documentation](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/prodmgmtdomain.html)
- [Change Management domain documentation](https://windchill13.seagate.com/Windchill/netmarkets/html/wrs/catalog/changemgmtdomain.html)

Future validation should add dates, authentication-method names, sanitized request/response structures, permission scope, and confirmed relationship semantics, while keeping “definition confirmed,” “sample validation,” and “backend integration complete” distinct.

## 13. Minimal Read-Only Test Results, 2026-10-30

### 13.1 Method

- Used the existing browser SSO session to call DocMgmt v7 through in-page HTTP requests.
- Queried objects by document number, read `PrimaryContent` for exact version objects, then requested the content URLs returned by the API.
- Requested only two parent versions and one downstream comparison version from this case; did not enumerate the whole repository or invoke business write APIs.
- Did not use PostgreSQL, other databases, model services, or embedding services, and did not run the existing impact analysis.

### 13.2 Results

| Document | Version | State returned by API | Filename | Primary-content information HTTP | File size declared in metadata (bytes) | Actual file download HTTP |
|---|---|---|---|---|---|---|
| `ST1126-2` | `AC.3` | `Released (Prod Rel)` | `ST1126-2_AC.docx` | 200 | 1413652 | 500 |
| `ST1126-2` | `AD.8` | `Released (Inactive)` | `ST1126-2_AD.docx` | 200 | 1411904 | 500 |
| `10404100` | `V.3` | `Released (Prod Rel)` | `10404100_V.docx` | 200 | 157383 | 500 |

The sizes above come from metadata, not downloaded byte counts. No valid Word files were obtained, no file digests computed, and no comparison with existing local inputs performed.

All three content requests returned error pages in the redirected Windchill download chain. `Content-Type` was `text/html;charset=UTF-8`; the error was:

```text
Cannot complete action. Content file not found
```

The error HTML was not saved as `.docx`. A local test summary resides in Git-ignored `demo/state/wrs-probe/20261030-0954/result.json`; it contains no cookies, authentication headers, temporary download URLs, or signature parameters.

### 13.3 Conclusions supported so far

1. The authenticated session can query these business objects and primary-content records; this goes beyond merely reading API documentation.
2. File retrieval failed validation for the three initial samples; the failure occurred in the content-download chain.
3. The error is consistent with missing or unavailable vault content, but it does not establish whether the cause is unmigrated files, storage mounts, routing, or other server configuration; an administrator must investigate.
4. It does not establish that all documents are undownloadable, or that there are no downstream relationships, textual requirements, or change impacts.
5. AD.8 is inactive, unlike AC.3; later analysis must preserve that distinction and not treat AD outright as the currently effective requirement.
6. Independent backend authentication, semantics of historical collections, relationship navigation, and integration into the existing analysis remained unverified.

Next, ask colleagues to download the same versions manually in **the same `windchill13` environment** and give an administrator the test time, versions, object identities, and request IDs from the test summary. If manual downloads fail too, prioritize restoring content availability in the environment; if they succeed, investigate the API download chain against the approved download method. Introducing PostgreSQL will not solve this issue.
## 14. Subsequent AC.4 Validation and Retired Prototypes

After a manual user upload, `ST1126-2 / WINDCHILL CHANGE PROCESS / AC.4` was located precisely; its object ID differed from the earlier AC.3. The AC.4 file request returned HTTP 200; both declared and actual sizes were 1413652 bytes, the DOCX header was `504b0304`, and SHA-256 was `7a012bd5989d6f5d92310cc402eeb61029dfa175c044c6149675d119aede9651`. Retrieving complete bytes inside the browser does not establish that the original failed iteration was fixed, nor does it validate independent backend authentication.

An early standalone Edge `--wrs` login prototype was followed by a browser-export/manual-import prototype. On 2026-11-02, both modes were removed from the application entry point, UI, and dedicated code at the user's direction. This section retains only historical API research results, not runnable instructions.

## 15. Direct Backend Access Without a Browser Session

On 2026-10-30, following the direction “reuse the existing chat UI and request the API directly first,” two DocMgmt v7 queries for `ST1126-2` were tested using local .NET HttpClient. Neither used a VS Code browser or interactive Edge session; no cookies were exported and login redirects were not followed.

| Request method | Object-query HTTP | Response type | Redirect destination | File obtained? |
|---|---|---|---|---|
| Direct backend request, without browser session or credentials | 302 | `text/html` | Corporate Microsoft SAML login entry point | No; object query was not passed |
| Backend with current Windows default credentials, without browser cookies | 302 | `text/html` | Same corporate Microsoft SAML login entry point | No; object query was not passed |

Neither response offered a `WWW-Authenticate` authentication scheme. The result means **direct backend access was still blocked by interactive SSO login**; it is not another “content file not found” response for the AC.4 download, nor proof that the account lacks download permission. The successful AC.4 result in an authenticated browser remains valid, but it does not prove browser-independent backend authentication.

The subsequent product's main path should remain: chat question → backend resolves document and exact versions → authenticated WRS connector retrieves data → local snapshot → text retrieval / deterministic diff / impact analysis → cited answer. A separate connector workbench is not required for this business path.

Before continuing implementation, an administrator must confirm the approved programmatic authentication method, corresponding entry point, application or account authorization process, and whether end-user identity delegation is supported. Do not guess Basic/****** GenAI token, or use temporary signed download URLs or browser cookies as long-term authentication. PostgreSQL will not resolve this authentication blocker.

## 16. Retired Manual File-Package Experiment

An experiment downloaded a file package from an authenticated Windchill page and imported it into the local chat UI. It required manually running a script and importing files, contrary to the desired chat experience. The mode, UI, and dedicated code were removed on 2026-11-02. This remains only a historical account; the current implementation no longer accepts `.wrs.json` packages.

## 17. Continuous-Conversation Goal and Relationship Tests in the Test Environment

### 17.1 Confirmed first-release interaction

On 2026-10-30, the user explicitly requested that the original chat UI support these successive questions:

1. “Has ST1126-2 been updated recently?” — Query version metadata and show versions, modification times, and lifecycle states; do not interpret a re-upload or most recent edit as the latest effective revision.
2. “What changed between the new and old versions?” — Carry forward the number and explicit version pair from the preceding turn; fetch, cache, and compare files in the background and return textual evidence.
3. “What is the downstream impact?” — Carry forward the version pair and changes; read WRS system relationships and downstream text within the test scope; provide cited candidate impacts and items requiring verification.

The first turn should not require every file to have been downloaded. Follow-up questions should not require re-entering the number or manually preparing a file package. Clarify ambiguous versions in chat. List out-of-scope, inaccessible, or failed-download documents explicitly as unanalyzed; do not answer “no impact” on that basis. PostgreSQL is unnecessary for the first release.

This section records pre-integration findings; it does not demonstrate that Python obtained a browser session. Subsequently, a connector kept the session in the browser and returned only read results to enable chat retrieval; see Section 19 for its operational state and limitations.

### 17.2 Current parent-document versions

On the afternoon of 2026-10-30, a query for ST1126-2 examined the first five records ordered by `CreatedOn desc`. The first two were:

| Version | Object ID | LastModified (UTC+08:00) | State |
|---|---|---|---|
| AD.9 | `OR:wt.doc.WTDocument:1192633403` | 2026-10-30 13:50:05 | Released (Inactive) |
| AC.4 | `OR:wt.doc.WTDocument:1192616199` | 2026-10-30 10:51:06 | Released (Prod Rel) |

These are object versions and modification times returned by the service, not formal effective dates of new versions. AD.9 remained Inactive; its revision letter or modification time alone does not establish that it formally superseded AC.4.

### 17.3 Both kinds of system links actually exist

The Configurable Links metadata URL referenced by DocMgmt v7 metadata is:

```text
/Windchill/servlet/odata/v1/ConfigurableLinks/$metadata
```

A v7 request for that domain returned 404. In v1, `SeaDocumentReferenceLink` inherits `ConfigurableReferenceLink`; its navigation endpoints are `References` and `ReferencedBy`, not the guessed `RoleA` and `RoleB`.

Tests on ST1126-2 AD.9 found:

| Query direction | Observation |
|---|---|
| `ReferencesSeaDocumentReferenceLink` | 13 links and 13 referenced document numbers |
| `ReferencedBySeaDocumentReferenceLink` | All 18 pages read; `@odata.count=428` and 428 links actually received, involving 73 referrer numbers, including different historical versions of the same document |
| `DocUsageLinks` expanded with `DocUses` | One structural link, with endpoint number ST1126 |

**73 referrer numbers do not mean 73 verified business downstream documents, nor are they the uploaded test files.** Reference direction and business-impact direction must be distinguished; historical versions require deduplication and selection by explicit rules.

Pagination caveat: With `$top=100`, the test returned only 100 links total over four pages and ultimately no `nextLink`. Thus `$top` is a total-result cap, not a page size; absence of a next page alone does not establish that all relationships were read. Removing that cap yielded the 428 links above, and the total was checked.

### 17.4 Structural-link checks for seven test documents

Queries for `DocUsageLinks` expanded with `DocUses` on each known test document returned endpoint numbers containing ST1126-2 for all seven objects below:

| Test document | WRS object version checked | State | ST1126-2 also found in same-version custom references? |
|---|---|---|---|
| 10404100 | V.4 | Released (Prod Rel) | Yes |
| CC0302 | AE.4 | Released (Prod Rel) | No |
| D0000153955 | AH.3 | Released (Prod Rel) | Yes |
| FMITW015 | D.6 | Released (Prod Rel) | No |
| RPSGL001 | AC.3 | In Work (Prod Rel) | No |
| QPR00029 | M.9 | Released (Inactive) | Not checked forward from this version in this round |
| RQIDC001 | AV.4 | Released (Prod Rel) | Not checked forward from this version in this round |

The first five were queried by the numbers and revisions in the original test list. QPR00029 revision N and RQIDC001 revision AY did not appear in those number-plus-revision queries. Queries by number, taking the first result ordered by `CreatedOn desc`, instead yielded M.9 and AV.4; their structural links were then checked. The table therefore is not an approved “latest effective version” selection rule.

N and AY in local filenames cannot substitute for test-environment object versions. This round did not establish whether these objects' primary-content filenames, bytes, and text were the content the user expected to compare.

Read requests performed:

```http
GET /Documents('{DOCUMENT_ID}')/DocUsageLinks?$expand=DocUses
GET /Documents('{DOCUMENT_ID}')/ReferencesSeaDocumentReferenceLink?$expand=References,ReferencedBy
GET /Documents('{DOCUMENT_ID}')/ReferencedBySeaDocumentReferenceLink?$expand=References,ReferencedBy&$count=true
Accept: application/json
```

### 17.5 Unresolved automatic-discovery entry point

Retest on 2026-11-03: Requests on the existing Windchill page were initially redirected to SSO. After refreshing that same tab and having the user authenticate, the existing browser connector was reattached successfully; a query for ST1126-2 by number and the following relationship query both returned HTTP 200:

```http
GET /Documents('OR:wt.doc.WTDocument:1192633403')/DocUsageLinks?$expand=DocUses($select=ID,Number,Name,Version)&$count=true
```

The response had `@odata.count=1` and no `@odata.nextLink`. Its only link was `OR:wt.doc.WTDocumentUsageLink:1192633409`; expanded `DocUses` was ST1126 U.7 (`OR:wt.doc.WTDocument:1111803734`, WINDCHILL PRODUCT LIFECYCLE MANAGEMENT OVERVIEW). These were not the seven direct children in Document Tree / Latest; do not conflate this navigation's response direction with the UI tree's display direction. This query did not modify Windchill data or recheck the UI tree.

This round confirmed “seven known test numbers → corresponding structural links → ST1126-2,” not “given only ST1126-2 → automatically enumerate every business downstream document.”

An attempted reverse search using a `Documents` collection filter:

```text
DocUsageLinks/any(link:link/DocUses/Number eq 'ST1126-2')
```

Actually returned HTTP 400, code `EMPTY_TRAVERSAL_ERROR`, message `No traversal provided for the navigation property DocUsageLinks.` Do not describe this request as a working automatic downstream-discovery method, or substitute “empty result” for the error.

Subsequent integration must validate a supported reverse-reading method for structural relationships; custom-reference navigation alone misses some test documents above. If the first release checks structure only against known test numbers, it must say “relationship checks within the test scope,” not claim to have discovered all downstream documents automatically. This boundary is documented without defaulting to manually maintained relationships or a scan of the entire Windchill document repository.

### 17.6 Read-only `GetDocStructure` action test

On 2026-11-03, after the user reauthenticated via SSO and the browser bridge was reattached, DocMgmt v7 metadata and generated OpenAPI definitions were read in the current environment. The metadata marks `GetDocStructure` as `PTC.ReadOnly`; the action has only the bound `Document` parameter, and OpenAPI declares no request body.

Common Domain v5 metadata confirms that `GetCSRFToken()` returns `NonceKey` and `NonceValue`. The requests below ran in the same authenticated browser session; the nonce was used only in call memory, and its value was not recorded:

```http
GET /Windchill/servlet/odata/v5/PTC/GetCSRFToken()

POST /Windchill/servlet/odata/v7/DocMgmt/Documents('OR:wt.doc.WTDocument:1192633403')/PTC.DocMgmt.GetDocStructure?$expand=Document($select=ID,Number,Name,Version),Structure($expand=Document($select=ID,Number,Name,Version))
Accept: application/json
CSRF_NONCE: <NonceValue returned for this session>
```

The POST sent no request body and returned HTTP 200:

| Level | Number | Version | Object ID | HasChildren |
|---|---|---|---|---|
| Root | ST1126-2 | AD.9 | `OR:wt.doc.WTDocument:1192633403` | true |
| First level of Structure | ST1126 | U.7 | `OR:wt.doc.WTDocument:1111803734` | false |

The sole first-level node had `DocumentUseID` `OR:wt.doc.WTDocumentUsageLink:1192633409` and `TreeId` `/ST1126-1192633409`. The root had `HasUnresolvedObjectsByAccessRights=false`; the corresponding child field was null and must not be described as false. There was no next-page link.

The action's first level in this case pointed to the same document as `DocUsageLinks/DocUses`, not the seven direct children in the earlier Document Tree / Latest. Thus the structure-read API was validated, but its default direction cannot replace the page's where-used view. Only the first level was expanded; this does not validate arbitrary depth, other version configurations, or reverse discovery of the seven children. No Windchill data was changed.
## 18. User-Confirmed Major-Revision Rules and Document Tree Check

At 15:30 on 2026-10-30, the user clarified the following business rules. This section records acceptance criteria and the initial UI check; see Section 19 for later implementation and tests.

### 18.1 Compare only the two latest major revisions

- Letter-based revisions are major versions; numeric iterations are minor versions. For ST1126-2, “has it been updated?” concerns AC → AD; AC.3 → AC.4 and AD.8 → AD.9 are not separately counted as new major revisions.
- From visible version records with the same document identity, select the latest two **distinct major revisions**. If AE appears later, compare AD → AE rather than hardcoding AC → AD.
- Retrieve the file from the latest visible iteration of each selected major revision, retaining exact object IDs, complete versions, and states. Candidate file versions here are AC.4 → AD.9; the business comparison heading may say AC → AD.
- Group by the API's `Revision`; do not take the two most recently modified records or simply the two highest iteration numbers. Handle letter sequences such as Z → AA correctly and compare iterations numerically within a revision, so AD.10 follows AD.9.
- Display state as provenance; do not automatically apply “latest released” or “currently effective” filters. AD's Inactive state does not preclude the requested AC → AD content comparison, but the answer must not claim AD has formally taken effect.
- An initial query may state “major revision AD was found; its preceding major revision is AC,” not “AD was newly released today” on the strength of one query. Re-uploading the same major revision may change the iteration used for retrieval but does not create a new major revision.
- If only one major revision is visible, explicitly report the missing baseline for a major-revision comparison; do not fall back to comparing two iterations of that revision. Flag incomplete records, ambiguous identity, or unavailable files rather than silently substituting versions.

### 18.2 Identify downstream documents through Document Tree, not ordinary references

The **Document Tree** tab was opened on the real ST1126-2 AD.9 information page. **Structure**, **Document Tree**, and **Related Objects** all exist there; their scopes must not be treated as identical merely because all concern relationships.

The initially expanded **Latest** view of Document Tree showed **8 objects**: root ST1126-2 and these seven downstream nodes:

```text
ST1126-2
  10404100     V.4
  CC0302       AE.4
  D0000153955  AH.3
  FMITW015    D.6
  QPR00029    M.9
  RPSGL001    AC.3
  RQIDC001    AV.4
```

These matched the test numbers and versions obtained by checking WRS structural links one document at a time in Section 17. The tab also has **Has Complying Documents** and **Complies with Documents** areas; Has Complying Documents displayed 31 records, including historical versions, which cannot simply be used as the Latest tree's seven nodes.

Observed components loaded by the browser included:

```text
/Windchill/ptc1/comp/enterpriseUI.whereUsed.view.multi
/Windchill/ptc1/object/SeaUsageLinkRoleATable
/Windchill/ptc1/object/SeaUsageLinkRoleBTable
/Windchill/ptc1/ds
```

These are observations of the page's internal data-loading components, **not confirmed supported WRS interface contracts**. They narrow the investigation to the Document Tree where-used view and its version filtering; they do not establish that the default `GetDocStructure` direction will return these seven downstream documents.

Future automatic retrieval must check each number, version, direction, and tree path against this Latest view. This round checked only the initially expanded test nodes, not the entire tree recursively; it did not validate file downloads or execution of the three-turn chat either. The 428 reference links, historical Has Complying Documents records, and current Document Tree nodes must be handled separately.

## 19. Authenticated-Page Connector and Chat PoC

Subsequent test on 2026-10-30: The original chat UI was started with `python .\demo\app.py --wrs-chat --port 8767`, without launching a new Edge. Using existing browser tools in the development assistant, a temporary connector from the repository was attached to an already authenticated Windchill application page. Users could then ask successive questions without downloading/importing files each time.

### 19.1 Validated retrieval path

- Metadata queries selected AC → AD, corresponding to AC.4 → AD.9; states were Released (Prod Rel) and Released (Inactive), respectively, without claiming formal effectiveness.
- Both parent files were downloaded through WRS primary-content URLs and checked for size, format, and SHA-256; their bytes exactly matched the original local AC and AD samples.
- The authenticated page read the initially visible direct children under **Document Tree / Latest** and checked all 8 rows (root + 7 children) and their versions; the seven children listed in Section 18 were then downloaded through WRS. The 428 reference links were not substituted for the tree.
- Source files, object versions, states, hashes, and query times were stored in a local ignored directory. Comparison and impact analysis reused the fixed parent files; historical citations retained their own snapshots. Sources testing found 9 files.

This was “WRS download + authenticated UI-tree adapter,” not discovery of a supported reverse Document Tree WRS endpoint, nor a recursive audit of all downstream documents.

### 19.2 Login and connection boundaries

The login session remains in the browser. Python publishes bounded read-only tasks through a queue listening only on loopback; the page requests Windchill with its own authenticated session and returns the results. Browser-bridge endpoints check the configured exact Windchill Origin and an in-memory capability; they do not use wildcard CORS, copy cookies/passwords, or disable browser security restrictions. Normal chat and sources endpoints do not expose cross-origin access to the Windchill page.

**The connector is currently attached by development tools; it is not a browser extension or auto-discovery service.** Users must keep the connected page open; closing or refreshing it, or restarting Python, requires reattachment. Merely running the launch command cannot automatically borrow the login session of an arbitrary Edge/VS Code page. Persistent deployment, multi-user permission isolation, and local-cache governance after permission revocation remain unfinished.

### 19.3 Classification and answer validation

Use the `verified_st1126_ac_ad` classification configuration only when the number is ST1126-2, revisions are AC/AD, and the respective byte hashes are:

```text
AC  7a012bd5989d6f5d92310cc402eeb61029dfa175c044c6149675d119aede9651
AD  1a4a426e372a0fda08ce7c74d16ff433593bd3b71e6c1485d1e6bd18a6e68c7a
```

This configuration reuses the original classification/retrieval rules, rather than pre-filling conclusions: 24 differences comprise 8 approval/history, 7 editorial, 1 reference, 5 requirements, 2 terminology, and 1 unclassified. Approval and unclassified changes remain available for review; business impacts are not inferred from them automatically. Dynamic children do not use the original fixed-filename sample hints; missing source text for D2000034047 and D2000034046 remains an evidence limitation. Other bytes or future major revisions use generic text candidates, not positional rules for this sample pair.

After corrections, the real model `azure/gpt-4.1-mini` successfully generated a complete comparison and impact candidates for the seven documents, passing change-coverage and source checks. The comparison retained 24 differences grouped into six main themes. Clicking a citation opened the original AD.9 text with the exact object ID and matching hash. These results validated the earlier fixed workflow, not subsequent conversational routing. Model configuration was later switched to `azure/gpt-6-luna`.

**Structural checks do not make every model interpretation correct.** The generated comparison still grouped the factory DA/CRB exception with duration exceptions and over-inferred allowable time limits from a missing work instruction. This remains a semantic-quality limitation: the system should currently assist review with source text, not turn a cited exception into a proven specific time-limit allowance or downstream conflict. An approval change erroneously entering business candidates was excluded at the deterministic classification layer, but business conclusions still require owner review.

## 20. Natural Chat and Controlled Tool Routing

The chat entry point uses a model-generated JSON Schema tool plan, executed by the backend through a fixed allowlist; the model then composes an answer from tool results. This is not a general-purpose agent allowed to call arbitrary URLs, commands, or Windchill write operations, nor does it depend on the gateway's native function-calling protocol.

Planned operations include ordinary conversation, metadata queries, counting/listing direct Document Tree children, Q&A over specified document text, comparing the latest two major revisions, downstream impact analysis, follow-up questions based on a previous answer, and clarification when needed. Ordinary conversation does not connect to Windchill. Python validates document numbers and versions in tool plans; children must be within the current Document Tree / Latest direct-child scope. Counts and version selection are computed by the program. Text Q&A continues using existing retrieval, source anchors, and answer validation; tree/metadata results carry retrieval scope and time rather than masquerading as paragraph citations.

Document text is fetched on demand: tree and metadata queries do not download text; Q&A about a specified document fetches only its selected version; comparison/impact flows fetch the required parent and child files. Cache identities bind to exact WRS objects; a failed refresh does not overwrite an earlier snapshot. Errors record the stage, and explicit follow-up questions about an earlier successful answer remain possible.

This section describes the code's intended implementation and boundaries; the new routing, continuous tool decisions, and real-chat semantic performance of GPT-6 Luna **await user acceptance testing in the web UI**. A previously observed Windchill login-page session expiry requires reauthentication in the original tab; do not open a new browser or extract credentials automatically for this.