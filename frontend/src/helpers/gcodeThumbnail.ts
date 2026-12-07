// Slicer-style thumbnail generation for G-code uploads.
//
// Cura / PrusaSlicer / Orca embed a preview PNG at the top of the
// exported program as a base64 comment block. Files sliced without
// one (or hand-written) get the same treatment here at upload time:
// the existing toolpath parser (`parsers/gcodeParser.ts` — the same
// one the coordinate viewer uses) produces the segments, a 2D canvas
// renders them top-down (X/Y, Z up = looking from Z+ towards Z−),
// and the standard block is prepended to the text before upload.
//
// The block is written INTO the file, so the thumbnail renders
// everywhere — this app's file list, OctoPrint, any slicer-aware
// tool. Files that already carry a thumbnail are never modified.
//
// Every payload line is chunked to `THUMBNAIL_CHUNK_WIDTH` characters
// and `;`-prefixed, matching PrusaSlicer's own convention — NOT one
// giant unbroken line. LinuxCNC's interpreter reads the whole file it
// runs (unlike this app's own upload-time preview, which never
// touches the saved file at all); a single line carrying several KB
// of base64 is exactly the kind of block a real G-code interpreter's
// line-length limit chokes on. Chunking costs nothing here — each
// chunk line still parses as a single semicolon-comment, identical in
// effect to one giant line, just safe for every consumer.

import type { ParsedSegment } from "../parsers/gcodeParser";

const DATA_URL_PREFIX = "data:image/png;base64,";

// RFC 2045's own MIME base64 line width — a conventional, widely
// recognised chunk size (PrusaSlicer uses the same ballpark).
export const THUMBNAIL_CHUNK_WIDTH = 76;

/** Split a base64 string into `;`-prefixed lines of at most `width` chars. */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function chunkBase64(b64: string, width: number): string {
  const lines: string[] = [];
  for (let i = 0; i < b64.length; i += width) {
    lines.push(`; ${b64.slice(i, i + width)}`);
  }
  return lines.join("\n");
}

/** True when the text already carries a `; thumbnail begin` block. */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function hasEmbeddedThumbnail(text: string): boolean {
  return /^\s*;\s*thumbnail\s+_?begin/im.test(text);
}

/**
 * Render the toolpath top-down (X→right, Y→up) and encode it as a
 * PrusaSlicer-style thumbnail comment block. Returns `null` when
 * there are no motion segments or no canvas is available — the file
 * is then left untouched.
 */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function buildThumbnailBlock(
  segments: ParsedSegment[],
  width = 220,
  height = 124,
): string | null {
  if (segments.length === 0) return null;
  if (typeof document === "undefined") return null;

  // Bounds (X/Y only — a top-down preview ignores Z).
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const seg of segments) {
    for (const point of [seg.from, seg.to]) {
      if (point[0] < minX) minX = point[0];
      if (point[1] < minY) minY = point[1];
      if (point[0] > maxX) maxX = point[0];
      if (point[1] > maxY) maxY = point[1];
    }
  }

  const margin = 8;
  const spanX = Math.max(maxX - minX, 1e-6);
  const spanY = Math.max(maxY - minY, 1e-6);
  const scale = Math.min(
    (width - 2 * margin) / spanX,
    (height - 2 * margin) / spanY,
  );
  // Center the drawing inside the margins. Canvas Y grows downward —
  // flip it so +Y in the part reads as up.
  const offsetX = (width - 2 * margin - spanX * scale) / 2 + margin;
  const offsetY = (height - 2 * margin - spanY * scale) / 2 + margin;
  // @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
  const toCanvasX = (x: number): number => offsetX + (x - minX) * scale;
  // @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
  const toCanvasY = (y: number): number => height - (offsetY + (y - minY) * scale);

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  // Viewer palette: dark background, blue toolpath.
  ctx.fillStyle = "#0b0f19";
  ctx.fillRect(0, 0, width, height);
  ctx.strokeStyle = "#60a5fa";
  ctx.lineWidth = 1.5;
  ctx.lineCap = "round";
  ctx.beginPath();
  for (const seg of segments) {
    ctx.moveTo(toCanvasX(seg.from[0]), toCanvasY(seg.from[1]));
    ctx.lineTo(toCanvasX(seg.to[0]), toCanvasY(seg.to[1]));
  }
  ctx.stroke();

  const b64 = canvas.toDataURL("image/png").slice(DATA_URL_PREFIX.length);
  const chunked = chunkBase64(b64, THUMBNAIL_CHUNK_WIDTH);
  return `; thumbnail begin ${width}x${height} ${b64.length}\n${chunked}\n; thumbnail end\n`;
}

// LinuxCNC's optional `%` program wrapper is only recognised when it
// is the literal FIRST line of the file (nothing but `%` and
// trailing whitespace) — Fusion 360's own LinuxCNC post-processor
// writes exactly this (`writeln("%")` in both `onOpen()`/`onClose()`
// of `linuxcnc.cps`). Pushing it to line 2 by prepending the
// thumbnail block ahead of it is not a cosmetic issue: the
// interpreter stops treating it as the wrapper at all, and a bare
// `%` on any other line is not valid G-code — a real parse error on
// the machine, not just in this app's own preview.
const PERCENT_WRAPPER_RE = /^%[ \t]*\r?\n/;

/**
 * Insert ``block`` into ``text``, respecting a leading `%`
 * program-wrapper line when present (kept first; the block lands
 * right after it) — prepended at the very start otherwise. Pure
 * string logic, independent of {@link buildThumbnailBlock}'s DOM
 * requirement so it's directly testable.
 */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function insertThumbnailBlock(text: string, block: string): string {
  const wrapper = text.match(PERCENT_WRAPPER_RE);
  if (wrapper) {
    const wrapperLine = wrapper[0];
    return wrapperLine + block + text.slice(wrapperLine.length);
  }
  return block + text;
}

/**
 * Returns the text with a thumbnail block inserted when it doesn't
 * already carry one — otherwise the text, unchanged.
 */
// @intent:INT-0098 Pure UI helpers keep no Vue or imports so node tests load them directly
export function ensureEmbeddedThumbnail(
  text: string,
  segments: ParsedSegment[],
): string {
  if (hasEmbeddedThumbnail(text)) return text;
  const block = buildThumbnailBlock(segments);
  return block ? insertThumbnailBlock(text, block) : text;
}
