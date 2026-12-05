# Tally XML export format

This is the list of XML tags `munim.tally.parse` reads and the ACME fixture writes. Every tag
names its source. Nothing here comes from memory. Where no source shows a fact, the row says so,
and the parser does not read it.

## 1. Sources

Best first. The release column says which Tally release a source describes.

| Code | Source | Release it describes | Read on |
|---|---|---|---|
| T1 | Tally Help, "Sample XML", <https://help.tallysolutions.com/sample-xml/>, last updated 22 Aug 2025. Field tables and import samples for masters and vouchers, and an error response | TallyPrime; the page names no release (the site banner announces 7.2) | 2026-12-01 |
| T2 | Tally Help, "Integration using XML", <https://help.tallysolutions.com/xml-integration/>, last updated 25 Aug 2025. Envelope, header, body; a voucher sample with `PARTYLEDGERNAME` | TallyPrime; no release named | 2026-12-01 |
| T3 | Tally Developer Reference, "What are the schema changes in Release 3.0?", <https://help.tallysolutions.com/developer-reference/tdl-enhancements-tally-prime/what-are-the-changes-in-xml-tags/>, last updated 27 Nov 2023. A table of object type, **storage name** and data type, "most of these changes are related to GST details" | TallyPrime Release 3.0 and later | 2026-12-01 |
| T4 | Tally Developer Reference, "How to customise voucher and invoice using TDL", <https://help.tallysolutions.com/developer-reference/tally-definition-language/how-to-customise-voucher-and-invoice-using-tdl/>, last updated 27 Aug 2021. Names the voucher base methods "Voucher Number, Date, Reference, Narration" | TallyPrime; no release named | 2026-12-01 |
| T5 | Tally Help, "Set up tax ledgers for GST", <https://help.tallysolutions.com/set-up-tax-ledgers-for-gst/>, last updated 1 Sep 2026. A tax ledger's Tax type is "Central, State, or Integrated Tax" | TallyPrime; no release named | 2026-12-01 |
| F1 | Recorded exports in `fixtures/tally/` (`groups.xml`, `ledgers.xml`, `vouchers.xml`, `vouchers_invoice_mode.xml`) | not recorded | in the repository |
| S1 | **Secondary.** `dhananjay1405/tally-database-loader`, commit `a23f19362723008562739ebdfeacdb89f9a63eef` (2026-11-01): `tally-export-config.yaml` (the Tally fields it fetches) and `src/tally.mts` (how it reads dates and quantities). Its README says Tally.ERP 9 support was removed | TallyPrime; no release pinned | 2026-12-01 |

### Storage names and XML tags

T3 lists **storage names** (TDL method names such as `PartyGSTIN`, `Led GST Reg Details`), not
XML tags. The sources show one consistent rule between the two, and this document uses it only
where a storage name has no tag shown elsewhere:

> The XML tag is the storage name in capitals with the spaces removed. A repeated (aggregate or
> collection) storage gets `.LIST` after it.

Evidence for the rule: T3 storage `PartyGSTIN` on Ledger is tag `PARTYGSTIN` in F1 `ledgers.xml`;
T3 aggregate `Led GST Reg Details` with member `GSTIN` is `LEDGSTREGDETAILS.LIST` / `GSTIN` in F1;
S1 fetches `AllLedgerEntries` and `AllInventoryEntries`, which are `ALLLEDGERENTRIES.LIST` and
`ALLINVENTORYENTRIES.LIST` in T1 and F1; T1 writes the `Name` list of a master as `NAME.LIST`.

Rows that rest on this rule say "T3 + rule".

### Release differences

T3 says TallyPrime Release 3.0 changed where GST details are stored. On a voucher's inventory
entries and ledger entries it lists, for 3.0, `GSTHSNName` (String), `GSTHSNDescription`
(String) and the aggregate `Rate Details` with `GstRateDutyHead` (String) and `GstRate` (Number).
**No source shows where an earlier release (TallyPrime 1.x or 2.x, Tally.ERP 9) puts the HSN code
or the rate on a voucher line.** So the parser reads those two only from the 3.0 location, and
leaves `hsn` and `gst_rate` None on an export from an earlier release. On the stock item master
the HSN code sits under `GstDetails` (S1 reads `StockItem.GstDetails.StateWiseDetails.RateDetails`
with `HsnCode`) and, from 3.0, under `HSN Details` (T3). Munim's export folder has no stock item
file, so the parser does not read the stock item master at all.

