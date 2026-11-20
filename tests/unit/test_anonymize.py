from app.lifecycle import strip_raw_names


def test_strip_raw_names_sets_null_keeps_keys_and_does_not_mutate_input():
    src = {"meta": {"database_id": "x"},
           "document": {"number": "77"},
           "goods_rows": [{"row_id": "a", "raw_name": "Труба 20х20", "quantity": 2.0, "item_guid": "g"},
                          {"row_id": "b", "raw_name": "Кабель", "quantity": 0}]}
    out = strip_raw_names(src)
    assert [r["raw_name"] for r in out["goods_rows"]] == [None, None]          # ключ остаётся, значение стёрто
    assert out["goods_rows"][0] == {"row_id": "a", "raw_name": None, "quantity": 2.0, "item_guid": "g"}
    assert out["goods_rows"][1]["quantity"] == 0 and out["document"] == {"number": "77"}
    assert src["goods_rows"][0]["raw_name"] == "Труба 20х20"      # исходник цел


def test_strip_raw_names_tolerates_missing_parts():
    assert strip_raw_names({}) == {}
    assert strip_raw_names({"goods_rows": []}) == {"goods_rows": []}
