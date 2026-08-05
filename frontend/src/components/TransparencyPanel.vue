<template>
  <section class="transparency-panel">
    <div class="section-heading">
      <div>
        <h2>Alasan di balik skor</h2>
        <p>Setiap penilaian ditautkan ke bagian CV yang menjadi bukti.</p>
      </div>
    </div>

    <div v-if="run.criteria?.length" class="criteria-accordion">
      <details v-for="criterion in run.criteria" :key="criterion.id">
        <summary>
          <span>
            <b>{{ criterion.requirement_name }}</b>
            <small>
              {{ matchLabel(criterion.match_status) }} ·
              {{ dimensionLabel(criterion.score_dimension) }} ·
              Bobot {{ Math.round(Number(criterion.weight)) }}%
            </small>
          </span>
          <strong>{{ Math.round(Number(criterion.normalized_score)) }}</strong>
        </summary>
        <div class="criterion-detail">
          <MarkdownContent class="criterion-reason" :content="criterion.reason" />
          <div v-if="criterion.missing_information?.length" class="missing-information">
            <b>Informasi yang belum tersedia</b>
            <span>{{ criterion.missing_information.join(', ') }}</span>
          </div>
          <div v-if="criterion.evidence?.length" class="evidence-list">
            <blockquote v-for="evidence in criterion.evidence" :key="evidence.id">
              <MarkdownContent
                class="evidence-quote"
                :content="evidence.quoted_text || 'Kutipan telah disembunyikan.'"
              />
              <footer>
                Halaman {{ evidence.source_page }} · {{ evidence.section }} ·
                {{ evidence.evidence_type }} · {{ strengthLabel(evidence.strength) }}
              </footer>
            </blockquote>
          </div>
          <p v-else class="empty-copy">Tidak ada bukti yang cukup pada CV untuk kriteria ini.</p>
          <button class="text-action" type="button" @click="$emit('correct', criterion)">
            <MessageSquareText :size="15" /> Koreksi penilaian
          </button>
        </div>
      </details>
    </div>

    <section v-if="summary" class="recruiter-brief">
      <div class="section-heading">
        <div>
          <h2>Ringkasan recruiter</h2>
          <MarkdownContent class="recruiter-explanation" :content="summary.decision_explanation" />
        </div>
      </div>

      <div v-if="categoryScores.length" class="category-score-list">
        <div v-for="category in categoryScores" :key="category.key">
          <span>{{ dimensionLabel(category.key) }}</span>
          <div class="score-track"><i :style="{ width: `${category.value}%` }"></i></div>
          <b>{{ category.value }}</b>
        </div>
      </div>

      <div class="recruiter-brief-grid">
        <div v-if="summary.strong_matches?.length" class="brief-group positive-list">
          <h3><CircleCheck :size="17" /> Kecocokan kuat</h3>
          <ul>
            <li v-for="item in summary.strong_matches" :key="item.requirement_id">
              <b>{{ item.requirement }}</b>
              <MarkdownContent
                class="brief-evidence"
                :content="item.evidence || 'Bukti telah disembunyikan.'"
              />
            </li>
          </ul>
        </div>
        <div v-if="summary.gaps?.length" class="brief-group warning-list">
          <h3><TriangleAlert :size="17" /> Bagian yang perlu ditinjau</h3>
          <ul>
            <li v-for="item in summary.gaps" :key="item.requirement_id">
              <b>{{ item.requirement }}</b>
              <span>{{ matchLabel(item.status) }}</span>
              <MarkdownContent v-if="item.evidence" class="brief-evidence" :content="item.evidence" />
            </li>
          </ul>
        </div>
        <div v-if="summary.unknowns?.length" class="brief-group unknown-list">
          <h3><CircleHelp :size="17" /> Informasi yang belum diketahui</h3>
          <ul>
            <li v-for="item in summary.unknowns" :key="item">
              <MarkdownContent :content="item" />
            </li>
          </ul>
        </div>
        <div v-if="summary.interview_questions?.length" class="brief-group question-list">
          <h3><ListChecks :size="17" /> Pertanyaan wawancara</h3>
          <ol>
            <li v-for="item in summary.interview_questions" :key="item">
              <MarkdownContent :content="item" />
            </li>
          </ol>
        </div>
      </div>
    </section>

    <details class="technical-disclosure">
      <summary>Detail teknis proses</summary>
      <dl>
        <div><dt>Versi kriteria</dt><dd>{{ run.requirement_version }}</dd></div>
        <div><dt>Model pemahaman</dt><dd>{{ run.embedding_model }}</dd></div>
        <div><dt>Model penilai</dt><dd>{{ run.evaluator_model }}</dd></div>
        <div><dt>Versi perhitungan</dt><dd>{{ run.scoring_version }}</dd></div>
        <div><dt>Validasi evidence</dt><dd>{{ criticLabel }}</dd></div>
        <div><dt>Versi critic</dt><dd>{{ run.critic_version || 'Belum tersedia' }}</dd></div>
        <div><dt>Profil bobot</dt><dd>{{ dimensionLabel(run.scoring_profile) }}</dd></div>
        <div
          v-for="factor in confidenceFactors"
          :key="factor.key"
        >
          <dt>{{ factor.label }}</dt><dd>{{ factor.value }}%</dd>
        </div>
      </dl>
    </details>
  </section>
