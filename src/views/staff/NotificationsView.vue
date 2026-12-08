<script setup>
import { onMounted, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import { useAuthStore } from '../../stores/auth'
import { api } from '../../services/api'

const auth = useAuthStore()
const notifications = ref([])
const loading = ref(true)
const error = ref('')
const saving = ref('')

async function loadNotifications() {
  loading.value = true
  error.value = ''
  try {
    notifications.value = await api.cached('/notifications', 30_000)
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function markRead(notification) {
  saving.value = notification.id
  error.value = ''
  try {
    await api.post(`/notifications/${notification.id}/read`)
    notification.read = true
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = ''
  }
}

function createdAt(value) {
  return new Date(value).toLocaleString()
}

onMounted(loadNotifications)
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>Notifications</h1>
      <p>In-app alerts for assigned cases, student support requests, and automated risk follow-up.</p>
    </header>

    <p v-if="error" class="error" role="alert"><Icon name="alert" /> {{ error }}</p>
    <p v-if="loading" class="muted" role="status">Loading notifications...</p>
    <section v-else-if="!error && !notifications.length" class="empty panel">
      <h2>No notifications yet</h2>
      <p class="muted">New staff alerts will appear here.</p>
    </section>
    <ul v-else-if="!loading && !error" class="notification-list">
      <li v-for="notification in notifications" :key="notification.id" class="panel notification" :class="{ unread: !notification.read }">
        <div class="notification-head">
          <div>
            <span class="severity" :class="notification.severity">{{ notification.severity }}</span>
            <strong>{{ notification.title }}</strong>
          </div>
          <time :datetime="new Date(notification.at).toISOString()">{{ createdAt(notification.at) }}</time>
        </div>
        <p>{{ notification.message }}</p>
        <RouterLink
          v-if="notification.studentId && ['admin', 'support'].includes(auth.role)"
          class="btn quiet"
          :to="`/staff/students/${notification.studentId}`"
        >Review student</RouterLink>
        <RouterLink
          v-if="notification.conversationId"
          class="btn quiet"
          :to="`/staff/chat-escalations/${notification.conversationId}`"
        >Review chat context</RouterLink>
        <button v-if="!notification.read" type="button" class="btn quiet" :disabled="saving === notification.id" @click="markRead(notification)">
          {{ saving === notification.id ? 'Saving...' : 'Mark as read' }}
        </button>
        <span v-else class="muted read-label">Read</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.notification-list {
  display: grid;
  gap: 12px;
  list-style: none;
  margin: 0;
  padding: 0;
}

.notification {
  border-left: 4px solid var(--line-2);
}

.notification.unread {
  border-left-color: var(--tangerine);
}

.notification-head,
.notification-head > div {
  display: flex;
  align-items: center;
  gap: 10px;
}

.notification-head {
  justify-content: space-between;
}

.notification-head time {
  color: var(--muted);
  font-size: 0.8125rem;
}

.notification p {
  margin: 12px 0;
}

.severity {
  border-radius: 999px;
  padding: 3px 8px;
  background: var(--paper);
  color: var(--ink-2);
  font-size: 0.75rem;
  text-transform: capitalize;
}

.severity.critical {
  background: var(--high-soft);
  color: var(--high);
}

.severity.warning {
  background: var(--low-soft);
  color: var(--low);
}

.read-label {
  font-size: 0.875rem;
}

.empty {
  text-align: center;
}

.error {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--high);
}

@media (max-width: 680px) {
  .notification-head {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
