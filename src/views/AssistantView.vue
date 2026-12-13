<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useStudentStore } from '../stores/student'
import { ask, buildContext, chatState, checkChatStatus, getChatConversation, getChatConversations, MCP_TOOL_LABELS, requestSupportContact, RESPONSE_SCHEMA } from '../services/chat'
import JsonViewer from '../components/JsonViewer.vue'
import Icon from '../components/Icon.vue'
import AiMark from '../components/AiMark.vue'

const store = useStudentStore()
const route = useRoute()

const messages = reactive([])
const draft = ref('')
const busy = ref(false)
const thread = ref(null)
const context = computed(() => buildContext(store))
const showContext = ref(false)
const conversationId = ref(null)
const escalationStatus = ref(null)
const supportRequestBusy = ref(false)
const supportRequestMessage = ref('')
const supportRequestError = ref('')
const chatHistory = ref([])
const historyLoading = ref(false)
const historyError = ref('')
const historyPage = ref(1)
const historyPages = ref(1)
const historyTotal = ref(0)
const openingConversationId = ref(null)

const starters = [
  'What is my CGPA?',
  'Will I pass my courses this term?',
  'Am I eligible for my next OPPE?',
  'How many terms do I have left?',
  'What should I do about my failed course?',
  'When is my next live session?',
  'What do I need to reach a CGPA of 8?',
]

const CONFIDENCE = { high: 'High confidence', medium: 'Medium confidence', low: 'Low confidence' }
const PROVIDER_LABELS = { openrouter: 'OpenRouter', gemini: 'Gemini', ollama: 'Ollama' }

function formatHistoryDate(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString()
}

function formatSource(source) {
  const details = []
  if (Number.isInteger(source.version)) details.push(`Version ${source.version}`)
  if (source.academic_term) details.push(source.academic_term)
  if (Number.isInteger(source.page_start)) {
    details.push(Number.isInteger(source.page_end) && source.page_end !== source.page_start
      ? `pp. ${source.page_start}-${source.page_end}`
      : `p. ${source.page_start}`)
  }
  return details.length ? `${source.title} (${details.join(', ')})` : source.title
}

async function scrollDown() {
  await nextTick()
  thread.value?.lastElementChild?.scrollIntoView({ behavior: 'smooth', block: 'end' })
}

async function send(text) {
  const q = (text ?? draft.value).trim()
  if (!q || busy.value) return
  draft.value = ''
  const history = messages.map((m) => ({ role: m.role, content: m.role === 'user' ? m.text : JSON.stringify(m.data ?? { error: m.error }) }))
  messages.push({ role: 'user', text: q })
  busy.value = true
  scrollDown()
  try {
    const data = await ask(q, history, store, conversationId.value)
    if (data.conversationId) {
      conversationId.value = data.conversationId
      localStorage.setItem(`disha-chat-${store.student.id}`, data.conversationId)
      escalationStatus.value = data.escalationStatus ?? null
    }
    messages.push({ role: 'assistant', data, showJson: false, requested: false })
    await refreshChatHistory(1)
  } catch (err) {
    messages.push({ role: 'assistant', error: err.message })
  } finally {
    busy.value = false
    scrollDown()
  }
}

function newConversation() {
  if (busy.value || openingConversationId.value) return
  localStorage.removeItem(`disha-chat-${store.student.id}`)
  conversationId.value = null
  escalationStatus.value = null
  messages.splice(0, messages.length)
  historyPage.value = 1
  historyError.value = ''
}

async function refreshChatHistory(page = historyPage.value) {
  historyLoading.value = true
  historyError.value = ''
  try {
    const result = await getChatConversations(page)
    chatHistory.value = Array.isArray(result?.conversations) ? result.conversations : []
    historyPage.value = result?.page ?? page
    historyPages.value = result?.pages ?? 1
    historyTotal.value = result?.total ?? chatHistory.value.length
  } catch (err) {
    historyError.value = `Chat history could not be loaded: ${err.message}`
  } finally {
    historyLoading.value = false
  }
}

