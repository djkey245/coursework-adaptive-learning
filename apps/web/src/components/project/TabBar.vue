<script setup lang="ts">
const props = defineProps<{ projectId: string }>()

const TABS = [
  { key: 'path', label: 'Шлях' },
  { key: 'skills', label: 'Навички' },
  { key: 'map', label: 'Карта книги' },
  { key: 'report', label: 'Звіт' },
] as const

const to = (key: string) => `/projects/${props.projectId}/${key}`
</script>

<template>
  <nav class="e-seg" aria-label="Розділи проєкту" data-test="tabbar">
    <RouterLink v-for="t in TABS" :key="t.key" :to="to(t.key)" :data-test="`tab-${t.key}-link`">
      {{ t.label }}
    </RouterLink>
  </nav>
</template>

<style>
.e-seg {
  display: flex;
  gap: 2px;
  padding: 3px;
  border-radius: 13px;
  background: var(--e-line);
}
.e-seg a {
  display: inline-flex;
  align-items: center;
  min-height: 44px;
  padding: 0 18px;
  border-radius: 10px;
  color: var(--e-ink-2);
  font-weight: 500;
  font-size: 15px;
  white-space: nowrap;
  text-decoration: none;
}
.e-seg a.router-link-active {
  background: var(--e-card);
  color: var(--e-ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}
@media (max-width: 899px) {
  .e-seg a {
    padding: 0 12px;
  }
}
</style>
