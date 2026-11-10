from app.worker import drop_empty


def test_drop_empty_removes_empty_containers_but_keeps_zero_and_text():
    src = {"a": [], "b": {}, "c": 0, "d": 0.0, "e": "", "f": [{"x": [], "y": 1}], "g": {"h": {}}}
    assert drop_empty(src) == {"c": 0, "d": 0.0, "e": "", "f": [{"y": 1}]}
