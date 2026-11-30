from __future__ import annotations

from datetime import datetime

from src.core.config import Settings, settings
from src.event_preparation import collapse_to_single_block, d03_variant_for_slot

EXP = "D-03-single-vs-thread"


def test_disabled_by_default_returns_no_experiment() -> None:
    assert Settings.model_fields["EXPERIMENT_D03_ENABLED"].default is False
    assert d03_variant_for_slot(datetime(2026, 11, 30, 9), False) == (None, None)
    assert settings.EXPERIMENT_D03_ENABLED is False


def test_variant_alternates_across_slots_and_days() -> None:
    morning = datetime(2026, 11, 30, 9)
    evening = datetime(2026, 11, 30, 20)
    next_morning = datetime(2026, 12, 1, 9)
    first = d03_variant_for_slot(morning, True)
    assert first[0] == EXP
    assert d03_variant_for_slot(morning, True) == first
    assert {first[1], d03_variant_for_slot(evening, True)[1]} == {"single", "control"}
    assert d03_variant_for_slot(next_morning, True)[1] != first[1]
    assert d03_variant_for_slot(datetime(2026, 11, 30, 14), True) == d03_variant_for_slot(evening, True)


def test_collapse_merges_question_within_limit() -> None:
    blocks = ("Olay anlatımı.", "Detay.", "Detay 2.\n\nSizce neden?")
    assert collapse_to_single_block(blocks, 500) == ("Olay anlatımı.\n\nSizce neden?",)


def test_collapse_drops_question_when_too_long() -> None:
    blocks = ("A" * 90, "Sizce neden önemliydi?")
    assert collapse_to_single_block(blocks, 100) == ("A" * 90,)


def test_collapse_keeps_single_blocks_and_existing_question() -> None:
    assert collapse_to_single_block(("Tek.",), 500) == ("Tek.",)
    assert collapse_to_single_block(("Giriş. Sizce neden?", "Sizce neden?"), 500) == ("Giriş. Sizce neden?",)