## 2. Tag table

`Path` is the parent chain inside `<ENVELOPE><BODY><DATA><COLLECTION>`. `Use` says whether
`munim.tally.parse` reads the tag ("read") or only the ACME generator writes it ("written").
Every element in every file under `fixtures/tally/` and `fixtures/acme/` appears here; a test
(`tests/tally/test_format_doc.py`) holds both this and the parser's own tag constants to it.

| Tag | Path | Holds | Format | Source | Use |
|---|---|---|---|---|---|
| `ENVELOPE` | (root) | the message | element | T2, F1 | written (the parser searches the whole tree) |
| `HEADER` | `ENVELOPE` | version and status | element | T2, F1 | written |
| `VERSION` | `ENVELOPE/HEADER` | message format version | `1` | T2, F1 | written |
| `STATUS` | `ENVELOPE/HEADER` | 1 success, 0 failure | digit | T2, F1 | written |
| `BODY` | `ENVELOPE` | description and data | element | T2, F1 | written |
| `DESC` | `ENVELOPE/BODY` | request description, empty in a response | element | T2, F1 | written |
| `DATA` | `ENVELOPE/BODY` | the returned records | element | T2, F1 | written |
| `COLLECTION` | `ENVELOPE/BODY/DATA` | the exported collection | element | F1 | written |
| `LINEERROR` | anywhere in the response | Tally's error text | text | T1 ("Voucher totals do not match!") | read: any one raises `TallyError` |
| `GROUP` | `COLLECTION` | one group master; name in attribute `NAME` | element | F1 | read |
| `LEDGER` | `COLLECTION` | one ledger master; name in attribute `NAME` | element | F1, T3 (object Ledger) | read |
| `NAME.LIST` | `GROUP`, `LEDGER` | a master's names when the `NAME` attribute is empty | list | T1 | read |
| `NAME` | `NAME.LIST`, or the master | a name | text | T1, S1 (`Name`) | read |
| `PARENT` | `GROUP`, `LEDGER` | parent group; Tally writes `&#4; Primary` for the root | text | F1, S1 (`Parent`) | read |
| `INCOMETAXNUMBER` | `LEDGER` | the party's PAN | text, upper-cased by the parser | F1, S1 (`IncomeTaxNumber` as `it_pan`) | read |
| `PARTYGSTIN` | `LEDGER` | the party's GSTIN (older location) | 15 characters | F1, T3 (Ledger→LedMulti Address List `PartyGSTIN`), S1 (`PartyGSTIN`) | read |
| `LEDGSTREGDETAILS.LIST` | `LEDGER` | dated GST registrations; the last one wins | list | F1, T3 (Ledger→`Led GST Reg Details`, aggregate), S1 (`LedGSTRegDetails[Last].GSTIN`) | read |
| `APPLICABLEFROM` | `LEDGER/LEDGSTREGDETAILS.LIST` | registration effective date | YYYYMMDD | F1, T3 (`Applicable From`, Date) | written |
| `GSTREGISTRATIONTYPE` | `LEDGER/LEDGSTREGDETAILS.LIST` | e.g. `Regular` | text | F1, T3 (`GSTRegistrationType`) | written |
| `GSTIN` | `LEDGER/LEDGSTREGDETAILS.LIST` | the party's GSTIN (3.0 location) | 15 characters | F1, T3 (`GSTIN`, String) | read |
| `GSTDUTYHEAD` | `LEDGER` | a tax ledger's duty head | text, kept as written | T3 + rule (Ledger `GSTDutyHead`, String, 3.0), S1 (`Gstdutyhead` as `gst_duty_head`) | read |
| `VOUCHER` | `COLLECTION` | one voucher; attributes `REMOTEID`, `VCHTYPE`, `ACTION` | element | T1, F1 | read |
| `DATE` | `VOUCHER` | voucher date | YYYYMMDD ("Uni date in format of yyyymmdd", T1) | T1, F1 | read |
| `GUID` | `VOUCHER` | Tally's unique id | text | F1, S1 (`Guid`) | read |
| `VOUCHERTYPENAME` | `VOUCHER` | voucher type, e.g. `Purchase`, `Debit Note` | text | T1, F1 | read |
| `VOUCHERNUMBER` | `VOUCHER` | voucher number | text | T1, F1 | read |
| `NARRATION` | `VOUCHER` | narration | text | F1, S1 (`Narration`) | read |
| `ISCANCELLED` | `VOUCHER` | cancelled voucher | `Yes` / `No` | F1, S1 (filter `NOT $IsCancelled`) | read: `Yes` skips |
| `ISOPTIONAL` | `VOUCHER` | optional voucher | `Yes` / `No` | F1, S1 (filter `NOT $IsOptional`) | read: `Yes` skips |
| `ISDELETED` | `VOUCHER` | deleted voucher | `Yes` / `No` | **not found**; kept from the ported parser, see section 4 | read: `Yes` skips |
| `ISINVOICE` | `VOUCHER` | recorded in invoice mode | `Yes` / `No` | T1 | written |
| `REFERENCE` | `VOUCHER` | the supplier's invoice number | text | T4 (base method "Reference"), S1 (`Reference` as `reference_number`) | read |
| `REFERENCEDATE` | `VOUCHER` | the supplier's invoice date | YYYYMMDD: S1 reads it as a Date and parses a raw Date as 8 characters YYYYMMDD; T1 gives the Date format | S1 (`ReferenceDate` as `reference_date`), T1 (Date format) | read |
| `PARTYLEDGERNAME` | `VOUCHER` | the party ledger | text | T2 (sample), S1 (`PartyLedgerName` as `party_name`) | read |
| `PARTYGSTIN` | `VOUCHER` | the party's GSTIN as on the voucher | 15 characters | T3 + rule (Voucher `PartyGSTIN`, String, 3.0) | read |
| `PLACEOFSUPPLY` | `VOUCHER` | place of supply | text, kept as written. No source shows what TallyPrime writes; the ACME fixture writes the state name | T3 + rule (Voucher `PlaceOfSupply`, String, 3.0), S1 (`PlaceOfSupply`) | read |
| `CMPGSTIN` | `VOUCHER` | the company's own GSTIN on the voucher | 15 characters | T3 + rule (Voucher `CMPGSTIN`, String, 3.0) | written |
| `ALLLEDGERENTRIES.LIST` | `VOUCHER` | the full list of ledger lines | list | T1, F1, S1 (`AllLedgerEntries`) | read |
| `LEDGERENTRIES.LIST` | `VOUCHER` | ledger lines of an invoice-mode voucher; read only when `ALLLEDGERENTRIES.LIST` is absent | list | T1, F1 | read |
| `LEDGERNAME` | `*LEDGERENTRIES.LIST`, `ACCOUNTINGALLOCATIONS.LIST` | ledger | text | T1, F1 | read |
| `ISDEEMEDPOSITIVE` | ledger, inventory and allocation lines | `Yes` on a debit | `Yes` / `No` | T1, F1 | written (the parser takes the side from the sign of `AMOUNT`) |
| `AMOUNT` | ledger, inventory and allocation lines | amount; **negative is a debit** | decimal, optional thousands commas, optional currency prefix or `... = ₹x` forex form | T1, F1 | read |
| `ALLINVENTORYENTRIES.LIST` | `VOUCHER` | stock lines | list | T1, F1, S1 (`AllInventoryEntries`) | read |
| `INVENTORYENTRIES.LIST` | `VOUCHER` | stock lines; read only when `ALLINVENTORYENTRIES.LIST` is absent | list | T3 + rule (`Voucher->InventoryEntries`) | read |
| `STOCKITEMNAME` | `*INVENTORYENTRIES.LIST` | stock item | text | T1, F1, S1 (`StockItemName`) | read |
| `ACTUALQTY` | `*INVENTORYENTRIES.LIST` | quantity received or sent | number, space, unit, e.g. `" 1 nos"` (T1) | T1, S1 (`ActualQty`) | read when `BILLEDQTY` is absent |
| `BILLEDQTY` | `*INVENTORYENTRIES.LIST` | quantity billed | as `ACTUALQTY` | T1 | read |
| `GSTHSNNAME` | `*INVENTORYENTRIES.LIST` | the line's HSN/SAC code | text | T3 + rule (`GSTHSNName`, String, 3.0; T3 lists `GSTHSNDescription` separately) | read |
| `RATEDETAILS.LIST` | `*INVENTORYENTRIES.LIST` | one row per duty head | list | T3 + rule (`Rate Details`, aggregate, 3.0) | read |
| `GSTRATEDUTYHEAD` | `*INVENTORYENTRIES.LIST/RATEDETAILS.LIST` | the duty head of this row | text | T3 + rule (`GstRateDutyHead`, String) | read |
| `GSTRATE` | `*INVENTORYENTRIES.LIST/RATEDETAILS.LIST` | the rate in percent | number (T3: Number) | T3 + rule (`GstRate`, Number) | read |
| `ACCOUNTINGALLOCATIONS.LIST` | `*INVENTORYENTRIES.LIST` | the ledger a stock line posts to | list | T1, F1 | read |

