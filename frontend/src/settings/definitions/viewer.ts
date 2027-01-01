// The machine itself in the 3D viewer (the viewer's display options are per
// browser: composables/useViewerGridSetting.ts and friends).
import { MachinePartsSetting } from "../types/MachinePartsSetting";

export const machineParts = new MachinePartsSetting(
  "3D machine model",
  "Machine parts",
  "viewer.machine_parts",
  {
    description: "Models of your machine (STL, OBJ or 3MF) for the 3D viewer. For each part choose which axes move it, and in which direction: nothing for the frame, +Y for the beam, +X +Y for the head, −Z for a bed that goes down as Z goes up.",
  },
);
