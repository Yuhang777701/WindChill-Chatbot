# Windchill Document Structure REST API and OAuth Meeting Notes

## About This Document

- **Topic:** Windchill Document Structure REST API and OAuth integration
- **Meeting title:** Windchill Oath Connection and REST API for STRUCTURE DOCUMENTs
- **Meeting date:** Not specified in the available materials
- **Presenter:** Vaibhav Kadu
- **Compiled from:** The meeting summary supplied by the user, the body of Vaibhav's email, fields in the OAuth configuration file, and one DocMgmt v5 OData XML response.
- **Evidence boundary:** This is not a verbatim transcript of the meeting; API behavior discussed in the meeting must be verified in the actual environment.

> Do not record Client Secrets, access tokens, cookies, or other credentials here. Do not commit them to the repository or write them to logs.

## One-Sentence Summary

The meeting provided leads for APIs that read Windchill document structures and a direction for integrating OAuth user login. Subsequent read-only verification on 2026-11-06 found that, for ST1126-2 AD.9, both `DocUsageLinks/DocUses` and REST `descendants` return ST1126 U.7; REST **`ancestors`**, however, returns seven objects. WRS queries against their exact IDs confirmed that all seven numbers and versions match the seven documents previously checked for the Demo. This identifies a tested candidate entry point to replace page-based data retrieval, but it has not yet been integrated into the Demo, nor had local backend OAuth been completed at that point. See Section 8.

## 1. Document Structure APIs

### 1.1 REST Structure API

Original endpoint form from the email (preserved verbatim; on 2026-11-06 the user confirmed having checked with the mentor that the URL was correct):

```http
http://<hostName>/Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:437458392/descendants?$select=Number,Name,Description,Location$orderby Name Desc
```

- Uses the **VR (Version Reference)** for a specified document version as a path parameter.
- By its name, `descendants` might include descendants at multiple levels; do not assume without testing that it returns only immediate child documents.
- The user has confirmed the URL. Do not treat the email's formatting as a proven endpoint error or silently rewrite the parameters. Actual requests should use HTTPS against an authorized environment and record whether the server accepts the query parameters and what range it actually returns.
- The meeting said that a previously used Document Structure API had an issue reported to PTC and introduced an alternative query method. The precise issue, affected versions, and fix status are not specified in the available materials.

### 1.2 DocMgmt OData API

Endpoint form provided in the email:

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents(
    'VR%3Awt.doc.WTDocument%3A<branchIDiterationInfo>'
)/DocUsageLinks?$count=false&$expand=DocUses
```

Its purpose is to read `DocUsageLinks` in the context of a particular document version and expand the associated document objects through `DocUses`. The email example uses **DocMgmt v5**, not the v7 request in the project's existing research document.

### 1.3 OR and VR

As explained in the meeting and email:

| Identifier | Meaning in the email | Usage note |
|---|---|---|
| `OR:wt.doc.WTDocument:<idA2A2>` | Object Reference; the email associates it with the database object's `idA2A2` | Identifies an object record |
| `VR:wt.doc.WTDocument:<branchIDiterationInfo>` | Version Reference; the email associates it with `branchIDIterationInfo` | Identifies a version branch; the structure-query example uses this reference, and its iteration-resolution rules require verification |

A `:` can be URL-encoded as `%3A`. OR and VR have different semantics: changing only the string prefix does not establish equivalent results. The SQL against the database in the email is a diagnostic example; it does not imply that the application should query the Windchill database directly. The application should prefer authorized APIs.

**Exact-version caution:** Do not treat a VR alone as a guarantee that a particular iteration is fixed. When reading a specific file or comparing versions, check the returned `ID`, `VersionID`, `Revision`, and `Version`, and retain the specific object's identity rather than assuming the same VR always resolves to the same iteration.

## 2. Supplied v5 API Response

The XML supplied by the user is an Atom/OData feed returned by this form of query:

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents(
    'VR:wt.doc.WTDocument:437458392'
)/DocUsageLinks
```

The response shows two `DocumentUsageLink` entries, each expanding one `DocUses` document:

