/**
 * A deployment's ID from its name: the words' initials, or the start of a single word. IDs are a
 * letter then up to three letters or digits (ID_PATTERN in the backend's control/models.py).
 */
const MAX = 4;

export const suggestId = (name: string, taken: Set<string> | string[] = []): string => {
  // Accents are dropped, not their letters: "Übung" is ubun
  const words = name.normalize('NFD').toLowerCase().split(/[\s._/-]+/).map((w) => w.replace(/[^a-z0-9]/g, '')).filter(Boolean);
  const base = (words.length > 1 ? words.map((w) => w[0]) : words).join('').replace(/^\d+/, '').slice(0, MAX);
  const used = new Set(taken);
  if (!base || !used.has(base)) return base;
  // Shorter than the limit a digit is added, which keeps more of the name; at the limit it replaces the last character
  const stem = base.length < MAX ? base : base.slice(0, MAX - 1);
  for (let n = 2; n <= 9; n += 1) if (!used.has(`${stem}${n}`)) return `${stem}${n}`;
  // Nothing free: the server's 409 says so
  return base;
};
