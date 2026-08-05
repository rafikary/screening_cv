<template>
  <section class="score-summary">
    <div class="score-number">
      <strong>{{ score }}</strong>
      <span>daya saing dari 100</span>
    </div>
    <div class="score-copy">
      <span :class="['status-badge', recommendationTone]">{{ recommendationLabel }}</span>
      <h2>{{ headline }}</h2>
      <p>
        Skor daya saing membandingkan kandidat dengan profil ideal posisi.
        Keputusan akhir tetap berada pada HR.
      </p>
    </div>
    <div class="score-breakdown">
      <div>
        <span>Skill yang cocok</span>
        <b class="info">{{ skillCoverageLabel }}</b>
        <small>{{ skillCoverageSummary }}</small>
      </div>
      <div>
        <span>Keyakinan hasil</span>
        <b>{{ roundedConfidence }}%</b>
        <small>{{ confidenceLabel }}</small>
      </div>
      <div>
        <span>Profil penilaian</span>
        <b>{{ scoringProfileLabel }}</b>
        <small>Bobot disesuaikan dengan jenis role</small>
      </div>
    </div>
    <div v-if="run.critical_missing?.length" class="eligibility-note negative">
      <b>Bagian penting belum ditemukan</b>
      <span>{{ run.critical_missing.join(', ') }}</span>
    </div>
    <div v-else-if="run.unclear_requirements?.length" class="eligibility-note warning">
      <b>Perlu konfirmasi HR</b>
      <span>{{ run.unclear_requirements.join(', ') }}</span>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue';
import { buildSkillCoverage } from '../screening-workflow.js';

const props = defineProps({
  run: { type: Object, required: true },
});

const recommendations = {
  strong_match: ['Sangat sesuai', 'Kandidat sangat dekat dengan kebutuhan posisi.', 'positive'],
  good_match: ['Sesuai', 'Kandidat memenuhi sebagian besar kebutuhan posisi.', 'positive'],
  possible_match: ['Perlu dipertimbangkan', 'Ada kecocokan, tetapi beberapa bagian perlu diperiksa.', 'warning'],
  low_match: ['Kurang sesuai', 'Banyak kebutuhan posisi belum memiliki bukti yang cukup.', 'negative'],
  manual_review: ['Perlu diperiksa', 'Sistem membutuhkan pemeriksaan HR sebelum menyimpulkan.', 'warning'],
};

const confidence = {
  high: 'Tinggi',
  medium: 'Sedang',
  low: 'Rendah',
  manual_review_required: 'Perlu pemeriksaan',
};

const scoringProfiles = {
  software_engineering: 'Software Engineering',
  project_management: 'Project Management',
  machine_learning: 'Machine Learning',
  general: 'General',
};

const score = computed(() => {
  const value = props.run.competitiveness_score ?? props.run.final_score;
  return value == null ? '-' : Math.round(Number(value));
});
const roundedConfidence = computed(() => Math.round(Number(props.run.confidence_score || 0)));
const recommendationLabel = computed(() => recommendations[props.run.recommendation]?.[0] || 'Menunggu hasil');
const headline = computed(() => recommendations[props.run.recommendation]?.[1] || 'Pencocokan kandidat sedang diproses.');
const recommendationTone = computed(() => recommendations[props.run.recommendation]?.[2] || 'info');
const confidenceLabel = computed(() => confidence[props.run.confidence_level] || 'Belum tersedia');
const skillCoverage = computed(() => buildSkillCoverage(props.run));
const skillCoverageLabel = computed(() => {
  if (!skillCoverage.value.total) return '-';
  return `${skillCoverage.value.matched}/${skillCoverage.value.total}`;
});
const skillCoverageSummary = computed(() => {
  if (!skillCoverage.value.total) return 'Lowongan belum memiliki skill khusus.';
  return `${skillCoverage.value.matched} dari ${skillCoverage.value.total} skill lowongan ditemukan pada profil kandidat`;
});
const scoringProfileLabel = computed(() => scoringProfiles[props.run.scoring_profile] || 'Belum tersedia');
</script>
