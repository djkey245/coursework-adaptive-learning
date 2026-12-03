<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { onServiceUnavailable, onUnauthorized } from './api/client'
import { useAuth } from './stores/auth'

const auth = useAuth()
const router = useRouter()
const route = useRoute()

const unavailable = ref(false)

onMounted(() => {
  // Під час стартової перевірки сесії (/me) переадресацію виконує guard роутера.
  onUnauthorized(() => {
    if (!auth.ready) return
    auth.user = null
    if (route.name !== 'login') router.push({ name: 'login', query: { next: route.fullPath } })
  })
  onServiceUnavailable(() => {
    unavailable.value = true
  })
})

function retry() {
  location.reload()
}
</script>

<template>
  <div v-if="unavailable" class="banner" role="alert" data-test="unavailable">
    <span>Сервіс знань недоступний</span>
    <button class="e-link" type="button" @click="retry">Повторити</button>
  </div>
  <RouterView />
</template>

<style scoped>
.banner {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  padding: 8px 16px;
  background: var(--e-hl);
  border-bottom: 1px solid var(--e-hl-bar);
  font-size: 15px;
}
</style>
