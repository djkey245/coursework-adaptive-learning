<script setup lang="ts">
import { computed } from 'vue'
import { usePortrait } from '@/lib/orientation'
import { sheetStack } from '@/lib/sheets'
import { useToast } from '@/stores/toast'

const toast = useToast()
const portrait = usePortrait()
/** Бічна шторка (альбомна орієнтація) займає праву смугу → тост центрується лівіше за неї. */
const besideSheet = computed(() => sheetStack.length > 0 && !portrait.value)

function act() {
  const action = toast.current?.action
  toast.hide()
  action?.run()
}
</script>

<template>
  <div
    class="e-toast"
    :class="{ show: !!toast.current, 'beside-sheet': besideSheet }"
    role="status"
    data-test="toast"
  >
    <span>{{ toast.current?.text }}</span>
    <button v-if="toast.current?.action" type="button" data-test="toast-action" @click="act">
      {{ toast.current.action.label }}
    </button>
  </div>
</template>
