<script setup>
// Staff home page (support staff and administrators).
//
// A plain, read-at-a-glance page:
//   1. Greeting with a one-line summary, and today's meetings.
//   2. An alert for students who just moved to High risk.
//   3. Follow-ups that are due, oldest first.
//   4. Support staff: their own cases. Administrators: caseload per staff member
//      and the state of data imports.
import { computed } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { useStaffStore } from '../../stores/staff'
import { STAFF, staffEvents } from '../../data/staff'
import { COURSES } from '../../data/courses'
import { INTERVENTION_TYPES } from '../../data/actions'
import { formatDate, greeting, relativeDay } from '../../utils/dates'
import TodayCard from '../../components/TodayCard.vue'
import Icon from '../../components/Icon.vue'
import Person from '../../components/staff/Person.vue'

const auth = useAuthStore()
const staff = useStaffStore()
const isAdmin = computed(() => auth.role === 'admin')
const myId = computed(() => auth.user.staffId)

const high = computed(() => staff.atRisk.filter((r) => r.risk.level === 'high'))
const low = computed(() => staff.atRisk.filter((r) => r.risk.level === 'low'))
const newHigh = computed(() => high.value.filter((r) => r.isNew))
const unassigned = computed(() => high.value.filter((r) => !r.owner))
const mine = computed(() => staff.atRisk.filter((r) => r.owner === myId.value))

// Support staff only see follow-ups for their own students.
const follow = computed(() => staff.followUps.filter((f) => isAdmin.value || staff.meta[f.studentId].owner === myId.value))
const dueNow = computed(() => follow.value.filter((f) => f.due))
const overdue = computed(() => follow.value.filter((f) => f.overdue))

const lastImport = computed(() => staff.imports[0])
const failedJobs = computed(() => staff.jobs.filter((j) => j.status === 'failed'))
const events = computed(() => staffEvents(myId.value))
</script>

<template>
  <div class="page wide">
    <div class="head-row">
      <header>
        <p class="where">{{ isAdmin ? 'Program administrator' : 'Support staff' }} · Sep 2026 term, week 7</p>
        <h1>{{ greeting() }}, {{ auth.user.name.split(' ')[0] }}</h1>
        <p class="summary">
          <template v-if="isAdmin">
            {{ high.length }} students are at High risk and {{ low.length }} at Low risk out of {{ staff.rows.length }}.
            <strong v-if="unassigned.length">{{ unassigned.length }} High-risk {{ unassigned.length === 1 ? 'student has' : 'students have' }} no owner yet.</strong>
          </template>
          <template v-else>
            You have {{ mine.length }} open {{ mine.length === 1 ? 'case' : 'cases' }}.
            {{ dueNow.length }} {{ dueNow.length === 1 ? 'follow-up is' : 'follow-ups are' }} due<template v-if="overdue.length">, {{ overdue.length }} of them overdue</template>.
          </template>
        </p>
        <p v-if="lastImport" class="fresh"><Icon name="clock" :size="15" /> Risk last recalculated {{ relativeDay(staff.lastRecalc).toLowerCase() }}, from {{ lastImport.category.toLowerCase() }} ({{ lastImport.term }})</p>
      </header>
      <TodayCard :events="events" />
    </div>

    <section v-if="newHigh.length" class="alert" aria-labelledby="alert-h">
      <div>
        <h2 id="alert-h">{{ newHigh.length }} {{ newHigh.length === 1 ? 'student' : 'students' }} moved to High risk after the last recalculation</h2>
        <div class="names">
          <RouterLink v-for="r in newHigh" :key="r.id" :to="`/staff/students/${r.id}`" class="name-chip">
            {{ r.name }} <span class="muted">· {{ r.main?.text }}</span>
            <span v-if="!r.owner" class="chip high">No owner</span>
          </RouterLink>
        </div>
      </div>
      <RouterLink v-if="isAdmin && unassigned.length" class="btn" :to="{ path: '/staff/students', query: { owner: 'none', risk: 'high' } }">Assign now</RouterLink>
    </section>

    <div class="cols">
      <section class="panel" aria-labelledby="f-h">
        <div class="panel-head">
          <h2 id="f-h">Follow-ups, oldest first</h2>
          <RouterLink to="/staff/interventions">All interventions</RouterLink>
        </div>
        <ul v-if="follow.length" class="list">
          <li v-for="f in follow.slice(0, 8)" :key="f.id">
            <RouterLink :to="`/staff/students/${f.studentId}`" class="f-row">
              <Icon :name="INTERVENTION_TYPES[f.type].icon" :size="16" class="f-ic" />
              <span class="f-main">
                <strong>{{ staff.row(f.studentId).name }}</strong>
                <span class="muted">{{ COURSES[f.courseId]?.name }} · {{ STAFF[staff.meta[f.studentId].owner]?.name || 'No owner' }}</span>
              </span>
              <span class="chip" :class="{ high: f.overdue }">{{ f.overdue ? `Overdue, ${formatDate(f.followUp, { weekday: undefined })}` : relativeDay(f.followUp) }}</span>
            </RouterLink>
          </li>
        </ul>
        <p v-else class="muted">Nothing due.</p>
      </section>

      <div class="side">
        <section v-if="!isAdmin" class="panel" aria-labelledby="m-h">
          <div class="panel-head">
            <h2 id="m-h">My cases</h2>
            <RouterLink :to="{ path: '/staff/students', query: { owner: 'me' } }">Open list</RouterLink>
          </div>
          <ul v-if="mine.length" class="list">
            <li v-for="r in mine" :key="r.id">
              <RouterLink :to="`/staff/students/${r.id}`" class="plain">
                <Person :name="r.name" :sub="r.main?.text" :size="32" :tone="r.risk.level" />
              </RouterLink>
            </li>
          </ul>
          <p v-else class="muted">No open cases.</p>
        </section>

        <template v-else>
          <section class="panel" aria-labelledby="l-h">
            <div class="panel-head">
              <h2 id="l-h">Caseload by staff member</h2>
            </div>
            <ul class="list">
              <li v-for="m in staff.caseload" :key="m.id" class="load-row">
                <Person :name="m.name" :sub="m.title" :size="32" />
                <span class="num">{{ m.cases.length }} of {{ m.capacity }} cases</span>
              </li>
            </ul>
          </section>

          <section class="panel" aria-labelledby="s-h">
            <div class="panel-head">
              <h2 id="s-h">Data and system</h2>
              <RouterLink to="/staff/data">Open</RouterLink>
            </div>
            <ul class="sys">
              <li v-if="lastImport">Last import: {{ lastImport.category }}, {{ relativeDay(lastImport.at).toLowerCase() }}</li>
              <li>Risk recalculated {{ relativeDay(staff.lastRecalc).toLowerCase() }} (rules v{{ staff.rules.version }})</li>
              <li v-for="j in failedJobs" :key="j.id" class="bad">{{ j.name }}: failed</li>
              <li>Language model for student messages: {{ staff.llmEnabled ? 'on' : 'off' }}</li>
            </ul>
          </section>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.wide {
  max-width: 1240px;
}

