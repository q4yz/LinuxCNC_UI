// Formatting for the print statistics (Files page, Statistics tab).

/** ``"2 d 3 h"``, ``"1 h 5 min"``, ``"12 min"``, ``"40 s"``. */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (d) return `${d} d ${h} h`
  if (h) return `${h} h ${m} min`
  if (m) return `${m} min`
  return `${s} s`
}

/** Filament: mm below a metre, else metres; ``–`` when unknown. */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function formatFilament(mm: number | null | undefined): string {
  if (mm == null) return '–'
  return mm >= 1000 ? `${(mm / 1000).toFixed(mm >= 100000 ? 0 : 1)} m` : `${Math.round(mm)} mm`
}
