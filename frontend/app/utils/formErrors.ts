// Server-side API errors → UForm's display channels (#259). The
// generated SDK hands failures back as `result.error` (the response
// body directly), while thrown fetch errors carry it under `.data` —
// both shapes are accepted here. FastAPI answers request validation
// with 422 `detail: [{loc, msg}]`, which maps to field errors the form
// shows inline; every other failure (`{code, message}` or a plain
// string) is deliberately form-level, so a failed sign-in never
// reveals which field was wrong.

import type { FormError } from '@nuxt/ui'

/**
 * The part of UForm's exposed API these helpers rely on — what a page
 * needs to feed server-side errors back in and to submit from a button
 * that lives outside the form element (slideover footers).
 */
export type FormApi = {
  setErrors: (errors: FormError[]) => void
  submit: () => Promise<void>
}

interface ValidationItem {
  loc?: (string | number)[]
  msg?: string
}

export interface ApiFormErrors {
  /** Field-addressed errors (422) — pass to the form's `setErrors()`. */
  fields: FormError[]
  /** The one message the page's alert shows; null when every error landed on a field. */
  message: string | null
}

export function apiFormErrors(err: unknown, fallback: string): ApiFormErrors {
  const detail = (err as { detail?: unknown })?.detail
    ?? (err as { data?: { detail?: unknown } })?.data?.detail

  if (Array.isArray(detail)) {
    const fields = (detail as ValidationItem[])
      .map(item => ({
        // ["body", "email"] → "email"; ["body", "recipients", 0] → "recipients.0"
        name: (item.loc ?? []).filter(part => part !== 'body').join('.') || undefined,
        message: item.msg || 'This value is not valid.',
      }))
      // A loc that names no field can only be reported at form level.
      .filter((e): e is FormError & { name: string } => !!e.name)
    return { fields, message: fields.length ? null : fallback }
  }

  if (typeof detail === 'string' && detail) return { fields: [], message: detail }

  const message = (detail as { message?: string })?.message
  return { fields: [], message: message || fallback }
}
