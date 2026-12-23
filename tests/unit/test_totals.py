"""Итоги документа и режим цен по суммам (синтетические строки)."""
from app.totals import DocumentTotals, extract_totals, infer_prices_include_vat


def test_three_totals_in_separate_lines():
    t = extract_totals(["Разом без ПДВ: 1 000,00", "Сума ПДВ: 70,00", "Разом з ПДВ: 1 070,00",
                        "У т.ч. ПДВ: Сімдесят гривень 00 копійок"])
    assert (t.without_vat, t.vat, t.with_vat) == (1000.0, 70.0, 1070.0)


def test_labels_in_one_line_and_other_wordings():
    t = extract_totals(["Об'єм: 0,055 м3 Разом без ПДВ: 3 468,00", "Всього: 6 ящ. ПДВ: 693,60", "Всього з ПДВ: 4 161,60"])
    assert (t.without_vat, t.vat, t.with_vat) == (3468.0, 693.6, 4161.6)
    t = extract_totals(["Всього без ПДВ: 13 192,92 грн.", "Загальна сума з ПДВ: 15 831,50 грн."])
    assert (t.without_vat, t.vat, t.with_vat) == (13192.92, None, 15831.5)


def test_bare_total_counts_as_without_vat_only_if_it_adds_up():
    t = extract_totals(["Разом: 10 670,00", "Сума ПДВ: 746,90", "Усього з ПДВ: 11 416,90"])
    assert t.without_vat == 10670.0
    t = extract_totals(["Разом: 999,00", "Сума ПДВ: 746,90", "Усього з ПДВ: 11 416,90"])
    assert t.without_vat is None


def test_with_vat_total_is_not_taken_as_vat_amount():
    t = extract_totals(["Разом з ПДВ: 139 780,95"])
    assert (t.vat, t.with_vat) == (None, 139780.95)


def test_mode_by_sums():
    totals = DocumentTotals(without_vat=130636.40, vat=9144.55, with_vat=139780.95)
    assert infer_prices_include_vat([16260.0, 114376.4], totals) is False
    assert infer_prices_include_vat([139780.95], totals) is True
    assert infer_prices_include_vat([100.0], totals) is None
    assert infer_prices_include_vat([100.0], DocumentTotals(without_vat=100.0, with_vat=100.0)) is None   # без ПДВ у продавца
    assert infer_prices_include_vat([100.0], DocumentTotals()) is None
