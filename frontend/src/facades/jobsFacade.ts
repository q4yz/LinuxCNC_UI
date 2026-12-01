// Print statistics facade (machine backend ``/api/v1/jobs``): every job's
// result and the totals (``JobHistory``). Thin pass-through: callers
// report errors.

import { JobsService } from "../../generated/api/index";
import type { JobHistoryResponse, JobRecord, JobTotals } from "../../generated/api/index";

export type { JobHistoryResponse, JobRecord, JobTotals };

export const jobsFacade = {
  history: (limit = 200): Promise<JobHistoryResponse> => JobsService.getJobHistory(limit, 0),
  remove: (id: number): Promise<void> => JobsService.deleteJob(id),
  clear: (): Promise<void> => JobsService.clearJobHistory(),
};

export default jobsFacade;
