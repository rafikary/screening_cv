<template>
  <section class="score-summary">
    <div class="score-number">
      <strong>{{ score }}</strong>
      <span>dari 100</span>
    </div>
    <div class="score-copy">
      <span :class="['status-badge', recommendationTone]">{{ recommendationLabel }}</span>
      <h2>{{ headline }}</h2>
      <p>
        Tingkat keyakinan sistem {{ confidenceLabel.toLowerCase() }}
        <template v-if="run.confidence_score != null">({{ roundedConfidence }}%)</template>.
        Keputusan akhir tetap berada pada HR.
      </p>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue';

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

const score = computed(() => props.run.final_score == null ? '-' : Math.round(Number(props.run.final_score)));
const roundedConfidence = computed(() => Math.round(Number(props.run.confidence_score || 0)));
const recommendationLabel = computed(() => recommendations[props.run.recommendation]?.[0] || 'Menunggu hasil');
const headline = computed(() => recommendations[props.run.recommendation]?.[1] || 'Pencocokan kandidat sedang diproses.');
const recommendationTone = computed(() => recommendations[props.run.recommendation]?.[2] || 'info');
const confidenceLabel = computed(() => confidence[props.run.confidence_level] || 'Belum tersedia');
</script>
