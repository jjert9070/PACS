"""Independent synthetic checks of two-detector fusion and validation accounting."""

import importlib.util
import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
import sys
import numpy as np
from ml_training.evaluate_ensemble import (
    checked,
    fuse_two,
    score,
    select_ensemble,
    save_examples,
    dataset_fingerprint,
)


def _has(*modules: str) -> bool:
    return all(importlib.util.find_spec(name) is not None for name in modules)


class EnsembleTests(unittest.TestCase):
    @unittest.skipUnless(_has("torch"), "optional torch environment unavailable")
    def test_positive_candidate_comparison_keeps_fixed_threshold_and_model_identity(
        self,
    ):
        from PIL import Image
        from ml_training.compare_candidate import compare
        from ml_training.evaluate_ensemble import file_sha

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            (data / "images/val").mkdir(parents=True)
            (data / "labels/val").mkdir(parents=True)
            Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(
                data / "images/val/a.png"
            )
            (data / "labels/val/a.txt").write_text("0 0.5 0.5 0.5 0.5")
            baseline = root / "baseline.pt"
            baseline.write_bytes(b"baseline")
            candidate = root / "after/run/weights/best.pt"
            candidate.parent.mkdir(parents=True)
            candidate.write_bytes(b"candidate")
            selection = root / "selection.json"
            selection.write_text(
                json.dumps(
                    {
                        "weights": str(baseline),
                        "sha256": file_sha(baseline),
                        "confidence_threshold": 0.4,
                    }
                )
            )
            fingerprint = dataset_fingerprint(data)
            (root / "after/candidate.json").write_text(
                json.dumps(
                    {
                        "training_completed": True,
                        "dataset_sha256": fingerprint,
                        "positive_only": True,
                    }
                )
            )
            cache = root / "baseline-cache.json"
            cache.write_text(
                json.dumps(
                    {
                        "identity": {
                            "weights_sha256": file_sha(baseline),
                            "dataset_sha256": fingerprint,
                        },
                        "predictions": {"a.png": [[8, 8, 24, 24, 0.8]]},
                    }
                )
            )
            with patch(
                "ml_training.compare_candidate.predict_cache",
                return_value={"a.png": [[8, 8, 24, 24, 0.35]]},
            ):
                result = compare(selection, data, cache, candidate, root / "out")
            self.assertEqual(result["before_world"]["tp"], 1)
            self.assertEqual(result["after_positive_only"]["tp"], 0)
            self.assertFalse(result["selected_model_changed"])
            baseline.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                compare(selection, data, cache, candidate, root / "bad")

    @unittest.skipUnless(
        _has("matplotlib"), "optional matplotlib environment unavailable"
    )
    def test_review_preview_handles_vendor_without_small_or_empty_samples(self):
        import csv
        from PIL import Image
        from ml_training.review_training_labels import make_preview

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "images/train").mkdir(parents=True)
            (root / "labels/train").mkdir(parents=True)
            rows = []
            for vendor in ("Kavo", "Meyer", "Newtom"):
                image = root / "images/train" / f"{vendor}.png"
                Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(image)
                (root / "labels/train" / f"{vendor}.txt").write_text(
                    "0 0.5 0.5 0.8 0.8"
                )
                rows.append(
                    {
                        "vendor": vendor,
                        "case": vendor,
                        "slice": 1,
                        "image": str(image),
                        "reason": "provided_positive",
                        "short_side_px": 25.6,
                    }
                )
            with (root / "review-queue.csv").open(
                "w", encoding="utf-8-sig", newline=""
            ) as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            make_preview(root)
            self.assertTrue((root / "review-preview.png").exists())
            self.assertIn(
                "no empty sample",
                (root / "preview-index.csv").read_text(encoding="utf-8-sig"),
            )

    def test_source_rectangles_encode_with_half_pixel_edges_and_clip(self):
        from ml_training.review_training_labels import encoded_boxes

        rows = np.array([[2, 0, -1, -1, 5, 10], [3, 0, 0, 0, 1, 1]], dtype=float)
        self.assertEqual(
            encoded_boxes(rows, 2, 8, 4),
            ["0 0.50000000 0.50000000 1.00000000 1.00000000"],
        )
        self.assertEqual(encoded_boxes(rows, 1, 8, 4), [])
        with self.assertRaises(ValueError):
            encoded_boxes([[2, 0, 1, 1, 1, 1]], 2, 8, 4)

    def test_label_audit_exports_serializable_counts_and_train_only_positive_list(self):
        from ml_training.native_tiles import audit
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mapping = {}
            for split in ("train", "val"):
                (root / "images" / split).mkdir(parents=True)
                (root / "labels" / split).mkdir(parents=True)
                for name in ("positive", "empty"):
                    Image.fromarray(np.zeros((8, 8, 3), dtype=np.uint8)).save(
                        root / "images" / split / f"{name}.png"
                    )
                    (root / "labels" / split / f"{name}.txt").write_text(
                        "0 0.5 0.5 0.5 0.5" if name == "positive" else ""
                    )
                    mapping[f"{split}/{name}"] = {"case": split, "slice": 0}
            (root / "mapping.json").write_text(json.dumps(mapping))
            audit(root, root)
            report = json.loads((root / "audit.json").read_text(encoding="utf-8"))
            self.assertEqual(report["train"]["short_side_below_16px"], 1)
            self.assertEqual(report["train"]["unlabelled_images"], 1)
            self.assertFalse(report["clinical_label_review_completed"])
            rows = (root / "train-positive-only.txt").read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                rows, [(root / "images/train/positive.png").resolve().as_posix()]
            )

    @unittest.skipUnless(_has("torch"), "optional torch environment unavailable")
    def test_tile_coordinates_and_merge_preserve_geometry(self):
        from ml_training.evaluate_native_tiles import restore, merge

        restored = restore([[10, 20, 30, 40, 0.8]], 100, 200)
        np.testing.assert_allclose(restored, [[55, 110, 65, 120, 0.8]])
        self.assertEqual(
            len(merge(restored + [[55, 110, 65, 120, 0.7], [0, 0, 10, 10, 0.6]])), 2
        )
        self.assertEqual(merge([]), [])
        with self.assertRaises(ValueError):
            restore([], 0, 0, 0)

    def test_native_xy_retains_axial_pairs_and_exact_baseline_intensity(self):
        from ml_training.native_tiles import native_axial, windows

        raw = np.arange(8 * 10 * 12, dtype=float).reshape(8, 10, 12)
        reduced = raw.reshape(4, 2, 5, 2, 6, 2).mean(axis=(1, 3, 5))
        low, high = np.percentile(reduced[::2, ::2, ::2], (1, 99.9))
        reference = np.uint8(np.clip((reduced - low) / (high - low), 0, 1) * 255 + 0.5)
        native, _ = native_axial(raw, reference)
        self.assertEqual(native.shape, (4, 10, 12))
        expected = np.uint8(
            np.clip((raw.reshape(4, 2, 10, 12).mean(1) - low) / (high - low), 0, 1)
            * 255
            + 0.5
        )
        np.testing.assert_array_equal(native, expected)
        with self.assertRaises(ValueError):
            native_axial(raw, np.zeros_like(reference))
        covered = np.zeros((53, 87), dtype=bool)
        for x0, y0, x1, y1 in windows(87, 53, 32):
            covered[y0:y1, x0:x1] = True
            self.assertLessEqual(x1 - x0, 32)
        self.assertTrue(covered.all())
        self.assertEqual(windows(10, 12, 32), [(0, 0, 10, 12)])
        with self.assertRaises(ValueError):
            windows(10, 10, 32, 1)

    @unittest.skipUnless(_has("torch"), "optional torch environment unavailable")
    def test_holdout_export_rejects_leakage_and_does_not_select_threshold(self):
        from ml_training.evaluate_holdout import export_test, fixed_metrics
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepared = root / "prepared"
            prepared.mkdir()
            np.savez(
                prepared / "T01.npz",
                voxels=np.arange(32, dtype=np.uint8).reshape(2, 4, 4),
                rects=np.array([[0, 0, 0, 0, 2, 2]]),
                split="test",
                snapshot="test-sha",
                preprocessing="axial_mean2_p1_p99.9_u8_v1",
                vendor="Meyer",
            )
            manifest = {
                "cases": {
                    "T01": {"used": True, "split": "test", "person": "T01"},
                    "A01": {"used": True, "split": "train", "person": "A01"},
                }
            }
            seen = {"train/a": {"case": "A01", "snapshot": "train-sha"}}
            mapping, targets = export_test(prepared, root / "data", manifest, seen)
            self.assertEqual(len(mapping), 2)
            np.testing.assert_allclose(targets[0], [[0.5, 0.5, 2.5, 2.5]])
            with Image.open(root / "data/images/test/sample_000000.png") as picture:
                self.assertEqual(tuple(np.array(picture)[0, 0]), (0, 0, 16))
            with self.assertRaises(ValueError):
                export_test(
                    prepared,
                    root / "bad",
                    manifest,
                    {"val/a": {"case": "T01", "snapshot": "other"}},
                )
            with self.assertRaises(ValueError):
                export_test(
                    prepared,
                    root / "bad",
                    manifest,
                    {"val/a": {"case": "other", "snapshot": "test-sha"}},
                )
            metrics = fixed_metrics([[[0, 0, 10, 10, 0.35]]], [[[0, 0, 10, 10]]], 0.4)
            self.assertEqual((metrics["tp"], metrics["fn"]), (0, 1))
            self.assertNotIn("best_f1_point", metrics)

    @unittest.skipUnless(_has("yaml"), "optional pyyaml environment unavailable")
    def test_finetune_sampling_repeats_only_small_training_images(self):
        from ml_training.finetune_data import prepare

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in ("images/train", "images/val", "labels/train"):
                (root / folder).mkdir(parents=True)
            mapping = {"val/heldout": {"case": "V"}}
            for index, size in enumerate((0.1, 0.2, 0.3, 0.4)):
                (root / f"images/train/{index}.png").write_bytes(b"fixture")
                (root / f"labels/train/{index}.txt").write_text(
                    f"0 0.5 0.5 {size} {size}\n"
                )
                mapping[f"train/{index}"] = {"case": "T"}
            (root / "mapping.json").write_text(json.dumps(mapping))
            prepare(root, root / "out")
            rows = (root / "out/train.txt").read_text().splitlines()
            self.assertEqual(len(rows), 5)
            self.assertEqual(
                rows.count((root / "images/train/0.png").resolve().as_posix()), 2
            )
            self.assertTrue(all("images/train/" in row for row in rows))
            (root / "images/train/empty.png").write_bytes(b"fixture")
            (root / "labels/train/empty.txt").write_text("")
            mapping["train/empty"] = {"case": "T"}
            (root / "mapping.json").write_text(json.dumps(mapping))
            prepare(root, root / "positive", positive_only=True)
            positive = (root / "positive/train.txt").read_text().splitlines()
            self.assertEqual(len(positive), 4)
            self.assertEqual(len(set(positive)), 4)
            self.assertTrue(all("empty" not in row for row in positive))
            sampling = json.loads((root / "positive/sampling.json").read_text())
            self.assertEqual(sampling["excluded_empty_label_images"], 1)
            self.assertEqual(sampling["extra_train_samples"], 0)
            mapping["val/heldout"]["case"] = "T"
            (root / "mapping.json").write_text(json.dumps(mapping))
            with self.assertRaises(ValueError):
                prepare(root, root / "bad")

    def test_context_rescue_never_uses_other_patients_or_distant_slices(self):
        from ml_training.recover_misses import context_rescue

        rows = [
            [[0, 0, 10, 10, 0.2]],
            [[0, 0, 10, 10, 0.9]],
            [[0, 0, 10, 10, 0.9]],
            [[0, 0, 10, 10, 0.9]],
        ]
        metadata = [
            {"case": "A", "slice": 1},
            {"case": "A", "slice": 2},
            {"case": "B", "slice": 1},
            {"case": "A", "slice": 8},
        ]
        self.assertEqual(context_rescue(rows, metadata, 0.15, 2)[0], [])
        self.assertEqual(context_rescue(rows, metadata, 0.15, 1)[0], rows[0])
        self.assertEqual(context_rescue(rows, metadata, 0.15, 1)[1], rows[1])
        rows[0].append([1, 0, 11, 10, 0.9])
        self.assertEqual(context_rescue(rows, metadata, 0.15, 1)[0], [rows[0][1]])
        with self.assertRaises(ValueError):
            context_rescue(rows, metadata[:-1])

    def test_rescue_keeps_primary_and_adds_only_distinct_confident_backup(self):
        from ml_training.recover_misses import rescue, matched_targets

        primary = [[0, 0, 10, 10, 0.45]]
        backup = [[1, 0, 11, 10, 0.9], [30, 30, 40, 40, 0.6], [60, 60, 70, 70, 0.2]]
        result = rescue(primary, backup)
        self.assertEqual(result, primary + [backup[1]])
        self.assertEqual(
            matched_targets(result, [[0, 0, 10, 10], [30, 30, 40, 40]]), {0, 1}
        )
        self.assertEqual(matched_targets(primary * 2, [[0, 0, 10, 10]]), {0})
        self.assertEqual(rescue([], []), [])
        with self.assertRaises(ValueError):
            rescue(primary, backup, iou=0)

    @unittest.skipUnless(
        _has("ultralytics"), "optional ultralytics environment unavailable"
    )
    def test_full_comparison_reports_a_tradeoff_without_claiming_improvement(self):
        from PIL import Image
        from ml_training import evaluate_ensemble as evaluation

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            (data / "images/val").mkdir(parents=True)
            (data / "labels/val").mkdir(parents=True)
            for name in ("one", "two"):
                Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(
                    data / "images/val" / f"{name}.png"
                )
            (data / "labels/val/one.txt").write_text("0 0.5 0.5 0.5 0.5\n")
            (data / "labels/val/two.txt").write_text("")
            (data / "mapping.json").write_text(
                json.dumps({"val/one": {"case": "K01"}, "val/two": {"case": "K01"}})
            )
            weights = []
            for model in ("first", "second"):
                path = root / model / "run/weights/best.pt"
                path.parent.mkdir(parents=True)
                path.write_bytes(model.encode())
                weights.append(path)
            (root / "second/candidate.json").write_text(
                json.dumps({"dataset_sha256": dataset_fingerprint(data)})
            )
            first = {"one.png": [[8, 8, 24, 24, 0.9]], "two.png": []}
            second = {"one.png": [[9, 8, 25, 24, 0.8]], "two.png": [[1, 1, 4, 4, 0.6]]}
            with patch.object(
                evaluation, "predict_cache", side_effect=[first, second]
            ), patch.object(
                sys,
                "argv",
                [
                    "evaluate",
                    str(data),
                    str(weights[0]),
                    str(weights[1]),
                    str(root / "out"),
                ],
            ):
                evaluation.main()
            result = json.loads((root / "out/comparison.json").read_text())
            self.assertEqual(result["images"], 2)
            self.assertFalse(result["independent_test_run"])
            self.assertFalse(result["precision_and_recall_improved_together"])
            self.assertTrue((root / "out/examples.png").exists())

    def test_input_identity_tracks_labels_but_ignores_model_caches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "label.txt").write_text("original")
            before = dataset_fingerprint(root)
            (root / "clip.pt").write_bytes(b"cache")
            self.assertEqual(before, dataset_fingerprint(root))
            (root / "label.txt").write_text("changed")
            self.assertNotEqual(before, dataset_fingerprint(root))

    @unittest.skipUnless(
        _has("matplotlib"), "optional matplotlib environment unavailable"
    )
    def test_comparison_picture_is_generated_from_fixed_examples(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = []
            mapping = {}
            for index, case in enumerate(("K01", "M01", "N01", "K01")):
                path = root / f"{index}.png"
                Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(path)
                paths.append(path)
                mapping[f"val/{path.stem}"] = {"case": case}
            (root / "mapping.json").write_text(json.dumps(mapping))
            targets = [[[5, 5, 15, 15]], [[5, 5, 15, 15]], [[5, 5, 15, 15]], []]
            predictions = [
                [[5, 5, 15, 15, 0.9]],
                [[5, 5, 15, 15, 0.9]],
                [[5, 5, 15, 15, 0.9]],
                [],
            ]
            metrics = [{"best_f1_point": {"threshold": 0.25}}] * 3
            save_examples(
                root,
                paths,
                targets,
                predictions,
                predictions,
                predictions,
                metrics,
                root,
            )
            with Image.open(root / "examples.png") as image:
                self.assertGreater(image.width, 100)

    def test_selection_prefers_improving_precision_and_recall_together(self):
        def point(p, r):
            return {"precision_lower_bound": p, "recall": r, "f1": 2 * p * r / (p + r)}

        baseline = point(0.8, 0.5)
        tradeoff = point(0.7, 0.9)
        improved = point(0.85, 0.6)
        comparison = {
            "first": {"best_f1_point": baseline},
            "second": {"best_f1_point": point(0.6, 0.5)},
            "fusion_iou_0.3": {"operating_points": [tradeoff]},
            "fusion_iou_0.7": {"operating_points": [improved]},
        }
        _, name, selected, success = select_ensemble(comparison)
        self.assertEqual(name, "fusion_iou_0.7")
        self.assertEqual(selected, improved)
        self.assertTrue(success)
        del comparison["fusion_iou_0.7"]
        self.assertFalse(select_ensemble(comparison)[3])

    def test_fusion_weights_coordinates_and_preserves_single_model_detections(self):
        first = [[0, 0, 10, 10, 0.8], [30, 30, 40, 40, 0.6]]
        second = [[2, 0, 12, 10, 0.4], [50, 50, 60, 60, 0.2]]
        fused = fuse_two(first, second, 0.5)
        self.assertEqual(len(fused), 3)
        np.testing.assert_allclose(fused[0], [2 / 3, 0, 10 + 2 / 3, 10, 0.6])
        self.assertAlmostEqual(fused[1][4], 0.3)
        self.assertAlmostEqual(fused[2][4], 0.1)

    def test_a_box_is_not_used_twice(self):
        self.assertEqual(
            len(
                fuse_two(
                    [[0, 0, 10, 10, 0.9], [1, 0, 11, 10, 0.8]], [[0, 0, 10, 10, 0.7]]
                )
            ),
            2,
        )
        self.assertEqual(fuse_two([], []), [])

    def test_invalid_input_is_rejected(self):
        for boxes in (
            [[0, 0, 10, 10, float("nan")]],
            [[0, 0, 10, 10, 1.1]],
            [[10, 0, 0, 10, 0.5]],
            [[0, 0, 1, 1, 0.5, 0]],
        ):
            with self.assertRaises(ValueError):
                checked(boxes)

    @unittest.skipUnless(
        _has("ultralytics"), "optional ultralytics environment unavailable"
    )
    def test_perfect_detection_and_duplicate_accounting(self):
        targets = [[[0, 0, 10, 10]], []]
        predictions = [
            [[0, 0, 10, 10, 0.9], [0, 0, 10, 10, 0.8]],
            [[20, 20, 30, 30, 0.7]],
        ]
        metrics = score(predictions, targets)
        point = next(
            point for point in metrics["operating_points"] if point["threshold"] == 0.25
        )
        self.assertEqual((point["tp"], point["fp"], point["fn"]), (1, 2, 0))
        self.assertGreater(metrics["map50"], 0.99)

    @unittest.skipUnless(
        _has("ultralytics"), "optional ultralytics environment unavailable"
    )
    def test_complementary_models_can_cover_both_targets(self):
        target = [[[0, 0, 10, 10], [30, 30, 40, 40]]]
        first = [[0, 0, 10, 10, 0.9]]
        second = [[30, 30, 40, 40, 0.8]]
        single = score([first], target)["best_f1_point"]
        combined = score([fuse_two(first, second)], target)["best_f1_point"]
        self.assertEqual(single["recall"], 0.5)
        self.assertEqual(
            (combined["precision_lower_bound"], combined["recall"]), (1, 1)
        )


if __name__ == "__main__":
    unittest.main()
