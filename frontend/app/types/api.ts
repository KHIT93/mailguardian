export interface MessageRead {
  uuid: string
  received_at: string
  created_at: string
  client_ip: string | null
  client_hostname: string | null
  sender: string | null
  sender_domain: string | null
  recipients: string[]
  subject: string | null
  size: number
  /** The enforced Verdict — Rspamd's own, adjusted by signal weight. */
  verdict: string | null
  /** What Rspamd alone concluded (GLOSSARY: Verdict); null unscanned. */
  rspamd_verdict: string | null
  score: number | null
  /** The Signal Engine's additive adjustment (GLOSSARY: Quarantine Weight). */
  signal_weight: number
  scanned: boolean
  allow_listed: boolean
  block_listed: boolean
  learned: string | null
  released_at: string | null
  postfix_queue_id: string | null
  stored: boolean
  // Sender geography (#235): null unless local GeoIP is enabled
  client_country?: string | null
  // When this held message leaves quarantine (#268): created_at plus
  // the domain's effective retention; null when not held or kept forever.
  expires_at?: string | null
}

export interface MessageHeaderRead {
  position: number
  name: string
  value: string
}

export interface MessageScanReportRead {
  engine: string
  symbol: string
  score: number
  description: string | null
}

export interface MessageRblRead {
  name: string
  client_ip: string | null
  listed: boolean
  response: string | null
}

export interface MessageSignalRead {
  /** Stable snake_case identifier, e.g. `first_contact`. */
  name: string
  fired: boolean
  score_contribution: number
  /** The prose explanation — the panel's reason to exist (#239). */
  explanation: string | null
  evaluated_at: string
}

export interface MessageTransportRead {
  postfix_queue_id: string | null
  occurred_at: string
  event: string
  detail: string | null
}

export interface MessageReceivedHopRead {
  position: number
  /** Claimed HELO/rDNS host name — unverified. */
  from_host: string | null
  rdns: string | null
  ip: string | null
  /** Globally routable hop; false marks internal/private hops. */
  is_public: boolean
  by_host: string | null
  timestamp: string | null
  /** Resolved from local GeoIP for public hops; null while GeoIP is off. */
  country?: string | null
  /** First public hop in origin-first order — a spoofable heuristic. */
  is_originating?: boolean
}

export interface MessageDetail {
  message: MessageRead
  headers: MessageHeaderRead[]
  relay_path: MessageReceivedHopRead[]
  originating_ip?: string | null
  scan_reports: MessageScanReportRead[]
  rbl_reports: MessageRblRead[]
  signals: MessageSignalRead[]
  transport_log: MessageTransportRead[]
}

export interface MessagePage {
  items: MessageRead[]
  total: number
  limit: number
  offset: number
}

export interface MessagePreview {
  text: string | null
  html: string | null
}

export interface DomainRead {
  uuid: string
  name: string
  outbound_enabled: boolean
  allowed_outbound_ips: string[]
  created_at: string
  updated_at: string
}

export interface DomainPolicyRead {
  domain_uuid: string
  domain_name: string
  reject_score: number | null
  add_header_score: number | null
  quarantine_score: number | null
  greylist_score: number | null
  symbol_scores: Record<string, number>
  updated_at: string
}

export interface DomainPolicyUpsert {
  reject_score: number | null
  add_header_score: number | null
  quarantine_score: number | null
  greylist_score: number | null
  symbol_scores: Record<string, number>
}

export interface SymbolRule {
  symbol: string
  weight: number
  description: string | null
}

export interface SymbolGroup {
  group: string
  rules: SymbolRule[]
}

export interface MetricThreshold {
  action: string
  value: number
}

export interface MetricRead {
  actions: MetricThreshold[]
}

export interface LearnStatsRead {
  rspamd_version: string | null
  learned_total: number
  scanned_total: number
  spam_revision: number | null
  ham_revision: number | null
}

export interface AuditLogRead {
  created_at: string
  actor_uuid: string | null
  action: string
  target_type: string | null
  target_id: string | null
  detail: Record<string, unknown> | null
  ip: string | null
}

export interface TransportEntryRead {
  postfix_queue_id: string | null
  occurred_at: string
  event: string
  detail: string | null
  message_uuid: string | null
}

export interface TransportPage {
  items: TransportEntryRead[]
  total: number
  limit: number
  offset: number
}

export interface ServiceStatus {
  name: string
  up: boolean | null
  version: string | null
  detail: string | null
}

export interface SystemStatus {
  services: ServiceStatus[]
  load: Record<string, number>
}

export interface QueueRecipient {
  address: string
  delay_reason: string | null
}

export interface QueueEntry {
  queue_id: string
  queue_name: string
  arrival_time: string
  message_size: number
  sender: string
  recipients: QueueRecipient[]
}

export interface QueuePage {
  items: QueueEntry[]
  available: boolean
}

export interface QueueActionResult {
  queue_id: string
  action: string
  output: string | null
}

export interface HourPoint {
  hour: string
  total: number
}

export interface VolumePoint {
  date: string
  total: number
  deliver: number
  quarantine: number
  reject: number
  add_header: number
  other: number
}

export interface StatsSummary {
  messages_total: number
  messages_today: number
  quarantined_total: number
  quarantined_today: number
  allow_listed_total: number
  block_listed_total: number
  users_total: number
  domains_total: number
  nodes_total: number
}

export interface VerdictBreakdown {
  verdict: string | null
  count: number
}

export interface DomainStats {
  domain_uuid: string
  domain_name: string
  total: number
  quarantined: number
}

export interface SymbolStats {
  symbol: string
  count: number
  total_score: number
}

export interface CountryStats {
  country: string
  count: number
}


export interface NotificationAttemptRead {
  uuid: string
  notification_class: string
  template_version: number
  recipient: string
  subject: string
  status: 'pending' | 'sent' | 'failed' | 'superseded'
  attempts: number
  last_error: string | null
  dedupe_key: string | null
  created_at: string
  sent_at: string | null
  next_attempt_at: string | null
}
