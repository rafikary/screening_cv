<template>
  <div className="app-container">
    <!-- Sidebar Navigation -->
    <Sidebar :activeTab="activeTab" @select-tab="handleTabSelect" />

    <!-- Main Dashboard Area -->
    <main className="main-content">
      <!-- Error notification -->
      <div
        v-if="errorMessage"
        style="background-color: rgba(225, 29, 72, 0.1); border: 1px solid rgba(225, 29, 72, 0.2); border-radius: 8px; padding: 0.85rem 1rem; color: #f87171; display: flex; align-items: center; gap: 0.75rem; margin-bottom: 1.5rem; font-size: 0.9rem;"
      >
        <AlertCircle :size="18" />
        <span>{{ errorMessage }}</span>
      </div>

      <!-- TAB 1: DASHBOARD OVERVIEW -->
      <div v-if="activeTab === 'dashboard' && !selectedJob">
        <div className="dashboard-header">
          <div className="header-info">
            <h1>Talent Screening & Pipeline</h1>
            <p>Manage active job openings, review candidate qualifications, and analyze fit scores.</p>
          </div>
          <button className="btn btn-primary" @click="showJobModal = true">
            <Plus :size="16" /> Add Job Position
          </button>
        </div>

        <!-- Metrics Grid -->
        <div className="stats-grid">
          <div className="glass-card stat-card">
            <div className="stat-icon">
              <Briefcase :size="20" />
            </div>
            <div className="stat-info">
              <span className="stat-value">{{ jobs.length }}</span>
              <span className="stat-label">Open Positions</span>
            </div>
          </div>

          <div className="glass-card stat-card">
            <div className="stat-icon">
              <Users :size="20" />
            </div>
            <div className="stat-info">
              <span className="stat-value">{{ totalScreenedCount }}</span>
              <span className="stat-label">Total Screened</span>
            </div>
          </div>

          <div className="glass-card stat-card">
            <div className="stat-icon">
              <Sparkles :size="20" />
            </div>
            <div className="stat-info">
              <span className="stat-value">{{ excellentCount }}</span>
              <span className="stat-label">High Matches</span>
            </div>
          </div>

          <div className="glass-card stat-card">
            <div className="stat-icon">
              <TrendingUp :size="20" />
            </div>
            <div className="stat-info">
              <span className="stat-value" :style="{ color: avgScore >= 70 ? 'var(--excellent)' : 'var(--potential)' }">
                {{ avgScore }}%
              </span>
              <span className="stat-label">Avg Match Score</span>
            </div>
          </div>
        </div>

        <!-- AI Auto-Match Upload Hub -->
        <div className="section-title" style="margin-top: 2rem;">
          <h2>
            <Sparkles :size="18" style="color: var(--primary);" /> AI Auto-Match Upload Hub
          </h2>
          <span style="font-size: 0.82rem; color: var(--text-secondary);">
            Upload CVs here to automatically evaluate and match them against all active positions.
          </span>
        </div>

        <div v-if="jobs.length === 0" className="glass-card" style="padding: 2rem; text-align: center; margin-bottom: 2rem;">
          <Sparkles :size="30" style="color: var(--text-muted); margin-bottom: 0.75rem;" />
          <h3 style="font-size: 1rem; color: #fff;">Create a Job Position First</h3>
          <p style="color: var(--text-secondary); font-size: 0.82rem; margin-top: 0.25rem;">
            Before uploading and auto-matching CVs, you must create at least one job opening.
          </p>
        </div>
        <UploadZone v-else @upload-success="handleUploadSuccess" style="margin-bottom: 2rem;" />

        <!-- Job Openings Section -->
        <div className="section-title">
          <h2>
            <Briefcase :size="18" style="color: var(--primary);" /> Active Job Openings
          </h2>
          <span style="font-size: 0.82rem; color: var(--text-secondary);">
            Click a position to manage resumes and review candidates
          </span>
        </div>

        <div v-if="loadingJobs" style="padding: 3rem; text-align: center;">
          <div className="spinner" style="width: 24px; height: 24px; margin: 0 auto 1rem;"></div>
          <p style="color: var(--text-secondary); font-size: 0.85rem;">Loading job positions...</p>
        </div>

        <div v-else-if="jobs.length === 0" className="glass-card" style="padding: 3.5rem 2rem; text-align: center;">
          <Briefcase :size="36" style="color: var(--text-muted); margin-bottom: 1rem;" />
          <h3 style="font-size: 1.1rem; color: #fff;">No Job Openings</h3>
          <p style="color: var(--text-secondary); font-size: 0.88rem; margin-top: 0.35rem; margin-bottom: 1.5rem;">
            Create a new position to start screening candidate resumes.
          </p>
          <button className="btn btn-primary" @click="showJobModal = true">
            <Plus :size="16" /> Add Job Position
          </button>
        </div>

        <div v-else className="jobs-grid">
          <div
            v-for="job in jobs"
            :key="job.id"
            className="glass-card job-card"
            @click="selectJob(job)"
          >
            <div className="job-card-header">
              <span className="job-dept">{{ job.department }}</span>
              <button
                className="drawer-close"
                style="padding: 0.25rem;"
                @click.stop="handleDeleteJob(job.id)"
                title="Delete Job"
              >
                <Trash2 :size="15" style="color: #f87171;" />
              </button>
            </div>
            <div className="job-card-body">
              <h3>{{ job.title }}</h3>
              <p>{{ job.description || 'No description summary provided.' }}</p>
            </div>
            <div className="job-card-footer">
              <span className="candidate-count">
                <Users :size="14" /> {{ getJobCandidateCount(job.id) }} Candidates
              </span>
              <span style="font-size: 0.8rem; color: var(--primary); font-weight: 600; display: flex; align-items: center;">
                Review pool <ChevronRight :size="14" />
              </span>
            </div>
          </div>
        </div>

        <!-- Top Matches Quick Table -->
        <div className="section-title" style="margin-top: 3rem;">
          <h2>
            <Sparkles :size="18" style="color: var(--excellent);" /> Top Qualified Candidates
          </h2>
        </div>
        <div v-if="globalCandidates.length === 0" style="color: var(--text-secondary); font-size: 0.88rem;">
          No candidates uploaded yet.
        </div>
        <div v-else className="glass-card" style="padding: 0.25rem;">
          <div className="table-container">
            <table className="custom-table">
              <thead>
                <tr>
                  <th>Candidate</th>
                  <th>Best Match Position</th>
                  <th>Match Score</th>
                  <th>Status</th>
                  <th>Experience</th>
                  <th style="text-align: right;">Action</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="c in globalCandidates.slice(0, 5)" :key="c.id">
                  <td>
                    <div className="candidate-name-cell">
                      <span className="candidate-name">{{ c.name }}</span>
                      <span className="candidate-email">{{ c.email }}</span>
                    </div>
                  </td>
                  <td>
                    <span style="font-weight: 500; color: #cbd5e1;">{{ getJobTitle(c.jobId) }}</span>
                  </td>
                  <td>
                    <div style="display: flex; align-items: center; gap: 0.4rem;">
                      <span style="font-weight: 700; color: #fff;">{{ c.overallScore }}%</span>
                      <div className="score-bar-bg" style="width: 70px;">
                        <div className="score-bar-fill fill-primary" :style="{ width: c.overallScore + '%' }"></div>
                      </div>
                    </div>
                  </td>
                  <td>
                    <span :class="['fit-badge', c.fitStatus.toLowerCase()]">{{ c.fitStatus }}</span>
                  </td>
                  <td>{{ c.experienceYears }} Yrs</td>
                  <td style="text-align: right;">
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style="padding: 0.35rem 0.75rem; font-size: 0.8rem;"
                      @click="openCandidateFromGlobal(c)"
                    >
                      <Eye :size="14" /> Review
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- TAB 2: JOBS MANAGEMENT & SCREENING -->
      <div v-if="activeTab === 'jobs'">
        <div v-if="!selectedJob">
          <div className="dashboard-header">
            <div className="header-info">
              <h1>Job Positions</h1>
              <p>Manage job profiles and target candidate requirements.</p>
            </div>
            <button className="btn btn-primary" @click="showJobModal = true">
              <Plus :size="16" /> Add Job Position
            </button>
          </div>

          <div v-if="loadingJobs" style="padding: 3rem; text-align: center;">
            <div className="spinner" style="width: 24px; height: 24px; margin: 0 auto;"></div>
          </div>
          <div v-else className="jobs-grid">
            <div
              v-for="job in jobs"
              :key="job.id"
              className="glass-card job-card"
              @click="selectJob(job)"
            >
              <div className="job-card-header">
                <span className="job-dept">{{ job.department }}</span>
                <button
                  className="drawer-close"
                  style="padding: 0.25rem;"
                  @click.stop="handleDeleteJob(job.id)"
                >
                  <Trash2 :size="15" style="color: #f87171;" />
                </button>
              </div>
              <div className="job-card-body">
                <h3>{{ job.title }}</h3>
                <p>{{ job.description || 'No description summary.' }}</p>
              </div>
              <div className="job-card-footer">
                <span className="candidate-count">
                  <Users :size="14" /> {{ getJobCandidateCount(job.id) }} Candidates
                </span>
                <span style="font-size: 0.8rem; color: var(--primary); font-weight: 600; display: flex; align-items: center;">
                  Review pool <ChevronRight :size="14" />
                </span>
              </div>
            </div>
          </div>
        </div>

        <div v-else>
          <!-- Back button -->
          <div
            style="display: flex; align-items: center; gap: 0.4rem; color: var(--text-secondary); cursor: pointer; font-size: 0.85rem; margin-bottom: 1.25rem; font-weight: 500;"
            @click="selectedJob = null"
          >
            <ArrowLeft :size="15" /> Back to All Positions
          </div>

          <div className="dashboard-header" style="margin-bottom: 1.25rem;">
            <div className="header-info">
              <span className="job-dept" style="font-size: 0.75rem; padding: 0.2rem 0.5rem;">
                {{ selectedJob.department }}
              </span>
              <h1 style="margin-top: 0.35rem;">{{ selectedJob.title }}</h1>
            </div>
            <button className="btn btn-secondary btn-danger" @click="handleDeleteJob(selectedJob.id)">
              <Trash2 :size="15" /> Delete Position
            </button>
          </div>

          <!-- Evaluation criteria header -->
          <div className="glass-card" style="padding: 1.1rem; margin-bottom: 2rem; display: grid; grid-template-columns: 1fr 240px; gap: 1.5rem;">
            <div>
              <h3 style="font-size: 0.95rem; color: #fff; margin-bottom: 0.6rem; font-weight: 600;">Target Qualification Criteria</h3>
              <div style="display: flex; flex-wrap: wrap; gap: 0.35rem; margin-bottom: 0.75rem;">
                <span
                  v-for="(skill, idx) in selectedJob.requirements.skills"
                  :key="idx"
                  style="font-size: 0.78rem; background-color: rgba(255, 255, 255, 0.04); border: 1px solid var(--border-color); color: #cbd5e1; padding: 0.15rem 0.45rem; border-radius: 4px; font-weight: 500;"
                >
                  {{ skill }}
                </span>
                <span v-if="!selectedJob.requirements.skills || selectedJob.requirements.skills.length === 0" style="font-size: 0.82rem; color: var(--text-muted);">
                  No skills criteria specified.
                </span>
              </div>
              <p v-if="selectedJob.description" style="font-size: 0.82rem; color: var(--text-secondary); line-height: 1.45;">
                {{ selectedJob.description }}
              </p>
            </div>

            <div style="border-left: 1px solid var(--border-color); padding-left: 1.5rem; display: flex; flex-direction: column; gap: 0.6rem; justify-content: center;">
              <div style="font-size: 0.82rem;">
                <span style="color: var(--text-secondary);">Experience Target:</span>
                <strong style="display: block; font-size: 0.95rem; color: #fff; margin-top: 0.1rem;">
                  {{ selectedJob.requirements.experienceYears }}+ Years
                </strong>
              </div>
              <div style="font-size: 0.82rem;">
                <span style="color: var(--text-secondary);">Education Target:</span>
                <strong style="display: block; font-size: 0.95rem; color: #fff; text-overflow: ellipsis; overflow: hidden; white-space: nowrap; margin-top: 0.1rem;">
                  {{ selectedJob.requirements.education || 'Flexible' }}
                </strong>
              </div>
            </div>
          </div>

          <!-- Upload Dropzone -->
          <div className="section-title">
            <h2>Upload Candidate CVs</h2>
          </div>
          <UploadZone :jobId="selectedJob.id" @upload-success="handleUploadSuccess" />

          <!-- Candidate List Table -->
          <div className="section-title" style="margin-top: 2.5rem;">
            <h2>
              <Users :size="18" style="color: var(--primary);" /> Screened Candidates ({{ filteredJobCandidates.length }})
            </h2>
          </div>

          <!-- Filter & Search bar -->
          <div style="display: flex; gap: 0.85rem; margin-bottom: 1rem; align-items: center; justify-content: space-between;">
            <div style="display: flex; gap: 0.75rem; flex: 1; max-width: 450px;">
              <div style="position: relative; width: 100%;">
                <Search :size="15" style="position: absolute; left: 0.75rem; top: 50%; transform: translateY(-50%); color: var(--text-muted);" />
                <input
                  type="text"
                  className="form-control"
                  style="padding-left: 2.2rem; font-size: 0.85rem;"
                  placeholder="Search by candidate name or skills..."
                  v-model="searchQuery"
                />
              </div>
            </div>

            <div style="display: flex; gap: 0.6rem; align-items: center;">
              <Filter :size="15" style="color: var(--text-muted);" />
              <select className="form-control" style="width: 150px; padding: 0.45rem; font-size: 0.85rem;" v-model="statusFilter">
                <option value="All">All Statuses</option>
                <option value="Excellent">Excellent</option>
                <option value="Good">Good Match</option>
                <option value="Potential">Potential</option>
                <option value="Unsuitable">Unsuitable</option>
              </select>
            </div>
          </div>

          <div v-if="loadingCandidates" style="padding: 3rem; text-align: center;">
            <div className="spinner" style="width: 24px; height: 24px; margin: 0 auto;"></div>
          </div>

          <div v-else-if="filteredJobCandidates.length === 0" className="glass-card" style="padding: 3rem; text-align: center;">
            <Users :size="30" style="color: var(--text-muted); margin-bottom: 0.85rem;" />
            <p style="color: var(--text-secondary); font-size: 0.88rem;">No candidate records match your search.</p>
          </div>

          <div v-else className="glass-card" style="padding: 0.25rem;">
            <div className="table-container">
              <table className="custom-table">
                <thead>
                  <tr>
                    <th style="width: 40px;">Compare</th>
                    <th>Candidate</th>
                    <th>Score</th>
                    <th>Match Rating</th>
                    <th>Skills Match</th>
                    <th>Exp (Yrs)</th>
                    <th style="text-align: right;">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="c in filteredJobCandidates"
                    :key="c.id"
                    :style="{ backgroundColor: isCompared(c.id) ? 'rgba(79, 70, 229, 0.05)' : 'transparent' }"
                  >
                    <td>
                      <div
                        style="cursor: pointer; display: flex; align-items: center; justify-content: center;"
                        :style="{ color: isCompared(c.id) ? 'var(--primary)' : 'var(--text-muted)' }"
                        @click="toggleCompare(c)"
                      >
                        <CheckSquare v-if="isCompared(c.id)" :size="17" />
                        <Square v-else :size="17" />
                      </div>
                    </td>
                    <td>
                      <div className="candidate-name-cell">
                        <span className="candidate-name">{{ c.name }}</span>
                        <span className="candidate-email">{{ c.email }}</span>
                      </div>
                    </td>
                    <td>
                      <div style="display: flex; align-items: center; gap: 0.4rem;">
                        <span style="font-weight: 700; color: #fff;">{{ c.overallScore }}%</span>
                        <div className="score-bar-bg" style="width: 60px;">
                          <div className="score-bar-fill fill-primary" :style="{ width: c.overallScore + '%' }"></div>
                        </div>
                      </div>
                    </td>
                    <td>
                      <span :class="['fit-badge', c.fitStatus.toLowerCase()]">{{ c.fitStatus }}</span>
                    </td>
                    <td>
                      <span style="font-size: 0.82rem;" :style="{ color: getSkillsMatchPercent(c) >= 75 ? 'var(--excellent)' : 'var(--potential)' }">
                        {{ c.skillsMatched ? c.skillsMatched.length : 0 }}/{{ selectedJob.requirements.skills.length }}
                      </span>
                    </td>
                    <td>{{ c.experienceYears }} Yrs</td>
                    <td style="text-align: right;">
                      <div style="display: inline-flex; gap: 0.4rem;">
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style="padding: 0.35rem 0.7rem; font-size: 0.78rem;"
                          @click="activeCandidate = c"
                        >
                          <Eye :size="13" /> Review
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-danger"
                          style="padding: 0.35rem 0.7rem; font-size: 0.78rem;"
                          @click="handleDeleteCandidate(c.id)"
                        >
                          <Trash2 :size="13" />
                        </button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <!-- TAB 3: CANDIDATE POOL -->
      <div v-if="activeTab === 'candidates'">
        <div className="dashboard-header">
          <div className="header-info">
            <h1>Candidate Pool</h1>
            <p>Database of all screened candidate profiles across positions.</p>
          </div>
        </div>

        <div style="display: flex; gap: 0.85rem; margin-bottom: 1.25rem; align-items: center; justify-content: space-between;">
          <div style="display: flex; gap: 0.75rem; flex: 1; max-width: 450px;">
            <div style="position: relative; width: 100%;">
              <Search :size="15" style="position: absolute; left: 0.75rem; top: 50%; transform: translateY(-50%); color: var(--text-muted);" />
              <input
                type="text"
                className="form-control"
                style="padding-left: 2.2rem; font-size: 0.85rem;"
                placeholder="Search candidate profiles by name..."
                v-model="searchQuery"
              />
            </div>
          </div>
        </div>

        <div v-if="globalCandidates.length === 0" className="glass-card" style="padding: 3.5rem 2rem; text-align: center;">
          <Users :size="36" style="color: var(--text-muted); margin-bottom: 1rem;" />
          <h3 style="font-size: 1.1rem; color: #fff;">No Candidate Records</h3>
          <p style="color: var(--text-secondary); font-size: 0.88rem; margin-top: 0.35rem;">
            Upload CVs within a job position to populate candidate records.
          </p>
        </div>

        <div v-else className="glass-card" style="padding: 0.25rem;">
          <div className="table-container">
            <table className="custom-table">
              <thead>
                <tr>
                  <th>Candidate</th>
                  <th>Target Position</th>
                  <th>Match Score</th>
                  <th>Status</th>
                  <th>Years Exp</th>
                  <th>Screening Date</th>
                  <th style="text-align: right;">Actions</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="c in filteredGlobalCandidates"
                  :key="c.id"
                >
                  <td>
                    <div className="candidate-name-cell">
                      <span className="candidate-name">{{ c.name }}</span>
                      <span className="candidate-email">{{ c.email }}</span>
                    </div>
                  </td>
                  <td>
                    <span style="font-weight: 500; color: #cbd5e1;">{{ getJobTitle(c.jobId) }}</span>
                  </td>
                  <td>
                    <div style="display: flex; align-items: center; gap: 0.4rem;">
                      <span style="font-weight: 700; color: #fff;">{{ c.overallScore }}%</span>
                      <div className="score-bar-bg" style="width: 60px;">
                        <div className="score-bar-fill fill-primary" :style="{ width: c.overallScore + '%' }"></div>
                      </div>
                    </div>
                  </td>
                  <td>
                    <span :class="['fit-badge', c.fitStatus.toLowerCase()]">{{ c.fitStatus }}</span>
                  </td>
                  <td>{{ c.experienceYears }} Yrs</td>
                  <td>{{ new Date(c.createdAt).toLocaleDateString() }}</td>
                  <td style="text-align: right;">
                    <div style="display: inline-flex; gap: 0.4rem;">
                      <button
                        type="button"
                        className="btn btn-secondary"
                        style="padding: 0.35rem 0.7rem; font-size: 0.78rem;"
                        @click="openCandidateFromGlobal(c)"
                      >
                        <Eye :size="13" /> Review
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-danger"
                        style="padding: 0.35rem 0.7rem; font-size: 0.78rem;"
                        @click="handleDeleteCandidate(c.id)"
                      >
                        <Trash2 :size="13" />
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </main>

    <!-- Floating Compare Bar -->
    <div v-if="compareList.length > 0" className="compare-bar">
      <div className="compare-info">
        <span className="compare-count">{{ compareList.length }}</span>
        <div className="compare-names">
          <strong>Comparing Candidates:</strong> {{ compareList.map((c) => c.name).join(', ') }}
        </div>
      </div>
      <div style="display: flex; gap: 0.5rem;">
        <button type="button" className="btn btn-secondary" style="padding: 0.4rem 0.85rem;" @click="compareList = []">
          Clear
        </button>
        <button type="button" className="btn btn-primary" style="padding: 0.4rem 0.85rem;" @click="showCompareModal = true">
          Open Matrix
        </button>
      </div>
    </div>

    <!-- Modals & Drawers -->
    <JobForm v-if="showJobModal" @close="showJobModal = false" @created="fetchJobs" />
    <CandidateDetails v-if="activeCandidate" :candidate="activeCandidate" @close="activeCandidate = null" />
    <CompareModal
      v-if="showCompareModal"
      :candidates="compareList"
      @close="showCompareModal = false"
      @remove-candidate="handleRemoveCompare"
    />
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import {
  Briefcase, Users, Plus, ArrowLeft, Search, Filter, Eye, Trash2,
  CheckSquare, Square, Sparkles, ChevronRight, TrendingUp, AlertCircle
} from '@lucide/vue';

