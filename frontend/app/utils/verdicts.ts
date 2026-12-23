// Verdict language (GLOSSARY: Verdict) — one mapping, used everywhere
// (#251). Rspamd owns the verdict; these are the words the console uses
// to talk about it. Clean mail is quiet: deliver renders neutral, the
// exceptions carry color.

export type Verdict = 'deliver' | 'add_header' | 'quarantine' | 'reject'

export interface VerdictStyle {
  /** What the operator sees, in plain words. */
  label: string
  /** Nuxt UI color alias for badges. */
  color: 'primary' | 'secondary' | 'success' | 'info' | 'warning' | 'error' | 'neutral'
  /** Lucide icon name; never color alone. */
  icon: string
}

const VERDICTS: Record<Verdict, VerdictStyle> = {
  deliver: { label: 'Delivered', color: 'neutral', icon: 'i-lucide-check' },
  add_header: { label: 'Marked as spam', color: 'warning', icon: 'i-lucide-tag' },
  quarantine: { label: 'Quarantined', color: 'secondary', icon: 'i-lucide-archive' },
  reject: { label: 'Rejected', color: 'error', icon: 'i-lucide-ban' },
}

const PENDING: VerdictStyle = {
  label: 'Pending',
  color: 'neutral',
  icon: 'i-lucide-clock',
}

/** The label, color and icon for a verdict; unknown or not yet scanned → Pending. */
export function verdictStyle(verdict: string | null | undefined): VerdictStyle {
  if (verdict && verdict in VERDICTS) return VERDICTS[verdict as Verdict]
  return PENDING
}

/** Just the plain-words label, for chart legends and breakdowns. */
export function verdictLabel(verdict: string | null | undefined): string {
  return verdictStyle(verdict).label
}
