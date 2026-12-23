export type Point = readonly [number, number];
type Box = Point[];
export type Line = { from: Point; to: Point; text: string };
export type Placed = { x: number; y: number; angle: number } | null;

/** The four corners of a `w` by `h` box centred on (x, y) and turned by `angle` degrees. */
export function box(x: number, y: number, w: number, h: number, angle = 0): Box {
  const cos = Math.cos((angle * Math.PI) / 180);
  const sin = Math.sin((angle * Math.PI) / 180);
  return ([[-1, -1], [1, -1], [1, 1], [-1, 1]] as const).map(([i, j]) => [x + (i * w * cos - j * h * sin) / 2, y + (i * w * sin + j * h * cos) / 2] as const);
}

/** Separating axes: two rectangles are apart when some edge direction keeps their shadows apart. */
export function overlaps(a: Box, b: Box): boolean {
  return [a, b].every((shape) => [0, 1].every((i) => {
    const axis = [shape[i][1] - shape[i + 1][1], shape[i + 1][0] - shape[i][0]];
    const span = (other: Box) => other.map((p) => p[0] * axis[0] + p[1] * axis[1]);
    const one = span(a);
    const two = span(b);
    return Math.max(...one) > Math.min(...two) && Math.max(...two) > Math.min(...one);
  }));
}

/** A spot for each line's words, beside the line and never upside down; null when none is free. */
export function placeLabels(lines: Line[], taken: Box[], width: number, height: number, size: number): Placed[] {
  const used = [...taken];
  return lines.map(({ from, to, text }) => {
    let angle = (Math.atan2(to[1] - from[1], to[0] - from[0]) * 180) / Math.PI;
    if (angle > 90) angle -= 180;
    if (angle < -90) angle += 180;
    const turn = (angle * Math.PI) / 180;
    // Monospace: every character is 0.6 of the type size wide.
    const w = text.length * size * 0.6 + 4;
    for (const t of [0.5, 0.38, 0.62, 0.26, 0.74]) {
      for (const side of [1, -1]) {
        const off = side * (size / 2 + 3);
        const x = from[0] + (to[0] - from[0]) * t + off * Math.sin(turn);
        const y = from[1] + (to[1] - from[1]) * t - off * Math.cos(turn);
        const corners = box(x, y, w, size + 2, angle);
        if (corners.every(([cx, cy]) => cx >= 0 && cx <= width && cy >= 0 && cy <= height) && !used.some((other) => overlaps(corners, other))) {
          used.push(corners);
          return { x, y, angle };
        }
      }
    }
    return null;
  });
}