import Sidebar from './components/Sidebar.vue';
import JobForm from './components/JobForm.vue';
import UploadZone from './components/UploadZone.vue';
import CandidateDetails from './components/CandidateDetails.vue';
import CompareModal from './components/CompareModal.vue';

// App State
const activeTab = ref('dashboard');
const jobs = ref([]);
const selectedJob = ref(null);
const candidates = ref([]);
const globalCandidates = ref([]);

const showJobModal = ref(false);
const activeCandidate = ref(null);
const compareList = ref([]);
const showCompareModal = ref(false);

const searchQuery = ref('');
const statusFilter = ref('All');

const loadingJobs = ref(true);
const loadingCandidates = ref(false);
const errorMessage = ref('');

const totalScreenedCount = computed(() => globalCandidates.value.length);
const excellentCount = computed(() => globalCandidates.value.filter((c) => c.fitStatus === 'Excellent').length);
const avgScore = computed(() => {
  if (globalCandidates.value.length === 0) return 0;
  const sum = globalCandidates.value.reduce((acc, c) => acc + (c.overallScore || 0), 0);
  return Math.round(sum / globalCandidates.value.length);
});

const getJobCandidateCount = (jobId) => {
  return globalCandidates.value.filter((c) => c.jobId === jobId).length;
};

