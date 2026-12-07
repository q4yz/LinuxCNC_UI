// One short sentence for an action the assistant asks to run ("Home all
// axes", "Heat extruder to 210 °C"), shown on its confirmation card in
// place of the raw request. An action without a rule of its own reads as
// its endpoint's summary plus its arguments in plain words.

import type { AgentConfirmation } from "../facades/agentConfirmationsFacade";

type Args = Record<string, unknown>;
type Rule = { method: string; path: RegExp; text: (body: Args, params: Args, match: RegExpMatchArray) => string };

// @intent:INT-0003 Assistant action cards: one short sentence, the raw request under Details
const isObject = (value: unknown): value is Args => typeof value === "object" && value !== null && !Array.isArray(value);
// @intent:INT-0003 Assistant action cards: one short sentence, the raw request under Details
const str = (value: unknown): string => (value === undefined || value === null ? "" : String(value));
// @intent:INT-0003 Assistant action cards: one short sentence, the raw request under Details
const num = (value: unknown): number | null => {
  const n = typeof value === "number" ? value : typeof value === "string" && value.trim() !== "" ? Number(value) : NaN;
  return Number.isFinite(n) ? n : null;
};
// @intent:INT-0003 Assistant action cards: one short sentence, the raw request under Details
const fmt = (value: unknown, unit = ""): string => {
  const n = num(value);
  return n === null ? str(value) : `${Number(n.toFixed(3))}${unit}`;
};
// @intent:INT-0003 Assistant action cards: one short sentence, the raw request under Details
const name = (raw: string): string => decodeURIComponent(raw).replace(/_/g, " ");

const STATES: Record<string, string> = {
  on: "Switch the machine on",
  off: "Switch the machine off",
  estop: "Trigger the E-stop",
  estop_reset: "Reset the E-stop",
};

