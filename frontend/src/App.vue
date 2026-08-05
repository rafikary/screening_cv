<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue';
import {
  AlertTriangle,
  ArrowRight,
  BriefcaseBusiness,
  Check,
  ChevronLeft,
  Download,
  FileText,
  FileUp,
  Menu,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Trash2,
  Upload,
  UserRoundPlus,
  UsersRound,
  X,
} from '@lucide/vue';
import ProcessTimeline from './components/ProcessTimeline.vue';
import ScoreSummary from './components/ScoreSummary.vue';
import Sidebar from './components/Sidebar.vue';
import TransparencyPanel from './components/TransparencyPanel.vue';
import AgentWorkflowPanel from './components/AgentWorkflowPanel.vue';
import FeedbackHistory from './components/FeedbackHistory.vue';
import MarkdownContent from './components/AsyncMarkdownContent.js';
import { api, apiPaths } from './api';
import { mergeCanonicalEvidence } from './screening-workflow';

const storedWorkspace = JSON.parse(
  localStorage.getItem('screening-workspace') || '{"organizationId":1,"userId":1}',
);

const workspace = reactive({
  organizationId: storedWorkspace.organizationId || 1,
  userId: storedWorkspace.userId || 1,
});

const tab = ref('dashboard');
const mobileOpen = ref(false);
const settingsOpen = ref(false);
const busy = ref(false);
const initialLoading = ref(true);
const message = ref('');
const error = ref('');
const health = ref(null);
const vacancies = ref([]);
const candidates = ref([]);
const selectedJob = ref(null);
const selectedCandidate = ref(null);
const selectedRun = ref(null);
const documentStatus = ref(null);
const documentDetail = ref(null);
const parsedDocument = ref(null);
const candidateProfile = ref(null);
const candidateHistory = ref([]);
const runFeedback = ref([]);
const ranking = ref([]);
const reviewBoard = ref([]);
const currentDecision = ref(null);
const searchTerm = ref('');
const smartMapping = ref(null);

const showJobForm = ref(false);
const showCandidateForm = ref(false);
const showCorrectionForm = ref(false);
const showCandidateEdit = ref(false);
const jobMode = ref('ai');
const selectedUpload = ref(null);
const vacancyUpload = ref(null);
const autoQueueInFlight = ref(false);
const pollingInFlight = ref(false);

const jobForm = reactive({
  title: '',
  department: '',
  description: '',
  experience: 2,
  education: '',
});
const skillInput = ref('');
const requiredSkills = ref([]);
const decisionForm = reactive({ decision: 'interview', rationale: '' });
const correctionForm = reactive({
  criterion: null,
  correctedStatus: 'matched',
  comment: '',
});
const candidateEditForm = reactive({
  display_name: '',
  email: '',
  phone: '',
  location: '',
});

const activeDocument = computed(() => {
  const documents = selectedCandidate.value?.documents || [];
  return documents[0] || null;
});

const publishedJobs = computed(() => vacancies.value.filter((item) => item.status === 'published'));
const filteredCandidates = computed(() => {
  const query = searchTerm.value.trim().toLowerCase();
  if (!query) return candidates.value;
  return candidates.value.filter((item) =>
    [item.display_name, item.location].some((value) => value?.toLowerCase().includes(query)),
  );
});

const metrics = computed(() => ({
  jobs: vacancies.value.filter((item) => item.status !== 'archived').length,
  candidates: candidates.value.length,
  ready: candidates.value.filter((item) => item.latest_document_status === 'ready').length,
  attention: candidates.value.filter((item) =>
    ['manual_review', 'failed'].includes(item.latest_document_status),
  ).length,
}));

const canReview = computed(() =>
  selectedRun.value && ['completed', 'manual_review'].includes(selectedRun.value.status),
);

const runIsActive = computed(() =>
  selectedRun.value && ['queued', 'processing'].includes(selectedRun.value.status),
);
const smartMappingIsActive = computed(() =>
  smartMapping.value && ['queued', 'processing'].includes(smartMapping.value.status),
);

const candidateProcessStatus = computed(() =>
  documentStatus.value?.status || activeDocument.value?.processing_status || 'queued',
);

const candidateProcessProgress = computed(() =>
  Number(documentStatus.value?.progress || 0),
);

function notify(text) {
  message.value = text;
  error.value = '';
  window.setTimeout(() => {
    if (message.value === text) message.value = '';
  }, 3500);
}

function fail(err) {
  error.value = err?.message || 'Permintaan belum berhasil. Silakan coba lagi.';
  message.value = '';
}

async function run(action, successMessage = '') {
  busy.value = true;
  error.value = '';
  try {
    const result = await action();
    if (successMessage) notify(successMessage);
    return result;
  } catch (err) {
    fail(err);
    return undefined;
  } finally {
    busy.value = false;
  }
}

function saveWorkspace() {
  localStorage.setItem('screening-workspace', JSON.stringify(workspace));
  settingsOpen.value = false;
  refreshAll(true);
}

function resetJobForm() {
  Object.assign(jobForm, {
    title: '',
    department: '',
    description: '',
    experience: 2,
    education: '',
  });
  skillInput.value = '';
  requiredSkills.value = [];
  jobMode.value = 'ai';
}

function resetCandidateForm() {
  selectedUpload.value = null;
  smartMapping.value = null;
}

function openJobForm() {
  resetJobForm();
  showJobForm.value = true;
}

function openCandidateForm() {
  resetCandidateForm();
  showCandidateForm.value = true;
}

function openCandidateEditor() {
  if (!selectedCandidate.value) return;
  Object.assign(candidateEditForm, {
    display_name: selectedCandidate.value.display_name || '',
    email: selectedCandidate.value.email || '',
    phone: selectedCandidate.value.phone || '',
    location: selectedCandidate.value.location || '',
  });
  showCandidateEdit.value = true;
}

function goToTab(nextTab) {
  tab.value = nextTab;
  mobileOpen.value = false;
  if (nextTab !== 'jobs') selectedJob.value = null;
  if (nextTab !== 'candidates') selectedCandidate.value = null;
}

async function refreshAll(showNotice = false) {
  const result = await run(async () => {
    const [healthResult, vacancyResult, candidateResult] = await Promise.all([
      apiPaths.health(),
      apiPaths.vacancies(),
      apiPaths.candidates(),
    ]);
    health.value = healthResult;
    vacancies.value = vacancyResult.items;
    candidates.value = candidateResult.items;
    return true;
  }, showNotice ? 'Data terbaru sudah dimuat.' : '');
  initialLoading.value = false;
  return result;
}