| Child document number | Version in the response | State |
|---|---|---|
| `DQIQA018` | `AA.8` | `Released (Prod Rel)` |
| `WQIFA013` | `F.7` | `Released (Prod Rel)` |

This is useful positive evidence: **in this environment, the DocMgmt v5 `DocUsageLinks` query returned structurally related documents and their metadata for this VR.**

But the response does not yet establish that:

- These two entries are all the relationships for that version (the material provided does not show a total count or pagination metadata).
- The results exactly match the scope of Document Tree / Latest on the Windchill page.
- The API necessarily returns only direct children, or necessarily covers the entire tree.
- The response was obtained through OAuth rather than another authenticated session.
- This endpoint works for the target project's `ST1126-2` test case.

`Latest=true` in the response is an object field; it alone does not prove “globally latest version,” “latest released version,” or “currently effective version.” Preserve the version, state, and object identifiers supplied in the response when analyzing it.

## 3. OAuth Login and Application Integration

On 2026-11-06 the user further confirmed the mentor's integration requirements. Subsequent OAuth implementation and verification must use the following fixed configuration; the environment and application callback are no longer open choices:

| Setting | Confirmed value | Purpose |
|---|---|---|
| Target Windchill environment | `https://windchilldev.seagate.com/Windchill/` | OAuth-enabled server specified by the mentor |
| Local application entry point | `http://localhost:8501` | The local application must receive requests on this port; this does not prescribe an application framework |
| Application OAuth callback / `redirect_uri` | `http://localhost:8501/callback` | Registered local callback; the application must handle `/callback` |

Not every Windchill environment has OAuth configured. Successful browser-based data retrieval from `windchill13` does not establish that it supports the same backend OAuth integration.

The conceptual flow described at the meeting was:

```text
Application initiates OAuth login
        ↓
User signs in with corporate identity
        ↓
Application obtains a token
        ↓
Application calls the Windchill REST API with the token
        ↓
Windchill returns data according to the signed-in user's permissions
```

The email explicitly says not to put the Client ID and Client Secret in source code and recommends environment variables or `.env`. If using `.env`, confirm that `.gitignore` excludes it; production should use a company-approved secret-management mechanism. Secrets and tokens must not appear in frontend code, model input, or ordinary logs.

The local integration configuration is now stored in [.env.oauth.local](./.env.oauth.local), covered by the existing `.env.*` ignore rule; the original `OauthDetails.txt` was also added to the ignore rules. The application must still explicitly load that file or the corresponding environment variables: “file saved” does not mean “OAuth integrated.” Ignore rules do not stop Git from tracking already tracked files; the tracking status of these two files could not be verified under the terminal restrictions at that time. A real Secret appeared in the chat; rotation by an administrator is recommended, and its value is not recorded here.

### Distinguishing the Confirmed Application Callback from the Configuration File

This project's application uses **`http://localhost:8501/callback`**. The user need not choose again just because [OauthDetails.txt](./OauthDetails.txt) records another server-side address. The internal purpose of the Windchill server callback address in that file has not been independently verified, but it must not replace the application's confirmed localhost callback.

During implementation, keep the `redirect_uri` in the authorization request and token exchange identical to the registered value; do not change it arbitrarily to `127.0.0.1`, another port, or another path. The application runs locally, while business API requests go to `windchilldev`; they are not the same address.

What remains to be tested is the authorization flow, token audience/resource, scope, expiration and renewal, mapping of user permissions, and backend credential handling—not the two addresses already specified above. Only an authorized backend component may hold the Client Secret; it must not be supplied to the frontend or the model.

The meeting suggested that token issues should improve after Tier 2, but Tier 2 might concern quotas or access levels for the model service. It cannot substitute for verification of Windchill OAuth and API tokens.

## 4. Relationship to Existing Project API Research

The project's existing [WINDCHILL-WRS-API.md](../WINDCHILL-WRS-API.md) records sample DocMgmt v7 tests, including structure queries using OR object references and the results of `GetDocStructure`. Those tests are not the same requests as the **v5 + VR** query in this email/response, so the results should not be treated as directly contradicting one another.

