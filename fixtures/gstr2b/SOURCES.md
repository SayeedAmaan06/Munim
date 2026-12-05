# Sources for the GSTR-2B format

Retrieved 2026-12-01. Every field in `docs/formats/gstr2b.md` and in the fixtures in this folder traces to a source below.

## How the primary sources were reached

The GST Developer Portal (`https://developer.gst.gov.in/apiportal/`) is an AngularJS page. Its API specifications are static files under `/pages/apiportal/data/<module>/<API name>/<version>/`. No login was needed. The site's firewall refused plain `curl` ("Request Rejected", then a connection reset), so the files were read inside a browser tab on the portal and hashed there with SHA-256. The files themselves are not committed: the portal states no licence for them.

The API list came from `POST https://developer.gst.gov.in/apiportal/getAPIList` (module "Returns"). It names "GSTR2B - Get All Details" with `apiId` 3185. `POST /apiportal/getAPIVersion` with `{"apiId": 3185}` lists v4.3, v4.4 and v4.5, all with status "Draft":

| Version | Published on | URI | Method | Action | URL parameters |
|---|---|---|---|---|---|
| v4.5 | 2026-07-20 | `https://<api-domain-name>/taxpayerapi/v4.5/returns/gstr2b` | GET | `GET2B` | `gstin={} rtnprd={} file_num={}` |
| v4.4 | 2026-02-25 | `https://<domain-name>/taxpayerapi/v4.4/returns/gstr2b` | GET | `GET2B` | same |
| v4.3 | 2025-10-08 | `https://<domain-name>/taxpayerapi/v4.3/returns/gstr2b` | GET | `GET2B` | same |

The files for v1.0, v2.0, v3.0, v4.0, v4.1 and v4.2 are still served at the same path pattern, though the version list no longer shows them. v3.1 and v3.2 return HTTP 500 (do not exist). `MoreInfo.pdf`, `request_payload.json` and `pe_response_payload.json` return HTTP 500 for every version.

## Primary sources

Publisher for P1 to P4: Goods and Services Tax Network (GSTN), GST Developer Portal. Base URL for P1 to P3: `https://developer.gst.gov.in/pages/apiportal/data/Returns/GSTR2B - Get All Details/<version>/` (spaces are `%20` on the wire).

### P1. Sample response payload, `response_payload.json`

| Version | Bytes | SHA-256 |
|---|---|---|
| v1.0 | 14918 | `765305526c0055e197d4e3cfe8433823974fcf12243d805cbc96951593d60d66` |
| v2.0 | 35226 | `950a456e92ab74a57f53d1de5c70f9d65b15d32c0a0480632da4774d9f3c9520` |
| v3.0 | 42756 | `af438a2477b022497c5a0c26f44ab0ffcc59fecc9c2944997fffdc68c396336b` |
| v4.0 | 63087 | `0940661adcab6fa17a66ad4a6c9ad5620cec50a3e444a6ee7ddb1ec45e3022d2` |
| v4.1 | 64289 | `2399ef0c4c7536cbc6203d9aa9540b0d635a79d3301cf384561ec2543cb0e22f` |
| v4.2 | 64205 | `9ee89e364e652bce1119f0234c0cc8bf9764b07b5368355a62432f7a79317425` |
| v4.3 | 64138 | `c1fc190f73f2100ac19677b8d6c5922c3e66ee9b97385ee366abfb3c5f07e76b` |
| v4.4 | 64161 | `cac1e6fc1602489fe13c88fd44a3e20abf248e11fe507562275354200e7e0e04` |
| v4.5 | 64365 | `cd4e38de7e28b4a80394e0fbd1e9010927ef0e82d3289126a3fff46d01161fdb` |

