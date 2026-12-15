from __future__ import annotations

import copy

import pytest

from eval import scenarios
from eval.sealed_guard import SealedFileError, seal, verify


@pytest.fixture
def sealed_file(scenario_dict, write_jsonl, monkeypatch):
    monkeypatch.setitem(scenarios.MIN_SCENARIOS, "sealed", 2)
    rows = []
    for i in (1, 2):
        row = copy.deepcopy(scenario_dict)
        row["id"] = f"S-SEAL-00{i}"
        row["turns"] = [f"return request {i}"]
        rows.append(row)
    return write_jsonl(rows, name="sealed_v1.jsonl")


def test_seal_then_verify(sealed_file):
    entry = seal(sealed_file)
    assert entry["scenarios"] == 2
    assert verify(sealed_file)["sha256"] == entry["sha256"]


def test_resealing_unchanged_file_is_a_no_op(sealed_file):
    assert seal(sealed_file) == seal(sealed_file)


def test_edit_after_sealing_is_detected_and_reseal_refused(sealed_file):
    seal(sealed_file)
    sealed_file.write_text(sealed_file.read_text().replace("return request 1", "edited"))
    with pytest.raises(SealedFileError, match="changed after sealing"):
        verify(sealed_file)
    with pytest.raises(SealedFileError, match="never edited"):
        seal(sealed_file)


def test_line_endings_do_not_change_the_hash(sealed_file):
    lf = sealed_file.read_bytes().replace(b"\r\n", b"\n")
    sealed_file.write_bytes(lf)
    seal(sealed_file)
    sealed_file.write_bytes(lf.replace(b"\n", b"\r\n"))
    verify(sealed_file)


def test_unsealed_file_fails_verify(sealed_file):
    with pytest.raises(SealedFileError, match="run `seal` first"):
        verify(sealed_file)


def test_invalid_file_cannot_be_sealed(sealed_file):
    sealed_file.write_text(sealed_file.read_text().replace('"REFUND"', '"REFUNDED"', 1))
    with pytest.raises(SealedFileError, match="validation errors"):
        seal(sealed_file)
