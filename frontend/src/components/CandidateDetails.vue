<template>
  <div className="drawer-overlay" @click="$emit('close')">
    <div className="drawer-content" @click.stop>
      <div className="drawer-header">
        <div style="display: flex; align-items: center; gap: 0.75rem;">
          <span :class="['fit-badge', candidate.fitStatus.toLowerCase()]">
            {{ candidate.fitStatus }} Match
          </span>
          <span style="font-size: 0.85rem; color: var(--text-muted);">
            CV Filename: {{ candidate.fileName }}
          </span>
        </div>
        <button className="drawer-close" @click="$emit('close')">
          <X :size="22" />
        </button>
      </div>

      <div className="drawer-body">
        <!-- Profile Meta -->
        <div className="profile-meta">
          <div className="profile-title">
            <h2>{{ candidate.name }}</h2>
            <div className="profile-contact">
              <span v-if="candidate.email && candidate.email !== 'Unknown'">
                <Mail :size="14" /> {{ candidate.email }}
              </span>
              <span v-if="candidate.phone && candidate.phone !== 'Unknown'">
                <Phone :size="14" /> {{ candidate.phone }}
              </span>
              <span>
                <Calendar :size="14" /> {{ candidate.experienceYears }} Years Exp
              </span>
            </div>
          </div>

          <div
            :class="['rating-circle', getScoreColorClass(candidate.overallScore)]"
            style="width: 64px; height: 64px; font-size: 1.4rem;"
          >
            {{ candidate.overallScore }}
          </div>
        </div>

        <!-- Score Section & SVG Gauge -->
        <div className="score-section">
          <div className="score-chart-container">
            <svg width="160" height="160" viewBox="0 0 160 160">
              <circle cx="80" cy="80" r="65" fill="none" stroke="rgba(255,255,255,0.03)" strokeWidth="12" />
              <circle
                cx="80"
                cy="80"
                r="65"
                fill="none"
                stroke="url(#vue-grad)"
                strokeWidth="12"
                :strokeDasharray="2 * Math.PI * 65"
                :strokeDashoffset="2 * Math.PI * 65 * (1 - candidate.overallScore / 100)"
                strokeLinecap="round"
                transform="rotate(-90 80 80)"
                style="transition: stroke-dashoffset 1s ease-out;"
              />
              <defs>
                <linearGradient id="vue-grad" x1="0%" y1="0%" x2="100%" y2="100%">
                  <stop offset="0%" stopColor="var(--primary)" />
                  <stop offset="100%" stopColor="var(--accent)" />
                </linearGradient>
              </defs>
              <text x="80" y="75" textAnchor="middle" fill="#fff" fontSize="26" fontWeight="bold" fontFamily="var(--font-title)">
                {{ candidate.overallScore }}
              </text>
              <text x="80" y="95" textAnchor="middle" fill="var(--text-secondary)" fontSize="10" fontWeight="600" letterSpacing="0.05em">
                OVERALL FIT
              </text>
            </svg>
          </div>

          <div className="score-bars">
            <div className="score-bar-group">
              <div className="score-bar-label">
                <span>Technical Skills Fit</span>
                <span style="font-weight: 600;">{{ candidate.scores.technical }}/100</span>
              </div>
              <div className="score-bar-bg">
                <div :class="['score-bar-fill', getScoreFillClass(candidate.scores.technical)]" :style="{ width: candidate.scores.technical + '%' }"></div>
              </div>
            </div>

            <div className="score-bar-group">
              <div className="score-bar-label">
                <span>Experience Relevance</span>
                <span style="font-weight: 600;">{{ candidate.scores.experience }}/100</span>
              </div>
              <div className="score-bar-bg">
                <div :class="['score-bar-fill', getScoreFillClass(candidate.scores.experience)]" :style="{ width: candidate.scores.experience + '%' }"></div>
              </div>
            </div>

            <div className="score-bar-group">
              <div className="score-bar-label">
                <span>Education Matching</span>
                <span style="font-weight: 600;">{{ candidate.scores.education }}/100</span>
              </div>
              <div className="score-bar-bg">
                <div :class="['score-bar-fill', getScoreFillClass(candidate.scores.education)]" :style="{ width: candidate.scores.education + '%' }"></div>
              </div>
            </div>
          </div>
        </div>

        <!-- Evaluation Summary -->
        <div className="glass-card" style="margin-bottom: 2.5rem; background-color: rgba(255, 255, 255, 0.015);">
          <h3 style="font-size: 1.1rem; margin-bottom: 0.75rem; color: #fff; display: flex; align-items: center; gap: 0.4rem;">
            <Award :size="18" style="color: var(--primary);" />
            AI Fit Evaluation Summary
          </h3>
          <p style="font-size: 0.9rem; color: var(--text-secondary); line-height: 1.6;">
            {{ candidate.justification }}
          </p>
        </div>

        <!-- Insights -->
        <div className="insights-grid">
          <div className="insight-card strengths">
            <h4>
              <Star :size="16" /> Key Strengths
            </h4>
            <ul className="insight-list">
              <li v-for="(s, i) in candidate.strengths" :key="i">{{ s }}</li>
              <li v-if="!candidate.strengths || candidate.strengths.length === 0">No strengths explicitly noted.</li>
            </ul>
          </div>

          <div className="insight-card flags">
            <h4>
              <ShieldAlert :size="16" /> Caution Areas / Gaps
            </h4>
            <ul className="insight-list">
              <li v-for="(rf, i) in candidate.redFlags" :key="i">{{ rf }}</li>
              <li v-if="!candidate.redFlags || candidate.redFlags.length === 0">No red flags or notable warnings detected.</li>
            </ul>
          </div>
        </div>

        <!-- Skill Analysis -->
        <div style="margin-bottom: 2.5rem;">
          <h3 style="font-size: 1.1rem; margin-bottom: 1rem; color: #fff; display: flex; align-items: center; gap: 0.5rem;">
            <FileText :size="18" style="color: var(--primary);" /> Skill Match Analysis
          </h3>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 1.5rem;">
            <div>
              <div style="font-size: 0.85rem; font-weight: 600; color: var(--excellent); margin-bottom: 0.5rem;">Matched Skills</div>
              <div style="display: flex; flex-wrap: wrap; gap: 0.4rem;">
                <span
                  v-for="(s, i) in candidate.skillsMatched"
                  :key="i"
                  style="font-size: 0.8rem; padding: 0.25rem 0.6rem; border: 1px solid rgba(16, 185, 129, 0.2); background-color: rgba(16, 185, 129, 0.05); color: #6ee7b7; border-radius: 6px;"
                >
                  {{ s }}
                </span>
                <span v-if="!candidate.skillsMatched || candidate.skillsMatched.length === 0" style="font-size: 0.85rem; color: var(--text-muted);">None matched</span>
              </div>
            </div>

            <div>
              <div style="font-size: 0.85rem; font-weight: 600; color: var(--unsuitable); margin-bottom: 0.5rem;">Missing Target Skills</div>
              <div style="display: flex; flex-wrap: wrap; gap: 0.4rem;">
                <span
                  v-for="(s, i) in candidate.skillsMissing"
                  :key="i"
                  style="font-size: 0.8rem; padding: 0.25rem 0.6rem; border: 1px solid rgba(239, 68, 68, 0.2); background-color: rgba(239, 68, 68, 0.05); color: #fca5a5; border-radius: 6px;"
                >
                  {{ s }}
                </span>
                <span v-if="!candidate.skillsMissing || candidate.skillsMissing.length === 0" style="font-size: 0.85rem; color: #10b981; display: inline-flex; align-items: center; gap: 0.25rem;">
                  <CheckCircle :size="14"/> All skills covered
                </span>
              </div>
            </div>
          </div>
        </div>

        <!-- Timeline -->
        <div>
          <h3 style="font-size: 1.1rem; margin-bottom: 1.25rem; color: #fff; display: flex; align-items: center; gap: 0.5rem;">
            <Calendar :size="18" style="color: var(--primary);" /> Career Timeline
          </h3>
          <div className="timeline-list">
            <div className="timeline-item" v-for="(item, index) in candidate.timeline" :key="index">
              <div className="timeline-header">
                <span className="timeline-role">{{ item.role }}</span>
                <span className="timeline-duration">{{ item.duration }}</span>
              </div>
              <div className="timeline-company">{{ item.company }}</div>
              <p className="timeline-desc">{{ item.description }}</p>
            </div>
            <p v-if="!candidate.timeline || candidate.timeline.length === 0" style="color: var(--text-muted); font-size: 0.85rem;">
              No professional timeline parsed.
            </p>
          </div>
        </div>

        <!-- Education -->
        <div style="margin-bottom: 2.5rem;">
          <h3 style="font-size: 1.1rem; margin-bottom: 1rem; color: #fff; display: flex; align-items: center; gap: 0.5rem;">
            <Award :size="18" style="color: var(--primary);" /> Education
          </h3>
          <div style="display: flex; flex-direction: column; gap: 0.75rem;">
            <div v-for="(edu, idx) in candidate.education" :key="idx" style="padding: 0.75rem 1rem; border: 1px solid var(--border-color); border-radius: 8px; background-color: rgba(255,255,255,0.01);">
              <div style="display: flex; justify-content: space-between; font-weight: 600; font-size: 0.9rem; margin-bottom: 0.25rem;">
                <span>{{ edu.degree }}</span>
                <span style="font-size: 0.8rem; color: var(--text-muted);">{{ edu.year }}</span>
              </div>
              <div style="font-size: 0.85rem; color: var(--accent);">{{ edu.school }}</div>
            </div>
            <p v-if="!candidate.education || candidate.education.length === 0" style="color: var(--text-muted); font-size: 0.85rem;">
              No education history parsed.
            </p>
          </div>
        </div>

        <!-- Interview Planner -->
        <div className="interview-section">
          <h3 style="font-size: 1.1rem; margin-bottom: 0.5rem; color: #fff;">
            AI Interview Planner Guide
          </h3>
          <p style="font-size: 0.85rem; color: var(--text-secondary); margin-bottom: 1rem; border-bottom: 1px solid rgba(255,255,255,0.05); padding-bottom: 0.75rem;">
            Tailored questions generated by Gemini AI to drill down into this candidate's specific resume details, experience gaps, or possible red flags.
          </p>

          <div>
            <div className="interview-question-card" v-for="(q, idx) in candidate.interviewQuestions" :key="idx">
              <div className="question-text">
                <span style="color: var(--primary); font-weight: bold;">Q{{ idx + 1 }}.</span>
                <span>{{ q.question }}</span>
              </div>
              <div className="question-meta">
                <strong>Focus:</strong> {{ q.purpose }}
              </div>
              <div className="question-target">
                <strong>Listen for:</strong> {{ q.targetAnswer }}
              </div>
            </div>
            <p v-if="!candidate.interviewQuestions || candidate.interviewQuestions.length === 0" style="color: var(--text-muted); font-size: 0.85rem;">
              No personalized interview questions generated.
            </p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { X, Mail, Phone, Calendar, Star, ShieldAlert, Award, FileText, CheckCircle } from '@lucide/vue';

defineProps({
  candidate: {
    type: Object,
    required: true,
  },
});

defineEmits(['close']);

const getScoreColorClass = (score) => {
  if (score >= 85) return 'high';
  if (score >= 70) return 'medium';
  if (score >= 50) return 'average';
  return 'low';
};

const getScoreFillClass = (score) => {
  if (score >= 85) return 'fill-excellent';
  if (score >= 70) return 'fill-good';
  if (score >= 50) return 'fill-potential';
  return 'fill-primary';
};
</script>
