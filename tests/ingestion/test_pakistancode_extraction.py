from services.ingestion.pakistancode_extraction import assess_text_quality, assess_title_match


def test_empty_extraction_is_marked_for_ocr_and_excluded_from_indexing():
    result = assess_text_quality(["", ""])

    assert result.quality_status == "OCR_REQUIRED"
    assert result.indexing_status == "NOT_INDEXED"
    assert result.word_count == 0


def test_repealed_placeholder_is_not_misclassified_as_an_ocr_candidate():
    result = assess_text_quality(["THIS LAW HAS BEEN REPEALED"])

    assert result.quality_status == "REPEALED_NOTICE"
    assert result.indexing_status == "NOT_INDEXED"
    assert "not the text of the law" in result.reason


def test_low_page_coverage_is_not_marked_text_ready():
    substantive_text = " ".join(["legal provision text"] * 80)
    result = assess_text_quality([substantive_text, "", "", ""])

    assert result.quality_status == "OCR_REQUIRED"
    assert result.indexing_status == "NOT_INDEXED"
    assert result.page_text_ratio == 0.25


def test_sufficient_text_passes_mechanical_gate_but_remains_unindexed():
    substantive_text = " ".join(["legal provision text"] * 80)
    result = assess_text_quality([substantive_text, substantive_text])

    assert result.quality_status == "TEXT_READY"
    assert result.indexing_status == "NOT_INDEXED"
    assert result.word_count >= 100


def test_title_match_ignores_punctuation_and_status_parenthetical():
    titles = {"Right to Information Act, 2017 (Repealed in part)"}

    assert assess_title_match(titles, "THE RIGHT TO INFORMATION ACT 2017", "TEXT_READY") == "MATCHED"
    assert assess_title_match(titles, "An unrelated statutory text", "TEXT_READY") == "REVIEW_REQUIRED"
