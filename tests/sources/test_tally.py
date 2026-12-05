from __future__ import annotations

from datetime import date

import httpx
import pytest
from lxml import etree

from munim.errors import SOURCE_INVALID, SOURCE_UNAVAILABLE, MunimError
from munim.sources.tally import NotAnExportRequestError, TallySource
from munim.tally.parse import parse_groups, parse_ledgers, parse_vouchers
from munim.tally.requests import collection_request
from tests.conftest import fixture

URL = "http://127.0.0.1:9000"
APRIL = (date(2025, 4, 1), date(2025, 4, 30))
COMPANY_XML = (
    b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DESC></DESC><DATA>"
    b"<COLLECTION>"
    b'<COMPANY NAME="Other Co"><ALTMSTID TYPE="Number"> 7</ALTMSTID><ALTVCHID> 9</ALTVCHID></COMPANY>'
    b'<COMPANY NAME="Acme"><ALTMSTID TYPE="Number"> 120</ALTMSTID>'
    b'<ALTVCHID TYPE="Number"> 3456</ALTVCHID></COMPANY>'
    b"</COLLECTION></DATA></BODY></ENVELOPE>"
)


def _respond(request: httpx.Request) -> httpx.Response:
    kind = etree.fromstring(request.content).findtext(".//COLLECTION/TYPE")
    names = {"Group": "groups.xml", "Ledger": "ledgers.xml", "Voucher": "vouchers.xml"}
    if kind == "Company":
        return httpx.Response(200, content=COMPANY_XML)
    return httpx.Response(200, content=fixture(names[str(kind)]))


def recording(start: date = APRIL[0], end: date = APRIL[1]) -> tuple[TallySource, list[bytes]]:
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.content)
        return _respond(request)

    source = TallySource(URL, "Acme", start, end, transport=httpx.MockTransport(handler))
    return source, seen


def _connect_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("Connection refused", request=request)


def test_every_request_sent_to_tally_is_an_export_and_nothing_else() -> None:
    source, seen = recording(date(2025, 2, 1), date(2025, 5, 31))
    source.load()
    source.sync_point()
    assert len(seen) == 2 + 4 + 1  # groups, ledgers, four months, the company counter
    for body in seen:
        root = etree.fromstring(body)
        assert root.tag == "ENVELOPE"
        requests = [el.text for el in root.iter("TALLYREQUEST")]
        assert requests == ["Export"]
        assert root.findtext("HEADER/TYPE") == "Collection"
        assert root.find(".//IMPORTDATA") is None


@pytest.mark.parametrize(
    "body",
    [
        b"<ENVELOPE><HEADER><TALLYREQUEST>Import</TALLYREQUEST></HEADER></ENVELOPE>",
        b"<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY>Export</BODY></ENVELOPE>",
        b"<ENVELOPE><HEADER><TALLYREQUEST> Export</TALLYREQUEST></HEADER></ENVELOPE>",
        b"<ENVELOPE><HEADER><TALLYREQUEST>Export</TALLYREQUEST><TALLYREQUEST>Import</TALLYREQUEST>"
        b"</HEADER></ENVELOPE>",
        b"<ENVELOPE><HEADER><TALLYREQUEST>Export</TALLYREQUEST></HEADER>"
        b"<BODY><TALLYREQUEST>Import</TALLYREQUEST></BODY></ENVELOPE>",
        b"<ENVELOPE><HEADER/></ENVELOPE>",
        b"<OTHER><HEADER><TALLYREQUEST>Export</TALLYREQUEST></HEADER></OTHER>",
        b"<ENVELOPE><BODY><TALLYREQUEST>Export</TALLYREQUEST></BODY></ENVELOPE>",
        b'<!DOCTYPE ENVELOPE [<!ENTITY r "Export">]>'
        b"<ENVELOPE><HEADER><TALLYREQUEST>&r;</TALLYREQUEST></HEADER></ENVELOPE>",
        b"<ENVELOPE><HEADER><TALLYREQUEST>Export</TALLYREQUEST></HEADER>",
        b"not xml at all",
    ],
)
def test_the_post_method_refuses_any_body_that_is_not_an_export(body: bytes) -> None:
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(200, content=b"<ENVELOPE/>")

    source = TallySource(URL, "Acme", *APRIL, transport=httpx.MockTransport(handler))
    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(NotAnExportRequestError),
    ):
        source._post(client, body)
    assert sent == []