.head-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 28px;
  align-items: start;
  margin-bottom: 32px;
}

.where,
.fresh {
  color: var(--muted);
  font-size: 0.9375rem;
}

.summary {
  margin-top: 12px;
  font-size: 1.125rem;
  line-height: 1.55;
  color: var(--ink-2);
  max-width: 62ch;
}

.summary strong {
  color: var(--high);
  font-weight: 600;
}

.fresh {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
}

.alert {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 18px 22px;
  margin-bottom: 32px;
  border-radius: var(--r-m);
  background: var(--high-soft);
  border: 1px solid var(--high-mid);
}

.alert h2 {
  font-size: 1.0625rem;
  color: var(--high);
}

.names {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.name-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 12px;
  background: var(--surface);
  color: var(--ink);
  text-decoration: none;
  font-weight: 600;
}

.name-chip .muted {
  font-weight: 400;
}

.cols {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 24px;
  align-items: start;
}

.side {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.panel {
  padding: 26px 28px;
}

.list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.list li + li {
  border-top: 1px solid var(--line);
}

.f-row {
  display: grid;
  grid-template-columns: 20px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 14px 0;
  color: inherit;
  text-decoration: none;
}

.f-row:hover strong {
  color: var(--route-ink);
}

.f-ic {
  color: var(--muted);
}

.f-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  line-height: 1.4;
  min-width: 0;
}

.f-main strong {
  font-weight: 600;
}

.f-main .muted {
  font-size: 0.875rem;
}

.plain {
  display: block;
  padding: 12px 0;
  color: inherit;
  text-decoration: none;
}

.load-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 0;
}

.sys {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sys .bad {
  color: var(--high);
}

@media (max-width: 1100px) {
  .head-row {
    grid-template-columns: 1fr;
    gap: 18px;
  }
}

@media (max-width: 900px) {
  .cols {
    grid-template-columns: 1fr;
  }
  .alert {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
