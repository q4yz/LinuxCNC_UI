// Machine models facade (system backend ``/api/v1/system/machine-models``):
// the uploaded 3D models of the machine's parts. Which part a model is and
// how it moves is the setting ``viewer.machine_parts``.
import type { BufferGeometry } from "three";
import { MachineModelsService } from "../../generated/api/index";
import { parseModel } from "../helpers/modelLoader";

export const machineModelsFacade = {
  /** Stores the model; returns its file name. Throws with the reason. */
  upload: async (blob: Blob): Promise<string> =>
    // the generated type says ``string``; multipart takes the File itself
    (await MachineModelsService.uploadMachineModel({ file: blob as unknown as string })).file,
  remove: (file: string): Promise<void> => MachineModelsService.deleteMachineModel(file),
  /** The stored model's surfaces. A plain request: the generated client only
   * reads text and JSON. */
  load: async (file: string): Promise<BufferGeometry[]> => {
    const response = await fetch(`/api/v1/system/machine-models/${encodeURIComponent(file)}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return parseModel(file, await response.arrayBuffer());
  },
};

export default machineModelsFacade;