async function changeHistoryPage(page) {
  if (
    busy.value
    || historyLoading.value
    || openingConversationId.value
    || page < 1
    || page > historyPages.value
  ) return
  await refreshChatHistory(page)
}

async function restoreConversation(savedId = localStorage.getItem(`disha-chat-${store.student.id}`)) {
  if (!savedId || busy.value || openingConversationId.value) return
  openingConversationId.value = savedId
  historyError.value = ''
  try {
    const conversation = await getChatConversation(savedId)
    conversationId.value = conversation.conversation_id
    localStorage.setItem(`disha-chat-${store.student.id}`, conversation.conversation_id)
    escalationStatus.value = conversation.escalation_status
    messages.splice(0, messages.length)
    for (const message of conversation.messages) {
      if (message.role === 'user') {
        messages.push({ role: 'user', text: message.content })
      } else if (message.role === 'assistant' && message.data) {
        messages.push({
          role: 'assistant',
          data: { ...message.data, execution: message.execution ?? null },
          showJson: false,
          requested: false,
        })
      }
    }
  } catch (err) {
    if (err.status === 404) {
      if (localStorage.getItem(`disha-chat-${store.student.id}`) === savedId) {
        localStorage.removeItem(`disha-chat-${store.student.id}`)
      }
      chatHistory.value = chatHistory.value.filter((item) => item.conversation_id !== savedId)
      historyError.value = 'That conversation has expired or is no longer available.'
    } else {
      historyError.value = `Saved conversation could not be loaded: ${err.message}`
    }
  } finally {
    openingConversationId.value = null
  }
}

async function requestSupport() {
  if (supportRequestBusy.value) return
  supportRequestBusy.value = true
  supportRequestMessage.value = ''
  supportRequestError.value = ''
  try {
    const result = await requestSupportContact()
    supportRequestMessage.value = result.already_requested
      ? 'A support request is already on file today. Staff can see it in Disha.'
      : 'Your request was sent to the support team in Disha.'
  } catch (err) {
    supportRequestError.value = err.message
  } finally {
    supportRequestBusy.value = false
  }
}

function onKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    send()
  }
}

onMounted(async () => {
  checkChatStatus()
  await Promise.all([refreshChatHistory(), restoreConversation()])
  if (route.query.q) send(String(route.query.q))
})
</script>

