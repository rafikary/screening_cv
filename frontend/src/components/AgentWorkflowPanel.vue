<template>
  <section class="agent-workflow-panel">
    <div class="section-heading horizontal-heading">
      <div>
        <h2>Alur Analisis AI</h2>
        <p>Setiap tahap memakai data CV dan bukti yang sama sebelum hasil diperiksa HR.</p>
      </div>
      <span :class="['status-badge', workflowTone]">{{ workflowLabel }}</span>
    </div>

    <ol class="workflow-stages" aria-label="Tahapan screening kandidat">
      <li v-for="stage in stages" :key="stage.key" :class="stage.status">
        <span>
          <Check v-if="stage.status === 'completed'" :size="14" />
          <LoaderCircle v-else-if="stage.status === 'running'" :size="14" />
          <AlertTriangle v-else-if="['failed', 'needs_review'].includes(stage.status)" :size="14" />
          <Circle v-else :size="11" />
        </span>
        <b>{{ stage.label }}</b>
      </li>
    </ol>

    <details class="workflow-disclosure">
      <summary>
        <span><Network :size="17" /> Lihat agent, RAG, dan validasi bukti</span>
        <small>{{ processedAgents }}/6 specialist diproses</small>
      </summary>

      <div class="orchestrator-row">
        <span class="workflow-icon"><Sparkles :size="18" /></span>
        <div class="orchestrator-copy">
          <b>Main Orchestrator</b>
          <MarkdownContent class="orchestrator-reason" :content="orchestratorSummary" />
        </div>
        <code>{{ run?.orchestrator_version || 'menunggu' }}</code>
      </div>

      <div class="agent-list">
        <article v-for="agent in agents" :key="agent.key" class="agent-row">
          <span :class="['agent-state', agent.status]">
            <Check v-if="agent.status === 'completed'" :size="14" />
            <LoaderCircle v-else-if="agent.status === 'running'" :size="14" />
            <AlertTriangle v-else-if="agent.status === 'needs_review'" :size="14" />
            <Minus v-else-if="['not_applicable', 'unavailable'].includes(agent.status)" :size="14" />
            <Circle v-else :size="11" />
          </span>
          <span class="agent-copy">
            <b>{{ agent.label }}</b>
            <small>{{ agentSummary(agent) }}</small>
            <span v-if="analysisHighlights(agent).length" class="analysis-highlights">
              <i v-for="item in analysisHighlights(agent)" :key="item">{{ item }}</i>
            </span>
          </span>
          <span class="agent-result">
            <strong v-if="agent.averageScore != null">{{ agent.averageScore }}</strong>
            <small>{{ agentStatusLabel(agent.status) }}</small>
          </span>
        </article>
      </div>

      <div class="workflow-audit-grid">
        <section>
          <header><Database :size="17" /><b>RAG Engine</b></header>
          <p>{{ rag.evidenceCount }} bukti ditemukan untuk {{ rag.criterionCount }} kriteria.</p>
          <dl>
            <div><dt>Dense retrieval</dt><dd>{{ rag.denseCount }}</dd></div>
            <div><dt>Keyword retrieval</dt><dd>{{ rag.keywordCount }}</dd></div>
            <div><dt>Dipilih evaluator</dt><dd>{{ rag.selectedCount }}</dd></div>
            <div><dt>Bukti kuat</dt><dd>{{ rag.strongCount }}</dd></div>
          </dl>
          <small>{{ rag.embeddingModel || 'Model embedding menunggu' }} · {{ rag.retrievalVersion || 'retrieval menunggu' }}</small>
        </section>

        <section>
          <header><ShieldCheck :size="17" /><b>Evidence Critic</b></header>
          <p>{{ criticSummary }}</p>
          <dl>
            <div><dt>Temuan awal</dt><dd>{{ critic.initial_issue_count || 0 }}</dd></div>
            <div><dt>Direvisi</dt><dd>{{ critic.revision_count || 0 }}</dd></div>
            <div><dt>Belum selesai</dt><dd>{{ critic.unresolved_issue_count || 0 }}</dd></div>
          </dl>
          <small>{{ run?.critic_version || 'Versi critic menunggu' }}</small>
        </section>

        <section>
          <header><FileSearch :size="17" /><b>Kualitas Data CV</b></header>
          <p>{{ profileQualitySummary }}</p>
          <dl>
            <div><dt>Kualitas parsing</dt><dd>{{ percent(documentDetail?.parse_quality_score || parsedDocument?.parse_quality_score) }}</dd></div>
            <div><dt>Kualitas profil</dt><dd>{{ percent(profile?.extraction_quality_score) }}</dd></div>
            <div><dt>Bagian dikenali</dt><dd>{{ parsedDocument?.sections?.length || 0 }}</dd></div>
            <div><dt>OCR</dt><dd>{{ documentDetail?.ocr_used ? 'Ya' : 'Tidak' }}</dd></div>
          </dl>
          <small>{{ documentDetail?.parser_provider || 'Parser menunggu' }} · {{ profile?.extraction_model || 'Ekstraksi menunggu' }}</small>
        </section>
      </div>

      <p class="career-guardrail">
        <ShieldCheck :size="15" /> Analisis konsistensi karier hanya memberi konteks netral. Jeda kerja tidak mengurangi skor atau rekomendasi.
      </p>
    </details>
  </section>
