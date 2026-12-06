"""Task ratings must follow the researchers' automation scale: T0 = none of the task, T4 = all of it."""
from ingest.exposure import _LABEL_TO_AI


def _task(occ, start):
    return next(t["ai"] for t in occ["tasks"] if t["name"].startswith(start))


def test_label_scale_rises_from_none_to_all():
    vals = [_LABEL_TO_AI[k] for k in ("T0", "T1", "T2", "T3", "T4")]
    assert vals == sorted(vals) and vals[0] == 0.0 and vals[-1] == 1.0 and len(set(vals)) == 5


def test_served_tasks_rank_sensibly():
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).resolve().parents[1] / "data" / "demo" / "snapshot.json").read_text(encoding="utf-8"))
    occs = data["occupations"]
    by = {o["soc"]: o for o in (occs.values() if isinstance(occs, dict) else occs)}
    vet, books = by["29-2056.00"], by["43-3031.00"]
    assert _task(vet, "Administer anesthesia") < _task(vet, "Maintain controlled drug inventory")
    assert _task(books, "Check figures") > _task(books, "Comply with federal")
