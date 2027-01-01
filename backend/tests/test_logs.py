import json
import logging

import pytest

from app.logs import PrivateFormatter, hide_phones, setup_logging


@pytest.mark.parametrize(
    "phone",
    [
        "01712345678",
        "01712-345678",
        "01712 345 678",
        "017-1234-5678",
        "+8801712345678",
        "+880 1712-345678",
        "+880 (1712) 345678",
        "+88 01712 345678",
        "8801712345678",
        "008801712345678",
        "01XXX-220871",
        "01xxx220871",
        "০১৭১২৩৪৫৬৭৮",
        "০১৭১২-৩৪৫৬৭৮",
        "+৮৮০১৭১২৩৪৫৬৭৮",
        json.dumps("০১৭১২৩৪৫৬৭৮").strip('"'),
    ],
)
def test_phone_is_hidden(phone: str) -> None:
    hidden = hide_phones(f"call {phone}, now")
    assert hidden == "call [phone], now"


@pytest.mark.parametrize(
    "text",
    [
        "TX-7043816 moved 85000 Tk from BC-1029 to NB-4471",
        "2027-01-01 23:10:00,123 INFO",
        "2027-01-01T23:10:00+06:00",
        "case 4f0c1d52-9b1e-4f11-8a01-7d0f3c2b1a90 in R-1",
        "10.0.1.12:8000",
        "1798765432",
    ],
)
def test_other_numbers_stay(text: str) -> None:
    assert hide_phones(text) == text


def test_arguments_and_tracebacks_are_covered() -> None:
    try:
        raise ValueError("no account for 01712345678")
    except ValueError as error:
        record = logging.LogRecord(
            "x", logging.ERROR, "x.py", 1, "%s", ("01812345678",), (ValueError, error, None)
        )
    line = PrivateFormatter("%(message)s").format(record)
    assert line.count("[phone]") == 2
    assert "345678" not in line


def test_uvicorn_logs_use_our_format(capsys: pytest.CaptureFixture[str]) -> None:
    logging.getLogger("uvicorn.access").addHandler(logging.StreamHandler())
    setup_logging("INFO")
    logging.getLogger("uvicorn.access").info("GET /x?phone=01712345678")
    output = capsys.readouterr().err
    assert output.count("GET /x") == 1
    assert "01712345678" not in output
