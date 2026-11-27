<template>
  <div class="oven-board">
    <header class="view-header">
      <h2>干燥炉位接料看板</h2>
      <p>按准备进入干燥的发酵茶批筛选空炉，核对茶类、最大投入量与上游衔接；炉位接料券与茶批绑定，同一空炉同一时段只有一个接料位。</p>
    </header>

    <!-- 发酵批次选择 + 空炉筛选 -->
    <section class="panel">
      <h3>第一步：选择发酵茶批并筛选可用炉</h3>
      <div class="form-inline">
        <div class="form-group">
          <label>发酵记录ID（准备出料的茶批）</label>
          <input v-model.number="fermentationId" type="number" min="1" placeholder="如 4" data-testid="ferm-id-input" />
        </div>
        <div class="form-group">
          <label>出料重量覆盖（kg，可选）</label>
          <input v-model.number="weightOverride" type="number" min="0" step="0.1" placeholder="留空取发酵批待出料重量" />
        </div>
        <button class="btn primary" type="button" data-testid="oven-search" :disabled="loading" @click="doSearch">
          {{ loading ? '筛选中…' : '筛选空炉' }}
        </button>
      </div>

      <div v-if="batchCtx" class="batch-context">
        <span class="ctx-tag">批号：<strong>{{ batchCtx.批次号 }}</strong></span>
        <span class="ctx-tag">茶类：<strong>{{ batchCtx.茶类 }}</strong></span>
        <span class="ctx-tag">班组：<strong>{{ batchCtx.班组 }}</strong></span>
        <span class="ctx-tag">待出料：<strong>{{ batchCtx.待出料重量 }}kg</strong></span>
        <span class="ctx-tag">可用炉位：<strong class="pass">{{ batchCtx.可用炉位数 }}</strong> 个</span>
      </div>

      <div v-if="message" class="result-msg" :class="messageOk ? 'success' : 'error'">{{ message }}</div>

      <table v-if="searchResult" class="data-grid" data-testid="oven-search-table">
        <thead>
          <tr>
            <th>炉号/炉位</th>
            <th>适用茶类</th>
            <th>最大投入量</th>
            <th>可接上游</th>
            <th>运行状态</th>
            <th>占用状态</th>
            <th>资格判定</th>
            <th>不可用原因解释</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="oven in searchResult.全部炉位" :key="oven.炉ID" :class="{ 'row-available': oven.可用 }">
            <td>
              <strong>{{ oven.炉号 }}</strong>
              <div class="muted">{{ oven.炉位名称 }}</div>
            </td>
            <td>{{ oven.适用茶类 }}</td>
            <td>{{ oven.最大投入量 }}kg</td>
            <td>{{ oven.可接上游 === 'fermentation' ? '发酵段' : oven.可接上游 }}</td>
            <td>
              <span class="badge" :class="oven.运行状态 === '运行中' ? 'badge-ok' : 'badge-off'">{{ oven.运行状态 }}</span>
            </td>
            <td>
              <span class="badge" :class="occupancyClass(oven.占用状态)">{{ oven.占用状态 }}</span>
            </td>
            <td>
              <span class="badge" :class="oven.可用 ? 'badge-ok' : (oven.资格判定 === '无资格' ? 'badge-off' : 'badge-warn')">
                {{ oven.资格判定 }}
              </span>
            </td>
            <td class="reason-cell">
              <span v-if="oven.不可用原因.length === 0" class="pass">全部核对项通过</span>
              <ul v-else class="reason-list">
                <li v-for="(reason, idx) in oven.不可用原因" :key="idx">{{ reason }}</li>
              </ul>
            </td>
            <td>
              <button
                v-if="oven.可用"
                class="btn small primary"
                type="button"
                :data-testid="`reserve-${oven.炉ID}`"
                :disabled="busy"
                @click="doReserve(oven.炉ID)"
              >
                申请接料券
              </button>
              <span v-else class="muted">不可预约</span>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 接料券与出料操作 -->
    <section class="panel">
      <h3>第二步：炉位接料券与发酵出料</h3>
      <div class="form-inline">
        <div class="form-group">
          <label>按发酵记录ID过滤接料券（可选）</label>
          <input v-model.number="ticketFermFilter" type="number" min="1" placeholder="留空查看全部" />
        </div>
        <button class="btn" type="button" @click="loadTickets">刷新接料券</button>
      </div>

      <table class="data-grid" data-testid="ticket-table">
        <thead>
          <tr>
            <th>券号</th>
            <th>批号/茶类</th>
            <th>班组</th>
            <th>炉位</th>
            <th>预约重量</th>
            <th>状态</th>
            <th>预约/上料时间</th>
            <th>实际入炉/干燥记录</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="ticket in tickets" :key="ticket.id" :class="{ 'row-void': ticket.状态 === '已作废', 'row-loaded': ticket.状态 === '已上料' }">
            <td><strong>{{ ticket.券号 }}</strong></td>
            <td>{{ ticket.批次号 }}<div class="muted">{{ ticket.茶类 }}</div></td>
            <td>{{ ticket.班组 }}</td>
            <td>{{ ticket.炉号 }}<div class="muted">{{ ticket.炉位名称 }}</div></td>
            <td>{{ ticket.预约重量 }}kg</td>
            <td><span class="badge" :class="ticketStatusClass(ticket.状态)">{{ ticket.状态 }}</span></td>
            <td class="muted">{{ ticket.上料时间 || ticket.预约时间 }}</td>
            <td class="muted">
              <span v-if="ticket.实际入炉重量 !== ''">{{ ticket.实际入炉重量 }}kg / 干燥#{{ ticket.干燥记录ID }}</span>
              <span v-else>—</span>
            </td>
            <td class="row-actions-cell">
              <button
                v-if="ticket.状态 === '已预约'"
                class="btn small primary"
                type="button"
                :data-testid="`discharge-${ticket.id}`"
                :disabled="busy"
                @click="doDischarge(ticket)"
              >
                发酵出料
              </button>
              <button
                v-if="ticket.状态 === '已预约'"
                class="btn small danger"
                type="button"
                :data-testid="`revoke-${ticket.id}`"
                :disabled="busy"
                @click="doRevoke(ticket)"
              >
                撤销预约
              </button>
              <span v-else class="muted">{{ ticket.状态 === '已上料' ? '历史占用不可改' : '凭证保留' }}</span>
            </td>
          </tr>
          <tr v-if="tickets.length === 0">
            <td colspan="9" class="empty-state">暂无接料券，先在上方筛选空炉并申请</td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 干燥记录反查 -->
    <section class="panel">
      <h3>第三步：干燥记录反查实际入炉批次</h3>
      <div class="form-inline">
        <div class="form-group">
          <label>按批号查询</label>
          <input v-model="queryBatchNo" placeholder="如 BATCH-FT-A" data-testid="batch-query-input" />
        </div>
        <div class="form-group">
          <label>按炉ID查询（可选）</label>
          <input v-model.number="queryOvenId" type="number" min="1" placeholder="如 1" />
        </div>
        <button class="btn primary" type="button" data-testid="drying-query" @click="loadDryingRecords">查询干燥记录</button>
      </div>
      <table v-if="dryingRecords.length" class="data-grid" data-testid="drying-record-table">
        <thead>
          <tr>
            <th>干燥#</th>
            <th>批号</th>
            <th>茶类</th>
            <th>炉号</th>
            <th>原炉位</th>
            <th>接料券号</th>
            <th>实际入炉重量</th>
            <th>上游发酵#</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="rec in dryingRecords" :key="rec.id">
            <td>{{ rec.id }}</td>
            <td><strong>{{ rec.批次号 }}</strong></td>
            <td>{{ rec.茶类 }}</td>
            <td>{{ rec.炉号 }}</td>
            <td>{{ rec.原炉位 }}</td>
            <td>{{ rec.接料券号 }}</td>
            <td>{{ rec.实际入炉重量 }}kg</td>
            <td>{{ rec.上游记录ID }}</td>
            <td>{{ rec.status }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">输入批号或炉ID查询实际进入干燥的记录。</p>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  dischargeFromFermentation,
  getDryingRecords,
  listTickets,
  reserveTicket,
  revokeTicket,
  searchOvens,
  type DryingRecord,
  type OccupationTicket,
  type OvenSearchResult,
} from '@/api/oven-client'

