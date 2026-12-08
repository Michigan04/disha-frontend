<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useStaffStore } from '../../stores/staff'
import { CATEGORIES, SAMPLE_FILES } from '../../utils/csv'
import { formatDate, formatTime, relativeDay } from '../../utils/dates'
import { api } from '../../services/api'
import Icon from '../../components/Icon.vue'

// Data uploads (US-09) and system status (US-15). The server checks every row
// (POST /api/imports/validate); nothing counts until the administrator confirms
// (POST /api/imports/:id/commit), which also recalculates risk.
const staff = useStaffStore()
const cat = ref('scores')
const fileName = ref('')
const result = ref(null)
const error = ref('')
const over = ref(false)
const done = ref(null)
const busy = ref(false)
const input = ref(null)
const academicFile = ref(null)
const academicFileInput = ref(null)
const academicObjectUrl = ref('')
const academicPreview = ref(null)
const academicError = ref('')
const academicBusy = ref(false)
const academicTitle = ref('')
const academicType = ref('handbook')
const academicTerm = ref('General')
const academicReplacement = ref(null)
const academicForm = ref(null)
const academicDocuments = ref([])
const academicDocumentPage = ref(1)
const academicLoading = ref(false)
const academicListError = ref('')
const academicActionId = ref('')
const ACADEMIC_DOCUMENTS_PER_PAGE = 2
const academicDocumentPageCount = computed(() =>
  Math.max(1, Math.ceil(academicDocuments.value.length / ACADEMIC_DOCUMENTS_PER_PAGE)),
)
const currentAcademicDocumentPage = computed(() =>
  Math.min(academicDocumentPage.value, academicDocumentPageCount.value),
)
const visibleAcademicDocuments = computed(() => {
  const start = (currentAcademicDocumentPage.value - 1) * ACADEMIC_DOCUMENTS_PER_PAGE
  return academicDocuments.value.slice(start, start + ACADEMIC_DOCUMENTS_PER_PAGE)
})

watch(academicDocumentPageCount, (count) => {
  academicDocumentPage.value = Math.min(academicDocumentPage.value, count)
})

const ACADEMIC_TYPES = [
  { value: 'handbook', label: 'Handbook' },
  { value: 'grading_policy', label: 'Grading Policy' },
  { value: 'academic_guidelines', label: 'Academic Guidelines' },
  { value: 'other', label: 'Other' },
]

watch(academicType, (type) => {
  if (type === 'handbook') academicTerm.value = 'General'
  else if (type === 'grading_policy' && academicTerm.value === 'General') academicTerm.value = ''
})

function revokeAcademicObjectUrl() {
  if (academicObjectUrl.value) URL.revokeObjectURL(academicObjectUrl.value)
  academicObjectUrl.value = ''
}

function chooseAcademicFile(file) {
  academicError.value = ''
  academicPreview.value = null
  revokeAcademicObjectUrl()
  academicFile.value = null
  if (!file) return
  if (!/\.pdf$/i.test(file.name)) {
    academicError.value = 'Choose a PDF file.'
    return
  }
  if (file.size > 25 * 1024 * 1024) {
    academicError.value = 'That PDF is over 25 MB.'
    return
  }
  academicFile.value = file
  academicObjectUrl.value = URL.createObjectURL(file)
}

async function previewAcademicDocument() {
  if (!academicFile.value || academicBusy.value) return
  academicBusy.value = true
  academicError.value = ''
  try {
    academicPreview.value = await api.upload('/admin/academic-documents/preview', {
      title: academicTitle.value,
      document_type: academicType.value,
      academic_term: academicTerm.value,
      file: academicFile.value,
      ...(academicReplacement.value ? { replace_document_id: academicReplacement.value.id } : {}),
    })
  } catch (err) {
    academicError.value = err.message
  } finally {
    academicBusy.value = false
  }
}

async function loadAcademicDocuments() {
  academicLoading.value = true
  academicListError.value = ''
  try {
    academicDocuments.value = await api.get('/admin/academic-documents')
  } catch (err) {
    academicListError.value = err.message
  } finally {
    academicLoading.value = false
  }
}

