from unitree.ids import index_to_code, level_band, normalize_padded, quarter_code, quarter_index


def test_normalizes_all_observed_forms():
    for raw in ["CMPSC   130A", "CMPSC130A", "cmpsc 130a", " CMPSC 130A "]:
        assert normalize_padded(raw) == "CMPSC 130A"
    assert normalize_padded("CH E     5") == "CH E 5"
    assert normalize_padded("PSY  W 1") == "PSY W 1"


def test_quarters_roundtrip_and_order():
    assert quarter_code(2026, "Winter") == "20261"
    assert index_to_code(quarter_index("20264") + 1) == "20271"
    assert quarter_index("20261") - quarter_index("20254") == 1


def test_level_band():
    assert [level_band(x) for x in ("5", "130A", "596")] == ["lower", "upper", "grad"]
