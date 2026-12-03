import { reactive } from 'vue'

/** Відкриті шторки (верхня — остання). Реактивний: тост зсувається, поки шторка відкрита. */
export const sheetStack = reactive<symbol[]>([])