</template>

<script setup>
import {
  CircleCheck,
  CircleHelp,
  ListChecks,
  MessageSquareText,
  TriangleAlert,
} from '@lucide/vue';
import { computed } from 'vue';
import MarkdownContent from './AsyncMarkdownContent.js';

const props = defineProps({
  run: { type: Object, required: true },
});

const summary = computed(() => props.run.recruiter_summary || null);
const categoryScores = computed(() => Object.entries(summary.value?.category_scores || {}).map(
  ([key, value]) => ({ key, value: Math.round(Number(value || 0)) }),
));
const criticLabel = computed(() => ({
  passed: 'Lulus tanpa revisi',
  revision_applied: 'Lulus setelah revisi',
  manual_review_required: 'Perlu pemeriksaan HR',
  not_supported: 'Belum dijalankan',
}[props.run.evidence_critic?.status] || 'Belum tersedia'));

defineEmits(['correct']);

const labels = {
  matched: 'Bukti kuat ditemukan',
  partial: 'Sebagian bukti ditemukan',
  not_found: 'Bukti belum ditemukan',
  contradictory: 'Ada informasi yang bertentangan',
  manual_review: 'Perlu diperiksa HR',
};

function matchLabel(status) {
  return labels[status] || 'Belum dinilai';
}

const dimensionLabels = {
  software_engineering: 'Software Engineering',
  project_management: 'Project Management',
  machine_learning: 'Machine Learning',
  general: 'General',
  skills: 'Keahlian',
  experience: 'Pengalaman',
  architecture: 'Arsitektur',
  achievement: 'Dampak',
  domain: 'Domain',
  education: 'Pendidikan',
  project_delivery: 'Project delivery',
  stakeholder_management: 'Stakeholder',
  leadership: 'Leadership',
  planning: 'Planning',
  risk_management: 'Risk management',
  ml_engineering: 'ML engineering',
  production_ml: 'Production ML',
  responsibility: 'Tanggung jawab',
  eligibility_only: 'Syarat minimum',
  other: 'Lainnya',
};

const factorLabels = {
  evidence_coverage: 'Cakupan bukti',
  evidence_quality: 'Kualitas bukti',
  date_clarity: 'Kejelasan tanggal',
  consistency: 'Konsistensi data',
  impact_clarity: 'Kejelasan dampak',
  information_completeness: 'Kelengkapan informasi',
};

const confidenceFactors = computed(() => Object.entries(props.run.confidence_details?.factors || {}).map(
  ([key, value]) => ({
    key,
    label: factorLabels[key] || key,
    value: Math.round(Number(value || 0)),
  }),
));

function dimensionLabel(value) {
  return dimensionLabels[value] || value || 'Belum tersedia';
}

function strengthLabel(value) {
  return { weak: 'Bukti lemah', moderate: 'Bukti sedang', strong: 'Bukti kuat' }[value] || value;
}
</script>
