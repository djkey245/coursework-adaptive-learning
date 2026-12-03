import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createAppRouter } from '../router'
import { useAuth } from '../stores/auth'
import LoginView from './LoginView.vue'

async function mountLogin() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const auth = useAuth()
  auth.ready = true
  const router = createAppRouter(createMemoryHistory())
  await router.push('/login')
  const wrapper = mount(LoginView, {
    global: { plugins: [pinia, router] },
    attachTo: document.body,
  })
  return { auth, wrapper }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('LoginView', () => {
  it('на кроці коду «Надіслати ще раз» заблокована на 60 с', async () => {
    const { auth, wrapper } = await mountLogin()
    vi.spyOn(auth, 'requestCode').mockResolvedValue({ ok: true })
    await wrapper.find('input[type=email]').setValue('a@b.ua')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const resend = wrapper.findAll('button').find((b) => b.text().includes('Надіслати ще раз'))!
    expect(resend.attributes('disabled')).toBeDefined()
    expect(resend.text()).toContain('60 с')

    vi.advanceTimersByTime(59_000)
    await wrapper.vm.$nextTick()
    expect(resend.attributes('disabled')).toBeDefined()

    vi.advanceTimersByTime(1_000)
    await wrapper.vm.$nextTick()
    expect(resend.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })

  it('429 на кроці пошти блокує кнопку на retry_after і прибирає подвійну крапку', async () => {
    const { auth, wrapper } = await mountLogin()
    vi.spyOn(auth, 'requestCode').mockResolvedValue({
      ok: false,
      message: 'Забагато спроб.',
      retryAfter: 30,
    })
    await wrapper.find('input[type=email]').setValue('a@b.ua')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const submit = wrapper.find('button[type=submit]')
    expect(submit.attributes('disabled')).toBeDefined()
    expect(submit.text()).toContain('30 с')
    expect(wrapper.find('[role=alert]').text()).toBe('Забагато спроб. Спробуйте за 30 с')

    await wrapper.find('form').trigger('submit')
    expect(auth.requestCode).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(30_000)
    await wrapper.vm.$nextTick()
    expect(submit.attributes('disabled')).toBeUndefined()
    wrapper.unmount()
  })
})
