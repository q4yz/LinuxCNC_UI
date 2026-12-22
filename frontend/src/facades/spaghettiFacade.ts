// Spaghetti detection (machine backend, ``/api/v1/spaghetti``): its state, a
// test, answering its notice. On / off is the setting ``smart.spaghetti``.

import { SpaghettiDetectionService } from "../../generated/api/index";
import type { SpaghettiHold, SpaghettiState, SpaghettiTest } from "../../generated/api/index";

export type { SpaghettiHold, SpaghettiState, SpaghettiTest };

export const spaghettiFacade = {
  state: (): Promise<SpaghettiState> => SpaghettiDetectionService.getSpaghetti(),
  /** Look now; nothing is paused. */
  test: (): Promise<SpaghettiTest> => SpaghettiDetectionService.spaghettiTest(),
  /** Close the notice; ``ignorePrint``: no more looking at this print. */
  dismiss: (ignorePrint: boolean): Promise<void> => SpaghettiDetectionService.spaghettiDismiss(ignorePrint),
  /** ``picture`` only defeats the browser's cache. */
  pictureUrl: (picture: number): string => `/api/v1/spaghetti/picture?n=${picture}`,
};

export default spaghettiFacade;
