import type { UserRead } from './api'

export interface MessageRead {
  id: number
  uuid: string
  received_at: string
  created_at: string
  domain_id: number | null
  node_id: number | null
  client_ip: string | null
  client_hostname: string | null
  sender: string | null
  sender_domain: string | null
  recipients: string[]
  subject: string | null
  size: number
  verdict: string | null
  score: number | null
  scanned: boolean
  allow_listed: boolean
  block_listed: boolean
  learned: string | null
  released_at: string | null
  postfix_queue_id: string | null
  stored: boolean
}

export interface MessageHeaderRead {
  id: number
  position: number
  name: string
  value: string
}

export interface MessageScanReportRead {
  id: number
  engine: string
  symbol: string
  score: number
  description: string | null
}

export interface MessageRblRead {
  id: number
  name: string
  client_ip: string | null
  listed: boolean
  response: string | null
}

export interface MessageTransportRead {
  id: number
  postfix_queue_id: string | null
  occurred_at: string
  event: string
  detail: string | null
}

export interface MessageDetail {
  message: MessageRead
  headers: MessageHeaderRead[]
  scan_reports: MessageScanReportRead[]
  rbl_reports: MessageRblRead[]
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

export type { UserRead }