### Attributes

| Attribute | On | Holds | Source | Use |
|---|---|---|---|---|
| `NAME` | `GROUP`, `LEDGER` | the master's name | F1 | read |
| `RESERVEDNAME` | `GROUP`, `LEDGER` | Tally's internal name of a predefined master | F1 | not read |
| `REMOTEID` | `VOUCHER` | the voucher's id when `GUID` is missing | F1 | read |
| `VCHTYPE` | `VOUCHER` | voucher type when `VOUCHERTYPENAME` is missing | T1, F1 | read |
| `ACTION` | `VOUCHER` | `Create` | T1, F1 | not read |

## 3. How each `books.py` field is read

| Field | Read from | When the tag is absent |
|---|---|---|
| `Voucher.reference` | `REFERENCE`, stripped | `""` |
| `Voucher.reference_date` | `REFERENCEDATE`, YYYYMMDD. Anything else raises `TallyError` naming the voucher | None |
| `Voucher.party_ledger` | `PARTYLEDGERNAME`, stripped | `""` |
| `Voucher.party_gstin` | `PARTYGSTIN` on the voucher, stripped and upper-cased | None. The parser does not copy the ledger's GSTIN onto the voucher |
| `Voucher.place_of_supply` | `PLACEOFSUPPLY`, stripped, kept as written | `""` |
| `Voucher.inventory` | one `InventoryLine` per `ALLINVENTORYENTRIES.LIST` (or, when there is none, `INVENTORYENTRIES.LIST`) with a `STOCKITEMNAME` | `()`. An accounting-mode voucher has none: HSN and rate on its ledger lines (T3 lists `GSTHSNName` and `Rate Details` on ledger entries too) are **not read in v0.1** |
| `InventoryLine.item` | `STOCKITEMNAME` | line skipped (as the parser already skips a ledger line with no ledger) |
| `InventoryLine.amount` | `AMOUNT`, read exactly like a ledger line's amount (a plain decimal, quantised to 0.01, at most `MAX_AMOUNT`), and always made positive, as `books.py` says. The side of the document is on the ledger lines and in `Voucher.vtype`; consumers take the sign from the ledger entries, never from the voucher type's name, which users rename. A zero amount is kept. An empty, malformed, exponent-form or too-large amount raises `TallyError` naming the voucher and the line number | not applicable: a named line with no `AMOUNT` raises |
| `InventoryLine.quantity`, `.unit` | `BILLEDQTY`, else `ACTUALQTY`: the text is split at the first run of spaces after the number (as S1 does); thousands commas are dropped from the number, as for amounts (no source shows Tally writing them in a quantity); the number is made positive (S1 gives the direction by `ISDEEMEDPOSITIVE`, not by the quantity); the rest, cut at the first `=` (an alternate-unit form such as `10 Nos = 2 Box`, not shown by any source) and stripped, is the unit. A first word that is not a number leaves both None for that line, since a quantity is not money; an exponent, a non-finite value or one above `MAX_QUANTITY` raises `TallyError` | None, None. A number with no unit gives unit None |
| `InventoryLine.hsn` | `GSTHSNNAME`, stripped (Release 3.0 location) | None |
| `InventoryLine.gst_rate` | `GSTRATE` of every `RATEDETAILS.LIST` row whose `GSTRATEDUTYHEAD` is `IGST` or `Integrated Tax` (any case). Rows with an empty `GSTRATE` are passed over. A malformed, negative, exponent-form or above-100 rate, or two such rows that disagree, raise `TallyError` | None (also when no row has that duty head) |
| `Ledger.gst_duty_head` | `GSTDUTYHEAD`, stripped, kept as written | None |

