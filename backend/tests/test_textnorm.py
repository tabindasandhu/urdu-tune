from app.textnorm import normalize


def test_strips_diacritics_and_punctuation():
    assert normalize("شُکریہ، آپ کا آرڈر کنفرم ہے۔") == "شکریہ آپ کا آرڈر کنفرم ہے"


def test_unifies_arabic_letter_forms():
    assert normalize("كيا") == normalize("کیا")
