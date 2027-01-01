// The empty-bed check (machine backend, ``/api/v1/bed-check``): pictures of
// the empty bed, a test, "home anyway". On / off is the setting
// ``smart.bed_check``. Pictures are plain same-origin URLs for <img>.

import { BedCheckService } from "../../generated/api/index";
import type { BedArea, BedCheckHold, BedCheckResult, BedCheckState, BedPoint } from "../../generated/api/index";

export type { BedArea, BedCheckHold, BedCheckResult, BedCheckState, BedPoint };

const BASE = "/api/v1/bed-check";

export const bedCheckFacade = {
  state: (): Promise<BedCheckState> => BedCheckService.getBedCheck(),
  /** X and Y only: the head as the check sees it. */
  homeXy: (): Promise<void> => BedCheckService.bedCheckHomeXy(),
  /** Takes a new picture; its number. */
  takePicture: (): Promise<number> => BedCheckService.bedCheckTakePicture(),
  /** Keep the picture last taken as the empty bed. */
  addReference: (corners: BedPoint[], hidden: BedArea | null): Promise<BedCheckState> =>
    BedCheckService.bedCheckAddReference({ corners, hidden }),
  deleteReference: (id: number): Promise<BedCheckState> => BedCheckService.bedCheckDeleteReference(id),
  /** Look now; nothing moves. */
  test: (): Promise<BedCheckResult> => BedCheckService.bedCheckTest(),
  /** The next homing runs without the check. */
  skipNext: (): Promise<void> => BedCheckService.bedCheckSkipNext(),
  dismiss: (): Promise<void> => BedCheckService.bedCheckDismiss(),
  /** The picture last taken; ``picture`` only defeats the browser's cache. */
  pictureUrl: (picture: number): string => `${BASE}/picture?n=${picture}`,
  referenceUrl: (id: number): string => `${BASE}/references/${id}/picture`,
};

export default bedCheckFacade;
