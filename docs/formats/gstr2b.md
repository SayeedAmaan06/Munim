# GSTR-2B JSON format

This is the field list `gstr2b_reconcile` may read. Every row names its source; the codes P1 to P6 and S1 are defined in `fixtures/gstr2b/SOURCES.md`. Nothing here comes from memory. Where no source gives a fact, the row says "not found".

Status column:
- **primary**: shown by a GSTN source (developer portal sample, schema, attribute sheet, release note, or the GST portal user guide).
- **secondary only**: shown only by S1 (an open-source tool), not by GSTN.
- **not found**: looked for, no source.

## 1. What the sources describe

GSTN publishes the structure as the response of the GST System API "GSTR2B - Get All Details" (`GET /taxpayerapi/<version>/returns/gstr2b`, action `GET2B`, parameters `gstin`, `rtnprd`, `file_num`) (P1 to P3). The GST portal also offers a JSON download of GSTR-2B for the Offline Matching Tool (P5), but **no GSTN source describes that file's structure**. That the downloaded file has the same shape as the API payload rests on S1, which treats both the same way. A parser built from this document should be tested on one real portal download before anyone relies on it.

## 2. Versions

There are two different "versions", and they must not be confused.

| What | Where | Values seen | Status |
|---|---|---|---|
| API specification version | URL path `/taxpayerapi/v4.5/...`; not in the payload | v1.0, v2.0, v3.0, v4.0, v4.1, v4.2, v4.3, v4.4, v4.5 | primary (P1, P2, P3, P4) |
| Format version inside the file | `data.version`, string, "Version no", mandatory | `"1.0"` in every GSTN sample from v1.0 to v4.5 | primary (P1, P3) |
| `data.version` in real files after the IMS change | | not found | not found |

So `data.version` did **not** change when the structure did: the v1.0 sample (with item lines) and the v4.5 sample (without) both say `"1.0"`. A parser cannot use `data.version` alone to tell the shapes apart. It must look at whether documents carry `items` or document-level `txval`.

### What changed between API versions

| API version | Date | Change | Source |
|---|---|---|---|
| v1.0 | 09-Jul-2020 | First publication. Documents carry `items[]` with `num`, `rt`, `txval`, `igst`, `cgst`, `sgst`, `cess`; no document-level tax totals | P4, P1, P2, P3 |
| v2.0 | not dated by a source | Adds `srctyp`, `irn`, `irngendate` to `b2b` and `cdnr` documents; adds the ITCREV sheet and `itcrev` sections | P1, P2, P3 (diff) |
| v3.0 | release note dated 04-Sep-2023 (it says "2.0") | Adds `ecom`, `ecoma` (GSTR-1 Table 15, e-commerce operators) | P4, P3 (diff) |
| v4.0 | release notes 30-Aug-2024 and 24-Oct-2024 | Invoice Management System (IMS). "Item wise details are removed". Document-level `txval`, `igst`, `cgst`, `sgst`, `cess` added under `docdata`. `imsStatus` added. New `itcsumm.itcRejected`, `cpSummRej`, `docRejdata` for records rejected on IMS | P4, P1, P2, P3 (diff) |
| v4.1 | release note 17-Jul-2025 (for the August 2025 tax period) | Adds `itcRedReq`, `declIgst`, `declSgst`, `declCgst`, `declCess`, `remarks` to `b2ba`, `cdnr`, `cdnra` documents (ITC reduction declared on IMS) | P4, P1, P3 |
| v4.2 | release note 31-Jul-2025 | IMPG GSTIN amendments: `amendType`, `isReversal`, `itcRedReq`, `declIgst`, `declCess` on `impg` and `impgsez` records; the sample also gains `imsStatus` and `cgst` there | P4, P1, P3 |
| v4.3 | published 2025-10-08 (status "Draft") | No structural change found in P1 or P2 (schema identical to v4.2) | P2 |
| v4.4 | published 2026-02-25 (status "Draft") | No change found in the paths of P1 | P1 |
| v4.5 | published 2026-07-20 (status "Draft") | Adds `isITCRevAmd` ("G-amd record or not", enum `Y`) to `b2ba` and `cdnra` | P1, P2, P3 |