const route = useRoute()
const initialFerm = Number(route.query.fermentation_id)
const fermentationId = ref<number | null>(Number.isFinite(initialFerm) && initialFerm > 0 ? initialFerm : 4)
const weightOverride = ref<number | null>(null)
const loading = ref(false)
const busy = ref(false)
const message = ref('')
const messageOk = ref(false)
const searchResult = ref<OvenSearchResult | null>(null)

const tickets = ref<OccupationTicket[]>([])
const ticketFermFilter = ref<number | null>(null)

const queryBatchNo = ref('')
const queryOvenId = ref<number | null>(null)
const dryingRecords = ref<DryingRecord[]>([])

const batchCtx = ref<OvenSearchResult | null>(null)

function notify(ok: boolean, text: string) {
  messageOk.value = ok
  message.value = text
}

function occupancyClass(status: string): string {
  if (status === '空炉') return 'badge-ok'
  if (status === '已经上料') return 'badge-off'
  return 'badge-warn'
}

function ticketStatusClass(status: string): string {
  if (status === '已上料') return 'badge-off'
  if (status === '已作废') return 'badge-warn'
  return 'badge-ok'
}

async function doSearch() {
  if (!fermentationId.value) {
    notify(false, '请先填写发酵记录ID')
    return
  }
  loading.value = true
  message.value = ''
  try {
    const result = await searchOvens(
      Number(fermentationId.value),
      weightOverride.value === null ? undefined : Number(weightOverride.value),
    )
    searchResult.value = result.detail
    batchCtx.value = result.detail
    notify(true, `筛选完成：${result.detail.可用炉位数} 个炉位当前可接这批茶`)
  } catch (error) {
    searchResult.value = null
    batchCtx.value = null
    notify(false, error instanceof Error ? error.message : '空炉筛选失败')
  } finally {
    loading.value = false
  }
}

