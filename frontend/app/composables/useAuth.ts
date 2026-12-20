// Authentication state: token cookie + current user.

export function useAuth() {
  const token = useCookie<string | null>('mg_token', { maxAge: 60 * 60 * 24 * 7 })
  const user = useState<{ id: number; email: string; is_admin: boolean } | null>(
    'mg_user',
    () => null,
  )

  async function login(
    email: string,
    password: string,
    totpCode?: string,
  ): Promise<{ ok: boolean; mfaRequired?: boolean; error?: string }> {
    try {
      const result = await apiFetch<{
        token: string
        user: { id: number; email: string; is_admin: boolean }
      }>('/api/v1/auth/login', {
        method: 'POST',
        body: { email, password, ...(totpCode ? { totp_code: totpCode } : {}) },
      })
      token.value = result.token
      user.value = result.user
      return { ok: true }
    } catch (error: unknown) {
      const detail = (error as { data?: { detail?: { code?: string; message?: string } } })
        ?.data?.detail
      if (detail?.code === 'mfa_required') {
        return { ok: false, mfaRequired: true }
      }
      return { ok: false, error: detail?.message || 'Sign-in failed' }
    }
  }

  async function logout() {
    try {
      await apiFetch('/api/v1/auth/logout', { method: 'POST' })
    } catch {
      // The session is dropped locally regardless.
    }
    token.value = null
    user.value = null
    await navigateTo('/login')
  }

  return { token, user, login, logout }
}
