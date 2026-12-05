# GSTR-2B fixtures

Field meanings and sources: `docs/formats/gstr2b.md`. Source list: `SOURCES.md`.

## `official_sample.json`: built, not copied

This is **not** GSTN's sample reproduced. It is a minimal file built field by field from GSTN's published structure for "GSTR2B - Get All Details", API version v4.5 (attribute sheet and JSON schema, P2 and P3 in `SOURCES.md`).

Why not the GSTN sample itself:
- The GST Developer Portal states no licence for its files.
- The GSTN sample carries GSTINs that may be real (one passes the checksum).
- The GSTN sample breaks its own schema (two `typ` values outside the enum) and its amounts do not add up.

What it holds: one record each in `b2b`, `b2ba`, `cdnr` (a credit note), `cdnra`, `isd`, `impg` and `impgsez`, using only the mandatory fields plus the document-level tax totals. It leaves out every optional field whose meaning no source gives (`imsStatus`, `srctyp`, `irn`, `irngendate`, `diffprcnt`, the IMS reduction fields) and the summaries (`itcsumm`, `cpsumm`), whose sign convention for credit notes is not documented.

## `official_sample_items.json` and `official_sample_rejected.json` (added by A4)

- `official_sample_items.json`: the item-line shape (API v1.0 to v3.0). One `b2b` invoice and one `cdnr` credit note, each with `items[]` of `num`, `rt`, `txval`, `igst`, `cgst`, `sgst`, `cess` and no document-level totals. Built field by field from the primary rows of `docs/formats/gstr2b.md` (sections 3, 5 and 6). The rate `5` is the value GSTN's v1.0 to v3.0 samples show; it is sample data, not a statement of law.
- `official_sample_rejected.json`: the document-totals shape with `data.docRejdata` (v4.0 on), holding one `b2b` invoice and one `cdnr` credit note, beside one ordinary `b2b` invoice in `docdata`. Built from the primary rows of sections 3 and 5. `imsStatus` is left out: its values have no documented meaning.
- Both use the synthetic GSTINs of `official_sample.json` (valid check characters, see `fixtures/gstin/README.md`). `chksum` is a placeholder: no parser may verify it. Every `val` equals `txval` plus its taxes.

## `acme_2025_10.json` and `acme_2025_10.md`

A GSTR-2B for "Acme Traders" (`29ZZACM0001A1ZD`, Karnataka state code 29) for return period `102025` (October 2025). Same structure as `official_sample.json`.

- 12 documents from 6 suppliers: 11 invoices in `docdata.b2b` and 1 credit note in `docdata.cdnr`.
- 10 invoices are intrastate (CGST and SGST, place of supply `29`). One invoice is interstate (IGST): the supplier's GSTIN starts `06`, a state code that appears in GSTN's own sample.
- Rates 5% and 12%. Both appear in GSTN's published samples: `rt` 5 in the v1.0 to v3.0 sample payloads, `rt` 12 as the attribute sheet's sample value. They are sample data only. Nothing here says which rate applies to any goods in October 2025.
- The v4.x structure has no rate field, so the JSON carries only amounts. The rate is in `acme_2025_10.md`, for building matching purchase vouchers.
- `data.version` is `"1.0"` because that is the only value any GSTN source shows.
- `chksum` is the SHA-256 of the compact `data` object as written here. GSTN does not document the exact method, so a parser must not verify it.

## Checks run on 2026-12-01

- Both files pass the official v4.0, v4.1, v4.2, v4.3, v4.4 and v4.5 response schemas (a small validator run in the browser against the schema files on the portal). As expected, both fail the v1.0 and v3.0 schemas, which require item lines.
- Every GSTIN passes both the Kasauti and the FoodBooks check-digit implementations (see `fixtures/gstin/README.md`).
- Every document's `val` equals `txval` plus its taxes, to the paisa.

## What is still unverified

No real portal download was available. The structure is the API payload's; that the portal's "GENERATE JSON FILE TO DOWNLOAD" file has the same shape is shown only by a secondary source. Test the parser on one real, anonymised portal file before trusting it.
