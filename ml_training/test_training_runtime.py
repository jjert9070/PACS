"""Independent synthetic device, checkpoint and inference tests. No patient data."""

import json
import random
import tempfile
import unittest
import sys
import importlib.util
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import numpy as np

HAS_TORCH = importlib.util.find_spec("torch") is not None
if HAS_TORCH:
    import torch
    from ml_training import train
else:
    torch = None
    train = None


class RuntimeTests(unittest.TestCase):
    def test_progress_file_lock_does_not_interrupt_training(self):
        from ml_training.live_progress import write_progress

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            state = {"history": [1.0], "validation": []}
            write_progress(out, "training", 1, 10, state, 1)
            with (
                patch.object(
                    Path, "replace", side_effect=PermissionError("file locked")
                ),
                self.assertWarnsRegex(RuntimeWarning, "training continues"),
            ):
                write_progress(out, "training", 2, 10, state, 2)
            self.assertEqual(json.loads((out / "progress.json").read_text())["step"], 1)
            write_progress(out, "training", 3, 10, state, 3)
            self.assertEqual(json.loads((out / "progress.json").read_text())["step"], 3)
            write_progress(out, "training", 0, 0, state, 3)
            self.assertEqual(
                json.loads((out / "progress.json").read_text())["percent"], 0.0
            )
            self.assertTrue((out / "progress.html").exists())
            with self.assertRaises(ValueError):
                write_progress(
                    out,
                    "training",
                    4,
                    10,
                    {"history": [float("nan")], "validation": []},
                    4,
                )

    @unittest.skipUnless(
        HAS_TORCH and importlib.util.find_spec("ultralytics"),
        "optional YOLO environment unavailable",
    )
    def test_yolo_progress_accepts_dictionary_losses(self):
        from ml_training import train_yolo_candidate as candidate

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "yolo-data").mkdir()
            (root / "yolo-data/dataset.yaml").write_text("synthetic")
            callbacks = {}

            def fake_train(**kwargs):
                save_dir = root / "out/run"
                save_dir.mkdir(parents=True, exist_ok=True)
                (save_dir / "results.csv").write_text(
                    "epoch,metrics/mAP50-95(B)\n1,0.1\n", encoding="utf-8"
                )
                model.trainer = SimpleNamespace(save_dir=save_dir)
                trainer = SimpleNamespace(
                    epoch=0,
                    epochs=100,
                    batch_size=2,
                    train_loader=[1, 2],
                    plot_idx=[],
                    tloss={"box": torch.tensor(1.0), "cls": torch.tensor(2.0)},
                    metrics={"metrics/precision(B)": 0.5, "metrics/recall(B)": 0.25},
                )
                callbacks["on_train_start"](trainer)
                callbacks["on_train_epoch_start"](trainer)
                callbacks["on_fit_epoch_end"](trainer)
                self.assertIn(0, trainer.plot_idx)
                return SimpleNamespace(results_dict={"synthetic": True})

            model = SimpleNamespace(
                add_callback=lambda name, fn: callbacks.update({name: fn}),
                train=fake_train,
            )
            with patch.object(
                candidate, "YOLO", return_value=model
            ) as loader, patch.object(candidate.webbrowser, "open"), patch.object(
                sys,
                "argv",
                [
                    "candidate",
                    str(root / "prepared"),
                    str(root / "out"),
                    "--model",
                    "yolov8m-worldv2.pt",
                ],
            ):
                candidate.main()
            loader.assert_called_once_with("yolov8m-worldv2.pt")
            progress = json.loads((root / "out/progress.json").read_text())
            self.assertEqual(progress["loss"], [3.0])
            self.assertTrue(
                json.loads((root / "out/candidate.json").read_text())[
                    "training_completed"
                ]
            )

    def test_dashboard_early_stopping_is_not_a_crash(self):
        from ml_training.live_site import status

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "run").mkdir()
            (root / "progress.json").write_text(
                json.dumps({"step": 12675, "total": 32500, "percent": 39})
            )
            (root / "candidate.json").write_text(
                json.dumps(
                    {
                        "training_completed": True,
                        "epochs_completed": 38,
                        "epochs_planned": 100,
                        "best_epoch": 13,
                        "stop_reason": "early_stopping",
                    }
                )
            )
            (root / "run/results.csv").write_text(
                "epoch,metrics/mAP50(B),metrics/recall(B)\n38,0.24,0.41\n"
            )
            (root / "learning-curves.png").touch()
            result = status(root)
            self.assertTrue(result["finished"])
            self.assertFalse(result["stale"])
            self.assertEqual(
                (result["epoch"], result["step"], result["percent"]), (38, 12350, 38)
            )
            self.assertEqual(result["best_epoch"], 13)

    @unittest.skipUnless(HAS_TORCH, "optional torch environment unavailable")
    def test_cli_pause_resume_matches_uninterrupted_cpu(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepared = root / "prepared"
            prepared.mkdir()
            np.savez_compressed(
                prepared / "synthetic.npz",
                voxels=np.full((5, 192, 192), 100, np.uint8),
                rects=np.array([[k, 0, 40, 50, 100, 110] for k in range(5)], float),
                split="train",
                snapshot="synthetic",
                preprocessing="synthetic-v1",
            )

            def run(out, minutes, resume=None):
                argv = [
                    "train",
                    str(prepared),
                    str(out),
                    "--epochs",
                    "5",
                    "--minutes",
                    str(minutes),
                    "--device",
                    "cpu",
                    "--threads",
                    "2",
                    "--detect",
                ]
                if resume:
                    argv += ["--resume", str(resume)]
                with patch.object(sys, "argv", argv):
                    train.main()

            run(root / "full", 10)
            run(root / "resumed", 1e-9)
            paused = torch.load(
                root / "resumed/checkpoints/latest.pt",
                weights_only=True,
                map_location="cpu",
            )
            self.assertEqual(paused["state"]["step"], 1)
            self.assertEqual(paused["state"]["next_batch"], 1)
            run(root / "resumed", 10, root / "resumed/checkpoints/latest.pt")
            full = torch.load(
                root / "full/model.pt", weights_only=True, map_location="cpu"
            )
            resumed = torch.load(
                root / "resumed/model.pt", weights_only=True, map_location="cpu"
            )
            for key in full:
                self.assertTrue(torch.equal(full[key], resumed[key]), key)
            record = json.loads((root / "resumed/run.json").read_text())
            self.assertEqual(record["epochs_done"], 5)
            self.assertEqual(record["steps"], 10)
            self.assertTrue((root / "resumed/progress.html").exists())

    @unittest.skipUnless(HAS_TORCH, "optional torch environment unavailable")
    def test_validation_metric_matching_and_duplicate_predictions(self):
        case = {"rects": np.array([[0, 0, 10, 20, 30, 40]], dtype=float)}
        with patch.object(
            train,
            "detect",
            return_value=[[0, 10, 20, 30, 40, 0.9], [0, 10, 20, 30, 40, 0.8]],
        ):
            metric = train.validation_metrics(None, {"synthetic": case})
        self.assertEqual((metric["tp"], metric["fp"], metric["fn"]), (1, 1, 0))
        self.assertAlmostEqual(metric["f1"], 2 / 3)

    @unittest.skipUnless(HAS_TORCH, "optional torch environment unavailable")
    def test_device_selection(self):
        with patch.object(torch.cuda, "is_available", return_value=False):
            self.assertEqual(str(train.select_device("auto")), "cpu")
            with self.assertRaisesRegex(ValueError, "CUDA"):
                train.select_device("cuda")

    def exercise_device(self, device):
        torch.set_num_threads(2)
        torch.manual_seed(2)
        rng = random.Random(2)
        case = {
            "voxels": np.full((1, 192, 192), 100, dtype=np.uint8),
            "rects": np.array([[0, 0, 40, 50, 100, 110]], dtype=float),
        }
        model = train.build_model().to(device)
        optimizer = torch.optim.AdamW(model.parameters(), lr=3e-4)
        scheduler = torch.optim.lr_scheduler.OneCycleLR(
            optimizer, 6e-4, total_steps=4, pct_start=0.1
        )
        picture, target = train.make(case, 0, rng)
        model.train()
        loss = sum(
            model(
                [picture.to(device)], [{k: v.to(device) for k, v in target.items()}]
            ).values()
        )
        self.assertTrue(torch.isfinite(loss).item())
        loss.backward()
        optimizer.step()
        scheduler.step()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.pt"
            config = {"prepared": "synthetic", "epochs": 2}
            state = {
                "epoch": 0,
                "step": 1,
                "next_batch": 1,
                "queue": [("synthetic", 0)],
            }
            train.save_checkpoint(path, model, optimizer, scheduler, state, config, rng)
            expected = (rng.random(), torch.rand(2), np.random.random())
            expected_weights = {
                k: v.detach().cpu().clone() for k, v in model.state_dict().items()
            }
            with torch.no_grad():
                next(model.parameters()).add_(1)
            restored = train.resume_checkpoint(
                path, model, optimizer, scheduler, config, rng
            )
            self.assertEqual(restored, state)
            self.assertEqual(rng.random(), expected[0])
            self.assertTrue(torch.equal(torch.rand(2), expected[1]))
            self.assertEqual(np.random.random(), expected[2])
            self.assertEqual(scheduler.last_epoch, 1)
            for key, value in model.state_dict().items():
                self.assertTrue(torch.equal(value.cpu(), expected_weights[key]))
            with self.assertRaisesRegex(ValueError, "differ"):
                train.resume_checkpoint(
                    path, model, optimizer, scheduler, {"epochs": 3}, rng
                )
            service = Path(directory) / "model.pt"
            train.atomic_save(expected_weights, service)
            cpu_model = train.build_model()
            cpu_model.load_state_dict(
                torch.load(service, map_location="cpu", weights_only=True)
            )
            rows = train.detect(model, case)
            cpu_rows = train.detect(cpu_model, case)
            self.assertEqual(len(rows), len(cpu_rows))
            np.testing.assert_allclose(rows, cpu_rows, atol=1e-3, rtol=1e-4)
            json.dumps(rows, allow_nan=False)
            self.assertTrue(all(len(row) == 6 for row in rows))
        print(
            "verified",
            device,
            "finite loss",
            float(loss.detach()),
            "GPU peak bytes",
            torch.cuda.max_memory_allocated() if device == "cuda" else 0,
            flush=True,
        )

    @unittest.skipUnless(HAS_TORCH, "optional torch environment unavailable")
    def test_cpu_training_checkpoint_and_inference(self):
        self.exercise_device("cpu")

    @unittest.skipUnless(
        HAS_TORCH and torch.cuda.is_available(), "CUDA unavailable"
    )
    def test_cuda_training_checkpoint_and_cpu_loading(self):
        self.exercise_device("cuda")


if __name__ == "__main__":
    unittest.main()