Existing project records also note a discrepancy between the target case's Document Tree / Latest and the direction/results of the WRS structure queries tested so far. The XML provided here proves that another v5 query path can return structural relationships, but the sample documents have not been confirmed as the seven downstream documents for `ST1126-2`. The target case therefore still requires item-by-item checking.

## 5. Suggested Verification Steps

1. **Use the confirmed URL:** Test the request supplied by the mentor and confirmed by the user; continue checking pagination, response depth, and version-resolution rules.
2. **Choose one test object:** Specify a Windchill document number, revision, iteration, and corresponding VR; do not compare results for OR/VR references to different versions.
3. **Test both interfaces in parallel:** For the same VR, call Structure `descendants` and DocMgmt v5 `DocUsageLinks?$expand=DocUses`; record response status, object numbers, versions, and relationship direction.
4. **Compare with the page:** Compare under the same version/configuration conditions as Document Tree, distinguishing direct children, deeper descendants, historical versions, and paginated results.
5. **Verify OAuth:** Use the confirmed `windchilldev` environment and `http://localhost:8501/callback` to test the token flow and a read-only metadata request. Successful login alone does not establish that the structure endpoint and file downloads have also been verified.
6. **Verify reverse relationships:** If the goal is “which parent documents are affected by a change to a child document,” also verify a supported navigation/endpoint for looking up parents from a child; do not rely solely on parent-to-child results.
7. **Record boundaries and failures:** Explicitly report permission denials, empty content, incomplete pagination, missing versions, and similar cases; do not present them as “no related documents” or “no impact.”

## 6. Open Questions

- What is the known issue with the REST Structure API? Which Windchill/WRS version does it affect?
- Does `descendants` return direct children or recursive descendants? Are there maximum-depth, pagination, or version-resolution rules?
- Do the relationship direction and target-version selection rules for `DocUsageLinks` match Document Tree / Latest?
- Are the two relationships in the XML response complete? Is there a `nextLink`, total count, or permissions filtering?
- What is the exact VR for the target `ST1126-2`? Can the v5 request return the same seven children as the page?
- The OAuth environment and application callback are confirmed (Section 3); the purpose of the other server callback in the configuration file is unverified and does not change the designated local application callback.
- What are the OAuth token's audience, scope, grant type, user identity propagation, and renewal mechanism?
- What type of token/quota problem does the meeting's Tier 2 address? Is it unrelated to Windchill OAuth?

## References

- [OAuth configuration record](./OauthDetails.txt) (contains sensitive configuration; do not copy the Secret into this document or Git)
- [Project WRS API research](../WINDCHILL-WRS-API.md)
- [Current Demo instructions](../demo/README.md)

## 7. 2026-11-06: Verification Started and Environment Blocked

The user authorized read-only verification to check the ST1126-2 structure results and the prerequisites for backend OAuth integration.

| Attempt | Actual result | Does this establish API availability? |
|---|---|---|
| Open `https://windchill13.seagate.com/Windchill/` | The browser tool reported the domain blocked by network policy and pointed to `chat.agent.sandbox.network.allowedDomains` / `chat.agent.sandbox.network.deniedDomains` | No; this is a tool network restriction, not a Windchill response |
| Check Git status and Python/Node commands from the terminal | Before command execution, received `Invalid sandbox host rule: use a hostname, IP address, or *.example.com (no URL or port)` | No; the terminal had not made any API requests |
| Read the existing client code | The current `WrsClient` is fixed to DocMgmt v7, its document-query selection does not include `VersionID`, and `document_url` accepts only OR | Shows that the current client cannot directly use the meeting's v5 + VR path; it does not mean the server rejects it |

This round obtained no new HTTP status, ST1126-2 VR, structure results, or OAuth token; no Windchill data or authentication/client implementation was changed.

Before further verification, the sandbox host-rule format needed to be fixed and necessary hosts allowed within company policy:

- `windchill13.seagate.com`: checking existing samples and Demo relationships.
- `windchilldev.seagate.com`: the OAuth development environment specified by the mentor.
- `login.microsoftonline.com`: the identity platform in the supplied OAuth configuration; confirm any additional domains required for login from actual prompts.
- Access to the local callback `http://localhost:8501/callback` must be allowed; network host rules must contain a hostname, not a full URL, port, or path.

If a domain also matches a deny rule, handle that rule in accordance with company policy. Do not use other tools, proxies, or disabled security checks to bypass restrictions.

### Retry After the 10:20 Settings Change

- The Windchill browser entry point became accessible and redirected to the Microsoft corporate SAML login page; the entry-point domain was no longer directly blocked by policy.
- The login page body was blank, with several `net::ERR_BLOCKED_BY_CLIENT` console messages. Page resources involved `login.live.com`, `aadcdn.msauth.net`, `aadcdn.msftauth.net`, and `login.microsoftonline.com`. The specific blocks had not been individually confirmed; check the corresponding domain policies. A blank login page is not evidence of successful authentication or a failed Windchill API.
- The terminal still reported the same `Invalid sandbox host rule` before executing commands, indicating the malformed rule remained or the change had not taken effect.
- This retry still obtained no authenticated business API response and did not start a backend OAuth service.

## 8. Subsequent Read-Only Tests on 2026-11-06: Reverse Structure Entry Point

### 8.1 Authentication and Environments

- The browser reached both `windchill13` and `windchilldev` and obtained business JSON responses from DocMgmt v5 in each.
- These requests used an authenticated browser context; they were not sent by this project's backend using an OAuth-obtained token.
- The sample document versions differ between environments. Do not reuse object IDs across environments or assume their contents match.
- Subsequent backend OAuth integration was designated to use `windchilldev` and `http://localhost:8501/callback`. The seven exact-version matches in Section 8.3 came from `windchill13` and cannot be treated as verification of the same versions in the development environment.

| Environment | ST1126-2 sample | Object ID | VersionID / VR | State |
|---|---|---|---|---|
| `windchill13` | AC.4 | `OR:wt.doc.WTDocument:1192616199` | `VR:wt.doc.WTDocument:654390140` | Released (Prod Rel) |
| `windchill13` | AD.9 | `OR:wt.doc.WTDocument:1192633403` | `VR:wt.doc.WTDocument:1192633402` | Released (Inactive) |
| `windchilldev` | AC.3 | `OR:wt.doc.WTDocument:657871158` | `VR:wt.doc.WTDocument:654390140` | Released (Prod Rel) |
| `windchilldev` | AD.8 | `OR:wt.doc.WTDocument:1180246095` | `VR:wt.doc.WTDocument:797785684` | Released (Prod Rel) |

The queries filtered by number and selected fields including `ID,VersionID,Number,Revision,Version,State,MasterID`. Each environment returned 19 version records and `@odata.count=19`, with no next-page link shown. The table lists only the AC/AD versions relevant here; differences in state between environments are not interpreted as business approval decisions.

### 8.2 Forward Endpoints Do Not Return the Target Seven

For the actual VR of AD.9 in `windchill13`, the query was:

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents('VR:wt.doc.WTDocument:1192633402')/DocUsageLinks?$count=true&$expand=DocUses($select=ID,VersionID,Number,Name,Version,State)&$format=json
```

It returned `@odata.count=1`:

- Relationship: `OR:wt.doc.WTDocumentUsageLink:1192633409`.
- `DocUses`: ST1126 U.7, `OR:wt.doc.WTDocument:1111803734`.
- This is not the target set of seven documents.

Request using the email's original form (changing only the environment and target VR):

```http
GET /Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:1192633402/descendants?$select=Number,Name,Description,Location$orderby%20Name%20Desc
```

The XML response contains the same ST1126 object and usage relationship. Thus, the mentor's path can retrieve data; this does not establish that the server interpreted every query parameter as intended or that its default direction matches the Demo's definition of downstream.

In `windchilldev`, the v5 `DocUsageLinks/DocUses` query for AD.8 likewise returned one relationship targeting ST1126 U.7. Merely changing v5/v7 or OR/VR cannot be assumed to solve the direction issue.

### 8.3 Reverse `ancestors` Returns the Target Objects

The reverse entry point on the REST Structure path was tested:

```http
GET /Windchill/servlet/rest/structure/objects/VR:wt.doc.WTDocument:1192633402/ancestors?$select=Number,Name,Version
```

The XML response contained seven objects. Although its root element was still named `descendantList`, the request path was `ancestors`; business direction cannot be inferred from the XML element name alone. The object IDs, relationship IDs, `parentId`, and tree paths in the response can be used to record provenance.

The response did not supply a `Version` attribute suitable for direct comparison. A bounded WRS query was therefore constructed from the seven exact returned object IDs:

```http
GET /Windchill/servlet/odata/v5/DocMgmt/Documents
    ?$filter=ID eq '<returned OR 1>' or ID eq '<returned OR 2>' or ...
    &$select=ID,VersionID,Number,Version,State
    &$count=true
    &$format=json