<template>
  <div class="page ask-page">
    <header class="page-head">
      <h1 class="ask-title"><AiMark :size="40" /> Ask Disha</h1>
      <p>Questions about your CGPA, terms, OPPEs, failed courses or sessions. Disha answers from your own record and the program rules, and tells you when a person should help instead.</p>
      <button v-if="messages.length" type="button" class="btn quiet new-chat" :disabled="busy" @click="newConversation">Start a new chat</button>
    </header>

    <div class="layout">
      <section class="chat" aria-label="Conversation">
        <div ref="thread" class="thread" aria-live="polite">
          <p v-if="escalationStatus" class="review-status" role="status">
            {{ escalationStatus === 'reviewed' ? 'A staff member reviewed this conversation.' : 'This conversation has been sent to staff for review.' }}
          </p>
          <div v-if="!messages.length" class="start">
            <p class="muted">Try one of these:</p>
            <div class="starters">
              <button v-for="s in starters" :key="s" type="button" @click="send(s)">{{ s }}</button>
            </div>
          </div>

          <template v-for="(m, i) in messages" :key="i">
            <div v-if="m.role === 'user'" class="msg user"><p>{{ m.text }}</p></div>

            <div v-else-if="m.error" class="msg bot error">
              <p><Icon name="alert" :size="18" /> {{ m.error }}</p>
            </div>

            <div v-else class="msg bot">
              <p class="answer">{{ m.data.answer }}</p>
              <p v-if="m.data.fallbackNotice" class="fallback-note" role="status">{{ m.data.fallbackNotice }}</p>
              <ul v-if="m.data.key_points.length" class="points">
                <li v-for="p in m.data.key_points" :key="p">{{ p }}</li>
              </ul>
              <div v-if="m.data.actions.length" class="actions">
                <RouterLink v-for="a in m.data.actions" :key="a.route" class="btn quiet" :to="a.route">{{ a.label }}</RouterLink>
              </div>

              <div v-if="m.data.escalate_to_human" class="human">
                <Icon name="person" :size="18" />
                <div>
                  <strong>A person can help with this</strong>
                  <p>Ask the support team to contact you about this question.</p>
                </div>
                <button type="button" class="btn" :disabled="supportRequestBusy" @click="requestSupport">
                  {{ supportRequestBusy ? 'Sending…' : 'Ask support to contact me' }}
                </button>
              </div>

              <div class="meta">
                <span class="chip" :class="{ ok: m.data.confidence === 'high', low: m.data.confidence === 'low', route: m.data.confidence === 'medium' }">{{ CONFIDENCE[m.data.confidence] }}</span>
                <span v-if="m.data.sources.length" class="muted src">From {{ m.data.sources.map(formatSource).join(', ') }}</span>
                <!-- View JSON toggle hidden for now.
                <button type="button" class="json-toggle" :aria-expanded="m.showJson" @click="m.showJson = !m.showJson">
                  <Icon name="code" :size="16" /> {{ m.showJson ? 'Hide JSON' : 'View JSON' }}
                </button>
                -->
              </div>
              <!-- Execution trace (debugging) hidden for now.
              <details v-if="m.data.execution" class="execution" open>
                <summary>How this live answer was produced</summary>
                <ol>
                  <li><strong>LangGraph classified:</strong> {{ m.data.execution.intent.replaceAll('_', ' ') }}</li>
                  <li v-if="m.data.execution.provider !== 'rules'"><strong>MCP retrieved:</strong> {{ m.data.execution.mcp_tools.map((tool) => MCP_TOOL_LABELS[tool] ?? tool).join(', ') }}</li>
                  <li v-if="m.data.execution.model === 'Disha scope guardrail'">Disha's scope guardrail handled this response; no MCP or language model was called.</li>
                  <li v-else-if="m.data.execution.model === 'Disha registration clarification'">Disha asked a deterministic clarification; no MCP or language model was called.</li>
                  <li v-else-if="m.data.execution.model === 'Disha validated fallback'">The model response failed validation twice; Disha returned a checked fallback instead.</li>
                  <li v-else><strong>{{ PROVIDER_LABELS[m.data.execution.provider] ?? m.data.execution.provider }}</strong> model <code>{{ m.data.execution.model }}</code> answered via <code>{{ m.data.execution.endpoint }}</code>.</li>
                  <li v-if="m.data.execution.provider !== 'rules' || m.data.execution.fallback"><strong>LangGraph validated</strong> the response before display.</li>
                  <li v-if="m.data.execution.retry_count">LangGraph retried generation once before returning this answer.</li>
                  <li v-if="m.data.execution.staff_review_notified">A staff member was notified and can review this recent conversation.</li>
                  <li v-if="m.data.execution.support?.high_risk_notified">Disha's risk engine has alerted the responsible staff team about your high-risk status.</li>
                  <li v-if="m.data.execution.support?.distress_detected && !m.data.execution.support?.distress_escalated">A support cue was detected; guidance was offered, but no automatic staff notification was triggered yet.</li>
                  <li v-if="m.data.execution.support?.distress_escalated">Repeated academic-stress signals triggered an in-app staff notification; your message text was not shared.</li>
                </ol>
              </details>
              -->
              <!-- <JsonViewer v-if="m.showJson" :data="m.data" /> -->

              <div v-if="m.data.follow_up_questions.length && i === messages.length - 1" class="follow">
                <button v-for="f in m.data.follow_up_questions" :key="f" type="button" @click="send(f)">{{ f }}</button>
              </div>
            </div>
          </template>

          <div v-if="busy" class="msg bot typing"><span></span><span></span><span></span><span class="sr-only">Disha is answering</span></div>
        </div>

        <form class="composer" @submit.prevent="send()">
          <label for="q" class="sr-only">Your question</label>
          <textarea id="q" v-model="draft" rows="1" placeholder="Ask about your degree" @keydown="onKey"></textarea>
          <button class="btn send" type="submit" :disabled="!draft.trim() || busy">
            <Icon name="send" :size="18" /><span class="sr-only">Send</span>
          </button>
        </form>
        <p class="note">Disha can be wrong. Check important dates on the official portal.</p>
        <section id="support-request" class="support-request" aria-labelledby="support-request-title">
          <div>
            <h2 id="support-request-title">Want a person to check in?</h2>
            <p>Send a request to the Disha support team. High academic risk and repeated stress signals may also create in-app staff alerts automatically.</p>
            <p class="muted small">Automated alerts do not include your chat text. Email delivery is not configured.</p>
            <p class="muted small">Chat history is saved for up to 30 days so you can resume it. If Disha flags a reply for staff review, the recent conversation may be visible to the assigned staff member or an administrator.</p>
            <p v-if="supportRequestMessage" class="request-status" role="status">{{ supportRequestMessage }}</p>
            <p v-if="supportRequestError" class="request-error" role="alert">{{ supportRequestError }}</p>
          </div>
          <button type="button" class="btn" :disabled="supportRequestBusy" @click="requestSupport">
            {{ supportRequestBusy ? 'Sending…' : 'Ask support to contact me' }}
          </button>
        </section>
      </section>

      <aside class="side">
        <section class="panel history-panel" aria-labelledby="history-title">
          <div class="history-heading">
            <h2 id="history-title">Chat history</h2>
            <button type="button" class="btn quiet" :disabled="busy || openingConversationId" @click="newConversation">
              New chat
            </button>
          </div>
          <p v-if="historyLoading && !chatHistory.length" class="muted small">Loading conversations…</p>
          <p v-else-if="historyError" class="history-error" role="alert">{{ historyError }}</p>
          <p v-else-if="!chatHistory.length" class="muted small">Your saved chats will appear here for up to 30 days.</p>
          <ul v-else class="history-list">
            <li v-for="item in chatHistory" :key="item.conversation_id">
              <button
                type="button"
                class="history-item"
                :class="{ active: item.conversation_id === conversationId }"
                :aria-current="item.conversation_id === conversationId ? 'page' : undefined"
                :aria-label="`Open chat: ${item.title}`"
                :disabled="busy || openingConversationId"
                @click="restoreConversation(item.conversation_id)"
              >
                <span class="history-title">{{ item.title }}</span>
                <span class="history-preview">{{ item.preview }}</span>
                <span class="history-meta">
                  {{ formatHistoryDate(item.updated_at) }}
                  <span v-if="item.escalated"> · Staff review</span>
                </span>
              </button>
            </li>
          </ul>
          <nav v-if="historyPages > 1" class="history-pagination" aria-label="Chat history pages">
            <button type="button" class="btn quiet" :disabled="historyPage <= 1 || historyLoading" @click="changeHistoryPage(historyPage - 1)">
              Previous
            </button>
            <span class="muted small">Page {{ historyPage }} of {{ historyPages }} · {{ historyTotal }} chats</span>
            <button type="button" class="btn quiet" :disabled="historyPage >= historyPages || historyLoading" @click="changeHistoryPage(historyPage + 1)">
              Next
            </button>
          </nav>
        </section>

        <section class="panel">
          <h2>What Disha knows about you</h2>
          <ul class="known">
            <li><span class="muted">Level and term</span>{{ context.student.level }}, {{ context.student.current_term }}</li>
            <li><span class="muted">CGPA</span>{{ context.student.cgpa?.toFixed(2) ?? "None yet" }}</li>
            <li><span class="muted">Risk level</span>{{ context.student.risk_level }}</li>
            <li><span class="muted">This term</span>{{ context.student.this_term.map((c) => c.course).join(', ') }}</li>
            <li><span class="muted">OPPEs</span>{{ context.student.oppe.length }} this term</li>
            <li><span class="muted">Next milestone</span>{{ context.student.next_milestone }}</li>
          </ul>
          <button type="button" class="json-toggle" :aria-expanded="showContext" @click="showContext = !showContext">
            <Icon name="code" :size="16" /> {{ showContext ? 'Hide' : 'View' }} the context sent with each question
          </button>
          <JsonViewer v-if="showContext" :data="context" class="ctx" />
        </section>

        <section class="panel">
          <h2>How a live answer works</h2>
          <ol class="pipeline">
            <li><strong>LangGraph</strong> classifies your question and runs the steps in order.</li>
            <li><strong>MCP</strong> fetches only the Disha data allowed for your account.</li>
            <li><strong>OpenRouter or Gemini</strong> (or a local Ollama model) writes an answer from that data.</li>
            <li><strong>LangGraph</strong> checks the response before the page displays it.</li>
          </ol>
          <p class="muted small">Disha declines quiz, exam, homework, and unrelated arithmetic solutions, while still answering Disha-related grade and CGPA calculations.</p>
          <p class="muted small">{{ chatState.live ? 'Live mode is on: replies come from the language model, checked by LangGraph.' : 'Built-in mode is active: no model, LangGraph, or MCP request is used for replies.' }}</p>
          <h3>Structured responses</h3>
          <p class="muted small">Each live reply follows this checked JSON shape:</p>
          <ul class="fields">
            <li v-for="(v, k) in RESPONSE_SCHEMA.properties" :key="k"><code>{{ k }}</code></li>
          </ul>
          <p class="muted small">MCP tools are read-only; they do not change academic records.</p>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.layout {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

.chat {
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-l);
  padding: 20px;
  min-height: 520px;
}

