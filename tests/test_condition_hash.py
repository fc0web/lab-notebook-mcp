"""condition_hash test (design.md §9)。

- 同じ条件を 異なる順序・異なる 浮動小数表現で 与えても 同一 hash
- 単位が 異なれば 別 hash
- 空 conditions は 決定論的 hash
"""
from __future__ import annotations

from lab_notebook.hashing import condition_hash


def test_order_independence():
    """key 順序 が 変わっても 同一 hash。"""
    a = [{"key": "temp", "value_num": 25.0, "unit": "C"},
         {"key": "voltage", "value_num": 12.0, "unit": "V"}]
    b = [{"key": "voltage", "value_num": 12.0, "unit": "V"},
         {"key": "temp", "value_num": 25.0, "unit": "C"}]
    assert condition_hash(a) == condition_hash(b)


def test_float_representation_stability():
    """異なる float 表現 (25.0 vs 25.00 vs 25) が 同一 hash (有効数字 6 桁 丸め)。"""
    a = [{"key": "temp", "value_num": 25.0, "unit": "C"}]
    b = [{"key": "temp", "value_num": 25.00, "unit": "C"}]
    c = [{"key": "temp", "value_num": 25, "unit": "C"}]
    h_a, h_b, h_c = condition_hash(a), condition_hash(b), condition_hash(c)
    assert h_a == h_b == h_c


def test_float_precision_6_digits():
    """有効数字 6 桁 内 は 同一 hash、 7 桁目 が 違うと 別 hash なり得る。"""
    a = [{"key": "temp", "value_num": 25.123456, "unit": "C"}]
    b = [{"key": "temp", "value_num": 25.1234561, "unit": "C"}]
    # 7 桁目 の 違い は 有効数字 6 桁 で 同じ に 丸まる
    assert condition_hash(a) == condition_hash(b)


def test_unit_difference_yields_different_hash():
    """単位が 違えば 別 hash (mV vs V)。"""
    a = [{"key": "voltage", "value_num": 12.0, "unit": "V"}]
    b = [{"key": "voltage", "value_num": 12.0, "unit": "mV"}]
    assert condition_hash(a) != condition_hash(b)


def test_empty_conditions_deterministic():
    """空 conditions も 決定論的 hash。"""
    h1 = condition_hash([])
    h2 = condition_hash([])
    assert h1 == h2
    assert len(h1) == 16


def test_text_value():
    """value_text (非数値) も 正しく hash に含まれる。"""
    a = [{"key": "material", "value_text": "silicon", "unit": None}]
    b = [{"key": "material", "value_text": "germanium", "unit": None}]
    assert condition_hash(a) != condition_hash(b)


def test_hash_length_16():
    """出力は 16 hex 文字 (sha256 の 先頭 16 桁)。"""
    conds = [{"key": "temp", "value_num": 25.0, "unit": "C"}]
    h = condition_hash(conds)
    assert len(h) == 16
    assert all(c in "0123456789abcdef" for c in h)
