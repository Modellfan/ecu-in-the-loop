import pytest

from tools.check_no_vendor_data import problems


def test_harmless_file_passes():
    assert list(problems("docs/architecture.md", b"text")) == []


@pytest.mark.parametrize("path,blob,why", [
    ("private/profiles/x/profile.json", b"{}", "folder"),
    ("profiles/other/profile.json", b"{}", "folder"),
    ("docs/pool.db", b"x", "file type"),
    ("docs/pool.json", b"\x1f\x8b123", "archive"),
    ("docs/a.md", b"x" * 300_001, "too large"),
    ("docs/a.md", b"see EV_" + b"ESound_1", "object name"),
    ("docs/a.md", b"VIN WP0" + b"ZZZ99ZTS392124", "VIN"),
])
def test_vendor_data_is_blocked(path, blob, why):
    assert any(why in p for p in problems(path, blob))
