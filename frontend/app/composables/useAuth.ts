// Authentication state: token cookie, current user and their domains.

export interface AuthUser {
  uuid: string
  email: string
  name: string | null
  is_admin: boolean
  is_active: boolean
  totp_enabled: boolean
  /** Digest preferences (#269): null inherits the effective default. */
  digest_frequency?: 'daily' | 'weekly' | 'off' | null
  digest_metadata_level?: 'full' | 'sender' | 'counts' | null
}

export interface AuthDomain {
  uuid: string
  domain_name: string
  is_admin: boolean
}

export interface MeResponse {
  user: AuthUser
  domains: AuthDomain[]
}

export function useAuth() {
  const token = useCookie<string | null>('mg_token', { maxAge: 60 * 60 * 24 * 7 })
  const user = useState<AuthUser | null>('mg_user', () => null)
  const domains = useState<AuthDomain[]>('mg_domains', () => [])

  /** Domain administrators: not global admins, but admin of a domain. */
  const isDomainAdmin = computed(
    () => !user.value?.is_admin && domains.value.some(d => d.is_admin),
  )

  async function fetchMe() {
    if (!token.value) return
    try {
      const me = await apiFetch<MeResponse>('/api/v1/auth/me')
      user.value = me.user
      domains.value = me.domains
    } catch {
      // A failed /me leaves the shell signed out; apiFetch handles
      // expired sessions by redirecting to the sign-in page.
    }
  }

  async function login(
    email: string,
    password: string,
    totpCode?: string,
    recoveryCode?: string,
  ): Promise<{
    ok: boolean
    user?: AuthUser
    mfaRequired?: boolean
    error?: string
  }> {
    try {
      const result = await apiFetch<{ token: string; user: AuthUser }>(
        '/api/v1/auth/login',
        {
          method: 'POST',
          body: {
            email,
            password,
            ...(totpCode ? { totp_code: totpCode } : {}),
            ...(recoveryCode ? { recovery_code: recoveryCode } : {}),
          },
        },
      )
      token.value = result.token
      user.value = result.user
      return { ok: true, user: result.user }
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
    domains.value = []
    await navigateTo('/login')
  }

  return { token, user, domains, isDomainAdmin, fetchMe, login, logout }
}
