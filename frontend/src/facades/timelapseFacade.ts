// Timelapse facade (machine backend ``/api/v1/timelapse``): the recorded
// prints, their frames and videos. Recording itself is the machine-wide
// setting ``timelapse.enabled`` (settingsFacade). Frames and videos are
// plain same-origin URLs for <img> / <video> (like the camera stream).

import { TimelapseService } from "../../generated/api/index";
import type { Timelapse, TimelapseList } from "../../generated/api/index";
import { settingsFacade } from "./settingsFacade";

export type { Timelapse, TimelapseList };

export const TIMELAPSE_ENABLED_KEY = "timelapse.enabled";

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
const base = (id: string): string => `/api/v1/timelapse/${encodeURIComponent(id)}`;

export const timelapseFacade = {
  list: (): Promise<TimelapseList> => TimelapseService.listTimelapses(),
  remove: (id: string): Promise<void> => TimelapseService.deleteTimelapse(id),
  /** Keep it: a new print no longer drops it from the last three. */
  save: (id: string): Promise<void> => TimelapseService.saveTimelapse(id),
  setEnabled: (enabled: boolean) => settingsFacade.write(TIMELAPSE_ENABLED_KEY, enabled),
  /** Frame ``index`` (1-based) of a timelapse, a JPEG. */
  frameUrl: (id: string, index: number): string => `${base(id)}/frames/${index}`,
  /** The rendered MP4 (``video`` in the listing). */
  videoUrl: (id: string): string => `${base(id)}/video`,
};

export default timelapseFacade;