function setAcademicDocumentPage(nextPage) {
  academicDocumentPage.value = Math.max(
    1,
    Math.min(nextPage, academicDocumentPageCount.value),
  )
}

async function indexAcademicDocument() {
  if (!academicFile.value || !academicPreview.value || academicBusy.value) return
  const replacementDocumentId = academicPreview.value.replacementDocumentId
  const selectedReplacementId = academicReplacement.value?.id || null
  if (replacementDocumentId !== selectedReplacementId) {
    academicError.value = 'The selected document changed after preview. Preview the PDF again before indexing.'
    return
  }
  academicBusy.value = true
  academicError.value = ''
  try {
    await api.upload('/admin/academic-documents/index', {
      title: academicTitle.value,
      document_type: academicType.value,
      academic_term: academicTerm.value,
      expected_sha256: academicPreview.value.sha256,
      file: academicFile.value,
      ...(replacementDocumentId ? { replace_document_id: replacementDocumentId } : {}),
    })
    academicDocumentPage.value = 1
    resetAcademicUpload()
    await loadAcademicDocuments()
  } catch (err) {
    academicError.value = err.message
    await loadAcademicDocuments()
  } finally {
    academicBusy.value = false
  }
}

function resetAcademicUpload() {
  academicPreview.value = null
  academicFile.value = null
  academicTitle.value = ''
  academicType.value = 'handbook'
  academicTerm.value = 'General'
  academicReplacement.value = null
  revokeAcademicObjectUrl()
  if (academicFileInput.value) academicFileInput.value.value = ''
}

