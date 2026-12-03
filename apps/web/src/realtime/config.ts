/** Конфіг у рантаймі: `config.js` (контейнер `web`) задає `window.AL_CONFIG`, у dev — змінна Vite. */
declare global {
  interface Window {
    AL_CONFIG?: { reverbKey?: string }
  }
}

export function reverbKey(): string {
  return window.AL_CONFIG?.reverbKey ?? import.meta.env.VITE_REVERB_APP_KEY ?? ''
}