async function doReserve(ovenId: number) {
  if (!fermentationId.value) return
  busy.value = true
  try {
    const result = await reserveTicket({
      oven_id: ovenId,
      fermentation_id: Number(fermentationId.value),
      weight: weightOverride.value === null ? undefined : Number(weightOverride.value),
    })
    notify(true, result.message)
    await Promise.all([doSearchSilent(), loadTickets()])
  } catch (error) {
    notify(false, error instanceof Error ? error.message : '预约失败')
  } finally {
    busy.value = false
  }
}

async function doSearchSilent() {
  if (!fermentationId.value) return
  try {
    const result = await searchOvens(
      Number(fermentationId.value),
      weightOverride.value === null ? undefined : Number(weightOverride.value),
    )
    searchResult.value = result.detail
    batchCtx.value = result.detail
  } catch {
    // 静默刷新，保留主操作提示
  }
}

async function loadTickets() {
  try {
    const result = await listTickets(
      ticketFermFilter.value === null ? undefined : Number(ticketFermFilter.value),
    )
    tickets.value = result.items
  } catch (error) {
    notify(false, error instanceof Error ? error.message : '接料券读取失败')
  }
}

async function doDischarge(ticket: OccupationTicket) {
  busy.value = true
  try {
    const result = await dischargeFromFermentation({
      fermentation_id: ticket.发酵记录ID,
      ticket_id: ticket.id,
      actual_weight: Number(ticket.预约重量) || undefined,
    })
    notify(true, result.message)
    await Promise.all([loadTickets(), doSearchSilent()])
  } catch (error) {
    notify(false, error instanceof Error ? error.message : '发酵出料失败')
  } finally {
    busy.value = false
  }
}

async function doRevoke(ticket: OccupationTicket) {
  busy.value = true
  try {
    const result = await revokeTicket(ticket.id)
    notify(true, result.message)
    await Promise.all([loadTickets(), doSearchSilent()])
  } catch (error) {
    notify(false, error instanceof Error ? error.message : '撤销失败')
  } finally {
    busy.value = false
  }
}

