<script setup>
import { computed } from 'vue'

// Term GPA (dots) and CGPA after each term (line), on a 5 to 10 scale.
// Terms marked `projected` are drawn dashed, to the right of a dotted divider that
// marks the last completed term (for example "May 2026").
// `compact` is the smaller version used on the student dashboard.
const props = defineProps({
  terms: { type: Array, required: true },
  compact: { type: Boolean, default: false },
})

const W = props.compact ? 440 : 640
const H = props.compact ? 200 : 260
const pad = props.compact ? { l: 32, r: 20, t: 36, b: 34 } : { l: 40, r: 44, t: 40, b: 40 }
const yMin = 5
const yMax = 10

const rows = computed(() => props.terms.filter((t) => t.cgpaAfter != null))
const x = (i) => pad.l + (rows.value.length < 2 ? (W - pad.l - pad.r) / 2 : (i * (W - pad.l - pad.r)) / (rows.value.length - 1))
const y = (v) => pad.t + (1 - (v - yMin) / (yMax - yMin)) * (H - pad.t - pad.b)
const path = (list) => list.map(({ t, i }, k) => `${k ? 'L' : 'M'}${x(i)} ${y(t.cgpaAfter)}`).join(' ')

const indexed = computed(() => rows.value.map((t, i) => ({ t, i })))
const lastDone = computed(() => indexed.value.filter(({ t }) => !t.projected).at(-1))
const hasProjected = computed(() => rows.value.some((t) => t.projected))
const solid = computed(() => path(indexed.value.filter(({ t }) => !t.projected)))
// The dashed line starts at the last completed point so the two lines join up.
const dashed = computed(() => path(indexed.value.filter(({ t, i }) => t.projected || i === lastDone.value?.i)))
const divider = computed(() => {
  if (!hasProjected.value || !lastDone.value) return null
  const i = lastDone.value.i
  return { x: (x(i) + x(i + 1)) / 2, label: lastDone.value.t.term }
})

const ticks = props.compact ? [6, 8, 10] : [5, 6, 7, 8, 9, 10]
// "May 2026" becomes "May '26" in the compact chart so the labels fit.
const termLabel = (term) => {
  const match = props.compact && term.match(/^([A-Za-z]+)\s+(\d{4})$/)
  return match ? `${match[1]} '${match[2].slice(-2)}` : term
}
const summary = computed(() =>
  rows.value.map((t) => `${t.term}: ${t.projected ? 'projected ' : ''}term GPA ${t.termGpa ?? 'none'}, CGPA ${t.cgpaAfter}`).join('; '),
)
</script>

<template>
  <figure class="chart" :class="{ compact }">
    <svg :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="`CGPA by term. ${summary}`">
      <g v-for="t in ticks" :key="t">
        <line :x1="pad.l" :x2="W - pad.r" :y1="y(t)" :y2="y(t)" stroke="var(--line)" />
        <text :x="pad.l - 10" :y="y(t) + 4" text-anchor="end" class="tick">{{ t }}</text>
      </g>
      <g v-if="divider" class="divider">
        <line :x1="divider.x" :x2="divider.x" :y1="pad.t - 18" :y2="H - pad.b" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="2 5" stroke-linecap="round" />
        <text :x="divider.x - 8" :y="pad.t - 22" text-anchor="end" class="zone">{{ compact ? termLabel(divider.label) : `Completed · ${divider.label}` }}</text>
        <text :x="divider.x + 8" :y="pad.t - 22" text-anchor="start" class="zone">Projected</text>
      </g>
      <path :d="solid" fill="none" stroke="var(--route)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
      <path v-if="hasProjected" :d="dashed" fill="none" stroke="var(--route)" stroke-width="2.5" stroke-dasharray="6 6" stroke-linecap="round" opacity="0.7" />
      <g v-for="(t, i) in rows" :key="t.term">
        <circle v-if="t.termGpa != null" :cx="x(i)" :cy="y(t.termGpa)" r="5" fill="var(--surface)" stroke="var(--muted)" stroke-width="2" />
        <circle v-if="t.projected" :cx="x(i)" :cy="y(t.cgpaAfter)" r="6" fill="var(--surface)" stroke="var(--route)" stroke-width="2.5" />
        <circle v-else :cx="x(i)" :cy="y(t.cgpaAfter)" r="6" fill="var(--route)" />
        <text :x="x(i)" :y="y(t.cgpaAfter) - 14" text-anchor="middle" class="val" :class="{ proj: t.projected }">{{ t.cgpaAfter.toFixed(2) }}</text>
        <text :x="x(i)" :y="H - 12" text-anchor="middle" class="tick">{{ termLabel(t.term) }}</text>
      </g>
    </svg>
    <figcaption>
      <span><i class="key line"></i>CGPA after each term</span>
      <span v-if="hasProjected"><i class="key dash"></i>Projected (current term)</span>
      <span><i class="key dot"></i>Term GPA</span>
    </figcaption>
  </figure>
</template>

<style scoped>
.chart {
  margin: 0;
}

svg {
  width: 100%;
  height: auto;
  display: block;
}

.chart.compact .tick,
.chart.compact .zone {
  font-size: 11px;
}

.chart.compact .val {
  font-size: 12px;
}

.chart.compact figcaption {
  gap: 6px 12px;
  font-size: 0.75rem;
}

.tick {
  font-size: 13px;
  fill: var(--muted);
}

.zone {
  font-size: 12px;
  fill: var(--muted);
}

.val {
  font-size: 14px;
  font-weight: 600;
  fill: var(--route-ink);
}

.val.proj {
  fill: var(--muted);
  font-style: italic;
}

figcaption {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  font-size: 0.875rem;
  color: var(--muted);
  margin-top: 6px;
}

.key {
  display: inline-block;
  vertical-align: middle;
  margin-right: 8px;
}

.key.line {
  width: 18px;
  height: 3px;
  border-radius: 2px;
  background: var(--route);
}

.key.dash {
  width: 18px;
  height: 0;
  border-top: 2px dashed var(--route);
  opacity: 0.7;
}

.key.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 2px solid var(--muted);
}
</style>
