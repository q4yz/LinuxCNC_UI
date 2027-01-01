// Facade for the HAL surface of the machine backend (the Debug page's
// pin tree, pin values).

import { HalService } from "../../generated/api/services/HalService";
import type { HalLayoutResponse } from "../../generated/api/models/HalLayoutResponse";
import type { HalPinStatesResponse } from "../../generated/api/models/HalPinStatesResponse";
import type { HalPinValuesResponse } from "../../generated/api/models/HalPinValuesResponse";

// A plain object, not frozen: tests stub its methods.
export const halFacade = {
    /**
     * Every HAL pin (IN and OUT) from `GET /api/v1/hal/layout`, for the
     * Debug page's pin tree. `null` on any HTTP / network failure.
     */
    // @intent:INT-0465 Facade for the HAL surface of the machine backend
    async fetchLayout(): Promise<HalLayoutResponse | null> {
        try {
            return await HalService.getLayoutApiV1HalLayoutGet();
        } catch (err: unknown) {
            console.error("[halFacade] Failed to fetch HAL layout", err);
            return null;
        }
    },

    /**
     * Every HAL pin with its current value, read fresh by the backend
     * (`GET /api/v1/hal/pins`, uncached — unlike `fetchLayout`). Used by
     * the debug view; call again to refresh. `null` on failure.
     */
    // @intent:INT-0465 Facade for the HAL surface of the machine backend
    async fetchPinStates(): Promise<HalPinStatesResponse | null> {
        try {
            return await HalService.getHalPinStates();
        } catch (err: unknown) {
            console.error("[halFacade] Failed to read HAL pin states", err);
            return null;
        }
    },

    /**
     * Current values of the given pins (`POST /api/v1/hal/pins/values`,
     * in-process `hal.get_value` — cheap enough for the debug view's 1 Hz
     * poll of the pins on screen). `null` on failure.
     */
    // @intent:INT-0465 Facade for the HAL surface of the machine backend
    async readPinValues(pins: string[]): Promise<HalPinValuesResponse | null> {
        if (pins.length === 0) return { values: {}, read_at: new Date().toISOString() };
        try {
            return await HalService.readHalPinValues({ pins });
        } catch (err: unknown) {
            console.error("[halFacade] Failed to read HAL pin values", err);
            return null;
        }
    },
};

export default halFacade;