function startAcademicVersion(document) {
  if (academicBusy.value) return
  resetAcademicUpload()
  academicReplacement.value = document
  academicTitle.value = document.title
  academicType.value = document.documentType
  academicTerm.value = document.academicTerm
  academicForm.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function updateAcademicDocument(document, changes) {
  if (academicActionId.value) return
  academicActionId.value = document.id
  academicListError.value = ''
  try {
    const updated = await api.patch(`/admin/academic-documents/${document.id}`, changes)
    if (changes.active === true) await loadAcademicDocuments()
    else academicDocuments.value = academicDocuments.value.map((item) => item.id === updated.id ? updated : item)
  } catch (err) {
    academicListError.value = err.message
  } finally {
    academicActionId.value = ''
  }
}

async function archiveAcademicDocument(document) {
  if (!window.confirm(`Archive "${document.title}"? It will no longer be active.`)) return
  await updateAcademicDocument(document, { archived: true })
}

async function readFile(file) {
  if (!file) return
  error.value = ''
  done.value = null
  if (!/\.csv$/i.test(file.name)) return (error.value = 'Choose a .csv file.')
  if (file.size > 5 * 1024 * 1024) return (error.value = 'That file is over 5 MB. Split it into smaller files.')
  await check(file)
}

async function check(file) {
  fileName.value = file.name
  result.value = null
  busy.value = true
  try {
    result.value = await api.upload('/imports/validate', { category: cat.value, file })
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

function useSample() {
  cat.value = 'scores'
  done.value = null
  error.value = ''
  check(new File([SAMPLE_FILES.scores], 'sample_week8_scores.csv', { type: 'text/csv' }))
}

function onDrop(e) {
  over.value = false
  readFile(e.dataTransfer.files[0])
}

async function download() {
  error.value = ''
  try {
    const text = await api.text(`/imports/template/${cat.value}`)
    const url = URL.createObjectURL(new Blob([text], { type: 'text/csv' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `disha_template_${cat.value}.csv`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (err) {
    error.value = err.message || 'The template could not be downloaded in this browser.'
  }
}

async function confirm() {
  if (!result.value?.importId || busy.value) return
  busy.value = true
  const id = result.value.importId
  const imported = await staff.confirmImport(id)
  busy.value = false
  if (!imported) return (error.value = staff.error || 'The upload could not be applied.')
  done.value = imported
  result.value = null
  if (input.value) input.value.value = ''
}

function cancel() {
  result.value = null
  fileName.value = ''
  if (input.value) input.value.value = ''
}

// Freshness, sample messages and the model come from GET /api/staff/bootstrap.
const JOB = { succeeded: { label: 'Succeeded', cls: 'ok' }, failed: { label: 'Failed', cls: 'high' }, pending: { label: 'Scheduled', cls: 'route' }, running: { label: 'Running', cls: 'low' } }

// "81%" from 0.81
const accuracyPct = computed(() => (staff.model?.accuracy != null ? Math.round(staff.model.accuracy * 100) : null))

onMounted(loadAcademicDocuments)
onBeforeUnmount(revokeAcademicObjectUrl)
</script>

<template>
  <div class="page wide">
    <header class="page-head">
      <h1>Data and system</h1>
      <p>Upload term data as CSV, check it before it counts, and see that imports, alerts and the AI parts are working.</p>
    </header>

    <section class="panel up" aria-labelledby="up-h">
      <div class="panel-head">
        <h2 id="up-h">Upload a file</h2>
        <button type="button" class="link" @click="download"><Icon name="download" :size="16" /> Download the template</button>
      </div>

      <div class="cats" role="radiogroup" aria-label="What the file contains">
        <label v-for="(c, key) in CATEGORIES" :key="key" :class="{ on: cat === key }">
          <input v-model="cat" type="radio" name="cat" :value="key" @change="cancel" />
          <strong>{{ c.label }}</strong>
          <code>{{ c.columns.join(', ') }}</code>
        </label>
      </div>

      <div
        v-if="!result"
        class="drop"
        :class="{ over }"
        @dragover.prevent="over = true"
        @dragleave="over = false"
        @drop.prevent="onDrop"
      >
        <span class="d-ic"><Icon name="upload" :size="26" /></span>
        <p><strong>Drop a CSV file here</strong> or</p>
        <div class="d-btns">
          <label class="btn">
            Choose file
            <input ref="input" type="file" accept=".csv,text/csv" class="sr-only" @change="readFile($event.target.files[0])" />
          </label>
          <button type="button" class="btn quiet" @click="useSample"><Icon name="file" :size="18" /> Try a sample file</button>
        </div>
        <p class="muted small">{{ busy ? 'Checking every row…' : 'The server checks every row. Nothing counts until you confirm.' }}</p>
      </div>
      <p v-if="error" class="err" role="alert"><Icon name="alert" :size="18" /> {{ error }}</p>

      <div v-if="result" class="check" aria-live="polite">
        <div class="c-head">
          <span class="f"><Icon name="file" :size="18" /> {{ fileName }}</span>
          <span class="muted">{{ result.category }} · {{ result.terms.join(', ') || 'no term found' }}</span>
        </div>
        <div class="tiles">
          <div class="t"><span class="v num">{{ result.total }}</span><span>rows in the file</span></div>
          <div class="t ok"><span class="v num">{{ result.accepted.length }}</span><span>will be imported</span></div>
          <div class="t" :class="{ bad: result.rejected.length }"><span class="v num">{{ result.rejected.length }}</span><span>rejected</span></div>
        </div>
        <div class="ratio" role="img" :aria-label="`${result.accepted.length} accepted, ${result.rejected.length} rejected`">
          <span class="a" :style="{ flex: result.accepted.length }"></span>
          <span class="r" :style="{ flex: result.rejected.length }"></span>
        </div>
        <div v-if="result.rejected.length" class="rej">
          <h3>Rejected rows</h3>
          <ul>
            <li v-for="x in result.rejected" :key="x.line">
              <span class="ln num">Row {{ x.line }}</span>
              <span class="why">{{ x.reason }}</span>
              <code>{{ x.raw }}</code>
            </li>
          </ul>
        </div>
        <div class="c-actions">
          <button class="btn" type="button" :disabled="!result.accepted.length || busy" @click="confirm"><Icon name="check" :size="18" /> {{ busy ? 'Importing…' : `Import ${result.accepted.length} rows and recalculate risk` }}</button>
          <button class="btn quiet" type="button" @click="cancel">Cancel</button>
        </div>
      </div>

      <p v-if="done" class="toast" role="status"><Icon name="check" :size="18" /> Imported {{ done.accepted }} rows from {{ done.file }}. Risk has been recalculated; see System status below.</p>
    </section>

    <section class="panel knowledge" aria-labelledby="knowledge-h">
      <div class="panel-head">
        <div>
          <h2 id="knowledge-h">Academic Knowledge</h2>
          <p class="muted knowledge-intro">Upload and review academic PDFs before indexing. Original PDFs are not retained; only extracted text and embeddings are stored.</p>
        </div>
      </div>

      <p v-if="academicReplacement" class="muted" role="status">
        Uploading a new version of {{ academicReplacement.title }} (currently Version {{ academicReplacement.version }}).
      </p>
      <form ref="academicForm" class="knowledge-form" @submit.prevent="previewAcademicDocument">
        <label>
          <span>Document title</span>
          <input v-model="academicTitle" type="text" maxlength="255" required :disabled="academicBusy || Boolean(academicPreview) || Boolean(academicReplacement)" placeholder="e.g. Student Handbook" />
        </label>
        <label>
          <span>Document type</span>
          <select v-model="academicType" :disabled="academicBusy || Boolean(academicPreview) || Boolean(academicReplacement)">
            <option v-for="type in ACADEMIC_TYPES" :key="type.value" :value="type.value">{{ type.label }}</option>
          </select>
        </label>
        <label>
          <span>Academic term</span>
          <input
            v-model="academicTerm"
            type="text"
            maxlength="128"
            required
            :readonly="academicType === 'handbook'"
            :disabled="academicBusy || Boolean(academicPreview) || Boolean(academicReplacement)"
            :placeholder="academicType === 'grading_policy' ? 'e.g. September 2026' : 'General or a specific term'"
          />
          <small v-if="academicType === 'handbook'" class="muted">General scope; the approved handbook applies across terms.</small>
          <small v-else-if="academicType === 'grading_policy'" class="muted">Term-specific; activating a new grading document archives the previous active one.</small>
        </label>
        <label class="knowledge-file">
          <span>PDF document</span>
          <input
            ref="academicFileInput"
            type="file"
            accept=".pdf,application/pdf"
            required
            :disabled="academicBusy || Boolean(academicPreview)"
            @change="chooseAcademicFile($event.target.files[0])"
          />
        </label>
        <div class="knowledge-actions">
          <button class="btn" type="submit" :disabled="!academicFile || academicBusy">
            {{ academicBusy ? 'Preparing preview…' : 'Upload and preview' }}
          </button>
          <button v-if="academicFile || academicPreview" class="btn quiet" type="button" :disabled="academicBusy" @click="resetAcademicUpload">
            Cancel
          </button>
        </div>
      </form>

      <p v-if="academicError" class="err" role="alert"><Icon name="alert" :size="18" /> {{ academicError }}</p>

      <div v-if="academicPreview" class="knowledge-preview">
        <h3>Review before indexing</h3>
        <p class="muted">{{ academicPreview.filename }} · {{ academicPreview.pageCount }} pages</p>
        <p v-if="academicPreview.retryingFailedDocument" class="muted">This PDF previously failed to index. Confirming will retry its existing document record.</p>
        <iframe v-if="academicObjectUrl" class="pdf-preview" :src="academicObjectUrl" title="Selected PDF preview"></iframe>
        <details>
          <summary>Extracted text preview</summary>
          <pre>{{ academicPreview.previewText }}<template v-if="academicPreview.truncated">…\n[Preview shortened]</template></pre>
        </details>
        <button class="btn" type="button" :disabled="academicBusy" @click="indexAcademicDocument">
          {{ academicBusy ? 'Indexing document…' : 'Confirm and index' }}
        </button>
      </div>

      <div class="knowledge-list">
        <div class="knowledge-list-head">
          <h3>Uploaded documents</h3>
          <button class="link" type="button" :disabled="academicLoading" @click="loadAcademicDocuments">
            {{ academicLoading ? 'Refreshing…' : 'Refresh' }}
          </button>
        </div>
        <p v-if="academicListError" class="err" role="alert">{{ academicListError }}</p>
        <p v-else-if="academicLoading && !academicDocuments.length" class="muted">Loading academic documents…</p>
        <p v-else-if="!academicDocuments.length" class="muted">No academic documents have been uploaded.</p>
        <ul v-else class="knowledge-documents">
          <li v-for="document in visibleAcademicDocuments" :key="document.id">
            <div class="knowledge-document">
              <div class="knowledge-document-title">
                <strong>{{ document.title }}</strong>
                <span class="muted">{{ ACADEMIC_TYPES.find((type) => type.value === document.documentType)?.label || document.documentType }} · {{ document.academicTerm }} · Version {{ document.version }}</span>
              </div>
              <div class="knowledge-document-state">
                <span class="chip" :class="document.status === 'ready' ? 'ok' : 'high'">
                  {{ document.status === 'ready' ? 'Indexed' : document.status === 'failed' ? 'Failed' : document.status }}
                </span>
                <span v-if="document.active" class="chip ok">Active</span>
                <span v-else-if="document.archived" class="chip low">Archived</span>
                <span v-else class="chip">Inactive</span>
                <span v-if="document.status === 'ready'" class="muted small">{{ document.pageCount }} pages · {{ document.chunkCount }} chunks</span>
              </div>
              <p v-if="document.errorMessage" class="doc-error" role="alert">{{ document.errorMessage }}</p>
              <div class="knowledge-document-actions">
                <button
                  class="btn quiet"
                  type="button"
                  :disabled="academicBusy || academicActionId === document.id"
                  @click="startAcademicVersion(document)"
                >
                  Upload New Version
                </button>
                <button
                  v-if="document.status === 'ready' && !document.archived"
                  class="btn quiet"
                  type="button"
                  :disabled="academicActionId === document.id"
                  @click="updateAcademicDocument(document, { active: !document.active })"
                >
                  {{ document.active ? 'Deactivate' : 'Activate' }}
                </button>
                <button
                  v-if="document.archived"
                  class="btn quiet"
                  type="button"
                  :disabled="academicActionId === document.id"
                  @click="updateAcademicDocument(document, { archived: false })"
                >
                  Restore
                </button>
                <button
                  v-else
                  class="btn quiet"
                  type="button"
                  :disabled="academicActionId === document.id"
                  @click="archiveAcademicDocument(document)"
                >
                  Archive
                </button>
              </div>
            </div>
          </li>
        </ul>
        <nav
          v-if="academicDocumentPageCount > 1"
          class="knowledge-pagination"
          aria-label="Uploaded documents pagination"
        >
          <span>
            Showing
            {{ (currentAcademicDocumentPage - 1) * ACADEMIC_DOCUMENTS_PER_PAGE + 1 }}–{{ Math.min(currentAcademicDocumentPage * ACADEMIC_DOCUMENTS_PER_PAGE, academicDocuments.length) }}
            of {{ academicDocuments.length }}
          </span>
          <div>
            <button
              type="button"
              :disabled="currentAcademicDocumentPage <= 1"
              @click="setAcademicDocumentPage(currentAcademicDocumentPage - 1)"
            >
              Previous
            </button>
            <span>Page {{ currentAcademicDocumentPage }} of {{ academicDocumentPageCount }}</span>
            <button
              type="button"
              :disabled="currentAcademicDocumentPage >= academicDocumentPageCount"
              @click="setAcademicDocumentPage(currentAcademicDocumentPage + 1)"
            >
              Next
            </button>
          </div>
        </nav>
      </div>
    </section>

    <div class="grid">
      <section class="panel" aria-labelledby="hist-h">
        <div class="panel-head"><h2 id="hist-h">Import history</h2></div>
        <ul class="imports">
          <li v-for="i in staff.imports" :key="i.id">
            <span class="i-ic"><Icon name="file" :size="18" /></span>
            <span class="i-main">
              <strong>{{ i.category }}, {{ i.term }}</strong>
              <span class="muted">{{ i.file }} · {{ formatDate(i.at) }}, {{ formatTime(i.at) }} · {{ i.by }}</span>
            </span>
            <span class="i-n num"><b>{{ i.accepted.toLocaleString('en-IN') }}</b> in<template v-if="i.rejected">, <em>{{ i.rejected }} rejected</em></template></span>
          </li>
        </ul>
      </section>

      <section class="panel" aria-labelledby="fresh-h">
        <div class="panel-head"><h2 id="fresh-h">Data freshness</h2></div>
        <ul class="fresh">
          <li v-for="d in staff.freshness" :key="d.label" :class="{ stale: !d.ok }">
            <span class="dot"></span>
            <span class="fm"><strong>{{ d.label }}</strong><span class="muted">{{ d.note }}</span></span>
            <span class="chip" :class="d.ok ? 'ok' : 'low'">{{ d.last }}</span>
          </li>
        </ul>
      </section>

      <section class="panel" aria-labelledby="sys-h">
        <div class="panel-head"><h2 id="sys-h">System status</h2></div>
        <ul class="jobs">
          <li v-for="j in staff.jobs.slice(0, 6)" :key="j.id">
            <span class="chip" :class="JOB[j.status].cls">{{ JOB[j.status].label }}</span>
            <span class="jm"><strong>{{ j.name }}</strong><span class="muted">{{ j.detail }}</span></span>
            <span class="muted when">{{ relativeDay(j.at) }}, {{ formatTime(j.at) }}</span>
          </li>
        </ul>
      </section>

      <section class="panel" aria-labelledby="ai-h">
        <div class="panel-head"><h2 id="ai-h">AI components</h2></div>
        <div class="model">
          <div>
            <strong>{{ staff.model?.name || 'Score prediction model' }}</strong>
            <span class="muted">Version {{ staff.model?.version || 'unknown' }} · recorded with every risk assessment</span>
          </div>
          <div v-if="accuracyPct != null" class="acc" role="img" :aria-label="`${accuracyPct} percent accurate in ${staff.model.measuredOn}`">
            <svg viewBox="0 0 36 36" width="56" height="56"><circle cx="18" cy="18" r="15" fill="none" stroke="var(--line)" stroke-width="5" /><circle cx="18" cy="18" r="15" fill="none" stroke="var(--ok)" stroke-width="5" stroke-dasharray="94.2" :stroke-dashoffset="94.2 * (1 - staff.model.accuracy)" transform="rotate(-90 18 18)" stroke-linecap="round" /></svg>
            <span><b class="num">{{ accuracyPct }}%</b> right about pass or fail in {{ staff.model.measuredOn }}</span>
          </div>
        </div>
        <div class="llm">
          <div>
            <strong>Language model for student messages</strong>
            <span class="muted">{{ staff.llmEnabled ? 'On: students get plain-language guidance written by the model.' : 'Off: students see the rule-based reasons only.' }}</span>
          </div>
          <button type="button" role="switch" class="switch" :aria-checked="staff.llmEnabled" @click="staff.setLLM(!staff.llmEnabled)">
            <span class="sr-only">Language model for student messages</span>
          </button>
        </div>
        <h3>Review a sample of messages</h3>
        <ul class="samples">
          <li v-for="m in staff.aiSamples" :key="m.id" :class="{ flagged: m.flagged }">
            <span class="muted to">To: {{ m.to }}</span>
            <p>{{ m.text }}</p>
            <button type="button" class="flag" :aria-pressed="m.flagged" @click="staff.flagSample(m.id, !m.flagged)">
              <Icon name="flag" :size="15" /> {{ m.flagged ? 'Flagged for review' : 'Flag as wrong' }}
            </button>
          </li>
        </ul>
      </section>
    </div>
  </div>
</template>

<style scoped>
.wide {
  max-width: 1240px;
}

.link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 0;
  background: none;
  color: var(--route-ink);
  font-weight: 500;
  cursor: pointer;
}

.small {
  font-size: 0.875rem;
}

.knowledge {
  margin-top: 20px;
}

.knowledge-intro {
  margin-top: 4px;
}

.knowledge-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin-top: 16px;
}

.knowledge-form label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  font-weight: 600;
}

.knowledge-form input,
.knowledge-form select {
  width: 100%;
  min-height: 42px;
  padding: 8px 10px;
  border: 1px solid var(--line-2);
  border-radius: 9px;
  background: var(--surface);
}

.knowledge-form .knowledge-file input {
  padding: 5px;
  font-weight: 400;
}

.knowledge-actions {
  display: flex;
  align-items: end;
  gap: 8px;
}

.knowledge-preview {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}

.pdf-preview {
  width: 100%;
  height: 360px;
  border: 1px solid var(--line-2);
  border-radius: 10px;
}

.knowledge-preview details {
  width: 100%;
}

.knowledge-preview summary {
  cursor: pointer;
  font-weight: 600;
}

.knowledge-preview pre {
  max-height: 220px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding: 12px;
  border-radius: 10px;
  background: var(--paper);
  font-size: 0.8125rem;
}

.knowledge-list {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}

.knowledge-list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.knowledge-list-head h3 {
  margin: 0;
}

.knowledge-documents {
  list-style: none;
  padding: 0;
  margin: 0;
}

.knowledge-documents > li {
  padding: 14px 0;
  border-top: 1px solid var(--line);
}

.knowledge-pagination {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
  color: var(--muted);
  font-size: 0.8125rem;
}

.knowledge-pagination > div {
  display: flex;
  align-items: center;
  gap: 8px;
}

.knowledge-pagination button {
  border: 1px solid var(--line-2);
  border-radius: 8px;
  background: var(--surface);
  color: var(--ink-2);
  padding: 6px 10px;
  cursor: pointer;
}

.knowledge-pagination button:disabled {
  opacity: 0.5;
  cursor: default;
}

.knowledge-document {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px 16px;
  align-items: center;
}

.knowledge-document-title,
.knowledge-document-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
}

.knowledge-document-title {
  flex-direction: column;
  align-items: flex-start;
}

.knowledge-document-state {
  justify-content: flex-end;
}

.knowledge-document-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.knowledge-document-actions .btn {
  padding: 6px 10px;
  font-size: 0.875rem;
}

.doc-error {
  grid-column: 1 / -1;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--high-soft);
  color: var(--high);
  overflow-wrap: anywhere;
}

.cats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}

.cats label {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid var(--line-2);
  cursor: pointer;
  min-width: 0;
}

.cats label.on {
  border-color: var(--route);
  background: var(--route-soft);
}

.cats label:focus-within {
  outline: 2px solid var(--route);
  outline-offset: 2px;
}

.cats input {
  position: absolute;
  opacity: 0;
}

.cats strong {
  font-weight: 600;
}

.cats code,
.rej code {
  font-family: ui-monospace, Menlo, monospace;
  font-size: 0.75rem;
  color: var(--muted);
  overflow-wrap: anywhere;
}

.drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 30px 20px;
  border: 2px dashed var(--line-2);
  border-radius: var(--r-m);
  text-align: center;
  background: var(--paper);
  transition: border-color 0.15s, background 0.15s;
}