The portal user guide adds that from 1 October 2024 the GSTR-2B view shows an ITC Rejected tab, and from October 2025 it lists IMPG and IMPGSEZ amendment tables (P5).

### What the Invoice Management System changed in the file

From the sources: rate-wise item lines are gone (one set of totals per document, no `rt`); `imsStatus` appears on documents; records the recipient rejected on IMS leave `docdata` and appear in `docRejdata` (with `cpSummRej` and `itcsumm.itcRejected` as their summaries); declared ITC-reduction fields appear on credit notes and some amendments (P4, P1, P3). The meaning of each `imsStatus` value is not found (section 7).

## 3. Envelope

| JSON path | Meaning | Type and format | Status and source |
|---|---|---|---|
| `chksum` | Checksum; "SHA256 hash of data" | string, `^[a-zA-Z0-9]+$`, 1 to 64 characters, required | primary (P1, P2, P3). How it is computed is not found; do not verify it |
| `data` | The GSTR-2B data | object, required | primary (P1, P2, P3) |
| `data.gstin` | GSTIN of the receiver (the recipient) | string, 15 characters, regex `[0-9]{2}[a-zA-Z]{5}[0-9]{4}[a-zA-Z]{1}[1-9A-Za-z]{1}[Zz1-9A-Ja-j]{1}[0-9a-zA-Z]{1}` | primary (P2, P3) |
| `data.rtnprd` | Return period | string `MMYYYY`, regex `^((0[1-9]\|1[012])((19\|20)\d\d))$` | primary (P2, P3) |
| `data.version` | Version number of the format | string; sample `"1.0"` | primary (P1, P2, P3) |
| `data.gendt` | GSTR-2B generation date | string `DD-MM-YYYY` (schema regex validates the calendar date) | primary (P2, P3) |
| `data.fc` | File count, present when the data is split into files | number, minimum 0 | primary (P2, P3) |
| `data.itcsumm` | ITC summary | object | primary (P1, P3) |
| `data.cpsumm` | Supplier-wise summary | object | primary (P1, P3) |
| `data.docdata` | Document details | object | primary (P1, P3) |
| `data.docRejdata` | Documents rejected on IMS (v4.0 on) | object, same section shapes as `docdata` | primary (P1, P3, P4) |
| `data.cpSummRej` | Supplier-wise summary of rejected documents (v4.0 on) | object | primary (P1, P3, P4) |
| API wrapper `{"status_cd": 1 or 3, "data": {"chksum", "data"}}` | The API response around the payload. `status_cd` 3 means summaries only plus `fc`; documents are fetched per `file_num` | | primary (P3 ReadMe). Whether a portal download carries this wrapper: not found |
| Top-level shape of the portal-downloaded file | `{"chksum", "data": {...}}`, same as the API payload | | secondary only (S1) |

Numbers: every amount is a JSON number, schema `"type": "number"`, `maximum` 9999999999999.99, `multipleOf` 0.01; the attribute sheet calls them `Decimal(13,2)` (`Decimal(15, 2)` for the `decl*` fields). Read them as decimals, not floats (P2, P3). Dates: every date is a string `DD-MM-YYYY`. Periods: `MMYYYY`.

## 4. Document sections under `data.docdata`

| Section | Meaning | Supplier fields | Document list | Status and source |
|---|---|---|---|---|
| `b2b` | B2B invoices | `ctin`, `trdnm`, `supfildt`, `supprd` | `inv[]` | primary (P1, P2, P3) |
| `b2ba` | Amendments to B2B invoices | same | `inv[]` | primary (P1, P2, P3) |
| `cdnr` | Credit and debit notes from registered suppliers | same | `nt[]` | primary (P1, P2, P3) |
| `cdnra` | Amendments to credit and debit notes | same | `nt[]` | primary (P1, P2, P3) |
| `isd` | ITC received from an Input Service Distributor | `ctin`, `trdnm`, `supfildt` (GSTR-6 filing date), `supprd` (GSTR-6 period) | `doclist[]` | primary (P1, P2, P3) |
| `isda` | Amendments to ISD documents | same | `doclist[]` | primary (P1, P2, P3) |
| `impg` | Import of goods from overseas (bills of entry) | none | the section itself is the list | primary (P1, P2, P3) |
| `impgsez` | Import of goods from SEZ units | `ctin`, `trdnm` | `boe[]` | primary (P1, P2, P3) |
| `ecom`, `ecoma` | Documents reported by e-commerce operators, and amendments (v3.0 on) | `ctin`, `trdnm`, `supfildt`, `supprd` | `inv[]` | primary (P1, P3) |
| `itcrev` | ITC reversal (Rule 37A) records | nested `b2b`, `b2ba`, `cdnr`, `cdnra` | | primary (P1, P3) |