def test_the_post_method_accepts_the_request_builders_export() -> None:
    source, seen = recording()
    with httpx.Client(transport=httpx.MockTransport(_respond)) as client:
        out = source._post(client, collection_request("Acme", "G", "Group", ("NAME",)))
    assert b"GROUP" in out
    assert seen == []  # the recording transport is not the one used here


def test_load_reads_groups_ledgers_and_vouchers() -> None:
    source, _ = recording()
    books = source.load()
    assert source.kind == "tally"
    assert books.company == "Acme"
    assert books.groups == parse_groups(fixture("groups.xml"))
    assert books.ledgers == parse_ledgers(fixture("ledgers.xml"))
    assert books.vouchers == parse_vouchers(fixture("vouchers.xml"))


def test_skipped_vouchers_are_counted_across_every_monthly_answer() -> None:
    source, _ = recording(date(2025, 4, 1), date(2025, 5, 31))  # two months, the same answer each
    assert source.skipped == {"cancelled": 0, "optional": 0, "deleted": 0}  # nothing loaded yet
    source.load()
    assert source.skipped == {"cancelled": 2, "optional": 2, "deleted": 0}


def test_one_voucher_request_per_month_with_the_month_dates() -> None:
    source, seen = recording(date(2025, 2, 1), date(2026, 3, 31))
    source.load()
    vouchers = [etree.fromstring(b) for b in seen if b"<TYPE>Voucher</TYPE>" in b]
    assert len(vouchers) == 14
    assert vouchers[0].findtext(".//SVFROMDATE") == "20250201"
    assert vouchers[-1].findtext(".//SVTODATE") == "20260331"
    assert all(v.findtext(".//SVCURRENTCOMPANY") == "Acme" for v in vouchers)


def test_unreachable_tally_names_host_port_and_the_setting_to_enable() -> None:
    source = TallySource(
        "http://192.168.1.20:9010", "Acme", *APRIL, transport=httpx.MockTransport(_connect_error)
    )
    with pytest.raises(MunimError) as info:
        source.load()
    err = info.value
    assert err.code == SOURCE_UNAVAILABLE
    assert "192.168.1.20" in err.message and "9010" in err.message
    assert "Exchange > Data Synchronization" in err.fix
    assert "TallyPrime act as" in err.fix and "9010" in err.fix


def test_a_timeout_is_unavailable_too() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    source = TallySource(URL, "Acme", *APRIL, transport=httpx.MockTransport(slow))
    with pytest.raises(MunimError) as info:
        source.sync_point()
    assert info.value.code == SOURCE_UNAVAILABLE


@pytest.mark.parametrize("status", [301, 404, 500])
def test_an_http_error_is_unavailable_and_names_the_status(status: int) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(status, content=b"secret body"))
    source = TallySource(URL, "Acme", *APRIL, transport=transport)
    with pytest.raises(MunimError) as info:
        source.load()
    assert info.value.code == SOURCE_UNAVAILABLE
    assert str(status) in info.value.message and "127.0.0.1:9000" in info.value.message
    assert "secret" not in info.value.message


def test_default_port_is_named_when_the_url_has_none() -> None:
    source = TallySource("http://tally.local", "Acme", *APRIL, transport=httpx.MockTransport(_connect_error))
    with pytest.raises(MunimError) as info:
        source.load()
    assert "tally.local:80" in info.value.message