.thread {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 12px;
}

.start .muted {
  margin-bottom: 10px;
}

.starters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.starters button,
.follow button {
  border: 1px solid var(--line-2);
  background: var(--surface);
  border-radius: 999px;
  padding: 7px 14px;
  cursor: pointer;
  color: var(--ink-2);
}

.starters button:hover,
.follow button:hover {
  border-color: var(--route);
  color: var(--route-ink);
}

.msg {
  max-width: 88%;
  min-width: 0;
}

.msg.user {
  align-self: flex-end;
  background: var(--route);
  color: #fff;
  padding: 10px 16px;
  border-radius: 18px 18px 4px 18px;
}

.ask-title {
  display: flex;
  align-items: center;
  gap: 12px;
}

.msg.bot {
  align-self: flex-start;
  background: var(--paper);
  padding: 14px 18px;
  border-radius: 18px 18px 18px 4px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.msg.error p {
  display: flex;
  gap: 8px;
  color: var(--high);
}

.answer {
  font-size: 1.0625rem;
}

.fallback-note {
  border-left: 3px solid var(--route);
  padding-left: 10px;
  color: var(--ink-2);
  font-size: 0.875rem;
}

.points {
  margin: 0;
  padding-left: 20px;
  color: var(--ink-2);
}

.points li + li {
  margin-top: 4px;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.actions .btn {
  background: var(--surface);
}

.human {
  display: grid;
  grid-template-columns: auto 1fr auto;
  gap: 10px;
  align-items: center;
  background: var(--surface);
  border-radius: var(--r-m);
  padding: 12px 14px;
}

.human svg {
  color: var(--route);
}

.human p {
  font-size: 0.9375rem;
  color: var(--ink-2);
}

.support-request {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  margin-top: 16px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--r-m);
  background: var(--paper);
}

.support-request h2 {
  margin: 0 0 4px;
  font-size: 1rem;
}

.support-request p {
  margin: 4px 0 0;
  color: var(--ink-2);
}

.request-status {
  color: var(--route-ink) !important;
  font-weight: 600;
}

.request-error {
  color: var(--high) !important;
  font-weight: 600;
}

.meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  font-size: 0.875rem;
}

