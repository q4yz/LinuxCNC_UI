// The line up to which the 3D view paints the toolpath "printed" (pink).
//
// LinuxCNC's ``motion_line`` is the main program's line of the move being
// executed. While no move of the main file runs (a user M-code program for
// the fan or a heater, a dwell, a wait for temperature, an O-word
// sub-program) it reads 0 or a line of the other file. Taken as is, the
// whole toolpath turned blue for a poll and pink again on the next one.
//
// So while a program runs, the printed line only moves forward, and a
// reading of 0 or past the file's end is ignored. A new run (the program
// starts again, from the top or a line), another file, or no file starts
// over. After the run (finished, stopped) the last line is kept, so a
// finished print stays pink.

import { InterpState } from "../entities/progress/ProgramProgress";

export interface PrintedLine {
  file: string;
  running: boolean;
  line: number;
}

export const NO_PRINTED_LINE: PrintedLine = Object.freeze({ file: "", running: false, line: 0 });

export interface ProgressReading {
  file: string;
  motionLine: number;
  totalLines: number;
  interpState: number;
}

const RUNNING: readonly number[] = [InterpState.READING, InterpState.PAUSED, InterpState.WAITING];

// @intent:INT-0001 3D view: the printed (pink) toolpath only moves forward while a program runs
function usable(reading: ProgressReading): number {
  const raw = Number.isFinite(reading.motionLine) ? Math.floor(reading.motionLine) : 0;
  if (raw <= 0) return 0;
  // a line of a called sub-program, not of this file
  if (reading.totalLines > 0 && raw > reading.totalLines) return 0;
  return raw;
}

// @intent:INT-0001 The printed part only moves forward while a program runs
/** The next printed line from the previous one and a new progress reading. */
export function nextPrintedLine(previous: PrintedLine, reading: ProgressReading): PrintedLine {
  const running = RUNNING.includes(reading.interpState);
  const raw = usable(reading);
  const file = reading.file;

  if (file !== previous.file || !file) return { file, running, line: raw };
  if (running && !previous.running) return { file, running, line: raw };
  if (running) return { file, running, line: Math.max(previous.line, raw) };
  // idle after a run: keep where it got to (a reading of 0 says nothing)
  return { file, running, line: previous.line > 0 ? previous.line : raw };
}
