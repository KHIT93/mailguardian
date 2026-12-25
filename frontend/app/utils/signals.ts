// Signal language (GLOSSARY: Signal) — the display side of the names
// the backend stores (`first_contact`, `volume_burst`, …). One helper,
// used by the panel (#239) and the split view.

/** `first_contact` → `First contact`; unknown names pass through. */
export function signalLabel(name: string): string {
  const words = name.split('_').filter(Boolean)
  if (!words.length) return name
  return [words[0]![0]!.toUpperCase() + words[0]!.slice(1), ...words.slice(1)]
    .join(' ')
}