```

The above illustrates the query shape; the actual request URL-encoded the strings and query parameters and did not contain an ellipsis. The JSON response returned `@odata.count=7` and these seven objects:

| Number | Version | Exact object ID | State |
|---|---|---|---|
| 10404100 | V.4 | `OR:wt.doc.WTDocument:1192624196` | Released (Prod Rel) |
| CC0302 | AE.4 | `OR:wt.doc.WTDocument:1192630126` | Released (Prod Rel) |
| D0000153955 | AH.3 | `OR:wt.doc.WTDocument:1192630157` | Released (Prod Rel) |
| FMITW015 | D.6 | `OR:wt.doc.WTDocument:1192630193` | Released (Prod Rel) |
| RPSGL001 | AC.3 | `OR:wt.doc.WTDocument:1192632474` | In Work (Prod Rel) |
| QPR00029 | M.9 | `OR:wt.doc.WTDocument:1192633428` | Released (Inactive) |
| RQIDC001 | AV.4 | `OR:wt.doc.WTDocument:1192633465` | Released (Prod Rel) |

**All seven numbers and versions match the seven direct Document Tree / Latest nodes previously recorded by the project.** This is progress from starting with the specified ST1126-2 VR, obtaining objects through the API, and then resolving exact versions; it was not a scan of the entire repository, nor were the seven numbers first supplied as input to `ancestors`.

The following boundaries remain:

- The AD.9 information page was visited, but the tool timed out when clicking the Document Tree tab, so that tab was not reread. The “match” above compares against a previously verified and recorded list, not a fresh confirmation of the current UI in this round.
- Only the specified user, environment, object, and request were verified; other documents, historical configurations, pagination limits, traversal to arbitrary depth, and completeness guarantees were not verified.
- The API's structural direction differs from the business impact direction: implementation documents called “downstream” in business terms are returned through `ancestors` in this usage-relationship model. Do not globally invert the meaning of all relationships.
- The body was not downloaded again, and no diff, impact analysis, or model invocation was rerun in this round.
- Browser navigation did not expose a separately verifiable numeric HTTP status. This document records successful retrieval based on the actual XML/JSON business responses read; it does not add an unobserved HTTP 200.

### 8.4 Further Diagnosis of the Terminal Restriction

The first `allowedDomains` entry in the user's settings was an empty string `""`. With the user's explicit agreement, only this invalid entry was removed; all other domains and sandbox security settings were retained.

After its removal, the terminal stopped reporting an invalid host format and instead reported before command execution:

```text
Sandboxing is enabled but this policy is not supported on this host:
This Windows host cannot run a sandbox proxy or host rules.
```

Support information from the error: <https://aka.ms/ghcp-sandbox-os-support>.

Adding more domains therefore cannot resolve this terminal problem. The user/administrator must confirm a supported Windows and sandbox runtime or a company-approved policy; this round did not disable the sandbox, remove valid security policies, or use other execution tools to bypass restrictions.

### 8.5 Current Completion Status

| Item | Status |
|---|---|
| Mentor's forward endpoint response for the target VR | Obtained; returned ST1126 U.7 |
| Automatic discovery of reverse-structure objects matching the Demo's seven entries | Verified with an `ancestors` sample, with each exact ID checked for version |
| Fresh check of the current Document Tree tab | Not completed; tool click timed out |
| OAuth development-environment business access through the browser | Verified; not equivalent to backend OAuth |
| Local callback, authorization-code exchange, token renewal, and ****** requests | Not verified; terminal blocked by platform/sandbox compatibility |
| Integrating API results into the Demo in place of the page-tree adapter | Not implemented; existing behavior must be preserved and targeted tests added |

## 9. Standalone OAuth Verification Program Prepared

The user confirmed that Python runs in a normal VS Code terminal. Because the Agent's automated execution environment remained restricted by Windows/sandbox compatibility, the approach was to prepare code and perform static checks, then have the user start it in an ordinary terminal permitted by company policy—without disabling the sandbox or bypassing restrictions through other execution tools.

- Program: [demo/oauth_probe.py](../demo/oauth_probe.py).
- Dedicated dependencies: [demo/requirements-oauth.txt](../demo/requirements-oauth.txt); these do not change the original Demo dependencies or main chat flow.
- Synthetic tests: [demo/test_oauth_probe.py](../demo/test_oauth_probe.py); they neither read real credentials nor contact company servers.
- Configuration: Loads local `.env.oauth.local`; environment variables of the same name can override the file. The application callback is fixed at `http://localhost:8501/callback`.
- MSAL handles the authorization-code flow; callbacks arrive via `form_post`, with state validation, a ten-minute lifetime, and one-time use. Credentials, authorization responses, and tokens are not logged or cached persistently.
- The API probe requests only ST1126-2 metadata. The token does not appear in URLs or on the page; TLS verification remains enabled, and redirects carrying the token are prohibited.
- The page separately reports whether an access token and API JSON were obtained, along with the number of entries on the current page and a pagination marker. It does not download documents, invoke the model, or modify Windchill objects.