Lines and skipped vouchers:

- A ledger line (or accounting allocation) with a non-zero `AMOUNT` but no `LEDGERNAME`, and a
  stock line with a non-zero `AMOUNT` but no `STOCKITEMNAME`, raise `TallyError` naming the voucher
  and the line number: dropping them would leave the voucher unbalanced. A line with neither a name
  nor a non-zero amount is skipped.
- Vouchers with `ISCANCELLED`, `ISOPTIONAL` or `ISDELETED` set to `Yes` are left out.
  `parse_vouchers_counted(raw)` returns `(vouchers, skipped)`, where `skipped` is
  `{"cancelled": n, "optional": n, "deleted": n}` (the first matching flag in that order wins).
  `parse_vouchers(raw)` returns the vouchers alone.

## 4. Gaps

- **Duty-head values.** No source shows the exact text Tally writes in `GSTDUTYHEAD` or
  `GSTRATEDUTYHEAD`. T5 shows the user-facing Tax type names "Central", "State" and "Integrated
  Tax"; `books.py` names the ledger values "CGST", "SGST/UTGST", "IGST" and "Cess". So the parser
  keeps `GSTDUTYHEAD` as written, and picks the integrated rate row by either spelling. The ACME
  fixture writes the `books.py` spellings. Check against one real TallyPrime 3.x export.