## 5. Per-document fields (`b2b`, `b2ba`, `cdnr`, `cdnra`)

`inv[]` for `b2b` and `b2ba`; `nt[]` for `cdnr` and `cdnra`. "Req" is the schema's `required` list in v4.5 (P2).

### Supplier level

| JSON path | Meaning | Type and format | Req | Status and source |
|---|---|---|---|---|
| `…[].ctin` | GSTIN of the supplier | string, 15 characters; schema `anyOf` the normal-taxpayer regex (as `data.gstin`) or the NRI regex `[0-9]{4}[a-zA-Z]{3}[0-9]{5}[N][R][0-9a-zA-Z]{1}` | yes | primary (P2, P3) |
| `…[].trdnm` | Trade or legal name of the supplier | string | no | primary (P2, P3) |
| `…[].supfildt` | Date the supplier filed GSTR-1 or GSTR-5 (GSTR-6 for ISD) | string `DD-MM-YYYY` | yes | primary (P2, P3) |
| `…[].supprd` | The supplier's filing period for GSTR-1 or GSTR-5 (GSTR-6 for ISD) | string `MMYYYY` | yes | primary (P2, P3) |

### Document level

| JSON path (b2b / cdnr) | Meaning | Type and format | Req | Status and source |
|---|---|---|---|---|
| `inv[].inum` / `nt[].ntnum` | Invoice number / note number | string, max 16, `^(?!0*$)[a-zA-Z0-9-/]+$` | yes | primary (P2, P3) |
| `inv[].typ` | Invoice type | enum `R`, `DE`, `SEWP`, `SEWOP`, `SEZNAO`, `SEZWPAO`, `SEZWOPAO`, `CBW`. Acronyms: `R` Regular, `DE` Deemed Export, `CBW` "Intra-State supplies attracting IGST"; the SEZ codes cover SEZ supplies for and not for authorised operations | yes | primary (P2, P3). The GSTN sample breaks this enum (SOURCES.md, P1) |
| `nt[].typ` | Note type | enum `C` (credit note), `D` (debit note) | yes | primary (P2, P3) |
| `nt[].suptyp` | Note supply type | enum `R`, `DE`, `SEWP`, `SEWOP`, `CBW` | no | primary (P2, P3) |
| `inv[].dt` / `nt[].dt` | Invoice or note date | string `DD-MM-YYYY` | yes | primary (P2, P3) |
| `inv[].val` / `nt[].val` | Invoice or note value | number, `Decimal(13,2)` | yes | primary (P2, P3) |
| `inv[].pos` / `nt[].pos` | Place of supply, a state code | string, 2 characters, `^(3[0-8]\|[12][0-9]\|0[1-9]\|9[67])$` | yes for invoices, no for notes | primary (P2, P3) |
| `inv[].rev` / `nt[].rev` | Supply attracts reverse charge | enum `Y`, `N` | yes for invoices, no for notes | primary (P2, P3) |
| `inv[].itcavl` / `nt[].itcavl` | ITC availability | enum `Y`, `N`, `T` (`T` = "ITC temporarily available") | yes | primary (P2, P3) |
| `inv[].rsn` / `nt[].rsn` | Reason for ITC unavailability | attribute sheet: enum `P` ("POS and supplier state are same but recipient state is different"), `C` ("Return filed post annual cut-off"); schema: free string. The GSTN sample also carries `""` | no | primary (P1, P2, P3) |
| `inv[].diffprcnt` / `nt[].diffprcnt` | Applicable % of tax rate | number enum `0.65`, `1` (0.65 means 65%) | no | primary (P2; P3 v1.0 to v3.0; dropped from the v4.x attribute sheet but still in the v4.x schema and sample) |
| `inv[].srctyp` / `nt[].srctyp` | Source type of IRN | string; sample `"e-Invoice"` | no | primary (P1, P3). Missing from the schema from v3.0 on (SOURCES.md, P2) |
| `inv[].irn` / `nt[].irn` | IRN number | string, 64 characters | no | primary (P1, P3) |
| `inv[].irngendate` / `nt[].irngendate` | IRN generation date | string `DD-MM-YYYY` | no | primary (P1, P3) |
| `inv[].txval` / `nt[].txval` | Total taxable value (v4.0 on) | number, `Decimal(13,2)` | attribute sheet: yes; schema: no | primary (P1, P2, P3, P4) |
| `inv[].igst`, `.cgst`, `.sgst`, `.cess` (and `nt[]`) | Total IGST, CGST, SGST, cess "as per invoice" (v4.0 on) | number, `Decimal(13,2)` | no | primary (P1, P2, P3, P4) |
| `inv[].imsStatus` / `nt[].imsStatus` | IMS status (v4.0 on) | enum `A`, `R`, `N` | no | primary (P1, P2, P3). Meaning of each value: not found |
| `nt[].itcRedReq`, `declIgst`, `declSgst`, `declCgst`, `declCess`, `remarks` | ITC reduction required, and amounts the taxpayer declared (v4.1 on; on `cdnr`, `b2ba`, `cdnra`) | `itcRedReq` enum `N`, `Y`; amounts `Decimal(15,2)`; `remarks` string (sheet says max 250, schema max 1000) | no | primary (P1, P2, P3, P4) |