function buildManualRequirements() {
  const items = requiredSkills.value.map((name) => ({ type: 'skill', name, required: true }));
  if (Number(jobForm.experience) > 0) {
    items.push({
      type: 'experience',
      name: `Pengalaman minimal ${Number(jobForm.experience)} tahun`,
      required: true,
      minimum_value: Number(jobForm.experience),
      unit: 'years',
    });
  }
  if (jobForm.education.trim()) {
    items.push({
      type: 'education',
      name: jobForm.education.trim(),
      required: false,
    });
  }
  if (!items.length) return [];

  const baseWeight = Math.floor((10000 / items.length)) / 100;
  let assigned = 0;
  return items.map((item, index) => {
    const weight = index === items.length - 1 ? Number((100 - assigned).toFixed(2)) : baseWeight;
    assigned += weight;
    return { ...item, weight };
  });
}

function addRequiredSkill() {
  const skill = skillInput.value.trim();
  if (!skill) return;

  const alreadyAdded = requiredSkills.value.some(
    (item) => item.toLowerCase() === skill.toLowerCase(),
  );
  if (!alreadyAdded) requiredSkills.value.push(skill);
  skillInput.value = '';
}

function removeRequiredSkill(skill) {
  requiredSkills.value = requiredSkills.value.filter((item) => item !== skill);
}

async function createJob() {
  const created = await run(
    () => api('/vacancies', {
      method: 'POST',
      body: JSON.stringify({
        title: jobForm.title,
        department: jobForm.department || null,
        description: jobForm.description,
      }),
    }),
  );
  if (!created) return;

  let prepared = created;
  if (jobMode.value === 'ai') {
    const extraction = await run(
      () => api(`/vacancies/${created.id}/extract-requirements`, {
        method: 'POST',
        body: JSON.stringify({ source_text: jobForm.description }),
      }),
    );
    if (extraction) prepared = { ...created, requirement_version: extraction.version };
  } else {
    const requirements = buildManualRequirements();
    if (requirements.length) {
      const response = await run(
        () => api(`/vacancies/${created.id}/requirements`, {
          method: 'PUT',
          body: JSON.stringify({ requirements }),
        }),
      );
      if (response) prepared = { ...created, requirement_version: response.version };
    }
  }

  showJobForm.value = false;
  vacancies.value.unshift(prepared);
  notify('Posisi berhasil dibuat. Periksa kriterianya sebelum diaktifkan.');
  await selectJob(prepared);
}

async function selectJob(item) {
  tab.value = 'jobs';
  selectedJob.value = await run(() => apiPaths.vacancy(item.id));
  ranking.value = [];
  reviewBoard.value = [];
  if (selectedJob.value?.status === 'published') await loadJobResults();
}

async function loadJobResults() {
  if (!selectedJob.value || selectedJob.value.status !== 'published') return;
  const jobId = selectedJob.value.id;
  await run(async () => {
    const [rankingResult, reviewResult] = await Promise.all([
      api(`/vacancies/${jobId}/ranking`),
      api(`/vacancies/${jobId}/review-board?limit=100&offset=0`),
    ]);
    ranking.value = rankingResult.items;
    reviewBoard.value = reviewResult.items;
  });
}

async function publishJob() {
  if (!selectedJob.value) return;
  const updated = await run(
    () => api(`/vacancies/${selectedJob.value.id}/publish`, {
      method: 'POST',
      body: JSON.stringify({}),
    }),
    'Posisi sudah aktif dan siap menerima kandidat.',
  );
  if (updated) {
    selectedJob.value = updated;
    await refreshAll();
    await loadJobResults();
  }
}

async function deleteJob() {
  if (!selectedJob.value || !window.confirm('Hapus lowongan ini dari daftar aktif? Riwayat kandidat dan penilaian tetap tersimpan.')) return;
  const updated = await run(
    () => api(`/vacancies/${selectedJob.value.id}`, { method: 'DELETE' }),
    'Lowongan sudah dihapus dari daftar aktif.',
  );
  if (updated) {
    selectedJob.value = null;
    await refreshAll();
  }
}

async function uploadJobDocument() {
  if (!selectedJob.value || !vacancyUpload.value) return;
  const body = new FormData();
  body.append('file', vacancyUpload.value);
  const result = await run(
    () => api(`/vacancies/${selectedJob.value.id}/documents`, { method: 'POST', body }),
    'Dokumen posisi berhasil disimpan.',
  );
  if (result) vacancyUpload.value = null;
}

async function createCandidate() {
  if (!selectedUpload.value) return;
  const body = new FormData();
  body.append('file', selectedUpload.value);
  const intake = await run(
    () => api('/candidates/intake', { method: 'POST', body }),
  );
  if (!intake) return;
  selectedCandidate.value = intake.candidate;

  showCandidateForm.value = false;
  tab.value = 'candidates';
  await refreshAll();
  await loadCandidateWorkspace(intake.candidate.id);
  notify('CV diterima. Identitas dan posisi terbaik akan dipetakan otomatis.');
}

async function selectCandidate(item) {
  tab.value = 'candidates';
  await loadCandidateWorkspace(item.id);
}

async function loadCandidateWorkspace(candidateId) {
  const detail = await run(() => apiPaths.candidate(candidateId));
  if (!detail) return;
  selectedCandidate.value = detail;
  smartMapping.value = null;
  selectedRun.value = null;
  documentStatus.value = null;
  documentDetail.value = null;
  parsedDocument.value = null;
  candidateProfile.value = null;
  candidateHistory.value = [];
  runFeedback.value = [];
  currentDecision.value = null;
  await refreshCandidateData();
}

let candidateRefreshSequence = 0;

function candidateRequestIsCurrent(candidateId, sequence) {
  return selectedCandidate.value?.id === candidateId && candidateRefreshSequence === sequence;
}

async function fetchRunWorkspace(runId) {
  const runResult = await apiPaths.run(runId);
  const [evidenceResult, feedbackResult] = await Promise.all([
    runResult.criteria?.length ? apiPaths.runEvidence(runId).catch(() => null) : null,
    apiPaths.runFeedback(runId).catch(() => null),
  ]);
  return {
    run: mergeCanonicalEvidence(runResult, evidenceResult),
    feedback: feedbackResult?.items || [],
  };
}

