"""Unit tests for OCR GSTIN repair."""

from app.domain.gstin import make_gstin
from app.domain.gstin_repair import repair_gstin, repair_gstins_in_text


def test_repairs_common_ocr_digit_letter_confusions():
    real = make_gstin("27", "ABCPK1234F")
    # Introduce OCR look-alikes: '2'->'Z', '0'/'1'->'O'/'I', '1'->'I' in numeric positions
    corrupted = "Z7" + real[2:7] + real[7:11].replace("1", "I").replace("2", "Z") + real[11:]
    assert corrupted != real
    assert repair_gstin(corrupted) == real


def test_does_not_change_already_valid_gstin():
    real = make_gstin("19", "ACBPB6618L")
    assert repair_gstin(real) == real


def test_rejects_wrong_length_or_unrepairable_gstin():
    assert repair_gstin("27ABCPK1234F1Z") is None
    assert repair_gstin("99XXXXX9999X1Z1") is None


def test_repair_gstins_in_text_repairs_labeled_gstin_only_when_needed():
    real = make_gstin("27", "ABCPK1234F")
    corrupted = "Z7" + real[2:7] + real[7:11].replace("1", "I") + real[11:]
    text = f"Supplier GSTIN: {corrupted}\nBuyer GSTIN: {real}\n"
    new_text, repairs = repair_gstins_in_text(text)
    assert real in new_text
    assert repairs == [(corrupted, real)]


def test_repairs_split_doubled_char_spaces_and_punctuation_in_gstin():
    real = make_gstin("19", "ACBPB6618L")
    doubled = real[:12] + "I" + real[12:]          # 16 chars (split '1' -> '1I')
    assert repair_gstin(doubled) == real

    with_space = real[:12] + " " + real[12:]
    text_space, repairs_space = repair_gstins_in_text(f"GSTIN: {with_space} | Reverse Charge: No")
    assert real in text_space and repairs_space == []

    bang = "08ZNZFM4065!1Z5"
    text_bang, repairs_bang = repair_gstins_in_text(f"GSTIN: {bang}")
    assert "08ZNZFM4065I1Z5" in text_bang
    assert repairs_bang == [(bang, "08ZNZFM4065I1Z5")]