const getJobTitle = (jobId) => {
  const job = jobs.value.find((j) => j.id === jobId);
  return job ? job.title : 'Deleted Position';
};

const filteredJobCandidates = computed(() => {
  return candidates.value.filter((c) => {
    const query = searchQuery.value.toLowerCase();
    const matchesSearch = c.name.toLowerCase().includes(query) ||
      (c.skillsMatched && c.skillsMatched.some((s) => s.toLowerCase().includes(query)));
    const matchesStatus = statusFilter.value === 'All' || c.fitStatus === statusFilter.value;
    return matchesSearch && matchesStatus;
  });
});

const filteredGlobalCandidates = computed(() => {
  return globalCandidates.value.filter((c) =>
    c.name.toLowerCase().includes(searchQuery.value.toLowerCase())
  );
});

const handleTabSelect = (tab) => {
  activeTab.value = tab;
  selectedJob.value = null;
  searchQuery.value = '';
  statusFilter.value = 'All';
  fetchJobs();
  fetchGlobalCandidates();
};

const selectJob = (job) => {
  selectedJob.value = job;
  activeTab.value = 'jobs';
  fetchCandidatesForJob(job.id);
};

const openCandidateFromGlobal = (c) => {
  const targetJob = jobs.value.find((j) => j.id === c.jobId);
  if (targetJob) {
    selectedJob.value = targetJob;
    activeTab.value = 'jobs';
  }
  activeCandidate.value = c;
};