.drop.over {
  border-color: var(--route);
  background: var(--route-soft);
}

.d-ic {
  width: 52px;
  height: 52px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--surface);
  color: var(--route);
}

.d-btns {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.d-btns label.btn {
  cursor: pointer;
}

.d-btns label.btn:focus-within {
  outline: 2px solid var(--route);
  outline-offset: 2px;
}

.err {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--high-soft);
  color: var(--high);
}

.check {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.c-head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  align-items: center;
}

.f {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}

.tiles {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.t {
  display: flex;
  flex-direction: column;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--paper);
  line-height: 1.3;
}

.t .v {
  font-size: 1.75rem;
  font-weight: 600;
}

.t.ok .v { color: var(--ok); }
.t.bad .v { color: var(--high); }

.ratio {
  display: flex;
  gap: 3px;
  height: 10px;
  border-radius: 999px;
  overflow: hidden;
}

.ratio .a { background: var(--ok); }
.ratio .r { background: var(--high); }

.rej h3 {
  font-size: 1rem;
  margin-bottom: 8px;
}

.rej ul {
  list-style: none;
  margin: 0;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
}

.rej li {
  display: grid;
  grid-template-columns: 70px minmax(0, 1.3fr) minmax(0, 1fr);
  gap: 12px;
  align-items: center;
  padding: 8px 12px;
  font-size: 0.9375rem;
}

