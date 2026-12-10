import type { Vec3 } from "./dental";

export type ToothNote = { number: number; point: Vec3 };

const isPoint = (value: unknown): value is Vec3 =>
  Array.isArray(value) && value.length === 3 && value.every(Number.isFinite);

// Match the dental draft namespace so the existing owner logout/discard flow covers these records.
function noteKey(scope: readonly string[], number: number): string {
  return "pacs.dental." + JSON.stringify([...scope, "panorama-tooth-note-v1", number]);
}

export function readToothNotes(scope: readonly string[]): ToothNote[] {
  const notes: ToothNote[] = [];
  try {
    for (let number = 1; number <= 99; number++) {
      const saved = localStorage.getItem(noteKey(scope, number));
      if (!saved) continue;
      try {
        const point: unknown = JSON.parse(saved);
        if (isPoint(point)) {
          notes.push({ number, point });
        }
      } catch {
        // A corrupt record must not hide this original's remaining notes.
      }
    }
  } catch {
    // The browser may deny storage access. Write actions report that failure explicitly.
  }
  return notes;
}

export function writeToothNote(scope: readonly string[], number: number, point: Vec3 | null): boolean {
  if (!Number.isInteger(number) || number < 1 || number > 99 || (point !== null && !isPoint(point))) return false;
  try {
    const key = noteKey(scope, number);
    if (point !== null) localStorage.setItem(key, JSON.stringify(point));
    else localStorage.removeItem(key);
    return true;
  } catch {
    return false;
  }
}
