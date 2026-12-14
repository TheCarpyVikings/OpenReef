/*
 * Width and height of a guide picture (.webp) or diagram (.svg), read from the
 * file's own header. vite.config.ts uses it to give every <img> its size at
 * build time, and tests/test_guide.mjs to check the format's 1600 px limit.
 * Pure: bytes in, size out. Erasable TypeScript, so Node can import it.
 */

export interface Size {
  width: number;
  height: number;
}

export function imageSize(name: string, bytes: Uint8Array): Size | null {
  if (name.endsWith(".webp")) return webpSize(bytes);
  if (name.endsWith(".svg")) return svgSize(new TextDecoder().decode(bytes));
  return null;
}

function ascii(b: Uint8Array, at: number, n: number): string {
  return String.fromCharCode(...b.subarray(at, at + n));
}

function u16(b: Uint8Array, at: number): number {
  return b[at] | (b[at + 1] << 8);
}

function u24(b: Uint8Array, at: number): number {
  return b[at] | (b[at + 1] << 8) | (b[at + 2] << 16);
}

function webpSize(b: Uint8Array): Size | null {
  if (b.length < 30 || ascii(b, 0, 4) !== "RIFF" || ascii(b, 8, 4) !== "WEBP") return null;
  const chunk = ascii(b, 12, 4);
  if (chunk === "VP8X") {
    return { width: u24(b, 24) + 1, height: u24(b, 27) + 1 };
  }
  if (chunk === "VP8 ") {
    // Key frame: start code 9d 01 2a, then 14-bit width and height.
    if (b[23] !== 0x9d || b[24] !== 0x01 || b[25] !== 0x2a) return null;
    return { width: u16(b, 26) & 0x3fff, height: u16(b, 28) & 0x3fff };
  }
  if (chunk === "VP8L") {
    if (b[20] !== 0x2f) return null;
    const bits = b[21] | (b[22] << 8) | (b[23] << 16) | (b[24] << 24);
    return { width: (bits & 0x3fff) + 1, height: ((bits >>> 14) & 0x3fff) + 1 };
  }
  return null;
}

function svgSize(text: string): Size | null {
  const tag = text.match(/<svg\b[^>]*>/i)?.[0];
  if (!tag) return null;
  const attr = (name: string) => tag.match(new RegExp(`\\s${name}\\s*=\\s*["']([^"']+)["']`, "i"))?.[1];
  const px = (v: string | undefined) => (v && /^\s*[\d.]+\s*(px)?\s*$/.test(v) ? parseFloat(v) : NaN);
  const w = px(attr("width"));
  const h = px(attr("height"));
  if (w > 0 && h > 0) return { width: Math.round(w), height: Math.round(h) };
  const vb = attr("viewBox")?.trim().split(/[\s,]+/).map(Number);
  if (vb && vb.length === 4 && vb[2] > 0 && vb[3] > 0) return { width: Math.round(vb[2]), height: Math.round(vb[3]) };
  return null;
}
