import { describe, expect, it } from "vitest";
import { cn } from "@/lib/utils";

const sources = import.meta.glob(["./*.tsx", "!./*.test.tsx"], { query: "?raw", import: "default", eager: true }) as Record<string, string>;
// Sizes outside the app's own scale (index.css): a rem value or a Tailwind stock size.
const OFF_SCALE = /\btext-(?:\[[\d.]+rem\]|(?:xs|sm|base|lg|xl|[2-9]xl)\b)/g;
const PIXELS = /\btext-\[[\d.]+px\]/g;
// Drawings are sized in their own coordinates: a <text> element, or the shared class of one.
const SVG_TEXT = /<text\b|const label = /;
function sizes(line: string) {
  const found: string[] = line.match(OFF_SCALE) ?? [];
  if (!SVG_TEXT.test(line)) found.push(...(line.match(PIXELS) ?? []));
  // The small control always says which size its words are.
  if (/\bh-control-sm\b/.test(line) && !/\btext-caption\b/.test(line)) found.push("h-control-sm without text-caption");
  return found;
}
const offences = (file: string, source: string) => source.split("\n").flatMap((line, index) => sizes(line).map((size) => `${file}:${index + 1} ${size}`));

describe("one text scale", () => {
  it("names the file and line of a size outside the scale", () => {
    expect(offences("a.tsx", "ok text-body text-title\n<p className=\"text-sm text-[0.8rem]\" />")).toEqual(["a.tsx:2 text-sm", "a.tsx:2 text-[0.8rem]"]);
    expect(offences("a.tsx", "text-xs text-base text-lg text-xl")).toHaveLength(4);
  });

  it("also catches pixel sizes outside drawings, big stock sizes and a small control with no size", () => {
    expect(offences("a.tsx", "text-[13px] text-2xl text-7xl")).toEqual(["a.tsx:1 text-2xl", "a.tsx:1 text-7xl", "a.tsx:1 text-[13px]"]);
    expect(offences("a.tsx", "<text className=\"text-[11px]\">\nconst label = \"text-[10.5px]\";")).toEqual([]);
    expect(offences("a.tsx", "h-control-sm px-3")).toEqual(["a.tsx:1 h-control-sm without text-caption"]);
    expect(offences("a.tsx", "h-control-sm text-caption")).toEqual([]);
  });

  it("no app screen uses a size outside the scale", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(30);
    expect(Object.entries(sources).flatMap(([file, source]) => offences(file, source))).toEqual([]);
  });

  it("cn knows the app's size names", () => {
    expect(cn("text-ink text-body", "text-caption")).toBe("text-ink text-caption");
    expect(cn("h-9", "h-control")).toBe("h-control");
  });
});