.execution {
  border: 1px solid var(--line);
  border-radius: var(--r-m);
  background: var(--surface);
  padding: 10px 12px;
  font-size: 0.875rem;
}

.execution summary {
  color: var(--route-ink);
  font-weight: 600;
  cursor: pointer;
}

.execution ol,
.pipeline {
  margin: 8px 0 0;
  padding-left: 20px;
  color: var(--ink-2);
}

.execution li + li,
.pipeline li + li {
  margin-top: 5px;
}

.execution code {
  word-break: break-word;
}

.pipeline {
  margin-bottom: 10px;
}

.src {
  flex: 1;
  min-width: 12ch;
}

.json-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 0;
  background: none;
  color: var(--route-ink);
  font-weight: 500;
  font-size: 0.875rem;
  cursor: pointer;
  padding: 2px 0;
}

.json-toggle:hover {
  text-decoration: underline;
}

.follow {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
}

.typing {
  flex-direction: row !important;
  gap: 5px !important;
  padding: 14px 18px;
}

.typing span:not(.sr-only) {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--muted);
  animation: blink 1.2s infinite ease-in-out;
}

.typing span:nth-child(2) {
  animation-delay: 0.15s;
}

.typing span:nth-child(3) {
  animation-delay: 0.3s;
}

@keyframes blink {
  0%, 80%, 100% { opacity: 0.25; }
  40% { opacity: 1; }
}