The default API root is the `windchilldev` DocMgmt v5 path previously read through the browser. This does not prove that the path accepts OAuth tokens. A login redirect would require confirmation of a supported OAuth API entry point. The program permits explicit configuration of a candidate `/Windchill/oauth/servlet/odata/v5/DocMgmt` path on the same host, but does not fall back automatically or claim that path has been verified.

### Check Results and Steps Still to Run

- Pylance: No syntax errors in the program or test file; no diagnostics in the test file.
- The editor's current environment had not resolved the `msal`, `dotenv`, and `requests` imports; the dedicated dependencies needed installation. The program also had a warning about an unused parameter in a standard-library method override.
- **The synthetic tests had not actually run; the local service had not started; corporate login, authorization-code exchange, and OAuth API access had not been verified.** Static checks do not replace these steps.

Run these commands one at a time in an ordinary terminal at the project root; stop and address any error before proceeding:

```powershell
python -m pip install -r .\demo\requirements-oauth.txt
python -m unittest discover -s .\demo -p test_oauth_probe.py
python .\demo\oauth_probe.py --check-config
python .\demo\oauth_probe.py
```

Open `http://localhost:8501/`, click the corporate login button, and have the user complete login/MFA. Share only the program's redacted status or error code, not the configuration file, callback form, authorization code, or token. Detailed instructions are in the [Demo README](../demo/README.md#standalone-oauth-verification).

## 10. User's Ordinary-Terminal Test: Identity Resource Resolution Error

The user reported:

1. After installing the dedicated dependencies, the synthetic tests ended with `OK`. The user ran these tests, not the Agent.
2. The local page showed the OAuth Probe in Ready state, proving the local service had started and was responding; at that point both access-token and API-JSON statuses were no.
3. After clicking corporate login, the program returned `invalid_resource (AADSTS500011)`; it did not obtain an access token or reach the Windchill metadata request.

