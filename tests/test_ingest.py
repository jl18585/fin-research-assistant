import hashlib

import pytest

from app.ingest.chunking import Block, approx_tokens, chunk_blocks
from app.ingest.dedupe import (drop_exact_repeats, near_duplicate_groups, sha256_bytes, sha256_file,
                               text_hash)

SENT = "The Company recognizes revenue when control of the promised goods is transferred to customers. "
TABLE = "| Item | 2022 | 2021 |\n|---|---|---|\n" + "\n".join(f"| Line {i} | {i * 10} | {i * 9} |" for i in range(80))


def para(n_sentences: int, tag: str = "") -> str:
    return " ".join(f"{tag}{SENT.strip()}" for _ in range(n_sentences))


def test_chunks_respect_size_and_section_boundaries():
    blocks = [Block("text", para(20, "A"), "Item 1", 1), Block("text", para(20, "B"), "Item 1", 2),
              Block("text", para(20, "C"), "Item 1A", 3), Block("text", para(3, "D"), "Item 1A", 3)]
    chunks = chunk_blocks(blocks)
    assert len(chunks) >= 3
    assert all(c.n_tokens <= 500 for c in chunks)
    assert [c.seq for c in chunks] == list(range(len(chunks)))
    for c in chunks:                                   # no chunk mixes sections
        letters = {ch for ch in "ABCD" if f"{ch}The Company" in c.text}
        assert letters <= ({"A", "B"} if c.section == "Item 1" else {"C", "D"})
    first_1a = next(c for c in chunks if c.section == "Item 1A")
    assert first_1a.meta["overlap_tokens"] == 0        # overlap never crosses a section


def test_overlap_within_a_section_is_whole_sentences():
    chunks = chunk_blocks([Block("text", para(40), "Item 7", 5)], overlap_tokens=50)
    assert len(chunks) > 1
    for prev, cur in zip(chunks, chunks[1:]):
        assert 0 < cur.meta["overlap_tokens"] <= 50
        head = cur.text.split("\n\n")[0]
        assert prev.text.endswith(head)


def test_pages_are_tracked():
    blocks = [Block("text", para(2), "Item 7", 10), Block("text", para(2), "Item 7", 11)]
    (chunk,) = chunk_blocks(blocks)
    assert (chunk.page_start, chunk.page_end) == (10, 11)
    assert (chunk.para_start, chunk.para_end) == (0, 1)


def test_table_is_never_cut_and_never_merged_with_prose():
    assert approx_tokens(TABLE) > 500                  # longer than the text limit on purpose
    blocks = [Block("text", para(3), "Item 8", 40), Block("table", TABLE, "Item 8", 41),
              Block("text", para(3), "Item 8", 42)]
    chunks = chunk_blocks(blocks)
    assert [c.chunk_type for c in chunks] == ["text", "table", "text"]
    assert chunks[1].text == TABLE and chunks[1].table_part is None
    assert chunks[2].meta["overlap_tokens"] == 0


def test_oversized_table_splits_on_rows_and_repeats_header():
    chunks = chunk_blocks([Block("table", TABLE, "Item 8", 41)], table_hard_max=200)
    assert len(chunks) > 1 and [c.table_part for c in chunks] == list(range(len(chunks)))
    header = "| Item | 2022 | 2021 |\n|---|---|---|"
    assert all(c.text.startswith(header) for c in chunks)
    rows = [ln for c in chunks for ln in c.text.splitlines()[2:]]
    assert rows == TABLE.splitlines()[2:]              # every row exactly once, in order


def test_one_enormous_paragraph_is_split():
    chunks = chunk_blocks([Block("text", para(100), "Item 1A", 7)])
    assert len(chunks) >= 4 and all(c.n_tokens <= 500 for c in chunks)


def test_no_text_is_lost():
    blocks = [Block("text", " ".join(f"Sentence number {i} ends here." for i in range(300)), "Item 1", 1)]
    chunks = chunk_blocks(blocks)
    joined = " ".join(c.text for c in chunks)
    assert all(f"Sentence number {i} ends here." in joined for i in range(300))


def test_bad_parameters():
    with pytest.raises(ValueError):
        chunk_blocks([], target_tokens=100, max_tokens=50)


# ---------------------------------------------------------------------- dedupe

def test_sha256(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.7 fake")
    assert sha256_file(f) == sha256_bytes(b"%PDF-1.7 fake") == hashlib.sha256(b"%PDF-1.7 fake").hexdigest()


def test_exact_repeats_ignore_case_and_whitespace():
    texts = ["Table of Contents", "Item 1. Business", "TABLE  OF\nCONTENTS", "Item 1A. Risk Factors"]
    assert drop_exact_repeats(texts) == [0, 1, 3]
    assert text_hash("a  b") == text_hash("A b")


def test_near_duplicates_group_boilerplate_but_not_different_numbers():
    base = ("We are subject to various legal proceedings and claims that arise in the ordinary course "
            "of business. Although the outcome of these matters cannot be predicted with certainty, "
            "management does not believe that any of them will have a material adverse effect on our "
            "financial position, results of operations or cash flows in the current reporting period.")
    reworded = base.replace("various legal", "certain legal")
    rev_q1 = base + " Revenue for the quarter was 5.1 billion compared with 4.8 billion."
    rev_q2 = base + " Revenue for the quarter was 5.4 billion compared with 5.1 billion."
    other = "Our effective tax rate differs from the statutory rate primarily due to foreign earnings."
    groups = near_duplicate_groups([base, reworded, rev_q1, rev_q2, other, base])
    assert groups[0] == groups[1] == groups[5]         # boilerplate, lightly reworded
    assert groups[2] != groups[3]                      # same wording, different facts
    assert len({groups[0], groups[2], groups[3], groups[4]}) == 4


def test_sentence_windows_overlap_and_cover_every_sentence():
    from app.ingest.chunking import sentence_windows

    text = "One. Two two. Three three three. Four. Five five.\nSix. Seven."
    w = sentence_windows(text)
    assert w == ["One. Two two. Three three three.", "Three three three. Four. Five five.", "Five five. Six. Seven."]
    assert sentence_windows("Only one. And two.") == []                 # the chunk's own vector is enough
    long = " ".join(f"w{i}" for i in range(300)) + ". Short one. Short two. Short three."
    assert max(len(x.split()) for x in sentence_windows(long)) <= 3 * 120
    joined = " ".join(sentence_windows(long))
    assert "w0 " in joined and "w299." in joined and "Short three." in joined
