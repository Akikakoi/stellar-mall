"""数字与单位归一化测试。"""
from app.core.text_normalize import normalize_query_text


def test_chinese_numbers_with_units_are_normalized():
    assert normalize_query_text("两万毫安的移动电源") == "20000mAh的移动电源"
    assert normalize_query_text("一万五千毫安") == "15000mAh"
    assert normalize_query_text("1.5万毫安") == "15000mAh"
    assert normalize_query_text("2万毫安") == "20000mAh"


def test_units_and_spaces_are_normalized():
    assert normalize_query_text("5500 毫安") == "5500mAh"
    assert normalize_query_text("120 瓦") == "120W"
    assert normalize_query_text("20000mAh") == "20000mAh"


def test_non_quantity_number_words_are_untouched():
    assert normalize_query_text("两款手机") == "两款手机"
    assert normalize_query_text("哪一款平板") == "哪一款平板"
