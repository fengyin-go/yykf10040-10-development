import { request } from './client'

/** 当班代签相关请求/回执类型，与后端 schemas、proxy 服务字段保持一致。 */
export type Grant = {
  id: number
  area: string
  shift: string
  trustee: string
  predecessor: string | null
  active: boolean
  revoked_reason: string | null
}

export type Signing = {
  id: number
  log_id: number
  log_code: string | null
  area: string
  shift: string
  handler: string
  handler_grant_id: number
  status: string
  in_flight: boolean
  receipt_id: number | null
  supplement_id: number | null
  collected_by?: string
}

export type Receipt = {
  id: number
  signing_id: number | null
  log_id: number
  log_code: string | null
  area: string
  shift: string
  handler: string
  actual_signer: string | null
  kind?: string
  remark?: string
}

export type ProxyResult = {
  ok: boolean
  message: string
  signing?: Signing | Grant | null
  receipt?: Receipt | null
  entry?: Record<string, unknown> | null
}

export type VerifyResult = {
  ok?: boolean
  message?: string
  log_id: number
  log_code: string | null
  handled: boolean
  handler: string | null
  status: string | null
  in_flight: boolean
  occupied: boolean
  receipt: Receipt | null
  available_actions: string[]
}

export type HandoverPage = {
  area: string
  shift: string
  grants: Grant[]
  signings: Signing[]
  receipts: Receipt[]
  logs: Record<string, unknown>[]
}

type ProxyPayload = {
  operator: string
  area: string
  shift: string
  log_id: number
  remark?: string
}

async function post(path: string, payload: unknown): Promise<ProxyResult> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export function grantProxy(input: {
  area: string
  shift: string
  trustee: string
  predecessor?: string
}): Promise<ProxyResult> {
  return post('/api/proxy/grants', input)
}

export function submitSigning(input: ProxyPayload): Promise<ProxyResult> {
  return post('/api/proxy/submit', input)
}

export function deliverSigning(input: ProxyPayload): Promise<ProxyResult> {
  return post('/api/proxy/deliver', input)
}

export function signLog(input: ProxyPayload): Promise<ProxyResult> {
  return post('/api/proxy/sign', input)
}

export function collectLog(input: ProxyPayload): Promise<ProxyResult> {
  return post('/api/proxy/collect', input)
}

export function supplementLog(input: ProxyPayload): Promise<ProxyResult> {
  return post('/api/proxy/supplement', input)
}

export async function verifyLog(logId: number): Promise<VerifyResult> {
  const response = await request(`/api/proxy/verify?log_id=${logId}`)
  if (!response.ok) throw new Error('代签核对读取失败')
  return await response.json()
}

export async function loadHandover(area: string, shift: string): Promise<HandoverPage> {
  const query = new URLSearchParams({ area, shift })
  const response = await request(`/api/proxy/handover?${query.toString()}`)
  if (!response.ok) throw new Error('班组交班页面读取失败')
  return await response.json()
}