async function refreshCandidateData({ silent = false } = {}) {
  if (!selectedCandidate.value) return;
  const candidateId = selectedCandidate.value.id;
  const sequence = ++candidateRefreshSequence;
  try {
    const [detail, history] = await Promise.all([
      apiPaths.candidate(candidateId),
      apiPaths.candidateHistory(candidateId),
    ]);
    if (!candidateRequestIsCurrent(candidateId, sequence)) return;
    selectedCandidate.value = detail;
    candidateHistory.value = history.items || [];

    const document = activeDocument.value;
    if (document) {
      const [statusResult, detailResult] = await Promise.all([
        apiPaths.documentStatus(document.id),
        apiPaths.document(document.id),
      ]);
      if (!candidateRequestIsCurrent(candidateId, sequence)) return;
      documentStatus.value = statusResult;
      documentDetail.value = detailResult;

      if (['ready', 'manual_review'].includes(statusResult.status)) {
        const [profileResult, parsedResult, mappingResult] = await Promise.all([
          apiPaths.candidateProfile(candidateId).catch(() => null),
          apiPaths.parsedDocument(document.id).catch(() => null),
          statusResult.status === 'ready'
            ? refreshSmartMapping({ candidateId, silent: true })
            : null,
        ]);
        if (!candidateRequestIsCurrent(candidateId, sequence)) return;
        candidateProfile.value = profileResult;
        parsedDocument.value = parsedResult;
        if (mappingResult) smartMapping.value = mappingResult;
      } else {
        candidateProfile.value = null;
        parsedDocument.value = null;
        smartMapping.value = null;
      }
    } else {
      documentStatus.value = null;
      documentDetail.value = null;
      parsedDocument.value = null;
      candidateProfile.value = null;
      smartMapping.value = null;
    }

    const preferredRunId = documentStatus.value?.status === 'ready'
      ? smartMapping.value?.best_match?.run_id
        || smartMapping.value?.matches?.find((item) => ['processing', 'queued'].includes(item.status))?.run_id
        || candidateHistory.value[0]?.id
      : null;
    if (preferredRunId) {
      const workspaceResult = await fetchRunWorkspace(preferredRunId);
      if (!candidateRequestIsCurrent(candidateId, sequence)) return;
      selectedRun.value = workspaceResult.run;
      runFeedback.value = workspaceResult.feedback;
    } else if (!preferredRunId) {
      selectedRun.value = null;
      runFeedback.value = [];
    }
  } catch (err) {
    if (!silent) fail(err);
  }
}

async function refreshSmartMapping({ candidateId = selectedCandidate.value?.id, silent = false } = {}) {
  if (
    autoQueueInFlight.value ||
    !candidateId ||
    documentStatus.value?.status !== 'ready'
  ) return null;

  autoQueueInFlight.value = true;
  try {
    return await apiPaths.smartMatch(candidateId);
  } catch (err) {
    if (!silent) fail(err);
    return null;
  } finally {
    autoQueueInFlight.value = false;
  }
}

async function uploadCv() {
  if (!selectedCandidate.value || !selectedUpload.value) return;
  const body = new FormData();
  body.append('file', selectedUpload.value);
  const response = await run(
    () => api(`/candidates/${selectedCandidate.value.id}/documents`, {
      method: 'POST',
      body,
    }),
    'CV diterima dan mulai diproses.',
  );
  if (response) {
    selectedUpload.value = null;
    await refreshCandidateData();
  }
}

async function reprocessDocument() {
  if (!activeDocument.value) return;
  const response = await run(
    () => api(`/documents/${activeDocument.value.id}/reprocess`, { method: 'POST' }),
    'CV masuk kembali ke antrean proses.',
  );
  if (response) await refreshCandidateData();
}

async function removeDocument() {
  if (!activeDocument.value || !window.confirm('Hapus CV ini beserta hasil turunannya?')) return;
  const result = await run(
    () => api(`/documents/${activeDocument.value.id}`, { method: 'DELETE' }),
    'CV berhasil dihapus.',
  );
  if (result === null) await refreshCandidateData();
}

async function deleteCandidate(candidate = selectedCandidate.value) {
  if (!candidate) return;
  if (!window.confirm(`Hapus ${candidate.display_name}? Proses CV dan screening yang berjalan akan dihentikan.`)) return;
  const result = await run(
    () => apiPaths.deleteCandidate(candidate.id),
    'Kandidat dan data CV terkait sudah dihapus.',
  );
  if (result === null) {
    if (selectedCandidate.value?.id === candidate.id) selectedCandidate.value = null;
    await refreshAll();
  }
}

async function openRun(runId) {
  const workspaceResult = await run(() => fetchRunWorkspace(runId));
  if (workspaceResult) {
    selectedRun.value = workspaceResult.run;
    runFeedback.value = workspaceResult.feedback;
  }
}

async function retryRun() {
  if (!selectedRun.value) return;
  const response = await run(
    () => api(`/screening-runs/${selectedRun.value.id}/retry`, { method: 'POST' }),
    'Penilaian ulang dimulai.',
  );
  if (response?.id) await openRun(response.id);
}

async function saveCandidateEdit() {
  if (!selectedCandidate.value) return;
  const payload = {
    display_name: candidateEditForm.display_name.trim(),
    email: candidateEditForm.email.trim() || null,
    phone: candidateEditForm.phone.trim() || null,
    location: candidateEditForm.location.trim() || null,
  };
  const updated = await run(
    () => apiPaths.updateCandidate(selectedCandidate.value.id, payload),
    'Data kandidat berhasil diperbarui.',
  );
  if (!updated) return;
  selectedCandidate.value = updated;
  showCandidateEdit.value = false;
  await refreshAll();
  await refreshCandidateData({ silent: true });
}

async function openCandidateFromReview(item) {
  const candidate = candidates.value.find((entry) => entry.id === item.candidate_id);
  if (candidate) await selectCandidate(candidate);
  await openRun(item.run_id);
  currentDecision.value = item.hr_decision
    ? {
        hr_decision: item.hr_decision,
        rationale: item.decision_rationale,
      }
    : null;
}

async function saveDecision() {
  if (!selectedRun.value) return;
  const decision = await run(
    () => api(`/screening-runs/${selectedRun.value.id}/decision`, {
      method: 'POST',
      body: JSON.stringify(decisionForm),
    }),
    'Keputusan HR berhasil disimpan.',
  );
  if (decision) {
    currentDecision.value = decision;
    decisionForm.rationale = '';
    if (selectedJob.value) await loadJobResults();
  }
}

