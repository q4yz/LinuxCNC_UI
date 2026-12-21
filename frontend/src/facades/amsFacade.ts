// The AMS filament unit (machine backend, ``/api/v1/ams``; its state
// arrives in the 1 Hz base-thread snapshot, not on an endpoint of its own).
// Only this facade touches the generated OpenAPI client for it.

import { AmsService } from "../../generated/api/index";
import type { AmsStateResponse } from "../../generated/api/index";

export type AmsState = AmsStateResponse;

export const amsFacade = {
  /** Load slot 0-3 or unload (-1) — runs M640 through MDI (park, cut, change, purge). */
  change: (slot: number): Promise<AmsState> => AmsService.amsChangeTool({ slot }),
  feed: (index: number, length: number, speed: number): Promise<AmsState> =>
    AmsService.amsFeed(index, { length, speed }),
  unwind: (index: number, length: number, speed: number): Promise<AmsState> =>
    AmsService.amsUnwind(index, { length, speed }),
  /** After handling filament by hand: say which slot is really loaded (-1: none). */
  setCurrent: (slot: number): Promise<AmsState> => AmsService.amsSetCurrentSlot({ slot }),
};

export default amsFacade;
