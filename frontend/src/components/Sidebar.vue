<template>
  <aside class="sidebar" :class="{ 'is-open': mobileOpen }">
    <div class="brand">
      <span class="brand-mark"><BriefcaseBusiness :size="19" /></span>
      <strong>SmartScreen</strong>
    </div>

    <nav class="sidebar-nav" aria-label="Navigasi utama">
      <button
        v-for="item in items"
        :key="item.id"
        type="button"
        :class="{ active: activeTab === item.id }"
        @click="$emit('select-tab', item.id)"
      >
        <component :is="item.icon" :size="18" />
        <span>{{ item.label }}</span>
      </button>
    </nav>

    <button class="account-button" type="button" @click="$emit('open-workspace')">
      <span class="account-avatar">HR</span>
      <span>
        <strong>HR Operations</strong>
        <small>Workspace {{ organizationId }}</small>
      </span>
      <Settings2 :size="15" />
    </button>
  </aside>
</template>

<script setup>
import {
  BriefcaseBusiness,
  LayoutDashboard,
  Settings2,
  UsersRound,
} from '@lucide/vue';

defineProps({
  activeTab: { type: String, default: 'dashboard' },
  organizationId: { type: [String, Number], default: 1 },
  mobileOpen: Boolean,
});

defineEmits(['select-tab', 'open-workspace']);

const items = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'jobs', label: 'Posisi Pekerjaan', icon: BriefcaseBusiness },
  { id: 'candidates', label: 'Kandidat', icon: UsersRound },
];
</script>
