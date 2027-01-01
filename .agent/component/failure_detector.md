# Print-failure detector: exchange or add one

Spaghetti detection is built so that the part that judges a picture can be
swapped without touching the rest (a wish of the operator, 2026-12-22).

| Part | File (`backend/machine/services/vision/`) | Changes with a new detector |
|---|---|---|
| Interface | `detectors/base.py` `FailureDetector` | no |
| Registry | `detectors/__init__.py` `DETECTORS` | one line |
| Detector | `detectors/<id>.py` | **new file** |
| Its process | `detector_worker.py`, `DetectorProcess.py` | no |
| When to look, how often, warn / pause | `SpaghettiService.py` | no |
| Choice in the UI | `frontend/src/settings/definitions/smart.ts` `spaghettiDetector` | one line |

## Adding one

1. `detectors/my_detector.py`, a subclass of `FailureDetector`:

   ```python
   class MyDetector(FailureDetector):
       id = "my_detector"          # setting value and folder name, never reuse one
       name = "My detector"
       license = "MIT"             # of the model too; shown to the operator
       source = "https://..."
       thresholds = {"low": 0.9, "normal": 0.7, "high": 0.5}   # its own scale

       def installed(self) -> bool: ...      # quick, no imports of heavy libraries
       def install(self) -> None: ...        # download into self.folder
       def load(self) -> None: ...           # once per process
       def score(self, jpeg: bytes) -> float: ...   # 0 fine ... 1 failed
   ```

   Raise `DetectorError("text for the operator")` when something fails.
2. Register it in `detectors/__init__.py`.
3. Add its option in `smart.ts`. A test fails while the option is missing.
4. Run `pytest tests/test_spaghetti.py` in `backend/machine`, then *Test now*
   (Calibration -> Spaghetti detection) with a good and a failed print.

A detector need not run on the machine: `score()` may as well send the
picture to a stronger computer. `installed()` is then `True`, and the UI
option must say that pictures leave the machine.

## Rules

- `install()`, `load()` and `score()` run only in the worker process (nice 15,
  first to go when memory runs out). `installed()` runs in the machine
  backend every second. Import heavy libraries inside the methods.
- One thread. The other cores belong to LinuxCNC. Aim at 150 MB and a few
  seconds per picture on a CB1 (1 GB).
- No `cv2` (`context/LESSONS_LEARNED.md` 4.1).
- Do not put a model into this repository unless its licence allows it under
  MIT. Download it from a fixed version and check its SHA-256.
- Libraries go into `self.folder`, not into the venv or `requirements*.txt`.

## The one there is: PrintGuard Light

`detectors/printguard_light.py`: MobileNetV4 (10 MB, ONNX) from
[PrintGuard](https://github.com/oliverbravery/PrintGuard) v3.1.1, on
onnxruntime. The model is **AGPL-3.0-only** (or commercial from its author);
the operator accepted that on 2026-12-22. It is therefore not in this
repository: it is downloaded with its licence when the operator switches the
detection on. Do not bundle it in a release or an image without looking at
that licence again.

Measured on a PC, 2026-12-22: 113 MB for the process, 83 MB on the disk,
about 20 ms per 1280 x 720 picture (a CB1 is much slower, not measured).
Photos from public data sets, scored one by one: loose tangles 0.93 ... 0.98,
intact parts up to 0.12, a small grey tangle 0.68, a thin flat mesh lying on
the bed 0.03 (missed). Normal alarms from 0.75, PrintGuard's own default.
