"""Make the fixed patient split of the ScienceDB cases (#81).

uv run --locked python -m ml_training.split LISTING LABEL_FOLDER OUTPUT.json
Cases that share identical DICOM files are one person whatever their case numbers say.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from ml_training.archive import CASE, label_files
from ml_training.dental_data import SPLITS, leaked_patients, split_patients

SEED = "dental-v1"


def same_images(listing: Path) -> tuple[dict[str, str], list[list[str]]]:
    """(case -> vendor, groups of cases that share at least one identical file by CRC and size)."""
    vendor: dict[str, str] = {}
    holders: dict[tuple, set[str]] = defaultdict(set)
    for name, _, _, size, _, crc in json.loads(listing.read_text(encoding="utf-8")):
        match = CASE.fullmatch(name)
        if match:
            vendor[match.group(2)] = match.group(1)
            holders[crc, size].add(match.group(2))
    parent = {case: case for case in vendor}

    def root(case):
        while parent[case] != case:
            case = parent[case]
        return case

    for cases in holders.values():
        first, *others = sorted(cases)
        for other in others:
            a, b = sorted((root(first), root(other)))
            parent[b] = a
    groups: dict[str, list[str]] = defaultdict(list)
    for case in sorted(vendor):
        groups[root(case)].append(case)
    return vendor, [g for g in groups.values() if len(g) > 1]


def build(listing: Path, labels: Path) -> dict:
    vendor, duplicates = same_images(listing)
    files = label_files(labels)
    person = {case: case for case in vendor}
    for group in duplicates:
        person.update(dict.fromkeys(group, group[0]))
    split = split_patients({p: vendor[p] for p in set(person.values())}, seed=SEED)
    # One copy per person is used: the one with the most expert boxes, because labels of copies can disagree.
    keep = {p: max(sorted(c for c in person if person[c] == p), key=lambda c: len(files[c])) for p in split}
    cases = {case: {"person": person[case], "vendor": vendor[case], "split": split[person[case]],
                    "used": keep[person[case]] == case, "expert_boxes": len(files[case])} for case in sorted(vendor)}
    by_split = {name: [c["person"] for c in cases.values() if c["split"] == name] for name in SPLITS}
    if leaked_patients(by_split):
        raise AssertionError("a person is in two splits")
    return {"schema": "dental_split_v1", "seed": SEED, "identical_image_groups": duplicates,
            "persons": {name: len(set(v)) for name, v in by_split.items()},
            "by_vendor": {name: dict(sorted(Counter(c["vendor"] for c in cases.values() if c["split"] == name
                                                    and c["used"]).items())) for name in SPLITS},
            "expert_boxes": {name: sum(c["expert_boxes"] for c in cases.values() if c["split"] == name and c["used"])
                             for name in SPLITS}, "cases": cases}


if __name__ == "__main__":
    result = build(Path(sys.argv[1]), Path(sys.argv[2]))
    Path(sys.argv[3]).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print({k: v for k, v in result.items() if k != "cases"})
