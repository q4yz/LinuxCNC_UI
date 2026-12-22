// The filament types the AMS card offers: the names OrcaSlicer maps to its
// generic presets, with usual temperatures to start from (°C).

export interface FilamentType {
  name: string;
  nozzle: number;
  bed: number;
}

export const FILAMENT_TYPES: readonly FilamentType[] = [
  { name: "PLA", nozzle: 210, bed: 60 },
  { name: "PLA-CF", nozzle: 220, bed: 60 },
  { name: "PLA SILK", nozzle: 220, bed: 60 },
  { name: "PETG", nozzle: 240, bed: 75 },
  { name: "PETG-CF", nozzle: 250, bed: 75 },
  { name: "PCTG", nozzle: 250, bed: 75 },
  { name: "ABS", nozzle: 250, bed: 100 },
  { name: "ASA", nozzle: 255, bed: 100 },
  { name: "HIPS", nozzle: 240, bed: 100 },
  { name: "TPU", nozzle: 225, bed: 45 },
  { name: "PC", nozzle: 275, bed: 110 },
  { name: "PA", nozzle: 265, bed: 90 },
  { name: "PA-CF", nozzle: 280, bed: 90 },
  { name: "PP", nozzle: 235, bed: 90 },
  { name: "PVA", nozzle: 210, bed: 60 },
  { name: "BVOH", nozzle: 210, bed: 60 },
];

// @intent:INT-0109 The AMS slots' materials reach slicers through Moonraker's lane_data
export function filamentType(name: string): FilamentType | undefined {
  const wanted = name.trim().toUpperCase();
  return FILAMENT_TYPES.find((type) => type.name === wanted);
}