.rej li + li {
  border-top: 1px solid var(--line);
}

.ln {
  font-weight: 600;
  color: var(--high);
}

.c-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.toast {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 14px;
  padding: 10px 14px;
  border-radius: var(--r-m);
  background: var(--ok-soft);
  color: var(--ok);
  font-weight: 500;
}

.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
  margin-top: 20px;
  align-items: start;
}

.imports,
.fresh,
.jobs,
.samples {
  list-style: none;
  margin: 0;
  padding: 0;
}

.imports li,
.jobs li {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 10px 0;
}

.imports li + li,
.jobs li + li,
.fresh li + li {
  border-top: 1px solid var(--line);
}

.i-ic {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  display: grid;
  place-items: center;
  background: var(--route-soft);
  color: var(--route-ink);
}

.i-main,
.jm,
.fm {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
  min-width: 0;
}

.i-main strong,
.jm strong,
.fm strong {
  font-weight: 600;
}

.i-main .muted,
.jm .muted,
.fm .muted {
  font-size: 0.8125rem;
}

.i-n {
  font-size: 0.875rem;
  text-align: right;
}

.i-n em {
  font-style: normal;
  color: var(--high);
}

.fresh li {
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 10px 0;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--ok);
}

.stale .dot {
  background: var(--low-fill);
}