Taken: every JSON path in the format document; the envelope `{"chksum", "data"}`; example values (dates as `DD-MM-YYYY`, periods as `MMYYYY`, amounts as JSON numbers, `"version": "1.0"` in every version's sample); the change between versions (items present in v1.0 to v3.0, absent from v4.0 on).

Known faults in the sample, recorded so nobody copies them:
- In v4.4 and v4.5, `docdata.b2b[0].inv[0].typ` is `"SEZ(Not for AO)"` and `docdata.b2ba[0].inv[0].typ` is `"SEZWP(for AO)"`. Neither is in the schema's own enum (P2). The schema check fails on the official sample for these two values.
- Amounts do not add up (for example `txval` 12200, `igst` 183, `val` 729248.16). The sample shows shape, not arithmetic.
- The sample's GSTINs (`01AABCE2207R1Z5`, `01AAAAP1208Q1ZS`, `00AABCE2207R1Z5` and others) were not reproduced. One of them, `01AAAAP1208Q1ZS`, passes the checksum, so it may be a real registration. None of the sample's names or GSTINs appear in the fixtures.

### P2. Response schema, `GSTR2B - Get All Details response_schema.json`

JSON Schema draft-07 (`"$schema": "http://json-schema.org/draft-07/schema"`).

| Version | Bytes | SHA-256 |
|---|---|---|
| v1.0 | 112324 | `e6ed972466e4edb58de74310198bd875338decb4b95d5d53e6da7f3e97fbff21` |
| v2.0 | 273493 | `d023e6fd2f0bb4f3c65863819eb18118e9d6ebda18658dc957ac6c398cd82ec3` |
| v3.0 | 207275 | `2b2638a83c6c6e3b56fc572eed7db6b79e4bc0189dd229735ee338d884c820d7` |
| v4.0 | 524500 | `b76d0bda3028de1be8e10f8c805ea5addf76271e8bd73e5f41268a4e5cc24cbf` |
| v4.1 | 528452 | `d15e40ec786429ae26d184f381b8f3399376943d27b90d17addcc7192f090aa6` |
| v4.2 | 533739 | `74434f580b03688382ac0bcf132f43022c64d48251524b68cc230b9666509c0a` |
| v4.3 | 533739 | `74434f580b03688382ac0bcf132f43022c64d48251524b68cc230b9666509c0a` (identical to v4.2) |
| v4.4 | 533823 | `80ef571df18bee03c302af7e1957ecb1d0ae35d21dc14ac96a745f044f42b000` |
| v4.5 | 535156 | `3351e86b8309ebe0cd45abcc217951cbb57401c24336a7bbaaaef5d687202e95` |

Taken: types, regex patterns, enums, `maximum`, `multipleOf` and `required` lists for every row of the format document.

Known faults in the schema:
- From v4.0 on, the invoice and note objects carry a non-standard keyword `"anyof": ["items", "txval", "imsStatus"]` (lower case). Standard validators ignore it. It reads as "one of these must be present", that is, either the old item list or the new document totals.
- `items` is still declared (optional) in every v4.x schema although the v4.x attribute sheets and samples drop it, and the 30-Aug-2024 release note (P4) says item-wise details were removed.
- From v3.0 on, `srctyp`, `irn` and `irngendate` are missing from the `b2b` and `cdnr` document schemas, though the attribute sheets (P3) and samples (P1) keep them. `additionalProperties` is not `false`, so they still validate.

### P3. Attribute sheet, `GSTR2B - Get All Details attributes.xlsx`

| Version | Bytes | SHA-256 |
|---|---|---|
| v1.0 | 57963 | `516242818d44467df40e50457ed1d7332da808c56c4b2732e1e2e8b2a38177b8` |
| v2.0 | 63202 | `51a287cfd580112cf2fcec1a760c4cdee69a93c43d5c591dac790f46cadb0f4f` |
| v3.0 | 71597 | `4462028cbf500670bb3a7caf7f705f1d39739ba652bacc29da5ff77f8a1141ef` |
| v4.0 | 91489 | `7374f453f7eb27921417f27ac0987bfa3fd83ae7853e65c014c980cf260a96f5` |
| v4.1 | 92807 | `48725d0df96764f47e48bccf29a7b1984c98b92529cb6110ce7d52ce7e738ae2` |
| v4.2 | 93394 | `3bb0d286425a770ae888f9d2f854f4976172580a71b48ac239ac4b8315440e44` |
| v4.3 | 93562 | `4da00e65e867ec34dd620648a4be06be92b0850bd62c6c2b6cbfaacb1bddb049` |
| v4.4 | 94116 | `88d01efff9b69670dde78de71dd582fd365ce8f24d9c48349f085f44d70f400e` |
| v4.5 | 94385 | `92a97053861937c35887df03a87225c0dd356804a55e68a53f74918092bf5f98` |

Sheets in v4.5: ReadMe, Acronyms, Get Gstr2b Details, ITC Data, Supplier Data, B2B, B2B Rej, B2BA, B2BA Rej, CDNR, CDNR Rej, CDNRA, CDNRA Rej, ISDA, ISD, IMPG, IMPGSEZ, ECOM, ECOM Rej, ECOMA, ECOMA Rej, ITCREV. v1.0 has ReadMe to IMPGSEZ only; v2.0 adds ITCREV; v3.0 adds ECOM and ECOMA; v4.0 adds the "Rej" sheets.

Taken: the meaning of every field (column "Description"), its stated format (for example `String (DD-MM-YYYY)`, `Decimal(13,2)`, `String(MMYYYY)`) and whether it is mandatory; the Acronyms sheet (meanings of `Y`, `N`, `T`, `P`, `C`, `R`, `DE`, `CBW`, `ISDI`, `ISDC`, `D`, `G`, `V`); the ReadMe's two response formats (`status_cd` 1 with the full data; `status_cd` 3 with summaries and `fc`, the file count, when the documents exceed a limit, then fetched one file at a time with `file_num`); "Checksum will be SHA256 hash of data".

Known faults in the sheet: some "Sample Value" cells were stored by Excel as date serials (for example `rtnprd` sample `42570`, `irngendate` sample `42403`, `refdt` sample `43797`). The stated format column is right; the sample cell is not.

### P4. Release notes, GST Developer Portal

Index: `https://developer.gst.gov.in/apiportal/newrelease` (content from `https://developer.gst.gov.in/pages/apiportal/releasenotes.html`). PDFs read in full:

| Date on the index | File (under `https://developer.gst.gov.in/pages/apiportal/data/ReleaseNotes/`) | What it says about GSTR-2B |
|---|---|---|
| 09/07/2020 | `Release_Notes_GSTR-2B_G2B_09-Jul-2020.pdf` | Publishes v1.0 of "GSTR2B - Get All Details" |
| 04/09/2023 | `Release_Notes_GSTR1_Ecommerce_supplies_GSTR2B_G2B_API.pdf` | New section for GSTR-1 Table 15 (e-commerce operators); "version is updated to 2.0" |
| 30/08/2024 | `CR25787_Rel_Notes_G2B.pdf` | IMS. New APIs "Generate 2B On Demand" and "Get 2B Gen Status". In "Get All Details", "item wise details are removed" |
| 24/10/2024 | `Release_Notes_GSTR2B_Get_All_Details_G2B_API.pdf` | Adds `itcRejected`, `cpSummRej`, `docRejdata`; adds total `igst`, `cgst`, `sgst`, `cess` under `docdata` |
| 17/07/2025 | `RELEASE NOTES_for_credit notes_CR25787E.pdf` | IMS "Pending" option for credit notes and some amendments from the August 2025 tax period; adds `itcRedReq`, `declIgst`, `declSgst`, `declCgst`, `declCess`, `remarks` to "Get All Details" (Version 4.1) |
| 31/07/2025 | `ReleaseNotes_CR28254A_G2B.pdf` | IMPG GSTIN amendments: adds `amendType` (G or A), `itcRedReq`, `declIgst`, `declCess`, `isReversal` to IMPG sections of "Get All Details" (Version 4.2) |
| 10/02/2026 | `Release_notes_CR30447_IMS_API.pdf` | IMS "Get Invoices" v1.4 only (adds `supFilingDt`, `supFilingPref`); no change to GSTR-2B |

Not read: release notes that do not name GSTR-2B. No release note was found for v4.3, v4.4 or v4.5. The diff of P1 and P2 shows v4.5 adds `isITCRevAmd` to `b2ba` and `cdnra` (attribute sheet: "G-amd record or not").

The version labels conflict: the 4-Sep-2023 note says the API became 2.0 for the e-commerce section, but on the portal the ECOM sheets first appear in v3.0, and v2.0 is the version that added ITCREV.

### P5. GST portal user guide, "Viewing Form GSTR-2B"

URL: `https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm`. Publisher: GSTN (GST portal tutorials). No date on the page.

Taken: the portal offers a "GENERATE JSON FILE TO DOWNLOAD" button and says the JSON is for viewing in the Offline Matching Tool; the table names B2B, B2BA, B2B-CDNR, B2B-CDNRA, ISD, ISDA, IMPG, IMPGSEZ, ECO, ECOA; "From October 1st, 2024 onwards" an ITC Rejected tab and summary tables appear (IMS); "From October 2025 onwards" the list adds IMPG (Amendments) and IMPGSEZ (Amendments). The page gives no JSON field names and no format version.

### P6. GST Developer Portal, Returns API overview

URL: `https://developer.gst.gov.in/apiportal/taxpayer/returns`. Taken: the GSTIN regular expressions the API uses (`REGEX_1` for normal, composition and ISD taxpayers, and others), and `ret_period` sample `052016` (MMYYYY). Used only to cross-check P2's `ctin` patterns.

## Secondary sources

### S1. resilient-tech/india-compliance (ERPNext app), GPL-3.0

Repository `https://github.com/resilient-tech/india-compliance`, branch `develop` at `c4379caf7e58d3dce7c345c231e0683fb6194c09`. Read through the GitHub API.

- `india_compliance/gst_india/doctype/purchase_reconciliation_tool/purchase_reconciliation_tool.py`, `upload_gstr`: a GSTR-2B JSON file the user uploads goes to the same `save_gstr_2b` as an API download.
- `india_compliance/gst_india/utils/gstr_2/__init__.py`, `save_gstr_2b`: reads `json_data.data`, then `gstin`, `docdata`, `docRejdata`, `gendt`.
- `india_compliance/gst_india/data/test_gstr_2b_v3_0.json` and `test_gstr_2b_v4_0.json`: test files with top-level keys `chksum` and `data`; `data.version` is `"1.0"` in both; the v3.0 file has `items` and `rt`, the v4.0 file has neither.

Taken: corroboration only. A widely used open-source tool treats the portal-downloaded file and the API payload as the same shape, `{"chksum", "data": {...}}`. Nothing in the format document rests on S1 alone except where a row says "secondary only". No code or data was copied.

### S2. Search results seen, not relied on

Web search on 2026-12-01 surfaced several small GitHub parsers (for example `aqsa-svg/itc-guard`, `arjukjin-cyber/itc-rescue` pull request 27) and `jsontoexcel.in`. Their search snippets say portal files are wrapped as `{chksum, data}` and that some downloads put `docdata` at the top level. These were not opened or verified and are not cited in the format document.

## Looked for and not found

- A sample of the JSON file the GST portal's "GENERATE JSON FILE TO DOWNLOAD" button produces, published by GSTN. Not found. No GSTN page says the portal file has the same structure as the API payload; that rests on S1.
- The Offline Matching Tool's own documentation of its input JSON. Not found.
- The value of `data.version` in files generated after the IMS change. Every GSTN sample from v1.0 to v4.5 says `"1.0"`; no source says whether real files say anything else.
- How `chksum` is computed beyond "SHA256 hash of data" (which serialisation, which encoding). Not found. The fixtures carry a SHA-256 of their own compact `data`, which a parser must not verify.
- The meaning of `imsStatus` values `A`, `R` and `N`. The schema gives the enum; the Acronyms sheet defines `N` only as "No" and does not define `A`. Not found.
- The sign convention for credit notes in `itcsumm` and `cpsumm`. The sample shows positive note values in `docdata.cdnr` with `typ` `"C"`; nothing says whether summaries subtract them. Not found.
- Release notes for v4.3, v4.4 and v4.5. Not found.
- `MoreInfo.pdf` for any version (HTTP 500).
- `developer.gst.gov.in` without a browser: refused by the site's firewall. No page needed a login.
