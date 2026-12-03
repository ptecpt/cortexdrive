"""Scale Plan 11 Part B checks (items 4-7). No Ollama needed: python test_scale_unit.py"""

from __future__ import annotations

import tempfile
from pathlib import Path

from cortex import storage as storage_module
from cortex.storage import CortexStorage


def _texts(storage: CortexStorage, query: str) -> list[str]:
    return [f.text for f in storage.query(query, top_k=3).facts]


def test_scale() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp)
        storage = CortexStorage(db)
        filler = [f"Station Unit-{i:05d} in Portugal reports reading {i}." for i in range(3000)]
        needles = [
            "The capital city of Portugal is Lisbon.",
            "The experimental satellite Lusosat-10 was launched in 2027 with a krypton plasma thruster.",
        ]
        # 4: the build accepts a one-shot generator and leaves no temporary files
        storage.build((f for f in filler + needles), hot_limit=50)
        storage.load()
        assert sorted(p.name for p in db.iterdir()) == ["cortex.bin", "cortex.hot", "cortex.idx"]

        # 6: a very frequent entity gets no list of its own, and its facts stay reachable
        assert "portugal" in storage.hot
        trace = storage.query("capital city of Portugal", top_k=3)
        assert needles[0] in [f.text for f in trace.facts]
        assert trace.bytes_read < 64 * 1024, trace.bytes_read
        assert filler[1234] in _texts(storage, "What does Unit-01234 in Portugal report?")

        # 7: episodic IDs continue the base IDs instead of starting at a fixed offset
        update = "The experimental satellite Lusosat-10 was upgraded in 2028 with a xenon ion thruster."
        assert storage.append_hippocampus(update)["fact_id"] == len(filler) + len(needles)

        # 5: sleep appends only the touched macro-cells and leaves the rest of the file alone
        before = (db / "cortex.bin").read_bytes()
        stats = storage.consolidate_sleep()
        after = (db / "cortex.bin").read_bytes()
        assert after.startswith(before)
        assert len(after) - len(before) < len(before) // 4
        assert stats["replaced_records"] >= 1
        for query in ("Lusosat-10 thruster", "experimental satellite launched 2027", "krypton plasma"):
            assert not any("krypton" in t for t in _texts(storage, query)), query
        assert update in _texts(storage, "Lusosat-10 thruster")

        # 5: dead space is reclaimed once it outweighs the live data, and the result reloads
        for i in range(60):
            storage.append_hippocampus(f"Unit-{i:05d} was repainted in colour number {i * 7}.")
            storage.consolidate_sleep()
        live = int(storage.macros["length"].sum())
        assert (db / "cortex.bin").stat().st_size <= 2 * live
        storage.close()
        storage.load()
        assert update in _texts(storage, "Lusosat-10 thruster")
        assert filler[2999] in _texts(storage, "Unit-02999 reading")
        storage.close()


def test_hash_collisions_do_not_make_rare_anchors_frequent() -> None:
    slots, storage_module._DF_SLOTS = storage_module._DF_SLOTS, 1  # every token collides
    try:
        with tempfile.TemporaryDirectory() as tmp:
            storage = CortexStorage(Path(tmp))
            storage.build([f"Unit-{i:03d} sits in Portugal." for i in range(40)], hot_limit=10)
            assert storage.hot == {"portugal", "sits", "unit"} & storage.hot
            assert "portugal" in storage.hot
            assert not any(t.startswith("unit-") for t in storage.hot), storage.hot
    finally:
        storage_module._DF_SLOTS = slots


if __name__ == "__main__":
    test_hash_collisions_do_not_make_rare_anchors_frequent()
    test_scale()
    print("test_scale: PASSED")