.when {
  font-size: 0.8125rem;
  text-align: right;
}

.model,
.llm {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 14px;
  padding: 12px 0;
}

.model > div:first-child,
.llm > div:first-child {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
}

.model strong,
.llm strong {
  font-weight: 600;
}

.model .muted,
.llm .muted {
  font-size: 0.875rem;
}

.llm {
  border-top: 1px solid var(--line);
}

.acc {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 0.8125rem;
  max-width: 190px;
  line-height: 1.3;
}

.acc b {
  font-size: 1rem;
}

.switch {
  position: relative;
  flex: none;
  width: 52px;
  height: 30px;
  border-radius: 999px;
  border: 0;
  background: var(--line-2);
  cursor: pointer;
  transition: background 0.15s;
}

.switch::after {
  content: '';
  position: absolute;
  top: 3px;
  left: 3px;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
  transition: transform 0.15s;
}

.switch[aria-checked='true'] {
  background: var(--ok);
}

.switch[aria-checked='true']::after {
  transform: translateX(22px);
}

.panel h3 {
  font-size: 0.9375rem;
  margin: 14px 0 8px;
}

.samples {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.samples li {
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--paper);
  font-size: 0.9375rem;
}

.samples li.flagged {
  background: var(--high-soft);
}

.to {
  font-size: 0.8125rem;
}

.flag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-top: 8px;
  padding: 5px 10px;
  border-radius: 999px;
  border: 1px solid var(--line-2);
  background: var(--surface);
  font-size: 0.8125rem;
  font-weight: 500;
  cursor: pointer;
}

.flagged .flag {
  border-color: var(--high);
  color: var(--high);
}

@media (max-width: 1000px) {
  .grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 700px) {
  .knowledge-form {
    grid-template-columns: 1fr;
  }
  .knowledge-document {
    grid-template-columns: 1fr;
  }
  .knowledge-document-state,
  .knowledge-document-actions {
    justify-content: flex-start;
  }
  .cats {
    grid-template-columns: 1fr;
  }
  .rej li {
    grid-template-columns: 60px minmax(0, 1fr);
  }
  .rej code {
    grid-column: 1 / -1;
  }
  .imports li,
  .jobs li {
    grid-template-columns: auto minmax(0, 1fr);
  }
  .i-n,
  .when {
    grid-column: 2;
    text-align: left;
  }
  .model {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
