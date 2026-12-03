<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '@/api/client'
import { plural } from '@/lib/plural'
import { useProject } from '@/stores/project'

const store = useProject()
const error = ref('')

async function load() {
  error.value = ''
  try {
    if (!store.report) await store.loadReport()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити звіт'
  }
}
onMounted(load)

const num = (n: number) => n.toLocaleString('uk-UA')

const report = computed(() => store.report)
const book = computed(() => store.project?.book ?? null)

/** Кроки воронки: від сторінок до передумов. */
const steps = computed(() => {
  const f = report.value?.funnel
  if (!f) return []
  return [
    { key: 'pages', n: f.pages, label: 'сторінок', note: '' },
    { key: 'chunks', n: f.chunks, label: 'фрагментів', note: '' },
    {
      key: 'spheres',
      n: f.spheres,
      label: 'тем (сфер)',
      note: f.spheres_merged ? `злито ${num(f.spheres_merged)}` : '',
    },
    {
      key: 'units',
      n: f.units,
      label: 'одиниць знання',
      note: f.units_rejected ? `відкинуто ${num(f.units_rejected)}` : '',
    },
    {
      key: 'prerequisites',
      n: f.prerequisites,
      label: 'передумов',
      note: `з ${num(f.prerequisite_candidates)} кандидатів`,
    },
  ]
})

const maxSpheres = computed(() =>
  Math.max(1, ...(report.value?.by_section.map((s) => s.spheres) ?? [])),
)
const maxDensity = computed(() =>
  Math.max(1, ...(report.value?.by_section.map((s) => s.units_per_10_pages) ?? [])),
)

const TYPE_NAMES: Record<string, string> = {
  fact: 'Факти',
  definition: 'Означення',
  principle: 'Принципи',
  procedure: 'Процедури',
}
const TYPE_COLORS = [
  'var(--e-acc)',
  'var(--e-ink)',
  'var(--e-hl-bar)',
  'var(--e-err)',
  'var(--e-ink-2)',
]

const types = computed(() => {
  const entries = Object.entries(report.value?.unit_types ?? {}).filter(([, n]) => n > 0)
  const total = entries.reduce((a, [, n]) => a + n, 0)
  return entries
    .sort((a, b) => b[1] - a[1])
    .map(([key, n], i) => ({
      key,
      n,
      name: TYPE_NAMES[key] ?? key,
      color: TYPE_COLORS[i % TYPE_COLORS.length],
      share: total ? (100 * n) / total : 0,
    }))
})

const cost = computed(() => `$${(report.value?.cost_usd ?? 0).toFixed(2)}`)

const profile = computed(() => {
  const b = book.value
  if (!b) return ''
  const name = b.profile === 'humanities' ? 'гуманітарний' : 'типовий'
  const p = b.p_humanities
  return p === null ? name : `${name} · гуманітарність ${Math.round(p * 100)}%`
})
</script>