.composer {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  border: 1px solid var(--line-2);
  border-radius: var(--r-m);
  padding: 8px 8px 8px 14px;
  background: var(--surface);
}

.composer:focus-within {
  border-color: var(--route);
  box-shadow: 0 0 0 3px var(--route-soft);
}

.composer textarea {
  flex: 1;
  border: 0;
  resize: none;
  outline: none;
  padding: 6px 0;
  min-height: 24px;
  max-height: 140px;
  background: transparent;
}

.send {
  padding: 9px 12px;
}

.side {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.history-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
}

.history-heading h2 {
  margin: 0;
}

.history-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 320px;
  overflow: auto;
  margin: 12px 0 0;
  padding: 0;
}

.history-item {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 4px;
  text-align: left;
  color: var(--ink);
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-m);
  padding: 10px 12px;
  cursor: pointer;
}

.history-item:hover,
.history-item.active {
  border-color: var(--route);
  background: var(--route-soft);
}

.history-item:disabled {
  cursor: wait;
  opacity: 0.7;
}

.history-title,
.history-preview {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-title {
  font-weight: 600;
}

.history-preview,
.history-meta {
  color: var(--ink-2);
  font-size: 0.8125rem;
}

.history-meta {
  align-self: flex-end;
}

.history-error {
  margin-top: 10px;
  color: var(--high);
  font-size: 0.875rem;
}

.history-pagination {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}

.history-pagination .small {
  margin: 0;
  text-align: center;
}

.known {
  list-style: none;
  margin: 12px 0 12px;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.known li {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
}

.known .muted {
  font-size: 0.8125rem;
}

.ctx {
  margin-top: 10px;
  max-height: 320px;
  overflow: auto;
}

.small {
  font-size: 0.9375rem;
  margin-top: 6px;
}

.fields {
  list-style: none;
  margin: 10px 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.fields code {
  font: 13px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  background: var(--paper);
  border-radius: 6px;
  padding: 2px 8px;
}

@media (max-width: 1000px) {
  .layout {
    grid-template-columns: 1fr;
  }
  .msg {
    max-width: 100%;
  }
  .human {
    grid-template-columns: auto 1fr;
  }
  .human .btn {
    grid-column: 1 / -1;
    justify-self: start;
  }
  .support-request {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