- **HSN and rate before Release 3.0.** Not found on a voucher line; left None (section 1).
- **Place of supply text.** T3 gives the type (String) only. Kept as written.
- **`REFERENCEDATE` rests on a secondary source.** S1 reads `ReferenceDate` as a Date; T1 gives
  the Date format; T4 names only `Reference`, and T3 lists neither. No primary source shows
  the tag.
- **HSN and rate on accounting-mode ledger lines.** T3 places `GSTHSNName` and `Rate Details`
  on ledger entries as well as inventory entries. They are not read in v0.1 (lead ruling), so a
  service invoice in accounting mode contributes nothing to an HSN summary.
- **`ISDELETED`.** No source found. The ported parser already skipped a voucher with
  `ISDELETED` Yes, and the brief requires existing behaviour to stay, so the check stays.
- **Company GSTIN on the company master.** Not read: the export folder has no company file. T3
  places it on the voucher as `CMPGSTIN`, which the ACME fixture writes.
- **No recorded export shows the GST tags.** The F1 exports predate this work and carry none of
  the 3.0 GST tags; `fixtures/tally/vouchers_gst.xml` is hand-built in the shape this document
  describes, not recorded from Tally.

## 5. How the body is read

- **Encoding.** A UTF-8 byte-order mark means UTF-8. A UTF-16 mark (either order) means UTF-16.
  With no mark, a zero second byte means UTF-16 little-endian, and a zero first byte means UTF-16
  big-endian. Anything else is read as UTF-8. Decoding is strict, with no fallback: a body that is
  not valid in the chosen encoding raises `TallyError`. A replaced byte could silently change a
  party name or an amount.
- **Characters.** Characters that XML 1.0 forbids are dropped, along with numeric references to
  them (Tally writes `&#4;` before "Primary", F1). A numeric reference with more than 8
  significant digits cannot name a legal character, so it is dropped too.
- **Declarations.** A body with a `DOCTYPE` or `ENTITY` declaration is refused with `TallyError`.
  libxml2 expands internal entities in attribute values even with entity resolution off, and no
  source shows Tally writing a declaration. The parser runs with DTD loading, network access,
  entity resolution and `huge_tree` all off.
- **Numbers.** An amount must be a plain ASCII decimal: at most 24 digits before the point and
  12 after it, no exponent, no underscore. It is quantised to 0.01 and must not exceed
  `MAX_AMOUNT`. A minus sign counts wherever it stands: before the amount, after a currency
  symbol or code (`₹-5.00`), or after the `=` of a forex amount.
- **Dates.** `DATE` and `REFERENCEDATE` must be exactly eight ASCII digits, YYYYMMDD, naming a real
  day. (The old `strptime` reading also accepted a one-digit month or day, which no source shows.)
- **Streaming.** `vouchers.xml` is read one `VOUCHER` at a time with `lxml.etree.iterparse`, and
  each voucher is freed once it has been read. Errors keep the same precedence as a whole-tree parse:
  malformed XML first, then any `LINEERROR`, then the first bad voucher.
