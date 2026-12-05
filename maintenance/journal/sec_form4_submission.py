"""Read Form 4 transaction rows from a saved EDGAR complete submission."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .research_bundle_check import _check_digest, _date, _digest, _json_bytes
from .sec_form4_evidence import (
    MAX_SOURCE_BYTES,
    _ACCESSION,
    _form4_source,
    _indexed_cik,
    _with_offset,
)

_TABLES = (
    ("nonDerivativeTable", "nonDerivativeTransaction", "non_derivative"),
    ("derivativeTable", "derivativeTransaction", "derivative"),
)


def _one(pattern: str, text: str, label: str) -> str:
    matches = re.findall(pattern, text)
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {label}")
    return matches[0]


def _header_field(header: str, label: str) -> str:
    return _one(
        rf"(?m)^[ \t]*{re.escape(label)}:[ \t]*([^\r\n]+)$",
        header,
        label,
    ).strip()


def _leaf(node: ElementTree.Element, path: str) -> str | None:
    fields = node.findall(path)
    if len(fields) > 1 or (fields and len(fields[0])):
        raise ValueError(f"ambiguous Form 4 XML field: {path}")
    return ((fields[0].text or "").strip() or None) if fields else None


def _decimal_text(node: ElementTree.Element, path: str) -> str | None:
    value = _leaf(node, path)
    if value is not None and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(f"invalid decimal in Form 4 XML field: {path}")
    return value


def _transaction(node: ElementTree.Element, table: str, row: int) -> dict[str, Any]:
    date = _leaf(node, "transactionDate/value")
    code = _leaf(node, "transactionCoding/transactionCode")
    side = _leaf(node, "transactionAmounts/transactionAcquiredDisposedCode/value")
    ownership = _leaf(node, "ownershipNature/directOrIndirectOwnership/value")
    if code is None or not re.fullmatch(r"[A-Z]", code):
        raise ValueError("invalid Form 4 transaction code")
    if side not in (None, "A", "D") or ownership not in (None, "D", "I"):
        raise ValueError("invalid Form 4 transaction direction or ownership code")
    return {
        "table": table,
        "row": row,
        "transaction_date": _date(date).isoformat() if date is not None else None,
        "transaction_code": code,
        "security_title": _leaf(node, "securityTitle/value"),
        "shares": _decimal_text(node, "transactionAmounts/transactionShares/value"),
        "price_per_share": _decimal_text(
            node, "transactionAmounts/transactionPricePerShare/value"
        ),
        "acquired_disposed": side,
        "ownership": ownership,
        "footnote_ids": list(
            dict.fromkeys(
                item.attrib["id"]
                for item in node.iter("footnoteId")
                if item.attrib.get("id")
            )
        ),
    }


def _ownership_document(text: str, form: str) -> ElementTree.Element:
    documents = re.findall(
        r"(?ms)^<DOCUMENT>[^\S\n]*\n(.*?)^</DOCUMENT>[^\S\n]*$", text
    )
    matching = []
    for document in documents:
        prefix = re.split(r"(?m)^<TEXT>[ \t]*\r?$", document, maxsplit=1)[0]
        if re.search(rf"(?m)^<TYPE>[ \t]*{re.escape(form)}[ \t]*\r?$", prefix):
            matching.append(document)
    if len(matching) != 1:
        raise ValueError(
            "expected exactly one document matching the Form 4 submission type"
        )
    xml = _one(
        r"(?is)<XML>\s*(.*?)\s*</XML>",
        matching[0],
        "Form 4 ownership XML block",
    )
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.IGNORECASE):
        raise ValueError(
            "XML declarations for DTDs or entities are outside the Form 4 contract"
        )
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise ValueError("invalid Form 4 ownership XML") from None
    if root.tag != "ownershipDocument" or _leaf(root, "documentType") != form:
        raise ValueError(
            "Form 4 XML document type disagrees with the submission header"
        )
    return root


def build_form4_submission_receipt(
    submission: str | Path,
    *,
    issuer_cik: str,
    accession: str,
    retrieved_at: str,
    expected_sha256: str | None = None,
    as_of: str | None = None,
    retrieved_from: str | None = None,
) -> dict[str, Any]:
    """Bind the original text, header, and reported issuer before extracting rows."""
    cik = _indexed_cik(issuer_cik)
    if not _ACCESSION.fullmatch(accession):
        raise ValueError("invalid accession number")
    retrieval = _with_offset(retrieved_at, "retrieval time")
    cutoff = _with_offset(as_of, "research cutoff") if as_of is not None else None
    if expected_sha256 is not None:
        _check_digest(expected_sha256)
    with Path(submission).open("rb") as stream:
        raw = stream.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("SEC complete submission exceeds its byte limit")
    sha256 = _digest(raw)
    if expected_sha256 is not None and sha256 != expected_sha256:
        raise ValueError("SEC complete submission SHA256 mismatch")
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    header = _one(
        r"(?ms)^<SEC-HEADER>[^\n]*\n(.*?)^</SEC-HEADER>[ \t]*$", text, "SEC header"
    )
    if _header_field(header, "ACCESSION NUMBER") != accession:
        raise ValueError(
            "submission header accession does not match the requested accession"
        )
    form = _header_field(header, "CONFORMED SUBMISSION TYPE")
    if form not in ("4", "4/A"):
        raise ValueError("complete submission is not Form 4 or Form 4/A")
    filed = _header_field(header, "FILED AS OF DATE")
    if not re.fullmatch(r"[0-9]{8}", filed):
        raise ValueError("invalid filing date in the submission header")
    filing_date = datetime.strptime(filed, "%Y%m%d").date().isoformat()
    accepted = _one(
        r"(?m)^<ACCEPTANCE-DATETIME>([0-9]{14})[ \t]*$", header, "EDGAR acceptance"
    )
    accepted_local = datetime.strptime(accepted, "%Y%m%d%H%M%S").isoformat()
    ownership = _ownership_document(text, form)
    issuers = ownership.findall("issuer")
    if len(issuers) != 1:
        raise ValueError("expected exactly one issuer in the Form 4 XML")
    issuer = issuers[0]
    if _indexed_cik(_leaf(issuer, "issuerCik")) != cik:
        raise ValueError("XML issuer CIK does not match the requested issuer CIK")
    period = _date(_leaf(ownership, "periodOfReport")).isoformat()
    if _header_field(header, "CONFORMED PERIOD OF REPORT") != period.replace("-", ""):
        raise ValueError(
            "period of report differs between the submission header and XML"
        )
    transactions = []
    for table_tag, row_tag, table_kind in _TABLES:
        tables = ownership.findall(table_tag)
        if len(tables) > 1:
            raise ValueError(f"multiple Form 4 XML tables for {table_kind}")
        if tables:
            transactions.extend(
                _transaction(node, table_kind, index)
                for index, node in enumerate(tables[0].findall(row_tag), start=1)
            )
    return {
        "schema_version": 1,
        "kind": "sec_form4_complete_submission",
        "issuer_cik": cik,
        "reported_issuer_ticker": _leaf(issuer, "issuerTradingSymbol"),
        "accession_number": accession,
        "form": form,
        "filing_date": filing_date,
        "period_of_report": period,
        "edgar_accepted_at_local": accepted_local,
        "edgar_acceptance_offset": None,
        "first_public_at": None,
        "retrieved_at": retrieved_at,
        "retrieval_evidence": "caller_recorded",
        "as_of": as_of,
        "retrieved_by_cutoff": retrieval <= cutoff if cutoff is not None else None,
        "source": _form4_source(
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{accession.replace('-', '')}/{accession}.txt",
            sha256,
            retrieved_from,
        ),
        "transactions": transactions,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("submission", type=Path)
    parser.add_argument("--issuer-cik", required=True)
    parser.add_argument("--accession", required=True)
    parser.add_argument("--retrieved-at", required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--as-of")
    parser.add_argument(
        "--retrieved-from", help="public HTTPS URL where the local file was obtained"
    )
    args = parser.parse_args(argv)
    try:
        receipt = build_form4_submission_receipt(
            args.submission,
            issuer_cik=args.issuer_cik,
            accession=args.accession,
            retrieved_at=args.retrieved_at,
            expected_sha256=args.expected_sha256,
            as_of=args.as_of,
            retrieved_from=args.retrieved_from,
        )
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(_json_bytes(receipt).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
