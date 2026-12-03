"""Unit tests for safe conflict detection & forgetting during the Sleep Cycle.

Runs without Ollama and verifies:
1. Genuine updates replace the obsolete fact (and all its anchor copies).
2. Similarly worded facts about different entities (e.g. Lusosat-9 vs Lusosat-10,
   Alpha-1 vs Alpha-2) are NOT deleted.
3. Distinct facts about the same entity (e.g. orbit vs thruster, capital vs
   population vs language) are NOT deleted.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from cortex.storage import CortexStorage


def test_forgetting_preserves_valid_facts_and_replaces_updates() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        storage = CortexStorage(Path(tmp))
        initial_facts = [
            "The experimental satellite Lusosat-9 was launched on March 18, 2027 with a krypton plasma thruster.",
            "The experimental satellite Lusosat-10 was launched in 2027 with a krypton plasma thruster.",
            "The experimental satellite Lusosat-10 orbits at 550 km altitude with a mass of 420 kg.",
            "Satellite Alpha-1 uses a krypton plasma thruster.",
            "Portugal has a population of 10.3 million people in 2021.",
            "The capital city of Portugal is Lisbon.",
            "The Helion-7 Network Protocol uses packets with a maximum size of 4096 bytes.",
        ]
        storage.build(initial_facts)
        storage.load()

        updates_and_additions = [
            "The experimental satellite Lusosat-10 was upgraded in 2028 with a xenon ion thruster.",
            "Satellite Alpha-2 uses a xenon ion thruster.",
            "Portugal has a population of 10.6 million people in 2024.",
            "The official language of Portugal is Portuguese.",
            "The Helion-7 Network Protocol uses asymmetric encryption based on Montgomery X448 curves.",
        ]
        for fact in updates_and_additions:
            storage.append_hippocampus(fact)

        stats = storage.consolidate_sleep()
        assert stats["consolidated_facts"] == 5
        assert stats["replaced_records"] >= 2

        # 1. Lusosat-9 must NOT be deleted when Lusosat-10 is updated
        t_l9 = storage.query("Lusosat-9 thruster", top_k=3)
        assert any("lusosat-9" in f.text.lower() and "krypton" in f.text.lower() for f in t_l9.facts)

        # 2. Lusosat-10 thruster update must replace krypton with xenon
        t_l10 = storage.query("Lusosat-10 thruster", top_k=5)
        assert any("xenon" in f.text.lower() for f in t_l10.facts)
        assert all("krypton" not in f.text.lower() for f in t_l10.facts)

        # 3. Lusosat-10 orbit/mass fact must survive
        t_l10_orb = storage.query("Lusosat-10 altitude mass", top_k=3)
        assert any("550 km" in f.text.lower() for f in t_l10_orb.facts)

        # 4. Alpha-1 must survive Alpha-2
        t_a1 = storage.query("Alpha-1 thruster", top_k=3)
        assert any("alpha-1" in f.text.lower() for f in t_a1.facts)

        # 5. Portugal population updated; capital & language preserved
        t_pop = storage.query("Portugal population", top_k=5)
        assert any("10.6 million" in f.text.lower() for f in t_pop.facts)
        assert all("10.3 million" not in f.text.lower() for f in t_pop.facts)
        t_cap = storage.query("capital city Portugal", top_k=3)
        assert any("lisbon" in f.text.lower() for f in t_cap.facts)
        t_lang = storage.query("official language Portugal", top_k=3)
        assert any("portuguese" in f.text.lower() for f in t_lang.facts)

        # 6. Helion-7 packet size preserved alongside encryption
        t_h7 = storage.query("Helion-7 maximum packet size", top_k=3)
        assert any("4096" in f.text.lower() for f in t_h7.facts)

        storage.close()


if __name__ == "__main__":
    test_forgetting_preserves_valid_facts_and_replaces_updates()
    print("test_forgetting_preserves_valid_facts_and_replaces_updates: PASSED")
