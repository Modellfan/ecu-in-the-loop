"""The converter, checked with made-up definitions only."""
import json

import pytest

from tools.build_catalogue import Builder, Pools


def scale(low, high=None, text=None, num=None, den=None):
    limit = lambda v: {"mcd_value": {"value": v}}
    return {"lower_limit_as_coded_value": limit(low), "upper_limit_as_coded_value": limit(low if high is None else high),
            "compu_const": {"value": text}, "compu_rational_coeffs": {"numerator": num, "denominator": den}}


def dop(category, *scales):
    return {"compu_method": {"compu_category": category, "compu_internal_to_phys": {"compu_scales": list(scales)}}, "units_ref": None}


CODED = {"base_data_type": "eDB_UINT32", "bit_length": 8, "type": "eSTANDARD_LENGTH_TYPE", "encoding": "eNONE", "is_high_low_byte_order": True}


@pytest.fixture
def builder(tmp_path):
    return Builder(Pools(tmp_path))


def test_linear_scaling(builder):
    f = builder.simple("Temp", CODED, dop("eLINEAR", scale(0, 255, num=[-40.0, 0.5], den=[1.0])), 2, 0)
    assert (f["factor"], f["offset"], f["byte"], f["length"], f["status"]) == (0.5, -40.0, 2, 8, "source_verified")


def test_value_table_keeps_ranges(builder):
    f = builder.simple("Mode", CODED, dop("eTEXTTAB", scale(0, text="off"), scale(1, 2, "on"), scale(100, 255, "reserved")), 0, 0)
    assert f["choices"] == {"0": "off", "1": "on", "2": "on"}
    assert f["ranges"] == [{"from": 100, "to": 255, "text": "reserved"}]


def test_unknown_conversion_stays_raw_and_says_so(builder):
    f = builder.simple("X", CODED, dop("eRAT_FUNC", scale(0)), 0, 0)
    assert "factor" not in f and "raw value" in f["note"]


def test_unreadable_reference_is_reported_not_invented(tmp_path):
    (tmp_path / "p.ndjson").write_text(json.dumps({"id": "a", "error": "x"}) + "\n")
    b = Builder(Pools(tmp_path))
    f = b.dop_fields({"pool_id": "p", "object_id": "a"}, "X", 0, 0, "V service")
    assert f[0]["status"] == "unknown" and len(b.open) == 1
