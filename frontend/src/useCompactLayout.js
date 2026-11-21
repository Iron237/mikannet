import { onScopeDispose, ref } from 'vue'

export function useCompactLayout() {
  const media = window.matchMedia('(max-width: 768px), (pointer: coarse) and (max-height: 540px) and (max-width: 1024px)')
  const compact = ref(media.matches)
  const update = event => { compact.value = event.matches }
  media.addEventListener('change', update)
  onScopeDispose(() => media.removeEventListener('change', update))
  return compact
}
