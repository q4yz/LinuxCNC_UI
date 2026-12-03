// Slicer uploads (the OctoPrint-compatible API of the system service).
import { CheckboxSetting } from "../types/CheckboxSetting";
import { NumberSetting } from "../types/NumberSetting";

/**
 * The slicer's "Upload and print" starts the file (read by the system
 * service's SlicerUploadService). Off: it is only loaded and started at
 * the machine.
 */
export const slicerAllowStart = new CheckboxSetting(
  "Slicer",
  "Start prints sent from the slicer",
  "slicer.allow_start",
  false,
  {
    order: 0,
    description:
      "\"Upload and print\" in OrcaSlicer / PrusaSlicer / Cura starts the print like the Start button " +
      "(homing and levelling of the file first). The machine must be on and nothing else running. " +
      "Off: the file is only loaded.",
  },
);

/**
 * With "Start prints" on: the job releases the E-stop and switches the
 * machine on itself, and switches it off once the job ended (finished,
 * stopped or failed). Read by the system service's SlicerUploadService.
 */
export const slicerPowerCycle = new CheckboxSetting(
  "Slicer",
  "Power on for the job, off when done",
  "slicer.power_cycle",
  false,
  {
    order: 1,
    description:
      "Needs \"Start prints sent from the slicer\". The print releases the E-stop and switches the " +
      "machine on, then switches it off when the G-code ended (also when it is stopped or fails). " +
      "An E-stop pressed during the print stays an E-stop.",
  },
);

/**
 * The converter merges a run of a slicer's short printing moves into one
 * line when every point stays within this of it (read by the backend's
 * ProgramFileService at each upload; core/path_merge.py). 0: no merging.
 */
export const slicerMergeTolerance = new NumberSetting(
  "Slicer",
  "Merge short moves within",
  "slicer.merge_tolerance",
  0.02,
  { min: 0, max: 0.05, step: 0.005, unit: "mm" },
  {
    order: 2,
    description:
      "Curved walls come from the slicer as hundreds of 0.1-0.3 mm lines, and LinuxCNC slows down " +
      "almost to a stop between such short lines (a small bump on the wall each time). The converter " +
      "merges them into longer lines while the path stays within this distance. Applies to files " +
      "uploaded after the change. 0: no merging.",
  },
);