Notes as GSTN shows them: the GSTN sample gives credit notes (`typ` `"C"`) with positive `val`, `txval` and tax amounts (P1). Whether a parser should treat them as negative is an accounting decision; no source states a sign convention.

### Amendment fields (`b2ba`, `cdnra`)

`b2ba` documents carry all the `b2b` fields above plus:

| JSON path | Meaning | Type and format | Req | Status and source |
|---|---|---|---|---|
| `b2ba[].inv[].oinum` | Original invoice number | string, max 16, same regex as `inum` | yes | primary (P2, P3) |
| `b2ba[].inv[].oidt` | Original invoice date | string `DD-MM-YYYY` | yes | primary (P2, P3) |
| `b2ba[].inv[].isITCRevAmd`, `cdnra[].nt[].isITCRevAmd` | "G-amd record or not" (v4.5) | enum `Y` | no | primary (P1, P2, P3) |
| `cdnra[].nt[].onttyp` | Original note type | enum `C`, `D` | yes | primary (P2, P3) |
| `cdnra[].nt[].ontnum` | Original note number | string, max 16 | yes | primary (P2, P3) |
| `cdnra[].nt[].ontdt` | Original note date | string `DD-MM-YYYY` | yes | primary (P2, P3) |

`cdnra` documents carry all the `cdnr` fields plus these three.

## 6. Item or rate level

| JSON path | Meaning | Type and format | Status and source |
|---|---|---|---|
| `inv[].items[]`, `nt[].items[]` | Item lines | array; required in v1.0 to v3.0; "removed" from v4.0 (release note), though the v4.x schema still declares it optional | primary (P2, P3, P4) |
| `items[].num` | Item number | number | primary (P2, P3 v1.0 to v3.0) |
| `items[].rt` | Tax rate | number, 0 to 999.9, `multipleOf` 0.01; sheet `Decimal(3,2)`; samples show `5`, `1`, sheet sample `12` | primary (P1, P2, P3 v1.0 to v3.0) |
| `items[].txval` | Taxable value | number, `Decimal(13,2)` | primary (P2, P3 v1.0 to v3.0) |
| `items[].igst`, `.cgst`, `.sgst`, `.cess` | Tax amounts | number, `Decimal(13,2)` | primary (P2, P3 v1.0 to v3.0) |
| Tax rate in a v4.x file | | not present. A rate can only be inferred from the amounts; no source says how | not found |

A parser should accept both shapes: document totals (v4.x) and item lines (v1.0 to v3.0). The v4.x schema's own non-standard `"anyof": ["items", "txval", "imsStatus"]` says the same (SOURCES.md, P2).

## 7. ISD and import sections (summary level)