const RULES: Rule[] = [
  {
    method: "POST",
    path: /\/modules\/axis\/home$/,
    text: (b) => (str(b.axis).toLowerCase() === "all" || !b.axis ? "Home all axes" : `Home the ${str(b.axis).toUpperCase()} axis`),
  },
  { method: "POST", path: /\/machine_state\/mdi$/, text: (b) => `Run the G-code: ${str(b.command)}` },
  { method: "POST", path: /\/machine_state\/state$/, text: (b) => STATES[str(b.state)] ?? `Set the machine state to ${str(b.state)}` },
  { method: "POST", path: /\/machine_state\/mode$/, text: (b) => `Switch to ${str(b.mode).toUpperCase()} mode` },
  {
    method: "POST",
    path: /\/mcode$/,
    text: (b) => {
      const parts = [str(b.code).toUpperCase()];
      if (b.p !== undefined && b.p !== null && b.p_given !== false) parts.push(`P${fmt(b.p)}`);
      if (b.q !== undefined && b.q !== null) parts.push(`Q${fmt(b.q)}`);
      return `Run ${parts.join(" ")}`;
    },
  },
  { method: "POST", path: /\/program\/load$/, text: (b) => `Load the program ${str(b.filename)}` },
  {
    method: "POST",
    path: /\/program\/run(_powered)?$/,
    text: (_b, p, m) => {
      const line = num(p.line_number);
      const from = line && line > 0 ? ` from line ${line}` : "";
      return m[1] ? `Power on, run the loaded program${from} and power off when it ends` : `Start the loaded program${from}`;
    },
  },
  { method: "POST", path: /\/program\/pause$/, text: () => "Pause the program" },
  { method: "POST", path: /\/program\/pause_inspect$/, text: () => "Pause the program and park the head for inspection" },
  { method: "POST", path: /\/program\/resume$/, text: () => "Resume the program" },
  { method: "POST", path: /\/program\/stop$/, text: () => "Stop the program" },
  { method: "POST", path: /\/program\/unload$/, text: () => "Unload the program" },
  {
    method: "POST",
    path: /\/tools\/tools\/([^/]+)\/target$/,
    text: (b, _p, m) => {
      const target = num(b.target);
      const heater = name(m[1]);
      return target === 0 ? `Switch the ${heater} heater off` : `Heat the ${heater} to ${fmt(b.target, " °C")}`;
    },
  },
  {
    method: "POST",
    path: /\/temperature\/sensors\/([^/]+)\/target$/,
    text: (_b, p, m) => `Heat the ${name(m[1])} to ${fmt(p.req, " °C")}`,
  },
  {
    method: "POST",
    path: /\/tools\/extruder$/,
    text: (b) => `${str(b.action) === "retract" ? "Retract" : "Extrude"} ${fmt(b.distance, " mm")} on ${name(str(b.tool_id))}`,
  },
  {
    method: "POST",
    path: /\/tools\/spindle$/,
    text: (b) => {
      const action = str(b.action);
      const speed = b.speed !== undefined && b.speed !== null ? ` at ${fmt(b.speed, " rpm")}` : "";
      return action === "stop" || action === "off" ? `Stop the spindle ${name(str(b.tool_id))}` : `Spindle ${name(str(b.tool_id))}: ${action}${speed}`;
    },
  },
  { method: "PUT", path: /\/modules\/io\/([^/]+)$/, text: (b, _p, m) => `Set ${name(m[1])} to ${fmt(b.value)}` },
  {
    method: "PUT",
    path: /\/leds\/([^/]+)$/,
    text: (b, _p, m) => {
      const rgb = ["red", "green", "blue", "white"]
        .filter((k) => b[k] !== undefined && b[k] !== null)
        .map((k) => `${k} ${fmt(b[k])}`)
        .join(", ");
      return `Set the LEDs ${name(m[1])}${rgb ? ` to ${rgb}` : ""}`;
    },
  },
  {
    method: "PUT",
    path: /\/print-tuning$/,
    text: (b) => {
      const parts: string[] = [];
      if (b.z_offset !== undefined && b.z_offset !== null) parts.push(`Z offset to ${fmt(b.z_offset, " mm")}`);
      if (b.z_adjust !== undefined && b.z_adjust !== null) {
        const d = num(b.z_adjust) ?? 0;
        parts.push(`Z offset by ${d > 0 ? "+" : ""}${fmt(b.z_adjust, " mm")}`);
      }
      if (b.flow !== undefined && b.flow !== null) parts.push(`flow to ${fmt(b.flow, " %")}`);
      if (b.pressure_advance !== undefined && b.pressure_advance !== null) parts.push(`pressure advance to ${fmt(b.pressure_advance)}`);
      return parts.length ? `Set the ${parts.join(", ")}` : "Change the print tuning";
    },
  },
  {
    method: "PUT",
    path: /\/print-tuning\/objects\/([^/]+)$/,
    text: (b, _p, m) => `${b.excluded === false ? "Include" : "Exclude"} object ${m[1]} of the print`,
  },
  { method: "PUT", path: /\/bedmesh\/enable$/, text: (b) => `Switch bed mesh compensation ${b.enabled ? "on" : "off"}` },
  {
    method: "POST",
    path: /\/bedmesh\/calibrate$/,
    text: (b) => `Probe the bed mesh${b.profile ? ` "${str(b.profile)}"` : ""}`,
  },
  { method: "POST", path: /\/ztilt\/adjust$/, text: () => "Probe and level the Z motors" },
  { method: "POST", path: /\/calibration\/([^/]+)\/start$/, text: (_b, _p, m) => `Start the ${name(m[1])} calibration` },
  {
    method: "POST",
    path: /\/ace\/change$/,
    text: (b) => (num(b.slot) === -1 ? "Unload the filament" : `Load filament from slot ${fmt(b.slot)}`),
  },
  { method: "POST", path: /\/ace\/dryer$/, text: (b) => `Dry filament at ${fmt(b.temp, " °C")} for ${fmt(b.minutes, " min")}` },
  { method: "DELETE", path: /\/ace\/dryer$/, text: () => "Stop drying the filament" },
  { method: "POST", path: /\/modules\/macros\/([^/]+)\/start$/, text: (_b, p, m) => `Run the macro ${decodeURIComponent(m[1])}${p.args ? ` ${str(p.args)}` : ""}` },
  { method: "POST", path: /\/modules\/macros\/([^/]+)\/stop$/, text: (_b, _p, m) => `Stop the macro ${decodeURIComponent(m[1])}` },
];

/** A value in a few words: no JSON, nested objects as "key value". */
// @intent:INT-0003 Assistant action cards: one short sentence, the raw request under Details
function plain(value: unknown): string {
  if (Array.isArray(value)) return value.map(plain).join(", ");
  if (isObject(value)) {
    return Object.entries(value)
      .filter(([, v]) => v !== undefined && v !== null && v !== "")
      .map(([k, v]) => `${k.replace(/_/g, " ")} ${plain(v)}`)
      .join(", ");
  }
  return typeof value === "number" ? fmt(value) : str(value);
}

// @intent:INT-0003 One short sentence per action, never the request JSON
/** The action as one short sentence. */
export function describeAction(confirmation: Pick<AgentConfirmation, "method" | "path" | "summary" | "arguments">): string {
  const args: Args = isObject(confirmation.arguments) ? confirmation.arguments : {};
  const body: Args = isObject(args.body) ? args.body : {};
  const method = confirmation.method.toUpperCase();
  for (const rule of RULES) {
    if (rule.method !== method) continue;
    const match = confirmation.path.match(rule.path);
    if (match) {
      try {
        return rule.text(body, args, match);
      } catch {
        break;
      }
    }
  }
  const summary = (confirmation.summary || `${method} ${confirmation.path}`).replace(/^DEPRECATED:\s*/i, "");
  const details = plain({ ...args, body: undefined, ...body });
  return details ? `${summary} (${details})` : summary;
}
