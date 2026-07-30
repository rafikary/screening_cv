<template>
  <aside className="sidebar">
    <div className="logo-container">
      <div className="logo-icon">
        <Briefcase :size="20" />
      </div>
      <div className="logo-text">SmartScreen</div>
    </div>

    <ul className="nav-links">
      <li>
        <div
          :class="['nav-item', activeTab === 'dashboard' ? 'active' : '']"
          @click="$emit('select-tab', 'dashboard')"
        >
          <LayoutDashboard :size="18" />
          <span>Dashboard</span>
        </div>
      </li>
      <li>
        <div
          :class="['nav-item', activeTab === 'jobs' ? 'active' : '']"
          @click="$emit('select-tab', 'jobs')"
        >
          <Briefcase :size="18" />
          <span>Job Positions</span>
        </div>
      </li>
      <li>
        <div
          :class="['nav-item', activeTab === 'candidates' ? 'active' : '']"
          @click="$emit('select-tab', 'candidates')"
        >
          <Users :size="18" />
          <span>Candidate Pool</span>
        </div>
      </li>
    </ul>

    <div className="user-profile-badge">
      <div className="avatar-initials">HR</div>
      <div className="user-info">
        <span className="user-name">HR Operations</span>
        <span className="user-role">Enterprise Workspace</span>
      </div>
    </div>
  </aside>
</template>

<script setup>
import { Briefcase, Users, LayoutDashboard } from '@lucide/vue';

defineProps({
  activeTab: {
    type: String,
    default: 'dashboard'
  }
});

defineEmits(['select-tab']);
</script>