async function loadDryingRecords() {
  try {
    const result = await getDryingRecords({
      batchNo: queryBatchNo.value.trim() || undefined,
      ovenId: queryOvenId.value === null ? undefined : Number(queryOvenId.value),
    })
    dryingRecords.value = result.items
    if (!result.items.length) notify(false, '未查到匹配的干燥记录')
    else notify(true, `查到 ${result.items.length} 条干燥记录，可确认实际入炉批号与原炉位`)
  } catch (error) {
    notify(false, error instanceof Error ? error.message : '干燥记录查询失败')
  }
}

onMounted(() => {
  void doSearch()
  void loadTickets()
})
</script>

<style scoped>
.oven-board {
  padding: 24px;
  max-width: 1280px;
  margin: 0 auto;
}

.view-header {
  margin-bottom: 20px;
}

.view-header h2 {
  font-size: 24px;
  color: #2c3e50;
  margin-bottom: 8px;
}

.view-header p {
  color: #7f8c8d;
  font-size: 13px;
  line-height: 1.6;
}

.panel {
  background: white;
  border-radius: 8px;
  padding: 20px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
  margin-bottom: 20px;
}

.panel h3 {
  font-size: 16px;
  color: #2c3e50;
  margin-bottom: 16px;
  padding-bottom: 8px;
  border-bottom: 1px solid #eee;
}

.form-inline {
  display: flex;
  gap: 16px;
  align-items: flex-end;
  flex-wrap: wrap;
}

.form-group {
  display: flex;
  flex-direction: column;
  min-width: 220px;
}

.form-group label {
  font-size: 12px;
  color: #7f8c8d;
  margin-bottom: 4px;
}

.form-group input {
  padding: 8px 12px;
  border: 1px solid #ddd;
  border-radius: 4px;
  font-size: 14px;
}

.btn {
  padding: 8px 16px;
  border: 1px solid #ddd;
  border-radius: 4px;
  background: white;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.btn:hover {
  background: #f5f5f5;
}

.btn.primary {
  background: #3498db;
  color: white;
  border-color: #3498db;
}

.btn.primary:hover {
  background: #2980b9;
}

.btn.danger {
  background: #e74c3c;
  color: white;
  border-color: #e74c3c;
}

.btn.danger:hover {
  background: #c0392b;
}

.btn.small {
  padding: 5px 10px;
  font-size: 12px;
  margin-right: 6px;
}

.btn:disabled {
  background: #bdc3c7;
  border-color: #bdc3c7;
  color: white;
  cursor: not-allowed;
}

.batch-context {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin: 14px 0 4px;
}

.ctx-tag {
  background: #f3f8ff;
  border: 1px solid #d6e8fb;
  border-radius: 16px;
  padding: 4px 12px;
  font-size: 12px;
  color: #34495e;
}

.data-grid {
  width: 100%;
  border-collapse: collapse;
  margin-top: 14px;
  font-size: 12px;
}

.data-grid th,
.data-grid td {
  border: 1px solid #e8e8e8;
  padding: 8px 10px;
  text-align: left;
  vertical-align: top;
}

.data-grid th {
  background: #f8f9fa;
  color: #2c3e50;
  font-weight: 600;
}

.row-available {
  background: #f4fbf6;
}

.row-void {
  background: #fdf3f3;
}

.row-loaded {
  background: #f7f7f7;
}

.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 11px;
  white-space: nowrap;
}

.badge-ok {
  background: #d4edda;
  color: #155724;
}

.badge-warn {
  background: #fff3cd;
  color: #856404;
}

.badge-off {
  background: #f8d7da;
  color: #721c24;
}

.reason-cell {
  max-width: 320px;
}

.reason-list {
  margin: 0;
  padding-left: 16px;
  color: #a94442;
}

.muted {
  color: #95a5a6;
  font-size: 11px;
}

.pass {
  color: #27ae60;
}

.result-msg {
  margin-top: 12px;
  padding: 8px 12px;
  border-radius: 4px;
  font-size: 13px;
}

.result-msg.success {
  background: #d4edda;
  color: #155724;
  border: 1px solid #c3e6cb;
}

.result-msg.error {
  background: #f8d7da;
  color: #721c24;
  border: 1px solid #f5c6cb;
}

.row-actions-cell {
  white-space: nowrap;
}

.empty-state {
  text-align: center;
  color: #bdc3c7;
  padding: 20px;
}
</style>