function openCorrection(criterion) {
  correctionForm.criterion = criterion;
  correctionForm.correctedStatus = criterion.match_status === 'matched' ? 'partial' : 'matched';
  correctionForm.comment = '';
  showCorrectionForm.value = true;
}

async function saveCorrection() {
  const criterion = correctionForm.criterion;
  if (!selectedRun.value || !criterion) return;
  const record = await run(
    () => api(`/screening-runs/${selectedRun.value.id}/feedback`, {
      method: 'POST',
      body: JSON.stringify({
        feedback_type: 'match_correction',
        criterion_result_id: criterion.id,
        evidence_id: null,
        field_name: 'match_status',
        original_value: criterion.match_status,
        corrected_value: correctionForm.correctedStatus,
        comment: correctionForm.comment,
      }),
    }),
    'Koreksi HR berhasil disimpan.',
  );
  if (record) {
    showCorrectionForm.value = false;
    const feedbackResult = await apiPaths.runFeedback(selectedRun.value.id).catch(() => null);
    runFeedback.value = feedbackResult?.items || runFeedback.value;
  }
}

async function exportEvaluation() {
  if (!selectedJob.value) return;
  const data = await run(
    () => api(`/vacancies/${selectedJob.value.id}/evaluation-export?limit=500&offset=0`),
  );
  if (!data) return;
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }),
  );
  const anchor = Object.assign(document.createElement('a'), {
    href: url,
    download: `hasil-posisi-${selectedJob.value.id}.json`,
  });
  anchor.click();
  URL.revokeObjectURL(url);
  notify('Data penilaian berhasil diunduh.');
}

function statusLabel(status) {
  const labels = {
    draft: 'Belum aktif',
    published: 'Aktif',
    archived: 'Diarsipkan',
    ready: 'CV siap',
    queued: 'Menunggu proses',
    processing: 'Sedang dinilai',
    completed: 'Selesai',
    manual_review: 'Perlu diperiksa',
    failed: 'Terhenti',
    active: 'Aktif',
  };
  return labels[status] || status || 'Belum ada';
}

function recommendationLabel(value) {
  const labels = {
    strong_match: 'Sangat sesuai',
    good_match: 'Sesuai',
    possible_match: 'Perlu dipertimbangkan',
    low_match: 'Kurang sesuai',
    manual_review: 'Perlu diperiksa',
  };
  return labels[value] || 'Menunggu hasil';
}

function decisionLabel(value) {
  const labels = {
    interview: 'Lanjut wawancara',
    shortlist: 'Masuk shortlist',
    hold: 'Tahan sementara',
    reject: 'Tidak dilanjutkan',
  };
  return labels[value] || value || 'Belum diputuskan';
}

function vacancyTitle(vacancyId) {
  return vacancies.value.find((item) => item.id === Number(vacancyId))?.title || `Posisi #${vacancyId}`;
}

let pollingTimer;

onMounted(async () => {
  await refreshAll();
  pollingTimer = window.setInterval(async () => {
    if (
      !pollingInFlight.value
      &&
      selectedCandidate.value
      && (
        candidateProcessStatus.value !== 'ready'
        || runIsActive.value
        || smartMappingIsActive.value
      )
    ) {
      pollingInFlight.value = true;
      try {
        await refreshCandidateData({ silent: true });
      } finally {
        pollingInFlight.value = false;
      }
    }
  }, 5000);
});

onUnmounted(() => {
  window.clearInterval(pollingTimer);
});
</script>

