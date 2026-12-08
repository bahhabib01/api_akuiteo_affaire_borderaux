import os

import pytest

from app.mapping import MappingError, _to_date, get_path, load_mapping
from app.odata import ODataQueryError, parse_query

FIELDS = ["No", "Description", "Total", "Internal_Job", "Creation_Date"]
ROWS = [
    {"No": "A1", "Description": "Pont d'Arc", "Total": 10, "Internal_Job": False, "Creation_Date": "2025-01-10"},
    {"No": "B2", "Description": "Maison", "Total": 0, "Internal_Job": True, "Creation_Date": "2025-06-01"},
    {"No": "C3", "Description": None, "Total": 5.5, "Internal_Job": False, "Creation_Date": "0001-01-01"},
]


def run(params):
    return [r["No"] for r in parse_query(params, FIELDS, "No").apply(ROWS)[0]]


@pytest.mark.parametrize("flt,expected", [
    ("No eq 'A1'", ["A1"]),
    ("No ne 'A1'", ["B2", "C3"]),
    ("Total gt 4", ["A1", "C3"]),
    ("Total ge 5.5 and Internal_Job eq false", ["A1", "C3"]),
    ("Internal_Job eq true or No eq 'C3'", ["B2", "C3"]),
    ("not (Internal_Job eq true)", ["A1", "C3"]),
    ("contains(Description,'arc')", ["A1"]),
    ("Description eq 'Pont d''Arc'", ["A1"]),
    ("Description eq null", ["C3"]),
    ("Creation_Date ge 2025-02-01", ["B2"]),
    ("(No eq 'A1' or No eq 'B2') and Total lt 5", ["B2"]),
])
def test_filter(flt, expected):
    assert run({"$filter": flt}) == expected


def test_key_detection():
    assert parse_query({"$filter": "No eq 'A1' and Total gt 1"}, FIELDS, "No").key_value == "A1"
    assert parse_query({"$filter": "No eq 'A1' or No eq 'B2'"}, FIELDS, "No").key_value is None
    assert parse_query({"$filter": "not (No eq 'A1')"}, FIELDS, "No").key_value is None


@pytest.mark.parametrize("bad", ["No eq", "No eq 'A' and", "Bidule eq 1", "No zz 'A'", "(No eq 'A'", "No eq 'A' 'B'"])
def test_filter_errors(bad):
    with pytest.raises(ODataQueryError):
        parse_query({"$filter": bad}, FIELDS, "No")


def test_paging_and_order():
    assert run({"$orderby": "Total desc", "$skip": "1", "$top": "1"}) == ["C3"]


def test_get_path():
    o = {"a": {"b": {"value": 3}}, "l": [{"x": 1}]}
    assert get_path(o, "a.b") == 3 and get_path(o, "l.0.x") == 1 and get_path(o, "a.zz.y") is None


def test_dates():
    assert _to_date("2025-12-31T23:00:00.000+00:00") == "2026-01-01"  # minuit à Paris
    assert _to_date("2025-04-03") == "2025-04-03"
    assert _to_date(1795647600000) == "2026-11-26"
    assert _to_date(None) is None


def test_mapping_invalide(tmp_path):
    p = tmp_path / "m.yaml"
    p.write_text("key: No\nfields:\n  No: {source: id, transform: [inconnue]}\n", encoding="utf-8")
    with pytest.raises(MappingError):
        load_mapping(p)
    p.write_text("key: No\nfields:\n  No: {source: id, transform: ['map:absente']}\n", encoding="utf-8")
    with pytest.raises(MappingError):
        load_mapping(p)


def test_mapping_livre_valide():
    m = load_mapping(os.path.join(os.path.dirname(__file__), "..", "mapping", "fds_projet_smi.yaml"))
    assert m.fields[0].name == "No" and len(m.fields) == 39
