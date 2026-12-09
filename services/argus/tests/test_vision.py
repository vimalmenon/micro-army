from vision import _parse_suggestions


def test_parses_plain_json_array():
    raw = '[{"area":"navigation","severity":"high","finding":"x","recommendation":"y"}]'
    result = _parse_suggestions(raw)
    assert result == [
        {"area": "navigation", "severity": "high", "finding": "x", "recommendation": "y"}
    ]


def test_parses_fenced_json():
    raw = '```json\n[{"area":"layout","severity":"low","finding":"a","recommendation":"b"}]\n```'
    result = _parse_suggestions(raw)
    assert len(result) == 1
    assert result[0]["area"] == "layout"


def test_extracts_array_embedded_in_prose():
    raw = 'Here are my thoughts: [{"area":"color","severity":"medium","finding":"c","recommendation":"d"}] hope it helps'
    result = _parse_suggestions(raw)
    assert len(result) == 1
    assert result[0]["area"] == "color"


def test_malformed_returns_empty():
    assert _parse_suggestions("not json at all") == []
    assert _parse_suggestions('{"area": "not a list"}') == []
    assert _parse_suggestions("") == []