<template>
  <div class="app-shell">
    <Sidebar
      :active-tab="tab"
      :organization-id="workspace.organizationId"
      :mobile-open="mobileOpen"
      @select-tab="goToTab"
      @open-workspace="settingsOpen = true"
    />

    <main class="main-content">
      <header class="mobile-header">
        <button class="icon-button" type="button" aria-label="Buka navigasi" @click="mobileOpen = !mobileOpen">
          <Menu :size="19" />
        </button>
        <strong>SmartScreen</strong>
        <button class="icon-button" type="button" aria-label="Muat ulang data" @click="refreshAll(true)">
          <RefreshCw :size="17" />
        </button>
      </header>

      <div v-if="error" class="notice error-notice" role="alert">
        <AlertTriangle :size="17" />
        <span>{{ error }}</span>
        <button type="button" aria-label="Tutup pesan" @click="error = ''"><X :size="16" /></button>
      </div>
      <div v-if="message" class="notice success-notice" role="status">
        <Check :size="17" /> {{ message }}
      </div>

      <section v-if="tab === 'dashboard'" class="page">
        <header class="page-header">
          <div>
            <h1>Talent Screening & Pipeline</h1>
            <p>Kelola posisi, proses CV, dan tinjau kecocokan kandidat dalam satu alur.</p>
          </div>
          <button class="primary-button" type="button" @click="openJobForm">
            <Plus :size="17" /> Tambah Posisi
          </button>
        </header>

        <div v-if="initialLoading" class="metric-grid" aria-label="Memuat ringkasan">
          <div v-for="index in 4" :key="index" class="metric-card skeleton-card"></div>
        </div>
        <div v-else class="metric-grid">
          <article class="metric-card">
            <BriefcaseBusiness :size="20" />
            <div><strong>{{ metrics.jobs }}</strong><span>Posisi terbuka</span></div>
          </article>
          <article class="metric-card">
            <UsersRound :size="20" />
            <div><strong>{{ metrics.candidates }}</strong><span>Total kandidat</span></div>
          </article>
          <article class="metric-card">
            <Check :size="20" />
            <div><strong>{{ metrics.ready }}</strong><span>CV siap ditinjau</span></div>
          </article>
          <article class="metric-card">
            <AlertTriangle :size="20" />
            <div><strong>{{ metrics.attention }}</strong><span>Perlu perhatian</span></div>
          </article>
        </div>

        <section class="upload-hub">
          <div class="section-heading horizontal-heading">
            <div>
              <h2>Upload CV Kandidat</h2>
              <p>Upload CV saja. Sistem mengekstrak profil dan memilih posisi paling sesuai secara otomatis.</p>
            </div>
            <span v-if="health?.status" :class="['service-state', health.status]">
              Sistem {{ health.status === 'ok' ? 'siap' : 'perlu diperiksa' }}
            </span>
          </div>
          <button class="drop-action" type="button" @click="openCandidateForm()">
            <span><Upload :size="23" /></span>
            <b>Tambah kandidat dan upload CV</b>
            <small>Format PDF atau DOCX, maksimal 15 MB</small>
          </button>
        </section>

        <section class="dashboard-jobs">
          <div class="section-heading horizontal-heading">
            <div>
              <h2>Posisi Aktif</h2>
              <p>Buka posisi untuk melihat kandidat dan hasil penilaiannya.</p>
            </div>
            <button class="text-action" type="button" @click="goToTab('jobs')">
              Lihat semua <ArrowRight :size="15" />
            </button>
          </div>
          <div v-if="publishedJobs.length" class="job-grid">
            <button
              v-for="job in publishedJobs.slice(0, 4)"
              :key="job.id"
              class="job-card"
              type="button"
              @click="selectJob(job)"
            >
              <span class="department-label">{{ job.department || 'Umum' }}</span>
              <h3>{{ job.title }}</h3>
              <p>{{ job.description }}</p>
              <span class="card-link">Buka posisi <ArrowRight :size="15" /></span>
            </button>
          </div>
          <div v-else class="empty-state">
            <BriefcaseBusiness :size="28" />
            <h3>Belum ada posisi aktif</h3>
            <p>Buat posisi dan aktifkan kriterianya agar kandidat dapat dicocokkan.</p>
            <button class="secondary-button" type="button" @click="openJobForm">Buat posisi</button>
          </div>
        </section>
      </section>

      <section v-else-if="tab === 'jobs'" class="page">
        <template v-if="!selectedJob">
          <header class="page-header">
            <div>
              <h1>Posisi Pekerjaan</h1>
              <p>Buat kebutuhan posisi dan tinjau kandidat yang sudah dicocokkan.</p>
            </div>
            <button class="primary-button" type="button" @click="openJobForm">
              <Plus :size="17" /> Tambah Posisi
            </button>
          </header>

          <div v-if="vacancies.length" class="job-grid">
            <button
              v-for="job in vacancies"
              :key="job.id"
              class="job-card"
              type="button"
              @click="selectJob(job)"
            >
              <span :class="['status-badge', job.status === 'published' ? 'positive' : 'warning']">
                {{ statusLabel(job.status) }}
              </span>
              <h3>{{ job.title }}</h3>
              <p>{{ job.description }}</p>
              <footer>
                <span>{{ job.department || 'Umum' }}</span>
                <span class="card-link">Kelola posisi <ArrowRight :size="15" /></span>
              </footer>
            </button>
          </div>
          <div v-else class="empty-state">
            <BriefcaseBusiness :size="28" />
            <h3>Belum ada posisi</h3>
            <p>Tambahkan posisi pertama untuk memulai screening.</p>
          </div>
        </template>

        <template v-else>
          <button class="back-button" type="button" @click="selectedJob = null">
            <ChevronLeft :size="16" /> Kembali ke semua posisi
          </button>
          <header class="detail-header">
            <div>
              <span :class="['status-badge', selectedJob.status === 'published' ? 'positive' : 'warning']">
                {{ statusLabel(selectedJob.status) }}
              </span>
              <h1>{{ selectedJob.title }}</h1>
              <p>{{ selectedJob.department || 'Umum' }}</p>
            </div>
            <div class="header-actions">
              <button
                v-if="selectedJob.status === 'draft'"
                class="primary-button"
                type="button"
                :disabled="busy || !selectedJob.requirement_version"
                @click="publishJob"
              >
                Aktifkan Posisi
              </button>
              <button class="icon-button danger" type="button" title="Hapus lowongan" @click="deleteJob">
                <Trash2 :size="17" />
              </button>
            </div>
          </header>

          <div class="detail-columns">
            <section class="content-panel">
              <div class="section-heading">
                <h2>Ringkasan Posisi</h2>
              </div>
              <p class="long-copy">{{ selectedJob.description }}</p>
              <label class="compact-upload">
                <FileUp :size="17" />
                <span>{{ vacancyUpload?.name || 'Lampirkan dokumen posisi' }}</span>
                <input
                  type="file"
                  accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                  @change="vacancyUpload = $event.target.files?.[0] || null"
                />
              </label>
              <button
                v-if="vacancyUpload"
                class="secondary-button"
                type="button"
                :disabled="busy"
                @click="uploadJobDocument"
              >
                Simpan dokumen
              </button>
            </section>

            <section class="content-panel">
              <div class="section-heading">
                <h2>Kriteria Penilaian</h2>
                <p>Kriteria ini menjadi dasar skor kandidat.</p>
              </div>
              <div v-if="selectedJob.requirement_version?.requirements?.length" class="requirement-list">
                <div
                  v-for="requirement in selectedJob.requirement_version.requirements"
                  :key="requirement.id"
                >
                  <span>
                    <b>{{ requirement.name }}</b>
                    <small>{{ requirement.required ? 'Wajib' : 'Pendukung' }}</small>
                  </span>
                  <strong>{{ Number(requirement.weight) }}%</strong>
                </div>
              </div>
              <p v-else class="empty-copy">Kriteria belum dibuat. Buat ulang posisi dengan bantuan AI atau isi manual.</p>
            </section>
          </div>

          <section class="results-panel">
            <div class="section-heading horizontal-heading">
              <div>
                <h2>Kandidat untuk Posisi Ini</h2>
                <p>Urutan memakai hasil terbaru yang sesuai dengan kriteria aktif.</p>
              </div>
              <div class="inline-actions">
                <button class="secondary-button" type="button" @click="openCandidateForm()">
                  <UserRoundPlus :size="16" /> Tambah kandidat
                </button>
                <button
                  v-if="reviewBoard.length"
                  class="icon-button"
                  type="button"
                  title="Unduh data penilaian"
                  @click="exportEvaluation"
                >
                  <Download :size="17" />
                </button>
              </div>
            </div>

            <div v-if="reviewBoard.length" class="review-table">
              <button
                v-for="item in reviewBoard"
                :key="item.run_id"
                type="button"
                @click="openCandidateFromReview(item)"
              >
                <span class="rank-number">{{ item.rank }}</span>
                <span class="candidate-cell">
                  <b>{{ item.candidate_name }}</b>
                  <small>{{ recommendationLabel(item.ai_recommendation) }}</small>
                </span>
                <strong class="table-score">{{ Math.round(Number(item.competitiveness_score ?? item.final_score)) }}</strong>
                <span :class="['status-badge', item.hr_decision ? 'positive' : 'info']">
                  {{ item.hr_decision ? `HR: ${decisionLabel(item.hr_decision)}` : 'Belum diputuskan' }}
                </span>
                <ArrowRight :size="16" />
              </button>
            </div>
            <div v-else class="empty-state compact-empty">
              <UsersRound :size="25" />
              <h3>Belum ada hasil kandidat</h3>
              <p>Tambahkan kandidat dan upload CV untuk memulai pencocokan.</p>
            </div>
          </section>
        </template>
      </section>

      <section v-else class="page">
        <template v-if="!selectedCandidate">
          <header class="page-header">
            <div>
              <h1>Candidate Pool</h1>
              <p>Semua kandidat, status proses CV, dan hasil screening terkumpul di sini.</p>
            </div>
            <button class="primary-button" type="button" @click="openCandidateForm()">
              <Plus :size="17" /> Tambah Kandidat
            </button>
          </header>

          <label class="search-box">
            <Search :size="17" />
            <input v-model="searchTerm" type="search" placeholder="Cari nama atau lokasi kandidat" />
          </label>

          <div v-if="filteredCandidates.length" class="candidate-table">
            <div
              v-for="candidate in filteredCandidates"
              :key="candidate.id"
              class="candidate-row"
            >
              <button class="candidate-open" type="button" @click="selectCandidate(candidate)">
                <span class="candidate-avatar">{{ candidate.display_name.slice(0, 2).toUpperCase() }}</span>
                <span class="candidate-cell">
                  <b>{{ candidate.display_name }}</b>
                  <small>{{ candidate.location || 'Lokasi belum diisi' }}</small>
                </span>
                <span :class="['status-badge', candidate.latest_document_status === 'ready' ? 'positive' : 'info']">
                  {{ statusLabel(candidate.latest_document_status || candidate.status) }}
                </span>
                <span>{{ candidate.document_count }} CV</span>
                <ArrowRight :size="16" />
              </button>
              <button
                class="icon-button danger"
                type="button"
                :aria-label="`Hapus ${candidate.display_name}`"
                :title="`Hapus ${candidate.display_name}`"
                @click="deleteCandidate(candidate)"
              >
                <Trash2 :size="16" />
              </button>
            </div>
          </div>
          <div v-else class="empty-state">
            <UsersRound :size="28" />
            <h3>Kandidat belum ditemukan</h3>
            <p>Tambahkan kandidat baru atau ubah kata pencarian.</p>
          </div>
        </template>

        <template v-else>
          <button class="back-button" type="button" @click="selectedCandidate = null">
            <ChevronLeft :size="16" /> Kembali ke semua kandidat
          </button>

          <header class="detail-header">
            <div class="candidate-heading">
              <span class="candidate-avatar large">{{ selectedCandidate.display_name.slice(0, 2).toUpperCase() }}</span>
              <span>
                <h1>{{ selectedCandidate.display_name }}</h1>
                <p>
                  {{ selectedCandidate.email || 'Email belum tersedia' }}
                  <template v-if="selectedCandidate.phone"> · {{ selectedCandidate.phone }}</template>
                  <template v-if="selectedCandidate.location"> · {{ selectedCandidate.location }}</template>
                </p>
              </span>
            </div>
            <div class="header-actions">
              <button class="secondary-button" type="button" @click="openCandidateEditor">
                <Pencil :size="16" /> Koreksi profil
              </button>
              <button
                v-if="candidateProcessStatus === 'failed'"
                class="secondary-button"
                type="button"
                @click="reprocessDocument"
              >
                <RotateCcw :size="16" /> Coba lagi
              </button>
              <button class="icon-button danger" type="button" title="Hapus kandidat" @click="deleteCandidate()">
                <Trash2 :size="17" />
              </button>
            </div>
          </header>

          <div class="candidate-workspace">
            <div class="candidate-main">
              <ProcessTimeline
                v-if="activeDocument"
                :status="candidateProcessStatus"
                :progress="candidateProcessProgress"
                :failure-code="documentStatus?.failure_code"
              />

              <AgentWorkflowPanel
                v-if="activeDocument"
                :document-status="documentStatus"
                :document-detail="documentDetail"
                :parsed-document="parsedDocument"
                :profile="candidateProfile"
                :smart-mapping="smartMapping"
                :run="selectedRun"
              />
              <section v-else class="process-card">
                <div class="section-heading">
                  <h2>Upload CV</h2>
                  <p>Tambahkan CV agar profil kandidat dapat diproses.</p>
                </div>
                <label class="large-upload">
                  <FileUp :size="22" />
                  <b>{{ selectedUpload?.name || 'Pilih file CV' }}</b>
                  <small>PDF atau DOCX, maksimal 15 MB</small>
                  <input
                    type="file"
                    accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    @change="selectedUpload = $event.target.files?.[0] || null"
                  />
                </label>
                <button
                  class="primary-button"
                  type="button"
                  :disabled="busy || !selectedUpload"
                  @click="uploadCv"
                >
                  Upload CV
                </button>
              </section>

              <ScoreSummary v-if="selectedRun" :run="selectedRun" />

              <section v-if="runIsActive" class="screening-progress">
                <div>
                  <Sparkles :size="19" />
                  <span>
                    <b>Sedang mencocokkan kandidat</b>
                    <small>Hasil akan diperbarui otomatis.</small>
                  </span>
                </div>
                <strong>{{ selectedRun.progress || 0 }}%</strong>
              </section>

              <TransparencyPanel
                v-if="selectedRun?.criteria?.length"
                :run="selectedRun"
                @correct="openCorrection"
              />

              <FeedbackHistory :items="runFeedback" />

              <section v-if="canReview" class="decision-panel">
                <div class="section-heading">
                  <h2>Keputusan HR</h2>
                  <p>Rekomendasi AI hanya menjadi bahan pertimbangan. HR menentukan hasil akhirnya.</p>
                </div>
                <div v-if="currentDecision" class="saved-decision">
                  <Check :size="18" />
                  <span>
                    <b>{{ decisionLabel(currentDecision.hr_decision) }}</b>
                    <small>{{ currentDecision.rationale }}</small>
                  </span>
                </div>
                <form class="decision-form" @submit.prevent="saveDecision">
                  <label>
                    Keputusan
                    <select v-model="decisionForm.decision">
                      <option value="interview">Lanjut wawancara</option>
                      <option value="shortlist">Masuk shortlist</option>
                      <option value="hold">Tahan sementara</option>
                      <option value="reject">Tidak dilanjutkan</option>
                    </select>
                  </label>
                  <label>
                    Alasan keputusan
                    <textarea
                      v-model="decisionForm.rationale"
                      required
                      placeholder="Tuliskan pertimbangan HR berdasarkan hasil dan konteks kandidat"
                    ></textarea>
                  </label>
                  <button class="primary-button" type="submit" :disabled="busy || !decisionForm.rationale">
                    Simpan Keputusan
                  </button>
                </form>
              </section>
            </div>

            <aside class="candidate-side">
              <section class="side-panel">
                <div class="section-heading">
                  <h2>Smart Mapping</h2>
                  <p>AI membandingkan kandidat dengan semua posisi aktif.</p>
                </div>
                <div v-if="smartMapping?.best_match" class="best-match">
                  <span>Posisi paling sesuai</span>
                  <b>{{ smartMapping.best_match.vacancy_title }}</b>
                  <strong>{{ Math.round(Number(smartMapping.best_match.competitiveness_score ?? smartMapping.best_match.final_score ?? 0)) }}</strong>
                  <small>
                    {{ recommendationLabel(smartMapping.best_match.recommendation) }}
                    · Confidence {{ Math.round(Number(smartMapping.best_match.confidence_score || 0)) }}%
                  </small>
                </div>
                <div v-else-if="smartMapping && smartMapping.total_jobs" class="mapping-progress">
                  <span>
                    <b>Menganalisis {{ smartMapping.total_jobs }} posisi</b>
                    <small>{{ smartMapping.completed_jobs }} selesai</small>
                  </span>
                  <strong>{{ smartMapping.progress }}%</strong>
                  <div><i :style="{ width: `${smartMapping.progress}%` }"></i></div>
                </div>
                <p v-else-if="smartMapping?.status === 'no_published_vacancies'" class="helper-copy">
                  Belum ada posisi aktif yang dapat dibandingkan.
                </p>
                <p v-else class="helper-copy">
                  {{ candidateProcessStatus === 'ready'
                    ? 'Menyiapkan pencocokan otomatis.'
                    : 'Smart mapping dimulai setelah CV selesai dibaca.' }}
                </p>
                <div v-if="smartMapping?.matches?.length" class="smart-match-list">
                  <button
                    v-for="match in smartMapping.matches.slice(0, 4)"
                    :key="match.run_id"
                    type="button"
                    @click="openRun(match.run_id)"
                  >
                    <span>
                      <b>{{ match.vacancy_title }}</b>
                      <small>{{ statusLabel(match.status) }}</small>
                    </span>
                    <strong>{{ (match.competitiveness_score ?? match.final_score) == null ? '-' : Math.round(Number(match.competitiveness_score ?? match.final_score)) }}</strong>
                  </button>
                </div>
              </section>

              <section v-if="candidateProfile" class="side-panel">
                <div class="section-heading">
                  <h2>Profil dari CV</h2>
                  <MarkdownContent
                    class="profile-summary"
                    :content="candidateProfile.summary || 'Ringkasan belum tersedia.'"
                  />
                </div>
                <dl class="profile-facts">
                  <div>
                    <dt>Pengalaman</dt>
                    <dd>{{ Math.round((candidateProfile.total_experience_months || 0) / 12) }} tahun</dd>
                  </div>
                  <div>
                    <dt>Pendidikan</dt>
                    <dd>{{ candidateProfile.education_level || 'Tidak tercantum' }}</dd>
                  </div>
                </dl>
                <div v-if="candidateProfile.skills?.length" class="skill-list">
                  <span v-for="skill in candidateProfile.skills.slice(0, 8)" :key="skill.id">
                    {{ skill.name }}
                  </span>
                </div>
              </section>

              <section v-if="candidateHistory.length" class="side-panel">
                <div class="section-heading">
                  <h2>Riwayat Screening</h2>
                </div>
                <div class="history-list">
                  <button
                    v-for="history in candidateHistory"
                    :key="history.id"
                    type="button"
                    @click="openRun(history.id)"
                  >
                    <span>
                      <b>{{ vacancyTitle(history.vacancy_id) }}</b>
                      <small>{{ recommendationLabel(history.recommendation) }} · {{ statusLabel(history.status) }}</small>
                    </span>
                    <strong>{{ (history.competitiveness_score ?? history.final_score) == null ? '-' : Math.round(Number(history.competitiveness_score ?? history.final_score)) }}</strong>
                  </button>
                </div>
              </section>

              <details v-if="activeDocument" class="record-actions">
                <summary>Kelola file CV</summary>
                <div>
                  <span><FileText :size="16" /> {{ activeDocument.file_name }}</span>
                  <button type="button" @click="reprocessDocument">Proses ulang</button>
                  <button class="danger-action" type="button" @click="removeDocument">Hapus CV</button>
                </div>
              </details>
            </aside>
          </div>
        </template>
      </section>
    </main>

    <div
      v-if="showJobForm || showCandidateForm || settingsOpen || showCorrectionForm || showCandidateEdit"
      class="modal-overlay"
      @click.self="showJobForm = showCandidateForm = settingsOpen = showCorrectionForm = showCandidateEdit = false"
    >
      <form v-if="showJobForm" class="modal-card job-modal" @submit.prevent="createJob">
        <header class="modal-header">
          <div>
            <Sparkles v-if="jobMode === 'ai'" :size="22" />
            <Plus v-else :size="22" />
            <h2>{{ jobMode === 'ai' ? 'Buat Posisi dengan Bantuan AI' : 'Buat Posisi Manual' }}</h2>
          </div>
          <button class="icon-button" type="button" aria-label="Tutup" @click="showJobForm = false">
            <X :size="17" />
          </button>
        </header>

        <div class="segmented-control">
          <button type="button" :class="{ active: jobMode === 'ai' }" @click="jobMode = 'ai'">
            <Sparkles :size="16" /> Bantuan AI
          </button>
          <button type="button" :class="{ active: jobMode === 'manual' }" @click="jobMode = 'manual'">
            Isi Manual
          </button>
        </div>

        <div class="form-grid">
          <label>
            Nama posisi
            <input v-model="jobForm.title" required placeholder="Contoh: Senior Backend Engineer" />
          </label>
          <label>
            Departemen
            <input v-model="jobForm.department" placeholder="Contoh: Technology" />
          </label>
          <label class="wide">
            Deskripsi pekerjaan
            <textarea
              v-model="jobForm.description"
              required
              :placeholder="jobMode === 'ai' ? 'Tempel deskripsi pekerjaan. AI akan menyusun kriteria penilaian dari isi ini.' : 'Tuliskan ringkasan tanggung jawab posisi.'"
            ></textarea>
            <small v-if="jobMode === 'ai'">Semakin lengkap deskripsinya, semakin jelas kriteria yang dapat disusun.</small>
          </label>

          <template v-if="jobMode === 'manual'">
            <label>
              Pengalaman minimal
              <input v-model.number="jobForm.experience" type="number" min="0" max="50" />
            </label>
            <label>
              Pendidikan
              <input v-model="jobForm.education" placeholder="Contoh: S1 Informatika" />
            </label>
            <div class="wide skill-builder">
              <label for="required-skill">Keahlian wajib</label>
              <div class="skill-entry">
                <input
                  id="required-skill"
                  v-model="skillInput"
                  placeholder="Contoh: TypeScript"
                  @keydown.enter.prevent="addRequiredSkill"
                />
                <button
                  class="secondary-button"
                  type="button"
                  :disabled="!skillInput.trim()"
                  @click="addRequiredSkill"
                >
                  Tambah
                </button>
              </div>
              <div v-if="requiredSkills.length" class="skill-chips">
                <span v-for="skill in requiredSkills" :key="skill">
                  {{ skill }}
                  <button type="button" :aria-label="`Hapus ${skill}`" @click="removeRequiredSkill(skill)">
                    <X :size="13" />
                  </button>
                </span>
              </div>
              <small v-else>Tambahkan semua keahlian yang wajib dimiliki kandidat.</small>
            </div>
          </template>
        </div>

        <footer class="modal-actions">
          <button class="secondary-button" type="button" @click="showJobForm = false">Batal</button>
          <button class="primary-button" type="submit" :disabled="busy">
            {{ jobMode === 'ai' ? 'Susun Posisi & Kriteria' : 'Buat Posisi' }}
          </button>
        </footer>
      </form>

      <form v-else-if="showCandidateForm" class="modal-card candidate-modal" @submit.prevent="createCandidate">
        <header class="modal-header">
          <div><FileUp :size="22" /><h2>Upload CV Kandidat</h2></div>
          <button class="icon-button" type="button" aria-label="Tutup" @click="showCandidateForm = false">
            <X :size="17" />
          </button>
        </header>

        <p class="modal-intro">
          Nama, kontak, lokasi, dan posisi paling sesuai akan diisi otomatis dari hasil pemrosesan CV.
        </p>
        <div class="upload-only-form">
          <label class="large-upload">
            <FileUp :size="22" />
            <b>{{ selectedUpload?.name || 'Pilih CV kandidat' }}</b>
            <small>PDF atau DOCX, maksimal 15 MB</small>
            <input
              type="file"
              accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              @change="selectedUpload = $event.target.files?.[0] || null"
            />
          </label>
        </div>

        <footer class="modal-actions">
          <button class="secondary-button" type="button" @click="showCandidateForm = false">Batal</button>
          <button class="primary-button" type="submit" :disabled="busy || !selectedUpload">
            Upload & Proses Otomatis
          </button>
        </footer>
      </form>

      <form v-else-if="showCandidateEdit" class="modal-card candidate-edit-modal" @submit.prevent="saveCandidateEdit">
        <header class="modal-header">
          <div><Pencil :size="21" /><h2>Koreksi Profil Kandidat</h2></div>
          <button class="icon-button" type="button" aria-label="Tutup" @click="showCandidateEdit = false">
            <X :size="17" />
          </button>
        </header>
        <p class="modal-intro">
          Gunakan formulir ini hanya jika identitas yang diekstrak dari CV kurang tepat.
        </p>
        <div class="form-grid">
          <label>
            Nama kandidat
            <input v-model="candidateEditForm.display_name" required minlength="2" />
          </label>
          <label>
            Email
            <input v-model="candidateEditForm.email" type="email" placeholder="nama@email.com" />
          </label>
          <label>
            Nomor telepon
            <input v-model="candidateEditForm.phone" placeholder="+62..." />
          </label>
          <label>
            Lokasi
            <input v-model="candidateEditForm.location" placeholder="Kota domisili" />
          </label>
        </div>
        <footer class="modal-actions">
          <button class="secondary-button" type="button" @click="showCandidateEdit = false">Batal</button>
          <button class="primary-button" type="submit" :disabled="busy || !candidateEditForm.display_name.trim()">
            Simpan Perubahan
          </button>
        </footer>
      </form>

      <form v-else-if="showCorrectionForm" class="modal-card correction-modal" @submit.prevent="saveCorrection">
        <header class="modal-header">
          <div><AlertTriangle :size="21" /><h2>Koreksi Penilaian</h2></div>
          <button class="icon-button" type="button" aria-label="Tutup" @click="showCorrectionForm = false">
            <X :size="17" />
          </button>
        </header>
        <p class="modal-intro">
          Koreksi untuk <b>{{ correctionForm.criterion?.requirement_name }}</b> akan disimpan sebagai catatan HR.
        </p>
        <label class="field">
          Penilaian yang benar
          <select v-model="correctionForm.correctedStatus">
            <option value="matched">Sesuai</option>
            <option value="partial">Sebagian sesuai</option>
            <option value="not_found">Bukti tidak ditemukan</option>
            <option value="contradictory">Bertentangan</option>
            <option value="manual_review">Perlu diperiksa</option>
          </select>
        </label>
        <label class="field">
          Alasan koreksi
          <textarea v-model="correctionForm.comment" required placeholder="Jelaskan bukti atau konteks yang perlu diperbaiki"></textarea>
        </label>
        <footer class="modal-actions">
          <button class="secondary-button" type="button" @click="showCorrectionForm = false">Batal</button>
          <button class="primary-button" type="submit" :disabled="busy || !correctionForm.comment">Simpan Koreksi</button>
        </footer>
      </form>

      <form v-else class="modal-card settings-modal" @submit.prevent="saveWorkspace">
        <header class="modal-header">
          <div><h2>Pengaturan Workspace</h2></div>
          <button class="icon-button" type="button" aria-label="Tutup" @click="settingsOpen = false">
            <X :size="17" />
          </button>
        </header>
        <p class="modal-intro">Pengaturan ini biasanya hanya perlu diubah oleh admin sistem.</p>
        <label class="field">
          Organization ID
          <input v-model.number="workspace.organizationId" type="number" min="1" required />
        </label>
        <label class="field">
          User ID
          <input v-model.number="workspace.userId" type="number" min="1" required />
        </label>
        <footer class="modal-actions">
          <button class="primary-button" type="submit">Simpan</button>
        </footer>
      </form>
    </div>
  </div>
</template>
