# GSTIN check vectors

`vectors.json` is a byte-for-byte copy of the shared vector file from Kasauti. It is not edited.

| | |
|---|---|
| Source file | `tests/packs/gstin_vectors.json` in the Kasauti repository |
| Source commit | Kasauti `4a3d43f14bbcd6a172d7d52f0cb3bf932c9f610c` (last commit to touch the file; repo HEAD was `62657b292cfa34cd6dbd85319fe384eb947a4107`) |
| SHA-256 | `8fd70f43135fd5e2a5fb25e62f5ebd664ce6e073c7af7b5dc26675f9746b3f82` |
| Copied on | 2026-12-01 |
| Content | 22 vectors: 8 valid, 14 invalid. All GSTINs are synthetic. |

## The two implementations

Both are read-only references. Line numbers are at the commits named.

| | Kasauti (Python) | FoodBooks (TypeScript) |
|---|---|---|
| File | `src/kasauti/packs/extraction/checks.py` | `shared/lines.ts` |
| Commit | `62657b2` (working tree clean for this file) | commit `2389876`; last change to the file `9273e30` (2026-10-28). |
| Format check | line 17, `GSTIN_FORMAT` | line 90, `GSTIN_PATTERN` |
| Check character | lines 23-36, `gstin_check_char` | lines 91-101, `validGstin` |
| Entry point | lines 39-52, `gstin_problem` and `is_valid_gstin` | line 91, `validGstin` |

### The algorithm as both code it

1. **Format.** Both use the same pattern: `[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]`, 15 characters, upper case only.
   - Characters 1-2: the state code, two digits. Neither implementation checks the value against a list of states.
   - Characters 3-12: the embedded PAN, five letters, four digits, one letter. Neither implementation checks it further.
   - Character 13: the entity code, `1-9` or `A-Z` (not `0`).
   - Character 14: the letter `Z`.
   - Character 15: the check character.
2. **Character set.** `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ`. A character's value is its index: `0`-`9` are 0-9, `A`-`Z` are 10-35.
3. **Weights.** Over the first 14 characters, the weight is 1 for positions 1, 3, 5, ... and 2 for positions 2, 4, 6, ... (zero-based index even gives 1, odd gives 2).
4. **Sum.** For each character, `product = value * weight`, and the sum adds `product // 36 + product % 36`.
5. **Modulus.** 36. The check value is `(36 - sum % 36) % 36`, and the check character is the character at that index.

### Where they differ

FoodBooks normalises its input first: `(raw ?? '').trim().toUpperCase()`. Kasauti does not; it takes the string as given. So two vectors disagree:

| Vector | Expected in `vectors.json` | Kasauti | FoodBooks |
|---|---|---|---|
| `"29zzzzz0000z1zm"` (lower case) | invalid | invalid | **valid** |
| `" 29ZZZZZ0000Z1ZM"` (leading space) | invalid | invalid | **valid** |

The other 20 vectors agree. Both implementations were run over the file on 2026-12-01: Kasauti matched all 22 expected verdicts; FoodBooks matched 20.

The plan's acceptance line says Munim's verdicts must match FoodBooks' `validGstin` on a shared vector file. That cannot hold for these two vectors and the file as written. The lead should decide whether Munim normalises (FoodBooks) or rejects (Kasauti and the vector file).

## Synthetic GSTINs in the GSTR-2B fixtures

Every GSTIN in `fixtures/gstr2b/` was built with this algorithm and checked with both implementations. Each embeds a made-up PAN that starts `ZZ`. They were invented for these fixtures and were not looked up on any register.

| GSTIN | Used for |
|---|---|
| `29ZZSMP0001A1Z7` | recipient in `official_sample.json` |
| `29ZZSUP0002B1ZO` | supplier in `official_sample.json` |
| `29ZZISD0004D1Z8` | ISD in `official_sample.json` |
| `29ZZSEZ0005E1Z2` | SEZ supplier in `official_sample.json` |
| `29ZZACM0001A1ZD` | Acme Traders, recipient in `acme_2025_10.json` |
| `29ZZKPS0002B1Z3` | Kaveri Packaging Supplies |
| `29ZZHPT0003C1Z2` | Hebbal Paper Traders |
| `29ZZDOM0004D1ZC` | Deccan Office Mart |
| `29ZZTSS0005E1ZF` | Tungabhadra Steel Stores |
| `06ZZNLS0006F1Z4` | Northline Logistics Supplies (the interstate supplier) |
| `29ZZMCP0007G1ZG` | Malnad Cleaning Products |
