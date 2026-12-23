import { ProgramProgress } from "../progress/ProgramProgress";
import { ReadingSet } from "../temperature/ReadingSet";
import { ToolList } from "../tools/ToolList";
import { AxisState } from "../axis/AxisState";
import { McuState } from "../mcu/McuState";
import { SpeedOverride } from "../axis/SpeedOverride";
import type { AmsStateResponse, BedCheckHold, IoState, Led, PrintTuningState, SpaghettiHold } from "../../../generated/api";

/** No fans / outputs / inputs / analog inputs: before the first snapshot, or none configured. */
export const EMPTY_IO: IoState = Object.freeze({ fans: [], outputs: [], inputs: [], analog_inputs: [] }) as IoState;

export interface SnapshotParams {
  progress?: ProgramProgress;
  readings?: ReadingSet;
  toolList?: ToolList;
  axes?: Record<string, AxisState>;
  mcus?: Record<string, McuState>;
  speedOverride?: SpeedOverride;
  io?: IoState;
  leds?: Led[];
  printTuning?: PrintTuningState | null;
  ams?: AmsStateResponse | null;
  bedCheck?: BedCheckHold | null;
  spaghetti?: SpaghettiHold | null;
  timestamp?: string | null;
}

export class Snapshot {
  readonly progress: ProgramProgress;
  readonly readings: ReadingSet;
  readonly toolList: ToolList;
  readonly axes: Record<string, AxisState>;
  readonly mcus: Record<string, McuState>;
  readonly speedOverride: SpeedOverride;
  /** Fans, [output_pin]s, [input_pin]s — the I/O card. */
  readonly io: IoState;
  /** [neopixel] chains — the I/O card's LEDs. */
  readonly leds: Led[];
  /** The loaded print's live Z offset, flow, PA, objects, slicer progress. */
  readonly printTuning: PrintTuningState | null;
  /** The AMS filament unit; ``null`` when the machine has none. */
  readonly ams: AmsStateResponse | null;
  /** The empty-bed check refused to home Z; else ``null``. */
  readonly bedCheck: BedCheckHold | null;
  readonly spaghetti: SpaghettiHold | null;
  readonly timestamp: string | null;

  constructor(params: SnapshotParams = {}) {
    this.progress = params.progress ?? new ProgramProgress();
    this.readings = params.readings ?? new ReadingSet();
    this.toolList = params.toolList ?? new ToolList([]);
    this.axes = params.axes ?? {};
    this.mcus = params.mcus ?? {};
    this.speedOverride = params.speedOverride ?? new SpeedOverride();
    this.io = params.io ?? EMPTY_IO;
    this.leds = params.leds ?? [];
    this.printTuning = params.printTuning ?? null;
    this.ams = params.ams ?? null;
    this.bedCheck = params.bedCheck ?? null;
    this.spaghetti = params.spaghetti ?? null;
    this.timestamp = params.timestamp ?? null;
  }
}