[Microsoft's official error description](https://learn.microsoft.com/en-us/troubleshoot/entra/entra-id/app-integration/error-code-aadsts500011-resource-principal-not-found) says this error means the requested resource principal was not found in the tenant. Possible causes include an unprovisioned resource application, missing consent, an incorrect resource URI, or an incorrect tenant. The available evidence cannot establish which one applies.

The mentor/identity-platform administrator needs to check the resource API's Application ID URI, full delegated scope, tenant, and Enterprise application / service principal provisioning and consent. The client's Client ID must not automatically be treated as the resource API ID; use the corresponding scope only if an administrator confirms they are the same.

Do not change the confirmed localhost callback, guess another scope, tenant, or grant type, or attribute this error to Windchill document relationships or content downloads.

Previously, the program labeled all MSAL errors “Token exchange.” It now distinguishes authorization errors carried in the callback from actual token-exchange errors, with matching synthetic tests added. The old wording in the initial report cannot by itself prove whether the error originally came from the authorization endpoint or token endpoint. The modified tests and real login still needed rerunning; the pre-change `OK` does not prove the new tests have passed.

### Subsequent Direct Reproduction and Configuration Diagnosis

- The Agent directly opened the running `http://localhost:8501/` and observed the same redacted error, then navigated to local `/login` to initiate a fresh login; after returning to `/callback`, it still received `invalid_resource (AADSTS500011)`. This was not a diagnosis inferred only from the user's description.
- The local configuration file `.env.oauth.local` existed; `.env.oauth` was not found in the same directory. The running application still showed the old, generic Token exchange message, indicating the process needed restarting after the change.
- The presence of file parameters does not prove they are the process's effective parameters: environment variables with the same names may override the file, and a running process does not automatically reread it.
- Nonsensitive diagnostics were added: the page displays the effective Authority, Requested scope, and application callback; `--check-config` also displays the configuration-file path and names of keys overridden by environment variables. It does not display the Secret, authorization code, token, or raw callback.
- Whether the current process's effective scope exactly matched the file had not been confirmed; first restart and check those diagnostics before deciding whether the resource application or tenant needs adjustment.

## 11. 2026-11-11: OAuth Login and PTC Service Entry Point Verified

After the user updated the local connection configuration, the Agent reproduced a configuration-loading failure: the file used `WC_*` fields, while the verification program recognized only the earlier `WINDCHILL_*` fields. The old validation also accepted only `api://` scopes and DocMgmt v5 paths, preventing use of the supplied HTTPS delegated scope and PTC v4 entry point.

The [OAuth verification program](../demo/oauth_probe.py) was fixed, and the [instructions](../demo/README.md#standalone-oauth-verification) updated:

- Both new and old field names are supported, as are the user's local credential labels `Client ID=...` and `Client Secret=...`; the credential file is neither rewritten nor output.
- Environment variables can override file values across field-name aliases; conflicting alias values from the same source produce an explicit error without revealing values.
- Full HTTPS or `api://` delegated `WINDCHILL_READ` scopes are accepted. This test used `https://seagate.com/windchill/WINDCHILL_READ`; it did not substitute `.default` from a reference field or guess a resource URI from the Client ID.
- The application callback remains the registered `http://localhost:8501/callback`. The Windchill server callback in the configuration is for reference only.
- For this configuration's `/Windchill/oauth/servlet/odata/v4/PTC`, the program requests the service directory; it does not incorrectly append `/Documents`, guess another API path, or follow URLs within the directory.
- The page shows separate verification statuses for the access token, API JSON, and document metadata, while retaining TLS and state checks, one-time callbacks, and the prohibition on following redirects with a token.

### Verification Evidence

- The Agent ran the [OAuth synthetic tests](../demo/test_oauth_probe.py) in the project's virtual environment: **all 32 passed**.
- The actual local configuration passed `--check-config`; the effective scope, localhost callback, and PTC API root matched the new configuration, with no environment-variable overrides. The editor reported no errors in the program or tests.
- The Agent's browser access to localhost was denied by sandbox network policy. Although the tool-started service reported binding to the port, the user's browser could not access it at that time either, so the startup log was not treated as proof of successful real login.
- The user subsequently ran the same program in an ordinary PowerShell terminal and completed browser login. The redacted results the user supplied on 2026-11-11 were:

```text
Access token acquired and PTC service index verified. Document metadata was not requested.
Access token acquired: yes. API JSON verified: yes.
Document metadata verified: no.
```

The returned directory included `FunctionImport` entries such as `GetCSRFToken`, `GetAllStates`, and `GetWindchillVersion`. This proves that this local authorization-code flow obtained an access token and that the token could read the configured PTC service entry point; the earlier resource-resolution error did not recur in this successful flow.

**Current boundary:** OAuth login and verification of the PTC service directory are complete. `Document metadata verified: no` is expected because metadata was not requested, not because authentication failed. OAuth DocMgmt document queries, ST1126-2 access, structure endpoints, token renewal, and OAuth integration into the main chat flow had not yet been verified. The next step requires independent verification of the document API; earlier data retrieval through a browser session is not evidence of OAuth document access.

## 12. 2026-11-11: OAuth Document Queries, Structure Relationships, and Downloads Integrated into the Main Program

The user requested OAuth document queries in the main program instead of the routine browser bridge and chose a single-port setup:

```powershell
& '.\.venv\Scripts\python.exe' '.\demo\app.py' --wrs-chat
```

Chat and callback run together at `http://localhost:8501/`; the standalone Probe occupying the same port must be stopped first. Model configuration is unchanged, and OAuth still reads the existing local configuration. The main program no longer instantiates the browser bridge, does not require a connected Windchill tab, and does not fall back to cookies or other sources on failure. Local sample mode remains on 8765.

### Implementation Scope

- [wrs_oauth.py](../demo/wrs_oauth.py) provides in-memory tokens, an account cache, silent renewal, an explicit re-login state, and restricted backend ******
- DocMgmt uses `/Windchill/oauth/servlet/odata/v5/DocMgmt`; Structure uses `/Windchill/oauth/servlet/rest/structure/objects`. Root paths are passed consistently through metadata, pagination, structure, cache clients, task-budget clients, and the download chain; PTC v4 is not treated as a document domain.
- JSON/XML requests do not follow redirects. Original files allow at most five redirects within the same HTTPS Windchill origin, checked hop by hop; tokens are never forwarded to other hosts. Existing checks for exact versions, file sizes/formats/hashes, citations, and scope are retained.
- After login, the program checks the `Documents` entity set in DocMgmt `$metadata`. The page offers login, local logout, and explicit errors, with separate login and API-verification statuses.
- The user initially encountered `Cross-site requests are not allowed` when redirected to the home page after login. This was confirmed to be an origin check blocking OAuth return navigation; only top-level document navigation to the chat home page was allowed. Origin restrictions remain for APIs, iframes, login initiation, and logout; regression tests passed.

### Real-World Results and Evidence Boundaries

1. After restarting, the user successfully logged in and returned to the chat page, which showed `Windchill OAuth connected`.
2. The user confirmed successful ST1126-2 version/state queries and a list of direct downstream numbers/versions.
3. The user explicitly refreshed CC0302, downloaded it again, and asked a question about its body.
4. The Agent read only local persisted execution facts, without outputting business content or credentials: `metadata`, `tree_list`, and `document_qa` in the latest session were all `complete`; file evidence showed CC0302 AE.4, `acquisition=downloaded`, 1,811,685 bytes, and a saved file library. Thus, “downloaded this time” was more than a model-generated claim.

Automated regression: 157 of 158 socket-free cases passed; one was blocked because the sandbox denied an atomic replacement of a temporary file. Five existing local HTTP/browser cases were not continued because loopback sockets were denied. Subsequently, 19 callback/login-related tests and four targeted home-page-return tests all passed. The editor reported no errors in the modified Python/JavaScript files, and the dependency consistency check passed. An additional offline browser check was stopped after timing out and is not counted as passing.

Full automated network/filesystem regression still requires an approved sandbox policy or the user's ordinary terminal environment. The real sample workflow was verified through user actions and persisted facts; long-term token renewal, permissions for all documents, multi-user isolation, and production deployment were not tested in this round and are not claimed complete.