const fetchJobs = async () => {
  loadingJobs.value = true;
  errorMessage.value = '';
  try {
    const res = await fetch('/api/jobs');
    if (!res.ok) throw new Error('Failed to connect to API server.');
    const data = await res.json();
    jobs.value = data;
  } catch (err) {
    errorMessage.value = err.message || 'Error connecting to backend.';
  } finally {
    loadingJobs.value = false;
  }
};

const fetchCandidatesForJob = async (jobId) => {
  loadingCandidates.value = true;
  try {
    const res = await fetch(`/api/candidates?jobId=${jobId}`);
    if (!res.ok) throw new Error('Failed to load candidates.');
    const data = await res.json();
    candidates.value = data;
  } catch (err) {
    console.error(err);
  } finally {
    loadingCandidates.value = false;
  }
};

const fetchGlobalCandidates = async () => {
  try {
    const res = await fetch('/api/candidates');
    if (!res.ok) throw new Error('Failed to load candidates.');
    const data = await res.json();
    data.sort((a, b) => (b.overallScore || 0) - (a.overallScore || 0));
    globalCandidates.value = data;
  } catch (err) {
    console.error(err);
  }
};

const handleDeleteJob = async (jobId) => {
  if (!confirm('Are you sure you want to delete this job position? All screened candidates will be deleted.')) {
    return;
  }
  try {
    const res = await fetch(`/api/jobs?id=${jobId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete job.');
    fetchJobs();
    fetchGlobalCandidates();
    if (selectedJob.value?.id === jobId) {
      selectedJob.value = null;
    }
  } catch (err) {
    alert(err.message);
  }
};

const handleDeleteCandidate = async (candidateId) => {
  if (!confirm('Are you sure you want to delete this candidate record?')) {
    return;
  }
  try {
    const res = await fetch(`/api/candidates?id=${candidateId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete candidate.');
    if (selectedJob.value) {
      fetchCandidatesForJob(selectedJob.value.id);
    }
    fetchGlobalCandidates();
    compareList.value = compareList.value.filter((c) => c.id !== candidateId);
  } catch (err) {
    alert(err.message);
  }
};

const handleUploadSuccess = () => {
  if (selectedJob.value) {
    fetchCandidatesForJob(selectedJob.value.id);
  }
  fetchJobs();
  fetchGlobalCandidates();
};

const isCompared = (candidateId) => {
  return compareList.value.some((c) => c.id === candidateId);
};

const toggleCompare = (candidate) => {
  if (isCompared(candidate.id)) {
    compareList.value = compareList.value.filter((c) => c.id !== candidate.id);
  } else {
    if (compareList.value.length >= 3) {
      alert('You can compare up to 3 candidates side-by-side.');
      return;
    }
    compareList.value.push(candidate);
  }
};

const handleRemoveCompare = (id) => {
  compareList.value = compareList.value.filter((c) => c.id !== id);
};

const getSkillsMatchPercent = (c) => {
  if (!selectedJob.value?.requirements?.skills?.length) return 0;
  const matched = c.skillsMatched ? c.skillsMatched.length : 0;
  return Math.round((matched / selectedJob.value.requirements.skills.length) * 100);
};

onMounted(() => {
  fetchJobs();
  fetchGlobalCandidates();
});
</script>