<template>
  <div v-if="error" class="e-col" role="alert" data-test="report-error">
    <p>{{ error }}</p>
    <button class="e-btn sm" type="button" data-test="report-retry" @click="load">Повторити</button>
  </div>
  <div v-else-if="!report" class="e-col" role="status" data-test="report-loading">
    Завантажую звіт…
  </div>
  <div v-else class="rp-wrap" data-test="tab-report">
    <h1>Як обробилася книга</h1>
    <p class="rp-sub" data-test="report-meta">
      {{ store.project?.title }}<template v-if="profile"> · профіль {{ profile }}</template> ·
      вартість обробки <b data-test="report-cost">{{ cost }}</b>
    </p>

    <div class="rp-funnel" data-test="report-funnel">
      <div v-for="s in steps" :key="s.key" class="rp-step" :data-step="s.key">
        <b>{{ num(s.n) }}</b>
        <span>{{ s.label }}</span>
        <em v-if="s.note">{{ s.note }}</em>
      </div>
    </div>

    <div class="rp-two">
      <section>
        <h2>Покриття за розділами</h2>
        <p v-if="!report.by_section.length" class="rp-muted" data-test="report-no-sections">
          Дані за розділами відсутні.
        </p>
        <table v-else data-test="report-sections">
          <thead>
            <tr>
              <th>Розділ</th>
              <th>Тем</th>
              <th>ОЗ на 10 с.</th>
              <th title="прийняті передумови">Зв’язки</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in report.by_section" :key="r.node_id" data-test="report-section">
              <td>
                <b>{{ r.title }}</b>
                <div class="rp-muted">{{ plural(r.units, 'одиниця', 'одиниці', 'одиниць') }}</div>
              </td>
              <td class="rp-bar">
                <div class="rp-hb g" :style="{ width: `${(100 * r.spheres) / maxSpheres}%` }" />
                <span>{{ num(r.spheres) }}</span>
              </td>
              <td class="rp-bar">
                <div
                  class="rp-hb"
                  :style="{ width: `${(100 * r.units_per_10_pages) / maxDensity}%` }"
                />
                <span>{{ r.units_per_10_pages.toFixed(1) }}</span>
              </td>
              <td class="rp-num">{{ num(r.links) }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section>
        <h2>Типи одиниць знання</h2>
        <p v-if="!types.length" class="rp-muted" data-test="report-no-types">
          Одиниць знання немає.
        </p>
        <template v-else>
          <div class="rp-stack" data-test="report-types">
            <i
              v-for="t in types"
              :key="t.key"
              :style="{ width: `${t.share}%`, background: t.color }"
              :title="t.name"
            />
          </div>
          <ul class="rp-legend">
            <li v-for="t in types" :key="t.key" data-test="report-type">
              <i :style="{ background: t.color }" />{{ t.name }} · {{ num(t.n) }}
            </li>
          </ul>
        </template>

        <h2>Що варто перевірити</h2>
        <p v-if="!report.warnings.length" class="rp-muted" data-test="report-no-warnings">
          Попереджень немає.
        </p>
        <ul v-else class="rp-flags" data-test="report-warnings">
          <li v-for="(w, i) in report.warnings" :key="i">{{ w }}</li>
        </ul>
      </section>
    </div>
  </div>
</template>

<style>
.rp-wrap {
  max-width: 1100px;
  margin: 0 auto;
  padding: 28px 24px 120px;
}
.rp-wrap h1 {
  font: 600 24px/1.25 var(--e-serif);
  margin: 0 0 6px;
}
.rp-wrap h2 {
  font: 600 17px/1.3 var(--e-serif);
  margin: 28px 0 10px;
}
.rp-sub,
.rp-muted {
  color: var(--e-ink-2);
  font-size: 14px;
  margin: 0;
}
.rp-funnel {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  margin: 18px 0 8px;
}
.rp-step {
  padding: 12px 14px;
  background: var(--e-card);
  border: 1px solid var(--e-line);
  border-right: 0;
}
.rp-step:first-child {
  border-radius: 14px 0 0 14px;
}
.rp-step:last-child {
  border-right: 1px solid var(--e-line);
  border-radius: 0 14px 14px 0;
}
.rp-step b {
  display: block;
  font: 600 24px/1.2 var(--e-serif);
  font-variant-numeric: tabular-nums;
}
.rp-step span {
  font-size: 13px;
  color: var(--e-ink-2);
}
.rp-step em {
  display: block;
  font-style: normal;
  font-size: 12px;
  color: var(--e-ink-2);
  margin-top: 4px;
}
.rp-two {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr);
  gap: 24px;
}
.rp-wrap table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14px;
}
.rp-wrap th {
  text-align: left;
  font-weight: 600;
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--e-ink-2);
  padding: 6px 8px;
  border-bottom: 1px solid var(--e-line-2);
}
.rp-wrap td {
  padding: 10px 8px;
  border-bottom: 1px solid var(--e-line);
  vertical-align: middle;
}
.rp-bar {
  width: 96px;
}
.rp-bar span,
.rp-num {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--e-ink-2);
}
.rp-hb {
  height: 10px;
  min-width: 2px;
  border-radius: 999px;
  background: var(--e-acc);
}
.rp-hb.g {
  background: var(--e-ink);
}
.rp-stack {
  display: flex;
  height: 18px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--e-line);
}
.rp-stack i {
  display: block;
  height: 100%;
}
.rp-legend {
  list-style: none;
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  padding: 0;
  margin: 10px 0 0;
  font-size: 14px;
}
.rp-legend li {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.rp-legend i {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}
.rp-flags {
  list-style: none;
  display: grid;
  gap: 8px;
  padding: 0;
  margin: 0;
}
.rp-flags li {
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  font-size: 14px;
}
@media (max-width: 1100px) {
  .rp-two {
    grid-template-columns: 1fr;
  }
  .rp-funnel {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
  }
  .rp-step,
  .rp-step:first-child,
  .rp-step:last-child {
    border: 1px solid var(--e-line);
    border-radius: 14px;
  }
}
</style>
