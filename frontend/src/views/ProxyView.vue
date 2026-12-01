<template>
  <section class="page" data-module="proxy">
    <header class="page-head">
      <div>
        <h2>当班代签 · 班组交班</h2>
        <p class="page-desc">
          调度按工区/班次发放当班代签资格；领班对当夜作业日志发起代签、送出、签收与收尾，
          交班时按代签回执核对实际签收人。资格只在对应工区/班次内有效，跨工区即越权。
        </p>
      </div>
    </header>

    <form class="filter-bar" @submit.prevent="reload">
      <label class="filter-item">
        <span>工区</span>
        <input v-model="area" data-testid="proxy-area" placeholder="如 Z1" />
      </label>
      <label class="filter-item">
        <span>班次</span>
        <input v-model="shift" data-testid="proxy-shift" placeholder="如 夜班" />
      </label>
      <button class="btn" data-testid="proxy-query" type="submit">读取交班页</button>
    </form>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">在任受托人</span>
        <strong class="stat-value">{{ activeTrustee ?? '—' }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">在途占用</span>
        <strong class="stat-value">{{ inFlightCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">回执/补录笔数</span>
        <strong class="stat-value">{{ page?.receipts.length ?? 0 }}</strong>
      </article>
    </div>

    <p v-if="message" class="error-text" data-testid="proxy-message">{{ message }}</p>

    <section class="proxy-block">
      <h3>资格授权 / 换手改派</h3>
      <form class="filter-bar" @submit.prevent="doGrant">
        <label class="filter-item">
          <span>受托人</span>
          <input v-model="grantForm.trustee" data-testid="grant-trustee" placeholder="领班标识" />
        </label>
        <label class="filter-item">
          <span>前任(可选)</span>
          <input v-model="grantForm.predecessor" data-testid="grant-predecessor" placeholder="被收回的旧领班" />
        </label>
        <button class="btn primary" data-testid="grant-submit" type="submit">生效授权/换手</button>
      </form>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>资格单</th><th>工区</th><th>班次</th><th>受托人</th><th>前任</th><th>状态</th></tr>
          </thead>
          <tbody>
            <tr v-for="g in page?.grants ?? []" :key="g.id" :data-status="g.active ? '在任' : '失效'">
              <td>#{{ g.id }}</td>
              <td>{{ g.area }}</td>
              <td>{{ g.shift }}</td>
              <td>{{ g.trustee }}</td>
              <td>{{ g.predecessor ?? '—' }}</td>
              <td>{{ g.active ? '在任' : `失效（${g.revoked_reason ?? '换手'}）` }}</td>
            </tr>
            <tr v-if="!(page?.grants.length)"><td colspan="6" class="empty-state">暂无资格记录</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="proxy-block">
      <h3>作业日志代签办理</h3>
      <form class="filter-bar" @submit.prevent="reload">
        <label class="filter-item">
          <span>办理人身份</span>
          <input v-model="operator" data-testid="proxy-operator" placeholder="当前操作领班" />
        </label>
      </form>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>日志</th><th>登记编号</th><th>主状态</th><th>代签状态</th>
              <th>办理归属</th><th>在途占用</th><th>可执行动作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in logRows" :key="Number(row.id)" :data-testid="`proxy-row-${row.id}`">
              <td>L{{ row.id }}</td>
              <td>{{ row['登记编号'] }}</td>
              <td>{{ row.status }}</td>
              <td>{{ signingOf(Number(row.id))?.status ?? '未发起' }}</td>
              <td>{{ signingOf(Number(row.id))?.handler ?? '—' }}</td>
              <td>{{ signingOf(Number(row.id))?.in_flight ? '是' : '否' }}</td>
              <td class="row-actions">
                <button class="link" data-testid="proxy-verify" type="button" @click="doVerify(Number(row.id))">核对</button>
                <button class="link" type="button" @click="run(submitSigning, Number(row.id), '发起代签')">发起代签</button>
                <button class="link" type="button" @click="run(deliverSigning, Number(row.id), '送出签认')">送出签认</button>
                <button class="link" type="button" @click="run(signLog, Number(row.id), '签收', true)">签收登记</button>
                <button class="link" type="button" @click="run(collectLog, Number(row.id), '收尾领取')">收尾领取</button>
                <button class="link" type="button" @click="run(supplementLog, Number(row.id), '接手补录')">接手补录</button>
              </td>
            </tr>
            <tr v-if="!logRows.length">
              <td colspan="7" class="empty-state">该工区/班次暂无作业日志</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="verify" class="proxy-block" data-testid="proxy-verify-panel">
      <h3>核对：{{ verify.log_code ?? `日志 ${verify.log_id}` }}</h3>
      <ul class="verify-list">
        <li>是否已办理：{{ verify.handled ? '是' : '否' }}</li>
        <li>实际办理归属：{{ verify.handler ?? '—' }}</li>
        <li>代签状态：{{ verify.status ?? '—' }}</li>
        <li>在途签认是否仍占用：{{ verify.occupied ? '是（在途，未回执）' : '否' }}</li>
        <li>回执实际签收人：{{ verify.receipt?.actual_signer ?? '—' }}</li>
        <li>回执班次：{{ verify.receipt?.shift ?? '—' }}</li>
        <li>还能继续的动作：{{ verify.available_actions.length ? verify.available_actions.join('、') : '无（已闭环）' }}</li>
      </ul>
    </section>

    <section class="proxy-block">
      <h3>代签回执 / 补录（交班核对）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>回执</th><th>日志</th><th>类型</th><th>办理人</th><th>实际签收人</th><th>工区</th><th>班次</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in page?.receipts ?? []" :key="r.id" :data-testid="`receipt-${r.id}`">
              <td>#{{ r.id }}</td>
              <td>{{ r.log_code ?? r.log_id }}</td>
              <td>{{ r.kind ?? '签收' }}</td>
              <td>{{ r.handler }}</td>
              <td>{{ r.actual_signer ?? '—' }}</td>
              <td>{{ r.area }}</td>
              <td>{{ r.shift }}</td>
            </tr>
            <tr v-if="!(page?.receipts.length)"><td colspan="7" class="empty-state">暂无回执</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  collectLog,
  deliverSigning,
  grantProxy,
  loadHandover,
  signLog,
  submitSigning,
  supplementLog,
  verifyLog,
} from '@/api/proxy-service'
import type {
  EntryRowLite,
  HandoverPage,
  ProxyResult,
  Signing,
  VerifyResult,
} from '@/data/proxy-types'

type ActionFn = (input: {
  operator: string
  area: string
  shift: string
  log_id: number
  remark?: string
}) => Promise<ProxyResult>

const area = ref('Z1')
const shift = ref('夜班')
const operator = ref('新领班')
const grantForm = ref({ trustee: '新领班', predecessor: '老领班' })
const page = ref<HandoverPage | null>(null)
const verify = ref<VerifyResult | null>(null)
const message = ref('')

const activeTrustee = computed(
  () => page.value?.grants.find((g) => g.active)?.trustee ?? null,
)
const inFlightCount = computed(
  () => page.value?.signings.filter((s) => s.in_flight).length ?? 0,
)
const logRows = computed<EntryRowLite[]>(
  () => (page.value?.logs as EntryRowLite[]) ?? [],
)

function signingOf(logId: number): Signing | undefined {
  return page.value?.signings.find((s) => s.log_id === logId)
}

async function reload() {
  message.value = ''
  if (!area.value.trim() || !shift.value.trim()) {
    message.value = '请先填写工区和班次'
    return
  }
  try {
    page.value = await loadHandover(area.value.trim(), shift.value.trim())
    verify.value = null
  } catch (error) {
    message.value = error instanceof Error ? error.message : '交班页读取失败'
  }
}

async function doGrant() {
  message.value = ''
  try {
    const result = await grantProxy({
      area: area.value.trim(),
      shift: shift.value.trim(),
      trustee: grantForm.value.trustee.trim(),
      predecessor: grantForm.value.predecessor.trim() || undefined,
    })
    message.value = result.message
    await reload()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '授权失败'
  }
}

async function run(fn: ActionFn, logId: number, label: string, askSigner = false) {
  message.value = ''
  let remark: string | undefined
  if (askSigner) {
    const input = window.prompt('实际签收人', operator.value)
    if (input === null) return
    remark = input || operator.value
  }
  try {
    const result = await fn({
      operator: operator.value.trim(),
      area: area.value.trim(),
      shift: shift.value.trim(),
      log_id: logId,
      remark,
    })
    message.value = result.ok ? `${label}：${result.message}` : `${label}被拒：${result.message}`
    await reload()
  } catch (error) {
    message.value = error instanceof Error ? error.message : `${label}失败`
  }
}

async function doVerify(logId: number) {
  message.value = ''
  try {
    verify.value = await verifyLog(logId)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '核对失败'
  }
}

onMounted(reload)
</script>