def test_a_tally_error_is_reported_without_echoing_the_body() -> None:
    body = b"<ENVELOPE><LINEERROR>Could not set 'SVCurrentCompany' to 'Secret Co'</LINEERROR></ENVELOPE>"
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=body))
    source = TallySource(URL, "Acme", *APRIL, transport=transport)
    with pytest.raises(MunimError) as info:
        source.load()
    assert info.value.code == SOURCE_INVALID
    assert "Secret" not in info.value.message and "Secret" not in info.value.fix
    assert "groups" in info.value.message


def test_a_body_that_fails_to_decode_is_unavailable_not_a_raw_httpx_error() -> None:
    def bad_gzip(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=b"not gzip at all")

    source = TallySource(URL, "Acme", *APRIL, transport=httpx.MockTransport(bad_gzip))
    with pytest.raises(MunimError) as info:
        source.load()
    assert info.value.code == SOURCE_UNAVAILABLE and "DecodingError" in info.value.message


def test_an_answer_slower_than_the_overall_deadline_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("munim.sources.tally.MAX_ANSWER_SECONDS", -1.0)
    source, _ = recording()
    with pytest.raises(MunimError) as info:
        source.load()
    assert info.value.code == SOURCE_UNAVAILABLE and "seconds" in info.value.message


def test_an_answer_that_declares_entities_is_refused() -> None:
    body = b'<!DOCTYPE l [<!ENTITY a "x">]><ENVELOPE><GROUP NAME="&a;"/></ENVELOPE>'
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=body))
    with pytest.raises(MunimError) as info:
        TallySource(URL, "Acme", *APRIL, transport=transport).load()
    assert info.value.code == SOURCE_INVALID


def test_an_oversized_answer_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("munim.sources.tally.MAX_RESPONSE_BYTES", 100)
    source, _ = recording()
    with pytest.raises(MunimError) as info:
        source.load()
    assert info.value.code == SOURCE_INVALID


def test_sync_point_reads_the_alter_ids_of_the_named_company() -> None:
    source, seen = recording()
    assert source.sync_point() == "AltMstId=120;AltVchId=3456"
    root = etree.fromstring(seen[0])
    assert root.findtext(".//COLLECTION/TYPE") == "Company"
    assert root.findtext(".//FETCH") == "NAME,ALTMSTID,ALTVCHID"


@pytest.mark.parametrize(
    "body",
    [
        b"<ENVELOPE><COMPANY NAME='Other'><ALTMSTID>1</ALTMSTID><ALTVCHID>2</ALTVCHID></COMPANY></ENVELOPE>",
        b"<ENVELOPE><COMPANY NAME='Acme'><ALTMSTID>x</ALTMSTID><ALTVCHID>2</ALTVCHID></COMPANY></ENVELOPE>",
        b"<ENVELOPE><COMPANY NAME='Acme'><ALTMSTID>1</ALTMSTID></COMPANY></ENVELOPE>",
        b"<ENVELOPE></ENVELOPE>",
    ],
)
def test_sync_point_is_none_when_tally_gives_no_counter(body: bytes) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=body))
    assert TallySource(URL, "Acme", *APRIL, transport=transport).sync_point() is None


def test_the_company_name_can_be_given_as_a_child_element() -> None:
    body = (
        b"<ENVELOPE><COMPANY><NAME>Acme</NAME><ALTMSTID>5</ALTMSTID><ALTVCHID>6</ALTVCHID>"
        b"</COMPANY></ENVELOPE>"
    )
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=body))
    assert TallySource(URL, "Acme", *APRIL, transport=transport).sync_point() == "AltMstId=5;AltVchId=6"


def test_only_http_urls_are_accepted() -> None:
    with pytest.raises(ValueError, match="http"):
        TallySource("file:///etc/passwd", "Acme", *APRIL)
    with pytest.raises(ValueError, match="window"):
        TallySource(URL, "Acme", APRIL[1], APRIL[0])
