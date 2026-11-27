/** 干燥炉位接料 API：空炉筛选、接料券预约/撤销、发酵出料、占用与干燥历史。 */
import { fetchJson, request } from './client'

const API = '/api/oven'

export interface OccupationTicket {
  id: number
  券号: string
  炉ID: number
  炉号: string
  炉位名称: string
  发酵记录ID: number
  批次号: string
  茶类: string
  班组: string
  预约重量: number | string
  状态: '已预约' | '已上料' | '已作废'
  预约时间: string
  上料时间: string
  实际入炉重量: number | string
  干燥记录ID: number | string
  作废时间: string
  备注说明: string
}

export interface OvenCheck {
  炉ID: number
  炉号: string
  炉位名称: string
  适用茶类: string
  最大投入量: number
  可接上游: string
  运行状态: string
  占用状态: string
  可用: boolean
  资格判定: string
  不可用原因: string[]
  核对明细: Record<string, { 通过: boolean; 说明: string }>
  当前凭证: OccupationTicket | null
}

export interface OvenSearchResult {
  发酵记录ID: number
  批次号: string
  茶类: string
  班组: string
  待出料重量: number
  可用炉位数: number
  可用炉位: OvenCheck[]
  全部炉位: OvenCheck[]
}

export interface OvenSummary {
  炉ID: number
  炉号: string
  炉位名称: string
  适用茶类: string
  最大投入量: number | string
  可接上游: string
  运行状态: string
  当前占用: OccupationTicket | null
  是否空炉: boolean
}

export interface DryingRecord {
  id: number
  批次号: string
  茶类: string
  炉号: string
  原炉位: string
  接料券号: string
  实际入炉重量: number | string
  上游记录ID: number
  status: string
  [field: string]: string | number | boolean
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({ detail: '请求失败' }))
    throw new Error(typeof detail.detail === 'string' ? detail.detail : '请求被业务规则拒绝')
  }
  return response.json()
}

export async function listOvens(): Promise<{ ok: boolean; total: number; items: OvenSummary[] }> {
  return fetchJson(`${API}/ovens`)
}

export async function searchOvens(
  fermentationId: number,
  weight?: number,
): Promise<{ ok: boolean; detail: OvenSearchResult }> {
  const params = new URLSearchParams({ fermentation_id: String(fermentationId) })
  if (weight !== undefined) params.set('weight', String(weight))
  return fetchJson(`${API}/search?${params.toString()}`)
}

export async function reserveTicket(input: {
  oven_id: number
  fermentation_id: number
  team?: string
  weight?: number
}): Promise<{ ok: boolean; message: string; ticket: OccupationTicket }> {
  return postJson(`${API}/tickets`, input)
}

export async function listTickets(
  fermentationId?: number,
  status?: string,
): Promise<{ ok: boolean; total: number; items: OccupationTicket[] }> {
  const params = new URLSearchParams()
  if (fermentationId !== undefined) params.set('fermentation_id', String(fermentationId))
  if (status) params.set('status', status)
  const qs = params.toString()
  return fetchJson(`${API}/tickets${qs ? `?${qs}` : ''}`)
}

export async function revokeTicket(
  ticketId: number,
): Promise<{ ok: boolean; message: string; ticket: OccupationTicket }> {
  return postJson(`${API}/tickets/${ticketId}/revoke`, {})
}

export async function dischargeFromFermentation(input: {
  fermentation_id: number
  ticket_id: number
  actual_weight?: number
}): Promise<{ ok: boolean; message: string; drying: DryingRecord }> {
  return postJson(`${API}/discharge`, input)
}

export async function getOccupation(
  ovenId: number,
): Promise<{ ok: boolean; detail: Record<string, unknown> }> {
  return fetchJson(`${API}/occupations/${ovenId}`)
}

export async function getDryingRecords(input: {
  batchNo?: string
  ovenId?: number
}): Promise<{ ok: boolean; total: number; items: DryingRecord[] }> {
  const params = new URLSearchParams()
  if (input.batchNo) params.set('batch_no', input.batchNo)
  if (input.ovenId !== undefined) params.set('oven_id', String(input.ovenId))
  const qs = params.toString()
  return fetchJson(`${API}/drying-records${qs ? `?${qs}` : ''}`)
}