| JSON path | Meaning | Type and format | Status and source |
|---|---|---|---|
| `isd[].doclist[].doctyp` | ISD document type | enum `ISDI` (ISD invoice), `ISDC` (ISD credit note) | primary (P2, P3) |
| `isd[].doclist[].docnum`, `.docdt` | ISD document number and date | string max 16; `DD-MM-YYYY` | primary (P2, P3) |
| `isd[].doclist[].oinvnum`, `.oinvdt` | Original invoice number and date | string max 16; `DD-MM-YYYY` | primary (P2, P3) |
| `isd[].doclist[].igst`, `.cgst`, `.sgst`, `.cess` | Tax amounts | number, `Decimal(13,2)` | primary (P2, P3) |
| `isd[].doclist[].itcelg` | Eligible for ITC | enum `Y`, `N` | primary (P2, P3) |
| `isda[].doclist[].odoctyp`, `.odocnum`, `.odocdt` | Original ISD document type, number, date | as above | primary (P2, P3) |
| `impg[].refdt` | ICEGATE reference date | `DD-MM-YYYY`, required | primary (P2, P3) |
| `impg[].recdt` | Date received in the GST System | `DD-MM-YYYY`, optional | primary (P2, P3) |
| `impg[].portcode` | Port code | string, `^[a-zA-Z0-9]+$`, max 6 | primary (P2, P3) |
| `impg[].boenum`, `.boedt` | Bill of entry number and date | string max 16; `DD-MM-YYYY` | primary (P2, P3) |
| `impg[].isamd` | Is amended | enum `Y`, `N` | primary (P2, P3) |
| `impg[].txval`, `.igst`, `.cess` | Taxable value, IGST, cess | number, required | primary (P2, P3) |
| `impg[].imsStatus`, `.amendType`, `.isReversal`, `.itcRedReq`, `.declIgst`, `.declCess` | IMS and amendment fields; first in the v4.2 sample, which also adds `cgst` and drops `recdt` | `amendType` `G` (GSTIN amendment) or `A` (value amendment) | primary (P1, P2, P3, P4) |
| `impgsez[].ctin`, `.trdnm`, `.boe[]` | SEZ supplier and its bills of entry (same fields as `impg`) | | primary (P1, P2, P3) |

## 8. Summaries

| JSON path | Meaning | Type and format | Status and source |
|---|---|---|---|
| `itcsumm.itcavl`, `.itcunavl`, `.itcrev`, `.itcRejected` | ITC available, not available, reversed (Rule 37A), rejected on IMS | objects | primary (P1, P3) |
| `itcsumm.<group>.nonrevsup`, `.isdsup`, `.revsup`, `.imports`, `.othersup` | Non-reverse-charge supplies, ISD supplies, reverse-charge supplies, imports, other supplies | objects with `igst`, `cgst`, `sgst`, `cess` totals and per-section children (for example `nonrevsup.b2b`, `imports.impg`, `othersup.cdnr`) | primary (P1, P2, P3) |
| `cpsumm.b2b[]`, `.b2ba[]`, `.cdnr[]`, `.cdnra[]`, `.isd[]`, `.isda[]`, `.impgsez[]`, `.ecom[]`, `.ecoma[]` | Supplier-wise totals | `ctin`, `trdnm`, `supprd`, `supfildt`, `ttldocs` (number), `txval`, `igst`, `cgst`, `sgst`, `cess`; `cdnr` adds `nttyp` (`C`, `D`); `isd` adds `doctyp`; `impgsez` has `portcode` | primary (P1, P2, P3) |
| Whether credit notes are subtracted in `itcsumm` and `cpsumm` | | | not found |

## 9. Gaps a parser must handle by refusing, not guessing

- The portal-downloaded file's exact wrapper (`{"chksum","data"}` versus bare `data` versus `{"status_cd","data"}`): secondary only.
- `data.version` values other than `"1.0"`: not found. The plan's rule "refuse unknown versions" can only key on `"1.0"`, and that value does not distinguish the pre-IMS and IMS shapes.
- `imsStatus` meanings: not found.
- `chksum` algorithm details: not found.
- Split files (`fc`, `status_cd` 3): documented for the API; how a portal download handles a large month is not found.
