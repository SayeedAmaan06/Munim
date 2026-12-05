# GST state codes

`gstin_validate` returns the state code (the first two characters of a GSTIN) and **no state name**.

## Why no names

A state name may be given only from an official published list: the GSTN developer portal or CBIC. On 2026-12-01 none was reached:

- A web search for a state code list on `gst.gov.in`, `developer.gst.gov.in` and `cbic-gst.gov.in` returned only third-party pages (banks, accounting software vendors, tax blogs). None of them is a primary source, and none was used.
- `developer.gst.gov.in` refuses requests that do not come from a browser (`fixtures/gstr2b/SOURCES.md`, "Looked for and not found"), so its master data could not be read from this environment.

## What is sourced

Only the set of codes GSTN's GSTR-2B schema accepts as a place of supply, `^(3[0-8]|[12][0-9]|0[1-9]|9[67])$` (`docs/formats/gstr2b.md`, section 5, `pos`; P2 and P3 in `fixtures/gstr2b/SOURCES.md`). It gives codes, not names, and Munim does not use it to judge a GSTIN: neither reference implementation checks the state code against a list (`fixtures/gstin/README.md`).

## To add names

Read the official list in a browser on the GSTN developer portal or the CBIC site, record its URL, publisher, date and SHA-256 here, and add the table with the source beside it.
