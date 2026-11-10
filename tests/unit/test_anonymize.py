from app.lifecycle import strip_raw_names


def test_strip_raw_names_keeps_everything_else_and_does_not_mutate_input():
    src = {"technical_header": {"database_id": "x"},
           "payload": {"header": {"number": "77"},
                       "table_part": [{"row_id": "a", "raw_name": "Труба 20х20", "quantity": 2.0, "item_guid": "g"},
                                      {"row_id": "b", "raw_name": "Кабель", "quantity": 0}]}}
    out = strip_raw_names(src)
    assert all("raw_name" not in r for r in out["payload"]["table_part"])
    assert out["payload"]["table_part"][0] == {"row_id": "a", "quantity": 2.0, "item_guid": "g"}
    assert out["payload"]["table_part"][1]["quantity"] == 0 and out["payload"]["header"] == {"number": "77"}
    assert src["payload"]["table_part"][0]["raw_name"] == "Труба 20х20"      # исходник цел


def test_strip_raw_names_tolerates_missing_parts():
    assert strip_raw_names({}) == {}
    assert strip_raw_names({"payload": {}}) == {"payload": {}}
