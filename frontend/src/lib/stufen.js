/* Werte, die keine Passung sind, stehen seit 12/2026 nicht mehr in Prozent:
   "%" heisst in der ganzen App Passung zum eigenen Geschmack. Aehnlichkeit
   Film-zu-Film und Treffer der KI-Suche bekommen deshalb drei Stufen in
   Worten. Die Grenzen teilen die Skala 0-100 in Drittel. */
export function stufe(n) {
  if (typeof n !== 'number' || Number.isNaN(n)) return null;
  if (n >= 67) return 3;
  if (n >= 34) return 2;
  return 1;
}
