import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CodeInput from './CodeInput.vue'

function mountInput() {
  return mount(CodeInput, { attachTo: document.body })
}

describe('CodeInput', () => {
  it('вставка «123456» заповнює шість полів і емітить complete', async () => {
    const wrapper = mountInput()
    const inputs = wrapper.findAll('input')
    expect(inputs).toHaveLength(6)

    const event = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(event, 'clipboardData', {
      value: { getData: () => '123456' },
    })
    inputs[0]!.element.dispatchEvent(event)
    await wrapper.vm.$nextTick()

    expect(inputs.map((i) => i.element.value)).toEqual(['1', '2', '3', '4', '5', '6'])
    expect(wrapper.emitted('complete')).toEqual([['123456']])
    wrapper.unmount()
  })

  it('ввід цифр переводить фокус уперед і емітить complete після шостої', async () => {
    const wrapper = mountInput()
    const inputs = wrapper.findAll('input')
    for (const [i, d] of [...'987654'].entries()) {
      inputs[i]!.element.focus()
      await inputs[i]!.setValue(d)
    }
    expect(document.activeElement).toBe(inputs[5]!.element)
    expect(wrapper.emitted('complete')).toEqual([['987654']])
    wrapper.unmount()
  })

  it('Backspace у порожньому полі переводить фокус назад', async () => {
    const wrapper = mountInput()
    const inputs = wrapper.findAll('input')
    await inputs[0]!.setValue('1')
    inputs[1]!.element.focus()

    await inputs[1]!.trigger('keydown', { key: 'Backspace' })

    expect(document.activeElement).toBe(inputs[0]!.element)
    expect(inputs[0]!.element.value).toBe('')
    wrapper.unmount()
  })

  it('нецифрові символи ігноруються', async () => {
    const wrapper = mountInput()
    const inputs = wrapper.findAll('input')
    await inputs[0]!.setValue('a')
    expect(inputs[0]!.element.value).toBe('')
    expect(wrapper.emitted('complete')).toBeUndefined()
    wrapper.unmount()
  })
})
