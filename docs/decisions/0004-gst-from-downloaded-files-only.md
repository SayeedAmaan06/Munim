# 0004. GST from downloaded files only

- Status: accepted
- Date: 2026-12-01
- Source: the build plan (kept outside this repository), "Decisions and next steps", call 4

## Context

GST data such as GSTR-2B can be fetched through a paid GST API provider with a GSP
account and a portal login, or downloaded by the user from the portal as files.

## Decision

The GST tools read files the user downloaded from the portal. Munim does not log in to
the GST portal and needs no GSP account.

## Alternatives

- A paid GST API provider.

## Consequences

Nothing to license, no portal credentials to hold, and no network call for GST. The user
must download the files and keep them current. The parser must follow a published
format; see [0014](0014-gstr2b-parser-from-the-published-format.md).
