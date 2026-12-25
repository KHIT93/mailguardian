// Domain-shaped validation rules (#259), shared by the domains pages
// and the allow/block list's entry types. One declaration instead of
// three drifting copies of the same regex.

import { z } from 'zod'

/** A DNS-looking name: lowercase labels, at least two of them. */
export const DOMAIN_NAME_RE = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$/

export const domainNameRule = z.string()
  .trim()
  .toLowerCase()
  .regex(DOMAIN_NAME_RE, 'Enter a valid domain name, e.g. mail.example.org')

/** One per line or comma-separated; each an IPv4 dotted quad or IPv6 (has a colon). */
export const relayIpsRule = z.string().superRefine((text, ctx) => {
  const ips = text.split(/[\n,]/).map(ip => ip.trim()).filter(Boolean)
  for (const ip of ips) {
    if (!/^\d+\.\d+\.\d+\.\d+$/.test(ip) && !ip.includes(':')) {
      ctx.addIssue({ code: 'custom', message: `“${ip}” is not an IP address` })
    }
  }
})
