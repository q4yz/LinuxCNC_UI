// Temperature Pinia store. Owns the sensor / heater set, the
// rolling 30 s chart history, the unit toggle, and the per-entry
// visibility / colour maps.

import { defineStore, storeToRefs } from "pinia";
import { computed, onScopeDispose, ref, watch, type Ref } from "vue";

import { temperatureUnit, sensorColors as sensorColorsSetting } from "../settings/definitions/temperature";
import { useBaseThreadStore } from "./baseThread";
import { TemperatureUnit } from "../entities";
import { celsiusTo } from "../entities/common/Unit";
import { HeaterReading, type ReadingSet } from "../entities/temperature";

import type { CommandResult } from "../entities";
import {HeaterControlRequest} from "../entities/tools/Heater";
import { temperatureFacade } from "../facades/temperatureFacade";

const TEMPERATURE_ID = "temperature";

// Chart is locked to a fixed 30 s window of 1 s ticks.
const WINDOW_SECONDS = 30;

// Purple fallback color
const FALLBACK_COLOR = "#A855F7";
const DEFAULT_SENSOR_COLORS: Record<string, string> = {};

const STORE_ID = TEMPERATURE_ID;

// Singleton settings client

// @intent:INT-0090 Pinia stores own client state and front the facades
function clone<T>(value: T): T {
    if (typeof structuredClone === "function") {
        try {
            return structuredClone(value);
        } catch (_) {
            // Fall through to JSON path.
        }
    }
    return JSON.parse(JSON.stringify(value));
}

// @intent:INT-0090 Pinia stores own client state and front the facades
function roundTo(value: number, decimals: number): number {
    if (!Number.isFinite(value)) return 0;
    const factor = Math.pow(10, decimals);
    return Math.round(value * factor) / factor;
}

interface ChartSensorShape {
    actual: number;
    target?: number;
}

interface HistoryPoint {
    timestamp: number;
    time: string;
    sensors: Record<string, ChartSensorShape>;
}

// @intent:INT-0090 Pinia stores own client state and front the facades
function readingsToChartShape(readings: ReadingSet): Record<string, ChartSensorShape> {
    const out: Record<string, ChartSensorShape> = {};
    readings.forEach((r) => {
        out[r.id] = {
            actual: r.actualCelsius,
            ...(r instanceof HeaterReading && r.isControllable && { target: r.targetCelsius }),
        };
    });
    return out;
}

export const useTemperatureStore = defineStore(
    STORE_ID,
    () => {
        // --- reactive state ------------------------------------------- //
        const sensors: Ref<Record<string, ChartSensorShape>> = ref({});
        const history: Ref<HistoryPoint[]> = ref([]);
        const windowMs = ref(WINDOW_SECONDS * 1000);
        // Display unit + colours are central UI settings
        // (``settings/definitions/temperature``); their defaults apply
        // until the stored values arrive.
        const unit = computed<TemperatureUnit>(() => temperatureUnit.value ?? TemperatureUnit.CELSIUS);
        const visibleSensors: Ref<Record<string, boolean>> = ref({});
        const sensorColors = computed<Record<string, string>>(() => ({
            ...DEFAULT_SENSOR_COLORS,
            ...(sensorColorsSetting.value ?? {}),
        }));

        // --- helpers -------------------------------------------------- //

        // @intent:INT-0090 Pinia stores own client state and front the facades
        function seedVisibility(readings: ReadingSet) {
            const next: Record<string, boolean> = {};
            readings.forEach((r) => {
                if (typeof visibleSensors.value[r.id] === "boolean") {
                    next[r.id] = visibleSensors.value[r.id];
                } else {
                    next[r.id] = true;
                }
            });
            visibleSensors.value = next;
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        function displayTemp(celsius: number | null | undefined): number {
            if (!Number.isFinite(celsius)) return 0;
            const val = celsius as number;
            return roundTo(celsiusTo(val, unit.value), 2);
        }

        /** Persist the display unit (the setting reports failures itself). */
        // @intent:INT-0090 Pinia stores own client state and front the facades
        async function setUnit(nextUnit: TemperatureUnit): Promise<boolean> {
            return (await temperatureUnit.save(nextUnit)).ok;
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        function toggleSensorVisibility(name: string) {
            const current = visibleSensors.value[name];
            visibleSensors.value = {
                ...visibleSensors.value,
                [name]: !(current !== false),
            };
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        async function setSensorColor(name: string, hex: string) {
            await sensorColorsSetting.setColor(name, hex);
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        function colorFor(name: string): string {
            return sensorColors.value[name] || FALLBACK_COLOR;
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        function snapshot() {
            const now = Date.now();
            const date = new Date(now);
            // @intent:INT-0090 Pinia stores own client state and front the facades
            const pad = (n: number) => n.toString().padStart(2, "0");
            const cents = Math.floor(date.getMilliseconds() / 10);
            const label = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(
                date.getSeconds(),
            )}.${cents.toString().padStart(2, "0")}`;

            history.value.push({
                timestamp: now,
                time: label,
                sensors: clone(sensors.value || {}),
            });
            const cutoff = now - windowMs.value;
            history.value = history.value.filter((p) => p.timestamp >= cutoff);
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        function ingest(readings: ReadingSet) {
            if (!readings || typeof readings.forEach !== "function") return;
            sensors.value = readingsToChartShape(readings);
            seedVisibility(readings);
        }

        /**
         * Set the target temperature for a heater using the HeaterControlRequest DTO.
         */
        // @intent:INT-0090 Pinia stores own client state and front the facades
        async function setTarget(request: HeaterControlRequest): Promise<CommandResult> {
            return await temperatureFacade.setTarget(request);
        }

        // @intent:INT-0090 Pinia stores own client state and front the facades
        async function refreshSensors() {
            await useBaseThreadStore().refresh();
        }

        // --- base-thread consumer -------------------------------------- //
        const baseThread = useBaseThreadStore();
        ingest(baseThread.readings);

        // One history point per arriving snapshot (a new ``readings`` set
        // each poll), whether or not a chart is shown: every chart reads
        // the same history, none starts or stops it — a second chart (the
        // Running page, a floating window, a panel moved by the layout)
        // that unmounted used to stop the sampling for all of them.
        const stopReadingsWatch = watch(
            () => baseThread.readings,
            (next, previous) => {
                if (!next || typeof next.forEach !== "function") return;
                ingest(next);
                if (next !== previous && Object.keys(sensors.value).length > 0) snapshot();
            },
            { immediate: true },
        );

        onScopeDispose(() => {
            stopReadingsWatch();
        });

        return {
            sensors,
            history,
            windowMs,
            unit,
            visibleSensors,
            sensorColors,
            ingest,
            snapshot,
            refreshSensors,
            displayTemp,
            setUnit,
            toggleSensorVisibility,
            setSensorColor,
            colorFor,
            setTarget,
        };
    },
);

// @intent:INT-0090 Pinia stores own client state and front the facades
export function useTemperatureRefs() {
    const store = useTemperatureStore();
    return { store, ...storeToRefs(store) };
}

export default useTemperatureStore;