// The AMS filament unit (machine backend, ``/api/v1/ams``; its state
// arrives in the 1 Hz base-thread snapshot, not on an endpoint of its own).
// Only this facade touches the generated OpenAPI client for it.

import { AmsService } from "../../generated/api/index";
import type { AmsMaterial as AmsMaterialDto, AmsStateResponse } from "../../generated/api/index";

export type AmsState = AmsStateResponse;
export type AmsMaterial = AmsMaterialDto;

export const amsFacade = {
  /** Load slot 0-3 or unload (-1) — runs M640 through MDI (park, cut, change, purge). */
  change: (slot: number): Promise<AmsState> => AmsService.amsChangeTool({ slot }),
  feed: (index: number, length: number, speed: number): Promise<AmsState> =>
    AmsService.amsFeed(index, { length, speed }),
  unwind: (index: number, length: number, speed: number): Promise<AmsState> =>
    AmsService.amsUnwind(index, { length, speed }),
  /** After handling filament by hand: say which slot is really loaded (-1: none). */
  setCurrent: (slot: number): Promise<AmsState> => AmsService.amsSetCurrentSlot({ slot }),
  /** What is in a slot (the slicer syncs it); null: forget it. */
  setMaterial: (index: number, material: AmsMaterial | null): Promise<AmsState> =>
    material ? AmsService.amsSetMaterial(index, material) : AmsService.amsClearMaterial(index),
};

export default amsFacade;