</template>

<script setup>
import {
  AlertTriangle,
  Check,
  Circle,
  Database,
  FileSearch,
  LoaderCircle,
  Minus,
  Network,
  ShieldCheck,
  Sparkles,
} from '@lucide/vue';
import { computed } from 'vue';
import MarkdownContent from './AsyncMarkdownContent.js';
import { buildAgentWorkflow, buildPipelineStages, buildRagSummary } from '../screening-workflow';

const props = defineProps({
  documentStatus: { type: Object, default: null },
  documentDetail: { type: Object, default: null },
  parsedDocument: { type: Object, default: null },
  profile: { type: Object, default: null },
  smartMapping: { type: Object, default: null },
  run: { type: Object, default: null },
});

const stages = computed(() => buildPipelineStages(props));
const agents = computed(() => buildAgentWorkflow(props.run));
const rag = computed(() => buildRagSummary(props.run));
const critic = computed(() => props.run?.evidence_critic || {});
const processedAgents = computed(() => agents.value.filter((agent) => (
  ['completed', 'needs_review', 'not_applicable', 'unavailable'].includes(agent.status)
)).length);
const workflowTone = computed(() => {
  if (props.run?.status === 'failed') return 'negative';
  if (props.run?.status === 'manual_review') return 'warning';
  if (props.run?.status === 'completed') return 'positive';
  return 'info';
});
const workflowLabel = computed(() => ({
  completed: 'Analisis selesai',
  manual_review: 'Perlu pemeriksaan HR',
  failed: 'Proses terhenti',
  processing: 'Sedang dianalisis',
  queued: 'Menunggu analisis',
}[props.run?.status] || 'Menyiapkan data'));
const orchestratorSummary = computed(() => (
  props.run?.orchestration_details?.reason
  || (props.run ? 'Menggabungkan penilaian specialist menjadi rekomendasi terjaga.' : 'Menunggu CV siap dan posisi dipetakan.')
));
const criticSummary = computed(() => ({
  passed: 'Semua penilaian lolos validasi bukti.',
  revision_applied: 'Penilaian specialist diperbaiki setelah kritik bukti.',
  manual_review_required: 'Ada temuan yang perlu diputuskan HR.',
  not_supported: 'Critic tidak tersedia untuk run ini.',
}[critic.value.status] || 'Menunggu hasil penilaian specialist.'));
const profileQualitySummary = computed(() => {
  if (!props.profile) return 'Profil terstruktur sedang disusun dari CV.';
  if (props.profile.manual_review_reasons?.length) {
    return `${props.profile.manual_review_reasons.length} bagian perlu diperiksa HR.`;
  }
  return 'Parser dan ekstraktor profil menyelesaikan pemeriksaan kualitas.';
});

function percent(value) {
  if (value == null) return '-';
  const number = Number(value);
  return `${Math.round(number <= 1 ? number * 100 : number)}%`;
}

function agentStatusLabel(status) {
  return {
    completed: 'Selesai',
    running: 'Berjalan',
    needs_review: 'Perlu ditinjau',
    not_applicable: 'Tidak dibutuhkan',
    unavailable: 'Tidak tersedia',
    waiting: 'Menunggu',
  }[status] || status;
}

function agentSummary(agent) {
  if (agent.advisory) return 'Konteks karier saja, tidak memengaruhi skor.';
  if (agent.status === 'not_applicable') return 'Posisi ini tidak memiliki kriteria terkait.';
  if (!agent.assessmentCount) return 'Menunggu kriteria dan bukti.';
  return `${agent.assessmentCount} kriteria dianalisis${agent.version ? ` · ${agent.version}` : ''}`;
}

function analysisHighlights(agent) {
  const analysis = agent.analysis || {};
  const items = [];
  if (analysis.evidence_level != null) items.push(`Level bukti ${analysis.evidence_level}/5`);
  if (analysis.professional_usage_months != null) items.push(`${analysis.professional_usage_months} bulan penggunaan`);
  if (analysis.relevant_experience_months != null) items.push(`${analysis.relevant_experience_months} bulan relevan`);
  if (analysis.contribution_level) items.push(`Kontribusi: ${humanize(analysis.contribution_level)}`);
  if (analysis.qualification_path) items.push(`Jalur: ${humanize(analysis.qualification_path)}`);
  if (analysis.highest_evidence_level != null) items.push(`Dampak ${analysis.highest_evidence_level}/5`);
  if (analysis.concepts?.length) items.push(`${analysis.concepts.length} konsep domain`);
  if (analysis.progression_signal) items.push(`Pola: ${humanize(analysis.progression_signal)}`);
  if (analysis.observations?.length) items.push(`${analysis.observations.length} observasi netral`);
  return items.slice(0, 3);
}

function humanize(value) {
  return String(value).replaceAll('_', ' ');
}
</script>
