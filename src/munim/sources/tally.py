"""Live TallyPrime as a source of books, over Tally's XML HTTP server. It only ever exports.

Ported from tdscheck's ``TallyHttpSource``. Every POST goes through ``TallySource._post``, which
parses the body and refuses anything whose one ``<TALLYREQUEST>`` is not exactly ``Export``.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import date
from typing import Final, Literal, TypeVar

import httpx

from munim.books import Books, Voucher
from munim.errors import SOURCE_INVALID, SOURCE_UNAVAILABLE, MunimError
from munim.sources._skipped import added, no_skips
from munim.sources._xml import declares_entities, parse_strict
from munim.tally.parse import TallyError, clean_xml, parse_groups, parse_ledgers, parse_vouchers_counted
from munim.tally.requests import (
    GROUP_FETCH,
    LEDGER_FETCH,
    VOUCHER_FETCH,
    collection_request,
    month_ranges,
)

log = logging.getLogger("munim.sources.tally")
T = TypeVar("T")

DEFAULT_TIMEOUT_SECONDS: Final = 120.0
# The most one answer from Tally may hold. A month of vouchers for a large firm is tens of MB;
# 256 MiB leaves ample room while stopping an endless or hostile stream.
MAX_RESPONSE_BYTES: Final = 256 * 1024 * 1024
# The most one answer may take in all. The client timeout bounds each socket wait only, so a
# server that drips bytes slowly is cut off here instead.
MAX_ANSWER_SECONDS: Final = 600.0

# Tally's own help, "Pre-requisites for Integrations"
# (https://help.tallysolutions.com/pre-requisites-for-integrations/): "Go to Exchange > Data
# Synchronization", set "TallyPrime act as" to Server or Both, and set the Port (9000 by default).
_SETTING_FIX = (
    "Open TallyPrime, load the company, and in Exchange > Data Synchronization set "
    "'TallyPrime act as' to Server or Both with Port {port}."
)

# The company's alteration counters for masters ($AltMstId) and vouchers ($AltVchId), as the
# open-source tally-database-loader reads them for incremental sync: a Collection export of type
# Company that fetches "BooksFrom,AltMstId,AltVchId" (src/tally.mts, fetchTallyCompanyList, and
# updateLastAlterId; https://github.com/dhananjay1405/tally-database-loader, commit a23f193).
COMPANY_FETCH: Final = ("NAME", "ALTMSTID", "ALTVCHID")
_DIGITS = re.compile(r"[0-9]{1,20}")


class NotAnExportRequestError(Exception):
    """A bug: code tried to send Tally something other than an Export request."""


def is_export_request(body: bytes) -> bool:
    """True only for an ``ENVELOPE`` whose single ``TALLYREQUEST``, in ``HEADER``, is ``Export``."""
    root = parse_strict(body)
    if root is None or root.tag != "ENVELOPE":
        return False
    requests = list(root.iter("TALLYREQUEST"))
    if len(requests) != 1 or requests[0].getparent() is not root.find("HEADER"):
        return False
    only = requests[0]
    return len(only) == 0 and only.text == "Export"


class TallySource:
    """Reads one company from TallyPrime for a date window. Sends Export requests only."""

    def __init__(
        self,
        url: str,
        company: str,
        start: date,
        end: date,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        parsed = httpx.URL(url)
        if parsed.scheme not in ("http", "https") or not parsed.host:
            raise ValueError("the Tally URL must be an http or https URL with a host")
        if start > end:
            raise ValueError("the date window ends before it starts")
        self._url = parsed
        self._company = company
        self._start = start
        self._end = end
        self._timeout = timeout
        self._transport = transport
        self._skipped = no_skips()

    @property
    def kind(self) -> Literal["tally"]:
        return "tally"

    def load(self) -> Books:
        with self._client() as client:
            raw = self._export(client, "groups", "MunimGroups", "Group", GROUP_FETCH, None)
            groups = _parsed("groups", parse_groups, raw)
            raw = self._export(client, "ledgers", "MunimLedgers", "Ledger", LEDGER_FETCH, None)
            ledgers = _parsed("ledgers", parse_ledgers, raw)
            vouchers: list[Voucher] = []
            skipped = no_skips()
            for a, b in month_ranges(self._start, self._end):
                what = f"vouchers of {a:%Y-%m}"
                raw = self._export(client, what, "MunimVouchers", "Voucher", VOUCHER_FETCH, (a, b))
                month, month_skipped = _parsed(what, parse_vouchers_counted, raw)
                vouchers.extend(month)
                skipped = added(skipped, month_skipped)
        self._skipped = skipped
        return Books(company=self._company, groups=groups, ledgers=ledgers, vouchers=tuple(vouchers))

    @property
    def skipped(self) -> dict[str, int]:
        """Vouchers the last ``load`` left out, by reason, summed over every monthly answer."""
        return dict(self._skipped)

    def sync_point(self) -> str | None:
        """Tally's alteration counters for the company, as "AltMstId=<n>;AltVchId=<n>", or None."""
        with self._client() as client:
            raw = self._export(client, "company", "MunimCompany", "Company", COMPANY_FETCH, None)
        root = parse_strict(clean_xml(raw))
        if root is None:
            return None
        for el in root.iter("COMPANY"):
            name = (el.get("NAME") or el.findtext("NAME") or "").strip()
            if name != self._company:
                continue
            master = (el.findtext("ALTMSTID") or "").strip()
            voucher = (el.findtext("ALTVCHID") or "").strip()
            if _DIGITS.fullmatch(master) and _DIGITS.fullmatch(voucher):
                return f"AltMstId={master};AltVchId={voucher}"
        log.info("Tally gave no alteration counter for the company")
        return None

    def _client(self) -> httpx.Client:
        # trust_env=False: no proxy from the environment ever sees the books or the request.
        return httpx.Client(
            transport=self._transport, timeout=self._timeout, trust_env=False, follow_redirects=False
        )

    def _export(
        self,
        client: httpx.Client,
        what: str,
        name: str,
        tally_type: str,
        fetch: tuple[str, ...],
        window: tuple[date, date] | None,
    ) -> bytes:
        start, end = window if window is not None else (None, None)
        body = collection_request(self._company, name, tally_type, fetch, start, end)
        raw = self._post(client, body)
        if raw is None:
            raise MunimError(
                SOURCE_INVALID,
                f"Tally's answer to the {what} export was larger than {MAX_RESPONSE_BYTES} bytes.",
                "Export the books to a folder from TallyPrime and open them with the files source.",
            )
        return raw

    def _post(self, client: httpx.Client, body: bytes) -> bytes | None:
        """The only way this class talks to Tally. Refuses any body that is not an Export.

        Returns the answer, or None when it is larger than ``MAX_RESPONSE_BYTES``.
        """
        if not is_export_request(body):
            raise NotAnExportRequestError("refused to send Tally a request that is not an Export")
        headers = {"Content-Type": "text/xml; charset=utf-8"}
        try:
            with client.stream("POST", self._url, content=body, headers=headers) as resp:
                if not 200 <= resp.status_code < 300:
                    raise self._unavailable(f"it answered HTTP {resp.status_code}")
                return self._read_body(resp)
        # HTTPError covers transport, timeout, decoding and protocol errors; StreamError (a
        # RuntimeError) covers a body read twice or after close.
        except (httpx.HTTPError, httpx.StreamError) as exc:
            raise self._unavailable(f"the exchange failed ({type(exc).__name__})") from None

    def _read_body(self, resp: httpx.Response) -> bytes | None:
        """The answer, or None past ``MAX_RESPONSE_BYTES``; slower than the deadline is unavailable."""
        deadline = time.monotonic() + MAX_ANSWER_SECONDS
        chunks: list[bytes] = []
        size = 0
        for chunk in resp.iter_bytes():
            if time.monotonic() > deadline:
                raise self._unavailable(f"the answer took longer than {MAX_ANSWER_SECONDS:.0f} seconds")
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                return None
            chunks.append(chunk)
        return b"".join(chunks)

    def _unavailable(self, why: str) -> MunimError:
        host, port = self._url.host, self._port()
        shown = f"[{host}]" if ":" in host else host
        return MunimError(
            SOURCE_UNAVAILABLE,
            f"Tally could not be read at {shown}:{port} (host {host}, port {port}): {why}.",
            _SETTING_FIX.format(port=port),
        )

    def _port(self) -> int:
        if self._url.port is not None:
            return self._url.port
        return 443 if self._url.scheme == "https" else 80


def _parsed(what: str, parse: Callable[[bytes], T], raw: bytes) -> T:
    """``parse(raw)``, with a Tally error turned into a ``MunimError`` that echoes nothing from it."""
    try:
        if declares_entities(raw):
            raise TallyError("an answer from Tally declared XML entities")
        return parse(raw)
    except TallyError:
        raise MunimError(
            SOURCE_INVALID,
            f"Tally answered the {what} export with an error or with XML that could not be read.",
            "Check in TallyPrime that the company is open under exactly this name, then try again.",
        ) from None
