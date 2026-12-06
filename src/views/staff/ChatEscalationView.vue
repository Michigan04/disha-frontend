<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import Icon from '../../components/Icon.vue'
import { api } from '../../services/api'

const route = useRoute()
const escalation = ref(null)
const loading = ref(true)
const saving = ref(false)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    escalation.value = await api.get(`/staff/chat-escalations/${route.params.id}`)
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function markReviewed() {
  if (!escalation.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    const result = await api.post(`/staff/chat-escalations/${route.params.id}/reviewed`)
    escalation.value.status = result.status
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>Chat review</h1>
      <p v-if="escalation">{{ escalation.studentName }} · {{ escalation.studentIdentifier }}</p>
    </header>

    <p v-if="error" class="error" role="alert"><Icon name="alert" /> {{ error }}</p>
    <p v-if="loading" class="muted" role="status">Loading the escalated conversation...</p>

    <template v-else-if="escalation">
      <section class="review panel">
        <div>
          <strong>Staff review status</strong>
          <span class="status" :class="{ done: escalation.status === 'reviewed' }">
            {{ escalation.status === 'reviewed' ? 'Reviewed' : 'Needs review' }}
          </span>
        </div>
        <button v-if="escalation.status !== 'reviewed'" type="button" class="btn" :disabled="saving" @click="markReviewed">
          {{ saving ? 'Saving...' : 'Mark reviewed' }}
        </button>
      </section>

      <ol class="transcript">
        <li v-for="(message, index) in escalation.messages" :key="`${index}-${message.role}`" class="panel">
          <strong>{{ message.role === 'user' ? 'Student' : 'Disha' }}</strong>
          <p>{{ message.content }}</p>
        </li>
      </ol>
      <p class="muted privacy">This is the stored conversation context for staff follow-up. Handle it as confidential student information.</p>
    </template>
  </div>
</template>

<style scoped>
.review {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 18px;
}

.review > div {
  display: flex;
  align-items: center;
  gap: 12px;
}

.status {
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--low-soft);
  color: var(--low);
  font-size: 0.875rem;
}

.status.done {
  background: var(--ok-soft);
  color: var(--ok);
}

.transcript {
  display: grid;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.transcript li {
  border-left: 4px solid var(--route-mid);
}

.transcript p {
  margin: 8px 0 0;
  white-space: pre-wrap;
}

.privacy {
  margin-top: 12px;
}

.error {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--high);
}

@media (max-width: 680px) {
  .review,
  .review > div {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
